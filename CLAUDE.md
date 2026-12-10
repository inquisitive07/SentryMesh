# SentryMesh

Trimodal perimeter intrusion detection (SDG 9). One physical node (ESP32-S3 + piezo + MAX4466 mic in one box),
a FastAPI backend, and a React dashboard. We are adding a multi-node simulation + cross-node correlation layer
in `simulation/`, built in phases, each phase in a NEW conversation.

## START OF EVERY CONVERSATION
1. Read `simulation/PROGRESS.md` (create it from the template below if missing). It is the source of truth for
   what is done, decisions taken, and what comes next.
2. Do not re-read or re-explore the whole repo. Read only the files the current phase needs.
3. Do not redo or restructure completed phases unless asked.

## END OF EVERY PHASE (mandatory, before saying the phase is done)
1. Run the tests (`cd simulation && python -m pytest -q`) and the phase's "done when" checks.
2. Update `simulation/PROGRESS.md`: mark the phase done, list files added/changed (one line each),
   commands to run, decisions and their reasons, known issues, and what the next phase must know.
   Keep it under ~150 lines: replace outdated text instead of appending history.
3. Tell the user the git commands to commit, e.g.
   `git add simulation CLAUDE.md && git commit -m "Phase N: ..." && git push`.

## Phase plan (details of each phase arrive in the user's prompt)
1. Simulation engine: world, events, signal model, nodes, scenarios, MQTT output, ground-truth logs.
2. Cross-node correlation engine: localisation, tracking, weather rejection, neighbour confirmation,
   CCTV fusion/fallback, node-failure handling. Must also accept the real node_01's alerts.
3. 3D view: CesiumJS on a real campus location (Cesium ion free token in a local config, never committed).
4. Evaluation: scripts + graphs (false alarms with/without correlation, detection vs node spacing,
   node-accuracy sweep 60-90%, node-failure robustness, latency). Offline backup view.
5. Calibration with field recordings + polish + demo rehearsal.

## Existing system (do not modify without asking)
- `backend/`: FastAPI + MQTT (paho) + SQLite. Run: `cd backend && uvicorn app:app --reload`.
  - Subscribes to `sentrymesh/+/alert`, `sentrymesh/+/heartbeat`, `sentrymesh/+/status`.
  - Alert JSON (validated by `backend/schema.py`):
    {"node_id": str, "timestamp": ISO-8601 UTC, "class": normal_noise|walk_run|vehicle|digging|climbing_cutting,
     "confidence": float 0-1, "verified": bool}
  - Heartbeat JSON: {"timestamp", "firmware_version", "ip", "uptime_s", optional "piezo_health": ok|stuck|offset}. Status: "online"/"offline" (retained; LWT offline).
  - Endpoints: /health, /events, /nodes, WebSocket /ws/alerts.
- `frontend/`: React + Vite dashboard. `cd frontend && npm run dev` -> http://localhost:5173.
- `ml/`: mic model + `live_mic_bridge.py` (real node_01 over USB serial -> MQTT). Real mic model:
  ~83% on unseen ESC-50 recordings, 4 classes; Walk/Run is the weakest class.
- Broker: amqtt on localhost:1883 (`amqtt -c amqtt.yaml`).

## Simulation rules
- Code only in `simulation/`. Python 3.10+, numpy, paho-mqtt, pyyaml, pytest (Phase 3 adds a JS front-end there).
- Simulated node ids `sim_02`, `sim_03`, ...; the real node is `node_01`.
- Publish exactly the backend's alert/heartbeat/status formats.
- Engine separate from visualisation. Every run writes a ground-truth log (events, per-node ticks, alerts).
- All model constants in `simulation/config.yaml`, commented; those not yet measured are marked
  "to be calibrated from field recordings".
- Node accuracy comes from a configurable confusion matrix; default = the real model's measured performance.
  Never tune it upward to make results look better.
- No fake results: every number shown or plotted comes from simulation runs and their logs.
- Windows laptop: give Windows (cmd) commands. Keep answers short; don't print whole files back.

## PROGRESS.md template
# Simulation progress
## Status
- Phase 1: not started | Phase 2: not started | Phase 3: not started | Phase 4: not started | Phase 5: not started
## How to run (current)
## Files (one line each)
## Decisions (with reason)
## Known issues / TODO
## Notes for the next phase
- Never kill processes by name (e.g. taskkill /IM chrome.exe). Only stop processes you started, by their PID.
- For runs longer than ~2 minutes (evaluation, rescore), do not run them yourself: give me the exact cmd commands and wait for me to paste the output.