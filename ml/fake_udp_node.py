"""Fake Wi-Fi node (UDP or TCP): replays device recordings (2-channel 4 kHz, from record_session.py, e.g. real/R1/...) as the
UDP packets of firmware/sensor_stream_wifi, so live_mic_bridge.py --udp can be tested without the ESP32.

Default (no files given): loops the BACKGROUND takes of one session (real/R1/*_noise_*.wav), so node_01 stays quiet.
Keys in this window play ONE matching take of the session (rotating through its takes), then back to background:
    w = walk   d = dig   c = cut   v = vehicle   n = back to background now   (Ctrl+C = stop)
--script "40:d,120:w" presses keys at those stream times (s), e.g. for a rehearsal without typing.
Files given on the command line replace the background playlist (old behaviour: played once, or --loop).

Same format (0xA5 0x5A, uint32 seq, 200 mic/piezo uint16 pairs), real-time pacing (50 ms per packet on an absolute
schedule, so no drift). Optional simulated faults: random loss (the packet is not sent, seq still advances, like
the ESP32), bursts of loss, send-time jitter, and a pause (stop sending for N s, like a node out of Wi-Fi range).

    python fake_udp_node.py                                                  # background loop of real\\R1, keys w/d/c/v/n
    python fake_udp_node.py --session R4 --script "40:d,120:n"               # another session, scripted keys
    python fake_udp_node.py real\\R1\\s1_A_dig_5m_01.wav                      # to 127.0.0.1:5005
    python fake_udp_node.py real\\R1\\s1_A_noise_0m_01.wav real\\R1\\s1_A_dig_5m_01.wav   # files back to back
    python fake_udp_node.py real\\R1\\s1_A_dig_5m_01.wav --loss 0.02 --loop  # 2% random loss, repeat the file
    python fake_udp_node.py FILE --pause-at 10 --pause-for 7                 # bridge should go offline, then online
    python fake_udp_node.py FILE --burst-every 5 --burst-len 4               # 4 packets lost every 5 s
    python fake_udp_node.py FILE --tcp                                       # TCP client (bridge --tcp 5005)
    python fake_udp_node.py FILE --from-ip 127.0.0.2                         # a second "node" (source-lock test)
UDP: the bridge's b"SMGW" reply is reported once ("bridge answered"). TCP: reconnects every 1 s if the bridge is
not there; packets while disconnected are not sent (seq still advances, like the ESP32). --broadcast sets
SO_BROADCAST so --host can be a subnet broadcast address (e.g. 192.168.43.255).
"""
import argparse
import glob
import os
import socket
import sys
import threading
import time

import numpy as np

from config import FS
from udp_link import BLOCK, BLOCK_S, GW_REPLY, pack_packet


def load_device_wav(path):
    import soundfile as sf
    info = sf.info(path)
    if not (info.channels == 2 and info.samplerate == FS and info.subtype == "PCM_16"):
        raise SystemExit(f"{path}: need a 2-channel {FS} Hz 16-bit device recording (mic, piezo raw counts)")
    a, _ = sf.read(path, dtype="int16", always_2d=True)
    return np.clip(a[:, 0], 0, 4095), np.clip(a[:, 1], 0, 4095)


EVENT_KEYS = {"w": "walk", "d": "dig", "c": "cut", "v": "vehicle"}


