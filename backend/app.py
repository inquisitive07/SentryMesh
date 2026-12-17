"""FastAPI backend: MQTT ingest (alerts, heartbeats, node status) -> SQLite -> REST + WebSocket.

Run:  uvicorn app:app --reload

MQTT topics (all QoS 1):
  sentrymesh/<node_id>/alert      alert JSON (see schema.Alert)
  sentrymesh/<node_id>/heartbeat  optional JSON metadata, or an empty payload
  sentrymesh/<node_id>/status     'online' / 'offline' (retained; 'offline' is also the Last Will)

Environment variables:
  MQTT_HOST, MQTT_PORT           broker address (default localhost:1883)
  CORS_ORIGINS                   comma-separated allowed origins (default: Vite dev server)
  HEARTBEAT_TIMEOUT              seconds without contact before an online node is marked offline (default 30)
  OFFLINE_CHECK_INTERVAL         seconds between offline sweeps (default 5)
  SENTRYMESH_DB                  path to the SQLite file (default: next to db.py)
  SENTRYMESH_API_KEY             shared secret for CV HTTP ingest (header X-SentryMesh-Key). If unset, only
                                 loopback callers may POST /alerts. Start with --host 0.0.0.0 for LAN access.
  CV_HEARTBEAT_TIMEOUT           seconds without a CV alert/heartbeat before a camera shows offline (default: HEARTBEAT_TIMEOUT)
  SENTRYMESH_SNAPSHOT_DIR        where CV alert snapshots are stored (default: backend/snapshots)

CV ingest (HTTP, separate from MQTT):
  POST /alerts        edge CV alert (schema.CVAlertIn); 201 new, 200 duplicate event_uid
  GET  /ingest/check  auth preflight for the CV publisher
  POST /cv/heartbeat  CV link status (in memory only; shown as cv_nodes in /health and WS cv_status)
  GET  /events/{id}/snapshot  stored JPEG of a CV alert

Camera verification (fusion.py, camera_map.json): a sensor alert becomes verified=true ONLY when linked to a CV Camera
event (camera covers the node, receive times within +-10 s, class camera-verifiable), in either arrival order. The
updated row is pushed over the WebSocket as {"type": "alert_update", "data": <event row>}. GET /fusion shows the rules.
"""
import asyncio
import hmac
import json
import os
import sqlite3
import threading
import time
from contextlib import asynccontextmanager, suppress
from datetime import timedelta
from pathlib import Path
from typing import Literal

import paho.mqtt.client as mqtt
from fastapi import FastAPI, Header, HTTPException, Query, Request, Response, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from pydantic import ValidationError

import db
import fusion
from schema import Alert, CVAlertIn, CVHeartbeatIn, Heartbeat, IntrusionClass, parse_status

BROKER_HOST = os.getenv("MQTT_HOST", "localhost")
BROKER_PORT = int(os.getenv("MQTT_PORT", "1883"))
CORS_ORIGINS = [o.strip() for o in os.getenv(
    "CORS_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173").split(",") if o.strip()]
HEARTBEAT_TIMEOUT = float(os.getenv("HEARTBEAT_TIMEOUT", "30"))
OFFLINE_CHECK_INTERVAL = float(os.getenv("OFFLINE_CHECK_INTERVAL", "5"))
CV_HEARTBEAT_TIMEOUT = float(os.getenv("CV_HEARTBEAT_TIMEOUT", str(HEARTBEAT_TIMEOUT)))

ALERT_TOPIC = "sentrymesh/+/alert"
HEARTBEAT_TOPIC = "sentrymesh/+/heartbeat"
STATUS_TOPIC = "sentrymesh/+/status"

conn = db.connect()
db.init(conn)
lock = threading.Lock()  # sqlite connection is shared by the MQTT thread, HTTP handlers and the offline sweep
stats = {"received": 0, "stored": 0, "rejected": 0,           # alert messages (unchanged from the baseline)
         "heartbeats": 0, "status_messages": 0, "rejected_other": 0}
mqtt_state = {"connected": False}
cv_stats = {"cv_received": 0, "cv_stored": 0, "cv_rejected": 0, "cv_duplicates": 0,
            "cv_heartbeats": 0}  # HTTP CV ingest only
cv_nodes: dict[str, dict] = {}  # camera link status, in memory only; touched only on the asyncio loop
SENSOR_CLASSES = [c.value for c in IntrusionClass]
CV_CLASSES = ["perimeter_breach"]

