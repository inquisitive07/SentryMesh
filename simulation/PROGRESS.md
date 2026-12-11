# Simulation progress
## Status
- Phase 1: done (2026-12-04) | Phase 2: done (2026-12-04) | Phase 3: done (2026-12-04; follow-up 2026-12-08: real site,
  multi-site config, viewer fixes/performance/UX) | Phase 4: done 2026-12-08 (+ follow-up: two-way detection,
  per-scenario FA, E3R placement check, key_results.md; additions: E2N non-uniform weather, node_01 telemetry,
  live test steps; 9200 runs) | Phase 4b (correlator config v2): done 2026-12-08 (tuned on 1-20, evaluated on
  101-150, stress test + diagnosis; v2 recommended for ~26 m spacing only) | Phase 5: in progress (2026-12-10:
  device mic model + piezo integrated in the bridge; calibration of CAL constants not started) | Phase 5c (measured
  node classifier option): done 2026-12-10 | Phase 4c (correlator v3 for the measured classifier): tuned + frozen
  2026-12-11; final evaluation on seeds 201-250 PENDING (user runs it)

## How to run (current)
From the repo root, in cmd: `venv\Scripts\activate`, then `pip install -r simulation\requirements.txt` (once).
- Tests: `cd simulation && python -m pytest -q` (78 tests: 12 sim + 28 correlator + 9 geo/serve/sites + 29 evaluation)
- Evaluation: `python -m evaluation.run_all [--quick] [--only E1,E2] [--force] [--rescore] [--report-only] [--workers N]`
  (quick ~3.5 min; full 9200 runs ~1 h, 4 workers; resumable) -> `evaluation/results/` summary.md, key_results.md,
  `E*/results.csv`, figures. v2: `--config v2` -> `results_v2/` (+ `v1_vs_v2.md`); tuning `python -m evaluation.tune_v2
  build|eval` (seeds 1-20); diagnosis `python -m evaluation.diag_v2_cutter --weather uniform|T1`
- Phase 4c: `python -m evaluation.tune_v3 build|eval|table <cands.yaml> --clf measured|assumed [--names] [--sets]
  [--sites]` (seeds 1-20; candidates in `evaluation/tune_v3_candidates/`); final: `run_all --seeds v3eval --config
  v1|v2|v3 [--classifier measured] --only E1,E2N,E5` + `compare_classifier --v3`
- Phase 5c: `python -m evaluation.measured_confusion build` (re-runs ml/improve.py, minutes) -> measured_confusion.yaml;
  `python -m evaluation.run_all --seeds new [--config v2] [--classifier measured] --only E1,E2N,E5` (4 folders);
  `python -m evaluation.compare_classifier` -> `evaluation/classifier_compare.md`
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
- `sim/`: geo (GeoFrame, sites, `site_at`), world (perimeter, gate, nodes, cameras), sites (CLI), events, signal
  (+ NonUniformWeather), node (Classifier, AlertGate, telemetry), publisher, engine (Simulation, `deep_merge`),
  run (batch CLI + RunLog), serve (live service: idle nodes, control/layout/state/truth topics)
- `scenarios/*.yaml`: 9 scenarios
- `correlator/*.py`: nodes, messages, weather, tracking, engine (Correlator), output, run (live), replay, score,
  live_summary (report of a live session: per-node messages, node_01 telemetry/alerts/incidents)
- `LIVE_TEST.md`: steps for the live test (real node_01 bridge + sim.serve + correlator.run) and what to report
- `viewer/`: Vite + plain JS + CesiumJS + mqtt.js (`src/`: main, render, scene, site, nodes, actors, incidents, weather,
  ui, style.css); `scripts/copy-cesium.mjs`; `.env.example` (committed), `.env.local` (token, gitignored)
- `evaluation/experiments.yaml`: seed sets (tuning 1-20, evaluation 101-150, new 151-200, v3eval 201-250), match, sites, E1-E6
- `evaluation/frozen_config.yaml` v1 (45525c7a0a79); `_v2.yaml` (3f3f8636504f) = v1 + baseline_window_s/consistency_share;
  `_v3.yaml` (ef4642f460fe) = v1 + baseline_window_s/baseline_freeze_s
- `evaluation/tune_v2.py` -> `tuning_v2.md`; `compare_v2.py` (v1 vs v2, stress metrics); `diag_v2_cutter.py/.md/.json`
- `evaluation/tune_v3.py` + `tune_v3_candidates/*.yaml` -> `tuning_v3.md` (cache/replays in `results_tuning_v3/`)
- `evaluation/measured_confusion.py` -> `measured_confusion.yaml`; `compare_classifier.py` -> `classifier_compare.md`
  (5c), `--v3` -> `v3_compare.md` (4c)
- `evaluation/runner.py` (one job -> run folder), `metrics.py`, `stats.py`, `run_all.py` (batch CLI), `report.py`,
  `replay_view.py/.html` (offline 2D replay)
