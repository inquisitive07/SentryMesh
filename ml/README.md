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

It calibrates for 3 s (stay quiet), then classifies the mic every 0.5 s. When the same intrusion class appears on 2 windows in a row with ≥ 50% confidence, it sends an alert (`verified: false`, no CCTV yet) to the backend, and the dashboard shows it live. Node `node_01` appears online with heartbeats.

Options: `--no-mqtt` (print only), `--conf 0.6` (stricter), `--small` / `--robust` (one model only), `--record session1` (also saves raw mic + piezo to `session1.wav` for future training), `--wav file.wav` (test without the ESP32).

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
| `firmware/sensor_stream/` | ESP32-S3 firmware streaming mic + piezo at 4 kHz |
| `make_figures.py` | Presentation graphs in outputs/figures/ |
| `replay_to_dashboard.py` | Publishes hold-out predictions to the backend over MQTT |

## Public datasets checked

- **Paired piezo + microphone at a fence:** none found. The fence-vibration papers we cite (for example Mudraje et al., IEEE Access 2024, accelerometer; Moiz et al., 2026, geophone) used their own recordings.
- **Digging:** not in ESC-50. The open Φ-OTDR (fibre-optic vibration) event dataset from Cao et al., 2023, *Results in Optics*, on GitHub, includes digging, walking, knocking, shaking and background noise. It is real vibration data, but from a fibre-optic sensor rather than a piezo, so it is a candidate for a vibration benchmark, not a drop-in replacement for our sensor.

## Next phase

1. Record synchronised piezo + mic windows on the ESP32 for each class (including digging), split by session.
2. Re-run `build_dataset.py` on that data instead of ESC-50 + simulation, then `train.py` and `export_esp32.py`.
3. Port `features.py` to the firmware, flash `sentrymesh_model.h`, and add CCTV decision-level fusion (S1+S2+S3 ablation).
