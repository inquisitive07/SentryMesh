"""Train a more robust acoustic (Sensor 2) model for live demos, using only ESC-50 plus data augmentation.

Problem: the base model learned from clean ESC-50 recordings. Played through a phone/laptop speaker into a
laptop mic, sounds lose their bass, gain room echo and background noise, and the model falls back to
"Normal/Noise". Augmentation makes copies of every training recording that sound like that:
  - high-pass filter (small speakers and mics lose bass), sometimes a low-pass (muffled)
  - room reverb (short decaying echo)
  - background noise mixed in (white/pink noise, or a real ESC-50 rain/wind/insects clip)
  - random volume and occasional soft clipping (overdriven mic)
The model is gradient-boosted trees (HistGradientBoosting), which gave higher accuracy and sharper confidence than
the Random Forest on this data. It is for the laptop demo only; the ESP32 still uses the small Random Forest.

Fair test: trained on ESC-50 folds 1-4, tested on fold 5 (unseen recordings), both clean and "degraded"
(fold 5 passed through the same kind of distortion with a different random seed).

Needs the ESC-50 audio (data/ESC-50, downloaded by build_dataset.py).
Run:  python train_robust.py
"""
import csv

import joblib
import numpy as np
import soundfile as sf
from scipy.signal import butter, fftconvolve, resample_poly, sosfilt
from sklearn.ensemble import HistGradientBoostingClassifier, RandomForestClassifier
from sklearn.utils.class_weight import compute_sample_weight

from config import CLASSES, ESC50_DIR, ESC50_MAP, FS, HOP, OUT_DIR, ROOT, WIN
from features import AUD_NAMES, acoustic_features

N_AUG = 4
NOISE_CATS = ["rain", "wind", "insects", "crickets"]


def load_clips():
    rows = [r for r in csv.DictReader(open(ESC50_DIR / "meta" / "esc50.csv")) if r["category"] in ESC50_MAP]
    clips = []
    for r in rows:
        a, sr = sf.read(ESC50_DIR / "audio" / r["filename"], dtype="float32")
        clips.append(dict(audio=resample_poly(a, FS, sr).astype(np.float32), cat=r["category"],
                          y=CLASSES.index(ESC50_MAP[r["category"]]), fold=int(r["fold"])))
    return clips


def degrade(x, rng, noise_bank):
    x = x / (np.max(np.abs(x)) + 1e-9)
    hp = rng.uniform(100, 450)
    x = sosfilt(butter(2, hp, btype="high", fs=FS, output="sos"), x)
    if rng.random() < 0.4:
        x = sosfilt(butter(2, rng.uniform(1100, 1900), btype="low", fs=FS, output="sos"), x)
    if rng.random() < 0.6:  # room reverb
        n = int(rng.uniform(0.05, 0.35) * FS)
        ir = rng.standard_normal(n) * np.exp(-np.arange(n) / (rng.uniform(0.02, 0.1) * FS))
        ir[0] = 1.0
        wet = fftconvolve(x, ir)[: len(x)]
        mix = rng.uniform(0.1, 0.5)
        x = (1 - mix) * x + mix * wet / (np.std(wet) + 1e-9) * np.std(x)
    sig = np.sqrt(np.mean(x ** 2)) + 1e-9
    snr = rng.uniform(3, 25)
    if rng.random() < 0.5 and noise_bank:
        nz = noise_bank[rng.integers(len(noise_bank))]
        start = rng.integers(0, max(1, len(nz) - len(x)))
        nz = np.resize(nz[start:start + len(x)], len(x))
    else:
        nz = rng.standard_normal(len(x))
        if rng.random() < 0.5:  # pink-ish
            nz = sosfilt(butter(1, 300, btype="low", fs=FS, output="sos"), nz)
    x = x + nz / (np.sqrt(np.mean(nz ** 2)) + 1e-9) * sig / (10 ** (snr / 20))
    x = x * 10 ** rng.uniform(-1.5, 0)
    if rng.random() < 0.2:
        x = np.tanh(x * rng.uniform(2, 6)) / rng.uniform(2, 6)
    return x.astype(np.float32)


def windows(x):
    w = [x[s:s + WIN] for s in range(0, len(x) - WIN + 1, HOP)]
    rms = np.array([np.sqrt(np.mean(v ** 2)) for v in w])
    return [v for v, r in zip(w, rms) if r >= max(1e-4, 0.1 * rms.max())]


def featurise(clips, rng=None, noise_bank=None, n_aug=0, keep_clean=True):
    X, y, cid = [], [], []
    for i, c in enumerate(clips):
        versions = ([c["audio"]] if keep_clean else []) + [degrade(c["audio"], rng, noise_bank) for _ in range(n_aug)]
        for v in versions:
            for w in windows(v):
                X.append(acoustic_features(w)); y.append(c["y"]); cid.append(i)
    return np.array(X), np.array(y), np.array(cid)


def clip_scores(model, X, y, cid):
    P = model.predict_proba(X)
    right, conf = [], []
    for c in np.unique(cid):
        m = cid == c
        p = P[m].mean(0)
        right.append(p.argmax() == y[m][0]); conf.append(p.max())
    right, conf = np.array(right), np.array(conf)
    return right.mean(), conf[right].mean() if right.any() else 0.0


def main():
    print("Loading ESC-50 ...")
    clips = load_clips()
    train = [c for c in clips if c["fold"] != 5]
    test = [c for c in clips if c["fold"] == 5]
    noise_bank = [c["audio"] for c in train if c["cat"] in NOISE_CATS]

    print(f"Featurising {len(train)} training recordings + {N_AUG} degraded copies each ...")
    Xb, yb, _ = featurise(train)                                       # clean only (baseline)
    Xr, yr, _ = featurise(train, np.random.default_rng(1), noise_bank, n_aug=N_AUG)
    Xc, yc, cc = featurise(test)                                       # unseen, clean
    Xd, yd, cd = featurise(test, np.random.default_rng(99), noise_bank, n_aug=1, keep_clean=False)  # unseen, degraded

    base = RandomForestClassifier(n_estimators=25, max_depth=10, min_samples_leaf=2,
                                  class_weight="balanced_subsample", random_state=42, n_jobs=-1).fit(Xb, yb)
    robust = HistGradientBoostingClassifier(max_iter=400, learning_rate=0.06, max_leaf_nodes=31,
                                            l2_regularization=1.0, random_state=0)
    robust.fit(Xr, yr, sample_weight=compute_sample_weight("balanced", yr))

    lines = ["Unseen ESC-50 fold 5 (101 recordings). Accuracy per recording | mean confidence when correct"]
    for name, m in (("Original small model", base), ("Robust model (boosting + aug)", robust)):
        a1, c1 = clip_scores(m, Xc, yc, cc)
        a2, c2 = clip_scores(m, Xd, yd, cd)
        lines.append(f"  {name:26s} clean: {a1:.0%} | {c1:.0%}    degraded (laptop-mic-like): {a2:.0%} | {c2:.0%}")
    print("\n".join(lines))
    (OUT_DIR / "robust_report.txt").write_text("\n".join(lines) + "\n")
    joblib.dump(dict(model=robust, classes=CLASSES, features=AUD_NAMES, test_fold=5),
                ROOT / "models" / "acoustic_robust.joblib", compress=3)
    print("Saved models/acoustic_robust.joblib (predict_audio.py uses it automatically)")


if __name__ == "__main__":
    main()
