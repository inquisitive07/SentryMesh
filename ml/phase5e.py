"""Phase 5e: event-level decisions, 4-class grouping, abstention, and one augmentation recipe (no new data).
Plan (declared before any run): outputs/real/phase5e_plan.md.
    python phase5e.py eval    -> outputs/real/phase5e.json, phase5e.md (current vs new recipe, same splits)
    python phase5e.py train   -> models/acoustic_device_v2.joblib + card (only if the declared rule passed)
"""
import json, sys, time
import numpy as np
from scipy.io import wavfile
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.metrics import accuracy_score, f1_score, roc_auc_score
from config import FS, WIN, HOP, ROOT
from features import acoustic_features
import real_eval as R, improve as I

OUT = ROOT / "outputs" / "real"
RCLS = R.RCLS                                    # noise, walk, dig, cut, vehicle
GROUPS = ["background", "person", "tool", "vehicle"]
GROUP_OF = {"noise": "background", "walk": "person", "dig": "tool", "cut": "tool", "vehicle": "vehicle"}
# the same grouping on the model's class codes (bridge)
GROUP_OF_CODE = {"normal_noise": "background", "walk_run": "person", "digging": "tool", "climbing_cutting": "tool",
                 "vehicle": "vehicle"}
EVENT_WINDOWS = 9        # 5 s at 50% overlap
ABSTAIN = 0.6
N_AUG = 2


# ---------- decision helpers (tested in test_phase5e.py, used by the bridge) ----------
def event_average(P, takes, k=EVENT_WINDOWS):
    """Causal mean of class probabilities over the last k windows of the same take (fewer at a take's start)."""
    P = np.asarray(P, float); takes = np.asarray(takes); S = np.empty_like(P)
    for t in np.unique(takes):
        idx = np.flatnonzero(takes == t)
        c = np.cumsum(np.vstack([np.zeros(P.shape[1]), P[idx]]), axis=0)
        for j, i in enumerate(idx):
            lo = max(0, j - k + 1)
            S[i] = (c[j + 1] - c[lo]) / (j + 1 - lo)
    return S


def group_matrix(classes, group_of=GROUP_OF):
    """(n_classes, 4) 0/1 matrix: P @ M = grouped probabilities."""
    M = np.zeros((len(classes), len(GROUPS)))
    for i, c in enumerate(classes):
        M[i, GROUPS.index(group_of[c])] = 1.0
    return M


def group4(P, classes=RCLS, group_of=GROUP_OF):
    """Sum the class probabilities within each group (background, person, tool, vehicle)."""
    return np.asarray(P, float) @ group_matrix(classes, group_of)


def abstain(P, thr=ABSTAIN):
    """(prediction, answered): answered = top probability >= thr."""
    P = np.asarray(P, float)
    return P.argmax(-1), P.max(-1) >= thr


# ---------- data ----------
def load_takes():
    """Rows as real_eval.load() plus, per row, its take's raw mic signal (counts) and window start."""
    rows, h = R.load()
    sig = {}
    for r in R.ROUNDS:
        for f in sorted((R.REAL / r).glob("*.wav")):
            _, x = wavfile.read(f)
            sig[f"{r}/{f.stem}"] = x[R.QUIET_S * FS:, 0].astype(np.float32)
    k = {}
    for row in rows:
        j = k.get(row["take"], 0); k[row["take"]] = j + 1
        row["start"] = j * HOP
        s = sig[row["take"]][row["start"]:row["start"] + WIN]
        assert np.allclose((s - s.mean()) / 2048.0, row["mic"], atol=1e-5)
    return rows, sig, h


def augment_window(row, sig, noise_pool, rng):
    """One augmented copy of a device window: shift, speed, gain, and (p=0.5) noise mixing at 5-20 dB SNR."""
    x = sig[row["take"]]
    speed = rng.uniform(-0.05, 0.05)
    L = int(round(WIN * (1 + speed)))
    start = row["start"] + int(round(rng.uniform(-0.5, 0.5) * FS))
    start = int(np.clip(start, 0, max(0, len(x) - L)))
    seg = x[start:start + L]
    if len(seg) < L:
        seg = np.pad(seg, (0, L - len(seg)), mode="edge")
    w = np.interp(np.linspace(0, L - 1, WIN), np.arange(L), seg).astype(np.float32)
    w = (w - w.mean()) / 2048.0
    if rng.random() < 0.5 and len(noise_pool):
        n = noise_pool[rng.integers(len(noise_pool))]
        snr = rng.uniform(5, 20)
        w = w + n * (np.sqrt(np.mean(w ** 2)) / (np.sqrt(np.mean(n ** 2)) + 1e-9)) * 10 ** (-snr / 20)
    w = w * 10 ** (rng.uniform(-6, 6) / 20)
    return np.clip(w, -1.0, 1.0)


