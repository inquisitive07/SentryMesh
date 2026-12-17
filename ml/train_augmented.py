"""Train and honestly evaluate the augmented SentryMesh acoustic model (v2).

Combines:
  - FastConv1D (PyTorch 1D CNN on 32-band log-mel spectrograms with SpecAugment + Mixup)
  - MLPClassifier (on 180 spectral/modulation/contrast features)
  - ExtraTreesClassifier (on 180 spectral/modulation/contrast features)

Strict zero-leakage evaluation (augmentation + noise mixing inside each training fold only):
  1. LORO (Leave-One-Round-Out across R1, R4, R5, R6)
  2. Spot A -> Spot B and Spot B -> Spot A
  3. 5-Fold StratifiedGroupKFold (held-out whole takes)

Outputs:
  - ml/data/augmented_real_dataset.npz + augmented_real_summary.json
  - ml/outputs/real/augmented_results.json + augmented_report.md
  - ml/models/acoustic_device_v2.joblib + acoustic_device_v2_card.json

Run:
    python train_augmented.py
"""
import argparse
import json
import time

import joblib
import numpy as np
import torch
import torch.nn.functional as F
from sklearn.ensemble import ExtraTreesClassifier
from sklearn.metrics import accuracy_score, confusion_matrix, f1_score, roc_auc_score
from sklearn.model_selection import StratifiedGroupKFold
from sklearn.neural_network import MLPClassifier
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from torch.utils.data import DataLoader, TensorDataset

from augment_dataset import (
    build_fold_training_data,
    export_augmented_dataset,
    load_esc_demo_clips,
    load_real_with_activity,
)
from config import ROOT
from features_v2 import FastConv1D, N_MELS, extract_both
import real_eval as R

CODES = {"noise": "normal_noise", "walk": "walk_run", "dig": "digging", "cut": "climbing_cutting", "vehicle": "vehicle"}
GROUPS = ["background", "person", "tool", "vehicle"]
GROUP_OF = {"noise": "background", "walk": "person", "dig": "tool", "cut": "tool", "vehicle": "vehicle"}
GROUP_OF_CODE = {CODES[k]: v for k, v in GROUP_OF.items()}
ENS_WEIGHTS = (0.40, 0.35, 0.25)  # (CNN, MLP, ExtraTrees)
OUT = ROOT / "outputs" / "real"


def smooth_causal(P, takes, k):
    """Causal mean over the last k windows of the same take."""
    S = np.empty_like(P)
    for t in np.unique(takes):
        idx = np.flatnonzero(takes == t)
        for j, i in enumerate(idx):
            S[i] = P[idx[max(0, j - k + 1): j + 1]].mean(0)
    return S


def group4(P):
    M = np.zeros((5, 4), dtype=np.float64)
    for i, c in enumerate(R.RCLS):
        M[i, GROUPS.index(GROUP_OF[c])] = 1.0
    return P @ M


def train_cnn(M_tr, y_tr, w_tr, epochs=22, seed=42):
    torch.set_num_threads(2)
    torch.manual_seed(seed)
    np.random.seed(seed)
    counts = np.bincount(y_tr, minlength=5)
    c_w = torch.tensor(counts.sum() / (5.0 * np.maximum(counts, 1)), dtype=torch.float32)
    ds = TensorDataset(torch.from_numpy(M_tr), torch.from_numpy(y_tr).long(), torch.from_numpy(w_tr).float())
    dl = DataLoader(ds, batch_size=128, shuffle=True)
    model = FastConv1D(5)
    opt = torch.optim.AdamW(model.parameters(), lr=3e-3, weight_decay=2e-2)
    sched = torch.optim.lr_scheduler.CosineAnnealingLR(opt, T_max=epochs)
    n_frames = M_tr.shape[2]
    for _ in range(epochs):
        model.train()
        for xb, yb, wb in dl:
            if np.random.rand() < 0.7:
                xb = xb.clone()
                t0 = int(np.random.randint(0, max(1, n_frames - 6)))
                xb[:, :, t0: t0 + 6] = 0
                f0 = int(np.random.randint(0, N_MELS - 6))
                xb[:, f0: f0 + 5, :] = 0
            if np.random.rand() < 0.5:
                lam = float(np.random.beta(0.4, 0.4))
                perm = torch.randperm(xb.size(0))
                logits = model(lam * xb + (1.0 - lam) * xb[perm])
                l1 = F.cross_entropy(logits, yb, weight=c_w, reduction="none") * wb
                l2 = F.cross_entropy(logits, yb[perm], weight=c_w, reduction="none") * wb[perm]
                loss = (lam * l1 + (1.0 - lam) * l2).mean()
            else:
                logits = model(xb)
                loss = (F.cross_entropy(logits, yb, weight=c_w, reduction="none", label_smoothing=0.05) * wb).mean()
            opt.zero_grad()
            loss.backward()
            opt.step()
        sched.step()
    model.eval()
    return model


