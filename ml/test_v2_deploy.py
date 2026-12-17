"""Step 4 verification: training-to-bridge input equivalence (< 1e-6) and per-window inference latency (< 200 ms)."""
import time

import joblib
import numpy as np
import pytest
import torch
from scipy.io import wavfile

from config import FS, ROOT, WIN
from features_v2 import EnsemblePredictorV2, extract_both
from live_mic_bridge import window_rms


def test_bridge_v2_input_equivalence():
    v2_path = ROOT / "models" / "acoustic_device_v2.joblib"
    wav_path = ROOT / "real" / "R1" / "s1_A_dig_5m_01.wav"
    if not v2_path.exists() or not wav_path.exists():
        pytest.skip("v2 model or real wav not present")

    _, data = wavfile.read(wav_path)
    raw_w = data[3 * FS: 3 * FS + WIN, 0].astype(np.float32)

    # Training-side scaling (real_eval.load) + extraction (train_augmented)
    x_train = (raw_w - raw_w.mean()) / 2048.0
    m_train, f_train = extract_both(x_train)

    # Bridge-side scaling (live_mic_bridge.window_rms) + EnsemblePredictorV2 capture
    x_bridge, _ = window_rms(raw_w)
    assert np.max(np.abs(x_bridge - x_train)) < 1e-6

    bundle = joblib.load(v2_path)
    pred = EnsemblePredictorV2(bundle)
    captured = {}

    orig_cnn = pred.cnn.forward
    def hook_cnn(t):
        captured["cnn"] = t.detach().cpu().numpy()[0]
        return orig_cnn(t)
    pred.cnn.forward = hook_cnn

    orig_mlp = pred.mlp.predict_proba
    def hook_mlp(X):
        captured["mlp"] = X[0]
        return orig_mlp(X)
    pred.mlp.predict_proba = hook_mlp

    orig_et = pred.et.predict_proba
    def hook_et(X):
        captured["et"] = X[0]
        return orig_et(X)
    pred.et.predict_proba = hook_et

    proba = pred.predict_proba_windows([x_bridge])
    assert proba.shape == (1, 5)
    assert captured["cnn"].shape == (32, 30)
    assert captured["mlp"].shape == (180,)
    assert captured["et"].shape == (180,)
    assert float(np.max(np.abs(captured["cnn"] - m_train))) < 1e-6
    assert float(np.max(np.abs(captured["mlp"] - f_train))) < 1e-6
    assert float(np.max(np.abs(captured["et"] - f_train))) < 1e-6


def test_v2_per_window_latency_under_200ms():
    v2_path = ROOT / "models" / "acoustic_device_v2.joblib"
    if not v2_path.exists():
        pytest.skip("v2 model not present")
    pred = EnsemblePredictorV2(joblib.load(v2_path))
    rng = np.random.default_rng(0)
    wins = [rng.normal(0, 0.15, WIN).astype(np.float32) for _ in range(100)]
    pred.predict_proba_windows([wins[0]])  # warm-up
    times_ms = []
    for w in wins:
        t0 = time.perf_counter()
        pred.predict_proba_windows([w])
        times_ms.append((time.perf_counter() - t0) * 1000.0)
    med = float(np.median(times_ms))
    p95 = float(np.percentile(times_ms, 95))
    print(f"v2 per-window latency: median {med:.1f} ms, p95 {p95:.1f} ms (budget 200 ms)")
    assert p95 < 200.0


def test_v2_missing_or_corrupt_falls_back_to_v1(tmp_path, monkeypatch, capsys):
    import types
    import shutil
    import predict_audio as P

    v1_src = ROOT / "models" / "acoustic_device.joblib"
    if not v1_src.exists():
        pytest.skip("v1 model not present")
    (tmp_path / "models").mkdir()
    shutil.copy2(v1_src, tmp_path / "models" / "acoustic_device.joblib")
    monkeypatch.setattr(P, "ROOT", tmp_path)
    args = types.SimpleNamespace(small=False, robust=False, legacy=False, model="v2")

    # Case 1: v2 file missing -> falls back to v1 with warning
    b1 = P.load_models(args)
    out1 = capsys.readouterr().out
    assert "WARNING:" in out1 and "falling back to v1" in out1
    assert b1["models"][0][0] == "device" and "predict_windows" not in b1

    # Case 2: v2 file corrupt / fails to load -> falls back to v1 with warning
    (tmp_path / "models" / "acoustic_device_v2.joblib").write_bytes(b"corrupt")
    b2 = P.load_models(args)
    out2 = capsys.readouterr().out
    assert "WARNING:" in out2 and "falling back to v1" in out2
    assert b2["models"][0][0] == "device" and "predict_windows" not in b2