- `tests/`: test_sim, test_correlator, test_geo_serve, test_evaluation, geometry.py (fixed 320 m rectangle); `README.md`
- Outside simulation/ (asked for): `frontend/src/components/FenceLine.jsx`; `ml\live_mic_bridge.py` (+ telemetry,
  device mic model, vibration detector, piezo classifier, `piezo_health`; see ml/README). ml/ Phase 5 files are
  user-supplied (models, `real/` R1,R4 spot A / R5,R6 spot B, real_eval, improve, train_*); `test_bridge_piezo.py` mine

## Results
Phase 4 (`results/key_results.md`, seeds 101-150, mean ± 95% CI; corr. = alerts+tel.; DJ Hostel [rectangle]):
- E2 storm: raw 11.1 FA/h -> alerts-only 0.8 -> corr. 0.0 [0.0]; E6 x1.0: 53.7 -> 0.1/h.
- E1: 24.1 raw alerts/run -> 1.6 incidents [17.2 -> 1.8]; loc error 5.3 vs 10.8 m; detection conf. 1.00 [0.92].
- Costs: walk latency 7.6 vs 0.8 s; DJ vehicle_at_gate 1.22 false incidents/run; rect climb approach conf. 0.60;
  E5 3 failed: corr. 0.78 vs raw 0.85 [0.55 vs 0.72]. E3R: rect detection 0.61 -> 0.97 from 6 to 16 nodes.
- E2N storm FA/h: raw 23.9 [27.3], alerts-only 1.7, alerts+tel. 3.0 [4.0]. v2: 3.0 -> 0.1 [4.0 -> 0.4], E1/E5/E3R
  unchanged; cost: midway cutter on the 40 m rectangle confirmed 0.86 -> 0.14 (E2) / 0.98 -> 0.28 (E2N).
Phase 3 live check 2026-12-08: viewer OK on the real site; 30 fps not yet measured (`?debug=1`).

## Decisions (with reason)
Phases 1-2 (unchanged): confusion 0.80 diagonal (never tuned up); telemetry uses no RNG; messages.csv = replay input;
correlator pure logic with time passed in; `confirmed` = alarm (neighbour rule and not weather-suppressed); design
params tuned on sim runs only (level_margin 4.5 dB, track timeout 30 s, level_join 1 spacing, source_agree 3).
Phase 3: flat-earth ENU (`sim/geo.py`); sim.serve/correlator publish lat/lon; viewer gets everything over MQTT
(retained layout/state); correlator new session per sim run; uncertainty radius spacing/2 (one node), /4 (several).
Sites: `geo.sites` + `active_site` (DJ Hostel), corners CCW, gate by side; scenarios scaled 210.2/320; node_01 s=26.3.
Correlator unit tests use a fixed rectangle (`tests/geometry.py`). Viewer: render-on-demand, tiles SSE 24 / 256 MB.

Phase 4 (2026-12-08):
- Headless in-memory evaluation: sim -> messages -> `run_correlator` twice (alerts only; alerts+telemetry), fixed
  start time (reproducible); three modes, one rule set (`metrics.py`).
- Matching: alarm within 5 s and 2 x the site's baseline 8-node spacing. Raw alarm = alert; correlated = ever-confirmed
  incident (WATCH view also unconfirmed, non-suppressed). Closing rows ignored; carry-over credit only with new evidence.
- E3R: node layout shifted by a random fraction of a spacing per seed (own RNG). Aggregation per seed first, then
  mean ± 95% t-CI. Rectangle: scenarios/gate/cameras mapped by relative arc length.
- E2N weather (`signal.environment.nonuniform`, off by default, CAL): front 5 m/s, shelter 3 dB, rain patches 80 m;
  same total energy, own RNG. Experiments override only `signal`; config_sha `<frozen>+<overrides hash>`.
- Provenance `-dirty` = code/yaml changes in sim/, correlator/, scenarios/, evaluation/. node_01 not simulated in the
  evaluation. E5 failures: random nodes at 5-40 s, own RNG. Run logs gitignored; summary/results.csv/figures committed.

## Phase 4b: correlator config v2 (weather rejection robust to non-uniform weather)
Record: `evaluation/tuning_v2.md`, `diag_v2_cutter.md`. v2 = v1 + (A) `weather.baseline_window_s: 60` (local-peak test
on each node's rise over its own 60 s median, `WeatherMonitor.peak_levels`) + (B) `weather.consistency_share: 0.7` (in
weather only the fused class counts and must hold >= 70%, `Correlator._consistent`). Tuning storm FA/h 2.92 -> 0.43.
A's median absorbs a stationary intruder (9.9 -> 0.1 dB after 60 s). v2 for ~26 m spacing only, not 40 m.
Seeds used: 101-150 (v1/v2), 151-200 (Phase 5c), 201-250 (Phase 4c final): any v4 needs new seeds.

