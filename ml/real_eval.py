"""Phase 5a: evaluate on real field recordings (construction site, one day).
Rounds R1, R4 (morning) and R5, R6 (afternoon); R2/R3 were overwritten during recording.
Splits are by ROUND (whole takes), never by window.
    python real_eval.py   -> outputs/real/results.json, report.txt, figures
"""
import json, glob, hashlib
from pathlib import Path
import joblib, numpy as np
from scipy.io import wavfile
from sklearn.ensemble import RandomForestClassifier, HistGradientBoostingClassifier
from sklearn.metrics import accuracy_score, f1_score, confusion_matrix
from config import FS, WIN, HOP, ROOT, RF_PARAMS
from features import acoustic_features, vibration_features

REAL = ROOT / "real"; OUT = ROOT / "outputs" / "real"; OUT.mkdir(parents=True, exist_ok=True)
ROUNDS = ["R1", "R4", "R5", "R6"]; MORNING, AFTERNOON = ["R1", "R4"], ["R5", "R6"]
RCLS = ["noise", "walk", "dig", "cut", "vehicle"]
TO_ESC = {"noise": "normal_noise", "walk": "walk_run", "vehicle": "vehicle", "cut": "climbing_cutting"}
QUIET_S = 3

def load():
    rows, digest = [], hashlib.sha256()
    for r in ROUNDS:
        for f in sorted((REAL / r).glob("*.wav")):
            digest.update(f.read_bytes())
            sr, x = wavfile.read(f); assert sr == FS and x.shape[1] == 2
            x = x[QUIET_S * FS:].astype(np.float32)
            cls = f.stem.split("_")[2]
            for s in range(0, len(x) - WIN + 1, HOP):
                w = x[s:s + WIN]
                mic = (w[:, 0] - w[:, 0].mean()) / 2048.0      # same scaling as live_mic_bridge.py
                pz = (w[:, 1] - w[:, 1].mean()) / 2048.0
                clip = float(np.mean((w[:, 0] <= 5) | (w[:, 0] >= 4090)))
                rows.append(dict(round=r, take=f"{r}/{f.stem}", cls=cls, mic=mic, pz=pz, clip=clip))
    return rows, digest.hexdigest()[:12]

def take_vote(pred, takes):
    out_t, out_p = [], []
    for t in sorted(set(takes)):
        m = takes == t; v = np.bincount(pred[m], minlength=len(RCLS)); out_t.append(t); out_p.append(v.argmax())
    return out_t, np.array(out_p)

def metrics(y, p, takes, ytake_map):
    tt, tp = take_vote(p, takes); ty = np.array([ytake_map[t] for t in tt])
    return dict(window_acc=accuracy_score(y, p), window_macro_f1=f1_score(y, p, average="macro", labels=range(len(RCLS))),
                take_acc=accuracy_score(ty, tp), n_windows=len(y), n_takes=len(tt),
                cm=confusion_matrix(y, p, labels=range(len(RCLS))).tolist())