class Player:
    """Background playlist (looping or once) plus one-shot event takes chosen by key, rotating per class."""

    def __init__(self, background, events, loop):
        self.bg = [(f, *load_device_wav(f)) for f in background]
        self.events = events                       # class -> list of files
        self.turn = {c: 0 for c in events}
        self.loop = loop
        self.bi = self.bk = 0                      # background file index, block index in it
        self.ev = None                             # (name, mic, piezo) while an event take plays
        self.ek = 0

    @staticmethod
    def _block(mic, piezo, k):
        s = slice(k * BLOCK, (k + 1) * BLOCK)
        return (mic[s], piezo[s]) if (k + 1) * BLOCK <= len(mic) else None

    def key(self, ch, t):
        if ch == "n":
            if self.ev:
                print(f"t={t:6.1f} s  [n] stop {self.ev[0]}, back to background", flush=True)
                self.ev = None
            return
        cls = EVENT_KEYS.get(ch)
        if cls is None:
            return
        takes = self.events.get(cls)
        if not takes:
            print(f"t={t:6.1f} s  [{ch}] no {cls} take in this session", flush=True)
            return
        f = takes[self.turn[cls] % len(takes)]
        self.turn[cls] += 1
        self.ev, self.ek = (f, *load_device_wav(f)), 0
        print(f"t={t:6.1f} s  [{ch}] PLAYING {cls}: {f} ({len(self.ev[1]) / FS:.0f} s), then background", flush=True)

    def next_block(self, t):
        """(mic, piezo) of the next 50 ms block, or None at the end (background not looping)."""
        if self.ev:
            b = self._block(self.ev[1], self.ev[2], self.ek)
            self.ek += 1
            if b is not None:
                return b
            print(f"t={t:6.1f} s  end of {self.ev[0]}, back to background", flush=True)
            self.ev = None
        while True:
            name, mic, piezo = self.bg[self.bi]
            b = self._block(mic, piezo, self.bk)
            if b is not None:
                if self.bk == 0 and len(self.bg) > 1:
                    print(f"t={t:6.1f} s  background: {name}", flush=True)
                self.bk += 1
                return b
            self.bi, self.bk = self.bi + 1, 0
            if self.bi == len(self.bg):
                if not self.loop:
                    return None
                self.bi = 0


class Keys:
    """Non-blocking single keys: msvcrt on Windows, else whole lines from stdin (type a letter + Enter)."""

    def __init__(self):
        self.pending = []
        try:
            import msvcrt
            self.msvcrt = msvcrt
        except ImportError:
            self.msvcrt = None
            if sys.stdin and sys.stdin.isatty():
                threading.Thread(target=self._lines, daemon=True).start()

    def _lines(self):
        for line in sys.stdin:
            self.pending.extend(line.strip().lower())

    def poll(self):
        if self.msvcrt:
            while self.msvcrt.kbhit():
                ch = self.msvcrt.getwch()
                if ch in ("\x00", "\xe0"):         # function/arrow key prefix: skip its second code
                    self.msvcrt.getwch()
                    continue
                self.pending.append(ch.lower())
        out, self.pending = self.pending, []
        return out


def session_files(real_dir, session):
    d = os.path.join(real_dir, session)
    files = sorted(glob.glob(os.path.join(d, "*.wav")))
    if not files:
        raise SystemExit(f"no recordings in {d}")
    pick = lambda cls: [f for f in files if f"_{cls}_" in os.path.basename(f)]
    return pick("noise"), {c: pick(c) for c in EVENT_KEYS.values()}


