# Simulation progress
## Status
- Phase 1: done (2026-12-04) | Phase 2: not started | Phase 3: not started | Phase 4: not started | Phase 5: not started

## How to run (current)
From the repo root, in cmd: `venv\Scripts\activate`, then `pip install -r simulation\requirements.txt` (once).
- Tests: `cd simulation && python -m pytest -q` (12 tests)
- Broker `amqtt`, backend `cd backend && uvicorn app:app --reload`, dashboard `cd frontend && npm run dev`
- Sim: `cd simulation && python -m sim.run --scenario intruder_walk_along_fence [--speed 2] [--no-mqtt] [--seed 1]`
- Scenarios: intruder_walk_along_fence, intruder_climb_at_one_point, vehicle_at_gate, digging_near_post,
  storm_wind_rain, cctv_down_then_intruder, node_failure_during_intrusion, quiet_baseline

## Files (one line each)
- `config.yaml`: every model constant (world, mqtt, node gate, attenuation, sources, weather, confusion, CCTV)
- `sim/world.py`: World: perimeter polyline, node placement, `point_at(s)`, `project(p)`, `distances(p)`, `fence_offset_point`
- `sim/events.py`: Event (path/fixed/environment) + `event_from_dict` (position | fence_s | at: gate | waypoints | fence_path)
- `sim/signal.py`: `attenuation()`, SignalModel.step -> per-node SNR (vib, ac) + dominant source
- `sim/node.py`: Classifier (confusion matrix + SNR confidence), AlertGate, SimNode (heartbeat, alert, kill)
- `sim/publisher.py`: MqttPublisher (one paho client per node, LWT offline retained) / NullPublisher
- `sim/engine.py`: Simulation (pure stepping, CCTV, failures, returns rows), `run_headless`, `deep_merge`
- `sim/run.py`: CLI, wall-clock pacing, CSV writers -> `runs/<ts>_<scenario>/`
- `scenarios/*.yaml`: the 8 scenarios
- `tests/test_sim.py`: attenuation, world, gate, backend-schema validation, failure, CCTV, reproducibility
- `README.md`, `requirements.txt`, `.gitignore` (ignores `runs/`)

## Decisions (with reason)
- Amplitudes relative to nominal noise floor = 1, SNR = 20log10(received). Simple and calibratable per channel.
- Received = sqrt(sum signal^2 + floor^2 + weather^2) x lognormal fluctuation (1.5 dB). Weather is noise power.
- Classifier input = the source with the largest amplitude at that node (background/wind/rain -> normal_noise,
  animal -> walk_run). Logged as `dominant_source` / `classifier_input` in ticks.csv.
- Confusion matrix: 0.80 diagonal, 0.05 elsewhere (brief's start point; below the real mic model's ~83%).
  Not per-class yet; Walk/Run being the weakest real class is not yet modelled (Phase 5 calibration).
- `wrong_class_scale` 0.85 (misclassified confidence x0.85). Swept over 10 seeds of storm_wind_rain: 0.7 -> 0 false
  alerts/run, 0.85 -> 0.7, 1.0 -> 1.9. Chose 0.85 so weather false alarms are not hidden.
- Storm: ~50% of node-ticks exceed the detection threshold but storm SNR is low (median 6.3 dB, p99 12 dB), so
  confidence stays low and the 2-tick gate rarely passes. quiet_baseline: 0 alerts over 10 seeds.
- Node-level `verified` uses the true source position (sim knows it) and camera online state; camera zones are circles.
- Node failure = publish `offline` (retained) + clean disconnect; LWT is still set in case the process dies.
- MQTT mode timestamps = wall clock UTC (live dashboard); `--no-mqtt` timestamps = run start + sim time.
- Broker host 127.0.0.1, not localhost: on Windows localhost costs ~2 s per connect (IPv6 fallback).
- Pacing starts after all 8 nodes are connected (otherwise early alerts arrive in a burst).
- One shared RNG seeded by `--seed`; same seed + config = identical run (tested).

## Known issues / TODO
- Fixed MQTT client ids (`sentrymesh-sim-<node>`): two simultaneous sim runs would kick each other off.
- Node startup connects sequentially (~1 s total extra); harmless because pacing starts afterwards.
- No node restore after a failure (only `node_failures: [{node, at}]`).
- Fence vibration propagates along the wire better than through ground; the model uses straight-line distance for both.
- All signal/weather/confidence constants are uncalibrated (CAL in config.yaml).

## Notes for the next phase (Phase 2: correlation engine)
- Engine API: `Simulation(cfg, scenario, seed, publisher)`, `.start(now)`, `.step(now) -> StepResult(t, ticks, alerts, events)`,
  `.done()`, `.stop()`; `run_headless(cfg, scenario, seed, clock)` for offline evaluation.
- Node positions: `World(cfg).nodes` (node_id, s, xy); correlation can load the same config.yaml.
- Correlator should subscribe to `sentrymesh/+/alert|status|heartbeat` (so node_01 works too) and must not rely on
  ground-truth columns; alerts.csv `source_event_id`/`source_type` are for scoring only.
- node_01 (real) has no position in config yet: add it (e.g. a `real_nodes` entry with s or xy) in Phase 2.
- Default `verified` at node level is a simple circle test; CCTV fusion/fallback logic belongs in Phase 2.
