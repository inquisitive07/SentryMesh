"""Report figures for the deployed models, from saved held-out results only (no training, no new choices).
Mic v1: outputs/real/threat_scores.npz + threat.json (threat_eval.py) and phase5e.json (current recipe, LORO).
Piezo: models/piezo_sim_card.json (held-out test confusion) and the saved model's feature importances.
    python make_figures_report.py -> outputs/real/figures/*.png (dpi 200)
"""
import json, textwrap
import joblib, numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from sklearn.metrics import roc_curve, roc_auc_score
from config import ROOT
from features import VIB_NAMES

OUT = ROOT / "outputs" / "real"; FIG = OUT / "figures"; FIG.mkdir(parents=True, exist_ok=True)
BLUE, GREY, ORANGE, GREEN = "#2a6fb0", "#9aa5b1", "#d9822b", "#3a9a5b"
plt.rcParams.update({"font.size": 15, "axes.titlesize": 18, "axes.labelsize": 15, "axes.spines.top": False,
                     "axes.spines.right": False, "axes.titleweight": "bold", "figure.facecolor": "white"})
MIC_CAP = "held-out rounds, 56 device recordings"
PZ_CAP = "Held-out test: modelled vibration signatures with real sensor noise (not field recordings)"
THR = 0.5   # threat score threshold of threat_eval.py's reported operating point


def save(fig, name, caption):
    w = int(fig.get_figwidth() * 10.5)                      # ~characters per line at 11.5 pt
    caption = textwrap.fill(caption, w); n = caption.count("\n") + 1
    fig.text(0.5, 0.012, caption, ha="center", va="bottom", fontsize=11.5, color="#444")
    fig.tight_layout(rect=(0, 0.02 + 0.035 * n, 1, 1))
    fig.savefig(FIG / name, dpi=200); plt.close(fig); print("saved", name)


def bars(ax, labels, vals, colors, fmt="{:.0%}"):
    b = ax.bar(labels, vals, color=colors, width=0.55)
    for r, v in zip(b, vals):
        ax.text(r.get_x() + r.get_width() / 2, v + 0.015, fmt.format(v), ha="center", va="bottom", fontsize=16, fontweight="bold")
    ax.set_ylim(0, 1.1); ax.yaxis.set_major_formatter(matplotlib.ticker.PercentFormatter(1.0))


def mic():
    thr_json = json.loads((OUT / "threat.json").read_text())["results"]
    z = np.load(OUT / "threat_scores.npz")
    g = lambda s, k: z[f"{s}__{k}"]
    score, y, takes = g("LORO", "score"), g("LORO", "y") != 0, g("LORO", "takes")
    pred = score >= THR
    win_acc = float(np.mean(pred == y))
    tt = sorted(set(takes))
    pt = np.array([np.mean(pred[takes == t]) >= 0.5 for t in tt]); yt = np.array([t.split("_")[2] != "noise" for t in tt])
    take_acc = float(np.mean(pt == yt))
    assert abs(win_acc - thr_json["LORO"]["t0.5"]["win_acc"]) < 1e-9 and abs(take_acc - thr_json["LORO"]["take"]["acc"]) < 1e-9

    fig, ax = plt.subplots(figsize=(7.5, 6))
    bars(ax, ["Per 1 s window", "Per recording"], [win_acc, take_acc], [BLUE, GREEN])
    ax.set_title("Intrusion detection accuracy"); ax.set_ylabel("Accuracy (intrusion vs background)")
    save(fig, "detection_accuracy.png", f"Intrusion vs background, {MIC_CAP}")

    cm = np.array([[np.sum(y & pred), np.sum(y & ~pred)], [np.sum(~y & pred), np.sum(~y & ~pred)]])
    fig, ax = plt.subplots(figsize=(7.5, 6.3))
    rp = cm / cm.sum(1, keepdims=True)
    ax.imshow(rp, cmap="Blues", vmin=0, vmax=1)
    for i in range(2):
        for j in range(2):
            ax.text(j, i, f"{cm[i, j]}\n({rp[i, j]:.0%})", ha="center", va="center", fontsize=18,
                    color="white" if rp[i, j] > 0.55 else "black", fontweight="bold")
    ax.set_xticks([0, 1], ["Intrusion", "Background"]); ax.set_yticks([0, 1], ["Intrusion", "Background"])
    ax.set_xlabel("Predicted"); ax.set_ylabel("True"); ax.set_title("Intrusion detection: confusion matrix")
    ax.spines[:].set_visible(False)
    save(fig, "detection_confusion.png", f"Per 1 s window (count, row %), {MIC_CAP}")

    fig, ax = plt.subplots(figsize=(7.5, 6.5))
    for s, lab, c in (("LORO", "Held-out rounds", BLUE), ("spotA->B", "Unseen spot (A -> B)", ORANGE),
                      ("spotB->A", "Unseen spot (B -> A)", GREEN)):
        sc, yy = g(s, "score"), g(s, "y") != 0
        fpr, tpr, _ = roc_curve(yy, sc)
        ax.plot(fpr, tpr, color=c, lw=2.5, label=f"{lab}, AUC {roc_auc_score(yy, sc):.2f}")
    ax.plot([0, 1], [0, 1], "--", color=GREY, lw=1.5, label="Chance, AUC 0.50")
    ax.set_xlabel("False alarm rate (background windows flagged)"); ax.set_ylabel("Detection rate (intrusion windows)")
    ax.set_title("Intrusion detection ROC"); ax.legend(loc="lower right", fontsize=12.5, frameon=False)
    ax.set_xlim(0, 1); ax.set_ylim(0, 1.01)
    save(fig, "detection_roc.png", "Per 1 s window, held-out rounds and unseen spot, 56 device recordings")

    ni, nb = int(yt.sum()), int((~yt).sum()); di, cb = int(pt[yt].sum()), int((~pt[~yt]).sum())
    fig, ax = plt.subplots(figsize=(7.5, 6))
    bars(ax, ["Intrusion recordings\ndetected", "Background recordings\ncorrect"], [di / ni, cb / nb], [BLUE, GREY])
    for k, (a, n) in enumerate(((di, ni), (cb, nb))):
        ax.text(k, 0.06, f"{a} / {n}", ha="center", fontsize=16, color="white", fontweight="bold")
    ax.set_title("Detection per recording"); ax.set_ylabel("Share of recordings")
    save(fig, "detection_per_take.png", f"Per recording, {MIC_CAP}")

    e = json.loads((OUT / "phase5e.json").read_text())["results"]["current"]["LORO"]["event"]["4"]
    fig, ax = plt.subplots(figsize=(8.5, 6))
    bars(ax, ["Accuracy on\nconfident events", "Events answered\n(confidence >= 60%)", "Accuracy on\nall events"],
         [e["acc_answered"], e["answered"], e["acc"]], [BLUE, GREY, "#b8c7d9"])
    ax.axhline(0.25, ls="--", color=GREY, lw=1.2); ax.text(2.42, 0.26, "chance 25%", ha="right", fontsize=11, color="#666")
    ax.set_title("Type of intrusion: confident classification"); ax.set_ylabel("Share")
    save(fig, "confident_accuracy.png", "4 groups, per 5 s event, " + MIC_CAP)


