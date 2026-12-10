# Simulation progress
## Status
- Phase 1: done (2026-12-04) | Phase 2: done (2026-12-04) | Phase 3: done (2026-12-04; follow-up 2026-12-08: real site,
  multi-site config, viewer fixes/performance/UX) | Phase 4: done 2026-12-08 (+ follow-up: two-way detection,
  per-scenario FA, E3R placement check, key_results.md; additions: E2N non-uniform weather, node_01 telemetry,
  live test steps; 9200 runs) | Phase 4b (correlator config v2): done 2026-12-08 (tuned on 1-20, evaluated on
  101-150, stress test + diagnosis; v2 recommended for ~26 m spacing only) | Phase 5: in progress (2026-12-10:
  device mic model + piezo integrated in the bridge; calibration of CAL constants not started)

## How to run (current)
From the repo root, in cmd: `venv\Scripts\activate`, then `pip install -r simulation\requirements.txt` (once).
- Tests: `cd simulation && python -m pytest -q` (68 tests: 12 sim + 22 correlator + 9 geo/serve/sites + 25 evaluation)
- Evaluation: `python -m evaluation.run_all [--quick] [--only E1,E2] [--force] [--rescore] [--report-only] [--workers N]`
  (quick ~3.5 min; full 9200 runs ~1 h with 4 workers (E2N alone 400 runs ~15 min); resumable; `--rescore` = re-score
  saved logs with the current metrics, ~5 min) -> `evaluation/results/summary.md`, `key_results.md` (one page),
  `E*/results.csv`, `E*/events_results.csv` (per event), `figures/`. `--only` limits simulation; the report is always complete
- Config v2: `python -m evaluation.run_all --config v2 [--only ...]` -> `evaluation/results_v2/` (own report; v1 vs v2
  table appended to both folders' summary.md/key_results.md and `results_v2/v1_vs_v2.md`; refresh v1's with
  `python -m evaluation.run_all --report-only`, ~3-5 min). Tuning: `python -m evaluation.tune_v2 build|eval` (seeds 1-20);
  diagnosis: `python -m evaluation.diag_v2_cutter --weather uniform|T1` (seeds 1-20, ~45 s each)
- Bridge (ml/, cmd): `python live_mic_bridge.py --port COM12 [--legacy] [--no-piezo-model]`; no ESP32:
  `python live_mic_bridge.py --wav real\R1\s1_A_dig_5m_01.wav --no-mqtt`; tests: `python -m pytest -q test_bridge_piezo.py` (6)
- Live test with the real node: `LIVE_TEST.md`; then `python -m correlator.live_summary runs\live_<timestamp>`
- Offline backup view: `python -m evaluation.replay_view runs\<run>` -> `<run>\replay.html` (`#t=60&play`)
- Sites: `python -m sim.sites --list`; `python -m sim.sites <lat> <lon>` -> which site the point is in
- Demo: `simulation\start_demo.bat` (6 windows) or by hand, see README "Demo run order":
  `amqtt -c simulation\amqtt.yaml` | backend | dashboard | `python -m sim.serve` | `python -m correlator.run` |
  `cd simulation\viewer && npm run dev` -> http://localhost:5174 (once: `npm install`, `.env.local` with the token)
  Viewer: keys 1 Overview, 2 Gate, 3 Follow, 4/R Reset; `?debug=1` FPS counter, `?rain=0`, `?scene=fallback`.
- Batch sim: `python -m sim.run --scenario <name> [--speed 2] [--no-mqtt] [--seed 1]`
- Replay / score: `python -m correlator.replay runs\<run> [--alerts-only]`; `python -m correlator.score runs\*_s1 runs\*storm*`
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
- `viewer/`: Vite + plain JS + CesiumJS + mqtt.js (`src/`: main, render, scene, site, nodes, actors, incidents, weather,
  ui, style.css); `scripts/copy-cesium.mjs`; `.env.example` (committed), `.env.local` (token, gitignored)
