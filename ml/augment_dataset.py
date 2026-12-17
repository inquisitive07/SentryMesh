"""Dataset augmentation for SentryMesh real device recordings (ml/real/) + ESC-50 clips (ml/demo_clips/).

Given ~56 real takes (~3,304 one-second windows), generates augmented copies via:
  1. Circular time-shift jitter within the window
  2. Speed / pitch perturbation (+-10% linear resampling)
  3. Within-class convex waveform mixup (same class, same training split only)
  4. Random 1st-order EQ / spectral tilt (mimicking speaker & mic distance variation)
  5. Additive training-round background noise mixing (3-18 dB SNR)
  6. Gain jitter + occasional soft tanh ADC clipping
Plus degraded & noise-mixed ESC-50 clips from ml/demo_clips/ (high-pass filtered + background mixed).

All cross-validation splits MUST use build_fold_training_data(), which restricts both
same-class mixup and background noise pools strictly to the training split (zero leakage).

Run standalone to export the full augmented dataset to ml/data/augmented_real_dataset.npz:
    python augment_dataset.py --n-aug 4 --n-esc-aug 2
"""
import argparse
import json
from pathlib import Path

import numpy as np
from scipy.io import wavfile
from scipy.signal import butter, resample_poly, sosfilt

from config import ESC50_MAP, FS, HOP, ROOT, WIN
from features_v2 import extract_both
import real_eval as R

TO_R = {v: k for k, v in R.TO_ESC.items()}
DATA_DIR = ROOT / "data"


def load_real_with_activity():
    """Load ml/real/ windows (same protocol as real_eval.load) plus per-window active flag (>=1.5x lead-in p20)."""
    rows, data_hash = R.load()
    lead_base = {}
    for r in R.ROUNDS:
        for f in sorted((R.REAL / r).glob("*.wav")):
            _, x = wavfile.read(f)
            lead = (x[: R.QUIET_S * FS, 0] - x[: R.QUIET_S * FS, 0].mean()) / 2048.0
            ws = [lead[s: s + WIN] for s in range(0, len(lead) - WIN + 1, HOP)]
            lead_base[f"{r}/{f.stem}"] = float(np.percentile([np.sqrt(np.mean(w ** 2)) for w in ws], 20))
    for row in rows:
        rms = float(np.sqrt(np.mean(row["mic"] ** 2)))
        row["active"] = rms >= 1.5 * lead_base[row["take"]]
    return rows, data_hash


def load_esc_demo_clips():
    """Load unique ESC-50 clips from ml/demo_clips/ (no soundfile dependency)."""
    out, seen = [], set()
    for f in sorted((ROOT / "demo_clips").rglob("*.wav")):
        if f.name in seen:
            continue
        seen.add(f.name)
        cat = f.stem.rsplit("_", 1)[0]
        if cat not in ESC50_MAP:
            continue
        sr, x = wavfile.read(f)
        if x.ndim > 1:
            x = x.mean(1)
        x = x.astype(np.float32)
        if np.max(np.abs(x)) > 2.0:
            x = x / 32768.0
        if sr != FS:
            x = resample_poly(x, FS, sr).astype(np.float32)
        wins = [x[s: s + WIN] for s in range(0, len(x) - WIN + 1, HOP)]
        rms = np.array([np.sqrt(np.mean(w ** 2)) for w in wins])
        cls_idx = R.RCLS.index(TO_R[ESC50_MAP[cat]])
        for w, q in zip(wins, rms):
            if q >= max(1e-4, 0.1 * rms.max()):
                out.append((cls_idx, w.astype(np.float32)))
    return out


