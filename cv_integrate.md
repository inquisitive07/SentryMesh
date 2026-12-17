# SentryMesh CV Integration Handoff (`cv_integrate.md`)

**Last updated:** 2026-12-16  
**Scope:** Integration of the standalone Computer Vision (`cv/`) subsystem into the live SentryMesh stack (`backend/` and `frontend/`).

---

## 1. What Has Been Done (Phases 0, 1, and 2)

### Phase 1: Backend Ingestion & CV Publisher
1. **Backward-compatible Alert Schema (`backend/schema.py`)**
   - Added `perimeter_breach` to `IntrusionClass`.
   - Extended `Alert` with optional fields (preserving existing MQTT packets from ESP32 / `fake_node.py` / `ml_node.py`):
     - `source: Literal["iot", "cv", "ml"] = "iot"`
     - `reason: str | None = None`
     - `metadata: dict[str, Any] | None = None` (validated with `MAX_METADATA_BYTES = 4096`; larger payloads return HTTP `422`).
   - Kept JSON alias `"class"` mapped to Python attribute `cls`.

2. **Idempotent SQLite Migration & Filtering (`backend/db.py`)**
   - `db.init(conn)` checks `PRAGMA table_info(events)` and adds missing columns (`source TEXT NOT NULL DEFAULT 'iot'`, `reason TEXT`, `metadata TEXT`) + `idx_events_source` **before** running the `nodes` backfill.
   - `nodes` backfill excludes CV sources (`WHERE COALESCE(source, 'iot') != 'cv'`), so camera IDs (`cam_01`) never pollute `nodes` across restarts.
   - `insert_event()`, `get_event()`, `list_events()`, and `count_events()` store/decode `metadata` JSON and accept an optional `source` filter.
   - **Analytics Option B:** `_window()`, `summary()`, and `timeseries()` exclude CV rows by default (`COALESCE(source, 'iot') != 'cv'`) unless `source` is explicitly passed (`cv`, `iot`, `ml`, or `all`).

3. **Shared Ingestion, REST Endpoint & Auth (`backend/app.py`)**
   - Extracted `_ingest_alert(alert: Alert)` shared by MQTT `handle_alert()` and `POST /alerts` (`201 Created`).
   - `POST /alerts` persists the event, increments `stats["received"]` / `stats["stored"]`, and broadcasts `{"type": "alert", "data": row}` over `/ws/alerts`.
   - When `alert.source == "cv"`, `register_seen()` is **not** called, keeping `nodes_total` and `nodes_online` strictly tracking sensor nodes.
   - **Auth (`verify_ingest_auth`):** Requires `X-SentryMesh-Key` matching `SENTRYMESH_API_KEY` (compared via `hmac.compare_digest` on UTF-8 bytes) when `SENTRYMESH_API_KEY` is set (`401` if missing, `403` if wrong). When unset, accepts loopback clients only (`127.0.0.1`, `::1`, `::ffff:127.0.0.1`; `403` otherwise).
   - Added `source` query param to `GET /events`, `GET /analytics/summary`, and `GET /analytics/timeseries`.

4. **Non-Blocking CV Event Publisher (`cv/event_publisher.py`)**
   - Stdlib-only (`urllib.request`, `queue`, `threading`) `CVEventPublisher` with bounded `Queue(maxsize=200)`, 3 s HTTP timeout, and up to 3 retries with backoff (`(0.25, 0.5, 1.0)` s).
   - On delivery failure (or full queue / early shutdown), appends the event JSON line to `cv/logs/unsent_alerts.jsonl` and logs one warning without blocking or crashing the CV loop.
   - Publishes wall-clock UTC (`datetime.now(timezone.utc).isoformat()`), `node_id` (default `cam_01`), `class: "perimeter_breach"`, `source: "cv"`, `verified: False`, fixed per-rule `confidence` from `RULE_CONFIDENCE` *(rule heuristic, NOT a probability)*, `reason`, and `metadata` (`track_id`, `person_confidence`, `mode`, `dwell_seconds`, `snapshot_path`, `source_name`).

