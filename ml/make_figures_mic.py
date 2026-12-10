"""Figures for the acoustic (Sensor 2, microphone) model only. All data here is real (ESC-50).

Writes to outputs/figures_mic/:
  1_dataset_overview.png       ESC-50 categories behind each class + training windows
  2_mic_signal_examples.png    waveform + spectrogram, one 1 s window per class
  3_unseen_per_class.png       accuracy on 101 unseen recordings, per class (ensemble model)
  4_confusion_unseen.png       confusion matrix on the 101 unseen recordings
  5_model_comparison.png       small RF vs robust vs ensemble, clean and laptop-mic-like audio
  6_mic_feature_importance.png which acoustic features matter most

Run after train.py and train_robust.py:  python make_figures_mic.py
"""
import joblib
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import soundfile as sf
from scipy.signal import resample_poly, spectrogram
from sklearn.metrics import confusion_matrix

from config import CLASSES, DATA_DIR, ESC50_MAP, FS, OUT_DIR, ROOT, WIN
from features import acoustic_features
from predict_audio import ENSEMBLE_SMALL_WEIGHT

LABELS = ["Normal/Noise", "Walk/Run", "Vehicle", "Climbing/Cutting"]
COLORS = ["#4c9a6a", "#2a7ab0", "#8a5cc2", "#d0454c"]
FIG = OUT_DIR / "figures_mic"
plt.rcParams.update({"font.size": 10, "axes.spines.top": False, "axes.spines.right": False})


def save(fig, name):
    fig.tight_layout(); fig.savefig(FIG / name, dpi=160); plt.close(fig); print("  wrote", name)


