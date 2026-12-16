"""UdpSource gap handling over a real localhost socket (no ESP32). Run: cd ml && python -m pytest -q test_udp_source.py"""
import socket
import threading
import time

import numpy as np
import pytest

from udp_link import BLOCK, PACKET_LEN, LinkStats, UdpSource, pack_packet, unpack_packet


def block(seq):
    """Recognisable samples: mic = seq (mod 4096), piezo = 4095 - that."""
    v = seq % 4096
    return np.full(BLOCK, v), np.full(BLOCK, 4095 - v)


@pytest.fixture
def link():
    src = UdpSource(0, host="127.0.0.1", offline_after=0.2, poll=0.05)
    tx = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)

    def send(*seqs):
        for s in seqs:
            tx.sendto(pack_packet(s, *block(s)), ("127.0.0.1", src.port))
    yield src, send, tx
    tx.close()
    src.close()


def got_seq(src):
    mic, piezo = src.read()
    assert mic[0] + piezo[0] == 4095
    return int(mic[0])


def test_pack_roundtrip():
    buf = pack_packet(7, *block(7))
    assert len(buf) == PACKET_LEN
    seq, mic, piezo = unpack_packet(buf)
    assert seq == 7 and mic.shape == (BLOCK,) and mic[0] == 7 and piezo[0] == 4088
    assert unpack_packet(buf[:-2]) is None and unpack_packet(b"\x00\x00" + buf[2:]) is None


def test_in_order_no_gap(link):
    src, send, _ = link
    send(0, 1, 2)
    assert [got_seq(src) for _ in range(3)] == [0, 1, 2]
    assert not src.take_gap()
    st = src.stats.summary()
    assert st["lost"] == 0 and st["loss_pct"] == 0.0 and st["received"] == 3


def test_gap_is_flagged_once_and_counted(link):
    src, send, _ = link
    send(0, 1, 4, 5)
    assert got_seq(src) == 0 and got_seq(src) == 1 and not src.take_gap()
    assert got_seq(src) == 4                       # samples are passed on as received, never filled in
    assert src.take_gap() and not src.take_gap()   # flagged exactly once
    assert got_seq(src) == 5 and not src.take_gap()
    st = src.stats.summary()
    assert st["lost"] == 2 and st["gaps"] == 1 and st["loss_pct"] == pytest.approx(100 * 2 / 6, abs=0.01)


def test_late_and_duplicate_packets_are_dropped(link):
    src, send, _ = link
    send(10, 12, 11, 12, 13)                       # 11 arrives late, 12 twice
    assert got_seq(src) == 10 and got_seq(src) == 12 and src.take_gap()
    assert got_seq(src) == 13 and not src.take_gap()
    st = src.stats.summary()
    assert st["late"] == 2 and st["lost"] == 1


def test_node_restart_is_a_gap_not_loss(link):
    src, send, _ = link
    send(5000, 5001, 0, 1)
    assert [got_seq(src) for _ in range(2)] == [5000 % 4096, 5001 % 4096]
    assert got_seq(src) == 0 and src.take_gap()
    assert got_seq(src) == 1
    st = src.stats.summary()
    assert st["restarts"] == 1 and st["lost"] == 0


def test_bad_packets_ignored(link):
    src, send, tx = link
    tx.sendto(b"hello", ("127.0.0.1", src.port))
    bad = bytearray(pack_packet(1, *block(1)))
    bad[6:8] = (5000).to_bytes(2, "little")        # sample > 4095
    tx.sendto(bytes(bad), ("127.0.0.1", src.port))
    send(2)
    assert got_seq(src) == 2 and src.stats.bad == 2


def test_offline_after_silence_then_online_with_gap(link):
    src, send, _ = link
    events = []
    src.on_offline = lambda: events.append("offline")
    src.on_online = lambda: events.append("online")
    send(0)
    assert got_seq(src) == 0
    threading.Timer(0.5, send, args=(1,)).start()  # consecutive seq, but 0.5 s of silence (> 0.2 s)
    assert got_seq(src) == 1
    assert events == ["offline", "online"]
    assert src.take_gap()                          # the window spanning the pause is dropped
    assert src.stats.summary()["jitter_ms"] is None   # the pause is not counted as jitter


def test_link_stats_window_and_jitter():
    st = LinkStats(window=10.0)
    for i in range(20):
        st.packet(i * 0.05, interval=0.05 if i else None)
    s = st.summary(now=1.0)
    assert s["loss_pct"] == 0.0 and s["jitter_ms"] == 0.0 and s["max_interval_ms"] == 50.0
    st.packet(1.05, lost=5)
    assert st.summary(now=1.05)["loss_pct"] == pytest.approx(100 * 5 / 26, abs=0.01)
    assert st.summary(now=30.0)["loss_pct"] == 0.0              # old events leave the 10 s window
    assert st.summary(now=30.0)["loss_pct_total"] == pytest.approx(100 * 5 / 26, abs=0.01)


def test_small_seq_back_after_offline_is_a_restart(link):
    src, send, _ = link
    send(40)                                       # node had run only 2 s, then rebooted
    assert got_seq(src) == 40
    threading.Timer(0.5, send, args=(0,)).start()
    assert got_seq(src) == 0 and src.take_gap()
    assert src.stats.summary()["restarts"] == 1


def sender(ip):
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.bind((ip, 0))
    s.settimeout(1.0)
    return s


def test_source_lock_first_node_and_reply(link):
    src, send, tx = link
    other = sender("127.0.0.2")
    try:
        send(0)
        assert got_seq(src) == 0 and src.peer == "127.0.0.1"
        assert tx.recvfrom(64)[0] == b"SMGW"           # bridge answers its node (discovery -> unicast)
        other.sendto(pack_packet(500, *block(500)), ("127.0.0.1", src.port))
        send(1)
        assert got_seq(src) == 1 and src.stats.foreign == 1 and not src.take_gap()
    finally:
        other.close()


def test_node_ip_only_that_node():
    src = UdpSource(0, host="0.0.0.0", node_ip="127.0.0.2", offline_after=5, poll=0.05)
    a, b = sender("127.0.0.1"), sender("127.0.0.2")
    try:
        a.sendto(pack_packet(9, *block(9)), ("127.0.0.1", src.port))
        b.sendto(pack_packet(3, *block(3)), ("127.0.0.1", src.port))
        assert got_seq(src) == 3 and src.peer == "127.0.0.2" and src.stats.foreign == 1
    finally:
        a.close(); b.close(); src.close()


def test_other_node_ignored_even_while_offline(link):
    src, send, _ = link
    other = sender("127.0.0.2")                    # another node must not take over during a pause
    try:
        send(0)
        assert got_seq(src) == 0
        threading.Timer(0.5, lambda: other.sendto(pack_packet(1, *block(1)), ("127.0.0.1", src.port))).start()
        threading.Timer(0.8, send, args=(2,)).start()
        assert got_seq(src) == 2 and src.peer == "127.0.0.1" and src.stats.foreign == 1 and src.take_gap()
    finally:
        other.close()
