"""Train + evaluate the Random Forest on held-out TEST SESSIONS.

    python -m ml.training.train                    # defaults
    python -m ml.training.train --compare          # also try MLP (and XGBoost if installed)
    python -m ml.training.train --threshold 0.7 --consecutive 3

Outputs: ml/models/train_state.joblib (input to export_model.py) and ml/evaluation/*
"""
import argparse
import json
import sys

import joblib
import matplotlib
import numpy as np
import sklearn
from sklearn.ensemble import RandomForestClassifier
from sklearn.metrics import accuracy_score, classification_report, confusion_matrix, f1_score
from sklearn.model_selection import GroupShuffleSplit
from sklearn.neural_network import MLPClassifier
from sklearn.preprocessing import StandardScaler

from ml.common import CLASSES, EVAL_DIR, FEATURES_FILE, META_FILE, MODELS_DIR, TRAIN_STATE_FILE
from ml.inference import ConsecutiveGate, apply_temperature, full_proba

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

N = len(CLASSES)
LABELS = list(range(N))


def ece(proba, y, bins=15):
    """Expected calibration error of the top-class confidence."""
    conf, pred = proba.max(axis=1), proba.argmax(axis=1)
    edges, total = np.linspace(0, 1, bins + 1), 0.0
    for lo, hi in zip(edges[:-1], edges[1:]):
        m = (conf > lo) & (conf <= hi)
        if m.any():
            total += m.mean() * abs((pred[m] == y[m]).mean() - conf[m].mean())
    return float(total)


def fit_temperature(proba, y):
    """Grid-search the temperature that minimises negative log-likelihood on a validation set."""
    best_t, best = 1.0, np.inf
    for t in np.linspace(0.4, 4.0, 73):
        q = apply_temperature(proba, t)
        nll = -np.mean(np.log(np.clip(q[np.arange(len(y)), y], 1e-9, 1)))
        if nll < best:
            best_t, best = float(t), nll
    return best_t


def make_rf(a, seed):
    return RandomForestClassifier(n_estimators=a.n_estimators, max_depth=a.max_depth, min_samples_leaf=a.min_samples_leaf,
                                  class_weight="balanced", n_jobs=-1, random_state=seed)


def gated_predictions(proba, group, widx, threshold, n_consec):
    """Run the confidence+consecutive gate over each test recording in time order.
    Returns (gated class index per window, onset flags per window)."""
    pred, onset = np.zeros(len(proba), dtype=int), np.zeros(len(proba), dtype=bool)
    for g in np.unique(group):
        idx = np.where(group == g)[0]
        idx = idx[np.argsort(widx[idx])]
        gate = ConsecutiveGate(threshold, n_consec)
        for i in idx:
            k = int(proba[i].argmax())
            out = gate.update(CLASSES[k], float(proba[i, k]))
            pred[i], onset[i] = CLASSES.index(out["label"]), out["onset"]
    return pred, onset


