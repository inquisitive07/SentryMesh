"""Wi-Fi link from firmware/sensor_stream_wifi (UDP or TCP): packet format, sources for the bridge, link statistics.

Packet (little-endian, 806 bytes): 0xA5 0x5A, uint32 seq, then 200 uint16 pairs mic, piezo (50 ms at 4 kHz).
seq advances by 1 per 200-sample block, also for blocks the ESP32 could not send. UDP: one packet per datagram.
TCP: the same packets back to back on one stream (resync on the header if a frame is broken).

Discovery (no fixed laptop IP): the bridge answers its node with the 4-byte datagram b"SMGW" (at most once per
second, from the bridge's port to the sender's address). A node broadcasting UDP data switches to unicast to that
address; a node in TCP mode without LAPTOP_IP broadcasts b"SMHI" on the port until a bridge answers, then connects.

Sequence rules (both transports), read() returns (mic, piezo) per usable packet like SerialSource:
- seq == expected: normal.
- seq > expected: the missing packets are lost; take_gap() becomes True once, and the bridge then empties its
  window buffers, so no window ever spans missing samples (they are never filled in).
- seq < expected by <= REBOOT_BACKJUMP: late or duplicate packet, dropped (its window is already gone).
- seq < expected by more, or at all after an offline period or on a new TCP connection: the ESP32 restarted (seq from 0): accepted, a gap,
  not counted as loss.
- no valid packet for offline_after s: on_offline() once; the next packet calls on_online() and is a gap.
Bad packets (wrong length/header, values > 4095) are counted and ignored.

Source lock: only one node is used. With node_ip=None the first sender is locked in for the whole run; packets,
connections and hellos from other addresses are ignored (counted as "foreign", each address reported once), also
while the locked node is offline (a test showed a second sender taking over during a pause otherwise). If the ESP32
gets a new address, restart the bridge or give node_ip (--node-ip). With node_ip set, only that address counts.
"""
import select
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
GW_REPLY = b"SMGW"                # bridge -> node: "send to me"
HELLO = b"SMHI"                   # node -> broadcast (TCP mode without LAPTOP_IP): "where is the bridge?"
REPLY_EVERY_S = 1.0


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
        self.received = self.lost = self.late = self.bad = self.gaps = self.restarts = self.foreign = 0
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
            "gaps": self.gaps, "restarts": self.restarts, "foreign": self.foreign,
        }


class _LinkSource:
    """Sequence/gap/offline/source-lock logic shared by UdpSource and TcpSource."""
    def __init__(self, offline_after, on_offline, on_online, stats_window, node_ip, clock, log):
        self.offline_after, self.on_offline, self.on_online = offline_after, on_offline, on_online
        self.clock, self.log = clock, log
        self.stats = LinkStats(stats_window)
        self.node_ip = node_ip        # fixed node address (--node-ip) or None = lock to the first sender
        self.expected = None          # next seq
        self.last_rx = clock()        # start counts as contact: offline after offline_after s with no packets
        self.last_seq_t = None        # arrival time of the previous in-sequence packet
        self.online = True
        self.peer = None              # locked node address
        self._gap = False
        self._fresh = False           # new stream (TCP reconnect): any seq going back is a restart
        self._warned = set()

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

    def _allowed(self, ip):
        """Source lock; locks the first sender in."""
        if self.node_ip is not None:
            ok = ip == self.node_ip
        else:
            ok = self.peer is None or ip == self.peer
        if ok:
            self.peer = ip
        else:
            self.stats.foreign += 1
            if ip not in self._warned:
                self._warned.add(ip)
                locked = self.node_ip or self.peer
                self.log(f"Link: ignoring packets from {ip} (using {locked}; if the ESP32 changed address, restart "
                         f"the bridge or use --node-ip {ip})")
        return ok

    def _accept(self, seq):
        """Apply the sequence rules to a valid packet from the locked node. True = pass its samples on."""
        now = self.clock()
        self.last_rx = now
        resumed = not self.online
        fresh, self._fresh = resumed or self._fresh, False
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
        elif self.expected - seq <= REBOOT_BACKJUMP and not fresh:     # after offline / a new connection: a restart
            self.stats.late += 1          # late/duplicate: drop, do not touch expected
            return False
        else:
            self.stats.restarts += 1
            self._gap = True
        self.expected = (seq + 1) & 0xFFFFFFFF
        self.last_seq_t = now
        self.stats.packet(now, lost, interval)
        return True


def _udp_socket(host, port, poll):
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 1 << 20)   # absorb bursts after Wi-Fi stalls
    if hasattr(socket, "SIO_UDP_CONNRESET"):                      # Windows: no ICMP "port unreachable" errors
        s.ioctl(socket.SIO_UDP_CONNRESET, False)
    s.bind((host, port))                                          # 0.0.0.0 also receives subnet broadcasts
    s.settimeout(poll)
    return s


