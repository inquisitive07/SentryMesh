# Live test: real node_01 + simulated nodes + correlator

Goal: check that the real node (ESP32 mic/piezo via `ml\live_mic_bridge.py`) works inside the simulated mesh:
its alerts AND telemetry reach the correlator, it combines with sim nodes into one incident, and it does not
create false alarms on its own. node_01 is at s = 26.3 m on the DJ Hostel fence, between sim_02 (13.1 m) and
sim_03 (39.4 m) (`config.yaml` `world.real_nodes`).

node_01 incidents are **sensors-only (UNVERIFIED)**: node_01 lies inside cam_gate's 15 m circle on the map, but the
camera is simulated and only sees simulated events, and the bridge sends `verified=false`. Expect "unverified
(sensors only)" for node_01-only incidents; that is not a fault. Rehearsal without the ESP32:
`simulation\start_demo_live.bat --fake`; the fake node plays background noise only, until you press w/d/c/v in its
window (one walk/dig/cut/vehicle take, then background; n = background now).

## Setup (one cmd window each, from the repo root `C:\Users\mbara\Desktop\projects\SentryMesh`)
Python windows first run `venv\Scripts\activate`. Close the Arduino Serial Monitor (it holds the COM port).

| # | command | check |
|---|---|---|
| 1 | `amqtt -c simulation\amqtt.yaml` | broker listening on 1883 and 9001 |
| 2 | `cd simulation && python -m sim.serve` | "8 sim nodes online, idle" |
| 3 | `cd simulation && python -m correlator.run` | prints its log folder `runs\live_<timestamp>`: note it |
| 4 | `cd ml && python live_mic_bridge.py --port COM12` (your port) | box still + quiet 10 s: "Calibrated ... mic baseline ... dBFS", no WARNING (else fix, press r) |
| 5 | `cd simulation\viewer && npm run dev` -> http://localhost:5174 | node_01 post with blue ring + REAL tag |
| (opt) | `cd backend && uvicorn app:app --reload`, `cd frontend && npm run dev` | dashboard shows node_01 alerts |

Write down the wall-clock time at the start of each test below (the bridge prints times on every line).

## Tests
1. **Start-up (1 min).** Correlator status line (every 5 s): `online` lists node_01 and sim_02..sim_09. Viewer: node_01
   green. Bridge lines show `quiet` most of the time.
2. **Quiet baseline (3 min).** Nobody near the node, normal room noise. Expected: no incident or WATCH with
   node_01; node_01 mostly green (not yellow "raised") in the viewer.
3. **Real node alone (2 min, sim idle).** Walk / stamp near node_01 for ~10 s, three times, 30 s apart.
   Expected: node_01 alerts (bridge prints `>>> ALERT`) and a **WATCH** (amber) at about s = 26 m with
   nodes = node_01 only. It should NOT be confirmed: one node is not enough by design.
4. **Real + simulated together (3 min).** In the viewer start `intruder_walk_along_fence` (seed 1). The sim
   walker passes node_01 between **t = 18 and 30 s** of the run (viewer timer). Walk/stamp at the real node during
   exactly that time. Expected: one incident whose nodes include sim_02 / sim_03 AND node_01, confirmed, near
   s = 20-35 m. Then repeat once making NO noise at node_01 (sim nodes alone) to compare.
5. **Real noise in a simulated storm (3 min).** Start `storm_wind_rain`. After the weather banner shows
   ENVIRONMENTAL, make walking noise at node_01 for ~10 s. Note whether the node_01 incident is shown, shown as
   SUPPRESSED, or not raised at all. (The real node does not feel the simulated storm, so it looks like a local
   peak: that is a limit of this mixed test, not of the correlator.)
6. **Node offline (1 min).** Ctrl+C in the bridge window. Expected: node_01 offline (status topic) within a few
   seconds, grey post, correlator status `offline node_01`, coverage gap between sim_02 and sim_03. Restart the bridge.
7. **(Optional) alerts only.** Restart the bridge with `--no-telemetry` and repeat test 4: the incident should
   still form from node_01's alert, but without node_01's level/class votes.

Stop: Ctrl+C in every window (bridge first, so node_01 publishes "offline").

## What to report back
1. The output of `cd simulation && python -m correlator.live_summary runs\live_<timestamp>` (messages per node,
   node_01 telemetry rate and excess over its floor, node_01 alerts, incidents that include node_01).
2. The correlator window lines (NEW / CLOSED incidents) and the times you wrote down per test.
3. Per test: what you expected vs what happened, and anything odd in the viewer.

Things to look at: node_01 telemetry rate should be ~2/s (like sim nodes). At rest its excess over the noise floor
should mostly stay below 4.5 dB (the correlator's level margin); if `live_summary` shows many quiet windows above it,
the bridge's calibration was too quiet for the room (press r to recalibrate; `--diag` shows the ratios). That is a Phase 5 calibration item, not
something to tune during the test.

## Wi-Fi node (ESP32 on a power bank) - 10-minute bench test
Full checklist: `HARDWARE_DAY.md` (repo root); details: `ml/README.md`, "Live over Wi-Fi". In the setup table above,
step 4 becomes `cd ml && python live_mic_bridge.py --udp 5005` (or run `simulation\start_demo_live.bat`, which
starts everything). ESP32 LED: blinking = connecting, solid = streaming.

| # | what | pass if |
|---|---|---|
| 1 | Quiet first: USB run (`--port COMx`), note "Calibrated ... mic baseline X dBFS", Ctrl+C. Then the Wi-Fi run in the same place, same quiet: note its floor | Wi-Fi floor within ~2 dB of USB (Wi-Fi bursts can add supply noise to the ADC) and bridge lines mostly `quiet` |
| 2 | Power bank, node 3-5 m from the laptop (then once in the real demo spot), 10 min, normal room noise | `link loss` column mostly 0.0%; Ctrl+C link summary: lost < 1% of packets, no node restarts |
| 3 | Stamp/knock next to the node 5 times, ~1 min apart; watch the dashboard | each gives `>>> ALERT` and appears on the dashboard within ~2 s of the sound (~1-1.5 s is the 2-window gate itself) |
| 4 | Switch the power bank off for 10 s, then on | bridge prints `LINK OFFLINE` ~5 s after, node_01 offline on dashboard/correlator; after power-on LED solid again, `LINK ONLINE`, a `LINK GAP` line (`node restarts 1`), node online |
| 5 | Turn the hotspot off for 20 s, then on | LED blinks, offline after 5 s, reconnects by itself (within ~15-30 s), online again |

Report: the two floor values (test 1), the Ctrl+C link summary and the jitter range seen (test 2), the 5 alert
delays (test 3), and anything from tests 4-5. If loss is above 1%: move the node closer / line of sight to the
phone, keep the phone's other traffic low; if it stays above 1%, **plan B = TCP**: `LINK_MODE LINK_TCP` in
`secrets.h`, re-flash, bridge `--tcp 5005` (`start_demo_live.bat --tcp`), and repeat tests 2-4 (loss should go to
~0; check the alert delay in test 3 again, since TCP turns loss into delay). **USB fallback** for the demo: flash `ml/firmware/sensor_stream/`, plug
in USB, `python live_mic_bridge.py --port COM12` (Serial Monitor closed).
