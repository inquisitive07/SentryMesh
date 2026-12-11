"""Wi-Fi (UDP) link from firmware/sensor_stream_wifi: packet format, UdpSource for the bridge, link statistics.

Packet (one UDP datagram, little-endian, 806 bytes): 0xA5 0x5A, uint32 seq, then 200 uint16 pairs mic, piezo.
seq advances by 1 per 200-sample block (50 ms at 4 kHz), also for blocks the ESP32 could not send.

UdpSource.read() returns (mic, piezo) per packet, like SerialSource. Rules:
- seq == expected: normal.
- seq > expected: the missing packets are lost; take_gap() becomes True once, and the bridge then empties its
  window buffers, so no window ever spans missing samples (they are never filled in).
- seq < expected by <= REBOOT_BACKJUMP: late or duplicate packet, dropped (its window is already gone).
- seq < expected by more, or at all after an offline period: the ESP32 restarted (seq from 0): accepted, treated as a gap, not counted as loss.
- no valid packet for offline_after s: on_offline() once; the next packet calls on_online() and is a gap.
Bad packets (wrong length/header, values > 4095) are counted and ignored.
"""
import socket
import struct
import time
from collections import deque

import numpy as np

HEADER = b"\xa5\x5a"
BLOCK = 200
PACKET_LEN = 2 + 4 + BLOCK * 4
BLOCK_S = BLOCK / 4000.0          # nominal inter-packet interval (50 ms)
REBOOT_BACKJUMP = 100             # seq going back by more than this (5 s of packets) = node restarted


def pack_packet(seq, mic, piezo):
    """Build one packet from 200 mic and 200 piezo counts (0-4095)."""
    data = np.empty(2 * BLOCK, dtype="<u2")
    data[0::2] = np.asarray(mic, dtype=np.uint16)
    data[1::2] = np.asarray(piezo, dtype=np.uint16)
    return HEADER + struct.pack("<I", seq & 0xFFFFFFFF) + data.tobytes()


def unpack_packet(buf):
    """(seq, mic, piezo) or None if the datagram is not a valid packet."""
    if len(buf) != PACKET_LEN or buf[:2] != HEADER:
        return None
    seq = struct.unpack_from("<I", buf, 2)[0]
    data = np.frombuffer(buf, dtype="<u2", offset=6).reshape(-1, 2)
    if data.max() > 4095:
        return None
    return seq, data[:, 0].astype(np.float32), data[:, 1].astype(np.float32)


class LinkStats:
    """Packet loss and inter-packet jitter. Recent values cover the last `window` seconds."""
    def __init__(self, window=10.0):
        self.window = window
        self.received = self.lost = self.late = self.bad = self.gaps = self.restarts = 0
        self.events = deque()        # (t, received 0/1, lost n)
        self.intervals = deque()     # (t, seconds between consecutive-seq packets)

    def _trim(self, now):
        while self.events and now - self.events[0][0] > self.window:
            self.events.popleft()
        while self.intervals and now - self.intervals[0][0] > self.window:
            self.intervals.popleft()

    def packet(self, now, lost=0, interval=None):
        self.received += 1
        self.lost += lost
        self.events.append((now, 1, lost))
        if interval is not None:
            self.intervals.append((now, interval))
        self._trim(now)

    def summary(self, now=None):
        now = time.monotonic() if now is None else now
        self._trim(now)
        rec = sum(e[1] for e in self.events)
        lost = sum(e[2] for e in self.events)
        iv = np.array([i for _, i in self.intervals])
        tot = self.received + self.lost
        return {
            "loss_pct": round(100.0 * lost / (rec + lost), 2) if rec + lost else 0.0,          # last `window` s
            "loss_pct_total": round(100.0 * self.lost / tot, 2) if tot else 0.0,              # since start
            # jitter = standard deviation of the arrival interval between consecutive packets (nominal 50 ms)
            "jitter_ms": round(1000.0 * float(iv.std()), 1) if len(iv) > 1 else None,
            "max_interval_ms": round(1000.0 * float(iv.max()), 1) if len(iv) else None,
            "received": self.received, "lost": self.lost, "late": self.late, "bad": self.bad,
            "gaps": self.gaps, "restarts": self.restarts,
        }


class UdpSource:
    def __init__(self, port, host="0.0.0.0", offline_after=5.0, on_offline=None, on_online=None,
                 stats_window=10.0, poll=0.25, clock=time.monotonic):
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 1 << 20)   # absorb bursts after Wi-Fi stalls
        self.sock.bind((host, port))
        self.sock.settimeout(poll)
        self.port = self.sock.getsockname()[1]
        self.offline_after, self.on_offline, self.on_online = offline_after, on_offline, on_online
        self.clock = clock
        self.stats = LinkStats(stats_window)
        self.expected = None          # next seq
        self.last_rx = clock()        # start counts as contact: offline after offline_after s with no packets
        self.last_seq_t = None        # arrival time of the previous in-sequence packet
        self.online = True
        self.peer = None
        self._gap = False

    def take_gap(self):
        """True once after samples went missing (or the stream restarted) since the last call."""
        g, self._gap = self._gap, False
        return g

    def _check_offline(self):
        if self.online and self.clock() - self.last_rx > self.offline_after:
            self.online = False
            self._gap = True
            if self.on_offline:
                self.on_offline()

    def read(self):
        """Block until the next usable packet; returns (mic, piezo)."""
        while True:
            try:
                buf, addr = self.sock.recvfrom(2048)
            except socket.timeout:
                self._check_offline()
                continue
            except ConnectionResetError:     # Windows ICMP quirk; harmless for a receive-only socket
                continue
            self._check_offline()             # silence longer than offline_after also counts if nothing timed out
            now = self.clock()
            pkt = unpack_packet(buf)
            if pkt is None:
                self.stats.bad += 1
                continue
            seq, mic, piezo = pkt
            self.peer = addr[0]
            self.last_rx = now
            resumed = not self.online
            if resumed:
                self.online = True
                self._gap = True
                self.last_seq_t = None        # the pause is not jitter
                if self.on_online:
                    self.on_online()
            lost, interval = 0, None
            if self.expected is None:
                pass
            elif seq == self.expected:
                if self.last_seq_t is not None:
                    interval = now - self.last_seq_t
            elif seq > self.expected:
                lost = seq - self.expected
                self._gap = True
                self.stats.gaps += 1
            elif self.expected - seq <= REBOOT_BACKJUMP and not resumed:   # after >= offline_after s: a restart
                self.stats.late += 1          # late/duplicate: drop, do not touch expected
                continue
            else:
                self.stats.restarts += 1
                self._gap = True
            self.expected = (seq + 1) & 0xFFFFFFFF
            self.last_seq_t = now
            self.stats.packet(now, lost, interval)
            return mic, piezo

    def close(self):
        self.sock.close()