class UdpSource(_LinkSource):
    def __init__(self, port, host="0.0.0.0", offline_after=5.0, on_offline=None, on_online=None,
                 stats_window=10.0, poll=0.25, clock=time.monotonic, node_ip=None, log=print):
        super().__init__(offline_after, on_offline, on_online, stats_window, node_ip, clock, log)
        self.sock = _udp_socket(host, port, poll)
        self.port = self.sock.getsockname()[1]
        self._last_reply = -1e9

    def _reply(self, addr):
        now = self.clock()
        if now - self._last_reply >= REPLY_EVERY_S:
            self._last_reply = now
            try:
                self.sock.sendto(GW_REPLY, addr)
            except OSError:
                pass

    def read(self):
        """Block until the next usable packet; returns (mic, piezo)."""
        while True:
            try:
                buf, addr = self.sock.recvfrom(2048)
            except socket.timeout:
                self._check_offline()
                continue
            except ConnectionResetError:
                continue
            self._check_offline()             # silence longer than offline_after also counts if nothing timed out
            if buf == HELLO:
                if self._allowed(addr[0]):
                    self._reply(addr)
                continue
            pkt = unpack_packet(buf)
            if pkt is None:
                self.stats.bad += 1
                continue
            if not self._allowed(addr[0]):
                continue
            self._reply(addr)
            seq, mic, piezo = pkt
            if self._accept(seq):
                return mic, piezo

    def close(self):
        self.sock.close()


class TcpSource(_LinkSource):
    """TCP server for one node (plan B when UDP loses packets). A new connection from the node replaces the old
    one (an ESP32 that restarted leaves a half-open socket). Also answers b"SMHI" discovery datagrams on the same
    port number (UDP) with b"SMGW"."""
    def __init__(self, port, host="0.0.0.0", offline_after=5.0, on_offline=None, on_online=None,
                 stats_window=10.0, poll=0.25, clock=time.monotonic, node_ip=None, log=print):
        super().__init__(offline_after, on_offline, on_online, stats_window, node_ip, clock, log)
        self.poll = poll
        self.lsock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.lsock.bind((host, port))
        self.lsock.listen(2)
        self.port = self.lsock.getsockname()[1]
        self.usock = _udp_socket(host, self.port, poll)
        self.conn, self.buf = None, bytearray()
        self.connections = 0

    def _drop_conn(self):
        if self.conn is not None:
            self.conn.close()
        self.conn, self.buf = None, bytearray()

    def _on_accept(self):
        c, addr = self.lsock.accept()
        if not self._allowed(addr[0]):
            c.close()
            return
        c.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        if self.conn is not None:
            self.log(f"Link: node {addr[0]} reconnected (TCP), old connection closed")
        self._drop_conn()
        self.conn = c
        self.connections += 1
        self._fresh = True

    def _on_hello(self):
        try:
            buf, addr = self.usock.recvfrom(2048)
        except (socket.timeout, ConnectionResetError, BlockingIOError):
            return
        if buf == HELLO and self._allowed(addr[0]):
            try:
                self.usock.sendto(GW_REPLY, addr)
            except OSError:
                pass

    def _next_frame(self):
        """Valid packet from the stream buffer, or None if more bytes are needed."""
        while True:
            i = self.buf.find(HEADER)
            if i < 0:
                del self.buf[:max(0, len(self.buf) - 1)]
                return None
            if i:
                self.stats.bad += 1               # bytes that are not a frame
                del self.buf[:i]
            if len(self.buf) < PACKET_LEN:
                return None
            pkt = unpack_packet(bytes(self.buf[:PACKET_LEN]))
            if pkt is None:
                self.stats.bad += 1
                del self.buf[:2]                  # broken frame: look for the next header
                continue
            del self.buf[:PACKET_LEN]
            return pkt

    def read(self):
        while True:
            pkt = self._next_frame() if self.conn is not None else None
            if pkt is not None:
                seq, mic, piezo = pkt
                if self._accept(seq):
                    return mic, piezo
                continue
            socks = [self.lsock, self.usock] + ([self.conn] if self.conn is not None else [])
            ready, _, _ = select.select(socks, [], [], self.poll)
            self._check_offline()
            if self.lsock in ready:
                self._on_accept()
            if self.usock in ready:
                self._on_hello()
            if self.conn is not None and self.conn in ready:
                try:
                    data = self.conn.recv(65536)
                except OSError:
                    data = b""
                if not data:
                    self.log("Link: node closed the TCP connection")
                    self._drop_conn()
                else:
                    self.buf += data

    def close(self):
        self._drop_conn()
        self.lsock.close()
        self.usock.close()
