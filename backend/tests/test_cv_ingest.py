import base64
import uuid

import pytest
from fastapi.testclient import TestClient

import app as backend

KEY = "test-key-123"
# Smallest thing that passes the JPEG magic-byte check (the backend never decodes the image).
JPEG_B64 = base64.b64encode(b"\xff\xd8\xff\xe0" + b"\x00" * 64 + b"\xff\xd9").decode()


def payload(**over):
    p = {
        "node_id": "cam_01",
        "timestamp": "2026-12-16T10:15:00+00:00",
        "class": "perimeter_breach",
        "source": "cv",
        "reason": "Crossed fence line",
        "confidence": 0.82,
        "verified": False,
        "metadata": {"track_id": 3, "mode": "line"},
        "event_uid": uuid.uuid4().hex,
    }
    p.update(over)
    return p


@pytest.fixture(scope="module")
def client():
    with TestClient(backend.app, client=("127.0.0.1", 50000)) as c:
        yield c


@pytest.fixture
def keyed(monkeypatch):
    monkeypatch.setenv("SENTRYMESH_API_KEY", KEY)
    return {"X-SentryMesh-Key": KEY}


def test_new_alert_201_then_duplicate_200(client, keyed):
    p = payload()
    r1 = client.post("/alerts", json=p, headers=keyed)
    assert r1.status_code == 201
    assert r1.json()["duplicate"] is False
    r2 = client.post("/alerts", json=p, headers=keyed)
    assert r2.status_code == 200
    assert r2.json() == {"id": r1.json()["id"], "duplicate": True}


def test_stored_fields_and_no_node_created(client, keyed):
    p = payload(node_id="cam_isolated")
    eid = client.post("/alerts", json=p, headers=keyed).json()["id"]
    with backend.lock:
        row = backend.db.get_event(backend.conn, eid)
        node = backend.db.get_node(backend.conn, "cam_isolated")
    assert row["source"] == "cv" and row["class"] == "perimeter_breach"
    assert row["reason"] == "Crossed fence line"
    assert row["metadata"] == {"track_id": 3, "mode": "line"}
    assert row["has_snapshot"] is False
    assert node is None  # CV events never register a sensor node


def test_missing_key_401_wrong_key_403(client, keyed):
    assert client.post("/alerts", json=payload()).status_code == 401
    assert client.post("/alerts", json=payload(), headers={"X-SentryMesh-Key": "nope"}).status_code == 403


def test_non_ascii_key_does_not_crash(client, keyed):
    r = client.post("/alerts", json=payload(), headers={"X-SentryMesh-Key": "k\u00e9y".encode("latin-1")})
    assert r.status_code == 403


def test_key_unset_rejects_non_loopback(monkeypatch):
    monkeypatch.delenv("SENTRYMESH_API_KEY", raising=False)
    with TestClient(backend.app, client=("192.168.1.50", 5555)) as lan:
        r = lan.post("/alerts", json=payload())
    assert r.status_code == 403
    assert "SENTRYMESH_API_KEY" in r.json()["detail"]


def test_key_unset_allows_loopback(client, monkeypatch):
    monkeypatch.delenv("SENTRYMESH_API_KEY", raising=False)
    assert client.post("/alerts", json=payload()).status_code == 201


def test_ingest_check(client, keyed):
    assert client.get("/ingest/check").status_code == 401
    assert client.get("/ingest/check", headers={"X-SentryMesh-Key": "bad"}).status_code == 403
    r = client.get("/ingest/check", headers=keyed)
    assert r.status_code == 200 and r.json() == {"ok": True, "auth": "key"}


def test_oversized_metadata_422(client, keyed):
    r = client.post("/alerts", json=payload(metadata={"blob": "x" * 5000}), headers=keyed)
    assert r.status_code == 422


@pytest.mark.parametrize("over", [
    {"timestamp": "2026-12-16T10:15:00"},        # naive timestamp
    {"class": "walk_run"},                       # wrong class
    {"source": "iot"},                           # wrong source
    {"confidence": 1.5},
    {"reason": ""},
    {"reason": "r" * 121},
    {"node_id": "bad node!"},
    {"snapshot_b64": base64.b64encode(b"not a jpeg").decode()},
    {"snapshot_b64": "%%%not-base64%%%"},
])
def test_invalid_payloads_422(client, keyed, over):
    assert client.post("/alerts", json=payload(**over), headers=keyed).status_code == 422


def test_malformed_json_422(client, keyed):
    r = client.post("/alerts", content=b"{not json", headers={**keyed, "Content-Type": "application/json"})
    assert r.status_code == 422


def test_oversized_body_413(client, keyed):
    r = client.post("/alerts", content=b" " * 3_100_000, headers={**keyed, "Content-Type": "application/json"})
    assert r.status_code == 413


def test_snapshot_saved_to_disk(client, keyed, tmp_path, monkeypatch):
    monkeypatch.setenv("SENTRYMESH_SNAPSHOT_DIR", str(tmp_path))
    r = client.post("/alerts", json=payload(snapshot_b64=JPEG_B64), headers=keyed)
    assert r.status_code == 201
    f = tmp_path / f"{r.json()['id']}.jpg"
    assert f.read_bytes().startswith(b"\xff\xd8\xff")
    with backend.lock:
        assert backend.db.get_event(backend.conn, r.json()["id"])["has_snapshot"] is True


def test_health_counts_cv_separately(client, keyed):
    before = client.get("/health").json()
    client.post("/alerts", json=payload(), headers=keyed)
    client.post("/alerts", json=payload(confidence=9), headers=keyed)
    after = client.get("/health").json()
    assert after["cv_stored"] == before["cv_stored"] + 1
    assert after["cv_rejected"] == before["cv_rejected"] + 1
    assert after["received"] == before["received"]  # MQTT counters untouched


def test_websocket_receives_alert_but_not_duplicate(client, keyed):
    p = payload(reason="ws test")
    with client.websocket_connect("/ws/alerts") as ws:
        assert ws.receive_json()["type"] == "snapshot"
        r = client.post("/alerts", json=p, headers=keyed)
        msg = ws.receive_json()
        assert msg["type"] == "alert"
        assert msg["data"]["id"] == r.json()["id"]
        assert msg["data"]["source"] == "cv" and msg["data"]["reason"] == "ws test"
        client.post("/alerts", json=p, headers=keyed)  # duplicate: no second broadcast
        ws.send_text("ping")
        assert ws.receive_text() == "pong"
