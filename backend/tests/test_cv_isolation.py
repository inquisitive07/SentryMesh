import base64
import sqlite3
import time
import uuid

import pytest
from fastapi.testclient import TestClient

import app as backend
import db

KEY = "test-key-123"
H = {"X-SentryMesh-Key": KEY}
JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 64 + b"\xff\xd9"
JPEG_B64 = base64.b64encode(JPEG).decode()


def cv(**over):
    p = {"node_id": "cam_iso", "timestamp": "2026-12-16T10:15:00+00:00", "class": "perimeter_breach",
         "source": "cv", "reason": "Crossed fence line", "confidence": 0.8, "event_uid": uuid.uuid4().hex}
    p.update(over)
    return p


def iot_event(node="node_01", cls="walk_run"):
    with backend.lock:
        return db.insert_event(backend.conn, node, "2026-12-16T10:00:00+00:00", cls, 0.9, True)


@pytest.fixture(scope="module")
def client():
    with TestClient(backend.app, client=("127.0.0.1", 50000)) as c:
        yield c


@pytest.fixture(autouse=True)
def key(monkeypatch, tmp_path):
    monkeypatch.setenv("SENTRYMESH_API_KEY", KEY)
    monkeypatch.setenv("SENTRYMESH_SNAPSHOT_DIR", str(tmp_path))


# ------------------------------------------------------------ isolation
def test_cv_alert_leaves_nodes_and_default_analytics_unchanged(client):
    iot_event()
    nodes0 = client.get("/nodes").json()
    health0 = client.get("/health").json()
    sum0 = client.get("/analytics/summary").json()
    ts0 = client.get("/analytics/timeseries?hours=2&bucket=hour").json()

    assert client.post("/alerts", json=cv(), headers=H).status_code == 201

    assert client.get("/nodes").json() == nodes0
    assert "cam_iso" not in {n["node_id"] for n in client.get("/nodes").json()}
    h1 = client.get("/health").json()
    assert (h1["nodes_total"], h1["nodes_online"]) == (health0["nodes_total"], health0["nodes_online"])
    assert client.get("/analytics/summary").json() == sum0
    assert client.get("/analytics/timeseries?hours=2&bucket=hour").json() == ts0


def test_events_source_filter_and_total_count(client):
    iot_event("node_src")
    eid = client.post("/alerts", json=cv(node_id="cam_src"), headers=H).json()["id"]
    cv_rows = client.get("/events?source=cv&limit=500")
    assert cv_rows.status_code == 200
    assert all(r["source"] == "cv" for r in cv_rows.json())
    assert eid in {r["id"] for r in cv_rows.json()}
    assert int(cv_rows.headers["X-Total-Count"]) == len(cv_rows.json())
    iot_rows = client.get("/events?source=iot&limit=500").json()
    assert iot_rows and all(r["source"] == "iot" for r in iot_rows)
    all_rows = client.get("/events?limit=500").json()  # default = all
    assert {r["source"] for r in all_rows} == {"iot", "cv"}
    assert client.get("/events?source=bogus").status_code == 422


def test_analytics_source_cv_and_all(client):
    client.post("/alerts", json=cv(node_id="cam_an"), headers=H)
    s_cv = client.get("/analytics/summary?source=cv").json()
    assert set(s_cv["by_class"]) == {"perimeter_breach"} and s_cv["by_class"]["perimeter_breach"] >= 1
    s_all = client.get("/analytics/summary?source=all").json()
    assert "perimeter_breach" in s_all["by_class"] and "walk_run" in s_all["by_class"]
    s_iot = client.get("/analytics/summary").json()
    assert "perimeter_breach" not in s_iot["by_class"]
    assert s_all["total"] == s_iot["total"] + s_cv["total"]
    ts = client.get("/analytics/timeseries?hours=2&bucket=hour&source=cv").json()
    assert sum(p["total"] for p in ts["points"]) >= 1
    assert all(set(p["by_class"]) == {"perimeter_breach"} for p in ts["points"])


def test_backfill_and_cleanup_ignore_cv():
    c = sqlite3.connect(":memory:")
    c.row_factory = sqlite3.Row
    db.init(c)
    db.insert_event(c, "node_a", "t", "walk_run", 0.9, True)
    db.insert_event(c, "cam_x", "t", "perimeter_breach", 0.8, False, source="cv", reason="r")
    c.execute("INSERT INTO nodes (node_id, status, first_seen) VALUES ('cam_x', 'offline', 'x')")  # old bad backfill
    c.commit()
    db.init(c)  # simulated restart
    assert [r["node_id"] for r in c.execute("SELECT node_id FROM nodes")] == ["node_a"]
    assert [n["node_id"] for n in db.list_nodes(c)] == ["node_a"]


