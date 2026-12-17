import base64
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from event_publisher import CVEventPublisher

JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 64 + b"\xff\xd9"  # not decodable by OpenCV: exercises the raw fallback


class Stub:
    """A tiny backend: mode = ok | down (503) | auth (403) | reject (422)."""

    def __init__(self):
        self.mode = "ok"
        self.alerts, self.checks, self.heartbeats, self.uids = [], [], [], set()
        stub = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _reply(self, code, body=None):
                data = json.dumps(body or {}).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def _gate(self):
                return {"down": 503, "auth": 403}.get(stub.mode)

            def do_GET(self):
                stub.checks.append(dict(self.headers))
                self._reply(self._gate() or 200, {"ok": True})

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                if self.path == "/cv/heartbeat":
                    stub.heartbeats.append(body)
                    return self._reply(200)
                stub.alerts.append({"headers": dict(self.headers), "body": body, "mode": stub.mode})
                if self._gate():
                    return self._reply(self._gate())
                if stub.mode == "reject":
                    return self._reply(422, {"detail": "bad"})
                dup = body.get("event_uid") in stub.uids
                stub.uids.add(body.get("event_uid"))
                self._reply(200 if dup else 201, {"id": len(stub.uids), "duplicate": dup})

        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.srv.server_address[1]}"
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def delivered(self):
        return [a for a in self.alerts if a["mode"] == "ok"]

    def stop(self):
        self.srv.shutdown()


@pytest.fixture
def stub():
    s = Stub()
    yield s
    s.stop()


def make(stub, tmp_path, **kw):
    kw.setdefault("retry_delays", (0.01, 0.01))
    kw.setdefault("heartbeat_interval_s", 0)
    kw.setdefault("probe_min_s", 0.1)
    kw.setdefault("probe_max_s", 0.2)
    kw.setdefault("auth_probe_s", 0.2)
    return CVEventPublisher(stub.url, spool_path=str(tmp_path / "unsent.jsonl"), **kw)


def wait_for(cond, timeout=5.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.02)
    return False


def alert(pub, **kw):
    kw.setdefault("track_id", 7)
    kw.setdefault("reason", "CLIMBING WALL")
    pub.publish_alert(**kw)


def test_payload_headers_and_snapshot(stub, tmp_path):
    snap = tmp_path / "s.jpg"
    snap.write_bytes(JPEG)
    pub = make(stub, tmp_path, api_key="secret-1")
    alert(pub, person_confidence=0.9137, dwell_seconds=2.345, snapshot_path=str(snap), source_name="clip.mp4")
    assert pub.flush() and wait_for(lambda: stub.delivered())
    req = stub.delivered()[0]
    b = req["body"]
    assert {k.lower(): v for k, v in req["headers"].items()}["x-sentrymesh-key"] == "secret-1"
    assert (b["node_id"], b["class"], b["source"], b["verified"]) == ("cam_01", "perimeter_breach", "cv", False)
    assert b["confidence"] == 0.85 and b["reason"] == "CLIMBING WALL"
    assert len(b["event_uid"]) == 32 and b["timestamp"].endswith("+00:00")
    assert b["metadata"] == {"track_id": 7, "person_confidence": 0.9137, "mode": "both",
                             "dwell_seconds": 2.35, "source_name": "clip.mp4"}
    assert "snapshot_path" not in b and "snapshot_path" not in b["metadata"]  # local path never leaves the edge
    assert base64.b64decode(b["snapshot_b64"]).startswith(b"\xff\xd8\xff")
    pub.close()


def test_real_jpeg_is_resized(stub, tmp_path):
    cv2 = pytest.importorskip("cv2")
    np = pytest.importorskip("numpy")
    path = tmp_path / "big.jpg"
    cv2.imwrite(str(path), np.random.randint(0, 255, (1080, 1920, 3), np.uint8))
    pub = make(stub, tmp_path)
    alert(pub, snapshot_path=str(path))
    pub.flush(); wait_for(lambda: stub.delivered())
    raw = base64.b64decode(stub.delivered()[0]["body"]["snapshot_b64"])
    img = cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_COLOR)
    assert max(img.shape[:2]) == 640
    pub.close()


