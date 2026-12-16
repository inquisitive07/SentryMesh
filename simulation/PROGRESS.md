# Simulation progress
## Status
- Phase 1: done (2026-12-04) | Phase 2: done (2026-12-04) | Phase 3: done (2026-12-04; follow-up 2026-12-08: real site,
  multi-site config, viewer fixes/performance/UX) | Phase 4: done 2026-12-08 (+ follow-up: two-way detection,
  per-scenario FA, E3R placement check, key_results.md; additions: E2N non-uniform weather, node_01 telemetry,
  live test steps; 9200 runs) | Phase 4b (correlator config v2): done 2026-12-08 (tuned on 1-20, evaluated on
  101-150, stress test + diagnosis; v2 recommended for ~26 m spacing only) | Phase 5: in progress (2026-12-10:
  device mic model + piezo integrated in the bridge; calibration of CAL constants not started) | Phase 5c (measured
  node classifier option): done 2026-12-10 | Phase 4c (correlator v3 for the measured classifier): done 2026-12-11
  (tuned on 1-20, final eval 201-250; v3 chosen as the live config from that table) | Phase 5d (YAMNet embeddings
  for the mic model): done 2026-12-11, result KEEP MFCC (rule declared before the run) | Wi-Fi node (UDP/TCP stream,
  laptop stays gateway; + follow-ups: broadcast/discovery, TCP plan B, live demo .bat, HARDWARE_DAY.md): done
  2026-12-11 in software (fake node + tests); firmware not compiled, hardware bench test pending | Demo fix (fake
  node quiet by default + keys): done 2026-12-16

## How to run (current)
From the repo root, in cmd: `venv\Scripts\activate`, then `pip install -r simulation\requirements.txt` (once).
- Tests: `cd simulation && python -m pytest -q` (79 tests: 12 sim + 29 correlator + 9 geo/serve/sites + 29 evaluation)
- Evaluation: `python -m evaluation.run_all [--quick] [--only E1,E2] [--force] [--rescore] [--report-only] [--workers N]
  [--config v1|v2|v3] [--classifier measured] [--seeds tuning|new|v3eval]` (quick ~3.5 min; full ~1 h; resumable) ->
  `evaluation/results*/`. Tuning/compare tools (`tune_v2`, `tune_v3`, `diag_v2_cutter`, `measured_confusion build`,
  `compare_classifier [--v3]`): usage in their docstrings and in `tuning_v2.md` / `tuning_v3.md`.
- Bridge (ml/, cmd): `python live_mic_bridge.py --port COM12 [--legacy] [--no-piezo-model]`; no ESP32:
  `python live_mic_bridge.py --wav real\R1\s1_A_dig_5m_01.wav --no-mqtt`; Wi-Fi: `python live_mic_bridge.py --udp 5005`
  (or `--tcp 5005`, `[--node-ip X]`), fake node: `python fake_udp_node.py [--session R1] [--script "40:d,120:n"]`
  (background noise loop; keys w/d/c/v/n) or `python fake_udp_node.py FILE.wav ... [--loop]` (old file mode); both
  `[--tcp] [--loss 0.02] [--pause-at 26 --pause-for 7] [--from-ip 127.0.0.2]`;
  tests: `python -m pytest -q test_bridge_piezo.py test_udp_source.py test_tcp_source.py` (6 + 12 + 6)
- Live test with the real node: `LIVE_TEST.md`; then `python -m correlator.live_summary runs\live_<timestamp>`
- Offline backup view: `python -m evaluation.replay_view runs\<run>` -> `<run>\replay.html` (`#t=60&play`)
- Sites: `python -m sim.sites --list`; `python -m sim.sites <lat> <lon>` -> which site the point is in
- Live demo with node_01: `simulation\start_demo_live.bat [--fake] [--tcp] [--usb COMx]` (7 windows + fake node;
  fake node window: w walk, d dig, c cut, v vehicle = one take then background, n = background now);
  hardware checklist: `HARDWARE_DAY.md` (repo root)