5. **CV Pipeline Hook (`cv/movement_analysis.py`)**
   - Added `--backend-url` (default `None` — normal runs publish nothing unless provided), `--node-id` (default `cam_01`), and `--api-key` (or `SENTRYMESH_API_KEY`).
   - Captures YOLO box confidence from `result.boxes.conf`.
   - Calls `publisher.publish_alert(...)` inside `raise_alert()` **after** the cooldown check (ALERT-level events only; `WATCH` / dwell events are **not** published). Local CSV and snapshot logging remain unchanged.

6. **Integration Test Suite (`backend/test_cv_integration.py`)**
   - Sets `SENTRYMESH_DB` to a pre-seeded temporary SQLite file **before** importing `db`/`app` (never touches `backend/sentrymesh.db`).
   - Verified 7/7 tests passing (`Ran 7 tests in 3.340s - OK`):
     1. Old-schema migration idempotency (`db.init()` twice) and exact legacy row preservation.
     2. `POST /alerts` (`201`), `GET /events?source=cv`, unfiltered `GET /events`, `nodes_total`/`nodes_online` unchanged, and `cam_01` absent from `nodes` even after `db.init()` twice.
     3. WebSocket `/ws/alerts` receives live CV alert broadcast.
     4. Auth (`401`/`403` key & non-loopback checks) and MQTT `Alert` backward compatibility (`source` defaults to `"iot"`).
     5. Backend-down spooling to `unsent_alerts.jsonl` without blocking.
     6. `> 4096` byte `metadata` rejected with `422`, plus `/analytics/summary` & `/analytics/timeseries` Option B filtering (`default` vs `cv|iot|all`).
     7. End-to-end `CVEventPublisher` → live `uvicorn` HTTP `POST /alerts` → SQLite → live `websockets` client on `/ws/alerts`.

### Phase 2: Frontend Integration
1. **`frontend/src/services/api.js` & `frontend/src/hooks/useEvents.js`**
   - `normalizeEvent()` now maps `source` (default `'iot'`), `reason`, and `metadata`; `fetchEvents()` supports optional `source` query param.
   - `useEvents.js` skips `ev.source === 'cv'` when deriving fallback nodes in `nodesStatus` so CV events never create phantom fence-post/offline nodes. Existing mock-fallback behaviour was left untouched.
2. **`frontend/src/pages/Dashboard.jsx`**
   - Dashboard KPIs (`Total Alerts (24h)`, `Active Intrusions`, `Verified Intrusions %`, `Avg Confidence`), `ClassChart`, and `TimelineChart` compute strictly from `source !== 'cv'` so existing sensor numbers stay unchanged.
   - Added a separate `Perimeter (CV) 24h` counter link in the header pointing to `/alerts?source=cv`.
3. **UI Badges, Filters & Drawer**
   - `frontend/src/utils/labels.js`: Added `perimeter_breach` (`Perimeter Breach`) to `CLASS_CONFIG`.
   - `frontend/src/components/StatusBadge.jsx`: Added `SourceBadge` (`CV` / `IoT` / `ML`), and updated `VerificationBadge` so unverified CV rows display `Unverified – CV only` (never `"sensors only"`).
   - `frontend/src/components/AlertsTable.jsx`: Added `Source` column (`SourceBadge`) and passed `ev.source` to `VerificationBadge`.
   - `frontend/src/components/AlertDetailsDrawer.jsx`: Added `SourceBadge` and CV-appropriate unverified copy; for `source === 'cv'`, hides `"Trimodal Sensor Breakdown"` and renders `"CV Perimeter Detection Details"` (`reason`, `track_id`, `mode`, `dwell_seconds`, `source_name`, `person_confidence`), intentionally **not** rendering `metadata.snapshot_path` as an image or link.
   - `frontend/src/components/NodeFilter.jsx` & `frontend/src/pages/Alerts.jsx`: Added `Source` filter (`All` | `CV` | `IoT`) synced with `?source=`.
   - `frontend/src/utils/csv.js`: Updated verification label for CV rows to `Unverified (CV only)`.
4. **Build Verification**
   - `npm run build` in `frontend/` succeeded (`✓ 2204 modules transformed`, `✓ built in 8.04s`).
   - Note: `frontend/package.json` has no `lint` script and `eslint` is not installed. `frontend/package-lock.json` was not modified.

---

## 2. Files Changed / Created

