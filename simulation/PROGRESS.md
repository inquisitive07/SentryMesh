# Simulation progress
## Status
- Phase 1: done (2026-12-04) | Phase 2: done (2026-12-04) | Phase 3: done (2026-12-04) | Phase 4: not started | Phase 5: not started

## How to run (current)
From the repo root, in cmd: `venv\Scripts\activate`, then `pip install -r simulation\requirements.txt` (once).
- Tests: `cd simulation && python -m pytest -q` (35 tests: 12 sim + 16 correlator + 7 geo/serve)
- Demo: `simulation\start_demo.bat` (6 windows) or by hand, see README "Demo run order":
  `amqtt -c simulation\amqtt.yaml` | backend | dashboard | `python -m sim.serve` | `python -m correlator.run` |
  `cd simulation\viewer && npm run dev` -> http://localhost:5174 (once: `npm install`, `.env.local` with the token)
- Batch sim: `python -m sim.run --scenario <name> [--speed 2] [--no-mqtt] [--seed 1]`
- Replay / score: `python -m correlator.replay runs\<run> [--alerts-only]`; `python -m correlator.score runs\*_s1 runs\*storm*`
- 10 storm seeds: `for /L %s in (1,1,10) do python -m sim.run --scenario storm_wind_rain --no-mqtt --quiet --seed %s`
- Scenarios: intruder_walk_along_fence, intruder_climb_at_one_point, vehicle_at_gate, digging_near_post,
  storm_wind_rain, storm_with_intruder, cctv_down_then_intruder, node_failure_during_intrusion, quiet_baseline

## Files (one line each)
- `config.yaml`: all constants: geo (FILL IN), world (+ real_nodes node_01 @ s=40), mqtt (+ ws_port), node, signal, telemetry, classifier, cctv, correlator
- `amqtt.yaml`: demo broker, TCP 1883 + websocket 9001 (un-ignored in `simulation/.gitignore`; root ignores amqtt.yaml)
- `start_demo.bat`: opens broker, backend, dashboard, sim.serve, correlator, viewer in separate cmd windows
- `sim/geo.py`: GeoFrame (flat-earth ENU lat/lon <-> local m, bearings), `frame_from_config`, `local_perimeter`, `camera_center`
- `sim/world.py`: World: perimeter (rectangle or geo.perimeter_latlon), nodes, cameras (local centres), `latlon()`
- `sim/events.py`, `sim/signal.py`, `sim/node.py`, `sim/publisher.py`: events, signal model, nodes (+telemetry), MQTT
- `sim/engine.py`: Simulation, RecordingPublisher (-> `StepResult.messages`), `run_headless`, `deep_merge`
- `sim/run.py`: batch CLI + `RunLog` (run folder writer shared with serve)
- `sim/serve.py`: live service: idle nodes, control topic, layout/state/truth topics, PersistentPublisher
- `scenarios/*.yaml`: 9 scenarios
- `correlator/*.py`: nodes, messages, weather, tracking, engine (Correlator), output, run (live), replay, score
- `viewer/`: Vite + plain JS + CesiumJS + mqtt.js. `src/main.js` (wiring, camera presets), `scene.js` (terrain,
  Google tiles / fallback), `site.js` (geometry from layout, height grid, fence, gate, cameras), `nodes.js` (posts,
  states, pulses, coverage gaps), `actors.js` (truth actors, glTF hook), `incidents.js` (watch/incident markers,
  trails, arrows), `weather.js` (rain, storm, day/night), `ui.js` (overlay), `style.css`; `scripts/copy-cesium.mjs`;
  `.env.example` (committed), `.env.local` (token, gitignored)
- `tests/test_sim.py`, `tests/test_correlator.py`, `tests/test_geo_serve.py`; `README.md`, `requirements.txt`

## Results
Phase 2 (seed 1 unless noted; re-checked after Phase 3, unchanged): walk 16 alerts -> 4 incidents, 1 track (+s,
1.4 m/s); climb 1 confirmed incident, loc err 7.9 mean / 11.7 max m; storm x10 0 confirmed (also alerts-only);
storm_with_intruder x10 caught 10/10 (3.5-10 s); node failure: one track with `coverage_gap:sim_06`.
Phase 3 live checks (amqtt + sim.serve + correlator.run + mqtt.js over ws, scenarios started via the control topic):
- climb: WATCH -> CONFIRMED -> closed, 12 alerts (same as offline); storm_with_intruder: rain in truth, correlator
  environmental true, incident WATCH -> SUPPRESSED -> CONFIRMED (local peak), Stop -> idle;
  node failure: WATCH, then one track predicted through sim_06 with `coverage_gap:sim_06`; cctv_down: 1st climb
  verified (cctv), 2nd "unverified (sensors only)", truth cctv down.