- Demo: `simulation\start_demo.bat` (6 windows) or by hand, see README "Demo run order":
  `amqtt -c simulation\amqtt.yaml` | backend | dashboard | `python -m sim.serve` | `python -m correlator.run` |
  `cd simulation\viewer && npm run dev` -> http://localhost:5174 (once: `npm install`, `.env.local` with the token)
  Viewer: keys 1 Overview, 2 Gate, 3 Follow, 4/R Reset; `?debug=1` FPS counter, `?rain=0`, `?scene=fallback`.
- Batch sim: `python -m sim.run --scenario <name> [--speed 2] [--no-mqtt] [--seed 1]`
- Replay / score: `python -m correlator.replay runs\<run> [--alerts-only]`; `python -m correlator.score runs\*_s1 runs\*storm*`
- Scenarios: intruder_walk_along_fence, intruder_climb_at_one_point, vehicle_at_gate, digging_near_post,
  storm_wind_rain, storm_with_intruder, cctv_down_then_intruder, node_failure_during_intrusion, quiet_baseline

## Files (one line each)
- `config.yaml`: all constants: geo (sites list, active_site dj_hostel), world (+ real_nodes node_01 @ s=26.3), mqtt, node, signal, telemetry, classifier, cctv, correlator (= frozen v3, tested)
- `amqtt.yaml`: demo broker, TCP 1883 + websocket 9001 (un-ignored in `simulation/.gitignore`; root ignores amqtt.yaml)
- `start_demo.bat`: opens broker, backend, dashboard, sim.serve, correlator, viewer in separate cmd windows;
  `start_demo_live.bat`: same + node_01 bridge (`--udp 5005` default, `--tcp`, `--usb COMx`), `--fake` adds fake_udp_node
  (no files: background loop + keys)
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
  user-supplied (models, `real/` R1,R4 spot A / R5,R6 spot B, real_eval, improve, train_*); `test_bridge_piezo.py` mine;
  5d mine: `ml/embeddings.py` (YAMNet wrapper, `--bench`), `ml/embed_eval.py` (extract|eval) -> `outputs/real/embeddings.md/.json`
- Wi-Fi node (mine): `ml/firmware/sensor_stream_wifi/` (.ino + `secrets.example.h`; `secrets.h` gitignored), `ml/udp_link.py`
  (packet, UdpSource, TcpSource, LinkStats), `ml/fake_udp_node.py`, `ml/test_udp_source.py`, `ml/test_tcp_source.py`;
  `--udp/--tcp/--node-ip` in `live_mic_bridge.py`; `ml/requirements-embeddings.txt` (TF moved out of requirements.txt);
  docs: ml/README "Live over Wi-Fi", `LIVE_TEST.md` "Wi-Fi node" (bench test, TCP/USB fallback), `HARDWARE_DAY.md`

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
- E3R: layout shifted by a random fraction of a spacing per seed; aggregate per seed, then mean ± 95% t-CI.
  E2N weather (`signal.environment.nonuniform`, CAL): front 5 m/s, shelter 3 dB, rain patches 80 m, same energy.
  Experiments override only `signal`; config_sha `<frozen>+<overrides hash>`; `-dirty` = code changes. Logs gitignored.

