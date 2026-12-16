"""Quick sanity tests (about 10 seconds): python -m ml.selfcheck"""
import sys

import numpy as np

from ml.common import CLASSES, FS, HOP, MODEL_FILE, WINDOW
from ml.data.prepare_data import resample
from ml.data.synthetic import synth_recording
from ml.features.extract import FEATURE_NAMES, extract_batch, extract_features
from ml.inference import ConsecutiveGate
from ml.preprocessing.pipeline import StreamingPreprocessor, preprocess_recording, slice_windows

failures = []


def check(name, ok, detail=""):
    print(f"[{'PASS' if ok else 'FAIL'}] {name} {detail}")
    if not ok:
        failures.append(name)


rng = np.random.default_rng(3)
ac, vib = synth_recording("digging", 12, rng)
v, a = preprocess_recording(ac, vib)
vw, aw = slice_windows(v), slice_windows(a)
check("window count = 1 + (n - 4000) // 2000", len(vw) == 1 + (len(ac) - WINDOW) // HOP, f"({len(vw)} windows)")

X = extract_batch(vw, aw)
check("19 finite features per window", X.shape[1] == len(FEATURE_NAMES) == 19 and np.isfinite(X).all())
check("feature extraction is deterministic", np.array_equal(extract_features(vw[0], aw[0]), extract_features(vw[0], aw[0])))

for has_vib in (True, False):
    sp, out, i, r = StreamingPreprocessor(has_vib), [], 0, np.random.default_rng(1)
    while i < len(ac):
        k = int(r.integers(200, 3500))
        out += sp.push(ac[i:i + k], vib[i:i + k] if has_vib else None)
        i += k
    ref_v, ref_a = preprocess_recording(ac, vib if has_vib else None)
    rv, ra = slice_windows(ref_v), slice_windows(ref_a)
    same = len(out) == len(rv) and all(np.array_equal(o[0], rv[j]) and np.array_equal(o[1], ra[j]) for j, o in enumerate(out))
    check(f"streaming == batch ({'two channels' if has_vib else 'audio only, proxy'})", same)

x = np.random.default_rng(0).standard_normal(16000 * 3).astype(np.float32)
check("resample 16 kHz -> 4 kHz gives 4000 samples/s", len(resample(x, 16000)) == 3 * FS)
check("resample 44.1 kHz -> 4 kHz", abs(len(resample(np.zeros(44100 * 2, np.float32), 44100)) - 2 * FS) <= 1)

g = ConsecutiveGate(0.6, 2)
seq = [("walk_run", 0.9), ("walk_run", 0.9), ("walk_run", 0.9), ("digging", 0.9), ("walk_run", 0.5), ("walk_run", 0.9)]
res = [g.update(l, c) for l, c in seq]
check("gate: needs 2 consecutive windows", [r["active"] for r in res] == [False, True, True, False, False, False])
check("gate: onset only on the first active window", [r["onset"] for r in res] == [False, True, False, False, False, False])
check("gate: low confidence counts as normal_noise", res[4]["low_confidence"] and res[4]["label"] == "normal_noise")

if MODEL_FILE.exists():
    from ml.inference import IntrusionClassifier
    idx, conf, proba = IntrusionClassifier().predict(X[:5])
    check("model predicts valid classes and probabilities sum to 1",
          all(0 <= i < len(CLASSES) for i in idx) and np.allclose(proba.sum(axis=1), 1.0))
else:
    print("[SKIP] model checks (no ml/models/sentrymesh_rf.joblib yet)")

sys.exit(1 if failures else 0)
