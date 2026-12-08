# Simulation progress
## Status
- Phase 1: done (2026-12-04) | Phase 2: done (2026-12-04) | Phase 3: done (2026-12-04; follow-up 2026-12-08: real site,
  multi-site config, viewer fixes/performance/UX) | Phase 4: code done 2026-12-08, full run 5547/6800 (see Known
  issues) | Phase 5: not started

## How to run (current)
From the repo root, in cmd: `venv\Scripts\activate`, then `pip install -r simulation\requirements.txt` (once).
- Tests: `cd simulation && python -m pytest -q` (50 tests: 12 sim + 16 correlator + 9 geo/serve/sites + 13 evaluation)
- Evaluation: `python -m evaluation.run_all [--quick] [--only E1,E2] [--force] [--report-only] [--workers N]`
  (quick 680 runs ~3.5 min; full 6800 runs ~25-30 min on 8 cores; resumable) -> `evaluation/results/summary.md`
- Offline backup view: `python -m evaluation.replay_view runs\<run>` -> `<run>\replay.html` (`#t=60&play`)
- Sites: `python -m sim.sites --list`; `python -m sim.sites <lat> <lon>` -> which site the point is in
- Demo: `simulation\start_demo.bat` (6 windows) or by hand, see README "Demo run order":
  `amqtt -c simulation\amqtt.yaml` | backend | dashboard | `python -m sim.serve` | `python -m correlator.run` |
  `cd simulation\viewer && npm run dev` -> http://localhost:5174 (once: `npm install`, `.env.local` with the token)
  Viewer: keys 1 Overview, 2 Gate, 3 Follow, 4/R Reset; `?debug=1` FPS counter, `?rain=0`, `?scene=fallback`.
- Batch sim: `python -m sim.run --scenario <name> [--speed 2] [--no-mqtt] [--seed 1]`
- Replay / score: `python -m correlator.replay runs\<run> [--alerts-only]`; `python -m correlator.score runs\*_s1 runs\*storm*`
- 10 storm seeds: `for /L %s in (1,1,10) do python -m sim.run --scenario storm_wind_rain --no-mqtt --quiet --seed %s`
- Scenarios: intruder_walk_along_fence, intruder_climb_at_one_point, vehicle_at_gate, digging_near_post,
  storm_wind_rain, storm_with_intruder, cctv_down_then_intruder, node_failure_during_intrusion, quiet_baseline

## Files (one line each)
- `config.yaml`: all constants: geo (sites list, active_site dj_hostel), world (+ real_nodes node_01 @ s=26.3), mqtt, node, signal, telemetry, classifier, cctv, correlator
- `amqtt.yaml`: demo broker, TCP 1883 + websocket 9001 (un-ignored in `simulation/.gitignore`; root ignores amqtt.yaml)
- `start_demo.bat`: opens broker, backend, dashboard, sim.serve, correlator, viewer in separate cmd windows
- `sim/geo.py`: GeoFrame, sites/active_site/ccw_corners/fence_latlon, `site_at` (point in polygon), `frame_from_config`, `local_perimeter`, `camera_center`
- `sim/world.py`: World: perimeter (active site / perimeter_latlon / rectangle), gate by s or side (`side_midpoint_s`), nodes, cameras
- `sim/sites.py`: CLI: list sites, which site a lat/lon is in
- `sim/events.py`, `sim/signal.py`, `sim/node.py`, `sim/publisher.py`: events, signal model, nodes (+telemetry), MQTT
- `sim/engine.py`: Simulation, RecordingPublisher (-> `StepResult.messages`), `run_headless`, `deep_merge`
- `sim/run.py`: batch CLI + `RunLog` (run folder writer shared with serve)
- `sim/serve.py`: live service: idle nodes, control topic, layout/state/truth topics, PersistentPublisher
- `scenarios/*.yaml`: 9 scenarios
- `correlator/*.py`: nodes, messages, weather, tracking, engine (Correlator), output, run (live), replay, score
- `viewer/`: Vite + plain JS + CesiumJS + mqtt.js. `src/main.js` (wiring, run clearing, camera presets/limits/keys,
  site click), `render.js` (render-on-demand Animator), `scene.js` (terrain, tiles, perf/sharpness settings),
  `site.js` (layout geometry, fencePath, fence, gate, other sites, cameras, labelStyle, insidePolygon), `nodes.js`
  (posts, states at 4 Hz, pulses, coverage gaps), `actors.js`, `incidents.js` (markers, fence-following trails,
  arrows), `weather.js`, `ui.js` (top bar, scenario panel, collapsible panels, legend, notice), `style.css`;
  `scripts/copy-cesium.mjs`; `.env.example` (committed), `.env.local` (token, gitignored)