def augment_waveform(x, same_cls_pool, noise_pool, rng, return_sources=False):
    """Create one realistic augmented 1 s waveform using only training-split pools."""
    w = np.roll(x, int(rng.integers(-1000, 1000)))
    spd = float(rng.uniform(0.90, 1.10))
    L = int(round(len(w) * spd))
    xp = np.interp(np.linspace(0, len(w) - 1, L), np.arange(len(w)), w)
    if L >= len(w):
        start = int(rng.integers(0, L - len(w) + 1))
        w = xp[start: start + len(w)]
    else:
        w = np.pad(xp, (0, len(w) - L), mode="wrap")

    mixup_idx = None
    if rng.random() < 0.40 and same_cls_pool:
        pool_pos = int(rng.integers(len(same_cls_pool)))
        item = same_cls_pool[pool_pos]
        other, mixup_idx = (item[0], item[1]) if isinstance(item, tuple) else (item, pool_pos)
        other = np.roll(other, int(rng.integers(-1000, 1000)))
        lam = float(rng.uniform(0.55, 0.90))
        sw = float(np.sqrt(np.mean(w ** 2))) + 1e-9
        so = float(np.sqrt(np.mean(other ** 2))) + 1e-9
        w = lam * (w / sw) + (1.0 - lam) * (other / so)

    if rng.random() < 0.50:
        alpha = float(rng.uniform(-0.6, 0.6))
        w = np.append(w[0], w[1:] - alpha * w[:-1])

    noise_idx = None
    if rng.random() < 0.55 and noise_pool:
        pool_pos = int(rng.integers(len(noise_pool)))
        item = noise_pool[pool_pos]
        nz, noise_idx = (item[0], item[1]) if isinstance(item, tuple) else (item, pool_pos)
        snr = float(rng.uniform(3.0, 18.0))
        sw = float(np.sqrt(np.mean(w ** 2))) + 1e-9
        sn = float(np.sqrt(np.mean(nz ** 2))) + 1e-9
        w = w + nz * (sw / sn) * (10.0 ** (-snr / 20.0))

    w = w * (10.0 ** (float(rng.uniform(-4.0, 4.0)) / 20.0))
    if rng.random() < 0.15:
        drive = float(rng.uniform(2.0, 5.0))
        w = np.tanh(w * drive) / drive
    out = np.clip(w, -1.0, 1.0).astype(np.float32)
    return (out, mixup_idx, noise_idx) if return_sources else out


def degrade_esc_window(w, noise_pool, rng, return_sources=False):
    """Shape an ESC-50 window to match ESP32 speaker+mic playback and training-round noise."""
    s = w - np.mean(w)
    hp = float(rng.uniform(120.0, 400.0))
    s = sosfilt(butter(2, hp, btype="high", fs=FS, output="sos"), s)
    if rng.random() < 0.35:
        lp = float(rng.uniform(1100.0, 1850.0))
        s = sosfilt(butter(2, lp, btype="low", fs=FS, output="sos"), s)
    noise_idx = None
    if noise_pool:
        pool_pos = int(rng.integers(len(noise_pool)))
        item = noise_pool[pool_pos]
        nz, noise_idx = (item[0], item[1]) if isinstance(item, tuple) else (item, pool_pos)
        snr = float(rng.uniform(3.0, 15.0))
        ss = float(np.sqrt(np.mean(s ** 2))) + 1e-9
        sn = float(np.sqrt(np.mean(nz ** 2))) + 1e-9
        s = s / ss * (10.0 ** (snr / 20.0)) + nz / sn
    out = np.clip(s.astype(np.float32), -1.0, 1.0)
    return (out, noise_idx) if return_sources else out


