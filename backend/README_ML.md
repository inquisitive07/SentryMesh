# SentryMesh Track C: ML pipeline (intrusion detection)

Server-first, ESP32-ready: Python inference now (replaces the random class in `fake_node.py`), compact C export for the ESP32 later.

```
audio/vibration WAVs -> 4 kHz -> band-pass -> 1 s windows (0.5 s hop) -> 19 features -> Random Forest
   -> calibrated confidence -> threshold + consecutive-window gate -> MQTT alert (schema.py JSON)
```

## 0. Install

Copy `ml/`, `ml_node.py` and `requirements-ml.txt` into the project root, next to `app.py` and `fake_node.py`.

```
pip install -r requirements-ml.txt
python -m ml.selfcheck          # 10 s sanity tests, should print PASS for every line
```

## 1. Run everything end to end (synthetic data, about a minute)

```
python -m ml.data.prepare_data --synthetic      # generate proxy WAVs, split by recording, extract features
python -m ml.training.train --sweep             # train, evaluate on held-out recordings, print gate trade-offs
python -m ml.training.export_model              # model artifact + C headers + footprint + C-vs-Python check
python ml_node.py --demo --fast --no-mqtt       # dry run: prints the alert JSON
```

With the backend running (Mosquitto + `uvicorn app:app`), publish for real:

```
python ml_node.py --demo                        # real-time, alerts appear on the dashboard/API
python ml_node.py --demo --fast --node node_02
```

Audio-only variant (exercises the vibration-proxy path used with public audio clips): add `--mono` to `prepare_data --synthetic`.

Outputs: `ml/data/processed/` (features), `ml/models/` (`sentrymesh_rf.joblib`, `sentrymesh_model.h`, `footprint.txt`),
`ml/evaluation/` (`metrics.json`, `confusion_matrix.png`, `reliability.png`, `feature_importance.png`, `classification_report.txt`).

**Synthetic data only proves the pipeline runs. Its accuracy says nothing about real fences.** Every script prints a reminder.

## 2. Datasets to drop into `ml/data/raw/<class_name>/`

Folder names must be exactly: `normal_noise`, `walk_run`, `vehicle`, `digging`, `climbing_cutting`. WAV only.

| Class | Public sources (check the exact category names after download) | Gap |
|---|---|---|
| `normal_noise` | ESC-50: wind, rain, insects, crickets, chirping_birds, thunderstorm, sea_waves. Freesound: night ambient, rustling grass | Good coverage |
| `walk_run` | ESC-50: footsteps. Freesound: footsteps on gravel / grass / soil, running | Few outdoor ground recordings |
| `vehicle` | ESC-50: engine, train. UrbanSound8K: engine_idling. Freesound: car or truck passing | OK for audio, not for ground vibration |
| `digging` | None in ESC-50 or UrbanSound8K. Freesound: shovel digging soil, digging gravel. Weak proxies only: jackhammer | **Record your own** |
| `climbing_cutting` | ESC-50: hand_saw, chainsaw (cutting proxies). Freesound: chain-link fence rattle or climb, bolt cutter, hacksaw on metal | **Record your own** |

ESC-50 is the Environmental Sound Classification dataset (40 clips per category).

Notes:
- ESC-50 clips are 5 s and 44.1 kHz; the loader resamples to 4 kHz and drops padded digital silence.
- For mixed public clips use `--normalize rms` so loudness differences do not become a shortcut: `python -m ml.data.prepare_data --normalize rms`. For real piezo recordings keep `--normalize none`.
- **Channel convention:** stereo WAV = channel 0 acoustic, channel 1 vibration (piezo). Mono WAV = acoustic only; a 5-300 Hz proxy is derived from the audio.
- Aim for at least 8 separate recordings per class. The split is by recording (one WAV file = one session), so many short clips from different sessions beat one long file. A class with a single file falls back to a block split inside it, with a warning.
- Record your own digging and climbing/cutting on the real fence with the real node. That data is what the project's results should rest on.

## 3. Signal and feature specification (as implemented)

| Stage | Value |
|---|---|
| Sampling rate | 4000 Hz |
| Window / hop | 1 s (4000 samples) / 0.5 s (2000 samples) |
| Filters | Causal 4th-order Butterworth band-pass as biquads: vibration 5-500 Hz, acoustic 100-1900 Hz, proxy 5-300 Hz |
| Vibration features (5) | RMS, zero-crossing rate, top-3 FFT peak frequencies in 5-500 Hz (4096-point Hann FFT, peaks at least 5 bins apart) |
| Acoustic features (14) | 13 MFCCs (20 mel filters 100-1900 Hz, 256-sample frames, hop 128, averaged over the window) + spectral centroid |
| Feature order | `vib_rms, vib_zcr, vib_peak1_hz, vib_peak2_hz, vib_peak3_hz, mfcc_0..mfcc_12, ac_spectral_centroid_hz` |

Filtering is causal and the streaming preprocessor keeps filter state, so live windows are bit-identical to batch windows (checked by `ml.selfcheck`).

## 4. Training, calibration and the gate

