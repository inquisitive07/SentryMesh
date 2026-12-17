# Simulation progress
## Status
- Phases 1, 2, 3 done 2026-12-04 (3 follow-up 12-08: real site, multi-site, viewer). Phase 4 done 12-08 (9200 runs).
  4b (correlator v2) done 12-08. 5c (measured classifier) done 12-10. 4c (v3 = live config) done 12-11. 5d (YAMNet:
  keep MFCC) done 12-11. Wi-Fi node done 12-11 in software (firmware not compiled; bench test pending).
  Demo fix (fake node quiet + keys) done 12-16. Live detection (quiet gate doc, piezo footstep rule, speech rule
  rejected) done 12-16. Live calibration (presets, r, warnings, --diag) done 12-16. Phase 5 calibration of CAL constants: not started.

## How to run (current)
From the repo root, in cmd: `venv\Scripts\activate`, then `pip install -r simulation\requirements.txt` (once).
- Tests: `cd simulation && python -m pytest -q` (79 tests: 12 sim + 29 correlator + 9 geo/serve/sites + 29 evaluation)
- Evaluation: `python -m evaluation.run_all [--quick] [--only E1,E2] [--force] [--rescore] [--report-only] [--workers N]
  [--config v1|v2|v3] [--classifier measured] [--seeds tuning|new|v3eval]` (quick ~3.5 min; full ~1 h; resumable) ->
  `evaluation/results*/`. Tuning/compare tools (`tune_v2`, `tune_v3`, `diag_v2_cutter`, `measured_confusion build`,
  `compare_classifier [--v3]`): usage in their docstrings and in `tuning_v2.md` / `tuning_v3.md`.
- Bridge (ml/, cmd): `python live_mic_bridge.py --port COM12 [--legacy] [--no-piezo-model] [--diag] [--no-footstep-rule]`
  (LIVE preset: 1.5x, 10 s calib, p20; `r` or MQTT `sentrymesh/node_01/control` "recalibrate"); no ESP32:
  `python live_mic_bridge.py --wav real\R1\s1_A_dig_5m_01.wav --no-mqtt`; Wi-Fi: `python live_mic_bridge.py --udp 5005`
  (or `--tcp 5005`, `[--node-ip X]`), fake node: `python fake_udp_node.py [--session R1] [--script "40:d,120:n"]`
  (background noise loop; keys w/d/c/v/n) or `python fake_udp_node.py FILE.wav ... [--loop]` (old file mode); both
  `[--tcp] [--loss 0.02] [--pause-at 26 --pause-for 7] [--from-ip 127.0.0.2]`;
  tests: `python -m pytest -q test_bridge_piezo.py test_footstep_rule.py test_udp_source.py test_tcp_source.py test_calibration.py` (35)
- Live test with the real node: `LIVE_TEST.md`; then `python -m correlator.live_summary runs\live_<timestamp>`
- Offline backup view: `python -m evaluation.replay_view runs\<run>` -> `<run>\replay.html` (`#t=60&play`)
- Sites: `python -m sim.sites --list`; `python -m sim.sites <lat> <lon>` -> which site the point is in
- Live demo with node_01: `simulation\start_demo_live.bat [--fake] [--tcp] [--usb COMx]` (7 windows + fake node;
  fake node window: w walk, d dig, c cut, v vehicle = one take then background, n = background now);
  hardware checklist: `HARDWARE_DAY.md` (repo root)
- Demo: `simulation\start_demo.bat` (6 windows) or by hand (README "Demo run order"); viewer http://localhost:5174
  (once: `npm install`, `.env.local` token); keys 1 Overview, 2 Gate, 3 Follow, 4/R Reset; `?debug=1`, `?rain=0`.
- Batch sim: `python -m sim.run --scenario <name> [--speed 2] [--no-mqtt] [--seed 1]`
- Replay / score: `python -m correlator.replay runs\<run> [--alerts-only]`; `python -m correlator.score runs\*_s1 runs\*storm*`
- Scenarios: intruder_walk_along_fence, intruder_climb_at_one_point, vehicle_at_gate, digging_near_post,
  storm_wind_rain, storm_with_intruder, cctv_down_then_intruder, node_failure_during_intrusion, quiet_baseline