def test_missing_snapshot_still_sends_alert(stub, tmp_path):
    pub = make(stub, tmp_path)
    alert(pub, snapshot_path=str(tmp_path / "nope.jpg"))
    pub.flush(); assert wait_for(lambda: stub.delivered())
    assert "snapshot_b64" not in stub.delivered()[0]["body"]
    pub.close()


def test_reason_truncated_and_default_confidence(stub, tmp_path):
    pub = make(stub, tmp_path)
    alert(pub, reason="x" * 300)
    pub.flush(); assert wait_for(lambda: stub.delivered())
    b = stub.delivered()[0]["body"]
    assert len(b["reason"]) == 120 and b["confidence"] == 0.70
    pub.close()


def test_spool_when_down_then_replay_in_order(stub, tmp_path):
    stub.mode = "down"
    pub = make(stub, tmp_path)
    alert(pub, track_id=1)
    alert(pub, track_id=2)
    alert(pub, track_id=3)
    assert pub.flush()
    assert pub.spool_count() == 3 and not stub.delivered()
    spooled = [json.loads(l) for l in (tmp_path / "unsent.jsonl").read_text().splitlines()]
    uids = [e["event_uid"] for e in spooled]
    stub.mode = "ok"
    assert wait_for(lambda: len(stub.delivered()) == 3)
    assert wait_for(lambda: pub.spool_count() == 0)
    got = stub.delivered()
    assert [g["body"]["event_uid"] for g in got] == uids  # oldest first, same uids
    assert [g["body"]["metadata"]["track_id"] for g in got] == [1, 2, 3]
    assert all(g["body"]["metadata"]["replayed"] is True for g in got)
    assert pub.stats["replayed"] == 3
    # offline probes use the auth preflight endpoint, not /alerts
    assert stub.checks
    # a fresh alert after recovery goes straight through, not flagged as replayed
    alert(pub, track_id=4)
    assert wait_for(lambda: len(stub.delivered()) == 4)
    assert "replayed" not in stub.delivered()[3]["body"]["metadata"]
    pub.close()


def test_duplicate_event_uid_is_success_and_clears_spool(stub, tmp_path):
    stub.mode = "down"
    pub = make(stub, tmp_path)
    alert(pub)
    pub.flush()
    line = (tmp_path / "unsent.jsonl").read_text().strip()
    stub.uids.add(json.loads(line)["event_uid"])  # server already has it (earlier ambiguous timeout)
    stub.mode = "ok"
    assert wait_for(lambda: pub.spool_count() == 0)
    assert stub.delivered()[-1]["body"]["event_uid"] == json.loads(line)["event_uid"]
    assert pub.stats["replayed"] == 1 and pub.stats["rejected"] == 0
    pub.close()


def test_422_not_retried_not_spooled(stub, tmp_path):
    stub.mode = "reject"
    pub = make(stub, tmp_path)
    alert(pub)
    assert pub.flush()
    assert len(stub.alerts) == 1  # no retries
    assert pub.spool_count() == 0 and pub.stats["rejected"] == 1
    rejected = [json.loads(l) for l in (tmp_path / "rejected_alerts.jsonl").read_text().splitlines()]
    assert rejected[0]["status"] == 422 and rejected[0]["event"]["metadata"]["track_id"] == 7
    pub.close()


def test_403_spooled_not_retried_then_recovers(stub, tmp_path, capsys):
    stub.mode = "auth"
    pub = make(stub, tmp_path, api_key="wrong")
    alert(pub)
    assert pub.flush()
    assert len(stub.alerts) == 1 and pub.spool_count() == 1  # spooled at once, no retry storm
    assert "refused the API key" in capsys.readouterr().out
    stub.mode = "ok"  # operator fixed the key on the server
    assert wait_for(lambda: pub.spool_count() == 0)
    assert len(stub.delivered()) == 1
    pub.close()


def test_5xx_retries_then_spools(stub, tmp_path):
    stub.mode = "down"
    pub = make(stub, tmp_path, retry_delays=(0.01, 0.01, 0.01))
    alert(pub)
    assert pub.flush()
    assert len(stub.alerts) == 4  # 1 + 3 retries
    assert pub.spool_count() == 1
    pub.close()


