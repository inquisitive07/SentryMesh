# Simulation progress
## Status
- Phase 1: done (2026-12-04) | Phase 2: done (2026-12-04) | Phase 3: done (2026-12-04; follow-up 2026-12-08: real site,
  multi-site config, viewer fixes/performance/UX) | Phase 4: done 2026-12-08 (+ follow-up: two-way detection,
  per-scenario FA, E3R placement check, key_results.md; additions: E2N non-uniform weather, node_01 telemetry,
  live test steps; 9200 runs) | Phase 4b (correlator config v2): done 2026-12-08 (tuned on 1-20, evaluated on
  101-150, stress test + diagnosis; v2 recommended for ~26 m spacing only) | Phase 5: in progress (2026-12-10:
  device mic model + piezo integrated in the bridge; calibration of CAL constants not started) | Phase 5c (measured
  node classifier option): code done 2026-12-10, matrix build + runs on seeds 151-200 PENDING (user runs them)

## How to run (current)
From the repo root, in cmd: `venv\Scripts\activate`, then `pip install -r simulation\requirements.txt` (once).
- Tests: `cd simulation && python -m pytest -q` (70 tests: 12 sim + 22 correlator + 9 geo/serve/sites + 27 evaluation)
- Evaluation: `python -m evaluation.run_all [--quick] [--only E1,E2] [--force] [--rescore] [--report-only] [--workers N]`
  (quick ~3.5 min; full 9200 runs ~1 h, 4 workers; resumable) -> `evaluation/results/` summary.md, key_results.md,
  `E*/results.csv`, figures. v2: `--config v2` -> `results_v2/` (+ `v1_vs_v2.md`); tuning `python -m evaluation.tune_v2
  build|eval` (seeds 1-20); diagnosis `python -m evaluation.diag_v2_cutter --weather uniform|T1`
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
- `evaluation/experiments.yaml`: seeds (tuning 1-20, evaluation 101-150), match rule, sites, inline 30-min scenarios, E1-E6
- `evaluation/frozen_config.yaml`: v1 frozen config (45525c7a0a79), used by every v1 evaluation run (sha in each result)
- `evaluation/frozen_config_v2.yaml`: v2 (3f3f8636504f) = v1 + `correlator.weather.baseline_window_s/consistency_share`
- `evaluation/tune_v2.py`: v2 tuning harness (seeds 1-20; caches sims in `results_tuning_v2/`, gitignored);
  `tuning_v2.md`: tuning record; `compare_v2.py`: v1 vs v2 findings + tables + stress metrics (called by report.py);
  `diag_v2_cutter.py` -> `diag_v2_cutter.md/.json`: midway-cutter diagnosis (v1 / A / B / A+B)
- `evaluation/measured_confusion.py` -> `measured_confusion.yaml`: device mic model's measured matrix (Phase 5c);
  `compare_classifier.py` -> `classifier_compare.md`: assumed vs measured x v1 vs v2 (seeds 151-200)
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
v1 (45525c7a0a79) and its results unchanged. Diagnosis (tuning seeds): ENVIRONMENTAL flag on ~100% of each storm;
false alarms pass the local-peak exception (exposed/gust-hit node) and the neighbour rule with SCATTERED classes.
Candidates written before tuning: (A) per-node baseline peak test, (B) class consistency in weather, (C) co-movement
(not built). Pre-declared objective: `evaluation/tuning_v2.md`.
- v2 = A + B (absent/null = v1, bit-identical): (A) `weather.baseline_window_s: 60` (rise over own 60 s median excess,
  `WeatherMonitor.peak_levels`); (B) `weather.consistency_share: 0.7` (if any class evidence arrived in weather, only
  the fused class counts and must hold >= 70%, `Correlator._consistent`). Tuning: storm FA/h 2.92 -> 0.43.
- A's own median absorbs a stationary intruder (9.9 -> 0.1 dB after 60 s): `diag_v2_cutter.md`. Decision: v2 for ~26 m
  spacing only; NOT validated for 40 m. Seeds 101-150 used by v1/v2, 151-200 by Phase 5c: a v3 needs unused seeds.
  Candidate v3 fix: freeze a node's baseline while it has non-noise evidence / an open incident.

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
- `--classifier measured` (run_all) replaces only `classifier.confusion` by `evaluation/measured_confusion.yaml`; frozen
  v1/v2 configs/shas unchanged; config_sha `<frozen>+cm<file hash>[+overrides]`; `classifier` in meta/result.json;
  refused with E4. `--seeds new` = 151-200. Matrix: ml/improve.py "+ESC clean+mixed, real x3" (deployed recipe), LORO,
  smooth3; improve.json has scores only, so `build` re-runs improve.main() unchanged; data hash must match, window acc
  within 0.03 of improve.json (ESC mixing not bit-reproducible Linux vs Windows: 0.51 vs 0.4927 smooth3); matrix from
  the re-run, both values in the yaml; ml/ untouched. Mapping 1:1: noise->normal_noise, walk->walk_run,
  dig->digging, cut->climbing_cutting (cutting only), vehicle->vehicle; 1-s windows / 0.5-s hop = sim tick.
- Reason: shows the effect of the real 0.49 accuracy without changing the frozen 0.80 default (never tune up).
- Results: PENDING (`classifier_compare.md` once the 4 folders exist).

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
- Phase 5c open: user runs the matrix build + 4 run_all folders, pastes the compare_classifier table; then fill
  "Results" in the Phase 5c section and commit `measured_confusion.yaml`, `classifier_compare.md`, results_*new*.
- Re-run `python -m evaluation.run_all --force` after calibrating CAL constants: copy the new config to
  `evaluation/frozen_config.yaml` first (any change there invalidates old runs). Tune only on `--seeds tuning`.
- Demo fallback: pre-build replay pages with `python -m evaluation.replay_view <run> --no-open`.

