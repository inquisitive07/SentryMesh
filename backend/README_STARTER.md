# SentryMesh backend (Phase 1): MQTT ingest, REST, WebSocket, node status, analytics

A fake node (later the ESP32) publishes alerts, heartbeats and online/offline status over MQTT. The backend validates and stores everything in SQLite, tracks which nodes are online, pushes live updates over a WebSocket, and serves history and analytics over REST for the React dashboard.

Tested end to end with Mosquitto, including: upgrade of an existing database, live WebSocket push, heartbeat, Last Will after a crash, heartbeat timeout, clean exit, analytics, CORS, bad payloads, restart behaviour, and starting while the broker is down.

## Files

| File | What it does |
|---|---|
| `schema.py` | Alert, Heartbeat models and the status parser |
| `fusion.py` | Camera verification rules: links sensor alerts to CV Camera events (the only place `verified` becomes true) |
| `camera_map.json` | Which nodes each CV Camera covers |
| `db.py` | SQLite: events, nodes, analytics queries (upgrades old databases in place) |
| `app.py` | FastAPI app: MQTT thread, REST, WebSocket, offline watcher, CORS |
| `fake_node.py` | Pretend ESP32 with alerts, heartbeats, Last Will and failure simulation |
| `ws_listen.py` | Prints the WebSocket stream (to check it before building the dashboard) |
| `subscriber_print.py` | Prints every MQTT message (unchanged) |

## Run it

```
pip install -r requirements.txt      # note: uvicorn[standard] is needed for WebSockets
mosquitto -v                         # own terminal
uvicorn app:app --reload             # own terminal
python ws_listen.py                  # own terminal (optional)
python fake_node.py --count 5 --interval 1 --stay-online
```

Open http://localhost:8000/docs for the interactive API page.

## MQTT topics (all QoS 1)

| Topic | Payload | Notes |
|---|---|---|
| `sentrymesh/<node_id>/alert` | Alert JSON (see below; new fields optional) | Also proves the node is alive |
| `sentrymesh/<node_id>/heartbeat` | Optional JSON `{"firmware_version", "ip", "uptime_s", "timestamp", "piezo_health"}` or an empty payload | Refreshes `last_seen`; metadata is stored on the node (`piezo_health` = ok/stuck/offset, latest value, in `/nodes`; a malformed value is dropped) |
| `sentrymesh/<node_id>/status` | Plain text `online` or `offline` (JSON `{"status": "online"}` also accepted) | Publish `online` retained on connect. Set `offline` retained as the MQTT Last Will |

Node ID for heartbeat and status comes from the topic. Alerts still carry `node_id` in the payload, as before.

### How online/offline is decided
1. A live `online` status, a heartbeat or an alert marks the node online and refreshes `last_seen`.
2. A live `offline` status (including the Last Will after a crash) marks it offline immediately and keeps the old `last_seen`.
3. If an online node is not heard from for `HEARTBEAT_TIMEOUT` seconds (default 30), a background sweep marks it offline. Keep your heartbeat interval well below this (the fake node sends one every 10 s).
4. A retained `online` message delivered at startup is not trusted (the node may have died while the backend was down). It only registers an unknown node, as offline. A live heartbeat or alert flips it online.
5. At startup every node is reset to offline until it is heard from again.

## REST endpoints

| Endpoint | Returns |
|---|---|
| `GET /health` | `status, received, stored, rejected` (alerts, as before) plus `heartbeats, status_messages, rejected_other, mqtt_connected, ws_clients, nodes_total, nodes_online, heartbeat_timeout_s` |
| `GET /events?limit=&offset=&node_id=&class=` | Event rows, newest first (list, as before). New `offset` param and an `X-Total-Count` header for pagination. `verified` is 0/1. Camera verification fields: see below |
| `GET /fusion` | The camera verification rules in force: `link_window_s`, `camera_map`, visual / non-visual classes |
| `GET /nodes` | Per node: `node_id, status, last_seen, first_seen, firmware_version, ip, alert_count, last_alert_at` |
| `GET /analytics/summary?hours=&node_id=` | `total, by_class` (all five classes, zero-filled), `by_node, verified, unverified, verified_ratio, window_hours`. Omit `hours` for all time |
| `GET /analytics/timeseries?hours=24&bucket=hour&node_id=&class=` | Zero-filled `points`: `bucket, total, verified, unverified, by_class`. `bucket` is minute, hour or day. Returns 400 if the window would need more than 2000 buckets |

Analytics time buckets use the server's receive time (`received_at`, UTC), not the node's own timestamp, because an ESP32 clock can be wrong.

## WebSocket: `/ws/alerts`

Each message is JSON with a `type`:

```json
{"type": "snapshot",    "data": {"nodes": [ ...node objects as in GET /nodes... ]}}
{"type": "alert",       "data": { ...one event row, same shape as GET /events... }}
{"type": "node_status", "data": { ...one node object... }}
{"type": "alert_update", "data": { ...the changed event row... }}
```

- `snapshot` is sent once, right after connecting.
- `alert` carries the stored row including its `id`, so a dashboard can skip any event it already loaded from `/events`.
- `alert_update` is sent when a stored event changes: a sensor alert became visually verified, or a CV event's `linked_event_ids` grew. Replace the event with the same `id`.
- `node_status` is sent only when a node is new or its status changes. `last_seen` is not pushed on every heartbeat, so refresh `/nodes` periodically if the UI shows last-seen time.
- Send the text `ping` to get `pong` back (keep-alive).
- Browsers do not apply CORS to WebSockets, so no extra setup is needed.