def test_spool_survives_restart_and_drains_on_start(stub, tmp_path):
    stub.mode = "down"
    pub = make(stub, tmp_path)
    alert(pub, track_id=11)
    pub.flush()
    pub.close()
    assert not stub.delivered()
    stub.mode = "ok"
    pub2 = make(stub, tmp_path)  # new process, same spool file
    assert wait_for(lambda: len(stub.delivered()) == 1)
    assert stub.delivered()[0]["body"]["metadata"]["track_id"] == 11
    assert wait_for(lambda: pub2.spool_count() == 0)
    pub2.close()


def test_spool_cap_drops_oldest(stub, tmp_path):
    stub.mode = "down"
    pub = make(stub, tmp_path, spool_max=5, probe_min_s=60, probe_max_s=60)
    for i in range(8):
        alert(pub, track_id=i)
    assert pub.flush()
    lines = [json.loads(l) for l in (tmp_path / "unsent.jsonl").read_text().splitlines()]
    assert [e["metadata"]["track_id"] for e in lines] == [3, 4, 5, 6, 7]
    assert pub.stats["dropped"] == 3
    pub.close()


def test_publish_never_blocks_when_backend_unreachable(tmp_path):
    pub = CVEventPublisher("http://127.0.0.1:1", spool_path=str(tmp_path / "u.jsonl"),
                           heartbeat_interval_s=0, retry_delays=(0.5, 0.5), timeout_s=1.0)
    t0 = time.monotonic()
    for i in range(100):
        pub.publish_alert(track_id=i, reason="CLIMBING WALL")
    assert time.monotonic() - t0 < 0.5
    pub.close()  # whatever is still queued is spooled, not lost
    assert pub.spool_count() >= 1


def test_queue_overflow_spools_instead_of_blocking(stub, tmp_path):
    stub.mode = "down"
    pub = make(stub, tmp_path, queue_size=1, retry_delays=(0.3,), probe_min_s=60, probe_max_s=60)
    for i in range(20):
        alert(pub, track_id=i)
    pub.close()
    assert pub.spool_count() + len(stub.alerts) >= 1
    ids = {json.loads(l)["metadata"]["track_id"] for l in (tmp_path / "unsent.jsonl").read_text().splitlines()}
    assert len(ids) >= 10  # nothing silently vanished


def test_heartbeat_payload(stub, tmp_path):
    pub = make(stub, tmp_path, heartbeat_interval_s=0.05)
    pub.set_status(fps=14.2567, source_name="phone")
    assert wait_for(lambda: any(h.get("fps") for h in stub.heartbeats))
    hb = next(h for h in stub.heartbeats if h.get("fps"))
    assert hb == {"node_id": "cam_01", "spooled": 0, "fps": 14.26, "source_name": "phone"}
    pub.close()


def test_check_backend_messages(stub, tmp_path):
    pub = make(stub, tmp_path)
    assert pub.check_backend()[0] is True
    stub.mode = "auth"
    ok, msg = pub.check_backend()
    assert not ok and "rejected the API key" in msg
    stub.mode = "down"
    ok, msg = pub.check_backend()
    assert not ok and "HTTP 503" in msg
    pub.close()
    dead = CVEventPublisher("http://127.0.0.1:1", spool_path=str(tmp_path / "x.jsonl"), heartbeat_interval_s=0)
    ok, msg = dead.check_backend()
    assert not ok and "cannot reach backend" in msg
    dead.close()


def test_api_key_falls_back_to_env(stub, tmp_path, monkeypatch):
    monkeypatch.setenv("SENTRYMESH_API_KEY", "from-env")
    pub = make(stub, tmp_path)
    assert pub.api_key == "from-env"
    pub.close()


def test_describe_source_strips_credentials_and_paths():
    from event_publisher import describe_source
    assert describe_source("0") == "webcam 0"
    assert describe_source("rtsp://admin:s3cret@10.0.0.5:554/stream1?token=abc") == "rtsp://10.0.0.5:554"
    assert describe_source("http://192.168.1.5:8080/video") == "http://192.168.1.5:8080"
    assert describe_source("C:\\videos\\clip.mp4") == "clip.mp4"
    assert describe_source("/home/u/clips/clip.mp4") == "clip.mp4"


