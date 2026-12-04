# Simulation progress
## Status
- Phase 1: done (2026-12-04) | Phase 2: done (2026-12-04) | Phase 3: not started | Phase 4: not started | Phase 5: not started

## How to run (current)
From the repo root, in cmd: `venv\Scripts\activate`, then `pip install -r simulation\requirements.txt` (once).
- Tests: `cd simulation && python -m pytest -q` (28 tests: 12 sim + 16 correlator)
- Broker `amqtt`, backend `cd backend && uvicorn app:app --reload`, dashboard `cd frontend && npm run dev`
- Sim: `cd simulation && python -m sim.run --scenario intruder_walk_along_fence [--speed 2] [--no-mqtt] [--seed 1]`
- Correlator live: `python -m correlator.run [--alerts-only]` (run the sim at `--speed 1`: windows are wall seconds)
- Replay: `python -m correlator.replay runs\<run> [--alerts-only]`; score: `python -m correlator.score runs\*_s1 runs\*storm*`
- 10 storm seeds: `for /L %s in (1,1,10) do python -m sim.run --scenario storm_wind_rain --no-mqtt --quiet --seed %s`
- Scenarios: intruder_walk_along_fence, intruder_climb_at_one_point, vehicle_at_gate, digging_near_post,
  storm_wind_rain, storm_with_intruder, cctv_down_then_intruder, node_failure_during_intrusion, quiet_baseline

## Files (one line each)
- `config.yaml`: every constant: world (+ `real_nodes`: node_01 @ s=40), mqtt, node, signal, telemetry, classifier, cctv, correlator
- `sim/world.py`: World: perimeter polyline, node placement, `point_at(s)`, `project(p)`, `distances(p)`
- `sim/events.py`: Event (path/fixed/environment) + `event_from_dict`
- `sim/signal.py`: `attenuation()`, SignalModel.step -> per-node SNR (vib, ac) + dominant source; `floor` per node
- `sim/node.py`: Classifier, AlertGate, SimNode (heartbeat, alert, telemetry, kill)
- `sim/publisher.py`: MqttPublisher (one paho client per node, LWT) / NullPublisher
- `sim/engine.py`: Simulation, RecordingPublisher (-> `StepResult.messages`), `run_headless`, `deep_merge`
- `sim/run.py`: CLI, pacing, CSVs -> `runs/<ts>_<scenario>_s<seed>/` incl. `messages.csv`
- `scenarios/*.yaml`: 9 scenarios (Phase 2 added `storm_with_intruder`)
- `correlator/nodes.py`: NodeMap: sim + real node positions, spacing, arc helpers, online state
- `correlator/messages.py`: topic+payload -> Alert / Telemetry / Status / Heartbeat
- `correlator/weather.py`: WeatherMonitor: environmental periods + local-peak exception
- `correlator/tracking.py`: Track, Tracker: linking, velocity, coverage-gap detection
- `correlator/engine.py`: Correlator (`on_message`, `advance`, `finish`): evidence, incidents, localisation, fusion, confirmation, CCTV, outputs
- `correlator/output.py`: config merge for replay, incidents.csv writer, terminal line
- `correlator/run.py` (live MQTT), `correlator/replay.py` (offline), `correlator/score.py` (vs events.csv)
- `tests/test_sim.py`, `tests/test_correlator.py`; `README.md` (has the rule table), `requirements.txt`, `.gitignore`

## Results (seed 1 unless noted; `correlator.score`, alerts + telemetry)
- walk_along_fence: 16 alerts -> 4 incidents, 1 track (+s, 1.4 m/s, walk_run, 3 confirmed incidents, s 60->140), loc err 9.7 m mean
- climb_at_one_point: 12 alerts -> 1 confirmed incident, climbing_cutting, loc err 7.9 mean / 11.7 max m (< 20)
- storm_wind_rain, seeds 1-10: 7 alerts -> 0 confirmed (also 0 in alerts-only mode)
- storm_with_intruder, seeds 1-10: climb confirmed 10/10, 0 false, latency 3.5-10 s (median ~4.5)
- node_failure_during_intrusion: one track s 140->260 with `coverage_gap:sim_06`, predicted through the gap
- vehicle 2/2, digging 1/1, cctv_down 2/2 events detected; quiet_baseline 0 alerts; 0 false confirmed anywhere
- Live smoke test (amqtt + correlator.run + sim climb at x1): same single confirmed incident as offline.

