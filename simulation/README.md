# SentryMesh simulation (Phase 1: engine)

Scenario-driven simulator of a fenced perimeter with 8 sensor nodes (`sim_02`..`sim_09`). Each node publishes
real MQTT alerts/heartbeats/status in the backend's exact formats, so the nodes show up on the existing dashboard.
No visualisation here. Every run writes a ground-truth log.

## Setup (Windows, cmd, from the repo root)
```
venv\Scripts\activate
pip install -r simulation\requirements.txt
cd simulation
python -m pytest -q
```

## Run with the dashboard (4 cmd windows, venv activated in each)
1. Broker: `amqtt` (or `amqtt -c amqtt.yaml` if you have that file) - listens on port 1883
2. Backend: `cd backend && uvicorn app:app --reload`
3. Dashboard: `cd frontend && npm run dev` -> http://localhost:5173
4. Simulation: `cd simulation && python -m sim.run --scenario intruder_walk_along_fence`

Options: `--speed 2` (2x real time), `--seed 1` (same seed = same run), `--no-mqtt` (offline, runs instantly),
`--quiet` (don't print alerts), `--host/--port` (broker), `--config path`.
The backend marks a node offline after 30 s without a heartbeat; heartbeats are every 10 sim-seconds, so keep `--speed` >= 0.5.
At the end of a run every node publishes `offline`.

## Scenarios (`scenarios/*.yaml`)
| name | what happens | expect |
|---|---|---|
| `intruder_walk_along_fence` | walker inside fence, s = 10 -> 150 m | sim_02, 03, 04, 05 alert in sequence |
| `intruder_climb_at_one_point` | approach, climb at s = 150 m for 30 s | mostly sim_05, some sim_06; verified (NE camera) |
| `vehicle_at_gate` | vehicle drives to the gate, idles 40 s | sim_02/03 (and 04) `vehicle`; verified at the gate |
| `digging_near_post` | digging 8 m from sim_07 for 90 s | sim_07 `digging`, unverified (no camera) |
| `storm_wind_rain` | wind + rain, no intruder | many detections, few or no alerts |
| `cctv_down_then_intruder` | climb at gate seen, all CCTV down at 30 s, climb again | verified true, then false |
| `node_failure_during_intrusion` | walker s = 100 -> 270 m, sim_06 dies at 40 s | sim_06 offline, gap in alerts |
| `quiet_baseline` | nothing | no alerts |

Run any: `python -m sim.run --scenario <name> [--speed 2] [--no-mqtt] [--seed 1]`.
A scenario can also set `node_failures`, `cctv_outages` and `config_overrides` (deep-merged into config.yaml).

## Model (all constants in `config.yaml`; "CAL" = to be calibrated from field recordings)
- World: closed polyline perimeter (default 100 x 60 m, gate mid-south), nodes evenly spaced by count or spacing.
- Signal, per node and channel (vibration, acoustic): `source x A(d) + noise`, `A(d) = (d0/max(d,d0))^n * exp(-alpha d)`.
  Per-node noise floor; wind/rain add shared, gusty noise to every node. SNR in dB vs. the node's nominal floor.
- Node, every 0.5 s: detect if SNR > threshold on either channel; class drawn from the confusion matrix row of the
  strongest source (animal -> walk_run, wind/rain -> normal_noise); confidence rises with SNR, lower when wrong.
  Alert gate = real node's: same non-noise class on 2 consecutive ticks, confidence >= 0.5, 3 s cooldown per class.
  `verified` = an online camera's zone contains the true source.

## Run logs: `runs/<timestamp>_<scenario>/`
- `events.csv`: per tick per active event: id, type, strength, x, y, fence position `fence_s`, distance to fence.
- `ticks.csv`: per node per tick: online, nearest event + distance, dominant source, classifier input,
  SNR per channel, detected, predicted class, confidence, alert.
- `alerts.csv`: every alert, with true source/type/distance, whether it was published, and the exact JSON.
- `scenario.yaml`, `config_used.yaml`, `meta.json` (seed, speed, start time) for reproducibility.