LOOPBACK_HOSTS = {"127.0.0.1", "::1", "localhost"}
MAX_CV_BODY_BYTES = 3_000_000  # snapshot_b64 is capped at 2.1M chars by the schema; this bounds the whole request


# ------------------------------------------------------------------ WebSocket fan-out
class ConnectionManager:
    """Tracks WebSocket clients and broadcasts JSON messages to all of them (runs on the asyncio loop)."""

    def __init__(self):
        self.clients: set[WebSocket] = set()
        self._send_lock = asyncio.Lock()  # one broadcast at a time, so frames never interleave on a socket

    async def connect(self, ws: WebSocket):
        await ws.accept()
        self.clients.add(ws)

    def disconnect(self, ws: WebSocket):
        self.clients.discard(ws)

    async def broadcast(self, message: dict):
        text = json.dumps(message)
        async with self._send_lock:
            dead = []
            for ws in list(self.clients):
                try:
                    await asyncio.wait_for(ws.send_text(text), timeout=5)
                except Exception:
                    dead.append(ws)
            for ws in dead:
                self.disconnect(ws)


manager = ConnectionManager()
loop: asyncio.AbstractEventLoop | None = None  # set in lifespan; used by the MQTT thread


def now_ts() -> float:
    """Backend receive time (unix s) used by the +-10 s link rule; tests replace it."""
    return time.time()


def broadcast_threadsafe(message: dict):
    """Called from the Paho thread: hand the broadcast to the FastAPI event loop."""
    if loop is not None and loop.is_running():
        asyncio.run_coroutine_threadsafe(manager.broadcast(message), loop)


# ------------------------------------------------------------------ node tracking
def register_seen(node_id, status="online", firmware_version=None, ip=None, touch=True, piezo_health=None):
    with lock:
        node, changed = db.set_node(conn, node_id, db.utc_now_str(), status, firmware_version, ip, touch, piezo_health)
    if changed:
        broadcast_threadsafe({"type": "node_status", "data": node})
    return node


def sweep_stale():
    cutoff = (db.utc_now() - timedelta(seconds=HEARTBEAT_TIMEOUT)).strftime(db.TS_FMT)
    with lock:
        return db.mark_stale_offline(conn, cutoff)


def _cv_view(n: dict) -> dict:
    return {k: v for k, v in n.items() if not k.startswith("_")}


def touch_cv_node(node_id: str, **meta) -> tuple[dict, bool]:
    """Mark a CV camera online (alert or heartbeat). Returns (view, changed) where changed = new or was offline."""
    n = cv_nodes.get(node_id)
    changed = n is None or n["status"] != "online"
    if n is None:
        n = cv_nodes[node_id] = {"node_id": node_id, "status": "online", "last_seen": None, "source": "cv"}
    n.update({k: v for k, v in meta.items() if v is not None})
    n["status"] = "online"
    n["last_seen"] = db.utc_now_str()
    n["_seen"] = time.monotonic()
    return _cv_view(n), changed


def sweep_cv_nodes() -> list[dict]:
    """Flip cameras with no contact for CV_HEARTBEAT_TIMEOUT to offline. Returns the changed ones."""
    changed = []
    for n in cv_nodes.values():
        if n["status"] == "online" and time.monotonic() - n["_seen"] > CV_HEARTBEAT_TIMEOUT:
            n["status"] = "offline"
            changed.append(_cv_view(n))
    return changed


async def offline_watcher():
    """Backstop for nodes that vanish without a Last Will (for example a broker restart or a hung node)."""
    while True:
        await asyncio.sleep(OFFLINE_CHECK_INTERVAL)
        try:
            for node in await asyncio.to_thread(sweep_stale):
                print(f"[nodes] {node['node_id']} marked offline (no contact for {HEARTBEAT_TIMEOUT:g}s)")
                await manager.broadcast({"type": "node_status", "data": node})
            for cam in sweep_cv_nodes():
                print(f"[cv] {cam['node_id']} marked offline (no contact for {CV_HEARTBEAT_TIMEOUT:g}s)")
                await manager.broadcast({"type": "cv_status", "data": cam})
        except Exception as e:  # keep the watcher alive no matter what
            print(f"[nodes] offline sweep failed: {e}")