def test_list_nodes_alert_count_is_sensor_only():
    c = sqlite3.connect(":memory:")
    c.row_factory = sqlite3.Row
    db.init(c)
    db.set_node(c, "node_a", "2026-12-16T10:00:00Z", "online")
    db.insert_event(c, "node_a", "t", "walk_run", 0.9, True)
    db.insert_event(c, "node_a", "t", "perimeter_breach", 0.8, False, source="cv", reason="r")
    assert db.list_nodes(c)[0]["alert_count"] == 1


# ------------------------------------------------------------ snapshots
def test_snapshot_served_as_jpeg(client):
    eid = client.post("/alerts", json=cv(snapshot_b64=JPEG_B64), headers=H).json()["id"]
    r = client.get(f"/events/{eid}/snapshot")
    assert r.status_code == 200
    assert r.headers["content-type"] == "image/jpeg"
    assert r.content == JPEG
    row = next(x for x in client.get("/events?source=cv&limit=500").json() if x["id"] == eid)
    assert row["has_snapshot"] is True and "snapshot_path" not in row


def test_snapshot_404s(client, tmp_path):
    no_snap = client.post("/alerts", json=cv(), headers=H).json()["id"]
    assert client.get(f"/events/{no_snap}/snapshot").status_code == 404
    assert client.get("/events/99999999/snapshot").status_code == 404
    eid = client.post("/alerts", json=cv(snapshot_b64=JPEG_B64), headers=H).json()["id"]
    (tmp_path / f"{eid}.jpg").unlink()  # file lost from disk
    assert client.get(f"/events/{eid}/snapshot").status_code == 404


def test_snapshot_path_traversal_blocked(client):
    eid = client.post("/alerts", json=cv(), headers=H).json()["id"]
    with backend.lock:
        db.set_snapshot_path(backend.conn, eid, "../../etc/passwd")
    assert client.get(f"/events/{eid}/snapshot").status_code == 404


# ------------------------------------------------------------ CV link status
def test_heartbeat_auth_and_validation(client):
    body = {"node_id": "cam_hb", "fps": 14.5, "spooled": 0, "source_name": "phone"}
    assert client.post("/cv/heartbeat", json=body).status_code == 401
    assert client.post("/cv/heartbeat", json=body, headers={"X-SentryMesh-Key": "x"}).status_code == 403
    assert client.post("/cv/heartbeat", json={"node_id": "bad id"}, headers=H).status_code == 422
    assert client.post("/cv/heartbeat", json={**body, "fps": -1}, headers=H).status_code == 422
    r = client.post("/cv/heartbeat", json=body, headers=H)
    assert r.status_code == 200 and r.json() == {"ok": True, "status": "online"}


def test_heartbeat_shows_in_health_not_nodes(client):
    client.post("/cv/heartbeat", json={"node_id": "cam_hb2", "fps": 12, "spooled": 3}, headers=H)
    cams = {c["node_id"]: c for c in client.get("/health").json()["cv_nodes"]}
    assert cams["cam_hb2"]["status"] == "online" and cams["cam_hb2"]["spooled"] == 3
    assert not any(k.startswith("_") for k in cams["cam_hb2"])
    assert "cam_hb2" not in {n["node_id"] for n in client.get("/nodes").json()}


def test_cv_alert_marks_camera_online(client):
    client.post("/alerts", json=cv(node_id="cam_alive"), headers=H)
    cams = {c["node_id"]: c for c in client.get("/health").json()["cv_nodes"]}
    assert cams["cam_alive"]["status"] == "online"


def test_stale_camera_goes_offline_and_broadcasts(client):
    client.post("/cv/heartbeat", json={"node_id": "cam_stale"}, headers=H)
    with client.websocket_connect("/ws/alerts") as ws:
        snap = ws.receive_json()
        assert snap["type"] == "snapshot" and "cv_nodes" in snap["data"]
        backend.cv_nodes["cam_stale"]["_seen"] = time.monotonic() - 10_000
        changed = backend.sweep_cv_nodes()
        assert [c["node_id"] for c in changed] == ["cam_stale"]
        assert backend.sweep_cv_nodes() == []  # only reported once
    cams = {c["node_id"]: c for c in client.get("/health").json()["cv_nodes"]}
    assert cams["cam_stale"]["status"] == "offline"
    # coming back flips it online again and is reported as a change
    cam, changed = backend.touch_cv_node("cam_stale")
    assert changed and cam["status"] == "online"


def test_websocket_gets_cv_status_on_first_contact(client):
    with client.websocket_connect("/ws/alerts") as ws:
        ws.receive_json()
        client.post("/cv/heartbeat", json={"node_id": f"cam_{uuid.uuid4().hex[:6]}"}, headers=H)
        msg = ws.receive_json()
        assert msg["type"] == "cv_status" and msg["data"]["status"] == "online"