def test_dry_run_prints_and_sends_nothing(stub, tmp_path, capsys):
    pub = CVEventPublisher(stub.url, spool_path=str(tmp_path / "u.jsonl"), dry_run=True)
    alert(pub)
    pub.close()
    assert "event (not sent)" in capsys.readouterr().out
    assert not stub.alerts and not stub.checks and not (tmp_path / "u.jsonl").exists()


def test_short_run_still_drains_leftover_spool(stub, tmp_path):
    seed = make(stub, tmp_path)
    stub.mode = "down"
    alert(seed, track_id=21)
    seed.flush()
    seed.close()
    stub.mode = "ok"
    pub = make(stub, tmp_path)
    pub.close()  # exits immediately, like a clip that ends at once
    assert [a["body"]["metadata"]["track_id"] for a in stub.delivered()] == [21]
    assert pub.spool_count() == 0


def _black_hole():
    """A listener that accepts TCP connections but never answers: the slow-failure case (dead Wi-Fi, Windows
    connect-refused delays). Returns (socket, url)."""
    import socket
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(16)
    return srv, f"http://127.0.0.1:{srv.getsockname()[1]}"


def test_shutdown_during_slow_delivery_does_not_lose_alert(tmp_path):
    srv, url = _black_hole()
    pub = CVEventPublisher(url, spool_path=str(tmp_path / "u.jsonl"), heartbeat_interval_s=0,
                           timeout_s=2.0, retry_delays=(0.2, 0.2))
    alert(pub, track_id=31)
    time.sleep(0.4)            # the worker is now blocked waiting for a reply that never comes
    t0 = time.monotonic()
    pub.close(timeout=0.3)     # the CV script ended (or Ctrl+C) right after the alert
    assert time.monotonic() - t0 < 3.0
    lines = [json.loads(l) for l in (tmp_path / "u.jsonl").read_text().splitlines()]
    assert [e["metadata"]["track_id"] for e in lines] == [31]
    srv.close()


def test_shutdown_spools_inflight_and_queued_alerts_exactly_once(tmp_path):
    srv, url = _black_hole()
    pub = CVEventPublisher(url, spool_path=str(tmp_path / "u.jsonl"), heartbeat_interval_s=0,
                           timeout_s=2.0, retry_delays=(0.2,))
    for i in range(4):
        alert(pub, track_id=40 + i)
    time.sleep(0.4)
    pub.close(timeout=0.3)

    def ids():
        return [json.loads(l)["metadata"]["track_id"] for l in (tmp_path / "u.jsonl").read_text().splitlines()]

    assert sorted(ids()) == [40, 41, 42, 43]   # all safe on disk at the moment close() returns
    time.sleep(2.5)            # let the blocked worker wake up: it must not spool its alert a second time
    assert sorted(ids()) == [40, 41, 42, 43]
    srv.close()


def test_no_retry_sleeps_once_closing(stub, tmp_path):
    stub.mode = "down"
    pub = make(stub, tmp_path, retry_delays=(5.0, 5.0, 5.0))   # would take 15 s if shutdown waited for retries
    alert(pub)
    time.sleep(0.2)
    t0 = time.monotonic()
    pub.close()
    assert time.monotonic() - t0 < 2.0
    assert pub.spool_count() == 1


def test_slow_refused_connect_at_exit_is_spooled(tmp_path, monkeypatch):
    """Windows-like: every connect takes ~1.2 s to fail. A script that ends right after the alert must still spool it
    before close() returns (the process exits straight after and would kill the daemon worker)."""
    import urllib.request
    real = urllib.request.urlopen

    def slow_fail(*a, **k):
        time.sleep(1.2)
        raise OSError("connection refused (slow)")
    monkeypatch.setattr(urllib.request, "urlopen", slow_fail)
    pub = CVEventPublisher("http://127.0.0.1:9", spool_path=str(tmp_path / "u.jsonl"), heartbeat_interval_s=0,
                           retry_delays=(0.25, 0.5, 1.0))
    alert(pub, track_id=77)
    pub.close()                # default timeout
    monkeypatch.setattr(urllib.request, "urlopen", real)
    ids = [json.loads(l)["metadata"]["track_id"] for l in (tmp_path / "u.jsonl").read_text().splitlines()]
    assert ids == [77]