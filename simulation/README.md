# SentryMesh simulation (Phase 1: engine, Phase 2: correlation engine, Phase 3: 3D view, Phase 4: evaluation)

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
Positions are for the active site, DJ Hostel (210 m fence, s = 0 at the SW corner, counter-clockwise: south side
0-63, SE diagonal 63-78, east 78-98, north 98-173, west 173-210 m; gate mid-south at s = 31.6).

| name | what happens | expect |
|---|---|---|
| `intruder_walk_along_fence` | walker inside fence, s = 6.6 -> 95 m | sim_02, 03, 04, 05 alert in sequence |
| `intruder_climb_at_one_point` | approach, climb at s = 86 m (east side) for 30 s | mostly sim_05, some sim_04; verified (NE camera) |
| `vehicle_at_gate` | vehicle drives to the gate, idles 40 s | sim_02/03 (and 04) `vehicle`; verified at the gate |
| `digging_near_post` | digging 5 m from sim_07 (north side) for 90 s | sim_07 `digging`, unverified (no camera) |
| `storm_wind_rain` | wind + rain, no intruder | many detections, few or no alerts |
| `cctv_down_then_intruder` | climb at gate seen, all CCTV down at 30 s, climb again | verified true, then false |
| `node_failure_during_intrusion` | walker s = 65.7 -> 177.4 m, sim_06 dies at 40 s | sim_06 offline, gap in alerts |
| `quiet_baseline` | nothing | no alerts |
| `storm_with_intruder` | storm as above + climb at s = 86 m during the rain | intruder still confirmed |

Run any: `python -m sim.run --scenario <name> [--speed 2] [--no-mqtt] [--seed 1]`.
A scenario can also set `node_failures`, `cctv_outages` and `config_overrides` (deep-merged into config.yaml).

