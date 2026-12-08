"""Presentation figures for SentryMesh Phase-1. Run after train.py.

Writes to outputs/figures/:
  1_dataset_overview.png      what data each class is built from
  2_signal_examples.png       mic waveform + spectrogram + simulated piezo for one example per class
  3_ablation.png              accuracy / macro F1: piezo only, mic only, fused
  4_per_class_f1.png          F1 per class for each model
  5_false_alarms.png          false-alarm and detection rates after the alert gate
  6_feature_importance.png    which features the fused model relies on most
  7_unseen_recordings.png     sound-only model on 101 unseen recordings, per class
  8_confusion_fused.png       confusion matrix of the fused model

Run:  python make_figures.py
"""
import json
import shutil
from collections import Counter

import joblib
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from scipy.signal import resample_poly, spectrogram

from config import CLASSES, DATA_DIR, ESC50_MAP, FS, OUT_DIR, ROOT, WIN
from features import AUD_NAMES, VIB_NAMES, acoustic_features
from simulate_vibration import simulate

LABELS = ["Normal/Noise", "Walk/Run", "Vehicle", "Climbing/Cutting"]
COLORS = ["#4c9a6a", "#2a7ab0", "#8a5cc2", "#d0454c"]
MODEL_COLORS = {"S1 vibration (simulated)": "#9aa5b1", "S2 acoustic (ESC-50)": "#e0a030", "S1+S2 fused": "#2a7ab0"}
FIG = OUT_DIR / "figures"
plt.rcParams.update({"font.size": 10, "axes.spines.top": False, "axes.spines.right": False})


def save(fig, name):
    fig.tight_layout()
    fig.savefig(FIG / name, dpi=160)
    plt.close(fig)
    print("  wrote", name)


def dataset_overview(d):
    cats, clip, y = d["clip_cats"], d["clip"], d["y"]
    fig, axes = plt.subplots(1, 2, figsize=(11, 4.2))
    # left: ESC-50 categories feeding each class (recordings)
    ax = axes[0]
    left = np.zeros(4)
    per_cat = Counter(cats)
    for cat, n in sorted(per_cat.items(), key=lambda t: CLASSES.index(ESC50_MAP[t[0]])):
        k = CLASSES.index(ESC50_MAP[cat])
        ax.barh(k, n, left=left[k], color=COLORS[k], edgecolor="white", alpha=0.85)
        ax.text(left[k] + n / 2, k, cat.replace("chirping_birds", "birds").replace("thunderstorm", "thunder").replace("_", " "), ha="center", va="center", fontsize=6.5, color="white", rotation=90 if k == 0 else 0)
        left[k] += n
    ax.set_yticks(range(4), LABELS); ax.invert_yaxis()
    ax.set_xlabel("ESC-50 recordings (5 s each)"); ax.set_title("Sources of each class (ESC-50 categories)")
    # right: 1 s windows per class
    ax = axes[1]
    counts = [int(np.sum(y == k)) for k in range(4)]
    bars = ax.bar(LABELS, counts, color=COLORS)
    ax.bar_label(bars)
    ax.set_ylabel("1 s windows (50% overlap)"); ax.set_title(f"Training windows: {len(y)} from {len(np.unique(clip))} recordings")
    ax.tick_params(axis="x", rotation=15)
    save(fig, "1_dataset_overview.png")


