"""Phase 5c: the device mic model's MEASURED confusion matrix, for the simulator's node classifier.

    python -m evaluation.measured_confusion build   (from simulation/; needs ml/'s deps: sklearn, soundfile, scipy)
        -> evaluation/measured_confusion.yaml

Source: ml/improve.py, variant "+ESC clean+mixed, real x3" (= the deployed acoustic_device model's recipe),
leave-one-round-out (R1, R4, R5, R6; each window predicted by a model that never saw its round), 3-window causal
smoothing (what the bridge's alert gate sees). improve.json stores only summary scores, so this re-runs improve.main()
unchanged (same RNG stream: all variants in order), captures the predictions and checks that the window accuracy
is within TOL of the stored value before writing anything (the ESC-mixing augmentation is not bit-reproducible
across platforms: improve.json was made on Linux; "real only" and "+ESC clean" reproduce exactly). The matrix uses
the RE-RUN predictions; both accuracies (improve.json reference and re-run) are recorded in the yaml. ml/ is not modified; improve.json is not rewritten.

Class mapping (ml real_eval.RCLS -> simulator classes; one to one):
    noise -> normal_noise, walk -> walk_run, dig -> digging, cut -> climbing_cutting, vehicle -> vehicle
"cut" recordings are cutting only (no climbing was recorded), so the climbing_cutting row is a cutting row.
Rows = true class, P(predicted | true), each row normalised over that class's held-out windows.
"""
from __future__ import annotations

import json
import platform
import sys
from pathlib import Path

import numpy as np
import yaml

SIM_DIR = Path(__file__).resolve().parent.parent
ML_DIR = SIM_DIR.parent / "ml"
OUT = Path(__file__).resolve().parent / "measured_confusion.yaml"
TOL = 0.03            # max |re-run - improve.json| window accuracy (raw and smooth3)
VARIANT, SPLIT, SMOOTH = "+ESC clean+mixed, real x3", "LORO", "smooth3"
TO_SIM = {"noise": "normal_noise", "walk": "walk_run", "dig": "digging", "cut": "climbing_cutting",
          "vehicle": "vehicle"}


def load(path: Path | None = None) -> dict:
    """{true sim class: [P(pred) in sim `classes` order]} from measured_confusion.yaml."""
    path = Path(path or OUT)
    if not path.exists():
        raise FileNotFoundError(f"{path} missing: run python -m evaluation.measured_confusion build")
    with open(path, encoding="utf-8") as f:
        d = yaml.safe_load(f)
    return {k: [float(x) for x in v] for k, v in d["confusion"].items()}


def file_hash(path: Path | None = None) -> str:
    import hashlib
    load(path)                                  # same error if the file is missing
    return hashlib.sha256(Path(path or OUT).read_bytes()).hexdigest()[:8]