def fit_ensemble(M_tr, X_tr, y_tr, w_tr, epochs=22, seed=42):
    cnn = train_cnn(M_tr, y_tr, w_tr, epochs=epochs, seed=seed)
    mlp = make_pipeline(
        StandardScaler(),
        MLPClassifier(hidden_layer_sizes=(128, 64), alpha=3.0, max_iter=150, early_stopping=True, random_state=seed),
    ).fit(X_tr, y_tr)
    et = ExtraTreesClassifier(
        n_estimators=300, random_state=seed, class_weight="balanced", n_jobs=-1
    ).fit(X_tr, y_tr, sample_weight=w_tr)
    return cnn, mlp, et


def predict_ensemble(cnn, mlp, et, M_te, X_te):
    with torch.no_grad():
        p_cnn = F.softmax(cnn(torch.from_numpy(M_te)), dim=1).numpy()
    p_mlp = mlp.predict_proba(X_te)
    p_et = et.predict_proba(X_te)
    wc, wm, we = ENS_WEIGHTS
    return wc * p_cnn + wm * p_mlp + we * p_et, p_cnn, p_mlp, p_et


def compute_metrics(P, y, takes, active):
    s_win = smooth_causal(P, takes, 3)
    s_evt = smooth_causal(P, takes, 9)
    yg = np.array([GROUPS.index(GROUP_OF[R.RCLS[k]]) for k in y])
    tt, tp = R.take_vote(s_win.argmax(1), takes)
    ty = np.array([R.RCLS.index(t.split("_")[2]) for t in tt])

    g4w = group4(s_win)
    g4e = group4(s_evt)
    thr_score = 1.0 - s_evt[:, 0]

    def abstain_stats(Q, yy, thr):
        ans = Q.max(1) >= thr
        return dict(share=float(ans.mean()), acc=float(np.mean(Q.argmax(1)[ans] == yy[ans])) if ans.any() else None)

    return dict(
        win5_acc=float(accuracy_score(y, s_win.argmax(1))),
        win5_f1=float(f1_score(y, s_win.argmax(1), average="macro")),
        evt5_acc=float(accuracy_score(y, s_evt.argmax(1))),
        evt5_f1=float(f1_score(y, s_evt.argmax(1), average="macro")),
        take5_acc=float(accuracy_score(ty, tp)),
        win4_acc=float(accuracy_score(yg, g4w.argmax(1))),
        win4_f1=float(f1_score(yg, g4w.argmax(1), average="macro")),
        evt4_acc=float(accuracy_score(yg, g4e.argmax(1))),
        evt4_f1=float(f1_score(yg, g4e.argmax(1), average="macro")),
        active_win4_acc=float(accuracy_score(yg[active], g4w.argmax(1)[active])),
        active_evt4_acc=float(accuracy_score(yg[active], g4e.argmax(1)[active])),
        abstain_evt4_06=abstain_stats(g4e, yg, 0.6),
        abstain_evt4_07=abstain_stats(g4e, yg, 0.7),
        threat_acc=float(accuracy_score(y != 0, thr_score >= 0.5)),
        threat_auc=float(roc_auc_score(y != 0, thr_score)),
        cm_win5=confusion_matrix(y, s_win.argmax(1), labels=range(5)).tolist(),
    )