def piezo():
    card = json.loads((ROOT / "models/piezo_sim_card.json").read_text())
    t = card["simulated_test"]; cm = np.array(t["cm"]); n = cm.sum()
    names = ["Background", "Walk/Run", "Digging", "Climb/Cut", "Vehicle"]
    fig, ax = plt.subplots(figsize=(7, 6))
    bars(ax, ["Accuracy", "Macro-F1"], [t["acc"], t["macro_f1"]], [BLUE, GREEN])
    ax.axhline(0.2, ls="--", color=GREY, lw=1.2); ax.text(1.3, 0.21, "chance 20%", ha="right", fontsize=11, color="#666")
    ax.set_title("Vibration classifier accuracy"); ax.set_ylabel("Score")
    save(fig, "piezo_accuracy.png", f"{PZ_CAP}, {n} windows")

    rp = cm / cm.sum(1, keepdims=True)
    fig, ax = plt.subplots(figsize=(8.5, 7.2))
    ax.imshow(rp, cmap="Blues", vmin=0, vmax=1)
    for i in range(5):
        for j in range(5):
            ax.text(j, i, f"{rp[i, j]:.0%}", ha="center", va="center", fontsize=14,
                    color="white" if rp[i, j] > 0.55 else "black", fontweight="bold" if i == j else "normal")
    ax.set_xticks(range(5), names, rotation=25, ha="right"); ax.set_yticks(range(5), names)
    ax.set_xlabel("Predicted"); ax.set_ylabel("True"); ax.set_title("Vibration classifier: confusion matrix")
    ax.spines[:].set_visible(False)
    save(fig, "piezo_confusion.png", f"Row %, {PZ_CAP}")

    rec = np.diag(cm) / cm.sum(1)
    fig, ax = plt.subplots(figsize=(9, 6))
    bars(ax, names, rec, [BLUE] * 5)
    ax.set_title("Vibration classifier: recall per class"); ax.set_ylabel("Recall")
    save(fig, "piezo_per_class.png", PZ_CAP)

    m = joblib.load(ROOT / "models/piezo_sim.joblib")["model"]
    imp = m.feature_importances_; order = np.argsort(imp)[::-1][:10][::-1]
    fig, ax = plt.subplots(figsize=(9, 6.5))
    ax.barh([VIB_NAMES[i] for i in order], imp[order], color=BLUE)
    for k, i in enumerate(order):
        ax.text(imp[i] + 0.002, k, f"{imp[i]:.3f}", va="center", fontsize=12)
    ax.set_title("Vibration classifier: top 10 features"); ax.set_xlabel("Importance (mean decrease in impurity)")
    save(fig, "piezo_features.png", "Feature importances; training: modelled vibration signatures with real sensor noise")


if __name__ == "__main__":
    mic(); piezo()