- `evaluation/experiments.yaml`: seeds (tuning 1-20, evaluation 101-150), match rule, sites, inline 30-min scenarios, E1-E6
- `evaluation/frozen_config.yaml`: v1 frozen config (45525c7a0a79), used by every v1 evaluation run (sha in each result)
- `evaluation/frozen_config_v2.yaml`: v2 (3f3f8636504f) = v1 + `correlator.weather.baseline_window_s/consistency_share`
- `evaluation/tune_v2.py`: v2 tuning harness (seeds 1-20; caches sims in `results_tuning_v2/`, gitignored);
  `tuning_v2.md`: tuning record; `compare_v2.py`: v1 vs v2 findings + tables + stress metrics (called by report.py);
  `diag_v2_cutter.py` -> `diag_v2_cutter.md/.json`: midway-cutter diagnosis (v1 / A / B / A+B)
- `evaluation/runner.py`: site config (rectangle mapping), scenario remap, sweep settings, one job -> run folder + result.json
- `evaluation/metrics.py`: alarm/event matching, detection, false alarms, latency, loc error; `stats.py`: mean + 95% t-CI
- `evaluation/run_all.py`: batch CLI (multiprocessing, resumable); `report.py`: results.csv, summary.md, figures
- `evaluation/replay_view.py` + `replay_view.html`: self-contained offline 2D replay page of a run folder
- `tests/test_sim.py`, `test_correlator.py`, `test_geo_serve.py`, `test_evaluation.py`, `geometry.py` (fixed 320 m test rectangle); `README.md`
- Outside simulation/ (asked for): `frontend/src/components/FenceLine.jsx` (labels readable with 10+ nodes);
  `ml\live_mic_bridge.py` (old version in `live_mic_bridge.py.bak`): + telemetry, `--no-telemetry`; Phase 5: device mic
  model + causal smoothing, vibration detector, piezo classifier, `piezo_health` in heartbeats (see ml/README)
- Phase 5 (ml/, user-supplied): `models/acoustic_device*`, `models/piezo_sim*`, `vibration_detector.py`, `real/` (R1,R4 spot A;
  R5,R6 spot B), `outputs/real/`, `real_eval.py`, `improve.py`, `train_device.py`, `train_piezo.py`, `vib_check.py`;
  `predict_audio.py` (+ device model, digging, `--legacy`), `record_session.py` (no-overwrite); `test_bridge_piezo.py` (mine)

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
  (uniform 0.0): v1's telemetry mode worse than alerts-only (exposed/gust-hit nodes pass the local-peak test).
- Phase 4b, v1 -> v2 (same seeds): E2N storm FA/h 3.0 -> 0.1 [4.0 -> 0.4]; E1, E5, E3R unchanged (<= 0.01); DJ vehicle
  FI 1.22 -> 1.26 (within CI). Cost: stationary cutter midway on the 40 m rectangle confirmed 0.86 -> 0.14 (E2) /
  0.98 -> 0.28 (E2N), lost after 60 s 0.92 / 0.90 (v1 0.46 / 0.30); at a node and on DJ (26 m): 100% in both.
Phase 3 live check 2026-12-08: viewer OK on the real site (commit 304d237); 30 fps not yet measured (`?debug=1`).

## Decisions (with reason)
Phases 1-2 (unchanged): confusion 0.80 diagonal (never tuned up); telemetry uses no RNG; messages.csv = replay input;
correlator pure logic with time passed in; `confirmed` = alarm (neighbour rule and not weather-suppressed); design
params tuned on sim runs only (level_margin 4.5 dB, track timeout 30 s, level_join 1 spacing, source_agree 3).
Phase 3 (+ follow-up): flat-earth ENU in `sim/geo.py`, sim.serve/correlator publish lat/lon (viewer does no
projection maths); viewer gets everything over MQTT (retained layout/state, single source = config.yaml); sim.serve
runs an endless idle scenario between runs; correlator starts a new session at each new sim run (run boundary only,
never truth; `--no-session-reset`); uncertainty radius spacing/2 (one node), /4 (several), grows while predicting.
Sites: `geo.sites` + `geo.active_site` (DJ Hostel), corners CCW, origin first CCW corner (SW), gate by side; scenarios
scaled by 210.2/320 on the same named side; node_01 at s = 26.3. Correlator unit tests use a fixed rectangle
(`tests/geometry.py`). Viewer: heights = terrain + median tiles offset; render-on-demand; tiles SSE 24 / 256 MB.

