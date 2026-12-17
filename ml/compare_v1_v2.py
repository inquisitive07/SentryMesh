"""Step 3: Fair head-to-head comparison of v1 and v2 on identical splits and phase5e.py metrics.

Evaluates v1's recipe (30 MFCC + HistGradientBoosting + ESC-50 clean & noise-mixed, real x3)
and v2's recipe (FastConv1D + MLP + ExtraTrees on 180 features + 32x30 log-mel + waveform aug + degraded ESC-50)
on:
  - LORO (Leave-One-Round-Out across R1, R4, R5, R6)
  - Spot A -> Spot B (R1,R4 -> R5,R6)
  - Spot B -> Spot A (R5,R6 -> R1,R4)

Uses phase5e.py scoring:
  - 3-window causal smoothing (window), 9-window causal mean (5 s event)
  - 5 classes (noise, walk, dig, cut, vehicle) and 4 groups (background, person, tool, vehicle)
  - Abstention at top-class probability >= 0.6
  - Binary threat vs no-threat accuracy (>= 0.5) and ROC-AUC (score = 1 - P(noise))

Writes ml/outputs/real/v1_vs_v2.md and ml/outputs/real/v1_vs_v2.json.
"""
import json
import time

import numpy as np
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.metrics import accuracy_score, f1_score, roc_auc_score

from augment_dataset import build_fold_training_data, load_esc_demo_clips, load_real_with_activity
from config import ROOT
from features import acoustic_features
from features_v2 import extract_both
import real_eval as R
from train_augmented import fit_ensemble, predict_ensemble

OUT = ROOT / "outputs" / "real"
RCLS = R.RCLS
GROUPS = ["background", "person", "tool", "vehicle"]
GROUP_OF = {"noise": "background", "walk": "person", "dig": "tool", "cut": "tool", "vehicle": "vehicle"}
ABSTAIN = 0.6


def causal_mean(P, takes, k):
    S = np.empty_like(P, dtype=float)
    for t in np.unique(takes):
        idx = np.flatnonzero(takes == t)
        c = np.cumsum(np.vstack([np.zeros(P.shape[1]), P[idx]]), axis=0)
        for j, i in enumerate(idx):
            lo = max(0, j - k + 1)
            S[i] = (c[j + 1] - c[lo]) / (j + 1 - lo)
    return S


def group4(P):
    M = np.zeros((5, 4), dtype=float)
    for i, c in enumerate(RCLS):
        M[i, GROUPS.index(GROUP_OF[c])] = 1.0
    return np.asarray(P, float) @ M


def score_predictions(P, y, takes):
    yg = np.array([GROUPS.index(GROUP_OF[RCLS[k]]) for k in y])
    out = {}
    for lvl, k in (("window", 3), ("event", 9)):
        PP = causal_mean(P, takes, k)
        G = group4(PP)
        p5, p4 = PP.argmax(1), G.argmax(1)
        thr_score = 1.0 - PP[:, 0]
        d = {
            "5": dict(acc=float(accuracy_score(y, p5)), f1=float(f1_score(y, p5, average="macro", labels=range(5)))),
            "4": dict(acc=float(accuracy_score(yg, p4)), f1=float(f1_score(yg, p4, average="macro", labels=range(4)))),
            "threat_acc": float(accuracy_score(y != 0, thr_score >= 0.5)),
            "threat_auc": float(roc_auc_score(y != 0, thr_score)),
        }
        for tag, Q, yy in (("5", PP, y), ("4", G, yg)):
            ans = Q.max(-1) >= ABSTAIN
            d[tag]["answered"] = float(ans.mean())
            d[tag]["acc_answered"] = float(np.mean(Q.argmax(-1)[ans] == yy[ans])) if ans.any() else None
        out[lvl] = d
    return out


def mix_esc_v1(esc_clips, bg, level_pool, rng):
    """Exact improve.mixed_features recipe using numpy/scipy only."""
    X, y = [], []
    for c, w in esc_clips:
        s = w - w.mean()
        s = s / (np.sqrt(np.mean(s ** 2)) + 1e-9)
        b = bg[int(rng.integers(len(bg)))]
        b = b / (np.sqrt(np.mean(b ** 2)) + 1e-9)
        snr = float(rng.uniform(0, 15))
        m = s * 10.0 ** (snr / 20.0) + b
        m = m / np.sqrt(np.mean(m ** 2)) * float(rng.choice(level_pool))
        m = np.clip(m, -0.95, 0.95)
        X.append(acoustic_features(m))
        y.append(c)
    return np.array(X, dtype=np.float32), np.array(y, dtype=np.int64)