## Phase 4b: correlator config v2 (record: `evaluation/tuning_v2.md`, `diag_v2_cutter.md`)
v2 = v1 + `weather.baseline_window_s: 60` (rise over each node's own 60 s median) + `weather.consistency_share: 0.7`.
Tuning storm FA/h 2.92 -> 0.43; the 60 s median absorbs a stationary intruder. v2 for ~26 m spacing only.
## Phase 5 so far (2026-12-10): node_01 bridge
- Mic model = device-adapted (5 classes incl. digging). Held-out (smooth 3): LORO win acc 0.49 / macro-F1 0.48 / take
  0.64; spot A->B 0.44/0.42/0.54; B->A 0.39/0.32/0.46. Sim default 0.80 NOT changed (only DOWN, at calibration).
- Smoothing: mean of the last 3 SOUND windows; a quiet window clears it. Mic alone sets alert class/confidence; piezo
  fields (`vibration`, `vib_class`, `vib_conf`; telemetry `piezo_health`) reported only. Piezo classifier 74% on
  SIMULATED test only (field session piezo not ground-coupled: 0.21).
- Status topic stays "online"/"offline"; `piezo_health` in heartbeats (sent at once on change); backend schema and
  correlator parse the new messages. Piezo health badge (asked): backend `nodes.piezo_health`, `/nodes`, WS
  `node_status`; Nodes card ok/stuck/offset (dimmed while offline).
- Threat score (2026-12-11): bridge `threat` = 1 - P(normal_noise) (smoothed) in telemetry + alert, gate unchanged;
  `ml/threat_eval.py` LORO AUC 0.86 (ml/README). Dashboard "Threat detected" + "likely <class> (conf)".

## Wi-Fi node (2026-12-11): ESP32 streams over UDP (or TCP), laptop stays the gateway
- Packet = USB format + uint32 seq (806 B); seq advances for unsent blocks too. Firmware: 4 kHz hw timer -> sampler
  task on core 1 (Wi-Fi core 0), 16-slot queue; esp32 core 3.x (2.x via #if); NOT compiled here (no arduino-cli).
- Gap rule: a seq gap empties the window buffers + smoother + alert run (no window spans missing samples; nothing
  is filled in). Late/dup dropped; seq back > 100, or any seq back after offline = restart (gap, not loss).
  Silence 5 s -> status offline + heartbeats paused (a heartbeat would mark it online in the backend); resume -> online.
- Checked: loss-free UDP = line-for-line the `--wav` output of the same file; E2E fake node -> bridge -> amqtt with
  2% loss + 7 s pause: offline 5.3 s after silence, online on resume, digging alerts delivered. 2% loss drops ~40%
  of windows (a lost packet kills the 2 windows containing it) -> bench target < 1% loss.
- Link modes (`secrets.h LINK_MODE`): UDP broadcast default (subnet bcast from localIP/subnetMask), switches to
  unicast after the bridge's `SMGW` reply (Wi-Fi broadcast has no MAC ack/retry and DTIM buffering; back to bcast
  after 10 s without reply); UDP fixed IP; TCP (LAPTOP_IP or `SMHI` broadcast discovery). Bridge `--tcp`: TcpSource,
  same rules; a new connection = new stream (any seq back = restart). TCP is plan B only if bench loss > 1%.
- Source lock STRICT (first node or `--node-ip`), also while offline: E2E showed a second sender taking over during a
  7 s pause (its cutting audio became a node_01 alert) when re-locking after offline was allowed.
- E2E checked (fake node, amqtt): TCP with 2% node-side drops + pause (same offline/online/alerts as UDP); UDP with a
  2nd sender from 127.0.0.2 (ignored all run). `start_demo_live.bat` argument parsing checked; full launch not run here.

## Demo fix (2026-12-16): fake node quiet by default, events on keys
- Why: the old `--fake` loop replayed dig takes, so node_01 raised incidents (e.g. digging 90% at s=26 m) in the middle
  of unrelated sim scenarios. Now: no files -> loop the session's `*_noise_*` takes (R1 default); keys (msvcrt; stdin
  lines elsewhere) play one take of the class (rotating), then background. Files given -> old behaviour.
- Checked (bridge `--udp --no-mqtt`, 0.5% loss, `--script "35:d,50:n,55:c"`): background quiet (all windows
  Normal/Noise, 0 alerts; noise_03 also 0 alerts via `--wav`), dig/cut alerts only while their take plays.
