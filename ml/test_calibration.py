"""Bridge calibration: presets, percentile baselines, start-up warnings, recalibrate command. No ESP32, no broker.
Run: cd ml && python -m pytest -q test_calibration.py"""
import threading
from types import SimpleNamespace

import numpy as np

from config import FS, HOP, WIN
from live_mic_bridge import PRESETS, Publisher, calib_windows, calibration_warnings
from vibration_detector import VibrationDetector

RNG = np.random.default_rng(0)


def piezo(n_s, mid=1950.0, sd=4.0):
    return mid + RNG.normal(0, sd, int(n_s * FS))


def windows(x):
    return [x[i:i + WIN] for i in range(0, len(x) - WIN + 1, HOP)]


def det_for(x, pct):
    d = VibrationDetector()
    d.calibrate(windows(x), pct)
    return d


def test_presets_and_window_counts():
    assert PRESETS["replay"] == dict(quiet_factor=2.0, calib_s=3.0, calib_pct=50.0)      # = old behaviour
    assert PRESETS["live"]["quiet_factor"] == 1.5 and PRESETS["live"]["calib_s"] == 10.0
    assert calib_windows(3.0) == 5 and calib_windows(10.0) == 19


def test_movement_during_part_of_calibration_does_not_inflate_the_20th_percentile():
    x = np.concatenate([piezo(6, sd=40.0), piezo(4)])          # 6 s handling, then 4 s still
    assert det_for(x, 20).base_rms < 6.0                          # still level
    assert det_for(x, 50).base_rms > 20.0                         # the median is inflated


def ok_args(mic_db=-40.0):
    mic = [10 ** (mic_db / 20)] * 19
    return mic, [4.0] * 19, mic[0]


def test_no_warnings_for_a_still_quiet_box():
    mic, pz, base = ok_args()
    assert calibration_warnings(mic, pz, base, det_for(piezo(10), 20)) == []


def test_warnings_high_piezo_baseline_off_centre_and_loud_mic():
    mic, pz, base = ok_args()
    w = calibration_warnings(mic, pz, base, det_for(piezo(10, sd=30.0), 20))
    assert len(w) == 1 and w[0].startswith("piezo baseline high") and "press r" in w[0]
    w = calibration_warnings(mic, pz, base, det_for(piezo(10, mid=1700.0), 20))
    assert len(w) == 1 and w[0].startswith("piezo off-centre") and "wiring" in w[0]
    mic, pz, base = ok_args(-12.0)
    w = calibration_warnings(mic, pz, base, det_for(piezo(10), 20))
    assert len(w) == 1 and w[0].startswith("mic baseline high")


def test_spread_warning_when_something_moved():
    mic = [0.01] * 10 + [0.08] * 9
    w = calibration_warnings(mic, [4.0] * 19, 0.01, det_for(piezo(10), 20))
    assert len(w) == 1 and w[0].startswith("mic level varied")


def test_control_topic_recalibrate_payloads():
    fake = SimpleNamespace(recalibrate=threading.Event())
    for payload, expect in ((b"recalibrate", True), (b'{"cmd": "recalibrate"}', True), (b"RECALIBRATE", True),
                            (b"reboot", False), (b"{bad json", False)):
        fake.recalibrate.clear()
        Publisher._on_message(fake, None, None, SimpleNamespace(payload=payload))
        assert fake.recalibrate.is_set() == expect, payload