## Files (one line each)
- `config.yaml`: all constants: geo (sites list, active_site dj_hostel), world (+ real_nodes node_01 @ s=26.3), mqtt, node, signal, telemetry, classifier, cctv, correlator (= frozen v3, tested)
- `amqtt.yaml`: demo broker, TCP 1883 + websocket 9001 (un-ignored in `simulation/.gitignore`; root ignores amqtt.yaml)
- `start_demo.bat`: broker, backend, dashboard, sim.serve, correlator, viewer (cmd windows); `start_demo_live.bat`: same
  + node_01 bridge (`--udp 5005`, `--tcp`, `--usb COMx`); `--fake` adds fake_udp_node (keys) + bridge `--no-footstep-rule`
- `sim/`: geo (GeoFrame, sites, `site_at`), world (perimeter, gate, nodes, cameras), sites (CLI), events, signal
  (+ NonUniformWeather), node (Classifier, AlertGate, telemetry), publisher, engine (Simulation, `deep_merge`),
  run (batch CLI + RunLog), serve (live service: idle nodes, control/layout/state/truth topics)
- `scenarios/*.yaml`: 9 scenarios
- `correlator/*.py`: nodes, messages, weather, tracking, engine (Correlator), output, run (live), replay, score,
  live_summary (report of a live session: per-node messages, node_01 telemetry/alerts/incidents)
- `LIVE_TEST.md`: steps for the live test (real node_01 bridge + sim.serve + correlator.run) and what to report
- `viewer/`: Vite + plain JS + CesiumJS + mqtt.js (`src/`: main, render, scene, site, nodes, actors, incidents, weather,
  ui, style.css); `scripts/copy-cesium.mjs`; `.env.example` (committed), `.env.local` (token, gitignored)
- `evaluation/`: experiments.yaml (seeds tuning 1-20, evaluation 101-150, new 151-200, v3eval 201-250; E1-E6);
  frozen_config v1 (45525c7a0a79) / _v2 (3f3f8636504f) / _v3 (ef4642f460fe); runner, metrics, stats, run_all, report,
  replay_view; tune_v2/compare_v2/diag_v2_cutter -> tuning_v2.md; tune_v3 (+ candidates) -> tuning_v3.md;
  measured_confusion -> .yaml; compare_classifier -> classifier_compare.md, `--v3` -> v3_compare.md
- `tests/`: test_sim, test_correlator, test_geo_serve, test_evaluation, geometry.py (fixed 320 m rectangle); `README.md`
- Outside simulation/ (asked for): `frontend/src/components/FenceLine.jsx`; `ml\live_mic_bridge.py` (+ telemetry,
  device mic model, vibration detector, piezo classifier, `piezo_health`; see ml/README). ml/ Phase 5 files are
  user-supplied (models, `real/` R1,R4 spot A / R5,R6 spot B, real_eval, improve, train_*); `test_bridge_piezo.py` mine;
  5d mine: `ml/embeddings.py` (YAMNet wrapper, `--bench`), `ml/embed_eval.py` (extract|eval) -> `outputs/real/embeddings.md/.json`
- Wi-Fi node (mine): `ml/firmware/sensor_stream_wifi/` (`secrets.h` gitignored), `ml/udp_link.py`, `ml/fake_udp_node.py`,
  `ml/test_udp_source.py`, `ml/test_tcp_source.py`; `ml/requirements-embeddings.txt`; docs ml/README "Live over Wi-Fi",
  `LIVE_TEST.md` "Wi-Fi node", `HARDWARE_DAY.md`
