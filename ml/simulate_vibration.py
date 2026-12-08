"""SIMULATED piezo vibration windows (Sensor 1).

No public dataset pairs a fence-mounted piezo with a microphone, so until the team records its own
field data, the vibration channel is SYNTHETIC. Each class is modelled on the behaviour described in
the seismic-intrusion literature, and deliberately made hard so the numbers are not inflated:
  - every window gets a random "site": fence resonance (40-250 Hz) and background level, so impulses
    from different classes ring at the same frequencies
  - threat sources have a wide range of distance (signal-to-noise), including very weak ones
  - normal/noise includes confounders that look like threats: animals walking (periodic soft impulses),
    wind gusts and distant traffic (low-frequency rumble), hail or branches hitting the fence (impulses)
  - threats sometimes contain the "wrong" pattern (a vehicle hitting a pothole, a single climb impact)
Results that use this channel show that the PIPELINE works; they are not field accuracy.
"""
import numpy as np
from scipy.signal import butter, sosfilt

from config import FS, WIN

T = np.arange(WIN) / FS


def _band(rng, lo, hi, n=WIN):
    sos = butter(2, [lo, hi], btype="band", fs=FS, output="sos")
    y = sosfilt(sos, rng.standard_normal(n + 400))[400:]
    return y / (np.std(y) + 1e-9)


def _ring(rng, f, decay, n=int(0.25 * FS)):
    t = np.arange(n) / FS
    return np.sin(2 * np.pi * f * t + rng.uniform(0, 6.28)) * np.exp(-t / decay)


def _add(x, pulse, at):
    end = min(len(x), at + len(pulse))
    if 0 <= at < len(x):
        x[at:end] += pulse[: end - at]


class Site:
    """Random per-window installation: fence resonance, ground response, background level."""
    def __init__(self, rng):
        self.res = rng.uniform(40, 250)
        self.ground = rng.uniform(12, 70)
        self.bg = 10 ** rng.uniform(-2.5, -1.4)

    def ring(self, rng, fence_mix):
        f = self.res if rng.random() < fence_mix else self.ground
        return _ring(rng, f * rng.uniform(0.85, 1.15), rng.uniform(0.015, 0.1))


def _amp(rng, lo=-1.6, hi=-0.2):
    return 10 ** rng.uniform(lo, hi)  # distance -> amplitude spans ~25x


def _steps(x, rng, site, period, amp, fence_mix):
    t = rng.uniform(0, period)
    while t < 1.0:
        _add(x, amp * rng.uniform(0.6, 1.4) * site.ring(rng, fence_mix), int(t * FS))
        t += period * rng.uniform(0.75, 1.25)


def _rumble(rng, amp):
    f0 = rng.uniform(8, 35)
    env = 1 + 0.4 * np.sin(2 * np.pi * rng.uniform(0.2, 1.5) * T + rng.uniform(0, 6.28))
    sig = sum((rng.uniform(0.3, 0.8) ** h) * np.sin(2 * np.pi * f0 * (h + 1) * T + rng.uniform(0, 6.28)) for h in range(4))
    return amp * env * sig + 0.3 * amp * _band(rng, 15, 150)


def _noise(rng, site, x):
    kind = rng.choice(["quiet", "wind", "rain", "traffic", "animal", "branch"], p=[0.15, 0.2, 0.2, 0.15, 0.15, 0.15])
    if kind == "wind":
        x += _amp(rng, -1.8, -0.6) * _band(rng, 1, 20) * (1 + np.sin(2 * np.pi * rng.uniform(0.3, 2) * T))
    elif kind == "rain":
        for _ in range(rng.integers(5, 60)):
            _add(x, _amp(rng, -2, -0.8) * site.ring(rng, 0.7), rng.integers(0, WIN))
    elif kind == "traffic":
        x += _rumble(rng, _amp(rng, -2, -0.9))
    elif kind == "animal":  # dog / goat / cattle near the fence: walking-like impulses
        _steps(x, rng, site, rng.uniform(0.2, 0.6), _amp(rng, -1.8, -0.7), 0.3)
    elif kind == "branch":  # branch or debris hitting the fence: a few climbing-like impacts
        for _ in range(rng.integers(1, 4)):
            _add(x, _amp(rng, -1.6, -0.5) * site.ring(rng, 0.9), rng.integers(0, WIN))


def _walk_run(rng, site, x):
    _steps(x, rng, site, rng.uniform(0.3, 0.85), _amp(rng), 0.3)


def _vehicle(rng, site, x):
    x += _rumble(rng, _amp(rng))
    if rng.random() < 0.2:  # pothole / gravel thump
        _add(x, _amp(rng, -1, -0.3) * site.ring(rng, 0.5), rng.integers(0, WIN))


def _climb_cut(rng, site, x):
    if rng.random() < 0.5:  # climbing: irregular impacts ringing the fence (sometimes just one)
        for _ in range(rng.integers(1, 8)):
            _add(x, _amp(rng, -1.3, 0) * site.ring(rng, 0.85), rng.integers(0, WIN))
    else:  # cutting / sawing: band noise modulated by stroke rate
        env = np.clip(np.sin(2 * np.pi * rng.uniform(1, 4) * T + rng.uniform(0, 6.28)), 0, None) ** rng.uniform(0.5, 2)
        lo = rng.uniform(100, 400)
        x += _amp(rng) * env * _band(rng, lo, lo + rng.uniform(100, 400))


_GEN = {"normal_noise": _noise, "walk_run": _walk_run, "vehicle": _vehicle, "climbing_cutting": _climb_cut}


def simulate(cls, rng):
    site = Site(rng)
    x = site.bg * rng.standard_normal(WIN)
    if cls != "normal_noise" and rng.random() < 0.3:  # threats also happen in bad weather
        _noise(rng, site, x)
    _GEN[cls](rng, site, x)
    return np.clip(x, -1.0, 1.0).astype(np.float32)  # ADC rails
