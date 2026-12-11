"""TcpSource over localhost (no ESP32). Run: cd ml && python -m pytest -q test_tcp_source.py"""
import socket
import threading

import numpy as np
import pytest

from udp_link import BLOCK, TcpSource, pack_packet


def block(seq):
    v = seq % 4096
    return np.full(BLOCK, v), np.full(BLOCK, 4095 - v)


def frames(*seqs):
    return b"".join(pack_packet(s, *block(s)) for s in seqs)


def got_seq(src):
    mic, piezo = src.read()
    assert mic[0] + piezo[0] == 4095
    return int(mic[0])


def client(port, ip="127.0.0.1"):
    c = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    c.bind((ip, 0))
    c.connect(("127.0.0.1", port))
    return c


@pytest.fixture
def src():
    s = TcpSource(0, host="127.0.0.1", offline_after=0.3, poll=0.05)
    yield s
    s.close()


def test_stream_split_and_gap(src):
    c = client(src.port)
    try:
        data = frames(0, 1, 3)
        c.sendall(data[:500]); c.sendall(data[500:1300])   # frames split across TCP segments
        assert got_seq(src) == 0
        c.sendall(data[1300:])
        assert got_seq(src) == 1 and not src.take_gap()
        assert got_seq(src) == 3 and src.take_gap()
        assert src.stats.lost == 1 and src.stats.gaps == 1
    finally:
        c.close()


def test_garbage_is_skipped(src):
    c = client(src.port)
    try:
        c.sendall(b"\x01\x02junk" + frames(7))
        assert got_seq(src) == 7 and src.stats.bad >= 1
    finally:
        c.close()


def test_disconnect_offline_reconnect_online(src):
    events = []
    src.on_offline = lambda: events.append("offline")
    src.on_online = lambda: events.append("online")
    c = client(src.port)
    c.sendall(frames(0))
    assert got_seq(src) == 0
    c.close()                                              # node lost Wi-Fi

    def later():
        later.c = client(src.port)                         # stored before sending: the main thread closes it
        later.c.sendall(frames(1))
    threading.Timer(0.6, later).start()
    assert got_seq(src) == 1
    assert events == ["offline", "online"] and src.take_gap()
    later.c.close()


def test_reconnect_replaces_half_open_connection(src):
    c1 = client(src.port)
    c1.sendall(frames(0))
    assert got_seq(src) == 0
    c2 = client(src.port)                                  # ESP32 rebooted; old socket still open
    c2.sendall(frames(0, 1))
    assert got_seq(src) == 0 and src.stats.restarts == 1 and src.take_gap()
    assert got_seq(src) == 1 and src.connections == 2
    c1.close(); c2.close()


def test_other_node_refused_and_discovery_reply(src):
    c = client(src.port)
    c.sendall(frames(0))
    assert got_seq(src) == 0
    u = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    u.settimeout(1.0)
    u.sendto(b"SMHI", ("127.0.0.1", src.port))             # node asking where the bridge is (TCP mode)
    other = client(src.port, ip="127.0.0.2")
    other.sendall(frames(50))
    c.sendall(frames(1))
    assert got_seq(src) == 1                               # served the discovery request while waiting
    assert u.recvfrom(64)[0] == b"SMGW"
    assert src.stats.foreign == 1 and src.connections == 1
    for s in (u, other, c):
        s.close()