- Live detection (12-16): `ml/vibration_detector.py` FootstepRule (mine), `ml/test_footstep_rule.py` (mine), bridge
  flags; `ml/speech_rule_check/` (user's, rejected); ml/README "Vibration" (rule, quiet-gate table, speech result)

## Results
Phase 4: `evaluation/results/key_results.md` (seeds 101-150, mean ± 95% CI). Headline: E2 storm FA/h raw 11.1 ->
correlated 0.0; E1 24.1 raw alerts/run -> 1.6 incidents; loc error 5.3 vs 10.8 m; walk latency 7.6 vs 0.8 s (cost).
E5/E3R/E2N + costs there too; v2/v3/measured: sections below. Phase 3 live: viewer OK; 30 fps not measured.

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
- E3R: layout shifted per seed; mean ± 95% t-CI over seeds. E2N non-uniform weather (CAL). Experiments override only
  `signal`; config_sha `<frozen>+<overrides hash>`; `-dirty` = code changes. Logs gitignored.

## Phase 4b: v2 = v1 + `weather.baseline_window_s: 60` + `consistency_share: 0.7` (`evaluation/tuning_v2.md`):
tuning storm FA/h 2.92 -> 0.43; the 60 s median absorbs a stationary intruder. v2 for ~26 m spacing only.
## Phase 5 so far (2026-12-10): node_01 bridge
- Mic model = device-adapted (5 classes incl. digging). Held-out (smooth 3): LORO win acc 0.49 / macro-F1 0.48 / take
  0.64; spot A->B 0.44/0.42/0.54; B->A 0.39/0.32/0.46. Sim default 0.80 NOT changed (only DOWN, at calibration).
- Smoothing: mean of the last 3 SOUND windows; a quiet window clears it. Mic alone sets alert class/confidence; piezo
  fields (`vibration`, `vib_class`, `vib_conf`; telemetry `piezo_health`) reported only. Piezo classifier 74% on
  SIMULATED test only (field session piezo not ground-coupled: 0.21).
- `piezo_health` in heartbeats -> backend `nodes.piezo_health` + dashboard badge. Threat = 1 - P(normal_noise)
  (smoothed) in telemetry + alert (LORO AUC 0.85); dashboard "Threat detected". Status stays "online"/"offline".
- Report figures (12-17): `ml/make_figures_report.py` -> `ml/outputs/real/figures/` (+README), from saved results only.
  threat_eval re-run to save scores (`threat_scores.npz`): deterministic, but LORO now 0.84 window / 0.91 take /
  AUC 0.85 (was 0.85 / 0.93 / 0.86, not reproducible); ml/README table updated.

## Wi-Fi node (2026-12-11): ESP32 streams over UDP (or TCP), laptop stays the gateway
- Packet = USB format + uint32 seq (806 B). Firmware: 4 kHz hw timer -> sampler on core 1, 16-slot queue; NOT compiled.
- Gap rule: a seq gap empties window buffers + smoother + alert run (nothing filled in). Silence 5 s -> offline, heart-
  beats paused; resume -> online. 2% loss drops ~40% of windows -> bench target < 1% loss.
- Link modes: UDP broadcast -> unicast after the bridge's `SMGW` reply (default); UDP fixed IP; TCP (plan B only if
  bench loss > 1%). Source lock STRICT (first node or `--node-ip`), also while offline (E2E: a 2nd sender took over).
- Checked E2E with the fake node (UDP/TCP, loss, pause, 2nd sender); loss-free UDP = `--wav` output line for line.

## Demo fix (2026-12-16): fake node quiet by default, events on keys
- The old `--fake` loop replayed dig takes -> node_01 incidents inside unrelated scenarios. Now: loop the session's
  `*_noise_*` takes; keys w/d/c/v play one take (rotating), n = background. Checked: background 0 alerts.
- node_01 lies INSIDE cam_gate's 15 m circle (5.3 m from centre); its incidents are UNVERIFIED because the camera
  is simulated (sees only sim events) and the bridge sends verified=false. Documented; config.yaml unchanged.