# ------------------------------------------------------------------ MQTT handlers
def handle_alert(msg):
    stats["received"] += 1
    try:
        alert = Alert.model_validate(json.loads(msg.payload))
    except (json.JSONDecodeError, ValidationError) as e:
        stats["rejected"] += 1
        print(f"[mqtt] rejected message on {msg.topic}: {e}")
        return
    agreement = fusion.initial_agreement(alert.node_id, alert.cls.value)
    with lock:
        # verified is kept only for simulated nodes; db.insert_event stores 0 for real nodes (see fusion.py)
        event_id = db.insert_event(conn, alert.node_id, alert.timestamp.isoformat(),
                                   alert.cls.value, alert.confidence, alert.verified, alert.threat,
                                   received_ts=now_ts(), consistency=alert.consistency, group=alert.group,
                                   group_conf=alert.group_conf, cv_agreement=agreement)
        row = db.get_event(conn, event_id)
        cv_updates = link_sensor_alert(row) if agreement == "no_cv_event" else []
        if cv_updates:
            row = db.get_event(conn, event_id)
        fusion.check_verified_invariant(row)
    stats["stored"] += 1
    thr = "" if alert.threat is None else f" threat={alert.threat:.2f}"
    link = f" VISUALLY VERIFIED by {row['cv_node_id']} event {row['cv_event_id']}" if row["cv_event_id"] else ""
    print(f"[mqtt] stored {alert.node_id} {alert.cls.value} {alert.confidence:.2f} cv={row['cv_agreement']}{thr}{link}")
    register_seen(alert.node_id, "online")                      # an alert proves the node is alive
    broadcast_threadsafe({"type": "alert", "data": row})
    for cv_row in cv_updates:
        broadcast_threadsafe({"type": "alert_update", "data": cv_row})


# ------------------------------------------------------------------ camera verification (call with `lock` held)
def link_sensor_alert(row: dict) -> list[dict]:
    """Sensor alert arrived: link it to the closest matching CV event already stored. Returns updated CV rows."""
    cameras = fusion.cameras_for(row["node_id"])
    for cv_row in db.cv_candidates(conn, cameras, row["received_ts"], fusion.LINK_WINDOW_S):
        if fusion.cv_supports(row["class"], cv_row["reason"]) and db.link_events(conn, row["id"], cv_row):
            return [db.get_event(conn, cv_row["id"])]
    return []


def link_cv_event(cv_row: dict) -> list[dict]:
    """CV event arrived: link every unlinked matching sensor alert on the nodes this camera covers.
    Returns the updated sensor rows."""
    updated = []
    nodes = fusion.nodes_for(cv_row["node_id"])
    for s in db.sensor_candidates(conn, nodes, cv_row["received_ts"], fusion.LINK_WINDOW_S):
        if fusion.cv_supports(s["class"], cv_row["reason"]) and db.link_events(conn, s["id"], cv_row):
            r = db.get_event(conn, s["id"])
            fusion.check_verified_invariant(r)
            updated.append(r)
    return updated


def handle_heartbeat(node_id, msg):
    try:
        raw = msg.payload.decode("utf-8").strip()
        hb = Heartbeat.model_validate(json.loads(raw)) if raw else Heartbeat()
    except (UnicodeDecodeError, json.JSONDecodeError, ValidationError) as e:
        stats["rejected_other"] += 1
        print(f"[mqtt] rejected heartbeat on {msg.topic}: {e}")
        return
    stats["heartbeats"] += 1
    register_seen(node_id, "online", hb.firmware_version, hb.ip, piezo_health=hb.piezo_health)


def handle_status(node_id, msg):
    stats["status_messages"] += 1
    status = parse_status(msg.payload)
    if status is None:
        stats["rejected_other"] += 1
        print(f"[mqtt] rejected status on {msg.topic}: {msg.payload!r}")
        return
    if msg.retain and status == "online":
        # A retained 'online' may be stale (the node could have died while we were down), so only register
        # unknown nodes (as offline). A live heartbeat or alert will flip the node online.
        with lock:
            created = db.ensure_node(conn, node_id, db.utc_now_str())
            node = db.get_node(conn, node_id) if created else None
        if node:
            broadcast_threadsafe({"type": "node_status", "data": node})
        return
    # Live 'online' refreshes last_seen. 'offline' (including the Last Will) keeps the previous last_seen.
    register_seen(node_id, status, touch=(status == "online"))
    print(f"[mqtt] {node_id} reported {status}")


