"""Camera verification (fusion.py): the link rule between sensor alerts (MQTT) and CV Camera events (POST /alerts).

Each test uses its own node/camera ids and a fake receive clock, so tests never link to each other's events."""
import json
import uuid
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

import app as backend
import db
import fusion

KEY = "test-key-123"
H = {"X-SentryMesh-Key": KEY}


@pytest.fixture(scope="module")
def client():
    with TestClient(backend.app, client=("127.0.0.1", 50000)) as c:
        yield c


@pytest.fixture(autouse=True)
def key(monkeypatch, tmp_path):
    monkeypatch.setenv("SENTRYMESH_API_KEY", KEY)
    monkeypatch.setenv("SENTRYMESH_SNAPSHOT_DIR", str(tmp_path))


@pytest.fixture
def setup(monkeypatch):
    """Unique node + camera covering it, and a controllable receive clock. Returns (node, cam, clock)."""
    tag = uuid.uuid4().hex[:6]
    node, cam = f"node_{tag}", f"cam_{tag}"
    monkeypatch.setattr(fusion, "CAMERA_MAP", {cam: [node], f"cam_other_{tag}": [f"node_other_{tag}"]})
    clock = {"t": 2_000_000_000.0}
    monkeypatch.setattr(backend, "now_ts", lambda: clock["t"])
    return node, cam, clock


def sensor(node, cls="walk_run", verified=False, **extra):
    """Deliver a sensor alert through the real MQTT handler; returns the stored row."""
    body = {"node_id": node, "timestamp": "2026-12-17T10:00:00+00:00", "class": cls, "confidence": 0.71,
            "verified": verified, "threat": 0.9, **extra}
    backend.handle_alert(SimpleNamespace(payload=json.dumps(body).encode(), topic=f"sentrymesh/{node}/alert"))
    with backend.lock:
        return backend.conn.execute("SELECT id FROM events WHERE node_id = ? ORDER BY id DESC LIMIT 1",
                                    (node,)).fetchone()[0]


def cv(client, cam, reason="CROSSED INTO RESTRICTED AREA", conf=0.9):
    p = {"node_id": cam, "timestamp": "2026-12-17T10:00:00+00:00", "class": "perimeter_breach", "source": "cv",
         "reason": reason, "confidence": conf, "event_uid": uuid.uuid4().hex}
    r = client.post("/alerts", json=p, headers=H)
    assert r.status_code == 201
    return r.json()["id"]


def row(event_id):
    with backend.lock:
        return db.get_event(backend.conn, event_id)


def assert_linked(sid, cid, reason):
    s, c = row(sid), row(cid)
    assert s["verified"] == 1 and s["cv_agreement"] == "agreed"
    assert s["cv_event_id"] == cid and s["cv_reason"] == reason and s["cv_confidence"] == c["confidence"]
    assert s["cv_node_id"] == c["node_id"] and s["cv_received_at"] == c["received_at"]
    assert sid in c["linked_event_ids"]                      # stored both ways


def assert_not_linked(sid, agreement):
    s = row(sid)
    assert s["verified"] == 0 and s["cv_event_id"] is None and s["cv_agreement"] == agreement


# ------------------------------------------------------------ link rule, both orders
def test_sensor_first_then_cv_within_window_links(client, setup):
    node, cam, clock = setup
    sid = sensor(node)
    assert_not_linked(sid, "no_cv_event")
    clock["t"] += 9.5
    cid = cv(client, cam)
    assert_linked(sid, cid, "CROSSED INTO RESTRICTED AREA")


def test_cv_first_then_sensor_within_window_links(client, setup):
    node, cam, clock = setup
    cid = cv(client, cam, reason="APPEARED IN LANDING STRIP (possible wall climb)")
    clock["t"] += 10.0                                       # the edge of the window still links
    sid = sensor(node)
    assert_linked(sid, cid, "APPEARED IN LANDING STRIP (possible wall climb)")


@pytest.mark.parametrize("cv_first", [True, False])
def test_outside_window_does_not_link(client, setup, cv_first):
    node, cam, clock = setup
    if cv_first:
        cv(client, cam); clock["t"] += 10.5; sid = sensor(node)
    else:
        sid = sensor(node); clock["t"] += 10.5; cv(client, cam)
    assert_not_linked(sid, "no_cv_event")


def test_wrong_camera_does_not_link(client, setup):
    node, cam, clock = setup
    sid = sensor(node)
    cv(client, f"cam_other_{cam[4:]}")                       # covers a different node
    cv(client, "cam_unmapped_xyz")                           # in no camera map
    assert_not_linked(sid, "no_cv_event")


def test_node_without_camera_is_no_camera(client, setup):
    sid = sensor("node_nocam_" + uuid.uuid4().hex[:4])
    assert_not_linked(sid, "no_camera")


@pytest.mark.parametrize("cls", ["digging", "vehicle", "normal_noise"])
def test_non_visual_classes_never_link(client, setup, cls):
    node, cam, clock = setup
    cv(client, cam, reason="CLIMBING WALL")
    sid = sensor(node, cls=cls)
    cv(client, cam)
    assert_not_linked(sid, "not_visual")


def test_climbing_needs_a_climb_reason(client, setup):
    node, cam, clock = setup
    sid = sensor(node, cls="climbing_cutting")
    cv(client, cam, reason="CROSSED INTO RESTRICTED AREA")   # a person, but not climbing
    assert_not_linked(sid, "no_cv_event")
    cid = cv(client, cam, reason="CLIMBING WALL")
    assert_linked(sid, cid, "CLIMBING WALL")