def metrics_for(y, pred):
    return {"accuracy": float(accuracy_score(y, pred)),
            "macro_f1": float(f1_score(y, pred, labels=LABELS, average="macro", zero_division=0))}


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--n-estimators", type=int, default=40, help="trees (flash size on the ESP32 grows with this)")
    p.add_argument("--max-depth", type=int, default=12)
    p.add_argument("--min-samples-leaf", type=int, default=3)
    p.add_argument("--threshold", type=float, default=0.60, help="below this top-probability a window counts as normal_noise")
    p.add_argument("--consecutive", type=int, default=2, help="consecutive agreeing windows needed to raise an alert")
    p.add_argument("--no-calibrate", action="store_true", help="skip temperature scaling")
    p.add_argument("--compare", action="store_true", help="also evaluate MLP (and XGBoost if installed)")
    p.add_argument("--sweep", action="store_true", help="print gate results for several thresholds / window counts")
    p.add_argument("--seed", type=int, default=0)
    a = p.parse_args()

    if not FEATURES_FILE.exists():
        sys.exit("No features found. Run:  python -m ml.data.prepare_data --synthetic")
    d = np.load(FEATURES_FILE)
    meta = json.loads(META_FILE.read_text())
    X, y, group, split, widx = d["X"], d["y"].astype(int), d["group"], d["split"], d["widx"]
    tr, te = split == 0, split == 1
    if not tr.any() or not te.any():
        sys.exit("Train or test set is empty; check the data folders.")
    missing = [CLASSES[i] for i in LABELS if not (y[tr] == i).any()]
    if missing:
        print(f"WARNING: no training data for {missing}; the model cannot predict them.", file=sys.stderr)
    print(f"train: {tr.sum()} windows / {len(set(group[tr]))} recordings   test: {te.sum()} windows / {len(set(group[te]))} recordings")
    if meta.get("synthetic"):
        print("NOTE: this is SYNTHETIC data; the numbers below verify the pipeline, not real-world accuracy.\n")

    scaler = StandardScaler().fit(X[tr])
    Xtr, Xte = scaler.transform(X[tr]), scaler.transform(X[te])
    ytr, yte, gtr, gte, wte = y[tr], y[te], group[tr], group[te], widx[te]

    # --- temperature on held-out TRAIN sessions (group-safe), then refit on all train sessions
    temperature = 1.0
    if not a.no_calibrate and len(set(gtr)) >= 5:
        fit_i, val_i = next(GroupShuffleSplit(n_splits=1, test_size=0.2, random_state=a.seed).split(Xtr, ytr, gtr))
        cal = make_rf(a, a.seed).fit(Xtr[fit_i], ytr[fit_i])
        temperature = fit_temperature(full_proba(cal, Xtr[val_i]), ytr[val_i])
    rf = make_rf(a, a.seed).fit(Xtr, ytr)
    raw = full_proba(rf, Xte)
    proba = apply_temperature(raw, temperature)
    pred = proba.argmax(axis=1)

    win = metrics_for(yte, pred)
    cm = confusion_matrix(yte, pred, labels=LABELS)
    print(f"=== Random Forest ({a.n_estimators} trees, depth {a.max_depth}) on held-out test sessions ===")
    print(f"window-level  accuracy {win['accuracy']:.3f}   macro-F1 {win['macro_f1']:.3f}")
    print(f"calibration   temperature {temperature:.2f}   ECE before {ece(raw, yte):.3f} -> after {ece(proba, yte):.3f}")
    print("\nConfusion matrix (rows = true, cols = predicted):")
    print(f"{'':<18}" + "".join(f"{c[:9]:>11}" for c in CLASSES))
    for c, row in zip(CLASSES, cm):
        print(f"{c:<18}" + "".join(f"{v:>11}" for v in row))
    report = classification_report(yte, pred, labels=LABELS, target_names=CLASSES, zero_division=0)
    print("\n" + report)

    # --- gate: confidence threshold + consecutive windows
    gpred, onset = gated_predictions(proba, gte, wte, a.threshold, a.consecutive)
    gm = metrics_for(yte, gpred)
    normal_idx = CLASSES.index("normal_noise")
    nn = yte == normal_idx
    hours = nn.sum() * 0.5 / 3600.0
    fa_per_hour = float(onset[nn].sum() / hours) if hours > 0 else float("nan")
    fa_raw = float(np.sum((pred[nn] != normal_idx)) / hours) if hours > 0 else float("nan")
    intr = yte != normal_idx
    recall_intr = float(np.mean(gpred[intr] != normal_idx)) if intr.any() else float("nan")
    print(f"=== With gate: threshold {a.threshold:.2f}, {a.consecutive} consecutive windows ===")
    print(f"accuracy {gm['accuracy']:.3f}   macro-F1 {gm['macro_f1']:.3f}")
    print(f"false-alarm onsets on normal_noise test audio: {fa_per_hour:.1f} per hour "
          f"(ungated false-positive windows: {fa_raw:.1f} per hour)")
    print(f"intrusion windows flagged (any intrusion class): {recall_intr:.3f}\n")

    sweep = []
    if a.sweep:
        print("=== Gate sweep (test sessions): pick the trade-off between missed intrusions and false alarms ===")
        print(f"{'threshold':>9}{'windows':>9}{'macro-F1':>10}{'flagged':>9}{'FA onsets/h':>13}")
        for thr in (0.40, 0.50, 0.60, 0.70, 0.80):
            for nc in (1, 2, 3):
                gp, on = gated_predictions(proba, gte, wte, thr, nc)
                f1 = metrics_for(yte, gp)["macro_f1"]
                fl = float(np.mean(gp[intr] != normal_idx)) if intr.any() else float("nan")
                fa = float(on[nn].sum() / hours) if hours > 0 else float("nan")
                sweep.append({"threshold": thr, "consecutive": nc, "macro_f1": f1, "intrusion_flagged": fl, "fa_onsets_per_hour": fa})
                print(f"{thr:>9.2f}{nc:>9}{f1:>10.3f}{fl:>9.3f}{fa:>13.1f}")
        print()

    comparison = {"random_forest": {**win, "gated": gm}}
    if a.compare:
        mlp = MLPClassifier(hidden_layer_sizes=(32, 16), max_iter=400, early_stopping=True, random_state=a.seed).fit(Xtr, ytr)
        comparison["mlp"] = metrics_for(yte, full_proba(mlp, Xte).argmax(axis=1))
        try:
            from xgboost import XGBClassifier
            xgb = XGBClassifier(n_estimators=80, max_depth=4, learning_rate=0.2, random_state=a.seed).fit(Xtr, ytr)
            comparison["xgboost"] = metrics_for(yte, xgb.predict(Xte))
        except ImportError:
            print("(xgboost not installed; skipping)")
        print("=== Model comparison (window-level, test sessions) ===")
        for k, v in comparison.items():
            print(f"{k:<14} accuracy {v['accuracy']:.3f}   macro-F1 {v['macro_f1']:.3f}")
        print()

    # --- save evaluation files
    EVAL_DIR.mkdir(parents=True, exist_ok=True)
    MODELS_DIR.mkdir(parents=True, exist_ok=True)
    metrics = {"data": {"synthetic": meta.get("synthetic"), "train_windows": int(tr.sum()), "test_windows": int(te.sum()),
                        "train_recordings": len(set(gtr)), "test_recordings": len(set(gte))},
               "window_level": win, "gated": {**gm, "threshold": a.threshold, "consecutive": a.consecutive,
                                              "false_alarm_onsets_per_hour": fa_per_hour,
                                              "ungated_false_positive_windows_per_hour": fa_raw,
                                              "intrusion_windows_flagged": recall_intr},
               "calibration": {"temperature": temperature, "ece_before": ece(raw, yte), "ece_after": ece(proba, yte)},
               "confusion_matrix": cm.tolist(), "classes": CLASSES, "comparison": comparison, "gate_sweep": sweep,
               "rf": {"n_estimators": a.n_estimators, "max_depth": a.max_depth, "min_samples_leaf": a.min_samples_leaf}}
    (EVAL_DIR / "metrics.json").write_text(json.dumps(metrics, indent=2))
    (EVAL_DIR / "classification_report.txt").write_text(report)

    fig, axes = plt.subplots(1, 2, figsize=(13, 5))
    gcm = confusion_matrix(yte, gpred, labels=LABELS)
    for ax, m, title in ((axes[0], cm, "Window level"), (axes[1], gcm, f"Gated (thr {a.threshold}, {a.consecutive} windows)")):
        ax.imshow(m, cmap="Blues")
        ax.set_xticks(LABELS); ax.set_yticks(LABELS)
        ax.set_xticklabels(CLASSES, rotation=35, ha="right"); ax.set_yticklabels(CLASSES)
        ax.set_xlabel("predicted"); ax.set_ylabel("true"); ax.set_title(title)
        for i in LABELS:
            for j in LABELS:
                ax.text(j, i, m[i, j], ha="center", va="center", color="white" if m[i, j] > m.max() / 2 else "black")
    fig.tight_layout(); fig.savefig(EVAL_DIR / "confusion_matrix.png", dpi=130); plt.close(fig)

    fig, ax = plt.subplots(figsize=(5.5, 5))
    for pr, name in ((raw, "before"), (proba, f"after (T={temperature:.2f})")):
        conf, ok = pr.max(axis=1), (pr.argmax(axis=1) == yte)
        edges = np.linspace(0, 1, 11)
        xs, ys_ = [], []
        for lo, hi in zip(edges[:-1], edges[1:]):
            m = (conf > lo) & (conf <= hi)
            if m.sum() >= 5:
                xs.append(conf[m].mean()); ys_.append(ok[m].mean())
        ax.plot(xs, ys_, "o-", label=name)
    ax.plot([0, 1], [0, 1], "k--", label="perfect"); ax.set_xlabel("confidence"); ax.set_ylabel("accuracy")
    ax.set_title("Reliability diagram (test sessions)"); ax.legend(); fig.tight_layout()
    fig.savefig(EVAL_DIR / "reliability.png", dpi=130); plt.close(fig)

    order = np.argsort(rf.feature_importances_)[::-1]
    fig, ax = plt.subplots(figsize=(7, 5))
    ax.barh([meta["feature_names"][i] for i in order][::-1], rf.feature_importances_[order][::-1])
    ax.set_title("Random Forest feature importance"); fig.tight_layout()
    fig.savefig(EVAL_DIR / "feature_importance.png", dpi=130); plt.close(fig)

    joblib.dump({"model": rf, "scaler": scaler, "temperature": temperature, "classes": CLASSES,
                 "threshold": a.threshold, "n_consec": a.consecutive, "feature_names": meta["feature_names"],
                 "fs": meta["fs"], "trained_on_synthetic": bool(meta.get("synthetic")), "sklearn_version": sklearn.__version__},
                TRAIN_STATE_FILE)
    print(f"Saved: {TRAIN_STATE_FILE.name}, and metrics.json, confusion_matrix.png, reliability.png, "
          f"feature_importance.png in {EVAL_DIR}")


if __name__ == "__main__":
    main()
