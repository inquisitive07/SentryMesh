"""Build the feature dataset.

Acoustic channel: REAL public recordings from ESC-50 (Piczak, 2015; CC BY-NC 3.0),
                  mapped to SentryMesh classes in config.ESC50_MAP and resampled to 4 kHz.
Vibration channel: SIMULATED (see simulate_vibration.py) until our own piezo recordings exist.

Each 5 s clip -> 1 s windows with 50% overlap; near-silent windows are dropped.
Output: data/features.npz with X_vib, X_aud, y, clip_id, fold, window index.

Run:  python build_dataset.py
"""
import csv
import subprocess
import sys

import numpy as np
import soundfile as sf
from scipy.signal import resample_poly

from config import CLASSES, DATA_DIR, ESC50_DIR, ESC50_MAP, ESC50_URL, FS, HOP, WIN
from features import acoustic_features, vibration_features
from simulate_vibration import simulate


def ensure_esc50():
    if (ESC50_DIR / "meta" / "esc50.csv").exists():
        return
    DATA_DIR.mkdir(exist_ok=True)
    print(f"Downloading ESC-50 (~600 MB) into {ESC50_DIR} ...")
    subprocess.run(["git", "clone", "--depth", "1", ESC50_URL, str(ESC50_DIR)], check=True)


def main():
    ensure_esc50()
    rows = [r for r in csv.DictReader(open(ESC50_DIR / "meta" / "esc50.csv")) if r["category"] in ESC50_MAP]
    rng = np.random.default_rng(7)
    Xv, Xa, y, clip, fold, widx = [], [], [], [], [], []
    for i, r in enumerate(rows):
        audio, sr = sf.read(ESC50_DIR / "audio" / r["filename"], dtype="float32")
        if audio.ndim > 1:
            audio = audio.mean(1)
        audio = resample_poly(audio, FS, sr).astype(np.float32)
        wins = [audio[s:s + WIN] for s in range(0, len(audio) - WIN + 1, HOP)]
        rms = np.array([np.sqrt(np.mean(w ** 2)) for w in wins])
        cls = ESC50_MAP[r["category"]]
        for j, w in enumerate(wins):
            if rms[j] < max(1e-3, 0.1 * rms.max()):  # ESC-50 clips are padded with silence
                continue
            Xa.append(acoustic_features(w))
            Xv.append(vibration_features(simulate(cls, rng)))
            y.append(CLASSES.index(cls)); clip.append(i); fold.append(int(r["fold"])); widx.append(j)
        if (i + 1) % 100 == 0:
            print(f"  {i + 1}/{len(rows)} clips")
    out = DATA_DIR / "features.npz"
    np.savez_compressed(out, X_vib=np.array(Xv), X_aud=np.array(Xa), y=np.array(y),
                        clip=np.array(clip), fold=np.array(fold), widx=np.array(widx),
                        clip_names=np.array([r["filename"] for r in rows]),
                        clip_cats=np.array([r["category"] for r in rows]))
    y = np.array(y)
    print(f"Saved {out}: {len(y)} windows from {len(rows)} clips")
    for k, c in enumerate(CLASSES):
        print(f"  {c:18s} {np.sum(y == k):5d} windows")


if __name__ == "__main__":
    sys.exit(main())