class Link:
    def __init__(self, a):
        self.a, self.sock, self.next_try, self.answered = a, None, 0.0, False
        if not a.tcp:
            self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            if a.broadcast:
                self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            if a.from_ip:
                self.sock.bind((a.from_ip, 0))
            self.sock.setblocking(False)

    def _connect(self):
        if time.perf_counter() < self.next_try:
            return False
        self.next_try = time.perf_counter() + 1.0
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.settimeout(0.2)
        try:
            if self.a.from_ip:
                s.bind((self.a.from_ip, 0))
            s.connect((self.a.host, self.a.port))
        except OSError:
            s.close()
            return False
        s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        s.settimeout(1.0)
        self.sock = s
        print(f"TCP connected to {self.a.host}:{self.a.port}")
        return True

    def send(self, pkt):
        """True if sent."""
        if not self.a.tcp:
            self.sock.sendto(pkt, (self.a.host, self.a.port))
            try:
                buf, addr = self.sock.recvfrom(64)
                if buf == GW_REPLY and not self.answered:
                    self.answered = True
                    print(f"bridge answered from {addr[0]}:{addr[1]}")
            except (BlockingIOError, ConnectionResetError):
                pass
            return True
        if self.sock is None and not self._connect():
            return False
        try:
            self.sock.sendall(pkt)
            return True
        except OSError:
            print("TCP connection lost, reconnecting")
            self.sock.close()
            self.sock = None
            return False


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("wav", nargs="*", help="background recordings played back to back (default: the session's noise takes, looped)")
    p.add_argument("--real-dir", default="real", help="folder with the session folders (default real)")
    p.add_argument("--session", default="R1", help="session folder for background and key takes (default R1)")
    p.add_argument("--script", help='scripted keys "T:key,..." at stream time T s, e.g. "40:d,120:n"')
    p.add_argument("--host", default="127.0.0.1", help="laptop / bridge address")
    p.add_argument("--port", type=int, default=5005)
    p.add_argument("--loss", type=float, default=0.0, help="probability that a packet is lost (0-1)")
    p.add_argument("--burst-every", type=float, default=0.0, help="lose --burst-len packets every N s (0 = off)")
    p.add_argument("--burst-len", type=int, default=4)
    p.add_argument("--jitter-ms", type=float, default=0.0, help="random send delay 0..N ms per packet")
    p.add_argument("--pause-at", type=float, help="stop sending at this time (s)...")
    p.add_argument("--pause-for", type=float, default=7.0, help="...for this many s (seq keeps advancing)")
    p.add_argument("--loop", action="store_true", help="repeat the files given (the default background always loops)")
    p.add_argument("--duration", type=float, help="stop after this many s")
    p.add_argument("--seed", type=int, default=0)
    p.add_argument("--tcp", action="store_true", help="send over TCP (bridge --tcp) instead of UDP")
    p.add_argument("--from-ip", help="source address to send from (e.g. 127.0.0.2 to act as another node)")
    p.add_argument("--broadcast", action="store_true", help="allow a broadcast --host (UDP)")
    a = p.parse_args()

    background, events = session_files(a.real_dir, a.session)
    if a.wav:
        background, loop = a.wav, a.loop
    else:
        if not background:
            raise SystemExit(f"no *_noise_*.wav background takes in {os.path.join(a.real_dir, a.session)}")
        loop = True
    player = Player(background, events, loop)
    script = []
    for item in filter(None, (a.script or "").split(",")):
        ts, ch = item.split(":")
        script.append((float(ts), ch.strip().lower()))
    script.sort()
    keys = Keys()
    rng = np.random.default_rng(a.seed)
    link = Link(a)
    print(f"Sending over {'TCP' if a.tcp else 'UDP'} to {a.host}:{a.port}; background {'(loop)' if loop else '(once)'}: "
          + ", ".join(background) + f"; loss {a.loss:.1%}"
          + (f", burst {a.burst_len} every {a.burst_every:g} s" if a.burst_every else "")
          + (f", pause {a.pause_for:g} s at {a.pause_at:g} s" if a.pause_at is not None else ""))
    print("Keys: w = walk, d = dig, c = cut, v = vehicle (one take, then background), n = background now"
          + (f"; session {a.session}: " + ", ".join(f"{c} {len(v)}" for c, v in events.items()) + " takes"), flush=True)
    t0 = time.perf_counter()
    seq = sent = dropped = 0
    next_burst = a.burst_every or None
    burst_left = 0
    try:
        while True:
            t = seq * BLOCK_S
            if a.duration is not None and t >= a.duration:
                break
            while script and script[0][0] <= t:
                player.key(script.pop(0)[1], t)
            for ch in keys.poll():
                player.key(ch, t)
            block = player.next_block(t)
            if block is None:
                break
            wait = t0 + t - time.perf_counter()
            if wait > 0:
                time.sleep(wait)
            if next_burst is not None and t >= next_burst:
                burst_left, next_burst = a.burst_len, next_burst + a.burst_every
            paused = a.pause_at is not None and a.pause_at <= t < a.pause_at + a.pause_for
            lose = paused or burst_left > 0 or rng.random() < a.loss
            burst_left = max(0, burst_left - 1)
            if lose:
                dropped += 1
            else:
                if a.jitter_ms:
                    time.sleep(rng.uniform(0, a.jitter_ms) / 1000.0)
                if link.send(pack_packet(seq, *block)):
                    sent += 1
                else:
                    dropped += 1
            seq += 1
            if seq % 200 == 0:
                print(f"t={t + BLOCK_S:6.1f} s  sent {sent}  not sent {dropped} ({100 * dropped / seq:.1f}%)")
    except KeyboardInterrupt:
        pass
    print(f"Done: {seq} packets, sent {sent}, not sent {dropped} ({100 * dropped / max(seq, 1):.1f}%)")


if __name__ == "__main__":
    main()
