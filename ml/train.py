"""Train and evaluate the Sensor 1 + Sensor 2 classifier, with the ablation from the methodology:
S1 only (vibration), S2 only (acoustic), S1+S2 (feature-level fusion).

Evaluation: 5-fold cross-validation using ESC-50's predefined folds, so windows from the same
recording never appear in both train and test (the methodology's "split by session" rule).

Outputs (outputs/):  metrics.json, ablation.png, confusion_<model>.png, report.txt
Models   (models/):  fused_final.joblib (all data, for export), fused_holdout.joblib (folds 1-4, for replay)

Run:  python train.py
"""
import json

import joblib
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from sklearn.ensemble import RandomForestClassifier
from sklearn.metrics import accuracy_score, classification_report, confusion_matrix, f1_score

from config import CLASSES, CONF_THRESHOLD, CONSECUTIVE, DATA_DIR, OUT_DIR, RF_PARAMS, ROOT
from features import AUD_NAMES, VIB_NAMES

LABELS = ["Normal/Noise", "Walk/Run", "Vehicle", "Climbing/Cutting"]
NOISE = CLASSES.index("normal_noise")


def gate(pred, conf):
    """README 3.5 false-alarm gate: alert only after CONSECUTIVE windows of the same
    non-noise class, each with confidence >= CONF_THRESHOLD. Returns the alerted class or None."""
    run, last = 0, None
    for p, c in zip(pred, conf):
        if p != NOISE and c >= CONF_THRESHOLD:
            run = run + 1 if p == last else 1
            last = p
            if run >= CONSECUTIVE:
                return p
        else:
            run, last = 0, None
    return None


def clip_level(y, pred, conf, clip):
    """Per recording: false alarm = noise clip that raised an alert; detection = threat clip alerted."""
    fa = det = n_noise = n_threat = 0
    for c in np.unique(clip):
        m = clip == c
        alert = gate(pred[m], conf[m])
        if y[m][0] == NOISE:
            n_noise += 1; fa += alert is not None
        else:
            n_threat += 1; det += alert is not None
    return fa / n_noise, det / n_threat