## Environment variables

| Variable | Default | Purpose |
|---|---|---|
| `MQTT_HOST`, `MQTT_PORT` | `localhost`, `1883` | Broker address |
| `CORS_ORIGINS` | `http://localhost:5173,http://127.0.0.1:5173` | Comma-separated allowed origins (Vite dev server) |
| `HEARTBEAT_TIMEOUT` | `30` | Seconds without contact before an online node is marked offline |
| `OFFLINE_CHECK_INTERVAL` | `5` | Seconds between offline sweeps |
| `SENTRYMESH_DB` | next to `db.py` | Path to the SQLite file |

The backend starts even if the broker is down and keeps retrying; `/health` shows `mqtt_connected`.

## fake_node.py options

```
--node node_01          node id
--interval 2            seconds between alerts
--count 5               number of alerts (0 = forever)
--class digging         fix the class
--unverified            always verified=false (the backend ignores verified for real nodes anyway)
--heartbeat-interval 10 seconds between heartbeats
--no-heartbeat          send none (tests the timeout path)
--stay-online           after the alerts, keep running until Ctrl+C
--crash                 exit without a clean disconnect (fires the Last Will)
```

Handy scenarios:
- Normal: `python fake_node.py --count 3 --stay-online`
- Crash: `python fake_node.py --node node_02 --count 2 --crash` (node_02 goes offline immediately)
- Silent node: `HEARTBEAT_TIMEOUT=6 uvicorn app:app` then `python fake_node.py --node node_03 --count 1 --no-heartbeat --stay-online` (goes offline after about 6 s)

A clean exit (Ctrl+C or the script ending) publishes `offline` itself, because a clean MQTT disconnect does not trigger the Last Will.

## Notes for the ESP32 firmware (Phase 3)

- Set the Last Will to topic `sentrymesh/<id>/status`, payload `offline`, QoS 1, retained.
- On every (re)connect publish `online` to the same topic, retained.
- Publish a heartbeat at least every `HEARTBEAT_TIMEOUT / 3` seconds.
- Alert JSON must match `schema.Alert`.

## Known limits

- No authentication on MQTT, REST or the WebSocket.
- One SQLite connection shared behind a lock: fine for a prototype, not for heavy load.
- Events are never deleted; add a retention job before a long deployment.

## Camera verification (sensor alert + CV Camera event)

`verified` on a sensor alert means **visually verified**: the backend linked it to a CV Camera event
(`POST /alerts`, source `cv`). This happens only in `fusion.py`; nodes cannot verify their own alerts.

**Alert JSON fields** (MQTT `sentrymesh/<node_id>/alert`; everything after `verified` is optional and a malformed
value is dropped, never rejects the alert):

| Field | Meaning |
|---|---|
| `node_id`, `timestamp`, `class`, `confidence`, `verified` | As before. `confidence` = model probability of the class. `verified` is ignored for real nodes (stored as false until linked); simulated nodes (`sim_*`) keep it |
| `threat` | 1 - P(normal_noise), 0-1 |
| `consistency` | Share (0-1) of the last 5 windows whose top class = the alert class (node_01 bridge) |
| `group`, `group_conf` | Bridge 4-group display: `background`/`person`/`tool`/`vehicle`/`unclear`, and its probability |

**Link rule.** A sensor alert and a CV Camera event are linked when all three hold:
1. the camera covers the alert's node (`camera_map.json`);
2. their backend receive times are within ±10 s (`fusion.LINK_WINDOW_S`), in either order (CV first or sensor first);
3. the class is camera-verifiable and the CV reason supports it (`fusion.CLASS_RULES`):
   - `walk_run` <- any CV person event (crossed / appeared / proximity / climbing);
   - `climbing_cutting` <- only CV reasons containing "climb" (e.g. `CLIMBING WALL`,
     `APPEARED IN LANDING STRIP (possible wall climb)`);
   - `digging`, `vehicle`, `normal_noise` -> never camera-verifiable.

A sensor alert links to the closest matching CV event; one CV event can verify several sensor alerts. On a link the
sensor row gets `verified=1`, `cv_agreement="agreed"`, `cv_event_id`, `cv_reason`, `cv_confidence`, `cv_node_id`,
`cv_received_at` (in one UPDATE, so `verified` never exists without `cv_event_id`); the CV row gets the sensor id in
`linked_event_ids`; the changed rows are pushed as `alert_update`. A real sensor alert is never verified without a
linked CV event id (`fusion.check_verified_invariant`). On startup, older rows that break this rule (for example
`fake_node.py`'s random flag) are reset to unverified.

**Stored with every sensor alert** (`GET /events`, WebSocket): `consistency`, `group`, `group_conf`, `received_ts`
(receive time, unix s) and `cv_agreement`:

| `cv_agreement` | Meaning |
|---|---|
| `agreed` | linked to a CV Camera event |
| `no_cv_event` | a camera covers the node and the class is visual, but no matching CV event (yet) |
| `no_camera` | no camera covers this node |
| `not_visual` | class not camera-verifiable |
| `simulated` | `sim_*` node: the simulator's camera model set `verified` ("simulated camera" in the UI) |

**camera_map.json** (next to `app.py`; set `SENTRYMESH_CAMERA_MAP` to use another file). It is read at startup, so
restart the backend after editing it. Keys starting with `_` are comments. A missing file means no node is covered.

```json
{"cam_01": {"covers": ["node_01"]}, "cam_02": {"covers": ["node_02", "node_03"]}}
```
