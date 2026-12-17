# SentryMesh ML: Sensor 1 + Sensor 2 classifier (Phase-1 prototype)

Edge classification pipeline from the methodology (section 3.3): 1 s windows at 4 kHz with 50% overlap, vibration and acoustic features, feature-level fusion, a small Random Forest that can be exported to the ESP32, and the false-alarm gate (confidence ≥ 0.6 on 2 consecutive windows).

## Data used in Phase-1 (be clear about this when presenting)

| Channel | Source | Real or simulated |
|---|---|---|
| Acoustic (Sensor 2) | [ESC-50](https://github.com/karolpiczak/ESC-50) public dataset (Piczak, 2015, CC BY-NC 3.0), resampled to 4 kHz | **Real public recordings** |
| Vibration (Sensor 1) | `simulate_vibration.py`, modelled on signal behaviour reported in seismic-intrusion papers | **Simulated** |

No public dataset records a fence-mounted piezo and a microphone together, so the two channels are paired by class, not recorded at the same moment. These results show that the **pipeline works**. They are **not field accuracy**. The next phase replaces both channels with our own synchronised recordings from the ESP32 node and retrains with the same scripts.

Class mapping from ESC-50: normal/noise = rain, wind, thunderstorm, crickets, insects, birds, dog, cow · walk/run = footsteps · vehicle = engine, train · climbing/cutting = hand saw, chainsaw. **Digging is not in ESC-50**, so it waits for our own field data.

## Phase-1 results (5-fold CV, split by recording)

| Model | Accuracy | Macro F1 | False alarms (noise recordings, after gate) | Threat recordings detected (after gate) |
|---|---|---|---|---|
| S1 vibration (simulated) | 0.77 | 0.70 | 5.5% | 87.0% |
| S2 acoustic (ESC-50) | 0.69 | 0.58 | 7.4% | 42.0% |
| **S1+S2 fused** | **0.85** | **0.76** | **1.6%** | 82.5% |

Fusion gives the best accuracy and cuts false alarms by about 3–5x compared with either sensor alone. Walk/Run is the weakest class (only 40 footstep recordings in ESC-50; often confused with noise). One caveat: because the two channels are paired by class rather than recorded together, their errors are more independent than they will be in the field, so the fusion gain is probably optimistic. Full numbers are in `outputs/metrics.json` and `outputs/report.txt`.

## Run it

```bat
cd ml
pip install -r requirements.txt
python build_dataset.py        :: downloads ESC-50 (~600 MB) the first time, writes data/features.npz
python train.py                :: ablation, metrics, charts in outputs/, models in models/
python export_esp32.py         :: outputs/sentrymesh_model.h for the ESP32 firmware
```

`data/features.npz` is included, so you can skip `build_dataset.py` (and the download) and go straight to `train.py`.

## Live demo: classify a sound

`predict_audio.py` uses the **robust acoustic model** from `train_robust.py`: gradient-boosted trees trained on ESC-50 folds 1–4 **plus 4 augmented copies of every recording** that imitate a cheap speaker and laptop mic (bass cut, room echo, background noise, volume changes, clipping). By default it uses an **ensemble**: 30% the small Random Forest + 70% the robust model (probabilities averaged), and it also prints each model's own answer. `--robust` or `--small` uses one model only.

| Unseen fold 5 (101 recordings) | Clean | Laptop-mic-like (degraded) |
|---|---|---|
| Small Random Forest (ESP32) | 77% correct, 69% avg confidence | 65% correct, 68% confidence |
| Robust model (boosting + augmentation) | 80% correct, 86% confidence | **77% correct, 80% confidence** |
| **Ensemble (default)** | **84% correct**, 79% confidence | 76% correct, 74% confidence |

The model was trained on ESC-50 folds 1–4. Everything in `demo_clips/` is from fold 5, which that model never saw. Files are named after their true ESC-50 category, so the script marks each result correct or wrong and prints a score.

```bat
python predict_audio.py demo_clips\footsteps_2.wav    :: one recording, with per-window predictions
python predict_audio.py demo_clips                    :: 13 sample recordings (10/13 correct)
python predict_audio.py demo_clips\all_unseen         :: all 101 unseen recordings (84/101 = 83% correct)
python predict_audio.py --mic 5                       :: record 5 s from the laptop mic and classify
```

Accuracy is about 80% per whole recording (window probabilities averaged). The live-mic mode works, but expect more mistakes than with files. Turn off Windows mic noise suppression / audio enhancements first, because they filter out steady sounds such as engines. The laptop mic, the room and a phone speaker all differ from the ESC-50 recordings the model learned from, which is exactly why the next phase retrains on recordings from our own ESP32 mic.

## Live: ESP32 mic → model → dashboard

1. Flash `firmware/sensor_stream/sensor_stream.ino` to the ESP32-S3 (Board: ESP32S3 Dev Module, USB CDC On Boot: Enabled). It streams the mic (GPIO4) and piezo (GPIO5) at 4 kHz over USB.
2. **Close the Arduino Serial Monitor** (only one program can use the port).
3. Start the broker, backend and dashboard as usual, then:

```bat
python live_mic_bridge.py --port COM12
```

It calibrates (keep the box still and quiet: 10 s live, 3 s for `--wav` replays; see "Getting live detection
working" below), then classifies the mic every 0.5 s. When the same intrusion class appears on 2 windows in a row with ≥ 50% confidence, it sends an alert (`verified: false`, no CCTV yet) to the backend, and the dashboard shows it live. Node `node_01` appears online with heartbeats.

Options: `--no-mqtt` (print only), `--conf 0.6` (stricter), `--legacy` (old ESC-50 ensemble instead of the device model), `--small` / `--robust` (one old model only), `--no-piezo-model` (vibration detector only), `--record session1` (also saves raw mic + piezo to `session1.wav` for future training), `--wav file.wav` (test without the ESP32: a 2-channel 4 kHz device recording such as `real/R1/s1_A_dig_5m_01.wav` is replayed as raw mic + piezo; any other file as mic only with a quiet simulated piezo), `--no-telemetry`.

What the bridge sends (Phase 5): the alert keeps the backend's format and adds `vibration`, `vib_class`, `vib_conf`
(the backend ignores extra fields; `verified` stays false). Telemetry (for the correlator) adds `vibration`,
`piezo_health`, `vib_class`, `vib_conf`; every heartbeat carries `piezo_health` (sent at once when it changes).
The **mic model alone** decides the alert class and confidence; the piezo outputs are reported next to it.
Console: `HH:MM:SS  loud 3.5x  sound  THREAT  97%  mic Digging 98%  vib vibration Digging 40%`.

### Getting live detection working (calibration, presets, `r`, `--diag`)
Seen live: after start-up, walking/stamping gave only `loud 1.2-1.5x` and `vib none` on every window, while the same
box had given `vib strong` for walking before. Likely causes: movement during the old 3 s calibration (baselines
too high), the box on a table (no ground coupling), a loose piezo. What the bridge does now:
- **Presets.** LIVE (automatic for `--port`, `--udp`, `--tcp`; `--live` forces it for a `--wav` rehearsal): quiet
  gate **1.5x**, calibration **10 s**, baselines = **20th percentile** of the calibration windows' RMS (mic and
  piezo), so a few seconds of movement do not inflate them. REPLAY (`--wav`, evaluation): 2.0x, 3 s, median: the
  behaviour all recorded/evaluated numbers were made with. Override single values with `--quiet-factor`,
  `--calib-s`, `--calib-pct`. (Loss-free `--udp` now equals `--wav --live`, not plain `--wav`.)
- **Printed calibration:** mic baseline (dBFS, range over the windows, the "sound" threshold), piezo baseline
  (counts RMS, range), piezo mid, the vibration and impulse thresholds in counts.
- **Warnings** (thresholds set by hand, to check on the hardware): piezo baseline > 15 counts (a still sensor gives
  ~2-6) -> "piezo baseline high: keep the box still and press r"; piezo mid > 200 counts from ~1950 -> "piezo
  off-centre: check wiring"; mic baseline > -18 dBFS -> "mic baseline high"; 80th/20th percentile spread of either
  channel > 3x -> "level varied ... during calibration: press r when still".
- **Recalibrate without restarting:** press **r** in the bridge window, or publish `recalibrate` (or
  `{"cmd": "recalibrate"}`) to `sentrymesh/<node>/control`, e.g.
  `python -c "import paho.mqtt.publish as p; p.single('sentrymesh/node_01/control','recalibrate',hostname='localhost')"`.
- **`--diag`:** each line also shows `[diag mic -40.1 dBFS | piezo 5.3x imp 2 mid 1950 impacts3s 4]` (mic level,
  piezo RMS over its baseline, impulses in the window, piezo mid, footstep-rule impacts in the last 3 s), even
  when nothing is detected. Piezo ratio ~1.0x and imp 0 while stamping next to the box = the piezo does not feel
  it (on a table / loose): put the box on the ground, press the piezo on firmly, then press r.

Checked (synthetic device files replayed with `--wav --live --diag`, `test_calibration.py`): 6 s of handling inside
the 10 s calibration -> 20th percentile piezo baseline 4.0 counts and footsteps (impacts of 150 counts) alerted 3x;
the median (`--calib-pct 50`) gave 71.8 counts and 0 alerts, which is the failure seen live. Both printed the
"varied" warnings. Piezo noise 30 counts -> "piezo baseline high"; mid 1700 -> "piezo off-centre". `recalibrate`
over MQTT (test broker) restarted the calibration. Fake node background (R1 noise) via `--udp` with the LIVE
preset: 0 mic alerts in 100 s (112 sound windows, all but 2 Normal/Noise), 1 footstep-rule alert (handling knock
in noise_02; the `--fake` demo runs with `--no-footstep-rule`).

## Live over Wi-Fi: ESP32 on a power bank (UDP, or TCP as plan B)

For the demo the ESP32 runs on a power bank and streams the same 4 kHz mic + piezo samples over Wi-Fi; the laptop
stays the gateway (`live_mic_bridge.py --udp 5005` or `--tcp 5005`, then the same models, smoothing, piezo, threat
score and MQTT). The USB firmware and `--port COMx` stay the fallback. Step-by-step for the day with the hardware:
`HARDWARE_DAY.md` (repo root).

- **Firmware** `firmware/sensor_stream_wifi/sensor_stream_wifi.ino`: Wi-Fi station (2.4 GHz), `WiFi.setSleep(false)`,
  a 4 kHz hardware timer wakes a top-priority sampling task on core 1 (Wi-Fi is on core 0), packets are sent from a
  16-slot queue (0.8 s), so Wi-Fi stalls do not move the sample timing. Packet = `0xA5 0x5A` + uint32 sequence
  number + 200 mic/piezo uint16 pairs (806 bytes, 50 ms). A block that cannot be sent still uses up its sequence
  number, so every loss shows on the laptop. Auto-reconnect (full restart of the connection after 15 s down).
  LED: blinking = connecting / not sending, solid = streaming. Serial log (115200) every 10 s: RSSI, target, sent,
  failures.
- **Link modes** (`LINK_MODE` in `secrets.h`):

  | mode | laptop IP in secrets.h | how |
  |---|---|---|
  | `LINK_UDP_BROADCAST` (default) | not needed | UDP to the subnet broadcast address (from `localIP`/`subnetMask`); the bridge answers its node with the 4-byte datagram `SMGW`, then the node sends **unicast** to that address (Wi-Fi unicast is acknowledged and retried, broadcast is not). No reply for 10 s -> broadcast again. `BROADCAST_ONLY 1` keeps pure broadcast. |
  | `LINK_UDP_UNICAST` | `LAPTOP_IP` | UDP to the fixed address. |
  | `LINK_TCP` | optional | TCP client to `LAPTOP_IP`, or (if `""`) broadcasts `SMHI` once a second until a bridge answers `SMGW`, then connects. Reconnects every 2 s. |

- **Bridge** `--udp PORT` / `--tcp PORT` (`udp_link.UdpSource` / `TcpSource`): a sequence gap drops every window
  that would span it (buffers, smoothing and the 2-window alert run restart; samples are never filled in).
  Late/duplicate packets are dropped; a jump back (big, or any after an offline period / on a new TCP connection) =
  ESP32 restart. Each console line ends with `link loss x% jit y ms` (last 10 s; jitter = standard deviation of the
  time between consecutive packets, nominal 50 ms); telemetry adds `link_loss_pct`, `link_jitter_ms`. No packets for
  5 s (`--offline-after`) -> status `offline` and heartbeats paused; packets again -> `online`. Heartbeat `ip` = the
  ESP32's address. Ctrl+C prints a link summary (received, lost %, gaps, restarts, ignored).
- **One node only:** the first sender is locked in for the run; other addresses are ignored and named once on the
  console (also while the node is offline: in a test a second sender otherwise took over during a pause). If the
  ESP32 gets a new address, restart the bridge or use `--node-ip <address>`.
- **Cost of loss:** one lost packet removes the 2 one-second windows that contain it. Measured with the fake node at
  2% random loss: ~40% of windows dropped (alerts still came through). Hence the bench-test target of < 1% loss.
- **When to use TCP:** only if the bench test shows > 1% packet loss with UDP (after moving the node closer). TCP
  retransmits lost Wi-Fi frames, so loss becomes delay instead of gaps; but a long stall still overflows the node's
  0.8 s queue (seq gap, same handling) and adds latency. UDP stays the default because it never adds delay.

### Setup

1. **Network:** phone hotspot on **2.4 GHz** (Android: Hotspot > AP band 2.4 GHz; iPhone: Maximise Compatibility ON).
   College Wi-Fi with a login page does not work (the ESP32 cannot log in). Connect the laptop to the same hotspot.
2. **Secrets:** copy `firmware\sensor_stream_wifi\secrets.example.h` to `secrets.h` (same folder, gitignored) and set
   `WIFI_SSID`, `WIFI_PASSWORD`, `LINK_PORT` (5005). Keep `LINK_MODE LINK_UDP_BROADCAST`: no laptop IP needed.
   For `LINK_UDP_UNICAST` / a fixed TCP server: `ipconfig` in cmd, "Wireless LAN adapter Wi-Fi" > IPv4 Address.
3. **Firewall** (cmd **as Administrator**, once; the hotspot is usually a "Public" network, hence `profile=any`):
   ```bat
   python -c "import sys; print(sys._base_executable)"
   netsh advfirewall firewall add rule name="SentryMesh UDP 5005" dir=in action=allow protocol=UDP localport=5005 profile=any program="C:\Python312\python.exe"
   netsh advfirewall firewall add rule name="SentryMesh TCP 5005" dir=in action=allow protocol=TCP localport=5005 profile=any program="C:\Python312\python.exe"
   ```
   (use the path the first line prints: a venv's python.exe starts that base interpreter). If Windows shows an
   "Allow access" pop-up the first time, tick both private and public networks.
4. **Arduino IDE:** Board **ESP32S3 Dev Module** (esp32 core 3.x), USB CDC On Boot **Enabled**, open
   `sensor_stream_wifi.ino`, Upload. Serial Monitor at 115200: `Wi-Fi up, IP ..., mode UDP broadcast ...`, then
   `Bridge found at <laptop>: sending unicast` once the bridge runs. Then power it from the power bank.
5. **Run:** broker, backend, dashboard as usual, then `python live_mic_bridge.py --udp 5005` (keep still and quiet 10 s
   for the calibration, as with USB; `r` recalibrates). Whole demo in one go: `simulation\start_demo_live.bat` (see `HARDWARE_DAY.md`).

Test without hardware (two cmd windows in `ml\`):
```bat
python live_mic_bridge.py --udp 5005 --no-mqtt
python fake_udp_node.py real\R1\s1_A_noise_0m_01.wav real\R1\s1_A_dig_5m_01.wav --loss 0.02 --pause-at 26 --pause-for 7
```
`fake_udp_node.py` replays device recordings as the same packets in real time; `--tcp` (client for `--tcp`),
`--loss`, `--burst-every/--burst-len`, `--jitter-ms`, `--pause-at/--pause-for` (offline after 5 s, online again),
`--from-ip 127.0.0.2` (a second node, for the source lock), `--broadcast`, `--loop`, `--duration`. Note: the fake
node's own timing on Windows gives ~6 ms "jitter" on localhost. With no loss, `--udp` gives line-for-line the same
output as `--wav` on the same file. Unit tests: `python -m pytest -q test_udp_source.py test_tcp_source.py`.
Rehearse the whole demo without the ESP32: `simulation\start_demo_live.bat --fake` (or `--tcp --fake`).

**Fake node keys (demo).** With no files, `python fake_udp_node.py` loops the background takes of one session
(`real\R1\*_noise_*.wav`; `--session R4` etc.), so node_01 stays quiet (checked: 0 alerts over all three R1 noise
takes). In its window press **w** walk, **d** dig, **c** cut, **v** vehicle: it plays ONE take of that class from the
same session (rotating through the takes, ~33 s each), prints what is playing, then returns to background; **n**
returns to background at once. `--script "40:d,120:n"` presses keys at stream times (s). Files on the command line
replace the background playlist (played once, or `--loop`), as before; loss/jitter/pause/`--tcp` work in both modes.
Checked with the bridge (`--udp --no-mqtt`, 0.5% loss): background 35 s quiet, `d` -> Digging alerts within ~6 s,
`n` -> alerts stop, `c` -> Climbing/Cutting alerts for the take, then quiet again.

**node_01 incidents are sensors-only (UNVERIFIED).** On the map node_01 (s = 26.3 m) lies inside cam_gate's 15 m
circle (5.3 m from its centre), but cam_gate is a SIMULATED camera: it only "sees" simulated events, and the bridge
always sends `verified=false`. So an incident from node_01 alone is shown as "unverified (sensors only)"; it becomes
verified only if a simulated event inside a camera zone adds a verified alert to the same incident.

**10-minute bench test:** `simulation/LIVE_TEST.md`, section "Wi-Fi node". **USB fallback:** flash
`firmware/sensor_stream/sensor_stream.ino`, plug in USB, `python live_mic_bridge.py --port COM12`.

## Mic model: device-adapted (Phase 5)

`models/acoustic_device.joblib` (card: `models/acoustic_device_card.json`), loaded by default by `predict_audio.py`
and `live_mic_bridge.py` (`--legacy` = old ESC-50 models). 5 classes: normal_noise, walk_run, digging,
climbing_cutting, vehicle.

- **Data:** 56 takes / 3304 one-second windows recorded **through our node** (mic + ADC) with `record_session.py`:
  sounds played near the node at two spots (rounds R1, R4 = spot A; R5, R6 = spot B; `real/`), plus live walking
  takes. Plus 8790 ESC-50 windows (clean, and mixed with background from our recordings).
- **Training** (`train_device.py`, recipe chosen by `improve.py` on held-out rounds/spots, `outputs/real/improve.txt`):
  HistGradientBoosting on the 30 acoustic features; device windows weighted x3; class probabilities averaged over
  3 windows (causal; in the bridge the history restarts after a quiet window).
- **Held-out results (from the card, smoothing 3, 5 classes, chance ~0.20):**

  | Split | window acc | macro-F1 | take acc |
  |---|---|---|---|
  | leave-one-round-out | 0.49 | 0.48 | 0.64 |
  | spot A -> spot B | 0.44 | 0.42 | 0.54 |
  | spot B -> spot A | 0.39 | 0.32 | 0.46 |

  The zero-shot ESC-50 ensemble on the same device recordings: window acc 0.33, macro-F1 0.27 (4 classes, dig
  excluded; `outputs/real/report.txt`). So the ~83% ESC-50 figure does **not** transfer to our device; the device
  model is better but still weak across spots. The final model is trained on **all** rounds, so replaying a
  `real/` recording through it is not a test (it has seen it).
- Re-run: `python real_eval.py`, `python improve.py`, `python train_device.py` (needs `real/` and the ESC-50 audio).

### v2 verification (augmented ensemble, default `--model v2`)

`models/acoustic_device_v2.joblib` (~118 MB with `compress=3`, gitignored; see `models/README_v2.md` and `download_v2.py`, card: `models/acoustic_device_v2_card.json`) is a 0.40/0.35/0.25 ensemble of `FastConv1D` (32x30 log-mel CNN) + `MLPClassifier` + `ExtraTreesClassifier` (180 spectral/modulation features), trained on 3,304 real + 13,216 augmented real + 1,706 degraded/mixed ESC-50 windows (`augment_dataset.py`, `train_augmented.py`). `live_mic_bridge.py` supports `--model v1|v2` (default `v2`, automatically falling back to `v1` with a warning if the v2 file is missing or fails to load).

- **Honesty / selection bias:** All v2 design choices (models, ensemble weights, 180 features, 32x30 log-mel input, augmentation settings, ESC-50 degradation) were selected **after** seeing held-out results on `ml/real/`, so the reported gains may be partly optimistic. In particular, **spot `A->B` shows no meaningful gain** (`+0.005` under `scikit-learn 1.6.1`, and `-0.028` under `scikit-learn 1.9.1` where `v1` improved on `A->B`, while `v2` itself remained within `0.004` across versions).
- **Leakage check (`test_v2_leakage.py`):** PASSED across all folds of LORO, spot `A->B`, spot `B->A`, and 5-fold take CV (every augmented copy and mixed noise window comes strictly from training takes/rounds).
- **Deployment check (`test_v2_deploy.py`):** PASSED (bridge inputs match training `< 1e-6`; latency median ~59 ms, p95 ~64 ms < 200 ms; `torch>=2.0` added to `requirements.txt`; missing/corrupt v2 fallback to v1 tested).
- **Head-to-head (`compare_v1_v2.py` in `venv`, `scikit-learn==1.9.1` -> `outputs/real/v1_vs_v2.md`; identical splits, `demo_clips` ESC-50 pool, `real/` reused across Phases 5a-5e):**

  | Split | v1 4-grp 5s evt | v2 4-grp 5s evt | delta | v1 Threat AUC | v2 Threat AUC | delta |
  |---|---|---|---|---|---|---|
  | LORO | 0.526 | 0.634 | **+0.108** | 0.846 | 0.867 | +0.021 |
  | A->B | 0.573 | 0.544 | -0.028 | 0.840 | 0.820 | -0.019 |
  | B->A | 0.436 | 0.522 | +0.086 | 0.835 | 0.892 | +0.057 |

- **Status / Decision:** Wired into `live_mic_bridge.py` (`--model v2` default when `acoustic_device_v2.joblib` is present and loads, automatic fallback to `v1` with a warning otherwise; `--model v1` kept for demo fallback). Note: under `scikit-learn==1.9.1`, `v2` beats `v1` on LORO (+10.8 pts) and `B->A` (+8.6 pts), while `v1`'s `A->B` jump (`0.542 -> 0.573`) puts `v2` slightly behind `v1` on `A->B` (`-0.028` / Threat AUC `-0.019`). Fetch `models/acoustic_device_v2.joblib` via `python download_v2.py` or regenerate locally with `python train_augmented.py`.

### Threat score (threat vs no threat)

`threat = 1 - P(normal_noise)` from the smoothed device-model probabilities (0 on quiet windows). The bridge adds
`"threat"` (0-1, 2 decimals) to telemetry and the alert JSON and prints `THREAT xx%`; the alert gate is unchanged
(the threat score is information only). The dashboard shows "Threat detected" with the class as "likely <class> (conf)".
Evaluated with `python threat_eval.py` (same recipe, splits and 3-window smoothing as `improve.py`, same data hash
d2343da2c17c) -> `outputs/real/threat.json`. Threat = any of the 4 intrusion classes:

| Split | AUC | threshold 0.5: threat windows detected / noise windows flagged | 0.7: detected / flagged | takes (>= 50% windows >= 0.5): threat detected / noise flagged |
|---|---|---|---|---|
| leave-one-round-out | 0.86 | 0.93 / 0.41 | 0.80 / 0.27 | 1.00 / 0.33 (44 threat, 12 noise takes) |
| spot A -> spot B | 0.82 | 0.92 / 0.46 | 0.74 / 0.20 | 1.00 / 0.33 (22 / 6) |
| spot B -> spot A | 0.88 | 0.89 / 0.34 | 0.69 / 0.14 | 1.00 / 0.33 (22 / 6) |

So "is something there" is much more reliable than "what is it" (5-class window accuracy 0.39-0.49 above), but
about a third of noise windows still score >= 0.5: the score is shown with the alert, not used to raise alerts.

### Pretrained embeddings (YAMNet) tested, not deployed (Phase 5d)

Question: do YAMNet embeddings (AudioSet-pretrained, TF Hub) beat our 30 MFCC features with the same protocol?
`embeddings.py` (4 kHz -> 16 kHz, [mean, std] of the 0.96 s frame embeddings = 2048-d) and `embed_eval.py` (same
audio for both feature types, identical ESC-50 mixes per split; HGB and logistic regression; real-only and
"+ESC clean+mixed, real x3"; LORO and spot A<->B; 3-window smoothing). Full tables: `outputs/real/embeddings.md`.
**Limitation:** our audio has no content above 2 kHz, while YAMNet's mel bands go to 7.5 kHz (upper bands empty).

Decision rule, declared before the run: deploy only if embed + logistic regression + "clean+mixed, real x3" beats
MFCC + HGB (the deployed recipe, same run) by >= 0.05 on LORO smoothed window accuracy AND is not worse on spot A->B.

| smoothed window acc / macro-F1 / take acc | LORO | spot A->B | spot B->A | threat AUC LORO / A->B / B->A |
|---|---|---|---|---|
| MFCC + HGB (baseline) | 0.53 / 0.51 / 0.68 | 0.43 / 0.41 / 0.46 | 0.40 / 0.32 / 0.43 | 0.83 / 0.84 / 0.87 |
| embed + LR (primary) | 0.53 / 0.51 / 0.71 | 0.45 / 0.44 / 0.57 | 0.55 / 0.51 / 0.68 | 0.83 / 0.78 / 0.88 |

**Result: keep MFCC.** LORO delta +0.001 (needed +0.05); A->B +0.026 (passes). No other embedding config would have
passed either. The bridge and the ESP32 keep the MFCC model; `acoustic_device.joblib` is unchanged. The MFCC
baseline scored LORO 0.53 here vs 0.49 on the card (different random ESC mixes), so mixing alone moves results by ~0.04.

**Post-hoc observation (not part of the rule, not a basis for deployment):** across spots, embeddings do better.
B->A 0.55 vs 0.40 window acc (macro-F1 0.51 vs 0.32), and every embedding config scores >= 0.45 in both spot
directions, where the best MFCC config scores 0.43 / 0.40. Within a spot (LORO) they are equal. Threat-vs-no-threat
is not better (A->B AUC 0.78 vs 0.84). This rests on 2 spots from a single day, chosen after seeing the results. To
test it honestly, record a new spot/day and declare the cross-spot rule before scoring.

Re-run (cmd, needs `pip install -r requirements-embeddings.txt`): `python embed_eval.py extract mfcc`,
`python embed_eval.py extract embed` (~34k windows, long), `python embed_eval.py eval`; caches in
`data/emb_cache/` and the YAMNet download in `models/tfhub_cache/` (both gitignored). `python embeddings.py --bench`
= per-window latency: on this laptop 2 YAMNet frames per 1 s window, median
14.6 ms, p95 17.9 ms (resample + YAMNet, no classifier), well under the 200 ms budget: speed is not what ruled it out.

## Vibration (piezo): rule-based detector + simulation-trained classifier (Phase 5)

1. `vibration_detector.py` (rule-based, no training): calibrated on the bridge's quiet calibration windows (raw
   piezo counts); per window `level` = none / vibration (RMS >= 3x quiet, or a sharp impulse) / strong (>= 30x:
   knock, handling, tamper) and `health` = ok / stuck (no variation) / offset (mid level > 300 counts off for 4
   windows). A faulty sensor reports level none. `python vib_check.py` runs it on the field recordings.
2. `models/piezo_sim.joblib` (`train_piezo.py`, card `models/piezo_sim_card.json`): Random Forest on
   `vibration_features`, trained on **simulated** class signatures (`simulate_vibration.py` + a digging model) added
   to **real quiet piezo noise** from our node (rounds R1, R4). It runs only when level != none.
   - **74% accuracy (macro-F1 0.75) on a simulated test set** (noise from unseen rounds R5, R6; chance 0.20).
   - **Field validation pending:** in the recording session the piezo was not ground-coupled (held against the
     playback phone); on those windows it scores 0.21, which is not a valid field test. Needs ground-coupled takes.

3. **Footstep rule** (`vibration_detector.FootstepRule`, on by default, `--no-footstep-rule` turns it off;
   **NOT field-validated**). Impact onsets in the piezo stream (deviation over the detector's impulse threshold
   after >= 50 ms below it; onsets < 0.15 s apart = one impact). If the last 3 s hold 3-10 impacts spanning >= 1.2 s
   with a median interval of 0.3-1.1 s (about 1-3 steps/s), the bridge sends an alert `class walk_run`,
   `"source": "vibration"`, `verified: false`, confidence = threat = rule strength 0.5-1.0 (0.5 + 0.25 x regularity
   + 0.25 x step count), plus `steps`, `step_rate_hz`. It works with a quiet mic, shares the walk_run cooldown with
   the mic, and a mic alert in the same window wins (mic alerts now carry `"source": "mic"`; the backend ignores
   the field). Thresholds were set from gait rates, not fitted to data.
   - Evidence: the only real evidence is one live log where walking gave `vib strong` while the mic stayed quiet.
     The field-session piezo was held against the playback phone, so the recordings cannot validate it. On them
     (offline, `real/*/*.wav`) it is on in 6-12% of windows of EVERY class, noise included (noise 9.3%, 4/12 takes:
     handling knocks; walk 8.2%). That is no discrimination on these takes. For that reason
     `start_demo_live.bat --fake` runs the bridge with `--no-footstep-rule` (R1 noise_02 would fire at ~19 s).
   - Synthetic checks (`test_footstep_rule.py`): fires on 1.0 / 1.8 / 2.8 steps/s (first alert ~2 s after the 3rd
     step); silent on quiet, one knock, a 3-knock burst, 6/s rattle, continuous 30 Hz vibration. Bridge replay of a
     synthetic device file (quiet mic + steps at 1.8/s): 3 walk_run alerts with the mic "quiet"; 0 with the rule off.
   - To validate: ground-coupled takes (box on/in the ground) of walking at 1, 3, 5 m plus noise/handling takes.

Test without hardware: `python -m pytest -q test_bridge_piezo.py test_footstep_rule.py` (fake piezo: quiet, knocks,
stuck, offset; synthetic footsteps).

### Quiet gate (`--quiet-factor`)
A window below `--quiet-factor` x the calibrated loudness counts as quiet (Normal/Noise, mic model not run). Share of
windows (after a 3 s median calibration) that pass the gate on `real/*/*.wav` (measured by the user; re-computed here with
the bridge's calibration, same within 1 point; the 1.5x column computed here):

| class | 2.0x (default) | 1.7x | 1.5x | 1.4x |
|---|---|---|---|---|
| walk | 29% | 37% | 46% | 51% |
| dig | 40% | 49% | 54% | 58% |
| cut | 54% | 70% | 78% | 84% |
| vehicle | 71% | 80% | 84% | 86% |
| noise | 38% | 45% | 51% | 57% |

Walk (the weakest class) loses 71% of its windows at the gate at 2.0x. Lowering the gate lets more intrusion
windows reach the model, but also more noise windows (the model then has to call them Normal/Noise). **Recommended
for a quiet demo room: `--quiet-factor 1.5`** (walk 29 -> 46%, noise 38 -> 51%). This is now the LIVE preset
(`--port/--udp/--tcp`); `--wav` replays and the evaluation stay at 2.0.

### Speech rule: tested and REJECTED (negative result)
Idea: drop windows that are human speech (people talking near the node) before the mic model. `speech_rule_check/`
(`speech_rule.py`, `check_speech.py`, `speech_rule_results.txt`): a window is speech if >= 40% of its louder 50 ms
frames are voiced (autocorrelation peak >= 0.5 at an 85-300 Hz pitch) and kurtosis < 6; thresholds fixed in
advance. On `real/*/*.wav` windows passing a 1.4x gate (re-run here, identical):

| class | gated windows | flagged as speech | takes > 50% flagged |
|---|---|---|---|
| cut | 592 | 20.1% | 2/12 |
| dig | 410 | 9.0% | 0/12 |
| noise | 402 | 19.7% | 2/12 |
| vehicle | 405 | 4.4% | 0/8 |
| walk | 364 | 5.5% | 0/12 |

It flags cutting (a pitched sawing sound) as often as noise, so suppressing "speech" would remove 20% of the cut
windows: not wired into the bridge. (The noise takes are not speech-labelled either, so even its 20% on noise is
not a measured speech hit rate.)

## Send model predictions to the dashboard

With the MQTT broker and backend running:

```bat
python replay_to_dashboard.py --node node_01 --interval 3
```

This replays the 101 fold-5 recordings that the hold-out model never saw. Each recording is classified window by window, passed through the gate, and published as an alert in the exact ESP32 packet format (`verified: false`, because no CCTV result is fused in the replay). The terminal shows the true label next to each prediction. Use `--dry-run` to print without MQTT.

## Files

| File | Purpose |
|---|---|
| `config.py` | Sample rate, windows, class mapping, gate settings, model size |
| `features.py` | NumPy feature extraction (port this maths to the firmware) |
| `simulate_vibration.py` | Simulated piezo signals (placeholder until field data) |
| `build_dataset.py` | Windows ESC-50 audio, pairs with simulated vibration, extracts features |
| `train.py` | Cross-validated ablation (S1, S2, S1+S2), gate evaluation, plots, saved models |
| `export_esp32.py` | Random Forest → C header via micromlgen |
| `train_robust.py` | Augmented, gradient-boosted acoustic model for live demos (needs the ESC-50 audio) |
| `predict_audio.py` | Classify an audio file, a folder, or the laptop mic |
| `live_mic_bridge.py` | Live ESP32 mic → model → MQTT alerts → dashboard |
| `record_session.py` | Guided recording of device takes (mic + piezo, 2-channel wav + metadata.csv) |
| `real/`, `real_eval.py`, `improve.py`, `train_device.py` | Device recordings, their evaluation, recipe search, final device mic model |
| `embeddings.py`, `embed_eval.py` | Phase 5d: YAMNet embeddings vs MFCC (tested, not deployed; `outputs/real/embeddings.md`) |
| `vibration_detector.py`, `vib_check.py` | Rule-based piezo vibration detector + health; check on field recordings |
| `train_piezo.py` | Simulation-trained piezo classifier (`models/piezo_sim.joblib`) |
| `test_bridge_piezo.py` | Fake-piezo unit tests for the bridge |
| `test_calibration.py` | Calibration presets, percentile baselines, start-up warnings, `recalibrate` command |
| `test_footstep_rule.py` | Synthetic-piezo tests for the footstep rule (`vibration_detector.FootstepRule`) |
| `speech_rule_check/` | Speech (voicing) rule + check on `real/`: rejected (negative result, see Vibration section) |
| `firmware/sensor_stream/` | ESP32-S3 firmware streaming mic + piezo at 4 kHz over USB (fallback) |
| `firmware/sensor_stream_wifi/` | Same stream over Wi-Fi (UDP broadcast->unicast, UDP fixed IP, or TCP) with sequence numbers (`secrets.example.h` -> `secrets.h`) |
| `udp_link.py`, `fake_udp_node.py`, `test_udp_source.py`, `test_tcp_source.py` | Packet format, `UdpSource`/`TcpSource` (gaps, loss, jitter, offline, source lock, discovery reply); fake Wi-Fi node (UDP/TCP) replaying device WAVs; tests |
| `requirements-embeddings.txt` | Optional TensorFlow deps for `embeddings.py` / `embed_eval.py` only |
| `make_figures.py` | Presentation graphs in outputs/figures/ |
| `replay_to_dashboard.py` | Publishes hold-out predictions to the backend over MQTT |

## Public datasets checked

- **Paired piezo + microphone at a fence:** none found. The fence-vibration papers we cite (for example Mudraje et al., IEEE Access 2024, accelerometer; Moiz et al., 2026, geophone) used their own recordings.
- **Digging:** not in ESC-50. The open Φ-OTDR (fibre-optic vibration) event dataset from Cao et al., 2023, *Results in Optics*, on GitHub, includes digging, walking, knocking, shaking and background noise. It is real vibration data, but from a fibre-optic sensor rather than a piezo, so it is a candidate for a vibration benchmark, not a drop-in replacement for our sensor.

## Next phase

1. Record synchronised piezo + mic windows on the ESP32 for each class (including digging), split by session.
2. Re-run `build_dataset.py` on that data instead of ESC-50 + simulation, then `train.py` and `export_esp32.py`.
3. Port `features.py` to the firmware, flash `sentrymesh_model.h`, and add CCTV decision-level fusion (S1+S2+S3 ablation).
