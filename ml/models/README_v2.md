# Acoustic Device Model v2 (`acoustic_device_v2.joblib`)

`acoustic_device_v2.joblib` (~118 MB even with `joblib` `compress=3`) exceeds GitHub's 100 MB file-size limit and the repo's 50 MB commit threshold, so it is gitignored and distributed as a GitHub Release asset instead of being committed to git.

## Download

From `ml/` (using the project venv):

```powershell
..\venv\Scripts\python.exe download_v2.py
```

This fetches `acoustic_device_v2.joblib` from the GitHub Release tag **`ml-v2`** of `inquisitive07/SentryMesh`:

- URL: `https://github.com/inquisitive07/SentryMesh/releases/download/ml-v2/acoustic_device_v2.joblib`
- Destination: `ml/models/acoustic_device_v2.joblib`

Or download manually from the `ml-v2` release page (`https://github.com/inquisitive07/SentryMesh/releases/tag/ml-v2`) and place the file in `ml/models/`.

## Fallback & Local Regeneration

- If `acoustic_device_v2.joblib` is absent or fails to load, `live_mic_bridge.py` and `predict_audio.py` print a `WARNING` and automatically fall back to `models/acoustic_device.joblib` (`v1`).
- You can also regenerate `models/acoustic_device_v2.joblib` locally from `ml/` via:

```powershell
..\venv\Scripts\python.exe train_augmented.py --cv-aug 2 --cv-esc-aug 1 --final-aug 4 --final-esc-aug 2
```