def build_fold_training_data(rows, y, tr_idx, M_real, X_real, esc_clips, rng,
                             n_aug=3, n_esc_aug=1, real_weight=2.0, esc_weight=0.5,
                             return_meta=False):
    """Build (M_tr, X_tr, y_tr, w_tr, stats[, meta]) strictly from training indices (zero leakage)."""
    tr_idx = np.asarray(tr_idx)
    noise_pool = [(rows[i]["mic"], int(i)) for i in tr_idx if y[i] == 0]
    cls_pools = {c: [(rows[i]["mic"], int(i)) for i in tr_idx if y[i] == c] for c in range(len(R.RCLS))}

    meta = [
        dict(kind="real", source_idx=int(i), source_take=rows[i].get("take"),
             source_round=rows[i].get("round"), mixup_take=None, noise_take=None)
        for i in tr_idx
    ]
    aug_M, aug_X, aug_y, aug_w = [], [], [], []
    n_real_aug = 0
    for i in tr_idx:
        for _ in range(n_aug):
            w_aug, mix_i, nz_i = augment_waveform(
                rows[i]["mic"], cls_pools[int(y[i])], noise_pool, rng, return_sources=True
            )
            m, f = extract_both(w_aug)
            aug_M.append(m); aug_X.append(f); aug_y.append(int(y[i])); aug_w.append(1.0)
            meta.append(dict(
                kind="real_aug",
                source_idx=int(i),
                source_take=rows[i].get("take"),
                source_round=rows[i].get("round"),
                mixup_take=None if mix_i is None else rows[mix_i].get("take"),
                noise_take=None if nz_i is None else rows[nz_i].get("take"),
            ))
            n_real_aug += 1

    n_esc_total = 0
    if esc_clips and n_esc_aug > 0:
        for _ in range(n_esc_aug):
            for c_idx, dw in esc_clips:
                w_esc, nz_i = degrade_esc_window(dw, noise_pool, rng, return_sources=True)
                m, f = extract_both(w_esc)
                aug_M.append(m); aug_X.append(f); aug_y.append(int(c_idx)); aug_w.append(esc_weight)
                meta.append(dict(
                    kind="esc_aug",
                    source_idx=-1,
                    source_take="esc50",
                    source_round="esc50",
                    mixup_take=None,
                    noise_take=None if nz_i is None else rows[nz_i].get("take"),
                ))
                n_esc_total += 1

    M_tr = np.concatenate([M_real[tr_idx], np.array(aug_M, dtype=np.float32)], axis=0)
    X_tr = np.concatenate([X_real[tr_idx], np.array(aug_X, dtype=np.float32)], axis=0)
    y_tr = np.concatenate([y[tr_idx], np.array(aug_y, dtype=np.int64)], axis=0)
    w_tr = np.concatenate([np.full(len(tr_idx), real_weight, dtype=np.float32),
                           np.array(aug_w, dtype=np.float32)], axis=0)
    stats = dict(real=len(tr_idx), real_aug=n_real_aug, esc_aug=n_esc_total, total=len(y_tr))
    if return_meta:
        return M_tr, X_tr, y_tr, w_tr, stats, meta
    return M_tr, X_tr, y_tr, w_tr, stats


def export_augmented_dataset(n_aug=4, n_esc_aug=2, seed=42):
    """Extract and save the full augmented dataset (features + log-mel + metadata) to ml/data/."""
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    rows, data_hash = load_real_with_activity()
    y = np.array([R.RCLS.index(r["cls"]) for r in rows], dtype=np.int64)
    esc_clips = load_esc_demo_clips()
    M_real, X_real = zip(*[extract_both(r["mic"]) for r in rows])
    M_real = np.array(M_real, dtype=np.float32)
    X_real = np.array(X_real, dtype=np.float32)

    rng = np.random.default_rng(seed)
    M_all, X_all, y_all, w_all, stats = build_fold_training_data(
        rows, y, np.arange(len(rows)), M_real, X_real, esc_clips, rng, n_aug=n_aug, n_esc_aug=n_esc_aug
    )
    out_npz = DATA_DIR / "augmented_real_dataset.npz"
    np.savez_compressed(out_npz, M=M_all, X=X_all, y=y_all, w=w_all, classes=np.array(R.RCLS))
    summary = dict(
        data_hash=data_hash,
        n_real_takes=len(set(r["take"] for r in rows)),
        n_real_windows=stats["real"],
        n_real_augmented_windows=stats["real_aug"],
        n_esc_augmented_windows=stats["esc_aug"],
        total_windows=stats["total"],
        feature_dim=int(X_all.shape[1]),
        logmel_shape=list(M_all.shape[1:]),
        class_counts={R.RCLS[k]: int((y_all == k).sum()) for k in range(len(R.RCLS))},
        output_file=str(out_npz.relative_to(ROOT)),
    )
    (DATA_DIR / "augmented_real_summary.json").write_text(json.dumps(summary, indent=2))
    print(json.dumps(summary, indent=2))
    return summary


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--n-aug", type=int, default=4)
    ap.add_argument("--n-esc-aug", type=int, default=2)
    ap.add_argument("--seed", type=int, default=42)
    args = ap.parse_args()
    export_augmented_dataset(n_aug=args.n_aug, n_esc_aug=args.n_esc_aug, seed=args.seed)