def evaluate_all(rows, y, rnd, takes, active, M_real, X_real, esc_clips, n_aug=3, n_esc_aug=1):
    splits = {
        "LORO": [(r, np.flatnonzero(rnd != r), np.flatnonzero(rnd == r)) for r in R.ROUNDS],
        "A->B": [("A->B", np.flatnonzero(np.isin(rnd, R.MORNING)), np.flatnonzero(np.isin(rnd, R.AFTERNOON)))],
        "B->A": [("B->A", np.flatnonzero(np.isin(rnd, R.AFTERNOON)), np.flatnonzero(np.isin(rnd, R.MORNING)))],
        "5Fold-Take": [(f"G{k}", tr, te) for k, (tr, te) in enumerate(StratifiedGroupKFold(n_splits=5).split(X_real, y, groups=takes))],
    }
    rng = np.random.default_rng(42)
    results = {}
    for sn, sp in splits.items():
        P_ens = np.zeros((len(y), 5))
        P_cnn = np.zeros((len(y), 5))
        P_mlp = np.zeros((len(y), 5))
        P_et = np.zeros((len(y), 5))
        te_all = np.zeros(len(y), bool)
        for fn, tr_idx, te_idx in sp:
            t0 = time.time()
            M_tr, X_tr, y_tr, w_tr, st = build_fold_training_data(
                rows, y, tr_idx, M_real, X_real, esc_clips, rng, n_aug=n_aug, n_esc_aug=n_esc_aug
            )
            cnn, mlp, et = fit_ensemble(M_tr, X_tr, y_tr, w_tr, epochs=22, seed=42)
            p_e, p_c, p_m, p_t = predict_ensemble(cnn, mlp, et, M_real[te_idx], X_real[te_idx])
            P_ens[te_idx], P_cnn[te_idx], P_mlp[te_idx], P_et[te_idx] = p_e, p_c, p_m, p_t
            te_all[te_idx] = True
            print(f"  [{sn}] {fn} (train={st['total']}, {time.time() - t0:.1f}s): "
                  f"ens={accuracy_score(y[te_idx], p_e.argmax(1)):.3f}", flush=True)
        results[sn] = {
            "ensemble": compute_metrics(P_ens[te_all], y[te_all], takes[te_all], active[te_all]),
            "cnn": compute_metrics(P_cnn[te_all], y[te_all], takes[te_all], active[te_all]),
            "mlp": compute_metrics(P_mlp[te_all], y[te_all], takes[te_all], active[te_all]),
            "et": compute_metrics(P_et[te_all], y[te_all], takes[te_all], active[te_all]),
        }
        e = results[sn]["ensemble"]
        print(f"=> {sn:10s} | 5cls w/e/t: {e['win5_acc']:.3f}/{e['evt5_acc']:.3f}/{e['take5_acc']:.3f} | "
              f"4cls w/e: {e['win4_acc']:.3f}/{e['evt4_acc']:.3f} | "
              f"ans>=0.6: {e['abstain_evt4_06']['acc']:.3f}({e['abstain_evt4_06']['share']:.2f}) | "
              f"threat acc/auc: {e['threat_acc']:.3f}/{e['threat_auc']:.3f}", flush=True)
    return results


def write_report(data_hash, results, ds_summary):
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "augmented_results.json").write_text(json.dumps(dict(data_hash=data_hash, dataset=ds_summary, results=results), indent=2))
    lines = [
        f"# Augmented Acoustic Model v2 Evaluation (data {data_hash})",
        "",
        f"Real recordings: {ds_summary['n_real_takes']} takes / {ds_summary['n_real_windows']} windows. "
        f"Full augmented training set: **{ds_summary['total_windows']} windows** "
        f"({ds_summary['n_real_windows']} real + {ds_summary['n_real_augmented_windows']} augmented real + "
        f"{ds_summary['n_esc_augmented_windows']} degraded/mixed ESC-50).",
        "",
        "Zero-leakage CV: all waveform augmentations and noise mixing are generated strictly inside each training fold.",
        "",
        "## Ensemble Performance (FastConv1D + MLP + ExtraTrees)",
        "",
        "| Split | 5-cls win / 5s evt / take | 4-cls win / 5s evt | 4-cls active (>=1.5x) | 4-cls conf>=0.6 (share) | Threat acc / AUC |",
        "|---|---|---|---|---|---|",
    ]
    for sn in ("LORO", "A->B", "B->A", "5Fold-Take"):
        e = results[sn]["ensemble"]
        a6 = e["abstain_evt4_06"]
        lines.append(
            f"| {sn} | {e['win5_acc']:.2f} / {e['evt5_acc']:.2f} / {e['take5_acc']:.2f} | "
            f"{e['win4_acc']:.2f} / {e['evt4_acc']:.2f} | {e['active_evt4_acc']:.2f} | "
            f"{a6['acc']:.2f} ({a6['share']:.0%}) | {e['threat_acc']:.2f} / {e['threat_auc']:.2f} |"
        )
    lines += [
        "",
        "Baseline (Phase 5e `acoustic_device.joblib`, 30 MFCC + HGB): LORO 5-cls 0.51 / 0.53, 4-cls 0.55 / 0.57; "
        "A->B 4-cls 0.47 / 0.50; B->A 4-cls 0.49 / 0.52.",
        "",
    ]
    (OUT / "augmented_report.md").write_text("\n".join(lines), encoding="utf-8")
    print("\n".join(lines))