- node_01 lies INSIDE cam_gate's 15 m circle (5.3 m from centre), not outside; its incidents are UNVERIFIED because
  the camera is simulated (sees only sim events) and the bridge sends verified=false. Documented (ml/README,
  LIVE_TEST.md); config.yaml unchanged (asked).
## Phase 5d (2026-12-11): YAMNet embeddings vs MFCC: KEEP MFCC (record: ml/README, `outputs/real/embeddings.md`)
- Declared rule: embed+LR beats MFCC+HGB by >= +0.05 LORO smooth3 win acc AND A->B not worse. Got +0.001 (0.527 vs
  0.526), A->B 0.455 vs 0.429 -> keep MFCC. Post-hoc only: cross-spot better (B->A 0.55 vs 0.40), threat AUC not;
  needs a new spot/day + declared rule. ~0.04 run-to-run spread from ESC mixing. Latency median 14.6 ms (not the issue).
  Optional deps TF 2.22 + tensorflow-hub; caches `ml/data/emb_cache/`, `ml/models/tfhub_cache/` gitignored.
## Phase 5c (2026-12-10): node classifier with the MEASURED confusion matrix (`classifier_compare.md`)
- `--classifier measured` replaces only `classifier.confusion` by `evaluation/measured_confusion.yaml` (config_sha
  `<frozen>+cm<hash>`; refused with E4); from ml/improve.py LORO smooth3 (0.51; tolerance 0.03 in the yaml).
- Seeds 151-200, v1: E2N storm FA/h raw 82 vs 24 (assumed), alerts+tel. 21.9 vs 3.4; E1 det 0.99 [0.87] vs 0.99 [0.92].
  v2 + measured: storm 4.8/h but det 0.85 [0.74], cutter at a node 0.14 [0.54] -> Phase 4c.
## Phase 4c: correlator config v3 for the MEASURED classifier (2026-12-11): done, v3 = live config
Full record: `evaluation/tuning_v3.md` (tuning, seeds 1-20, both classifiers) and `evaluation/v3_compare.md` (final).
- v2's B costs E1 and the cutter with the measured classifier; only feasible: **v3 = v1 + baseline_window_s 60 +
  baseline_freeze_s 300** (`frozen_config_v3.yaml`, sha ef4642f460fe); off when absent (v1/v2 identical).
- Final eval (seeds 201-250, once), DJ [rect], measured: E1 confirmed det v1/v2/v3 1.00 [0.87] / 0.86 [0.74] /
  1.00 [0.87]; storm FA/h 22.0 [24.9] / 5.0 [5.0] / 15.6 [16.7]; cutter at a node lost 0.00 / 0.26 [0.62] / 0.00.
  Assumed: storm 4.1 / 0.3 / 2.2, detection equal. Matches tuning.
- Decision (user): live `config.yaml` correlator = v3 (test checks equality): keeps v1's detection, cuts storm FA ~30%.

## Known issues / TODO
- Small site: vehicle_at_gate false confirmed incidents on the far side (1.22/run, E1); storm_with_intruder 0.08/run.
  Short single-node walks (climb approach/inside) often not confirmed. Correlator not retuned; revisit in Phase 5
  (tuning only on seeds 1-20).
- E2/E6 weather is spatially uniform (identical raw weather alerts on both sites per seed); E2N's non-uniform model
  is uncalibrated. Bridge: quiet windows can sit 4-6 dB over the calibration floor (quiet = below 2x RMS), above the
  correlator's 4.5 dB level margin: check with live_summary in the live test (Phase 5 calibration).
- Wi-Fi node: firmware untested on hardware; LIVE_TEST.md "Wi-Fi node" bench test (floor vs USB, loss < 1%, alert
  <= ~2 s, power/hotspot off) not yet run (HARDWARE_DAY.md). Firmware broadcast->unicast/TCP discovery untested on
  hardware (lwIP default IP_SOF_BROADCAST=0, so broadcast needs no SO_BROADCAST). ESP32 new address -> restart bridge.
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