def signal_examples():
    picks = {"normal_noise": "rain_1.wav", "walk_run": "footsteps_2.wav", "vehicle": "engine_1.wav", "climbing_cutting": "hand_saw_1.wav"}
    import soundfile as sf
    rng = np.random.default_rng(11)
    fig, axes = plt.subplots(3, 4, figsize=(13, 7.5))
    t = np.arange(WIN) / FS
    for j, (cls, fname) in enumerate(picks.items()):
        a, sr = sf.read(ROOT / "demo_clips" / "all_unseen" / fname, dtype="float32")
        a = resample_poly(a, FS, sr)
        rms = [np.sqrt(np.mean(a[s:s + WIN] ** 2)) for s in range(0, len(a) - WIN + 1, WIN // 2)]
        s0 = int(np.argmax(rms)) * WIN // 2
        w = a[s0:s0 + WIN]
        axes[0, j].plot(t, w, lw=0.5, color=COLORS[j]); axes[0, j].set_title(f"{LABELS[j]}\nmic: {fname[:-6].replace('_', ' ')} (ESC-50)", fontsize=9)
        f, tt, S = spectrogram(w, FS, nperseg=256, noverlap=192)
        axes[1, j].pcolormesh(tt, f, 10 * np.log10(S + 1e-10), shading="auto", cmap="magma")
        axes[1, j].set_ylim(0, 2000)
        v = simulate(cls, rng)
        axes[2, j].plot(t, v, lw=0.5, color="#555"); axes[2, j].set_title("piezo (simulated)", fontsize=9)
    axes[0, 0].set_ylabel("Mic amplitude"); axes[1, 0].set_ylabel("Mic spectrogram\nfrequency (Hz)"); axes[2, 0].set_ylabel("Piezo amplitude")
    for ax in axes[2]:
        ax.set_xlabel("time (s)")
    fig.suptitle("One 1 s window per class, as the ESP32 would see it (4 kHz)", y=1.0)
    save(fig, "2_signal_examples.png")


def per_class_and_alarms(m):
    res = m["results"]
    names = list(res)
    # per-class F1
    fig, ax = plt.subplots(figsize=(9, 4))
    x = np.arange(4); w = 0.26
    for i, n in enumerate(names):
        vals = [res[n]["per_class_f1"][c] for c in CLASSES]
        b = ax.bar(x + (i - 1) * w, vals, w, label=n, color=MODEL_COLORS[n])
        ax.bar_label(b, fmt="%.2f", fontsize=7, padding=2)
    ax.set_xticks(x, LABELS); ax.set_ylim(0, 1.1); ax.set_ylabel("F1 score"); ax.legend(fontsize=8, loc="upper left")
    ax.set_title("F1 per class (5-fold CV, split by recording)")
    save(fig, "4_per_class_f1.png")
    # false alarms / detection
    fig, axes = plt.subplots(1, 2, figsize=(10, 3.8))
    fa = [100 * res[n]["false_alarm_rate_per_noise_clip"] for n in names]
    det = [100 * res[n]["detection_rate_per_threat_clip"] for n in names]
    short = ["S1 piezo\n(simulated)", "S2 mic\n(ESC-50)", "S1+S2\nfused"]
    b = axes[0].bar(short, fa, color=[MODEL_COLORS[n] for n in names]); axes[0].bar_label(b, fmt="%.1f%%")
    axes[0].set_title("False alarms\n(% of noise recordings that raised an alert)"); axes[0].set_ylabel("%")
    b = axes[1].bar(short, det, color=[MODEL_COLORS[n] for n in names]); axes[1].bar_label(b, fmt="%.1f%%")
    axes[1].set_title("Detection\n(% of threat recordings that raised an alert)"); axes[1].set_ylim(0, 105)
    fig.suptitle(f"After the alert gate: {m['gate']['consecutive_windows']} consecutive windows, confidence ≥ {m['gate']['conf_threshold']}", fontsize=10)
    save(fig, "5_false_alarms.png")


def feature_importance():
    b = joblib.load(ROOT / "models" / "fused_final.joblib")
    imp = b["model"].feature_importances_
    names = b["features"]
    order = np.argsort(imp)[::-1][:15][::-1]
    fig, ax = plt.subplots(figsize=(8, 5))
    cols = ["#9aa5b1" if names[i] in VIB_NAMES else "#e0a030" for i in order]
    ax.barh([names[i] for i in order], imp[order], color=cols)
    ax.set_xlabel("importance in the fused Random Forest")
    ax.set_title("Top 15 features (grey = piezo, orange = mic)")
    vib_share = imp[[names.index(n) for n in VIB_NAMES]].sum()
    ax.text(0.98, 0.04, f"piezo features: {vib_share:.0%} of importance\nmic features: {1 - vib_share:.0%}",
            transform=ax.transAxes, ha="right", fontsize=9)
    save(fig, "6_feature_importance.png")


def unseen_recordings():
    import soundfile as sf
    b = joblib.load(ROOT / "models" / "acoustic_holdout.joblib")
    folder = ROOT / "demo_clips" / "all_unseen"
    right, total = np.zeros(4), np.zeros(4)
    for f in sorted(folder.glob("*.wav")):
        truth = CLASSES.index(ESC50_MAP[f.stem.rsplit("_", 1)[0]])
        a, sr = sf.read(f, dtype="float32")
        a = resample_poly(a, FS, sr)
        wins = [a[s:s + WIN] for s in range(0, len(a) - WIN + 1, WIN // 2)]
        rms = np.array([np.sqrt(np.mean(w ** 2)) for w in wins])
        keep = [w for w, r in zip(wins, rms) if r >= max(1e-3, 0.1 * rms.max())]
        p = b["model"].predict_proba(np.array([acoustic_features(w) for w in keep])).mean(0)
        total[truth] += 1; right[truth] += p.argmax() == truth
    fig, ax = plt.subplots(figsize=(8, 4))
    acc = 100 * right / total
    bars = ax.bar(LABELS, acc, color=COLORS)
    ax.bar_label(bars, labels=[f"{int(r)}/{int(t)}" for r, t in zip(right, total)])
    ax.axhline(100 * right.sum() / total.sum(), ls="--", color="#333", lw=1)
    ax.text(3.45, 100 * right.sum() / total.sum() + 2, f"overall {int(right.sum())}/{int(total.sum())} = {100 * right.sum() / total.sum():.0f}%", ha="right")
    ax.set_ylim(0, 110); ax.set_ylabel("% recordings correct")
    ax.set_title("Mic-only model on 101 recordings it never saw (ESC-50 fold 5)")
    save(fig, "7_unseen_recordings.png")


def main():
    FIG.mkdir(parents=True, exist_ok=True)
    d = np.load(DATA_DIR / "features.npz")
    m = json.load(open(OUT_DIR / "metrics.json"))
    dataset_overview(d)
    signal_examples()
    shutil.copy(OUT_DIR / "ablation.png", FIG / "3_ablation.png"); print("  wrote 3_ablation.png")
    per_class_and_alarms(m)
    feature_importance()
    unseen_recordings()
    shutil.copy(OUT_DIR / "confusion_S1_S2.png", FIG / "8_confusion_fused.png"); print("  wrote 8_confusion_fused.png")
    print(f"Figures in {FIG}")


if __name__ == "__main__":
    main()
