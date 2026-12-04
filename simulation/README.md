# SentryMesh simulation (Phase 1: engine, Phase 2: correlation engine, Phase 3: 3D view)

Scenario-driven simulator of a fenced perimeter with 8 sensor nodes (`sim_02`..`sim_09`). Each node publishes
real MQTT alerts/heartbeats/status in the backend's exact formats, so the nodes show up on the existing dashboard.
No visualisation here. Every run writes a ground-truth log.

## Setup (Windows, cmd, from the repo root)
```
venv\Scripts\activate
pip install -r simulation\requirements.txt
cd simulation
python -m pytest -q
```

## Run with the dashboard (4 cmd windows, venv activated in each)
1. Broker: `amqtt -c simulationmqtt.yaml` (from the repo root) - TCP 1883 + websocket 9001 for the 3D viewer
2. Backend: `cd backend && uvicorn app:app --reload`
3. Dashboard: `cd frontend && npm run dev` -> http://localhost:5173
4. Simulation: `cd simulation && python -m sim.run --scenario intruder_walk_along_fence`

Options: `--speed 2` (2x real time), `--seed 1` (same seed = same run), `--no-mqtt` (offline, runs instantly),
`--quiet` (don't print alerts), `--host/--port` (broker), `--config path`.
The backend marks a node offline after 30 s without a heartbeat; heartbeats are every 10 sim-seconds, so keep `--speed` >= 0.5.
At the end of a run every node publishes `offline`.

## Scenarios (`scenarios/*.yaml`)
| name | what happens | expect |
|---|---|---|
| `intruder_walk_along_fence` | walker inside fence, s = 10 -> 150 m | sim_02, 03, 04, 05 alert in sequence |
| `intruder_climb_at_one_point` | approach, climb at s = 150 m for 30 s | mostly sim_05, some sim_06; verified (NE camera) |
| `vehicle_at_gate` | vehicle drives to the gate, idles 40 s | sim_02/03 (and 04) `vehicle`; verified at the gate |
| `digging_near_post` | digging 8 m from sim_07 for 90 s | sim_07 `digging`, unverified (no camera) |
| `storm_wind_rain` | wind + rain, no intruder | many detections, few or no alerts |
| `cctv_down_then_intruder` | climb at gate seen, all CCTV down at 30 s, climb again | verified true, then false |
| `node_failure_during_intrusion` | walker s = 100 -> 270 m, sim_06 dies at 40 s | sim_06 offline, gap in alerts |
| `quiet_baseline` | nothing | no alerts |
| `storm_with_intruder` | storm as above + climb at s = 150 m during the rain | intruder still confirmed |

Run any: `python -m sim.run --scenario <name> [--speed 2] [--no-mqtt] [--seed 1]`.
A scenario can also set `node_failures`, `cctv_outages` and `config_overrides` (deep-merged into config.yaml).

## Model (all constants in `config.yaml`; "CAL" = to be calibrated from field recordings)
- World: closed polyline perimeter (default 100 x 60 m, gate mid-south), nodes evenly spaced by count or spacing.
- Signal, per node and channel (vibration, acoustic): `source x A(d) + noise`, `A(d) = (d0/max(d,d0))^n * exp(-alpha d)`.
  Per-node noise floor; wind/rain add shared, gusty noise to every node. SNR in dB vs. the node's nominal floor.
- Node, every 0.5 s: detect if SNR > threshold on either channel; class drawn from the confusion matrix row of the
  strongest source (animal -> walk_run, wind/rain -> normal_noise); confidence rises with SNR, lower when wrong.
  Alert gate = real node's: same non-noise class on 2 consecutive ticks, confidence >= 0.5, 3 s cooldown per class.
  `verified` = an online camera's zone contains the true source.

## Run logs: `runs/<timestamp>_<scenario>_s<seed>/`
- `events.csv`: per tick per active event: id, type, strength, x, y, fence position `fence_s`, distance to fence.
- `ticks.csv`: per node per tick: online, nearest event + distance, dominant source, classifier input,
  SNR per channel, detected, predicted class, confidence, alert.
- `alerts.csv`: every alert, with true source/type/distance, whether it was published, and the exact JSON.
- `messages.csv`: every MQTT message the nodes published (status, heartbeat, alert, telemetry): correlator replay input.
- `scenario.yaml`, `config_used.yaml`, `meta.json` (seed, speed, start time) for reproducibility.
- After replay/score: `incidents.csv`, `score.json` (`*_alerts_only.*` for the alerts-only mode).

Telemetry (`telemetry.enabled` in config): every tick each sim node publishes `sentrymesh/<id>/telemetry`
`{"node_id","timestamp","vib_level","aud_level","noise_floor","top_class","top_conf"}` (dB re nominal floor).
The backend ignores it.

## Correlation engine (`correlator/`)
Turns node alerts (+ telemetry) from all nodes, including the real `node_01` (position in `world.real_nodes`),
into system-level incidents, published on `sentrymesh/system/incident`. Parameters: `correlator:` in config.yaml.

| step | rule |
|---|---|
| incident | an alert opens one; class evidence within 2 spacings and 5 s joins it; closes 5 s after its last class evidence |
| localisation | weighted mean of node positions over the last 2 s: power over floor (telemetry) or confidence (alerts only) |
| tracking | new incident joins a track if `distance - spacing/2 <= vmax(class) x dt` (walk 3, vehicle 15 m/s), within 30 s |
| class | confidence-weighted vote over the whole track (telemetry ticks weigh 0.5) |
| confirmation | >= 2 neighbouring nodes in incident or track, or one node with >= 2 alerts at conf >= 0.75; else CSV only |
| weather | >= 50 % of online nodes raised, spread >= 3 spacings, similar levels -> ENVIRONMENTAL; evidence in it is suppressed unless a local peak (>= 6 dB over the others' median, >= 3 dB over neighbours) |
| CCTV | verified if any contributing alert is verified, else "unverified (sensors only)" |
| node failure | track heading into an offline node's stretch is predicted (s + v dt) up to 60 s, flag `coverage_gap:<node>` |

`confirmed` in the output means "raise the alarm": neighbour-confirmed and not weather-suppressed. Incidents that
would be confirmed but are weather-suppressed are published with `suppressed_reason`; unconfirmed ones only go to CSV.

```
python -m correlator.run                       (live, alongside the sim and node_01's bridge; sim at --speed 1)
python -m correlator.replay runs\<run>        (offline, deterministic -> runs\<run>\incidents.csv)
python -m correlator.score runs\<run> [runs\*storm_wind_rain*]   (truth comparison; replays if needed)
```
Options: `--alerts-only` (ignore telemetry), `--config` (correlator parameters; replay uses the run's node layout).


## 3D view (`viewer/`, CesiumJS) - Phase 3
Shows the simulation and the correlator live in 3D at the configured site. It adds no detection logic.

### Setup (once)
1. Site location: `config.yaml` -> `geo:`. Either `anchor {lat, lon, heading_deg}` for the default rectangle
   (perimeter point 0 at lat/lon, heading = compass bearing of the first fence side), or `perimeter_latlon`
   (ordered [lat, lon] corners; replaces the rectangle). The values shipped are PLACEHOLDERS marked FILL IN.
2. Cesium token: create a free token at https://ion.cesium.com/tokens, then in `simulation\viewer`:
   `copy .env.example .env.local` and put it in `VITE_CESIUM_ION_TOKEN=`. `.env.local` is gitignored: never commit it.
3. `cd simulation\viewer && npm install` (also copies Cesium's static files into `public\cesium`).

### Demo run order (one cmd window each, venv activated for the Python ones, from the repo root)
| # | command | what |
|---|---|---|
| 1 | `amqtt -c simulation\amqtt.yaml` | broker: TCP 1883 (nodes, backend) + websocket 9001 (viewer) |
| 2 | `cd backend && uvicorn app:app --reload` | backend (unchanged, 1883) |
| 3 | `cd frontend && npm run dev` | dashboard http://localhost:5173 |
| 4 | `cd simulation && python -m sim.serve` | simulator service: nodes stay online, scenarios on request |
| 5 | `cd simulation && python -m correlator.run` | correlator (incidents, watch, weather state) |
| 6 | `cd simulation\viewer && npm run dev` | 3D view http://localhost:5174 |

Or run `simulation\start_demo.bat`, which opens all six windows. Optionally, also start node_01's bridge (`ml/live_mic_bridge.py`).
Click a scenario in the viewer (seed box next to Stop). The dashboard shows the same sim alerts at the same time.

### What you see
- Fence (wall) and gate, nodes as posts with a glow: green quiet, yellow raised level (telemetry), red alerting,
  grey offline; pulse rings on detections (size = received level). node_01 has a blue ring and a REAL tag.
- CCTV cameras with translucent view cones (grey when down). Actors from the simulated truth: people (walk, climb,
  dig animations), vehicles (boxes), animals. Glb models can be plugged in via `MODEL_URIS` in `src/actors.js`.
- Correlator: amber WATCH (unconfirmed) and red INCIDENT markers at the estimated position, uncertainty circle,
  fading trail (dashed while predicted), direction arrow, class label, VERIFIED / UNVERIFIED badge; grey
  SUPPRESSED when weather-suppressed. Offline node: coverage-gap highlight on its stretch (red while a track is
  predicted through it). Rain particles follow the simulated weather; the "WEATHER - SUPPRESSED" banner follows the
  correlator's environmental flag.
- Overlay: scenario buttons, conditions (simulated weather, correlator state, CCTV), node list, incident feed,
  camera presets (overview, gate, follow intruder), day/night, and a permanent "SIMULATION (node_01 = real)" label.

### Scene and options
- `auto` (default): Google Photorealistic 3D Tiles if the token can use them, else Cesium OSM Buildings + ion imagery.
  Force the fallback with `?scene=fallback` or `VITE_SCENE=fallback`. With no token: OpenStreetMap imagery, flat ground.
- `?rain=0` turns rain particles off (slow GPUs). Broker URL: `VITE_MQTT_URL` (default `ws://127.0.0.1:9001`).

### Topics used by the 3D view (SIMULATION topics are viewer-only; the backend ignores them)
| topic | from | content |
|---|---|---|
| `sentrymesh/sim/layout` (retained) | sim.serve | fence corners, gate, nodes, cameras in lat/lon (computed by `sim/geo.py`) |
| `sentrymesh/sim/state` (retained) | sim.serve | idle / scenario, t, duration, run folder, list of scenarios |
| `sentrymesh/sim/truth` | sim.serve | per tick: active events (type, x, y, lat, lon, heading, strength), weather, CCTV, offline nodes |
| `sentrymesh/sim/control` | viewer | `{"cmd":"start","scenario":..,"seed":..}` / `{"cmd":"stop"}` |
| `sentrymesh/system/incident`, `/watch` | correlator | confirmed (or weather-suppressed) / unconfirmed incidents (+ lat, lon, uncertainty_m) |
| `sentrymesh/system/weather` (retained) | correlator | `{"environmental": bool}` |