## Decisions (with reason)
Phase 1 (unchanged): amplitudes re floor = 1, SNR = 20log10; confusion 0.80 diagonal (below real 83%, never tuned up);
`wrong_class_scale` 0.85; one RNG per seed; broker host 127.0.0.1 (Windows localhost IPv6 delay).
Phase 2:
- Sim records every published message (messages.csv) so replay feeds exactly what live MQTT would; telemetry uses no
  RNG, so Phase 1 runs are unchanged for the same seed. Run folder name includes the seed (fast seed loops collided).
- Telemetry levels = per-channel received dB re nominal floor; `noise_floor` = node's fixed quiet floor (install calibration).
- Correlator is pure logic with time passed in; live uses receive time since start, replay uses the 0.5 s grid.
- Only an alert opens an incident; telemetry refines it. Level-only telemetry (no class) joins only within 1 spacing
  and never keeps an incident alive: quiet nodes' 4.5 dB blips otherwise stretched incidents and dragged positions.
- Localisation weight = power over floor when all contributing nodes have levels, else confidence (one scale only).
- `confirmed` = alarm: neighbour rule passes AND not weather-suppressed. A track crossing neighbouring nodes counts
  as multi-node evidence (a walker is heard by one node at a time: 40 m spacing, ~10 m detection radius).
- Velocity from incident centroids (last 3); zero if displacement < spacing/2 (stops stationary jitter).
- Prediction only ends on class evidence (a level blip had cancelled it); gap = next known node ahead is offline;
  `unknown` nodes (node_01 not running) are never a gap.
- Weather "not a source" rule: >= 3 raised nodes reporting the same non-noise class (loud vehicle) is not weather.
- Tuning done on simulated runs (design params only, confusion matrix untouched): level_margin 3 -> 4.5 dB,
  track timeout 20 -> 30 s (slow walkers), level_join 1 spacing, source_agree 3 nodes.

## Known issues / TODO
- vehicle_at_gate: while the vehicle is 50-60 m out it raises all nodes evenly and is treated as ENVIRONMENTAL
  (14-30 s); confirmed ~9 s later than without weather logic (when it becomes a local peak). Needs field data.
- Walker latency: first node's incident stays unconfirmed until the 2nd node (~28-32 s); single-node walkers
  rarely reach 2 alerts at conf >= 0.75. Phase 4 should report this latency explicitly.
- Two intruders close together merge into one incident; no multi-target separation.
- Live mode uses receive time: a sim at `--speed > 1` breaks windows/speeds. Live does not write meta.json
  (replay of live folders uses a fixed start time for timestamps; the logic is unaffected).
- Phase 1 items still open: fixed MQTT client ids, no node restore, vibration uses straight-line distance, all CAL constants.

## Notes for the next phase (Phase 3: 3D view)
- Subscribe to `sentrymesh/system/incident` (+ node `status`/`telemetry` for node colours). Fields: incident_id,
  track_id, status new|update|closed, class, confidence, position_m, x, y (local metres, same frame as
  `world.perimeter`), nodes, verified, confirmed, suppressed_reason, verification, direction (+s/-s/stationary),
  speed_mps, predicted, flags (`coverage_gap:<node>`), timestamp.
- Offline playback source: a run folder's `incidents.csv` + `events.csv` (truth) + `messages.csv`.
- Local x,y needs a geo anchor (lat/lon + bearing of perimeter point 0) in config for Cesium; not added yet.
- Correlator API for embedding: `Correlator(cfg, NodeMap.from_config(cfg), clock)`, `.on_message(t, topic, payload)`,
  `.advance(t) -> [{"t","msg","publish"}]`, `.finish(t)`; `correlator.replay.replay(run_dir)` returns a summary.