def run_comparison():
    t0 = time.time()
    rows, data_hash = load_real_with_activity()
    y = np.array([RCLS.index(r["cls"]) for r in rows], dtype=np.int64)
    rnd = np.array([r["round"] for r in rows])
    takes = np.array([r["take"] for r in rows])
    rms = np.array([float(np.sqrt(np.mean(r["mic"] ** 2))) for r in rows])

    esc_clips = load_esc_demo_clips()
    X1_real = np.array([acoustic_features(r["mic"]) for r in rows], dtype=np.float32)
    X1_esc = np.array([acoustic_features(w) for _, w in esc_clips], dtype=np.float32)
    y_esc = np.array([c for c, _ in esc_clips], dtype=np.int64)

    M2_real, X2_real = zip(*[extract_both(r["mic"]) for r in rows])
    M2_real = np.array(M2_real, dtype=np.float32)
    X2_real = np.array(X2_real, dtype=np.float32)

    splits = {
        "LORO": [(r, np.flatnonzero(rnd != r), np.flatnonzero(rnd == r)) for r in R.ROUNDS],
        "A->B": [("A->B", np.flatnonzero(np.isin(rnd, R.MORNING)), np.flatnonzero(np.isin(rnd, R.AFTERNOON)))],
        "B->A": [("B->A", np.flatnonzero(np.isin(rnd, R.AFTERNOON)), np.flatnonzero(np.isin(rnd, R.MORNING)))],
    }

    rng_v1 = np.random.default_rng(0)
    rng_v2 = np.random.default_rng(42)

    results = {"v1": {}, "v2": {}}
    loro_per_round = {"v1": {}, "v2": {}}

    for sn, sp in splits.items():
        P1 = np.zeros((len(y), 5), dtype=float)
        P2 = np.zeros((len(y), 5), dtype=float)
        te_all = np.zeros(len(y), bool)
        for fold, tr_idx, te_idx in sp:
            tf = time.time()
            # ---- v1 ----
            bg = [rows[i]["mic"] for i in tr_idx if y[i] == 0]
            Xm1, ym1 = mix_esc_v1(esc_clips, bg, rms[tr_idx], rng_v1)
            Xtr1 = np.vstack([X1_real[tr_idx], X1_esc, Xm1])
            ytr1 = np.concatenate([y[tr_idx], y_esc, ym1])
            wtr1 = np.concatenate([np.full(len(tr_idx), 3.0), np.ones(len(y_esc) + len(ym1))])
            m1 = HistGradientBoostingClassifier(
                max_iter=250, learning_rate=0.08, random_state=42, class_weight="balanced"
            ).fit(Xtr1, ytr1, sample_weight=wtr1)
            pr1 = np.zeros((len(te_idx), 5), dtype=float)
            pr1[:, m1.classes_] = m1.predict_proba(X1_real[te_idx])
            P1[te_idx] = pr1

            # ---- v2 ----
            M_tr, X_tr, y_tr, w_tr, _ = build_fold_training_data(
                rows, y, tr_idx, M2_real, X2_real, esc_clips, rng_v2, n_aug=2, n_esc_aug=1
            )
            cnn, mlp, et = fit_ensemble(M_tr, X_tr, y_tr, w_tr, epochs=22, seed=42)
            pr2, _, _, _ = predict_ensemble(cnn, mlp, et, M2_real[te_idx], X2_real[te_idx])
            P2[te_idx] = pr2
            te_all[te_idx] = True

            if sn == "LORO":
                loro_per_round["v1"][fold] = score_predictions(pr1, y[te_idx], takes[te_idx])
                loro_per_round["v2"][fold] = score_predictions(pr2, y[te_idx], takes[te_idx])
            print(f"[{sn}] {fold} ({time.time() - tf:.1f}s)", flush=True)

        results["v1"][sn] = score_predictions(P1[te_all], y[te_all], takes[te_all])
        results["v2"][sn] = score_predictions(P2[te_all], y[te_all], takes[te_all])

    # Load phase5e.json full-ESC-50 v1 reference for transparency
    p5e = json.loads((OUT / "phase5e.json").read_text())["results"]["current"]

    out = dict(
        data_hash=data_hash,
        n_windows=len(y),
        n_esc_local_windows=len(esc_clips),
        results=results,
        loro_per_round=loro_per_round,
        phase5e_v1_full_esc50_ref=p5e,
        runtime_s=time.time() - t0,
    )
    (OUT / "v1_vs_v2.json").write_text(json.dumps(out, indent=2))
    write_markdown(out)
    print(f"Done in {time.time() - t0:.1f}s")


