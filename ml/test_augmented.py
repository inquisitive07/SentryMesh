"""Unit tests for v2 features, augmentation, and v2 model integration."""
import types
import numpy as np
import pytest

from augment_dataset import augment_waveform, build_fold_training_data
from config import FS, ROOT, WIN
from features_v2 import EnsemblePredictorV2, N_MELS, extract_acoustic_v2, extract_both, logmel_spectrogram
import predict_audio as P
from live_mic_bridge import WavSource


def test_features_v2_shapes_and_consistency():
    rng = np.random.default_rng(0)
    x = rng.normal(0, 0.1, WIN).astype(np.float32)
    f = extract_acoustic_v2(x)
    m = logmel_spectrogram(x)
    m2, f2 = extract_both(x)
    assert f.shape == (180,) and np.all(np.isfinite(f))
    assert m.shape == (N_MELS, 30) and np.all(np.isfinite(m))
    assert np.allclose(f, f2, atol=1e-6)
    assert np.allclose(m, m2, atol=1e-6)


def test_augment_waveform_bounds_and_shape():
    rng = np.random.default_rng(1)
    x = rng.normal(0, 0.2, WIN).astype(np.float32)
    pool = [rng.normal(0, 0.2, WIN).astype(np.float32) for _ in range(3)]
    aug = augment_waveform(x, pool, pool, rng)
    assert aug.shape == (WIN,) and aug.dtype == np.float32
    assert np.all(np.isfinite(aug)) and np.max(np.abs(aug)) <= 1.0


def test_build_fold_training_data_no_leakage():
    rng = np.random.default_rng(2)
    rows = [dict(mic=np.full(WIN, float(i), dtype=np.float32)) for i in range(6)]
    y = np.array([0, 1, 2, 0, 1, 2])
    M = np.zeros((6, N_MELS, 30), dtype=np.float32)
    X = np.zeros((6, 180), dtype=np.float32)
    tr_idx = np.array([0, 1, 2])
    M_tr, X_tr, y_tr, w_tr, st = build_fold_training_data(rows, y, tr_idx, M, X, [], rng, n_aug=2, n_esc_aug=0)
    assert st["real"] == 3 and st["real_aug"] == 6 and st["total"] == 9
    assert len(M_tr) == len(X_tr) == len(y_tr) == len(w_tr) == 9


def test_v2_model_bundle_and_predict_audio():
    v2_path = ROOT / "models" / "acoustic_device_v2.joblib"
    if not v2_path.exists():
        pytest.skip("acoustic_device_v2.joblib not trained yet")
    bundle = P.load_models(types.SimpleNamespace(small=False, robust=False, legacy=False, model="v2"))
    assert "predict_windows" in bundle
    rng = np.random.default_rng(3)
    waves = [rng.normal(0, 0.1, WIN).astype(np.float32) for _ in range(4)]
    proba = bundle["predict_windows"](waves)
    assert proba.shape == (4, 5)
    assert np.allclose(proba.sum(axis=1), 1.0, atol=1e-5)
    res = P.classify(np.concatenate(waves), FS, bundle, "synthetic_test.wav")
    assert res in bundle["classes"]


def test_wav_source_device_file_without_soundfile():
    wav_path = ROOT / "real" / "R1" / "s1_A_dig_5m_01.wav"
    if not wav_path.exists():
        pytest.skip("real/ wavs not present")
    src = WavSource(str(wav_path), realtime=False)
    assert src.device is True
    mic, pz = src.read()
    assert len(mic) == len(pz) > 0