## Live detection without new data (2026-12-16; record: ml/README "Vibration (piezo)")
- Quiet-gate table (user's, reproduced within 1 pt) documented; 1.5x is now the LIVE preset (see below).
- Footstep rule (on; `--no-footstep-rule`): 3-10 piezo impacts in 3 s at 0.3-1.1 s/step -> walk_run, `source:
  vibration`. Gait-rate thresholds, NOT field-validated; on `real/` (piezo not ground-coupled) on in 6-12% of windows
  of every class (noise 9.3%) -> off in `start_demo_live.bat --fake`. Speech rule REJECTED (cut 20.1% vs noise 19.7%).
## Live calibration (2026-12-16; record: ml/README "Getting live detection working")
- Live: walking gave 1.2-1.5x and `vib none` -> baselines likely inflated by start-up movement. Presets: LIVE (auto for
  --port/--udp/--tcp, or --live) 1.5x gate, 10 s calibration, 20th percentile; REPLAY (--wav) 2.0x, 3 s, median =
  old behaviour, so recorded/evaluated numbers stay reproducible. Loss-free --udp now equals `--wav --live`.
- Warnings (hand-set, check on hardware): piezo base > 15 counts, mid > 200 from 1950, mic > -18 dBFS, p80/p20 > 3x.
  Recalibrate: key r or MQTT `sentrymesh/<node>/control` "recalibrate". `--diag`: mic dBFS, piezo ratio, impulses.
- Checked (synthetic --wav): handling in calibration -> p20 piezo base 4.0, footsteps alerted; median 71.8, 0 alerts.
  Fake-node background with LIVE preset: 0 mic alerts / 100 s.
## Phase 5d (2026-12-11): YAMNet embeddings vs MFCC: KEEP MFCC (record: ml/README, `outputs/real/embeddings.md`)
- Declared rule: embed+LR beats MFCC+HGB by >= +0.05 LORO smooth3 win acc AND A->B not worse. Got +0.001 (0.527 vs
  0.526), A->B 0.455 vs 0.429 -> keep MFCC. Post-hoc only: cross-spot better (B->A 0.55 vs 0.40), threat AUC not;
  needs a new spot/day + declared rule. ~0.04 run-to-run spread from ESC mixing. Latency median 14.6 ms (not the issue).
  Optional deps TF 2.22 + tensorflow-hub; caches `ml/data/emb_cache/`, `ml/models/tfhub_cache/` gitignored.
## Phase 5c (2026-12-10): node classifier with the MEASURED confusion matrix (`classifier_compare.md`)
- `--classifier measured` replaces only `classifier.confusion` by `evaluation/measured_confusion.yaml` (config_sha
  `<frozen>+cm<hash>`; refused with E4); from ml/improve.py LORO smooth3 (0.51; tolerance 0.03 in the yaml).
- Seeds 151-200, v1: E2N storm FA/h raw 82 vs 24 (assumed); v2 + measured costs detection (0.85) -> Phase 4c.
## Phase 4c: correlator config v3 for the MEASURED classifier (2026-12-11): done, v3 = live config
Full record: `evaluation/tuning_v3.md` (tuning, seeds 1-20, both classifiers) and `evaluation/v3_compare.md` (final).
- **v3 = v1 + baseline_window_s 60 + baseline_freeze_s 300**. Final eval (seeds 201-250, once), measured classifier:
  E1 det v1/v2/v3 1.00 / 0.86 / 1.00; storm FA/h 22.0 / 5.0 / 15.6; cutter at a node lost 0.00 / 0.26 / 0.00.
- Decision (user): live `config.yaml` correlator = v3 (test checks equality): keeps v1's detection, cuts storm FA ~30%.

## Known issues / TODO
- Small site: vehicle_at_gate false confirmed incidents on the far side (1.22/run, E1); storm_with_intruder 0.08/run.
  Short single-node walks (climb approach/inside) often not confirmed. Correlator not retuned; revisit in Phase 5
  (tuning only on seeds 1-20).
- E2/E6 weather is spatially uniform (identical raw weather alerts on both sites per seed); E2N's non-uniform model
  is uncalibrated. Bridge: quiet windows can sit 4-6 dB over the calibration floor (quiet = below 2x RMS), above the
  correlator's 4.5 dB level margin: check with live_summary in the live test (Phase 5 calibration).
- Wi-Fi node: firmware + bench test (LIVE_TEST.md "Wi-Fi node", HARDWARE_DAY.md) not yet run on hardware.
- Footstep rule + calibration warning thresholds need ground-coupled hardware takes (walk 1/3/5 m, noise, handling).
- Sites `industry` and `rvce_campus`: names and corners to be added; their gate sides too.
- Walker latency: first node's incident is only WATCH until the 2nd node hears it.
- Two intruders close together merge into one incident. Live correlator uses receive time (sim must run at speed 1).
- sim.serve and sim.run use the same MQTT client ids: do not run both at once. No node restore after a failure.

## Notes for the next phase
- Live config = v3. Storm FA with the measured classifier is still 15.6/h: the next gain is a better node model
  (or piezo fusion), not correlator tuning. Embeddings (5d) did not help within a spot; their cross-spot gain
  is the thing to test on a new recording spot/day. Seeds 1-250 are used; any v4 needs new seeds (e.g. 251-300).
- Re-run `python -m evaluation.run_all --force` after calibrating CAL constants: copy the new config to
  `evaluation/frozen_config.yaml` first (any change there invalidates old runs). Tune only on `--seeds tuning`.
- Demo fallback: pre-build replay pages with `python -m evaluation.replay_view <run> --no-open`.