## Phase 5 so far (2026-12-10): node_01 bridge
- Mic model = device-adapted (5 classes incl. digging). Held-out (smooth 3): LORO win acc 0.49 / macro-F1 0.48 / take
  0.64; spot A->B 0.44/0.42/0.54; B->A 0.39/0.32/0.46. Sim default 0.80 NOT changed (only DOWN, at calibration).
- Smoothing: mean of the last 3 SOUND windows; a quiet window clears it. Mic alone sets alert class/confidence; piezo
  fields (`vibration`, `vib_class`, `vib_conf`; telemetry `piezo_health`) reported only. Piezo classifier 74% on
  SIMULATED test only (field session piezo not ground-coupled: 0.21).
- Status topic stays "online"/"offline"; `piezo_health` in heartbeats (sent at once on change); backend schema and
  correlator parse the new messages. Piezo health badge (asked): backend `nodes.piezo_health`, `/nodes`, WS
  `node_status`; Nodes card ok/stuck/offset (dimmed while offline).

## Phase 5c (2026-12-10): node classifier with the MEASURED confusion matrix
- `--classifier measured` (run_all) replaces only `classifier.confusion` by `evaluation/measured_confusion.yaml`
  (config_sha `<frozen>+cm<hash>`; refused with E4). Matrix: ml/improve.py "+ESC clean+mixed, real x3", LORO, smooth3,
  re-run on Windows (0.51 vs improve.json 0.4927 smooth3; ESC mixing not bit-reproducible, tolerance 0.03, both in
  the yaml). Mapping 1:1 noise/walk/dig/cut/vehicle -> sim classes (cut = cutting only); 1-s windows / 0.5-s hop = tick.
- Results (seeds 151-200, `classifier_compare.md`): measured vs assumed, v1: E2N storm FA/h raw 82 vs 24, alerts+tel.
  21.9 vs 3.4; E1 confirmed det 0.99 [0.87] vs 0.99 [0.92]. v2 with measured: storm 4.8/h but det 0.85 [0.74], cutter
  at a node lost 0.14 [0.54] -> Phase 4c.

## Phase 4c: correlator config v3 for the MEASURED classifier (2026-12-11): tuned + frozen, final eval PENDING
Record: `evaluation/tuning_v3.md` (all tables). Harness `evaluation/tune_v3.py` (seeds 1-20, both classifiers, storm
uniform/T1/T2, E1, guard, both cutter stress x 3 weathers; cached sims + stored replays; v2's numbers reproduced).
- Diagnosis (measured): B (share 0.7) causes the E1 loss (vehicle_at_gate 1.00 -> 0.23: on the small site a vehicle
  raises most nodes while the 2-3 near ones split vehicle/cutting, so the weather flag turns on, and its class share
  ~0.40 equals weather's) and the cutter-at-node loss; A alone only costs the midway cutter (rect 0.38 -> 0.65 lost).
- Declared before scoring (design, objective, constraints): B' class-specific share (`weather.consistency_margin` +
  `weather_class_share` from the measured noise row), lower fixed share, A' (`baseline_percentile`, `baseline_freeze_s`),
  and, added after the diagnosis, C (`source_window_s` + `source_min_share`). Objective: storm FA/h (measured, alerts+
  tel., 6 cells). Constraints vs v1 (measured), each site: E1 det -0.02, WATCH -0.01, walker median +1.5 s, cutter
  lost (node, midway) +0.05, vehicle FI <= v1, guard -0.05; assumed classifier: no metric worse than v2 by > 0.02.
- Outcome: no B variant is feasible (best s40: 6.7 FA/h but midway cutter lost 0.85 on rect; with freeze 0.53); C had
  no effect on the vehicle (only 5 s / 0.25 tried, then dropped). Only feasible: **v3 = v1 + baseline_window_s 60 +
  baseline_freeze_s 300** (frozen_config_v3.yaml, sha ef4642f460fe): measured 15.32 -> 11.58 FA/h, all constraints met
  (midway lost 0.33); assumed: all constraints vs v2 met, FA/h 1.57 (v2 0.43, v1 2.92).
- Code: v3 switches off when absent (v1/v2 replay bit-identical); rolling median now `statistics.median` (same values,
  ~2.5x faster replay; checked identical against stored v2 replays). `--config v3`, `--seeds v3eval` (201-250).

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

## Notes for the next phase
- Phase 4c open: user runs the 6 `--seeds v3eval` folders (commands in the chat / README), then
  `python -m evaluation.compare_classifier --v3` -> `v3_compare.md`; record results in the Phase 4c section. No
  changes to v3 after that (seeds 201-250 used once). Live `config.yaml` still carries v2: switch to v3 only if the
  201-250 results confirm the tuning (decision for the user).
- Re-run `python -m evaluation.run_all --force` after calibrating CAL constants: copy the new config to
  `evaluation/frozen_config.yaml` first (any change there invalidates old runs). Tune only on `--seeds tuning`.
- Demo fallback: pre-build replay pages with `python -m evaluation.replay_view <run> --no-open`.