def write_markdown(out):
    res = out["results"]
    pr = out["loro_per_round"]
    p5e = out["phase5e_v1_full_esc50_ref"]
    lines = [
        f"# Fair Comparison: v1 vs v2 (data {out['data_hash']}, {out['n_windows']} windows / 56 takes)",
        "",
        "Note: `ml/real/` has been reused across Phases 5a-5e and v2 development, so these splits are not a fresh unseen test set.",
        f"Both models were evaluated with identical splits, 3-window smoothing, 5 s event averaging (9 windows), 4-group mapping, abstention (`>= {ABSTAIN}`), and threat scoring (`1 - P(noise)`), using the local ESC-50 clips in `ml/demo_clips/` ({out['n_esc_local_windows']} windows; full `ml/data/ESC-50` is not present on disk).",
        "",
        "## Headline Comparison (5 s Event / Window)",
        "",
        "| Split | Model | 5-cls win | 5-cls 5s evt | 4-grp win | 4-grp 5s evt | 4-grp ans>=0.6 (share) | Threat acc | Threat AUC (5s evt) |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for sn in ("LORO", "A->B", "B->A"):
        for mod in ("v1", "v2"):
            w, e = res[mod][sn]["window"], res[mod][sn]["event"]
            lines.append(
                f"| {sn} | {mod} | {w['5']['acc']:.3f} | {e['5']['acc']:.3f} | "
                f"{w['4']['acc']:.3f} | {e['4']['acc']:.3f} | "
                f"{e['4']['acc_answered']:.3f} ({e['4']['answered']:.0%}) | "
                f"{e['threat_acc']:.3f} | {e['threat_auc']:.3f} |"
            )
        w1, e1 = res["v1"][sn]["window"], res["v1"][sn]["event"]
        w2, e2 = res["v2"][sn]["window"], res["v2"][sn]["event"]
        lines.append(
            f"| {sn} | **delta (v2-v1)** | {w2['5']['acc'] - w1['5']['acc']:+.3f} | {e2['5']['acc'] - e1['5']['acc']:+.3f} | "
            f"{w2['4']['acc'] - w1['4']['acc']:+.3f} | **{e2['4']['acc'] - e1['4']['acc']:+.3f}** | "
            f"{e2['4']['acc_answered'] - e1['4']['acc_answered']:+.3f} | "
            f"{e2['threat_acc'] - e1['threat_acc']:+.3f} | **{e2['threat_auc'] - e1['threat_auc']:+.3f}** |"
        )

    lines += [
        "",
        "## Per-Round LORO Breakdown (5 s Event)",
        "",
        "| Round | v1 5-cls | v2 5-cls | delta | v1 4-grp | v2 4-grp | delta | v1 Threat AUC | v2 Threat AUC | delta |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    for r in R.ROUNDS:
        e1, e2 = pr["v1"][r]["event"], pr["v2"][r]["event"]
        lines.append(
            f"| {r} | {e1['5']['acc']:.3f} | {e2['5']['acc']:.3f} | {e2['5']['acc'] - e1['5']['acc']:+.3f} | "
            f"{e1['4']['acc']:.3f} | {e2['4']['acc']:.3f} | {e2['4']['acc'] - e1['4']['acc']:+.3f} | "
            f"{e1['threat_auc']:.3f} | {e2['threat_auc']:.3f} | {e2['threat_auc'] - e1['threat_auc']:+.3f} |"
        )

    lines += [
        "",
        "## Reference: Saved Phase 5e v1 (with full 2,000-clip ESC-50)",
        "",
        "| Split | v1 (Phase 5e) 4-grp 5s evt | v2 (this run) 4-grp 5s evt | delta | v1 Threat AUC | v2 Threat AUC | delta |",
        "|---|---|---|---|---|---|---|",
    ]
    for sn in ("LORO", "A->B", "B->A"):
        pe = p5e[sn]["event"]
        e2 = res["v2"][sn]["event"]
        lines.append(
            f"| {sn} | {pe['4']['acc']:.3f} | {e2['4']['acc']:.3f} | {e2['4']['acc'] - pe['4']['acc']:+.3f} | "
            f"{pe['threat_auc']:.3f} | {e2['threat_auc']:.3f} | {e2['threat_auc'] - pe['threat_auc']:+.3f} |"
        )
    (OUT / "v1_vs_v2.md").write_text("\n".join(lines), encoding="utf-8")
    print("\n".join(lines))


if __name__ == "__main__":
    run_comparison()
