"""Runs the real cv/movement_analysis.py (headless) on a generated video with a scripted fake detector.

Real: movement_analysis.py, camera_source.py, event_publisher.py, a video file, a calibration file, the backend.
Fake: ultralytics/YOLO (FAKE_ULTRALYTICS below, written into the temporary folder) - it scripts one person walking
across the fence. This file is self-contained: no helper files are needed."""
import glob
import json
import os
import shutil
import socket
import subprocess
import sys
import time

import pytest

cv2 = pytest.importorskip("cv2")
np = pytest.importorskip("numpy")

CV_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FAKE_ULTRALYTICS = '"""Stand-in for `ultralytics` so movement_analysis.py can run in tests without YOLO or a model.\n\nFAKE_PERSON=cross (default): one person (track id 1, confidence 0.87) walks down the picture from the OUTSIDE of a\nhorizontal fence at y=180 to the restricted side. FAKE_PERSON=none: nobody is ever detected."""\nimport os\n\nimport numpy as np\n\n\nclass _T:\n    def __init__(self, a):\n        self.a = np.asarray(a)\n\n    def cpu(self):\n        return self\n\n    def numpy(self):\n        return self.a\n\n    def int(self):\n        return _T(self.a.astype(int))\n\n    def tolist(self):\n        return self.a.tolist()\n\n\nclass _Boxes:\n    def __init__(self, xyxy, ids, conf):\n        self.xyxy, self.id, self.conf = _T(xyxy), _T(ids), _T(conf)\n\n\nclass _Result:\n    def __init__(self, boxes=None):\n        self.boxes = boxes\n\n\nclass YOLO:\n    def __init__(self, path, task=None):\n        self.n = 0\n\n    def predict(self, *a, **k):\n        return []\n\n    def track(self, frame, **k):\n        i, self.n = self.n, self.n + 1\n        if os.environ.get("FAKE_PERSON", "cross") == "none":\n            return [_Result(None)]\n        y2 = min(130 + 3 * i, 300)\n        return [_Result(_Boxes([[300, y2 - 120, 340, y2]], [1], [0.87]))]\n'
CALIB = {"frame_size": [640, 360], "mode": "both", "fence_base": [[100, 180], [540, 180]],
         "restricted_side_point": [320, 300], "strip_width_px": 120, "wall_top": None, "created": "test"}


@pytest.fixture
def work(tmp_path):
    for f in ("movement_analysis.py", "camera_source.py", "event_publisher.py"):
        shutil.copy(os.path.join(CV_DIR, f), tmp_path / f)
    # The stand-in goes in the SCRIPT's own folder (always first on sys.path), so it wins even when the real
    # ultralytics is installed in the venv. The tests must never load YOLO or a model.
    (tmp_path / "ultralytics.py").write_text(FAKE_ULTRALYTICS, encoding="utf-8")
    os.makedirs(tmp_path / "yolo26n-pose_openvino_model")
    (tmp_path / "perimeter_calibration.json").write_text(json.dumps(CALIB))
    vw = cv2.VideoWriter(str(tmp_path / "clip.avi"), cv2.VideoWriter_fourcc(*"MJPG"), 25.0, (640, 360))
    assert vw.isOpened()
    for i in range(80):
        vw.write(np.full((360, 640, 3), 60 + i, np.uint8))
    vw.release()
    return tmp_path


def run(work, *extra, person="cross", env_extra=None):
    env = {**os.environ, "FAKE_PERSON": person, "PYTHONIOENCODING": "utf-8"}
    env.pop("SENTRYMESH_API_KEY", None)
    env.pop("SENTRYMESH_BACKEND_URL", None)
    env.update(env_extra or {})
    p = subprocess.run([sys.executable, "movement_analysis.py", "--source", "clip.avi", "--headless", *extra],
                       cwd=work, env=env, capture_output=True, text=True, timeout=120)
    assert p.returncode == 0, p.stdout + p.stderr
    assert "OpenVINO" not in p.stdout, "the real ultralytics was loaded instead of tests/fakes/ultralytics.py"
    return p.stdout


def spool_lines(work):
    f = work / "logs" / "unsent_alerts.jsonl"
    return [json.loads(l) for l in f.read_text().splitlines() if l.strip()] if f.exists() else []


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def wait_for(cond, timeout=8.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.05)
    return False


