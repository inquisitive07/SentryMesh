# Simulation progress
## Status
- Phase 1: done (2026-12-04) | Phase 2: done (2026-12-04) | Phase 3: done (2026-12-04; follow-up 2026-12-08: real site,
  multi-site config, viewer fixes/performance/UX) | Phase 4: done 2026-12-08 (+ follow-up: two-way detection,
  per-scenario FA, E3R placement check, key_results.md; additions: E2N non-uniform weather, node_01 telemetry,
  live test steps; 9200 runs) | Phase 5: not started

## How to run (current)
From the repo root, in cmd: `venv\Scripts\activate`, then `pip install -r simulation\requirements.txt` (once).
- Tests: `cd simulation && python -m pytest -q` (59 tests: 12 sim + 17 correlator + 9 geo/serve/sites + 21 evaluation)
- Evaluation: `python -m evaluation.run_all [--quick] [--only E1,E2] [--force] [--rescore] [--report-only] [--workers N]`
  (quick ~3.5 min; full 9200 runs ~1 h with 4 workers (E2N alone 400 runs ~15 min); resumable; `--rescore` = re-score
  saved logs with the current metrics, ~5 min) -> `evaluation/results/summary.md`, `key_results.md` (one page),
  `E*/results.csv`, `E*/events_results.csv` (per event), `figures/`. `--only` limits simulation; the report is always complete
- Live test with the real node: `LIVE_TEST.md`; then `python -m correlator.live_summary runs\live_<timestamp>`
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
- `sim/events.py`, `sim/signal.py`, `sim/node.py`, `sim/publisher.py`: events, signal model (+ NonUniformWeather), nodes (+telemetry), MQTT
- `sim/engine.py`: Simulation, RecordingPublisher (-> `StepResult.messages`), `run_headless`, `deep_merge`
- `sim/run.py`: batch CLI + `RunLog` (run folder writer shared with serve)
- `sim/serve.py`: live service: idle nodes, control topic, layout/state/truth topics, PersistentPublisher
- `scenarios/*.yaml`: 9 scenarios
- `correlator/*.py`: nodes, messages, weather, tracking, engine (Correlator), output, run (live), replay, score,
  live_summary (report of a live session: per-node messages, node_01 telemetry/alerts/incidents)
- `LIVE_TEST.md`: steps for the live test (real node_01 bridge + sim.serve + correlator.run) and what to report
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
- Outside simulation/ (asked for): `frontend/src/components/FenceLine.jsx` (labels readable with 10+ nodes);
  `ml\live_mic_bridge.py` (ml/ now inside the repo, untracked; old version in `live_mic_bridge.py.bak`): + telemetry, `--no-telemetry`

## Results
Phase 4 (`evaluation/results/key_results.md` / `summary.md`, seeds 101-150, mean ± 95% CI; corr. = alerts+telemetry;
DJ Hostel [rectangle]):
- Storm 30 min (E2): raw 11.1 ± 1.4 false alarms/h -> alerts-only 0.8 -> corr. 0.0 [0.0]; E6 x1.0: 53.7/h -> 0.1/h.
- E1 (7 intrusion scenarios): 24.1 raw alerts/run -> 1.6 confirmed incidents [17.2 -> 1.8]; loc error 5.3 vs 10.8 m
  [7.4 vs 10.2]; detection confirmed 1.00, WATCH-or-confirmed 1.00, raw 1.00 [0.92 / 0.97 / 1.00].
- Costs: walk latency 7.6 s vs raw 0.8 s [10.2 vs 2.0]; DJ vehicle_at_gate 1.22 false confirmed incidents/run [0];
  rect climb approach walk confirmed 0.60 (WATCH-or-confirmed 1.00), inside walk 0.64 (0.64) vs raw 1.00/0.98;
  E5 3 failed nodes: corr. 0.78 vs raw 0.85 [0.55 vs 0.72].
- E3R (random layout): rect detection corr. 0.61 -> 0.97, latency 14.2 -> 4.4 s from 6 to 16 nodes (monotone);
  E3's raw 0.86 at 10-12 nodes and the 32 m latency spike were placement artefacts of the fixed layout.
- E2N non-uniform weather (storm, FA/h): raw 23.9 [27.3] (uniform 11.1), alerts-only 1.7 [2.4], alerts+tel. 3.0 [4.0]
  (uniform 0.0): telemetry mode now worse than alerts-only; exposed/gust-hit nodes pass the local-peak test. Not retuned.
Phase 3 live check 2026-12-08: viewer OK on the real site (commit 304d237); 30 fps not yet measured (`?debug=1`).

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
- Sites: `geo.sites` + `geo.active_site` (DJ Hostel; industry/RVCE `corners: null`). Corners put counter-clockwise
  (positive offsets inside); origin = first CCW corner (DJ: SW, s = 0); gate by side. Only the active site is simulated.
- Scenarios scaled by 210.2/320 and kept on the same named side / same node relation (climb moved to s = 86 so it
  stays on the short east side); waypoints recomputed with `fence_offset_point`. node_01 at s = 26.3 (sim_02/03 midway).