def build():
    sys.path.insert(0, str(ML_DIR))
    import improve as I        # noqa: E402  (ml/)
    import real_eval as R      # noqa: E402

    captured = []
    orig_smooth = I.smooth

    def smooth_capture(P, takes, k=3):
        S = orig_smooth(P, takes, k)
        captured.append((P.copy(), S.copy()))
        return S

    stored = json.loads((ML_DIR / "outputs" / "real" / "improve.json").read_text())
    I.smooth = smooth_capture
    I.OUT = Path(__file__).resolve().parent / "_improve_rerun"     # keep ml/outputs/real/improve.json untouched
    I.OUT.mkdir(exist_ok=True)
    I.main()
    rerun = json.loads((I.OUT / "improve.json").read_text())
    (I.OUT / "improve.json").unlink()
    I.OUT.rmdir()

    variants = list(stored["results"])
    splits = list(stored["results"][VARIANT])
    idx = variants.index(VARIANT) * len(splits) + splits.index(SPLIT)
    P, S = captured[idx]
    rows, h = R.load()
    y = np.array([R.RCLS.index(r["cls"]) for r in rows])
    assert h == stored["data_hash"], f"recordings changed: {h} != {stored['data_hash']}"
    assert (P.sum(1) > 0).all(), "LORO must predict every window"
    check = {}
    for tag, PP in (("raw", P), ("smooth3", S)):
        got = float(np.mean(PP.argmax(1) == y))
        ref = float(stored["results"][VARIANT][SPLIT][tag]["win_acc"])
        assert abs(got - float(rerun["results"][VARIANT][SPLIT][tag]["win_acc"])) < 1e-9   # captured = re-run's own
        check[tag] = {"improve_json": round(ref, 4), "rerun": round(got, 4)}
        print(f"  {SPLIT} {tag:7s} window accuracy: improve.json {ref:.4f}, re-run {got:.4f}, diff {got - ref:+.4f}")
    bad = {t: v for t, v in check.items() if abs(v["rerun"] - v["improve_json"]) > TOL}
    assert not bad, f"re-run differs from improve.json by more than {TOL}: {bad}"

    with open(SIM_DIR / "config.yaml", encoding="utf-8") as f:
        sim_classes = yaml.safe_load(f)["classifier"]["classes"]
    pred = S.argmax(1)
    n = len(R.RCLS)
    counts = np.zeros((n, n), int)
    for t, p in zip(y, pred):
        counts[t, p] += 1
    order = [R.RCLS.index(next(k for k, v in TO_SIM.items() if v == c)) for c in sim_classes]   # sim order
    cm = counts[np.ix_(order, order)]
    probs = {}
    for i, c in enumerate(sim_classes):
        row = cm[i] / cm[i].sum()
        r6 = [round(float(x), 6) for x in row]
        r6[int(np.argmax(r6))] += round(1.0 - sum(r6), 6)          # exact sum 1 after rounding
        probs[c] = [round(x, 6) for x in r6]
    acc = float(np.trace(cm) / cm.sum())

    head = [f"# MEASURED confusion matrix of the device mic model (Phase 5c). Generated by",
            f"#   python -m evaluation.measured_confusion build   -- do not edit by hand.",
            f"# Source: ml/improve.py variant '{VARIANT}' (the deployed acoustic_device recipe), {SPLIT}",
            f"# (leave-one-round-out over R1,R4,R5,R6), {SMOOTH} (3-window causal smoothing), recordings {h}.",
            f"# Window accuracy: re-run {check['raw']['rerun']:.4f} raw / {check['smooth3']['rerun']:.4f} smooth3 vs "
            f"improve.json {check['raw']['improve_json']:.4f} / {check['smooth3']['improve_json']:.4f}",
            f"# (tolerance {TOL}; ESC-mixing augmentation differs across platforms). Matrix = re-run predictions.",
            "# Mapping ml -> sim: " + ", ".join(f"{k} -> {v}" for k, v in TO_SIM.items()) + ".",
            "# climbing_cutting row = cutting recordings only (no climbing recorded). Field data: one construction",
            "# site, one day, 2 spots. Rows = true class, P(predicted | true), columns in `classes` order.",
            "# Measured per 1-s window with 0.5-s hop (= the sim's 0.5-s tick); applied per simulated node tick to",
            "# the classifier input class (wind/rain/background -> normal_noise row). Not tuned in any way."]
    doc = {"source": {"variant": VARIANT, "split": SPLIT, "smoothing": SMOOTH, "data_hash": h,
                      "window_accuracy": round(acc, 4), "accuracy_check": check, "tolerance": TOL,
                      "platform": platform.platform(), "mapping": TO_SIM},
           "classes": list(sim_classes),
           "counts": {c: [int(x) for x in cm[i]] for i, c in enumerate(sim_classes)},
           "confusion": probs}
    OUT.write_text("\n".join(head) + "\n" + yaml.safe_dump(doc, sort_keys=False, default_flow_style=None,
                                                           width=120), encoding="utf-8")
    print(f"Wrote {OUT} (window accuracy {acc:.4f}, {cm.sum()} windows)")
    for c in sim_classes:
        print(f"  {c:17s}", " ".join(f"{x:.2f}" for x in probs[c]), f"(n={cm[sim_classes.index(c)].sum()})")


if __name__ == "__main__":
    if sys.argv[1:] != ["build"]:
        raise SystemExit(__doc__)
    build()
