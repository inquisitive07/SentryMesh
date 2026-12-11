"""Phase 5d: YAMNet embeddings vs our MFCC features for the device mic model, same honest protocol as improve.py.

Both feature types are computed on the SAME audio: device windows (rounds R1, R4 = spot A; R5, R6 = spot B), ESC-50
clean windows (via 4 kHz) and, per training split, ESC-50 mixed with background from that split's TRAINING-round
noise takes (improve.mixed_features recipe, fixed seed per split, so MFCC and embeddings see identical mixes).
Variants: "real only" and "+ESC clean+mixed, real x3"; classifiers: HistGradientBoosting (improve.py settings) and
logistic regression (StandardScaler + LogisticRegression, sklearn default C=1, class_weight balanced, not tuned).
Splits: leave-one-round-out, spot A->B, spot B->A; 3-window causal smoothing; threat metrics as threat_eval.py.

Decision rule (declared before any embedding result was seen):
  primary embedding config = embed + logistic regression + "+ESC clean+mixed, real x3" (linear probe);
  baseline = MFCC + HGB + "+ESC clean+mixed, real x3" (the deployed recipe), from this same run.
  Deploy only if primary LORO smoothed window acc >= baseline + 0.05 AND primary spot A->B smoothed window acc
  >= baseline's. Other embedding configs are reported but do not decide (post-hoc, 4 candidates).

    python embed_eval.py extract   # features for all sets -> data/emb_cache/ (gitignored); YAMNet part is long
    python embed_eval.py eval      # classifiers on all splits -> outputs/real/embeddings.json, embeddings.md
"""
import json, sys, time
import numpy as np
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from sklearn.metrics import accuracy_score, f1_score, roc_auc_score
from config import ROOT
from features import acoustic_features
import real_eval as R, improve as I

CACHE = ROOT / "data" / "emb_cache"
OUT = ROOT / "outputs" / "real"
RCLS = R.RCLS
FEATS = ["mfcc", "embed"]
CLFS = ["hgb", "lr"]
VARIANTS = {"real only": dict(esc=False, w=1.0), "+ESC clean+mixed, real x3": dict(esc=True, w=3.0)}
PRIMARY = ("embed", "lr", "+ESC clean+mixed, real x3")
BASELINE = ("mfcc", "hgb", "+ESC clean+mixed, real x3")


def data():
    rows, h = R.load()
    y = np.array([RCLS.index(r["cls"]) for r in rows]); rnd = np.array([r["round"] for r in rows])
    takes = np.array([r["take"] for r in rows])
    splits = {"LORO": [(f"LORO_{r}", rnd != r, rnd == r) for r in R.ROUNDS],
              "spotA->B": [("AtoB", np.isin(rnd, R.MORNING), np.isin(rnd, R.AFTERNOON))],
              "spotB->A": [("BtoA", np.isin(rnd, R.AFTERNOON), np.isin(rnd, R.MORNING))]}
    return rows, h, y, takes, splits


def mixed_waves(clips, bg, level_pool, rng):
    """improve.mixed_features (n_aug=1), returning the mixed waveforms instead of their features"""
    W, yy = [], []
    for c, wins in clips:
        for w in wins:
            s = w - w.mean(); s = s / (np.sqrt(np.mean(s ** 2)) + 1e-9)
            b = bg[rng.integers(len(bg))]; b = b / (np.sqrt(np.mean(b ** 2)) + 1e-9)
            m = s * 10 ** (rng.uniform(0, 15) / 20) + b
            m = m / np.sqrt(np.mean(m ** 2)) * rng.choice(level_pool)
            W.append(np.clip(m, -0.95, 0.95).astype(np.float32)); yy.append(c)
    return W, np.array(yy)


def featurize(kind, wins, label):
    if kind == "mfcc":
        return np.array([acoustic_features(w) for w in wins], np.float32)
    import embeddings as E
    return E.embed_many(wins, label)


def path(kind, name, h):
    return CACHE / f"{kind}_{name}_{h}.npz"


def extract(kinds):
    CACHE.mkdir(parents=True, exist_ok=True)
    rows, h, y, takes, splits = data()
    clips = I.esc_clips()
    yesc = np.array([c for c, ws in clips for _ in ws])
    rms = np.array([np.sqrt(np.mean(r["mic"] ** 2)) for r in rows])
    sets = {"device": (lambda: ([r["mic"] for r in rows], y)),
            "esc": (lambda: ([w for _, ws in clips for w in ws], yesc))}
    for i, (name, tr, _) in enumerate(sp for v in splits.values() for sp in v):
        def mk(tr=tr, seed=1000 + i):
            bg = [rows[j]["mic"] for j in np.flatnonzero(tr & (y == RCLS.index("noise")))]   # TRAINING rounds only
            return mixed_waves(clips, bg, rms[tr], np.random.default_rng(seed))
        sets[f"mix_{name}"] = mk
    print(f"data {h}; device windows {len(y)}, ESC windows {len(yesc)}, sets {list(sets)}", flush=True)
    for kind in kinds:
        for name, make in sets.items():
            p = path(kind, name, h)
            if p.exists():
                print(f"cached {p.name}"); continue
            wins, yy = make(); t = time.time()
            X = featurize(kind, wins, f"{kind} {name}")
            np.savez_compressed(p, X=X, y=yy)
            print(f"{kind} {name}: {X.shape} in {time.time() - t:.0f} s", flush=True)