- Headless Chrome screenshots (no token -> OSM imagery, flat): fence, gate, nodes, REAL node_01, camera cones,
  storm banner + raised (yellow) nodes, follow view with incident marker/arrow/actor, coverage-gap highlight.
  Not checked here: Google Photorealistic tiles, OSM Buildings, World Terrain (need the token), rain particles on a GPU.

## Decisions (with reason)
Phases 1-2 (unchanged): confusion 0.80 diagonal (never tuned up); telemetry uses no RNG; messages.csv = replay input;
correlator pure logic with time passed in; `confirmed` = alarm (neighbour rule and not weather-suppressed); design
params tuned on sim runs only (level_margin 4.5 dB, track timeout 30 s, level_join 1 spacing, source_agree 3).
Phase 3:
- Geo: flat-earth ENU in `sim/geo.py`; the viewer does no projection maths: sim.serve publishes lat/lon (layout,
  truth) and the correlator adds `lat`, `lon`, `uncertainty_m` to incidents. Placeholder site = a California campus.
- `heading_deg` = compass bearing of local +x (first fence side); perimeter_latlon frame = east/north at corner 0.
- Viewer gets everything over MQTT (retained layout/state) -> one source of truth (config.yaml), no duplicated config.
- sim.serve runs an endless empty "idle" scenario between runs (nodes keep heartbeats/telemetry); each scenario run
  writes a normal run folder; node clients persist across runs (PersistentPublisher).
- Correlator live: unconfirmed emissions go to `system/watch` (CSV unchanged); `system/weather` retained flag.
  New correlator session when sim/state announces a new scenario run (found live: a new walker linked to the previous
  run's climb track, inheriting its class/velocity and breaking gap prediction). Only the run boundary is used, never
  truth; `--no-session-reset` disables it.
- Uncertainty radius: spacing/2 with one localising node, spacing/4 with several; grows while predicting.
- Rain: 1500 particles/s x 1.2 s around the camera (software rendering choked at 6000 x 3 s); `?rain=0` disables.
- Render errors restart the render loop (a Cesium ellipse-axis race once stopped rendering; fixed at the source too).
- No static-copy Vite plugin: `scripts/copy-cesium.mjs` (postinstall/predev/prebuild) copies Cesium assets.

## Known issues / TODO
- Placeholder geo location: fill in the real campus (`geo.anchor` or `geo.perimeter_latlon`, cameras `center_latlon`).
- Heights come from Cesium World Terrain; with Google tiles the photoreal ground may differ by ~1 m (objects can
  float/sink slightly). Trees/buildings are not used for placement.
- vehicle_at_gate: vehicle 50-60 m out treated as ENVIRONMENTAL (14-30 s), confirmed ~9 s late. Needs field data.
- Walker latency: first node's incident is only WATCH until the 2nd node hears it (~28-32 s).
- Two intruders close together merge into one incident. Live correlator uses receive time (sim must run at speed 1).
- sim.serve and sim.run use the same MQTT client ids: do not run both at once. No node restore after a failure.
- Labels can overlap when the camera is far (incident + coverage-gap label at the same spot).

## Notes for the next phase (Phase 4: evaluation)
- Offline pipeline is ready: `sim.run --no-mqtt` per seed/config -> `correlator.score` (score.json per run,
  `--alerts-only` for the comparison). Run folders are `<ts>_<scenario>_s<seed>`; meta.json has seed/scenario.
- Sweeps need config overrides per run: `Simulation(cfg, scenario, seed)` + `RunLog` or `run_headless`; scenario
  `config_overrides` is deep-merged (e.g. `world.nodes.spacing_m`, `classifier.confusion`).
- Node-accuracy sweep 60-90%: change the confusion diagonal (rows must sum to 1); default stays the measured value.
- Latency: score.json `latency_s` (first confirmed matched row - event start). Walker latency is dominated by
  confirmation (see Known issues).
- Offline backup view: a run folder has everything (events.csv truth, messages.csv, incidents.csv); the viewer could
  replay it by publishing those to MQTT with the original timing (not built yet).