def main():
    rows, data_hash = load()
    y = np.array([RCLS.index(r["cls"]) for r in rows]); rnd = np.array([r["round"] for r in rows])
    takes = np.array([r["take"] for r in rows]); clip = np.array([r["clip"] for r in rows])
    ytake = {r["take"]: RCLS.index(r["cls"]) for r in rows}
    Xa = np.array([acoustic_features(r["mic"]) for r in rows]); Xv = np.array([vibration_features(r["pz"]) for r in rows])
    feats = {"mic": Xa, "piezo": Xv, "mic+piezo": np.hstack([Xa, Xv])}
    res = dict(data_hash=data_hash, n_windows=len(y), n_takes=len(ytake), rounds=ROUNDS, classes=RCLS,
               clipped_windows_over_5pct=int((clip > 0.05).sum()))

    # ---- A. zero-shot: the deployed ESC-50 ensemble, no retraining (4 classes; dig has no class) ----
    small = joblib.load(ROOT / "models/acoustic_holdout.joblib"); rob = joblib.load(ROOT / "models/acoustic_robust.joblib")
    ec = list(rob["classes"]); assert list(small["classes"]) == ec
    pr = 0.3 * small["model"].predict_proba(Xa) + 0.7 * rob["model"].predict_proba(Xa)
    pe = pr.argmax(1)
    m = y != RCLS.index("dig")
    ytrue_e = np.array([ec.index(TO_ESC[RCLS[k]]) for k in y[m]])
    zs = dict(window_acc=accuracy_score(ytrue_e, pe[m]), window_macro_f1=f1_score(ytrue_e, pe[m], average="macro"),
              esc_classes=ec, cm=confusion_matrix(ytrue_e, pe[m], labels=range(len(ec))).tolist(),
              dig_predicted_as={c: float(np.mean(pe[~m] == i)) for i, c in enumerate(ec)},
              mean_confidence=float(pr.max(1).mean()))
    tt, tp = take_vote(np.where(m, pe, 0), takes)  # take-level over non-dig takes
    keep = [i for i, t in enumerate(tt) if RCLS[ytake[t]] != "dig"]
    zs["take_acc"] = float(np.mean([tp[i] == ec.index(TO_ESC[RCLS[ytake[tt[i]]]]) for i in keep]))
    res["A_zero_shot_esc50"] = zs

    # ---- B. real-only, leave-one-round-out and morning->afternoon ----
    def model(kind):
        return (RandomForestClassifier(**RF_PARAMS) if kind == "rf"
                else HistGradientBoostingClassifier(max_iter=200, learning_rate=0.08, random_state=42, class_weight="balanced"))
    def evaluate(X, kind, splits, extra=None):
        P = np.full(len(y), -1); per = {}
        for name, tr, te in splits:
            Xtr, ytr = X[tr], y[tr]
            if extra is not None: Xtr, ytr = np.vstack([Xtr, extra[0]]), np.concatenate([ytr, extra[1]])
            mdl = model(kind).fit(Xtr, ytr); p = mdl.predict(X[te]); P[te] = p
            per[name] = metrics(y[te], p, takes[te], ytake)
        idx = P >= 0
        return dict(overall=metrics(y[idx], P[idx], takes[idx], ytake), per_split={k: {kk: vv for kk, vv in v.items() if kk != "cm"} for k, v in per.items()})
    loro = [(r, rnd != r, rnd == r) for r in ROUNDS]
    m2a = [("morning->afternoon", np.isin(rnd, MORNING), np.isin(rnd, AFTERNOON))]
    res["B_real_only"] = {}
    for fname, X in feats.items():
        for kind in ("rf", "hgb"):
            res["B_real_only"][f"{fname}/{kind}"] = dict(loro=evaluate(X, kind, loro), morning_to_afternoon=evaluate(X, kind, m2a))

    # ---- C. ESC-50 (clean features, 4 classes) + real, mic only ----
    d = np.load(ROOT / "data/features.npz", allow_pickle=True)
    from config import CLASSES
    inv = {v: k for k, v in TO_ESC.items()}
    esc_y = np.array([RCLS.index(inv[CLASSES[i]]) for i in d["y"]])
    extra = (d["X_aud"], esc_y)
    res["C_esc50_plus_real"] = {f"mic/{k}": dict(loro=evaluate(Xa, k, loro, extra), morning_to_afternoon=evaluate(Xa, k, m2a, extra)) for k in ("rf", "hgb")}

    (OUT / "results.json").write_text(json.dumps(res, indent=1, default=float))
    lines = [f"Real-data evaluation  data {data_hash}  {res['n_takes']} takes / {res['n_windows']} windows (1 s, 50% overlap, first 3 s dropped)",
             f"Clipped windows (>5% samples at rail): {res['clipped_windows_over_5pct']}",
             f"A zero-shot ESC-50 ensemble (4 classes, dig excluded): window acc {zs['window_acc']:.2f}, macro-F1 {zs['window_macro_f1']:.2f}, take acc {zs['take_acc']:.2f}, mean conf {zs['mean_confidence']:.2f}",
             f"   dig predicted as: " + ", ".join(f"{k} {v:.0%}" for k, v in zs['dig_predicted_as'].items()),
             "", f"{'model':22s} {'LORO win-acc':>12s} {'macroF1':>8s} {'take-acc':>9s} | {'AM->PM win-acc':>14s} {'macroF1':>8s} {'take-acc':>9s}"]
    for sec in ("B_real_only", "C_esc50_plus_real"):
        for k, v in res[sec].items():
            a, b = v["loro"]["overall"], v["morning_to_afternoon"]["overall"]
            tag = ("ESC+real " if sec.startswith("C") else "") + k
            lines.append(f"{tag:22s} {a['window_acc']:12.2f} {a['window_macro_f1']:8.2f} {a['take_acc']:9.2f} | {b['window_acc']:14.2f} {b['window_macro_f1']:8.2f} {b['take_acc']:9.2f}")
    lines.append("chance (5 classes, balanced) ~0.20; per-round LORO results in results.json")
    (OUT / "report.txt").write_text("\n".join(lines)); print("\n".join(lines))

if __name__ == "__main__":
    main()
