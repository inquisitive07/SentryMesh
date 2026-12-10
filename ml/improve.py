"""Phase 5b: improve the mic model on the device-recorded data (honest splits by round / spot).
Variants: real-only; + ESC-50 clean; + ESC-50 mixed with background from TRAINING-round noise takes
(at random SNR, scaled to the real ADC level, clipped like the ADC); real-sample weighting; 3-window smoothing.
    python improve.py -> outputs/real/improve.json, improve.txt
"""
import csv, json
import numpy as np, soundfile as sf
from scipy.signal import resample_poly
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.metrics import accuracy_score, f1_score
from config import ESC50_DIR, ESC50_MAP, FS, WIN, HOP, ROOT
from features import acoustic_features
import real_eval as R

RCLS = R.RCLS; TO_R = {v: k for k, v in R.TO_ESC.items()}
OUT = ROOT / "outputs" / "real"

def esc_clips():
    out = []
    for row in csv.DictReader(open(ESC50_DIR / "meta" / "esc50.csv")):
        if row["category"] in ESC50_MAP:
            x, sr = sf.read(ESC50_DIR / "audio" / row["filename"], dtype="float32")
            x = resample_poly(x, FS, sr).astype(np.float32)
            wins = [x[s:s + WIN] for s in range(0, len(x) - WIN + 1, HOP)]
            r = np.array([np.sqrt(np.mean(w ** 2)) for w in wins])
            wins = [w for w, q in zip(wins, r) if q >= max(1e-4, 0.1 * r.max())]   # drop silent windows
            out.append((RCLS.index(TO_R[ESC50_MAP[row["category"]]]), wins))
    return out

def mixed_features(clips, bg, level_pool, rng, n_aug):
    X, y = [], []
    for c, wins in clips:
        for w in wins:
            for _ in range(n_aug):
                s = w - w.mean(); s = s / (np.sqrt(np.mean(s ** 2)) + 1e-9)
                b = bg[rng.integers(len(bg))]; b = b / (np.sqrt(np.mean(b ** 2)) + 1e-9)
                snr = rng.uniform(0, 15)
                m = s * 10 ** (snr / 20) + b
                m = m / np.sqrt(np.mean(m ** 2)) * rng.choice(level_pool)
                m = np.clip(m, -0.95, 0.95)
                X.append(acoustic_features(m)); y.append(c)
    return np.array(X), np.array(y)

def smooth(P, takes, k=3):
    """causal mean of class probabilities over the last k windows of the same take (what the alert gate sees)"""
    S = P.copy()
    for t in np.unique(takes):
        idx = np.flatnonzero(takes == t)
        for j, i in enumerate(idx):
            S[i] = P[idx[max(0, j - k + 1):j + 1]].mean(0)
    return S

def main():
    rng = np.random.default_rng(0)
    rows, h = R.load()
    y = np.array([RCLS.index(r["cls"]) for r in rows]); rnd = np.array([r["round"] for r in rows])
    takes = np.array([r["take"] for r in rows])
    X = np.array([acoustic_features(r["mic"]) for r in rows])
    rms = np.array([np.sqrt(np.mean(r["mic"] ** 2)) for r in rows])
    clips = esc_clips()
    Xesc = np.array([acoustic_features(w) for _, ws in clips for w in ws]); yesc = np.array([c for c, ws in clips for _ in ws])
    print(f"data {h}; ESC windows {len(yesc)}")
    splits = {"LORO": [(r, rnd != r, rnd == r) for r in R.ROUNDS],
              "spotA->B": [("A->B", np.isin(rnd, R.MORNING), np.isin(rnd, R.AFTERNOON))],
              "spotB->A": [("B->A", np.isin(rnd, R.AFTERNOON), np.isin(rnd, R.MORNING))]}
    variants = {"real only": dict(esc=None), "+ESC clean": dict(esc="clean", w=1),
                "+ESC mixed": dict(esc="mixed", w=1), "+ESC mixed, real x3": dict(esc="mixed", w=3),
                "+ESC clean+mixed, real x3": dict(esc="both", w=3)}
    res = {}
    for vn, v in variants.items():
        res[vn] = {}
        for sn, sp in splits.items():
            P = np.zeros((len(y), len(RCLS))); te_all = np.zeros(len(y), bool)
            for _, tr, te in sp:
                Xtr, ytr, wtr = X[tr], y[tr], np.full(tr.sum(), float(v.get("w", 1)))
                if v["esc"]:
                    parts = []
                    if v["esc"] in ("clean", "both"): parts.append((Xesc, yesc))
                    if v["esc"] in ("mixed", "both"):
                        bg_idx = np.flatnonzero(tr & (y == RCLS.index("noise")))      # background from TRAINING rounds only
                        bg = [rows[i]["mic"] for i in bg_idx]
                        parts.append(mixed_features(clips, bg, rms[tr], rng, 1))
                    for Xe, ye in parts:
                        Xtr = np.vstack([Xtr, Xe]); ytr = np.concatenate([ytr, ye]); wtr = np.concatenate([wtr, np.ones(len(ye))])
                m = HistGradientBoostingClassifier(max_iter=250, learning_rate=0.08, random_state=42, class_weight="balanced")
                m.fit(Xtr, ytr, sample_weight=wtr)
                pr = np.zeros((te.sum(), len(RCLS))); pr[:, m.classes_] = m.predict_proba(X[te])
                P[te] = pr; te_all |= te
            out = {}
            for tag, PP in (("raw", P), ("smooth3", smooth(P, takes))):
                p = PP.argmax(1)[te_all]; yy = y[te_all]
                tt, tp = R.take_vote(PP.argmax(1)[te_all], takes[te_all])
                out[tag] = dict(win_acc=accuracy_score(yy, p), macro_f1=f1_score(yy, p, average="macro"),
                                take_acc=float(np.mean([tp[i] == RCLS.index(tt[i].split("_")[2]) for i in range(len(tt))])))
            res[vn][sn] = out
            print(f"{vn:28s} {sn:9s} raw {out['raw']['win_acc']:.2f}/{out['raw']['macro_f1']:.2f}/{out['raw']['take_acc']:.2f}"
                  f"  smooth3 {out['smooth3']['win_acc']:.2f}/{out['smooth3']['macro_f1']:.2f}/{out['smooth3']['take_acc']:.2f}", flush=True)
    (OUT / "improve.json").write_text(json.dumps(dict(data_hash=h, results=res), indent=1))

if __name__ == "__main__":
    main()