def augmented_features(rows, idx, sig, noise_idx, rng, n_aug=N_AUG):
    X, y = [], []
    for i in idx:
        pool = [rows[j]["mic"] for j in noise_idx if j != i]
        for _ in range(n_aug):
            X.append(acoustic_features(augment_window(rows[i], sig, pool, rng))); y.append(RCLS.index(rows[i]["cls"]))
    return np.array(X), np.array(y)


def hgb():
    return HistGradientBoostingClassifier(max_iter=250, learning_rate=0.08, random_state=42, class_weight="balanced")


# ---------- metrics ----------
def scores(P, y, takes, group_of=GROUP_OF):
    out = {}
    for lvl, PP in (("window", I.smooth(P, takes, 3)), ("event", event_average(P, takes))):
        G = group4(PP); yg = np.array([GROUPS.index(group_of[RCLS[k]]) for k in y])
        p5, p4 = PP.argmax(1), G.argmax(1)
        d = {"5": dict(acc=accuracy_score(y, p5), f1=f1_score(y, p5, average="macro", labels=range(5))),
             "4": dict(acc=accuracy_score(yg, p4), f1=f1_score(yg, p4, average="macro", labels=range(4))),
             "threat_auc": roc_auc_score(y != 0, 1 - PP[:, 0])}
        for tag, Q, yy in (("5", PP, y), ("4", G, yg)):
            pr, ans = abstain(Q)
            d[tag]["answered"] = float(ans.mean())
            d[tag]["acc_answered"] = float(np.mean(pr[ans] == yy[ans])) if ans.any() else None
        out[lvl] = d
    return out