def on_connect(client, userdata, flags, reason_code, properties=None):
    if reason_code.is_failure:
        print(f"[mqtt] connection refused: {reason_code}")
        return
    mqtt_state["connected"] = True
    print(f"[mqtt] connected ({reason_code}); subscribing to alert, heartbeat and status topics")
    client.subscribe([(ALERT_TOPIC, 1), (HEARTBEAT_TOPIC, 1), (STATUS_TOPIC, 1)])


def on_disconnect(client, userdata, flags, reason_code, properties=None):
    mqtt_state["connected"] = False
    print(f"[mqtt] disconnected ({reason_code}); the client will keep retrying")


def on_connect_fail(client, userdata):
    print(f"[mqtt] could not reach the broker at {BROKER_HOST}:{BROKER_PORT}; retrying")


def on_message(client, userdata, msg):
    parts = msg.topic.split("/")
    if len(parts) != 3 or parts[0] != "sentrymesh":
        return
    node_id, kind = parts[1], parts[2]
    try:
        if kind == "alert":
            handle_alert(msg)
        elif kind == "heartbeat":
            handle_heartbeat(node_id, msg)
        elif kind == "status":
            handle_status(node_id, msg)
    except Exception as e:  # one bad message must never kill the MQTT thread
        print(f"[mqtt] error handling {msg.topic}: {e!r}")


# ------------------------------------------------------------------ app
@asynccontextmanager
async def lifespan(app: FastAPI):
    global loop
    loop = asyncio.get_running_loop()
    with lock:
        reset = db.mark_all_offline(conn)  # a live node flips back to online on its next heartbeat or alert
    if reset:
        print(f"[nodes] startup: {reset} node(s) reset to offline until they are heard from again")
    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
    client.on_connect = on_connect
    client.on_disconnect = on_disconnect
    client.on_connect_fail = on_connect_fail
    client.on_message = on_message
    client.reconnect_delay_set(min_delay=1, max_delay=30)
    client.connect_async(BROKER_HOST, BROKER_PORT)  # the API starts even if the broker is down, and keeps retrying
    client.loop_start()
    watcher = asyncio.create_task(offline_watcher())
    yield
    watcher.cancel()
    with suppress(asyncio.CancelledError):
        await watcher
    client.disconnect()
    client.loop_stop()
    loop = None


app = FastAPI(title="SentryMesh backend", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ORIGINS,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["X-Total-Count"],
)


@app.get("/health")
def health():
    with lock:
        nodes = db.count_nodes(conn)
    return {
        "status": "ok",
        **stats,
        **cv_stats,
        "mqtt_connected": mqtt_state["connected"],
        "ws_clients": len(manager.clients),
        "nodes_total": nodes["total"],
        "nodes_online": nodes["online"],
        "heartbeat_timeout_s": HEARTBEAT_TIMEOUT,
        "cv_nodes": [_cv_view(n) for n in cv_nodes.values()],
    }


@app.get("/events")
def events(
    response: Response,
    limit: int = Query(50, ge=1, le=500),
    offset: int = Query(0, ge=0),
    node_id: str | None = None,
    cls: str | None = Query(None, alias="class"),
    source: Literal["iot", "cv", "all"] = "all",
):
    with lock:
        rows = db.list_events(conn, limit=limit, node_id=node_id, cls=cls, offset=offset, source=source)
        total = db.count_events(conn, node_id=node_id, cls=cls, source=source)
    response.headers["X-Total-Count"] = str(total)  # for pagination in the dashboard
    return rows


@app.get("/events/{event_id}/snapshot")
def event_snapshot(event_id: int):
    """The stored JPEG of a CV alert. No key needed: <img> tags cannot send headers, and ids are not secret on a LAN."""
    with lock:
        name = db.get_snapshot_path(conn, event_id)
    if not name:
        raise HTTPException(status_code=404, detail="No snapshot for this event")
    root = _snapshot_dir().resolve()
    path = (root / name).resolve()
    if not path.is_relative_to(root) or not path.is_file():
        raise HTTPException(status_code=404, detail="Snapshot file missing")
    return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=3600"})


@app.get("/fusion")
def fusion_rules():
    """The camera verification rules in force (for the dashboard and for checking camera_map.json)."""
    return {
        "link_window_s": fusion.LINK_WINDOW_S,
        "camera_map": {cam: {"covers": nodes} for cam, nodes in fusion.CAMERA_MAP.items()},
        "visual_classes": {"walk_run": "any CV Camera person event",
                           "climbing_cutting": "only CV reasons containing 'climb'"},
        "not_visual_classes": [c for c in SENSOR_CLASSES if c not in fusion.VISUAL_CLASSES],
        "simulated_prefix": fusion.SIM_PREFIX,
    }