def windows(a):
    w = [a[s:s + WIN] for s in range(0, len(a) - WIN + 1, WIN // 2)]
    rms = np.array([np.sqrt(np.mean(v ** 2)) for v in w])
    return [v for v, r in zip(w, rms) if r >= max(1e-3, 0.1 * rms.max())]


def dataset_overview(d):
    from collections import Counter
    cats, y, clip = d["clip_cats"], d["y"], d["clip"]
    fig, axes = plt.subplots(1, 2, figsize=(11, 4.2))
    ax = axes[0]; left = np.zeros(4)
    for cat, n in sorted(Counter(cats).items(), key=lambda t: CLASSES.index(ESC50_MAP[t[0]])):
        k = CLASSES.index(ESC50_MAP[cat])
        ax.barh(k, n, left=left[k], color=COLORS[k], edgecolor="white", alpha=0.85)
        ax.text(left[k] + n / 2, k, cat.replace("chirping_birds", "birds").replace("thunderstorm", "thunder").replace("_", " "),
                ha="center", va="center", fontsize=6.5, color="white", rotation=90 if k == 0 else 0)
        left[k] += n
    ax.set_yticks(range(4), LABELS); ax.invert_yaxis()
    ax.set_xlabel("ESC-50 recordings (5 s each)"); ax.set_title("Sources of each class (ESC-50 categories)")
    ax = axes[1]
    b = ax.bar(LABELS, [int(np.sum(y == k)) for k in range(4)], color=COLORS); ax.bar_label(b)
    ax.set_ylabel("1 s windows (50% overlap)"); ax.set_title(f"Training windows: {len(y)} from {len(np.unique(clip))} recordings")
    ax.tick_params(axis="x", rotation=15)
    save(fig, "1_dataset_overview.png")


def signal_examples():
    picks = ["rain_1.wav", "footsteps_2.wav", "engine_1.wav", "hand_saw_1.wav"]
    fig, axes = plt.subplots(2, 4, figsize=(13, 5.5))
    t = np.arange(WIN) / FS
    for j, fname in enumerate(picks):
        a, sr = sf.read(ROOT / "demo_clips" / "all_unseen" / fname, dtype="float32")
        a = resample_poly(a, FS, sr)
        rms = [np.sqrt(np.mean(a[s:s + WIN] ** 2)) for s in range(0, len(a) - WIN + 1, WIN // 2)]
        s0 = int(np.argmax(rms)) * WIN // 2; w = a[s0:s0 + WIN]
        axes[0, j].plot(t, w, lw=0.5, color=COLORS[j])
        axes[0, j].set_title(f"{LABELS[j]}\n({fname[:-6].replace('_', ' ')})", fontsize=9)
        f, tt, S = spectrogram(w, FS, nperseg=256, noverlap=192)
        axes[1, j].pcolormesh(tt, f, 10 * np.log10(S + 1e-10), shading="auto", cmap="magma"); axes[1, j].set_ylim(0, 2000)
        axes[1, j].set_xlabel("time (s)")
    axes[0, 0].set_ylabel("amplitude"); axes[1, 0].set_ylabel("frequency (Hz)")
    fig.suptitle("Microphone: one 1 s window per class at 4 kHz (ESP32 sampling rate)")
    save(fig, "2_mic_signal_examples.png")


def unseen_eval():
    small = joblib.load(ROOT / "models" / "acoustic_holdout.joblib")["model"]
    robust = joblib.load(ROOT / "models" / "acoustic_robust.joblib")["model"]
    yt, yp = [], []
    for f in sorted((ROOT / "demo_clips" / "all_unseen").glob("*.wav")):
        a, sr = sf.read(f, dtype="float32")
        X = np.array([acoustic_features(w) for w in windows(resample_poly(a, FS, sr))])
        p = ENSEMBLE_SMALL_WEIGHT * small.predict_proba(X) + (1 - ENSEMBLE_SMALL_WEIGHT) * robust.predict_proba(X)
        yt.append(CLASSES.index(ESC50_MAP[f.stem.rsplit("_", 1)[0]])); yp.append(p.mean(0).argmax())
    yt, yp = np.array(yt), np.array(yp)
    # per class
    fig, ax = plt.subplots(figsize=(8, 4))
    tot = np.array([np.sum(yt == k) for k in range(4)]); ok = np.array([np.sum((yt == k) & (yp == k)) for k in range(4)])
    b = ax.bar(LABELS, 100 * ok / tot, color=COLORS); ax.bar_label(b, labels=[f"{o}/{t}" for o, t in zip(ok, tot)])
    overall = 100 * ok.sum() / tot.sum()
    ax.axhline(overall, ls="--", color="#333", lw=1); ax.text(3.45, overall + 2, f"overall {ok.sum()}/{tot.sum()} = {overall:.0f}%", ha="right")
    ax.set_ylim(0, 110); ax.set_ylabel("% recordings correct"); ax.set_title("Mic model on 101 recordings it never saw (ESC-50 fold 5)")
    save(fig, "3_unseen_per_class.png")
    # confusion
    cm = confusion_matrix(yt, yp, labels=range(4))
    fig, ax = plt.subplots(figsize=(5.8, 4.8))
    ax.imshow(cm / cm.sum(1, keepdims=True), cmap="Blues", vmin=0, vmax=1)
    for i in range(4):
        for j in range(4):
            ax.text(j, i, cm[i, j], ha="center", va="center", color="white" if cm[i, j] / cm[i].sum() > 0.5 else "black")
    ax.set_xticks(range(4), LABELS, rotation=30, ha="right"); ax.set_yticks(range(4), LABELS)
    ax.set_xlabel("Predicted"); ax.set_ylabel("True"); ax.set_title("Confusion matrix, 101 unseen recordings")
    save(fig, "4_confusion_unseen.png")


def model_comparison():
    names = ["Small RF\n(ESP32 size)", "Robust\n(boosting + aug.)", "Ensemble\n(demo default)"]
    clean = [80, 79, 83]      # predict_audio.py on demo_clips/all_unseen: 81, 80, 84 of 101
    degraded = [65, 77, 76]   # fold 5 passed through laptop-mic-like distortion (train_robust.py)
    fig, ax = plt.subplots(figsize=(8, 4))
    x = np.arange(3); w = 0.36
    b1 = ax.bar(x - w / 2, clean, w, label="clean recordings", color="#2a7ab0")
    b2 = ax.bar(x + w / 2, degraded, w, label="laptop-mic-like (bass cut, echo, noise)", color="#e0a030")
    ax.bar_label(b1, fmt="%d%%"); ax.bar_label(b2, fmt="%d%%")
    ax.set_xticks(x, names); ax.set_ylim(0, 100); ax.set_ylabel("% of 101 unseen recordings correct"); ax.legend(loc="lower right", fontsize=8)
    ax.set_title("Mic models compared (ESC-50 fold 5, never seen in training)")
    save(fig, "5_model_comparison.png")


def importance():
    b = joblib.load(ROOT / "models" / "acoustic_holdout.joblib")
    imp, names = b["model"].feature_importances_, b["features"]
    order = np.argsort(imp)[::-1][:12][::-1]
    fig, ax = plt.subplots(figsize=(7.5, 4.5))
    ax.barh([names[i] for i in order], imp[order], color="#e0a030")
    ax.set_xlabel("importance (small Random Forest)"); ax.set_title("Top 12 acoustic features")
    save(fig, "6_mic_feature_importance.png")


def main():
    FIG.mkdir(parents=True, exist_ok=True)
    dataset_overview(np.load(DATA_DIR / "features.npz"))
    signal_examples(); unseen_eval(); model_comparison(); importance()
    print(f"Figures in {FIG}")


if __name__ == "__main__":
    main()
