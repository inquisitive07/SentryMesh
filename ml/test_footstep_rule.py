"""Synthetic-piezo tests for the footstep rule (vibration_detector.FootstepRule). No recordings, no ESP32.
Run: cd ml && python -m pytest -q test_footstep_rule.py"""
import numpy as np

from config import FS, HOP
from live_mic_bridge import footstep_alert
from vibration_detector import FootstepRule, VibrationDetector

MID = 1950.0


def quiet(n_s, seed=0, sd=4.0):
    return MID + np.random.default_rng(seed).normal(0, sd, int(n_s * FS))


def add_impacts(x, times, amp=300.0, f=40.0, tau=0.04):
    """Footstep-like impacts: a decaying low-frequency burst (counts) at each time (s)."""
    t = np.arange(int(0.25 * FS)) / FS
    burst = amp * np.sin(2 * np.pi * f * t) * np.exp(-t / tau)
    for s in times:
        i = int(s * FS)
        n = min(len(t), len(x) - i)
        x[i:i + n] += burst[:n]
    return x


def run(x):
    det = VibrationDetector()
    cal = quiet(3, seed=99)
    det.calibrate([cal[i:i + FS] for i in range(0, 2 * FS + 1, HOP)])
    rule = FootstepRule(FS)
    return [rule.update(x[i:i + HOP], det) for i in range(0, len(x) - HOP + 1, HOP)]


def steps(rate, dur=8.0, start=1.0, jitter=0.03, seed=1):
    rng = np.random.default_rng(seed)
    times = np.arange(start, dur - 0.3, 1.0 / rate)
    return np.clip(times + rng.normal(0, jitter, len(times)), 0, None)


def test_walking_rates_fire():
    for rate in (1.0, 1.8, 2.8):
        out = run(add_impacts(quiet(8), steps(rate)))
        hits = [r for r in out if r]
        assert hits, f"no detection at {rate}/s"
        assert all(0.5 <= r["strength"] <= 1.0 for r in hits)
        assert abs(hits[-1]["rate_hz"] - rate) < 0.35 * rate


def test_first_detection_within_about_3_s_of_the_first_step():
    out = run(add_impacts(quiet(8), steps(1.8, start=1.0)))
    first = next(i for i, r in enumerate(out) if r) * HOP / FS + HOP / FS     # end of that chunk (s)
    assert first <= 1.0 + 3.0


def test_quiet_single_knock_and_burst_do_not_fire():
    assert not any(run(quiet(8)))
    assert not any(run(add_impacts(quiet(8), [3.0])))                   # one knock on the box
    assert not any(run(add_impacts(quiet(8), [3.0, 3.3, 3.6])))         # quick burst: span < 1.2 s


def test_too_fast_tapping_and_continuous_vibration_do_not_fire():
    assert not any(run(add_impacts(quiet(8), steps(6.0))))              # rattle, 6/s
    x = quiet(8)
    t = np.arange(len(x)) / FS
    x[FS:] += 200.0 * np.sin(2 * np.pi * 30 * t[FS:])                   # engine-like continuous vibration
    assert not any(run(x))


def test_rule_works_with_a_quiet_mic_and_alert_format():
    hit = next(r for r in run(add_impacts(quiet(8), steps(1.8))) if r)
    pz = {"level": "strong", "vib_class": None, "vib_conf": None}
    a = footstep_alert("node_01", hit, pz)
    assert a["class"] == "walk_run" and a["source"] == "vibration" and a["verified"] is False
    assert a["confidence"] == a["threat"] == hit["strength"]