- `evaluation/experiments.yaml`: seeds (tuning 1-20, evaluation 101-150), match rule, sites, inline 30-min scenarios, E1-E6
- `evaluation/frozen_config.yaml`: frozen copy of config.yaml used by every evaluation run (its sha is in each result)
- `evaluation/runner.py`: site config (rectangle mapping), scenario remap, sweep settings, one job -> run folder + result.json
- `evaluation/metrics.py`: alarm/event matching, detection, false alarms, latency, loc error; `stats.py`: mean + 95% t-CI
- `evaluation/run_all.py`: batch CLI (multiprocessing, resumable); `report.py`: results.csv, summary.md, figures
- `evaluation/replay_view.py` + `replay_view.html`: self-contained offline 2D replay page of a run folder
- `tests/test_sim.py`, `test_correlator.py`, `test_geo_serve.py`, `test_evaluation.py`, `geometry.py` (fixed 320 m test rectangle); `README.md`
- Phase 4 small refactors (output identical, checked byte for byte): `correlator/replay.py` `run_correlator()`,
  `correlator/output.py` `incident_row()`; `requirements.txt` + matplotlib; `.gitignore` eval run logs
- Outside simulation/ (asked for): `frontend/src/components/FenceLine.jsx` (labels readable with 10+ nodes)

## Results
DJ Hostel geometry (210.2 m, 8 sim nodes, spacing 26.3 m), seed 1 unless noted, runs `runs/20261208_0719*`:
walk 14 alerts -> 2 confirmed incidents, 1 track s 28 -> 92 (+s 1.6 m/s), loc err 3.7/9.6 m, latency 16.5 s;
climb 1 confirmed, climb loc err 8.1 mean (26.6 max incl. the inside walk), approach walk not detected (2/3 events);
node failure: 1 track s 79 -> 171 with `coverage_gap:sim_06`, latency 10.5 s; digging confirmed, 5.0 m err;
cctv_down 2/2 (verified, then sensors only); quiet 0 alerts; storm x10: 7 alerts, 0 confirmed (alerts-only also 0);
storm_with_intruder x10: caught 10/10 (3.5-6.5 s), but 1 false confirmed incident (seed 4);
vehicle_at_gate: both events detected, but 1 FALSE confirmed track on the north side (s 128 -> 142): on this small
site (~75 x 37 m) the vehicle is heard by far nodes. Not tuned (see Known issues).
Older rectangle results (Phase 2/3) are superseded; the correlator unit tests still run on that rectangle.
Live check 2026-12-08 (amqtt + sim.serve + correlator.run + viewer, headless Chrome over CDP, Google 3D tiles):
fence on the real hostel boundary after the 21.0 m tiles offset; walk trail follows the fence round the SE corner;
Stop / new run clears to the 40 static entities; node failure t = 54-87 s: sim_06 offline (grey) + coverage gap +
`gap sim_06` badge; labels do not stack; 1366x768 and 1920x1080 layouts; click-to-check site (inside / outside);
no console errors. FPS in headless SwiftShader (~1 fps, throttled) is NOT a GPU number: 30 fps not yet measured
on the integrated-GPU laptop (open `?debug=1`).

## Decisions (with reason)
Phases 1-2 (unchanged): confusion 0.80 diagonal (never tuned up); telemetry uses no RNG; messages.csv = replay input;
correlator pure logic with time passed in; `confirmed` = alarm (neighbour rule and not weather-suppressed); design
params tuned on sim runs only (level_margin 4.5 dB, track timeout 30 s, level_join 1 spacing, source_agree 3).
Phase 3:
- Geo: flat-earth ENU in `sim/geo.py`; the viewer does no projection maths: sim.serve publishes lat/lon (layout,
  truth) and the correlator adds `lat`, `lon`, `uncertainty_m` to incidents.
- Viewer gets everything over MQTT (retained layout/state) -> one source of truth (config.yaml), no duplicated config.
- sim.serve runs an endless empty "idle" scenario between runs (nodes keep heartbeats/telemetry); each scenario run
  writes a normal run folder; node clients persist across runs (PersistentPublisher).