def load_set(kind, name, h):
    d = np.load(path(kind, name, h)); return d["X"], d["y"]


def make_clf(kind):
    if kind == "hgb":
        return HistGradientBoostingClassifier(max_iter=250, learning_rate=0.08, random_state=42, class_weight="balanced")
    return make_pipeline(StandardScaler(), LogisticRegression(max_iter=3000, class_weight="balanced"))


def fit(m, X, y, w):
    if hasattr(m, "steps"):
        return m.fit(X, y, logisticregression__sample_weight=w)
    return m.fit(X, y, sample_weight=w)


def threat_metrics(P, yy, tk):
    thr = yy != 0; score = 1 - P[:, 0]
    res = dict(auc=float(roc_auc_score(thr, score)))
    for t in (0.5, 0.7):
        pred = score >= t
        res[f"t{t}"] = dict(threat_windows_detected=float(np.mean(pred[thr])), noise_windows_flagged=float(np.mean(pred[~thr])))
    tt = sorted(set(tk)); pt = np.array([np.mean(score[tk == t] >= 0.5) >= 0.5 for t in tt])
    yt = np.array([t.split("_")[2] != "noise" for t in tt])
    res["take"] = dict(threat_detected=float(np.mean(pt[yt])), noise_flagged=float(np.mean(pt[~yt])),
                       n_threat=int(yt.sum()), n_noise=int((~yt).sum()))
    return res


def evaluate(only=None):
    rows, h, y, takes, splits = data()
    jp = OUT / "embeddings.json"
    res = json.loads(jp.read_text())["results"] if jp.exists() else {}
    if res and json.loads(jp.read_text()).get("data_hash") != h:
        res = {}
    for fk in FEATS:
        Xdev, ydev = load_set(fk, "device", h); assert (ydev == y).all()
        Xesc, yesc = load_set(fk, "esc", h)
        for ck in CLFS:
            for vn, v in VARIANTS.items():
                key = f"{fk} | {ck} | {vn}"
                if key in res or (only and only not in key):
                    continue
                res[key] = {}; t0 = time.time()
                for sn, sp in splits.items():
                    P = np.zeros((len(y), len(RCLS))); te_all = np.zeros(len(y), bool)
                    for name, tr, te in sp:
                        Xtr, ytr, wtr = Xdev[tr], y[tr], np.full(tr.sum(), v["w"])
                        if v["esc"]:
                            Xm, ym = load_set(fk, f"mix_{name}", h)
                            Xtr = np.vstack([Xtr, Xesc, Xm]); ytr = np.concatenate([ytr, yesc, ym])
                            wtr = np.concatenate([wtr, np.ones(len(yesc) + len(ym))])
                        m = fit(make_clf(ck), Xtr, ytr, wtr)
                        pr = np.zeros((te.sum(), len(RCLS))); pr[:, m.classes_] = m.predict_proba(Xdev[te])
                        P[te] = pr; te_all |= te
                    out = {}
                    for tag, PP in (("raw", P), ("smooth3", I.smooth(P, takes))):
                        p = PP.argmax(1)[te_all]; yy = y[te_all]
                        tt, tp = R.take_vote(p, takes[te_all])
                        out[tag] = dict(win_acc=float(accuracy_score(yy, p)), macro_f1=float(f1_score(yy, p, average="macro")),
                                        take_acc=float(np.mean([tp[i] == RCLS.index(tt[i].split("_")[2]) for i in range(len(tt))])))
                    out["threat_smooth3"] = threat_metrics(I.smooth(P, takes)[te_all], y[te_all], takes[te_all])
                    res[key][sn] = out
                    s = out["smooth3"]
                    print(f"{key:45s} {sn:9s} smooth3 {s['win_acc']:.3f}/{s['macro_f1']:.3f}/{s['take_acc']:.3f}"
                          f"  threat AUC {out['threat_smooth3']['auc']:.3f}", flush=True)
                print(f"  ({time.time() - t0:.0f} s)", flush=True)
                jp.write_text(json.dumps(dict(data_hash=h, results=res), indent=1))
    report(res, h)