Phase 4 (2026-12-08):
- Evaluation is headless and in memory: sim -> messages -> `run_correlator` twice (alerts only; alerts+telemetry), no
  MQTT, fixed start time (reproducible). Three modes scored with one rule set (`evaluation/metrics.py`).
- Matching: alarm row matches an intrusion active within the last 5 s and within 2 x the site's BASELINE 8-node
  spacing (fixed per site). Raw alarm = each alert; correlated alarm = each ever-confirmed incident (WATCH view also
  counts unconfirmed, non-suppressed rows). Scoring fixes: closing rows ignored; carry-over credit only with sensor
  evidence of the new event or still open (not predicted) > 5 s after its start. No correlator bug found.
- E3R (follow-up): E3 with the node layout shifted by a random fraction of a spacing per seed (`node_count_random_phase`,
  own RNG) instead of moving the events: same relative randomisation, keeps the gate/camera meaning of scenarios.
- Aggregation per seed first (pooling scenarios in E3-E5), then mean ± 95% Student-t CI over seeds. Rectangle site:
  scenarios, gate, cameras, node offset mapped by relative arc length. E3 kept for reference; use E3R for spacing.
- E2N weather model (`signal.environment.nonuniform`, off by default, all CAL): front 5 m/s (random direction),
  shelter 3 dB, rain patches 80 m ±50% drifting 2 m/s; same total energy, own RNG (off = bit-identical sim).
  Experiments may override only `signal` (`sim_overrides`); config_sha then `<frozen sha>+<overrides hash>`.
- Provenance: `-dirty` only for changes in sim/, correlator/, scenarios/, evaluation/ code/yaml; results folders, run
  logs, caches and evaluation .md are excluded (they change during a run).
- node_01 telemetry (bridge): excess = rise over each channel's own calibration RMS; quiet windows = normal_noise.
- Real node_01 dropped from evaluation (not simulated). E5 failures: random nodes, random time 5-40 s, own RNG.
- Run logs gzipped (events, ticks, alerts, incidents) in `evaluation/results/E*/runs/` (~0.5 GB, gitignored);
  summary.md, results.csv and figures are committed.

## Phase 4b: correlator config v2 (weather rejection robust to non-uniform weather)
v1 (`frozen_config.yaml`, 45525c7a0a79) and its results are unchanged. Diagnosis (tuning seeds, v1): the ENVIRONMENTAL
flag is on ~100% of each storm; false alarms are evidence passing the local-peak exception (exposed / gust-hit node),
confirmed by the neighbour rule with SCATTERED classes. Candidates considered (written before tuning): (A) per-node
baseline peak test, (B) class consistency in weather, (C) temporal co-movement (not built: needs lag handling for
travelling gusts, harder to explain). Objective/constraints were pre-declared before scoring: see `evaluation/tuning_v2.md`.
- v2 = A + B (config switches; absent/null = v1, checked: v1 replays bit-identically in the tuning harness):
  (A) `weather.baseline_window_s: 60`: local-peak test on each node's rise over its own 60 s median excess
  (`WeatherMonitor.peak_levels`). (B) `weather.consistency_share: 0.7`: if any of a track's class evidence arrived in
  an environmental period (`Evidence.env`), confirmation counts only the fused class, which must hold >= 70% of the
  class score (`Correlator._consistent`).