def test_without_backend_flag_behaviour_is_unchanged(work):
    out = run(work)
    assert "[ALERT] Person 1: CROSSED INTO RESTRICTED AREA" in out
    assert "no --backend-url" in out and "[cv-pub] sent=" not in out
    snaps = glob.glob(str(work / "logs" / "alerts" / "*_id1_crossed_??????.jpg"))
    assert len(snaps) == 1  # snapshot still written, now with a time suffix
    assert glob.glob(str(work / "logs" / "monitoring_*.csv"))
    assert not (work / "logs" / "unsent_alerts.jsonl").exists()


def test_print_events_dry_run(work):
    out = run(work, "--print-events", "--node-id", "cam_dry")
    line = next(l for l in out.splitlines() if l.startswith("[cv-pub] event (not sent): "))
    ev = json.loads(line.split(": ", 1)[1])
    assert (ev["node_id"], ev["class"], ev["source"]) == ("cam_dry", "perimeter_breach", "cv")
    assert ev["reason"] == "CROSSED INTO RESTRICTED AREA" and ev["confidence"] == 0.90
    m = ev["metadata"]
    assert m["person_confidence"] == 0.87 and m["track_id"] == 1 and m["mode"] == "both"
    assert m["source_name"] == "clip.avi" and m["dwell_seconds"] >= 0
    assert os.path.isfile(ev["snapshot_path"])
    assert not (work / "logs" / "unsent_alerts.jsonl").exists()  # nothing sent, nothing spooled


def test_alert_reaches_backend_with_snapshot(work, live_backend):
    out = run(work, "--backend-url", live_backend.url, "--api-key", live_backend.key, "--node-id", "cam_mv")
    assert "(auth ok)" in out and "[cv-pub] sent=1 spooled=0 rejected=0" in out
    (row,) = live_backend.events("cam_mv")
    assert row["reason"] == "CROSSED INTO RESTRICTED AREA" and row["confidence"] == 0.90
    m = row["metadata"]
    assert m["person_confidence"] == 0.87 and m["mode"] == "both" and m["source_name"] == "clip.avi"
    assert "replayed" not in m and "snapshot_path" not in m
    status, headers, body = live_backend.get(f"/events/{row['id']}/snapshot")
    assert status == 200 and headers["Content-Type"] == "image/jpeg" and body.startswith(b"\xff\xd8\xff")
    assert "cam_mv" not in {n["node_id"] for n in json.loads(live_backend.get("/nodes")[2])}
    cams = {c["node_id"]: c for c in json.loads(live_backend.get("/health")[2])["cv_nodes"]}
    assert cams["cam_mv"]["status"] == "online"


def test_backend_down_spools_and_next_run_replays(work, live_backend):
    dead = f"http://127.0.0.1:{free_port()}"
    out = run(work, "--backend-url", dead, "--node-id", "cam_replay")
    assert "WARNING: cannot reach backend" in out and "Monitoring continues" in out
    (spooled,) = spool_lines(work)
    assert spooled["node_id"] == "cam_replay" and spooled["metadata"]["track_id"] == 1
    assert live_backend.events("cam_replay") == []

    # Next run: nobody in view, backend reachable -> the spool from the previous run is replayed on startup.
    out2 = run(work, "--backend-url", live_backend.url, "--api-key", live_backend.key,
               "--node-id", "cam_replay", person="none")
    assert "replaying 1 spooled" in out2 or "sent=1" in out2
    assert wait_for(lambda: len(live_backend.events("cam_replay")) == 1)
    (row,) = live_backend.events("cam_replay")
    assert row["event_uid"] == spooled["event_uid"] and row["metadata"]["replayed"] is True
    assert row["has_snapshot"] is True  # snapshot file from the first run was still on disk
    assert spool_lines(work) == []


def test_wrong_key_warns_at_startup_and_spools(work, live_backend):
    out = run(work, "--backend-url", live_backend.url, "--api-key", "nope", "--node-id", "cam_badkey")
    assert "rejected the API key" in out
    assert len(spool_lines(work)) == 1
    assert live_backend.events("cam_badkey") == []


def test_backend_url_from_environment(work, live_backend):
    out = run(work, "--api-key", live_backend.key, "--node-id", "cam_env",
              env_extra={"SENTRYMESH_BACKEND_URL": live_backend.url})
    assert "(auth ok)" in out
    assert len(live_backend.events("cam_env")) == 1