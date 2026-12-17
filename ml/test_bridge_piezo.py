"""Fake-piezo unit tests for live_mic_bridge.py (no ESP32, no MQTT). Run: cd ml && python -m pytest -q test_bridge_piezo.py"""
import numpy as np

from config import FS, WIN
from collections import deque

from live_mic_bridge import (CONSISTENCY_WINDOWS, PiezoAnalyzer, ProbaSmoother, piezo_fields, telemetry_packet,
                             threat_score, window_consistency)

RNG = np.random.default_rng(0)


def quiet(mid=1950.0, sd=4.0):
    return np.round(mid + RNG.normal(0, sd, WIN)).astype(np.float32)


def thuds(mid=1950.0, amp=400.0, f=60.0):
    """Quiet sensor + 3 decaying low-frequency knocks (counts)."""
    w = quiet(mid)
    t = np.arange(int(0.2 * FS)) / FS
    for s in (0.1, 0.45, 0.8):
        i = int(s * FS)
        w[i:i + len(t)] += amp * np.sin(2 * np.pi * f * t) * np.exp(-t / 0.05)
    return np.clip(w, 0, 4095)


def calibrated(model=True):
    an = PiezoAnalyzer() if model else PiezoAnalyzer(None)
    an.calibrate([quiet() for _ in range(5)])
    return an


def test_quiet_piezo_is_none_and_ok_without_classifier():
    r = calibrated().update(quiet())
    assert (r["level"], r["health"], r["vib_class"], r["vib_conf"]) == ("none", "ok", None, None)


def test_knocks_give_vibration_and_a_piezo_class():
    an = calibrated()
    assert an.model is not None, "models/piezo_sim.joblib missing"
    r = an.update(thuds())
    assert r["level"] in ("vibration", "strong") and r["health"] == "ok"
    assert r["vib_class"] in an.classes and 0.0 <= r["vib_conf"] <= 1.0


def test_detector_only_without_model():
    r = calibrated(model=False).update(thuds())
    assert r["level"] != "none" and r["vib_class"] is None


def test_health_stuck_and_offset():
    an = calibrated()
    assert an.update(np.full(WIN, 1950.0, np.float32))["health"] == "stuck"
    hs = [an.update(quiet(mid=2400.0))["health"] for _ in range(4)]   # offset must persist 4 windows
    assert hs[:3] == ["ok"] * 3 and hs[3] == "offset"
    assert an.update(quiet(mid=2400.0))["level"] == "none"            # no vibration claims from a faulty sensor


def test_packets_carry_piezo_fields():
    pz = calibrated().update(thuds())
    t = telemetry_packet("node_01", 0.01, 0.002, 0.01, 0.002, "digging", 0.8, pz)
    for k in ("vib_level", "aud_level", "noise_floor", "top_class", "top_conf"):   # old telemetry kept
        assert k in t
    assert set(piezo_fields(pz)) == {"vibration", "piezo_health", "vib_class", "vib_conf"}
    assert t["vibration"] == pz["level"] and t["piezo_health"] == "ok"


def test_smoother_is_causal_and_resets():
    s = ProbaSmoother(3)
    a, b = np.array([1.0, 0.0]), np.array([0.0, 1.0])
    assert np.allclose(s(a), a)                      # first window: no look-ahead, no padding
    assert np.allclose(s(b), [0.5, 0.5])
    s(b); assert np.allclose(s(b), [0.0, 1.0])       # only the last 3
    s.reset(); assert np.allclose(s(a), a)


def test_threat_score_is_one_minus_noise_and_in_telemetry():
    classes = ["normal_noise", "walk_run", "vehicle", "digging", "climbing_cutting"]
    assert abs(threat_score([0.3, 0.1, 0.2, 0.25, 0.15], classes) - 0.7) < 1e-9
    assert threat_score([0.5, 0.5], ["walk_run", "vehicle"]) is None          # no noise class: no score
    t = telemetry_packet("node_01", 0.01, 0.002, 0.01, 0.002, "digging", 0.8, None, 0.734)
    assert t["threat"] == 0.73
    assert "threat" not in telemetry_packet("node_01", 0.01, 0.002, 0.01, 0.002, "digging", 0.8)


def test_consistency_is_share_of_last_5_windows_with_the_alert_class():
    hist = deque(maxlen=CONSISTENCY_WINDOWS)
    assert window_consistency(hist, "walk_run") is None          # no window yet
    for c in ["normal_noise", "digging", "walk_run", "walk_run", "walk_run", "walk_run"]:
        hist.append(c)
    assert len(hist) == 5                                         # oldest (normal_noise) dropped
    assert window_consistency(hist, "walk_run") == 0.8
    assert window_consistency(hist, "digging") == 0.2
    assert window_consistency(hist, "vehicle") == 0.0
    assert window_consistency(deque(["walk_run"] * 3, maxlen=5), "walk_run") == 1.0
    assert window_consistency(deque(["a", "b", "a"], maxlen=5), "a") == 0.67   # 2 decimals