def main():
    d = np.load(DATA_DIR / "features.npz")
    Xv, Xa, y, fold, clip = d["X_vib"], d["X_aud"], d["y"], d["fold"], d["clip"]
    sets = {"S1 vibration (simulated)": Xv, "S2 acoustic (ESC-50)": Xa, "S1+S2 fused": np.hstack([Xv, Xa])}
    OUT_DIR.mkdir(exist_ok=True); (ROOT / "models").mkdir(exist_ok=True)

    results, report_txt = {}, []
    for name, X in sets.items():
        pred = np.zeros_like(y); conf = np.zeros(len(y))
        accs, f1s = [], []
        for f in np.unique(fold):
            tr, te = fold != f, fold == f
            m = RandomForestClassifier(**RF_PARAMS).fit(X[tr], y[tr])
            proba = m.predict_proba(X[te])
            pred[te] = proba.argmax(1); conf[te] = proba.max(1)
            accs.append(accuracy_score(y[te], pred[te])); f1s.append(f1_score(y[te], pred[te], average="macro"))
        fa, det = clip_level(y, pred, conf, clip)
        results[name] = dict(accuracy_mean=float(np.mean(accs)), accuracy_std=float(np.std(accs)),
                             macro_f1_mean=float(np.mean(f1s)), macro_f1_std=float(np.std(f1s)),
                             false_alarm_rate_per_noise_clip=fa, detection_rate_per_threat_clip=det,
                             per_class_f1=dict(zip(CLASSES, map(float, f1_score(y, pred, average=None)))))
        rep = classification_report(y, pred, target_names=LABELS, digits=3)
        report_txt.append(f"=== {name} ===\n{rep}\nGated (>= {CONSECUTIVE} windows, conf >= {CONF_THRESHOLD}): "
                          f"false alarms on {fa:.1%} of noise clips, detection on {det:.1%} of threat clips\n")
        print(report_txt[-1])
        # confusion matrix
        cm = confusion_matrix(y, pred, normalize="true")
        fig, ax = plt.subplots(figsize=(5.5, 4.6))
        ax.imshow(cm, cmap="Blues", vmin=0, vmax=1)
        ax.set_xticks(range(4), LABELS, rotation=30, ha="right"); ax.set_yticks(range(4), LABELS)
        for i in range(4):
            for j in range(4):
                ax.text(j, i, f"{cm[i, j]:.2f}", ha="center", va="center", color="white" if cm[i, j] > 0.5 else "black")
        ax.set_xlabel("Predicted"); ax.set_ylabel("True"); ax.set_title(name)
        fig.tight_layout(); fig.savefig(OUT_DIR / f"confusion_{name.split()[0].replace('+', '_')}.png", dpi=150); plt.close(fig)

    # ablation chart
    names = list(results)
    fig, ax = plt.subplots(figsize=(7, 4))
    x = np.arange(len(names)); w = 0.35
    acc = [results[n]["accuracy_mean"] for n in names]; f1 = [results[n]["macro_f1_mean"] for n in names]
    b1 = ax.bar(x - w / 2, acc, w, yerr=[results[n]["accuracy_std"] for n in names], label="Accuracy", color="#2a7ab0", capsize=3)
    b2 = ax.bar(x + w / 2, f1, w, yerr=[results[n]["macro_f1_std"] for n in names], label="Macro F1", color="#e0a030", capsize=3)
    ax.bar_label(b1, fmt="%.2f", padding=3); ax.bar_label(b2, fmt="%.2f", padding=3)
    ax.set_xticks(x, names); ax.set_ylim(0, 1.1); ax.legend(loc="lower right")
    ax.set_title("Ablation, 5-fold CV split by recording\n(acoustic = ESC-50 public data; vibration = simulated)", fontsize=10)
    fig.tight_layout(); fig.savefig(OUT_DIR / "ablation.png", dpi=150); plt.close(fig)

    # final models
    Xf = sets["S1+S2 fused"]
    final = RandomForestClassifier(**RF_PARAMS).fit(Xf, y)
    joblib.dump(dict(model=final, classes=CLASSES, features=VIB_NAMES + AUD_NAMES), ROOT / "models" / "fused_final.joblib")
    hold = RandomForestClassifier(**RF_PARAMS).fit(Xf[fold != 5], y[fold != 5])
    joblib.dump(dict(model=hold, classes=CLASSES, features=VIB_NAMES + AUD_NAMES, test_fold=5),
                ROOT / "models" / "fused_holdout.joblib")
    # sound-only model for the live audio demo (predict_audio.py); trained on folds 1-4 so fold-5 clips are unseen
    aud = RandomForestClassifier(**RF_PARAMS).fit(Xa[fold != 5], y[fold != 5])
    joblib.dump(dict(model=aud, classes=CLASSES, features=AUD_NAMES, test_fold=5), ROOT / "models" / "acoustic_holdout.joblib")
    imp = sorted(zip(VIB_NAMES + AUD_NAMES, final.feature_importances_), key=lambda t: -t[1])[:10]

    meta = dict(data=dict(acoustic="ESC-50 public dataset (real recordings), resampled to 4 kHz",
                          vibration="SIMULATED piezo signals (no public paired dataset); replace with field recordings",
                          windows=int(len(y)), recordings=int(len(np.unique(clip))),
                          class_counts={c: int(np.sum(y == i)) for i, c in enumerate(CLASSES)}),
                split="5-fold CV on ESC-50 folds (grouped by recording)", model=RF_PARAMS,
                gate=dict(conf_threshold=CONF_THRESHOLD, consecutive_windows=CONSECUTIVE),
                results=results, top_features_fused=[(n, float(v)) for n, v in imp])
    json.dump(meta, open(OUT_DIR / "metrics.json", "w"), indent=2, default=str)
    open(OUT_DIR / "report.txt", "w").write("\n".join(report_txt))
    print("Top fused features:", ", ".join(n for n, _ in imp))
    print(f"Saved outputs to {OUT_DIR} and models to {ROOT / 'models'}")


if __name__ == "__main__":
    main()