- Correlator live: unconfirmed emissions go to `system/watch` (CSV unchanged); `system/weather` retained flag.
  New correlator session when sim/state announces a new scenario run (found live: a new walker linked to the previous
  run's climb track, inheriting its class/velocity and breaking gap prediction). Only the run boundary is used, never
  truth; `--no-session-reset` disables it.
- Uncertainty radius: spacing/2 with one localising node, spacing/4 with several; grows while predicting.
Follow-up (2026-12-08):
- Sites: `geo.sites` list + `geo.active_site` (DJ Hostel; industry and RVCE campus have `corners: null` until
  surveyed). Corners in any winding are put counter-clockwise (so positive fence offsets stay inside, no world.py
  orientation logic); frame origin = first CCW corner (DJ Hostel: SW corner, s = 0, south side first like the old
  rectangle). Gate by side (`side_midpoint_s`: segment whose outward normal faces that way). Only the active site is
  simulated; other sites are drawn and used for the "which site" lookup.
- Scenarios scaled by 210.2/320 and kept on the same named side / same node relation (climb moved to s = 86 so it
  stays on the short east side); waypoints recomputed with `fence_offset_point`. node_01 at s = 26.3 (sim_02/03 midway).
- Correlator unit tests use a fixed rectangle (`tests/geometry.py`) so their hand-computed numbers do not depend on
  the deployment site; scenario tests use the real config. Climb loc-error test = half the real spacing (13.1 m).
- Viewer heights: Google tiles are 21 m above World Terrain here; median (tiles - terrain) at corners/nodes/gate is
  added to every height (robust to a tree over one sample). Polylines also get depthFailMaterial.
- Rendering: requestRenderMode + maximumRenderTimeChange 1 s; `render.js` Animator requests frames only while
  pulses, gap blink, marker glide, actors, rain, follow or a camera flight are active; telemetry batched to 4 Hz;
  node/incident/camera colours set on change (no per-frame colour callbacks). Tiles SSE 24, cache 256 MB (Google
  default 1.5 GB), globe SSE 3, no shadows; rain 600/s x 1.0 s in 150 m.
- Node offline = status topic OR sim/truth offline_nodes (truth is viewer-only; the correlator still never sees it).
- Labels rasterised at 2x, scale 0.5; node 260 m / camera 400 m / actor 250 m hide distance; gap label below fence.
- Map click: ray vs a horizontal plane at site ground height (bare ellipsoid was 3.5 km off: campus ~900 m up).
- Render errors restart the render loop (a Cesium ellipse-axis race once stopped rendering; fixed at the source too).
- No static-copy Vite plugin: `scripts/copy-cesium.mjs` (postinstall/predev/prebuild) copies Cesium assets.

Phase 4 (2026-12-08):
- Evaluation is headless and in memory: sim -> messages -> `run_correlator` twice (alerts only; alerts+telemetry), no
  MQTT, fixed start time (reproducible). Three modes scored with one rule set (`evaluation/metrics.py`).
- Matching: alarm row matches an intrusion active within the last 5 s (= incident window) and within 2 x the site's
  BASELINE 8-node spacing along the fence; fixed per site so sparse layouts in E3 are not scored more leniently.
  Raw alarm = each alert at its node; correlated alarm = each ever-confirmed incident. Closing/predicted rows are
  not used for localisation error.
- Aggregation per seed first (pooling scenarios in E3-E5), then mean ± 95% Student-t CI over seeds.
- Rectangle site: scenarios, gate, cameras, node offset mapped by relative arc length, same distance from the fence.
- Real node_01 dropped from evaluation (not simulated). E5 failures: random nodes, random time 5-40 s, own RNG.
- Run logs gzipped (events, ticks, alerts, incidents) in `evaluation/results/E*/runs/` (~0.5 GB, gitignored);
  summary.md, results.csv and figures are committed.

## Known issues / TODO
- Phase 4 full run was killed at 5547/6800 runs (system low on memory, not a code error): E5 (800) and 53 E4 runs
  missing. Finish with `python -m evaluation.run_all` (resumes, ~3 min), then check summary.md/figures and fill in the
  Results numbers. Results so far record git `304d237655-dirty` (Phase 4 code not yet committed): after committing,
  `python -m evaluation.run_all --force` (~30 min) re-runs them under the clean commit hash.
- Weather is spatially uniform, so with 8 nodes both sites give identical RAW storm alerts per seed (E2); only the
  correlated numbers differ between sites.
- 30 fps on the integrated-GPU laptop not measured yet: open http://localhost:5174/?debug=1 and note the FPS.
- Small site: vehicle_at_gate gives a false confirmed track on the far (north) side; storm_with_intruder 1/10 seeds a
  false confirmed incident. Correlator not retuned (design params were set on the 320 m rectangle); revisit with
  field recordings (Phase 5) or in Phase 4 analysis. Climb approach walk (outside, east) not detected.
- Sites `industry` and `rvce_campus`: names and corners to be added; their gate sides too.
- Heights: tiles offset is one number for the site; photoreal trees/roofs are not used for placement.
- Walker latency: first node's incident is only WATCH until the 2nd node hears it.
- Two intruders close together merge into one incident. Live correlator uses receive time (sim must run at speed 1).
- sim.serve and sim.run use the same MQTT client ids: do not run both at once. No node restore after a failure.

## Notes for the next phase (Phase 5: calibration)
- Re-run `python -m evaluation.run_all --force` after calibrating CAL constants: copy the new config to
  `evaluation/frozen_config.yaml` first (any change there invalidates old runs). Tune only on `--seeds tuning`.
- Demo fallback: pre-build replay pages with `python -m evaluation.replay_view <run> --no-open`.