- **Modified (Backend):** `backend/schema.py`, `backend/db.py`, `backend/app.py`
- **Created (Backend):** `backend/test_cv_integration.py`
- **Created (CV):** `cv/event_publisher.py`
- **Modified (CV):** `cv/movement_analysis.py`
- **Modified (Frontend):** `frontend/src/services/api.js`, `frontend/src/hooks/useEvents.js`, `frontend/src/pages/Dashboard.jsx`, `frontend/src/pages/Alerts.jsx`, `frontend/src/components/StatusBadge.jsx`, `frontend/src/components/AlertsTable.jsx`, `frontend/src/components/AlertDetailsDrawer.jsx`, `frontend/src/components/NodeFilter.jsx`, `frontend/src/utils/labels.js`, `frontend/src/utils/csv.js`

---

## 3. What Remains To Be Done

1. **Live Demo / End-to-End Video Test with `demo video.mp4`**
   - Create a dedicated calibration file for `demo video.mp4`'s resolution (do **not** overwrite `perimeter_calibration.json` if keeping webcam calibration) using:
     ```powershell
     C:\sentrymesh\venv\Scripts\python.exe c:\sentrymesh\cv\movement_analysis.py --source "c:\sentrymesh\demo video.mp4" --mode both --recalibrate --calibration c:\sentrymesh\cv\demo_calibration.json
     ```
   - Run the full stack (`uvicorn app:app --reload` with a test or target `SENTRYMESH_DB`, `npm run dev` in `frontend/`, and `movement_analysis.py --source "c:\sentrymesh\demo video.mp4" --calibration c:\sentrymesh\cv\demo_calibration.json --headless --backend-url http://localhost:8000`) and verify live alerts render on `http://localhost:5173`.
   - *(Note: `cv/logs/` and `cv/phone_calibration.json` had pre-existing/session changes; inspect `git status` before committing.)*

2. **Unsent Alert Replay (`cv/logs/unsent_alerts.jsonl`)**
   - Currently failed deliveries are spooled to `unsent_alerts.jsonl` with **no auto-replay**. Add a replay script or startup/periodic drain in `CVEventPublisher` if offline recovery is required.

3. **Sensor + Camera Trimodal Fusion (Separate Future Task)**
   - Standalone CV alerts currently set `verified: False` and do **not** populate `cctv_confidence` / `cctv_class` (those fields remain reserved for multimodal fusion).
   - Implementing fusion (e.g., ESP32/ML `climbing_cutting` + CV `CLIMBING WALL` within `±10 s` → single `verified: True` alert) will require:
     - A camera-to-node coverage mapping (e.g. `cam_01` → `["node_01", "node_02"]`).
     - Time-window correlation (`±Δt` on UTC timestamps / `received_at`).
     - A class-compatibility matrix & confidence/conflict fusion policy.

4. **Optional Polish / Production Hardening**
   - Update toast text in `frontend/src/hooks/useEvents.js` (line 148 currently prints `"Unverified – sensors only"` on toast notifications for any `verified === false` alert; left untouched per Phase 2 Step 1 constraint).
   - Add a `Cameras` status indicator or heartbeat endpoint (`POST /nodes/{id}/heartbeat` or separate `cameras` registry) if camera online/offline monitoring is needed on the dashboard.
   - Add ESLint (`npm run lint`) to `frontend/` if desired.
   - Review all working-tree changes (`git status` / `git diff`) and commit when ready.

---

## 4. Guardrails for the Next Model

- **Temp DB rule:** `backend/app.py` connects to and initializes `db.DB_PATH` at **import time** (`conn = db.connect(); db.init(conn)`). Always set `SENTRYMESH_DB` **before** importing `db` or `app` in tests or throwaway runs, so `backend/sentrymesh.db` is never modified unintentionally.
- **Do not reuse `cctv_confidence` / `cctv_class` for standalone CV:** Those are strictly for trimodal fusion breakdown (`AlertDetailsDrawer.jsx`). Standalone CV uses `reason` and `metadata.person_confidence`.
- **Keep `source == 'cv'` out of `nodes`:** Both `backend/app.py` (`_ingest_alert`) and `backend/db.py` (`db.init` backfill) plus `frontend/src/hooks/useEvents.js` (`nodesStatus`) rely on excluding `source === 'cv'` so camera IDs never appear as fence-post seismic/acoustic nodes.
- **Do not render `metadata.snapshot_path` as an `<img>` or `<a>` link:** It is a local filesystem path on the CV host machine.