- Tuning (seeds 1-20): storm FA/h 2.92 (v1) -> 0.43 (v2); config.yaml (live) carries the v2 keys. Stress scenarios
  `storm_stationary_cutter_node` / `_midway` (E2/E2N `stress_scenarios`, added before evaluation). Diagnosis: A's own
  60 s median absorbs a stationary intruder (rise 9.9 -> 0.1 dB after 60 s): details in `tuning_v2.md`, `diag_v2_cutter.md`.
- Decision: v2 recommended for ~26 m spacing (DJ Hostel); NOT validated for 40 m (use v1 or a v3 there). Write-up
  (all numbers generated from runs + diag json) in summary.md / key_results.md (both folders) and v1_vs_v2.md.
- Seeds 101-150 are now USED for v1 and v2 (incl. stress). Any v3: tune on 1-20 incl. stress scenarios, evaluate on
  NEW seeds 151-200 (needs a `--seeds` set for them; not added yet). Candidate v3 fix (not implemented): freeze a
  node's baseline while it has non-noise class evidence or belongs to an open incident, or low percentile over a
  longer window.

## Phase 5 so far (2026-12-10): node_01 bridge
- Mic model = device-adapted (5 classes incl. digging). Held-out (card, smooth 3): leave-one-round-out win acc 0.49 /
  macro-F1 0.48 / take acc 0.64; spot A->B 0.44/0.42/0.54; B->A 0.39/0.32/0.46. Much lower than the simulator's
  0.80 confusion diagonal: the sim default was NOT changed (rule: never tune; if changed, only DOWN to measured values,
  decide in the calibration step and re-run the evaluation).
- Smoothing: average of the last 3 SOUND windows; a quiet window clears it (no onset delay). Mic alone sets alert
  class/confidence; piezo fields (`vibration`, `vib_class`, `vib_conf`; telemetry also `piezo_health`) are reported only.
- Piezo classifier: 74% on SIMULATED test only; field validation pending (session piezo not ground-coupled: 0.21).
- Status topic stays plain "online"/"offline" (backend format); `piezo_health` goes in heartbeats (sent at once on change).
- Checked: backend `schema.Alert`/`Heartbeat` and the correlator parse the new messages (extra fields ignored);
  backend/frontend already know "digging" (no change).
- Piezo health badge (asked, backend owner informed): backend stores the latest heartbeat `piezo_health` per node
  (`nodes.piezo_health`, added in place to old DBs), `/nodes` returns it, a change pushes `node_status` on the
  WebSocket; Nodes page card shows ok/stuck/offset (dimmed = last known while offline). Existing fields/status unchanged.
- No no-data timeout existed in the repo bridge (nothing to keep).

## Known issues / TODO
- Small site: vehicle_at_gate false confirmed incidents on the far side (1.22/run, E1); storm_with_intruder 0.08/run.
  Short single-node walks (climb approach/inside) often not confirmed. Correlator not retuned; revisit in Phase 5
  (tuning only on seeds 1-20).
- E2/E6 weather is spatially uniform (identical raw weather alerts on both sites per seed); E2N's non-uniform model
  is uncalibrated. Bridge: quiet windows can sit 4-6 dB over the calibration floor (quiet = below 2x RMS), above the
  correlator's 4.5 dB level margin: check with live_summary in the live test (Phase 5 calibration).
- Sites `industry` and `rvce_campus`: names and corners to be added; their gate sides too.
- Walker latency: first node's incident is only WATCH until the 2nd node hears it.
- Two intruders close together merge into one incident. Live correlator uses receive time (sim must run at speed 1).
- sim.serve and sim.run use the same MQTT client ids: do not run both at once. No node restore after a failure.

## Notes for the next phase (Phase 5: calibration)
- Re-run `python -m evaluation.run_all --force` after calibrating CAL constants: copy the new config to
  `evaluation/frozen_config.yaml` first (any change there invalidates old runs). Tune only on `--seeds tuning`.
- Demo fallback: pre-build replay pages with `python -m evaluation.replay_view <run> --no-open`.