- Random Forest (default 40 trees, depth 12, min 3 samples per leaf, balanced class weights). Keep trees few: flash grows with them. Options: `--n-estimators --max-depth --min-samples-leaf`.
- Evaluation is on held-out recordings only. Printed: accuracy, macro-F1, confusion matrix, per-class report; saved to `ml/evaluation/`.
- **Calibration:** temperature scaling (`p^(1/T)`), T fitted on held-out training recordings. Reliability diagram and ECE before/after are reported. On synthetic data it barely changes ECE; judge it again on real data. `--no-calibrate` disables it.
- **Gate:** a window below `--threshold` (default 0.60) counts as `normal_noise`; an alert needs `--consecutive` (default 2) agreeing windows. `--sweep` prints macro-F1, share of intrusion windows flagged, and false-alarm onsets per hour for several settings.
  Defaults are a starting point. On synthetic data the false alarms were already zero, so lower thresholds just caught more intrusions; real data will not behave like that. Choose the setting from a sweep on real recordings, with the project's false-alarm target in mind.
- `--compare` also trains a small MLP (and XGBoost if installed).

## 5. Export and ESP32

`python -m ml.training.export_model` writes:

- `sentrymesh_rf.joblib`: Python artifact (model, scaler, temperature, threshold, consecutive windows). `ml_node.py` loads this.
- `sentrymesh_model.h`: **recommended C header** (built-in exporter). Takes the 19 RAW features. StandardScaler is folded into the thresholds, leaf probabilities are 8-bit, temperature and the gate are included. Verified by compiling it with gcc and comparing with Python on held-out windows (class agreement 100%, same alert onsets, confidence within about 0.02).
- `sentrymesh_model_emlearn.h` + `sentrymesh_model_meta.h`: emlearn export (float inputs, expects SCALED features, so apply the scaler arrays in the meta header). **emlearn forests use hard per-tree votes, so its confidences are vote fractions and differ from the Python soft probabilities (class agreement was about 99%, confidence differences up to about 0.2).** Prefer the built-in header when you need calibrated confidence.
- `footprint.txt`: estimates from the host gcc -Os. For the synthetic model: about 105 KB flash and under 0.1 KB stack for the built-in header. ESP32 numbers will differ; measure with your own build. Feature-extraction buffers (4096-point FFT plus two 4000-sample windows) are not included and are roughly 40-60 KB of RAM as float32.

Firmware use (built-in header):

```c
#include "sentrymesh_model.h"
float feats[SM_N_FEATURES];             // fill with the 19 features, same order and math as ml/features/extract.py
float proba[SM_N_CLASSES];
int cls = sm_predict(feats, proba);     // class index, calibrated probabilities in proba
static sm_gate_t gate;                  // call sm_gate_init(&gate) once
float conf; int onset;
int alert = sm_gate_update(&gate, cls, proba[cls], &conf, &onset);   // SM_NORMAL_CLASS when no alert
if (alert != SM_NORMAL_CLASS && onset) { /* publish SM_CLASS_NAMES[alert] with conf */ }
```

Porting the preprocessing and feature code to C is separate work: the filters are SOS biquads (print `ml.preprocessing.pipeline.SOS_VIB` / `SOS_AC`), and everything in `extract.py` uses plain loops and textbook formulas for that reason. Re-check the C features against Python on the same window before trusting the model on the device.

## 6. `ml_node.py` (MQTT)

```
python ml_node.py --demo [--fast] [--no-mqtt]
python ml_node.py --wav path/to/file_or_folder [--node node_02]
python ml_node.py --mic [--mic-device N]          # needs: pip install sounddevice
```

- Publishes to `sentrymesh/<node_id>/alert` with `node_id`, ISO `timestamp`, `class`, `confidence`, `verified`. Also sends online status (with Last Will) and heartbeats like `fake_node.py`, so the Phase 1 backend shows the node online.
- Alerts are sent only when the gate fires: once at onset, then every `--cooldown` seconds (default 5) while the same activity continues.
- `verified` is **false by default**: nothing confirms an alert until the cloud CCTV path exists. Use `--verified` only when a real confirmation is wired in.
- The class strings are checked against `schema.IntrusionClass` when `schema.py` is importable.
- The demo scenario is built from synthetic waveforms. Its default seed is 1 (seed 0 has a hard digging segment where the gate rightly stays silent); other seeds show other mistakes, which is a fair picture of the limits.

## 7. What has and has not been tested

Tested (Python 3.12, scikit-learn 1.9, in a Linux sandbox):
- Synthetic stereo and mono pipelines end to end; 16 kHz WAV loading and resampling; split with no recording shared between train and test (except the intended block split, which keeps a 2-window gap).
- Streaming equals batch preprocessing; gate behaviour; the C headers compiled with gcc and compared with Python.
- `ml_node.py` publishing to Mosquitto and the Phase 1 backend: all alerts accepted, none rejected, node shown online then offline.

Not tested: a real microphone (`--mic`), an ESP32 build, XGBoost, any real recordings or public dataset. Expect to adjust once real data arrives.

## 8. Limits to keep in mind

- At 4 kHz the audio loses everything above 2 kHz. Fine for this project's bands, but public clips will sound different from the originals.
- The vibration proxy from audio is not ground vibration. Models trained on audio-only data will not transfer to the piezo without retraining on real piezo recordings.
- Public datasets have no digging and no fence climbing. Until you record them, those two classes are the weakest link.
- Synthetic data made up the demo model. Retrain on real recordings before using any alert for anything but a pipeline demo.
- The 95% accuracy and under-two-false-alarms-per-week targets are the team's goals, not results.

## 9. Troubleshooting

- `No features found`: run `prepare_data` first. `No model`: run `train`, then `export_model`.
- `no .wav files in ...`: check the folder names and that the files end in `.wav`.
- `Too few test windows`: add more recordings for that class.
- A class never predicted: it had no training windows, see the warning printed by `train`.
- `ml_node` connects but the dashboard shows nothing: confirm Mosquitto and `uvicorn app:app` are running, and the node id matches.