- Correlator unit tests use a fixed rectangle (`tests/geometry.py`) so their hand-computed numbers do not depend on
  the deployment site; scenario tests use the real config. Climb loc-error test = half the real spacing (13.1 m).
- Viewer: heights = terrain + median (tiles - terrain) offset; render-on-demand (`render.js` Animator, telemetry
  batched 4 Hz, colours set on change, tiles SSE 24 / 256 MB cache); node offline = status topic or sim/truth;
  map click = ray vs plane at site height; render errors restart the loop; Cesium assets via `scripts/copy-cesium.mjs`.

Phase 4 (2026-12-08):
- Evaluation is headless and in memory: sim -> messages -> `run_correlator` twice (alerts only; alerts+telemetry), no
  MQTT, fixed start time (reproducible). Three modes scored with one rule set (`evaluation/metrics.py`).
- Matching: alarm row matches an intrusion active within the last 5 s (= incident window) and within 2 x the site's
  BASELINE 8-node spacing along the fence; fixed per site so sparse layouts in E3 are not scored more leniently.
  Raw alarm = each alert at its node; correlated alarm = each ever-confirmed incident (WATCH-or-confirmed view also
  counts unconfirmed, non-suppressed rows). Two SCORING bugs found and fixed (no correlator bug found):
  (1) closing rows (old position, 5 s after the evidence) are ignored; (2) carry-over: an incident open before an
  event starts at the same spot is credited only if the sensors produced evidence of that event (ground-truth
  attributed alert, or telemetry class vote >= 0.5 for alerts+telemetry modes) or it is still open, not predicted,
  > 5 s after the event start. A first version without the evidence clause under-counted (walker alerts that join
  the open climb incident are real detections). Predicted rows are not used for localisation error.
- E3R (follow-up): E3 with the node layout shifted by a random fraction of a spacing per seed (`node_count_random_phase`,
  own RNG) instead of moving the events: same relative randomisation, keeps the gate/camera meaning of scenarios.
- Aggregation per seed first (pooling scenarios in E3-E5), then mean ± 95% Student-t CI over seeds.
- Rectangle site: scenarios, gate, cameras, node offset mapped by relative arc length, same distance from the fence.
- E2N weather model (`signal.environment.nonuniform`, off by default, all CAL): gusts = the shared gust process
  delayed by a front crossing the site at 5 m/s (random direction), per-node shelter (3 dB, mean power 1), patchy
  rain (80 m cells, ±50%, drifting 2 m/s). Same total energy as uniform, own RNG stream: with it off the sim is
  bit-identical (checked against the stored E2 runs). Turned on per experiment via `sim_overrides` (only `signal`
  allowed, never correlator/classifier); results then carry config_sha `<frozen sha>+<overrides hash>`.
- Provenance: `-dirty` only for changes in sim/, correlator/, scenarios/, evaluation/ code/yaml; results folders, run
  logs, caches and evaluation .md are excluded (they change during a run).
- node_01 telemetry (bridge): aud_level = mic RMS dBFS, noise_floor = mic calibration RMS dBFS, vib_level = piezo dB
  over its own calibration RMS + the same floor, so excess = rise over each channel's own quiet level (the correlator
  and viewer only use level - noise_floor). Quiet windows: normal_noise, top_conf null (like an idle sim node).
- Real node_01 dropped from evaluation (not simulated). E5 failures: random nodes, random time 5-40 s, own RNG.
- Run logs gzipped (events, ticks, alerts, incidents) in `evaluation/results/E*/runs/` (~0.5 GB, gitignored);
  summary.md, results.csv and figures are committed.

## Known issues / TODO
- Small site: vehicle_at_gate false confirmed incidents on the far side (1.22/run, E1); storm_with_intruder 0.08/run.
  Short single-node walks (climb approach/inside) often not confirmed. Correlator not retuned; revisit in Phase 5
  (tuning only on seeds 1-20).
- E2/E6 weather is spatially uniform (identical raw weather alerts on both sites per seed); E2N's non-uniform model
  is uncalibrated. Bridge: quiet windows can sit 4-6 dB over the calibration floor (quiet = below 2x RMS), above the
  correlator's 4.5 dB level margin: check with live_summary in the live test (Phase 5 calibration).
- E3 (fixed layout) is kept for reference; use E3R for spacing conclusions.
- Sites `industry` and `rvce_campus`: names and corners to be added; their gate sides too.
- Heights: tiles offset is one number for the site; photoreal trees/roofs are not used for placement.
- Walker latency: first node's incident is only WATCH until the 2nd node hears it.
- Two intruders close together merge into one incident. Live correlator uses receive time (sim must run at speed 1).
- sim.serve and sim.run use the same MQTT client ids: do not run both at once. No node restore after a failure.

## Notes for the next phase (Phase 5: calibration)
- Re-run `python -m evaluation.run_all --force` after calibrating CAL constants: copy the new config to
  `evaluation/frozen_config.yaml` first (any change there invalidates old runs). Tune only on `--seeds tuning`.
- Demo fallback: pre-build replay pages with `python -m evaluation.replay_view <run> --no-open`.