def report(res, h):
    k = lambda t: " | ".join(t)
    base, prim = res.get(k(BASELINE)), res.get(k(PRIMARY))
    L = ["# Mic model: MFCC features vs YAMNet embeddings (Phase 5d)", "",
         f"Generated by `python embed_eval.py eval` (data hash {h}). Device windows: 3304 (56 takes, rounds R1, R4 = spot A;",
         "R5, R6 = spot B). Same audio for both feature types (identical ESC-50 mixes per split). 5 classes, chance ~0.20.",
         "MFCC = the 30 acoustic features of `features.py`; embed = YAMNet (TF Hub) [mean, std] over its 0.96 s frames,",
         "audio 4 kHz -> 16 kHz (no content above 2 kHz). Smoothing: causal mean over 3 windows of the same take.", "",
         "## 5-class results (smoothed: window acc / macro-F1 / take acc)", "",
         "| features | classifier | variant | LORO | spot A->B | spot B->A |", "|---|---|---|---|---|---|"]
    f3 = lambda s: f"{s['win_acc']:.2f} / {s['macro_f1']:.2f} / {s['take_acc']:.2f}"
    for key, r in res.items():
        if all(s in r for s in ("LORO", "spotA->B", "spotB->A")):
            L.append(f"| {' | '.join(key.split(' | '))} | {f3(r['LORO']['smooth3'])} | {f3(r['spotA->B']['smooth3'])} | {f3(r['spotB->A']['smooth3'])} |")
    L += ["", "## Threat vs no threat (threat = 1 - P(noise), smoothed): AUC; windows detected / noise flagged at 0.5; takes",
          "", "| features | classifier | variant | LORO AUC | LORO @0.5 | LORO takes | A->B AUC | A->B @0.5 | B->A AUC |",
          "|---|---|---|---|---|---|---|---|---|"]
    for key, r in res.items():
        if all(s in r for s in ("LORO", "spotA->B", "spotB->A")):
            t = {s: r[s]["threat_smooth3"] for s in r}
            w = lambda x: f"{x['t0.5']['threat_windows_detected']:.2f} / {x['t0.5']['noise_windows_flagged']:.2f}"
            L.append(f"| {' | '.join(key.split(' | '))} | {t['LORO']['auc']:.2f} | {w(t['LORO'])} | "
                     f"{t['LORO']['take']['threat_detected']:.2f} / {t['LORO']['take']['noise_flagged']:.2f} | "
                     f"{t['spotA->B']['auc']:.2f} | {w(t['spotA->B'])} | {t['spotB->A']['auc']:.2f} |")
    L += ["", "## Decision (rule declared before the run)", "",
          f"Primary embedding config: {k(PRIMARY)}. Baseline: {k(BASELINE)} (deployed recipe, this run).",
          "Deploy only if primary LORO smoothed window acc >= baseline + 0.05 AND primary spot A->B smoothed window acc >= baseline's.", ""]
    if base and prim:
        dl = prim["LORO"]["smooth3"]["win_acc"] - base["LORO"]["smooth3"]["win_acc"]
        da = prim["spotA->B"]["smooth3"]["win_acc"] - base["spotA->B"]["smooth3"]["win_acc"]
        ok = dl >= 0.05 and da >= 0
        L += [f"- LORO: {prim['LORO']['smooth3']['win_acc']:.3f} vs {base['LORO']['smooth3']['win_acc']:.3f} (delta {dl:+.3f}, need >= +0.050)",
              f"- spot A->B: {prim['spotA->B']['smooth3']['win_acc']:.3f} vs {base['spotA->B']['smooth3']['win_acc']:.3f} (delta {da:+.3f}, need >= 0)",
              f"- **Result: {'DEPLOY embeddings (bridge --features embed)' if ok else 'KEEP MFCC'}**"]
        others = [kk for kk in res if kk.startswith("embed") and kk != k(PRIMARY) and all(s in res[kk] for s in ("LORO", "spotA->B"))
                  and res[kk]["LORO"]["smooth3"]["win_acc"] - base["LORO"]["smooth3"]["win_acc"] >= 0.05
                  and res[kk]["spotA->B"]["smooth3"]["win_acc"] >= base["spotA->B"]["smooth3"]["win_acc"]]
        L.append(f"- Other embedding configs that would also pass (post-hoc, not used for the decision): {', '.join(others) or 'none'}")
    else:
        L.append("- incomplete: run `python embed_eval.py eval` to the end")
    ref = json.loads((OUT / "improve.json").read_text())["results"]["+ESC clean+mixed, real x3"]
    L += ["", f"Reference: the deployed model card (improve.py, earlier run, different random mixes): LORO "
          f"{f3(ref['LORO']['smooth3'])}, A->B {f3(ref['spotA->B']['smooth3'])}, B->A {f3(ref['spotB->A']['smooth3'])}.", ""]
    (OUT / "embeddings.md").write_text("\n".join(L), encoding="utf-8")
    print("\n".join(L[-12:]))


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "extract":
        extract([k for k in FEATS if len(sys.argv) < 3 or k in sys.argv[2:]])
    elif cmd == "eval":
        evaluate(sys.argv[2] if len(sys.argv) > 2 else None)
    else:
        print(__doc__)
