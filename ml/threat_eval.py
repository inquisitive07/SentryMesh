"""Threat vs no-threat from the device model's class probabilities (threat score = 1 - P(normal_noise)).
Same recipe and splits as improve.py ('+ESC clean+mixed, real x3', leave-one-round-out and spot A<->B), 3-window smoothing."""
import json, numpy as np
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.metrics import roc_auc_score
from features import acoustic_features
import real_eval as R, improve as I

def main():
    rng = np.random.default_rng(0)
    rows, h = R.load()
    y = np.array([R.RCLS.index(r["cls"]) for r in rows]); rnd = np.array([r["round"] for r in rows])
    takes = np.array([r["take"] for r in rows])
    X = np.array([acoustic_features(r["mic"]) for r in rows]); rms = np.array([np.sqrt(np.mean(r["mic"] ** 2)) for r in rows])
    clips = I.esc_clips()
    Xc = np.array([acoustic_features(w) for _, ws in clips for w in ws]); yc = np.array([c for c, ws in clips for _ in ws])
    splits = {"LORO": [(r, rnd != r, rnd == r) for r in R.ROUNDS],
              "spotA->B": [("", np.isin(rnd, R.MORNING), np.isin(rnd, R.AFTERNOON))],
              "spotB->A": [("", np.isin(rnd, R.AFTERNOON), np.isin(rnd, R.MORNING))]}
    out, saved = {}, {}
    for sn, sp in splits.items():
        P = np.zeros((len(y), 5)); te_all = np.zeros(len(y), bool)
        for _, tr, te in sp:
            bg = [rows[i]["mic"] for i in np.flatnonzero(tr & (y == 0))]
            Xm, ym = I.mixed_features(clips, bg, rms[tr], rng, 1)
            Xtr = np.vstack([X[tr], Xc, Xm]); ytr = np.concatenate([y[tr], yc, ym])
            w = np.concatenate([np.full(tr.sum(), 3.0), np.ones(len(yc) + len(ym))])
            m = HistGradientBoostingClassifier(max_iter=250, learning_rate=0.08, random_state=42, class_weight="balanced").fit(Xtr, ytr, sample_weight=w)
            P[te] = m.predict_proba(X[te]); te_all |= te
        P = I.smooth(P, takes)[te_all]; yy = y[te_all]; tk = takes[te_all]
        thr_true = yy != 0; score = 1 - P[:, 0]
        res = dict(auc=roc_auc_score(thr_true, score))
        for t in (0.5, 0.6, 0.7):
            pred = score >= t
            res[f"t{t}"] = dict(win_acc=float(np.mean(pred == thr_true)),
                                threat_windows_detected=float(np.mean(pred[thr_true])),
                                noise_windows_false=float(np.mean(pred[~thr_true])))
        # per take: threat if >= 50% of windows flagged (t=0.5)
        tt = sorted(set(tk)); pt = np.array([np.mean(score[tk == t] >= 0.5) >= 0.5 for t in tt]); yt = np.array([not t.split("_")[2] == "noise" for t in tt])
        res["take"] = dict(acc=float(np.mean(pt == yt)), threat_takes_detected=float(np.mean(pt[yt])), noise_takes_false=float(np.mean(pt[~yt])),
                           n_threat=int(yt.sum()), n_noise=int((~yt).sum()))
        out[sn] = res
        saved[sn] = dict(score=score, y=yy, takes=tk)
        print(sn, json.dumps(res, indent=None))
    json.dump(dict(data_hash=h, results=out), open("outputs/real/threat.json", "w"), indent=1)
    # held-out smoothed scores per split (for the report figures, make_figures_report.py)
    np.savez_compressed("outputs/real/threat_scores.npz", data_hash=h,
                        **{f"{sn}__{k}": v for sn, d in saved.items() for k, v in d.items()})

if __name__ == "__main__":
    main()