def evaluate(spot_only=False):
    """spot_only: re-run only A->B / B->A and merge them into the existing phase5e.json (LORO kept). The LORO folds'
    random draws are replayed with the feature extraction stubbed out, so the spot folds get exactly the ESC mixes
    and augmentations of a full run."""
    global acoustic_features
    t0 = time.time()
    if spot_only:
        prev = json.loads((OUT / "phase5e.json").read_text())
    rows, sig, h = load_takes()
    y = np.array([RCLS.index(r["cls"]) for r in rows]); rnd = np.array([r["round"] for r in rows])
    takes = np.array([r["take"] for r in rows])
    X = np.array([acoustic_features(r["mic"]) for r in rows]); rms = np.array([np.sqrt(np.mean(r["mic"] ** 2)) for r in rows])
    clips = I.esc_clips()
    Xc = np.array([acoustic_features(w) for _, ws in clips for w in ws]); yc = np.array([c for c, ws in clips for _ in ws])
    print(f"data {h}: {len(y)} windows; ESC {len(yc)}; {time.time() - t0:.0f} s", flush=True)
    splits = {"LORO": [(r, rnd != r, rnd == r) for r in R.ROUNDS],
              "A->B": [("A->B", np.isin(rnd, R.MORNING), np.isin(rnd, R.AFTERNOON))],
              "B->A": [("B->A", np.isin(rnd, R.AFTERNOON), np.isin(rnd, R.MORNING))]}
    rng_mix, rng_aug = np.random.default_rng(0), np.random.default_rng(1)
    P = {rc: {sn: np.zeros((len(y), 5)) for sn in splits} for rc in ("current", "new")}
    te_all = {sn: np.zeros(len(y), bool) for sn in splits}      # score held-out windows only (as embed_eval.py)
    per_fold = {rc: {} for rc in P}
    real_feat = acoustic_features
    for sn, sp in splits.items():
        skip = spot_only and sn == "LORO"
        for fold, tr, te in sp:
            noise_idx = np.flatnonzero(tr & (y == 0))                      # training rounds only
            if skip:     # replay the rng draws only (features stubbed; no fit)
                acoustic_features = I.acoustic_features = lambda w: np.zeros(30)
            try:
                Xm, ym = I.mixed_features(clips, [rows[i]["mic"] for i in noise_idx], rms[tr], rng_mix, 1)
                Xa, ya = augmented_features(rows, np.flatnonzero(tr), sig, noise_idx, rng_aug)
            finally:
                acoustic_features = I.acoustic_features = real_feat
            if skip:
                continue
            te_all[sn] |= te
            base = (np.vstack([X[tr], Xc, Xm]), np.concatenate([y[tr], yc, ym]),
                    np.concatenate([np.full(tr.sum(), 3.0), np.ones(len(yc) + len(ym))]))
            for rc in P:
                Xtr, ytr, w = base
                if rc == "new":
                    Xtr, ytr, w = np.vstack([Xtr, Xa]), np.concatenate([ytr, ya]), np.concatenate([w, np.ones(len(ya))])
                m = hgb().fit(Xtr, ytr, sample_weight=w)
                pr = np.zeros((te.sum(), 5)); pr[:, m.classes_] = m.predict_proba(X[te]); P[rc][sn][te] = pr
                if sn == "LORO":
                    per_fold[rc][fold] = scores(pr, y[te], takes[te])["event"]["4"]["acc"]
            print(f"{sn} {fold} done ({len(ya)} aug windows), {time.time() - t0:.0f} s", flush=True)
    res = {rc: {sn: scores(P[rc][sn][te_all[sn]], y[te_all[sn]], takes[te_all[sn]])
                for sn in splits if te_all[sn].any()} for rc in P}
    if spot_only:
        for rc in P:
            res[rc] = {"LORO": prev["results"][rc]["LORO"], **res[rc]}
        per_fold = prev["loro_event4_per_fold"]
    d_loro = res["new"]["LORO"]["event"]["4"]["acc"] - res["current"]["LORO"]["event"]["4"]["acc"]
    d_ab = res["new"]["A->B"]["event"]["4"]["acc"] - res["current"]["A->B"]["event"]["4"]["acc"]
    deploy = bool(d_loro >= 0.03 and d_ab >= 0)
    out = dict(data_hash=h, n_windows=len(y), n_aug_per_window=N_AUG, results=res, loro_event4_per_fold=per_fold,
               rule=dict(delta_loro_event4=d_loro, delta_AB_event4=d_ab, deploy=deploy), runtime_s=time.time() - t0)
    (OUT / "phase5e.json").write_text(json.dumps(out, indent=1, default=float))
    report(out)
    print(f"rule: LORO event 4-class delta {d_loro:+.3f} (need >= +0.03), A->B delta {d_ab:+.3f} (need >= 0) -> "
          f"{'DEPLOY v2' if deploy else 'keep v1'}; {time.time() - t0:.0f} s")
    return out