def test_sensor_links_to_closest_cv_event_and_only_once(client, setup):
    node, cam, clock = setup
    far = cv(client, cam)
    clock["t"] += 6
    near = cv(client, cam)
    clock["t"] += 1
    sid = sensor(node)
    assert_linked(sid, near, "CROSSED INTO RESTRICTED AREA")
    assert sid not in row(far)["linked_event_ids"]
    later = cv(client, cam)                                  # already linked: unchanged
    assert row(sid)["cv_event_id"] == near and row(later)["linked_event_ids"] == []


def test_one_cv_event_verifies_several_sensor_alerts(client, setup):
    node, cam, clock = setup
    a = sensor(node)
    b = sensor(node, cls="climbing_cutting")
    cid = cv(client, cam, reason="CLIMBING WALL")
    assert_linked(a, cid, "CLIMBING WALL")
    assert_linked(b, cid, "CLIMBING WALL")
    assert row(cid)["linked_event_ids"] == [a, b]


# ------------------------------------------------------------ verified only with a link
def test_real_node_verified_flag_is_ignored(client, setup):
    node, cam, clock = setup
    sid = sensor(node, verified=True)                        # e.g. fake_node.py / ml_node.py --verified
    assert_not_linked(sid, "no_cv_event")


def test_simulated_node_keeps_its_flag_and_is_never_linked(client, setup, monkeypatch):
    node, cam, clock = setup
    sim = "sim_" + uuid.uuid4().hex[:4]
    monkeypatch.setattr(fusion, "CAMERA_MAP", {cam: [node, sim]})
    v = row(sensor(sim, verified=True))
    u = row(sensor(sim, verified=False))
    assert (v["verified"], v["cv_agreement"], v["cv_event_id"]) == (1, "simulated", None)
    cv(client, cam)
    assert (row(u["id"])["verified"], row(u["id"])["cv_event_id"]) == (0, None)


def test_no_real_sensor_alert_is_verified_without_a_link(client):
    with backend.lock:
        rows = [db._format_event(r) for r in backend.conn.execute("SELECT * FROM events WHERE source = 'iot'")]
    assert rows
    for r in rows:
        fusion.check_verified_invariant(r)
        if r["verified"] and not fusion.is_simulated(r["node_id"]):
            assert r["cv_event_id"] is not None


def test_invariant_check_raises():
    with pytest.raises(RuntimeError):
        fusion.check_verified_invariant({"id": 1, "node_id": "node_01", "source": "iot", "verified": 1,
                                         "cv_event_id": None})
    fusion.check_verified_invariant({"id": 2, "node_id": "sim_02", "source": "iot", "verified": 1, "cv_event_id": None})


def test_db_insert_never_verifies_a_real_node(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "x.db")
    conn = db.connect(); db.init(conn)
    rid = db.insert_event(conn, "node_01", "2026-12-17T10:00:00+00:00", "walk_run", 0.8, True)
    sid = db.insert_event(conn, "sim_02", "2026-12-17T10:00:00+00:00", "walk_run", 0.8, True)
    assert db.get_event(conn, rid)["verified"] == 0 and db.get_event(conn, sid)["verified"] == 1


def test_migration_resets_old_unlinked_verified_rows(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "old.db")
    conn = db.connect()
    conn.execute("""CREATE TABLE events (id INTEGER PRIMARY KEY AUTOINCREMENT, node_id TEXT NOT NULL,
                    timestamp TEXT NOT NULL, class TEXT NOT NULL, confidence REAL NOT NULL, verified INTEGER NOT NULL,
                    received_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)""")
    conn.execute("INSERT INTO events (node_id, timestamp, class, confidence, verified) VALUES "
                 "('node_01','t','walk_run',0.9,1), ('sim_03','t','walk_run',0.9,1)")
    conn.commit()
    db.init(conn)
    got = {r["node_id"]: r["verified"] for r in conn.execute("SELECT node_id, verified FROM events")}
    assert got == {"node_01": 0, "sim_03": 1}


# ------------------------------------------------------------ confidence breakdown fields + push
def test_bridge_fields_stored_and_bad_values_dropped(client, setup):
    node, cam, clock = setup
    good = row(sensor(node, consistency=0.8, group="Person", group_conf=0.74))
    assert (good["consistency"], good["group"], good["group_conf"]) == (0.8, "person", 0.74)
    bad = row(sensor(node, consistency=3, group=["x"], group_conf="n/a"))
    assert (bad["consistency"], bad["group"], bad["group_conf"]) == (None, None, None)
    old = row(sensor(node))                                  # old bridge: fields absent
    assert old["consistency"] is None and old["confidence"] == 0.71


def test_cv_link_is_pushed_as_alert_update(client, setup):
    node, cam, clock = setup
    sid = sensor(node)
    with client.websocket_connect("/ws/alerts") as ws:
        ws.receive_json()                                    # snapshot
        cid = cv(client, cam)
        msgs = [ws.receive_json() for _ in range(2)]
    alert = next(m for m in msgs if m["type"] == "alert")
    update = next(m for m in msgs if m["type"] == "alert_update")
    assert alert["data"]["id"] == cid and alert["data"]["linked_event_ids"] == [sid]
    assert update["data"]["id"] == sid and update["data"]["verified"] == 1 and update["data"]["cv_event_id"] == cid


def test_fusion_endpoint(client):
    r = client.get("/fusion").json()
    assert r["link_window_s"] == 10.0
    assert set(r["not_visual_classes"]) == {"normal_noise", "vehicle", "digging"}


def test_default_camera_map_file():
    assert fusion.load_camera_map(fusion.DEFAULT_MAP_PATH) == {"cam_01": ["node_01"]}