@app.get("/nodes")
def nodes():
    with lock:
        return db.list_nodes(conn)


def _classes_for(source: str) -> list[str]:
    """Class keys to zero-fill: sensor classes for iot, the CV class for cv, both for all."""
    return SENSOR_CLASSES if source == "iot" else CV_CLASSES if source == "cv" else SENSOR_CLASSES + CV_CLASSES


@app.get("/analytics/summary")
def analytics_summary(
    hours: int | None = Query(None, ge=1, le=24 * 365, description="look-back window; omit for all time"),
    node_id: str | None = None,
    source: Literal["iot", "cv", "all"] = "iot",
):
    with lock:
        data = db.summary(conn, hours=hours, node_id=node_id, source=source)
    data["by_class"] = {c: data["by_class"].get(c, 0) for c in _classes_for(source)}  # zero-fill for charts
    return data


@app.get("/analytics/timeseries")
def analytics_timeseries(
    hours: int = Query(24, ge=1, le=24 * 365),
    bucket: Literal["minute", "hour", "day"] = "hour",
    node_id: str | None = None,
    cls: str | None = Query(None, alias="class"),
    source: Literal["iot", "cv", "all"] = "iot",
):
    if db.bucket_count(hours, bucket) > 2000:
        raise HTTPException(status_code=400, detail="Too many buckets for this window; use a larger bucket or a shorter window.")
    with lock:
        points = db.timeseries(conn, hours=hours, bucket=bucket, node_id=node_id, cls=cls, source=source)
    keys = _classes_for(source)
    for p in points:
        p["by_class"] = {c: p["by_class"].get(c, 0) for c in keys}
    return {"hours": hours, "bucket": bucket, "points": points}


# ------------------------------------------------------------------ CV HTTP ingest
def _snapshot_dir() -> Path:
    return Path(os.getenv("SENTRYMESH_SNAPSHOT_DIR", str(Path(__file__).with_name("snapshots"))))


def require_ingest_auth(request: Request, x_sentrymesh_key: str | None = Header(default=None)) -> str:
    """Shared-secret auth for CV ingest. Returns the auth mode ('key' or 'loopback').

    Key configured: missing header -> 401, wrong key -> 403. Key not configured: only loopback callers pass,
    so an unconfigured server is never open to the LAN."""
    expected = os.getenv("SENTRYMESH_API_KEY", "")
    if expected:
        if not x_sentrymesh_key:
            raise HTTPException(status_code=401, detail="Missing X-SentryMesh-Key header")
        if not hmac.compare_digest(x_sentrymesh_key.encode("utf-8"), expected.encode("utf-8")):
            raise HTTPException(status_code=403, detail="Invalid API key")
        return "key"
    host = request.client.host if request.client else ""
    if host in LOOPBACK_HOSTS:
        return "loopback"
    raise HTTPException(
        status_code=403,
        detail="SENTRYMESH_API_KEY is not set on the server; only loopback clients are accepted. "
               "Set the variable and send it as X-SentryMesh-Key.",
    )


def _write_snapshot(event_id: int, data: bytes) -> str:
    """Atomically write the JPEG and return its filename (relative to the snapshot dir)."""
    d = _snapshot_dir()
    d.mkdir(parents=True, exist_ok=True)
    name = f"{event_id}.jpg"
    tmp = d / f".{name}.tmp"
    tmp.write_bytes(data)
    os.replace(tmp, d / name)
    return name


def _store_cv_alert(alert: CVAlertIn):
    """Insert the CV event (idempotent on event_uid) and link matching sensor alerts.
    Returns (row, duplicate, updated sensor rows). CV events never touch `nodes`."""
    with lock:
        if alert.event_uid:
            existing = db.get_event_by_uid(conn, alert.event_uid)
            if existing:
                return existing, True, []
        try:
            event_id = db.insert_event(
                conn, alert.node_id, alert.timestamp.isoformat(), alert.cls, alert.confidence, alert.verified,
                source="cv", reason=alert.reason, metadata=alert.metadata, event_uid=alert.event_uid,
                received_ts=now_ts())
        except sqlite3.IntegrityError:  # concurrent duplicate that slipped past the lookup
            existing = db.get_event_by_uid(conn, alert.event_uid) if alert.event_uid else None
            if existing:
                return existing, True, []
            raise
        snap = alert.snapshot_bytes()
        if snap:
            try:
                db.set_snapshot_path(conn, event_id, _write_snapshot(event_id, snap))
            except OSError as e:  # a disk problem must not lose the alert itself
                print(f"[cv] snapshot write failed for event {event_id}: {e}")
        updated = link_cv_event(db.get_event(conn, event_id))
        return db.get_event(conn, event_id), False, updated