def report(out=None):
    """Tables of outputs/real/phase5e.md (numbers only, from phase5e.json); the summary is written below them."""
    out = out or json.loads((OUT / "phase5e.json").read_text())
    res, S = out["results"], ["LORO", "A->B", "B->A"]
    f = lambda d: f"{d['acc']:.2f} / {d['f1']:.2f}"
    L = [f"# Phase 5e results (data {out['data_hash']}, {out['n_windows']} windows; plan: phase5e_plan.md)", "",
         "## Accuracy / macro-F1 (held-out; window = 3-window smoothing, event = 5 s mean of 9 windows)", "",
         "| recipe | classes | " + " | ".join(f"{s} window | {s} 5 s event" for s in S) + " |",
         "|---|---|" + "---|" * 6]
    for rc in res:
        for c in ("5", "4"):
            L.append(f"| {rc} | {c} | " + " | ".join(f"{f(res[rc][s]['window'][c])} | {f(res[rc][s]['event'][c])}" for s in S) + " |")
    L += ["", "## Threat vs no-threat AUC (score = 1 - P(noise)): window / 5 s event", "",
          "| recipe | " + " | ".join(S) + " |", "|---|" + "---|" * 3]
    for rc in res:
        L.append(f"| {rc} | " + " | ".join(f"{res[rc][s]['window']['threat_auc']:.2f} / {res[rc][s]['event']['threat_auc']:.2f}" for s in S) + " |")
    L += ["", f"## Abstention on the 5 s event (top probability >= {ABSTAIN}): share answered / accuracy on answered", "",
          "| recipe | classes | " + " | ".join(S) + " |", "|---|---|" + "---|" * 3]
    for rc in res:
        for c in ("5", "4"):
            L.append(f"| {rc} | {c} | " + " | ".join(f"{res[rc][s]['event'][c]['answered']:.2f} / {res[rc][s]['event'][c]['acc_answered']:.2f}" for s in S) + " |")
    pf = out["loro_event4_per_fold"]
    r = out["rule"]
    L += ["", "LORO 5 s event 4-class accuracy per held-out round: " +
          "; ".join(f"{rc} " + ", ".join(f"{k} {v:.2f}" for k, v in pf[rc].items()) for rc in pf), "",
          f"## Declared rule: LORO 5 s event 4-class delta {r['delta_loro_event4']:+.3f} (need >= +0.03), "
          f"A->B delta {r['delta_AB_event4']:+.3f} (need >= 0) -> **{'deploy v2' if r['deploy'] else 'keep v1'}**", ""]
    (OUT / "phase5e.md").write_text("\n".join(L), encoding="utf-8")


def train():
    """Final v2: the 'new' recipe on all device data (noise pool = all rounds)."""
    ev = json.loads((OUT / "phase5e.json").read_text())
    if not ev["rule"]["deploy"]:
        sys.exit("declared rule did not pass: v2 is not trained (see outputs/real/phase5e.md)")
    rng_mix, rng_aug = np.random.default_rng(0), np.random.default_rng(1)
    rows, sig, h = load_takes()
    y = np.array([RCLS.index(r["cls"]) for r in rows])
    X = np.array([acoustic_features(r["mic"]) for r in rows]); rms = np.array([np.sqrt(np.mean(r["mic"] ** 2)) for r in rows])
    clips = I.esc_clips()
    Xc = np.array([acoustic_features(w) for _, ws in clips for w in ws]); yc = np.array([c for c, ws in clips for _ in ws])
    noise_idx = np.flatnonzero(y == 0)
    Xm, ym = I.mixed_features(clips, [rows[i]["mic"] for i in noise_idx], rms, rng_mix, 1)
    Xa, ya = augmented_features(rows, np.arange(len(y)), sig, noise_idx, rng_aug)
    Xtr = np.vstack([X, Xc, Xm, Xa]); ytr = np.concatenate([y, yc, ym, ya])
    w = np.concatenate([np.full(len(y), 3.0), np.ones(len(yc) + len(ym) + len(ya))])
    m = hgb().fit(Xtr, ytr, sample_weight=w)
    import joblib
    from train_device import CODES
    r = ev["results"]["new"]
    card = dict(name="acoustic_device_v2", data_hash=h, n_device_windows=len(y), n_augmented_windows=len(ya),
                n_esc_windows=len(yc) + len(ym), classes=[CODES[c] for c in RCLS], smoothing_windows=3,
                event_windows=EVENT_WINDOWS, groups=GROUP_OF_CODE, abstain_below=ABSTAIN,
                recipe="v1 recipe + 2 augmented copies per device window (shift +-0.5 s, speed +-5%, gain +-6 dB, "
                       "p=0.5 noise mix at 5-20 dB SNR)",
                held_out={sn: r[sn] for sn in r}, plan="outputs/real/phase5e_plan.md",
                note="Held-out numbers from phase5e.py eval (LORO, spot A<->B). ml/real/ was already used in earlier "
                     "experiments (Phases 5a-5d), so they are not a fresh test.")
    joblib.dump(dict(model=m, classes=card["classes"], card=card), ROOT / "models/acoustic_device_v2.joblib", compress=3)
    (ROOT / "models/acoustic_device_v2_card.json").write_text(json.dumps(card, indent=1, default=float))
    print("saved models/acoustic_device_v2.joblib")


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "eval"
    if cmd == "eval":
        evaluate(spot_only="--spot-only" in sys.argv)
    else:
        {"train": train, "report": report}[cmd]()