def train_final(rows, y, M_real, X_real, esc_clips, data_hash, results, n_aug=4, n_esc_aug=2):
    rng = np.random.default_rng(42)
    M_tr, X_tr, y_tr, w_tr, st = build_fold_training_data(
        rows, y, np.arange(len(rows)), M_real, X_real, esc_clips, rng, n_aug=n_aug, n_esc_aug=n_esc_aug
    )
    cnn, mlp, et = fit_ensemble(M_tr, X_tr, y_tr, w_tr, epochs=25, seed=42)
    classes = [CODES[c] for c in R.RCLS]
    card = dict(
        name="acoustic_device_v2",
        feature_version="v2",
        data_hash=data_hash,
        n_real_takes=len(set(r["take"] for r in rows)),
        n_device_windows=st["real"],
        n_augmented_real_windows=st["real_aug"],
        n_esc_windows=st["esc_aug"],
        total_training_windows=st["total"],
        classes=classes,
        groups=GROUP_OF_CODE,
        smoothing_windows=3,
        event_windows=9,
        ensemble_weights=list(ENS_WEIGHTS),
        held_out={sn: results[sn]["ensemble"] for sn in results},
    )
    bundle = dict(
        feature_version="v2",
        classes=classes,
        weights=ENS_WEIGHTS,
        cnn_state_dict=cnn.state_dict(),
        mlp=mlp,
        et=et,
        card=card,
    )
    joblib.dump(bundle, ROOT / "models" / "acoustic_device_v2.joblib", compress=3)
    (ROOT / "models" / "acoustic_device_v2_card.json").write_text(json.dumps(card, indent=2))
    print("Saved models/acoustic_device_v2.joblib and models/acoustic_device_v2_card.json")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--cv-aug", type=int, default=2, help="Augmented copies per window during CV")
    ap.add_argument("--cv-esc-aug", type=int, default=1, help="ESC-50 copies during CV")
    ap.add_argument("--final-aug", type=int, default=4, help="Augmented copies per window for final model/dataset")
    ap.add_argument("--final-esc-aug", type=int, default=2, help="ESC-50 copies for final model/dataset")
    args = ap.parse_args()

    t0 = time.time()
    rows, data_hash = load_real_with_activity()
    y = np.array([R.RCLS.index(r["cls"]) for r in rows], dtype=np.int64)
    rnd = np.array([r["round"] for r in rows])
    takes = np.array([r["take"] for r in rows])
    active = np.array([r["active"] for r in rows])
    esc_clips = load_esc_demo_clips()
    M_real, X_real = zip(*[extract_both(r["mic"]) for r in rows])
    M_real = np.array(M_real, dtype=np.float32)
    X_real = np.array(X_real, dtype=np.float32)
    print(f"Loaded {len(rows)} real windows ({len(set(takes))} takes) + {len(esc_clips)} ESC windows in {time.time() - t0:.1f}s", flush=True)

    ds_summary = export_augmented_dataset(n_aug=args.final_aug, n_esc_aug=args.final_esc_aug)
    results = evaluate_all(rows, y, rnd, takes, active, M_real, X_real, esc_clips, n_aug=args.cv_aug, n_esc_aug=args.cv_esc_aug)
    write_report(data_hash, results, ds_summary)
    train_final(rows, y, M_real, X_real, esc_clips, data_hash, results, n_aug=args.final_aug, n_esc_aug=args.final_esc_aug)
    print(f"Done in {time.time() - t0:.1f}s")


if __name__ == "__main__":
    main()