@app.get("/ingest/check")
def ingest_check(request: Request, x_sentrymesh_key: str | None = Header(default=None)):
    """Auth preflight for the CV publisher: 200 if its key is accepted, 401/403 otherwise."""
    mode = require_ingest_auth(request, x_sentrymesh_key)
    return {"ok": True, "auth": mode}


@app.post("/alerts")
async def post_cv_alert(request: Request, x_sentrymesh_key: str | None = Header(default=None)):
    require_ingest_auth(request, x_sentrymesh_key)
    cv_stats["cv_received"] += 1
    body = await request.body()
    if len(body) > MAX_CV_BODY_BYTES:
        cv_stats["cv_rejected"] += 1
        raise HTTPException(status_code=413, detail="Request body too large")
    try:
        alert = CVAlertIn.model_validate_json(body)
    except ValidationError as e:
        cv_stats["cv_rejected"] += 1
        print(f"[cv] rejected alert: {e.error_count()} validation error(s)")
        raise HTTPException(status_code=422, detail=json.loads(e.json(include_url=False, include_context=False)))
    row, duplicate, updated = await asyncio.to_thread(_store_cv_alert, alert)
    if duplicate:
        cv_stats["cv_duplicates"] += 1
        return JSONResponse({"id": row["id"], "duplicate": True}, status_code=200)
    cv_stats["cv_stored"] += 1
    linked = f" verified sensor alerts {[u['id'] for u in updated]}" if updated else ""
    print(f"[cv] stored {alert.node_id} {alert.cls} {alert.confidence:.2f} reason={alert.reason!r}{linked}")
    await manager.broadcast({"type": "alert", "data": row})
    for u in updated:
        await manager.broadcast({"type": "alert_update", "data": u})
    cam, changed = touch_cv_node(alert.node_id)  # an alert proves the camera link is alive
    if changed:
        await manager.broadcast({"type": "cv_status", "data": cam})
    return JSONResponse({"id": row["id"], "duplicate": False}, status_code=201)


@app.post("/cv/heartbeat")
async def post_cv_heartbeat(request: Request, x_sentrymesh_key: str | None = Header(default=None)):
    """Link status from the edge publisher. Not stored in SQLite and never creates a sensor node."""
    require_ingest_auth(request, x_sentrymesh_key)
    body = await request.body()
    if len(body) > 4096:
        raise HTTPException(status_code=413, detail="Request body too large")
    try:
        hb = CVHeartbeatIn.model_validate_json(body)
    except ValidationError as e:
        raise HTTPException(status_code=422, detail=json.loads(e.json(include_url=False, include_context=False)))
    cv_stats["cv_heartbeats"] += 1
    cam, changed = touch_cv_node(hb.node_id, ip=hb.ip, fps=hb.fps, source_name=hb.source_name, spooled=hb.spooled)
    if changed:
        await manager.broadcast({"type": "cv_status", "data": cam})
    return {"ok": True, "status": cam["status"]}


@app.websocket("/ws/alerts")
async def ws_alerts(ws: WebSocket):
    """Pushes {"type": "alert", "data": <event row>} and {"type": "node_status", "data": <node>} as they happen.

    Also pushes {"type": "cv_status", "data": <camera>} when a CV camera goes online or offline, and
    {"type": "alert_update", "data": <event row>} when a stored event changes (a sensor alert verified by a CV
    Camera event, or a CV event's linked_event_ids). Replace the event with the same id.
    On connect the client first receives {"type": "snapshot", "data": {"nodes": [...], "cv_nodes": [...]}}.
    Send the text "ping" to receive "pong" (keep-alive).
    """
    await manager.connect(ws)
    try:
        with lock:
            snapshot = db.list_nodes(conn)
        await ws.send_text(json.dumps({"type": "snapshot", "data": {
            "nodes": snapshot, "cv_nodes": [_cv_view(n) for n in cv_nodes.values()]}}))
        while True:
            text = await ws.receive_text()
            if text == "ping":
                await ws.send_text("pong")
    except WebSocketDisconnect:
        pass
    finally:
        manager.disconnect(ws)
