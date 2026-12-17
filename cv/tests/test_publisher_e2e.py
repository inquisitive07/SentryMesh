"""Real publisher -> real FastAPI backend over a local socket (skipped if backend deps are not installed)."""
import json
import os
import socket
import sys
import tempfile
import threading
import time
import urllib.request

import pytest

uvicorn = pytest.importorskip("uvicorn")
pytest.importorskip("fastapi")

BACKEND_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "backend")
_tmp = tempfile.mkdtemp(prefix="sentrymesh_e2e_")
os.environ.setdefault("SENTRYMESH_DB", os.path.join(_tmp, "e2e.db"))
os.environ.setdefault("SENTRYMESH_SNAPSHOT_DIR", os.path.join(_tmp, "snapshots"))
sys.path.insert(0, BACKEND_DIR)
import app as backend  # noqa: E402

from event_publisher import CVEventPublisher  # noqa: E402

KEY = "e2e-key"


def wait_for(cond, timeout=8.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.05)
    return False


def get(url, key=None):
    req = urllib.request.Request(url, headers={"X-SentryMesh-Key": key} if key else {})
    with urllib.request.urlopen(req, timeout=3) as r:
        return r.status, r.headers, r.read()


@pytest.fixture(scope="module")
def server():
    os.environ["SENTRYMESH_API_KEY"] = KEY
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    srv = uvicorn.Server(uvicorn.Config(backend.app, host="127.0.0.1", port=port, log_level="warning"))
    t = threading.Thread(target=srv.run, daemon=True)
    t.start()
    assert wait_for(lambda: srv.started)
    yield f"http://127.0.0.1:{port}"
    srv.should_exit = True
    t.join(timeout=5)
    os.environ.pop("SENTRYMESH_API_KEY", None)


def pub(server, tmp_path, **kw):
    kw.setdefault("heartbeat_interval_s", 0)
    kw.setdefault("probe_min_s", 0.1)
    kw.setdefault("probe_max_s", 0.2)
    return CVEventPublisher(server, api_key=KEY, spool_path=str(tmp_path / "unsent.jsonl"),
                            node_id="cam_e2e", retry_delays=(0.05,), **kw)


def cv_events(server):
    return json.loads(get(server + "/events?source=cv&limit=500")[2])


def test_alert_with_snapshot_appears_on_backend(server, tmp_path):
    cv2 = pytest.importorskip("cv2")
    np = pytest.importorskip("numpy")
    snap = tmp_path / "f.jpg"
    cv2.imwrite(str(snap), np.full((720, 1280, 3), 90, np.uint8))
    p = pub(server, tmp_path)
    assert p.check_backend()[0]
    p.publish_alert(track_id=5, reason="CROSSED INTO RESTRICTED AREA", person_confidence=0.93,
                    mode="both", dwell_seconds=1.2, snapshot_path=str(snap), source_name="e2e")
    assert p.flush() and p.stats["sent"] == 1
    row = next(e for e in cv_events(server) if e["node_id"] == "cam_e2e")
    assert (row["class"], row["source"], row["confidence"]) == ("perimeter_breach", "cv", 0.9)
    assert row["metadata"]["track_id"] == 5 and row["has_snapshot"] is True
    status, headers, body = get(f"{server}/events/{row['id']}/snapshot")
    assert status == 200 and headers["Content-Type"] == "image/jpeg" and body.startswith(b"\xff\xd8\xff")
    nodes = json.loads(get(server + "/nodes")[2])
    assert "cam_e2e" not in {n["node_id"] for n in nodes}  # isolation holds end to end
    p.close()


def test_replayed_duplicates_are_stored_once(server, tmp_path):
    p0 = pub(server, tmp_path)
    ev = p0.build_event(track_id=42, reason="CLIMBING WALL")
    p0.close()
    line = json.dumps(ev)
    (tmp_path / "unsent.jsonl").write_text(line + "\n" + line + "\n")  # same event_uid twice
    before = len([e for e in cv_events(server) if e["event_uid"] == ev["event_uid"]])
    p = pub(server, tmp_path)  # starts with a spool -> replays immediately
    assert wait_for(lambda: p.spool_count() == 0)
    rows = [e for e in cv_events(server) if e["event_uid"] == ev["event_uid"]]
    assert before == 0 and len(rows) == 1
    assert rows[0]["metadata"]["replayed"] is True
    assert p.stats["replayed"] == 2  # both accepted (201, then 200 duplicate)
    p.close()


def test_wrong_key_is_reported_and_spooled(server, tmp_path):
    p = CVEventPublisher(server, api_key="wrong", spool_path=str(tmp_path / "u.jsonl"), node_id="cam_bad",
                         heartbeat_interval_s=0, auth_probe_s=60, retry_delays=(0.05,))
    ok, msg = p.check_backend()
    assert not ok and "rejected the API key" in msg
    p.publish_alert(track_id=1, reason="CLIMBING WALL")
    assert p.flush() and p.spool_count() == 1
    assert not any(e["node_id"] == "cam_bad" for e in cv_events(server))
    p.close()


def test_heartbeat_marks_camera_online(server, tmp_path):
    p = pub(server, tmp_path, heartbeat_interval_s=0.1)
    p.set_status(fps=11.5, source_name="e2e-cam")
    def seen():
        cams = json.loads(get(server + "/health")[2])["cv_nodes"]
        return any(c["node_id"] == "cam_e2e" and c.get("fps") == 11.5 for c in cams)
    assert wait_for(seen)
    p.close()