## Model (all constants in `config.yaml`; "CAL" = to be calibrated from field recordings)
- World: closed polyline perimeter (the active site's fence; fallback 100 x 60 m rectangle), gate by arc length or
  by side, nodes evenly spaced by count or spacing.
- Signal, per node and channel (vibration, acoustic): `source x A(d) + noise`, `A(d) = (d0/max(d,d0))^n * exp(-alpha d)`.
  Per-node noise floor; wind/rain add shared, gusty noise to every node (default), or with
  `signal.environment.nonuniform.enabled` gusts that travel across the site, per-node shelter and patchy rain.
  SNR in dB vs. the node's nominal floor.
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
1. Sites: `config.yaml` -> `geo.sites`: a list of `{id, name, corners: [[lat, lon], ...], gate: {side}}`
   (corners in either winding; `null` = not surveyed yet). `geo.active_site` is the one the simulation runs on
   (DJ Hostel; scenarios are written for it). The viewer draws every site with corners (others dashed purple).
   Which site is a point in? `python -m sim.sites <lat> <lon>` (or click the map); `python -m sim.sites --list`.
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

Or run `simulation\start_demo.bat`, which opens all six windows. Optionally, also start node_01's bridge (`ml/live_mic_bridge.py`;
it now also publishes telemetry in the sim nodes' format). Live test with the real node: `LIVE_TEST.md`;
afterwards `python -m correlator.live_summary runs\live_<timestamp>`.
Pick a scenario in the viewer and press Start (double-click starts directly; seed box below). The dashboard shows the same sim alerts at the same time.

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
- Overlay: top bar (SIMULATION, site, running scenario + timer, MQTT), scenario list with Start/Stop, conditions,
  node list, incident feed, legend (all panels collapse; remembered per browser), day/night, click-to-check site.
  A new run or Stop clears trails, markers, pulses, actors and the feed.
- Camera: keys `1` Overview (fits the whole fence), `2` Gate, `3` Follow intruder, `4`/`R` Reset (north-up).
  Zoom and tilt are limited so you cannot get lost; panning far away flies back to the overview.

### Scene and options
- `auto` (default): Google Photorealistic 3D Tiles if the token can use them, else Cesium OSM Buildings + ion imagery.
  Force the fallback with `?scene=fallback` or `VITE_SCENE=fallback`. With no token: OpenStreetMap imagery, flat ground.
- `?rain=0` turns rain particles off (slow GPUs). `?debug=1` shows the FPS counter (and `window.sentrymesh`).
  Broker URL: `VITE_MQTT_URL` (default `ws://127.0.0.1:9001`).
- Performance: renders on demand (only while something moves or changes), no shadows, coarser 3D-tile detail and a
  256 MB tile cache, light rain. Sharpness: native resolution (devicePixelRatio, max 2) + FXAA, 2x-rasterised labels;
  node/camera/actor names hide when zoomed out.

### Topics used by the 3D view (SIMULATION topics are viewer-only; the backend ignores them)
| topic | from | content |
|---|---|---|
| `sentrymesh/sim/layout` (retained) | sim.serve | fence corners, gate, nodes, cameras in lat/lon (computed by `sim/geo.py`) |
| `sentrymesh/sim/state` (retained) | sim.serve | idle / scenario, t, duration, run folder, list of scenarios |
| `sentrymesh/sim/truth` | sim.serve | per tick: active events (type, x, y, lat, lon, heading, strength), weather, CCTV, offline nodes |
| `sentrymesh/sim/control` | viewer | `{"cmd":"start","scenario":..,"seed":..}` / `{"cmd":"stop"}` |
| `sentrymesh/system/incident`, `/watch` | correlator | confirmed (or weather-suppressed) / unconfirmed incidents (+ lat, lon, uncertainty_m) |
| `sentrymesh/system/weather` (retained) | correlator | `{"environmental": bool}` |

## Evaluation (`evaluation/`) - Phase 4
From `simulation\` with the venv active (`pip install -r requirements.txt` adds matplotlib):
- `python -m evaluation.run_all --quick` - 5 seeds per setting (680 runs, ~3-4 min on 8 cores)
- `python -m evaluation.run_all` - full evaluation, seeds 101-150 (9200 runs, ~1 h with 4 workers). Resumable: run it again
  after an interruption and finished runs are skipped. `--only E2,E6`, `--workers N`, `--force` (re-run all, e.g.
  after committing so results record a clean commit), `--rescore` (re-score saved logs with the current metrics,
  ~5 min), `--report-only` (tables/figures only), `--seeds tuning`. Results record the git commit; it is marked
  `-dirty` only if code/scenario/experiment files differ from it (generated outputs are ignored).
- Output `evaluation/results/`: `key_results.md` (one page), `summary.md` (tables, mean ± 95% CI over seeds,
  Limitations), `E*/events_results.csv` (per event), `E*/results.csv`
  (one row per run x mode, with git commit + config sha), `figures/*.png`. Per-run logs in `E*/runs/` (gitignored).
- Protocol: correlator tuning only on seeds 1-20; evaluation seeds 101-150; base config frozen in
  `evaluation/frozen_config.yaml` (its sha is in every result). Sites: DJ Hostel and a generic 100 x 60 m rectangle
  (scenarios mapped by relative arc length). Experiments in `evaluation/experiments.yaml` (E1 scenarios, E2 weather,
  E2N non-uniform weather, E3 node spacing (E3R: random node layout per seed), E4 node accuracy, E5 node failures,
  E6 wrong-guess confidence). Experiments may override simulation constants only (`sim_overrides`), never the
  correlator. Scoring rules: `evaluation/metrics.py`.
- Phase 4c, correlator config v3 (tuned for the measured classifier on seeds 1-20, `evaluation/tuning_v3.md`):
  `python -m evaluation.tune_v3 build|eval|table` (tuning harness); final evaluation once on seeds 201-250:
  `run_all --seeds v3eval --config v1|v2|v3 [--classifier measured] --only E1,E2N,E5`, then
  `python -m evaluation.compare_classifier --v3` -> `evaluation/v3_compare.md`.
- Phase 5c, measured node classifier: `python -m evaluation.measured_confusion build` writes
  `evaluation/measured_confusion.yaml` (device mic model, leave-one-round-out, 3-window smoothed; mapping in the
  file). `run_all --seeds new` (151-200) and `--classifier measured` -> `results[_v2]_new[_measured]/`;
  `python -m evaluation.compare_classifier` -> `evaluation/classifier_compare.md` (assumed vs measured, v1 vs v2).
  Not bit-reproducible across platforms: `ml/improve.py`'s ESC-mixing augmentation (random SNR/background/level)
  gives slightly different models on Windows vs Linux (deployed recipe, LORO window acc. re-run 0.4758 raw / 0.51
  smooth3 vs improve.json 0.4670 / 0.4927; "real only" and "+ESC clean" reproduce exactly). `build` accepts a
  difference up to 0.03, prints and records both values, and builds the matrix from the re-run predictions.

### Offline backup view (no internet, no MQTT)
`python -m evaluation.replay_view runs\<run>` writes `<run>\replay.html` (one self-contained file, 2D canvas) and
opens it: fence, gate, cameras, nodes coloured by state, true actors with trails, WATCH / INCIDENT markers with
track trails, weather banner, correlator log; Play/Pause (space), time and speed sliders. Works on `sim.run` folders
and on evaluation run folders (e.g. `evaluation\results\E1\runs\dj_hostel\base\vehicle_at_gate\s101`).
`replay.html#t=60` starts at 60 s, `#t=60&play` also plays. Make the demo-fallback pages before the demo
(`--no-open`) and copy them anywhere: they need nothing else.
