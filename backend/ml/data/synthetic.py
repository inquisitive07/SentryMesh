"""Synthetic proxy recordings for all five classes (two channels: acoustic + vibration at 4 kHz).

Purpose: exercise training, evaluation, export and MQTT inference before real data exists.
These are made-up waveforms. Accuracy measured on them says NOTHING about real fence performance.
Each recording gets its own random parameters and noise level, so session-based splitting matters.
"""
import numpy as np
from scipy import signal
from scipy.io import wavfile

from ml.common import CLASSES, FS


def _white(rng, n):
    return rng.standard_normal(n)


def _pink(rng, n):
    b = [0.049922035, -0.095993537, 0.050612699, -0.004408786]
    a = [1, -2.494956002, 2.017265875, -0.522189400]
    return signal.lfilter(b, a, _white(rng, n))


def _brown(rng, n):
    return signal.detrend(np.cumsum(_white(rng, n)))


def _bandnoise(rng, n, lo, hi):
    sos = signal.butter(2, [lo, hi], btype="bandpass", fs=FS, output="sos")
    return signal.sosfilt(sos, _white(rng, n))


def _unit(x):
    x = x - np.mean(x)
    return x / (np.std(x) + 1e-9)


def _times(rng, n, rate, jitter):
    t, out = rng.uniform(0, 1.0 / rate), []
    while t * FS < n:
        out.append(t)
        t += max(0.05, (1.0 / rate) * (1.0 + jitter * rng.standard_normal()))
    return out


def _render(rng, n, times, fmin, fmax, dmin, dmax):
    out = np.zeros(n)
    for t in times:
        i = int(t * FS)
        f, d = rng.uniform(fmin, fmax), rng.uniform(dmin, dmax)
        length = min(int(6 * d * FS), n - i)
        if length <= 0:
            continue
        tt = np.arange(length) / FS
        out[i:i + length] += (1.0 + 0.4 * rng.standard_normal()) * np.exp(-tt / d) * np.sin(2 * np.pi * f * tt)
    return out


def _smooth_gate(rng, n, duty):
    """Intermittent on/off activity, 3-10 s segments, ~duty fraction on."""
    m, i, on = np.zeros(n), 0, rng.random() < duty
    while i < n:
        length = int(rng.uniform(3, 10) * FS)
        m[i:i + length] = 1.0 if on else 0.0
        i += length
        on = rng.random() < duty
    return np.convolve(m, np.ones(400) / 400, mode="same")


def _bursts(rng, n, times, dmin, dmax):
    env = np.zeros(n)
    for t in times:
        i = int(t * FS)
        length = int(rng.uniform(dmin, dmax) * FS)
        env[i:i + length] = 1.0
    return np.convolve(env, np.ones(200) / 200, mode="same")


def _signal_for(cls, rng, n):
    """Returns (vibration_signal, acoustic_signal) for an activity class (unit RMS applied by caller)."""
    t = np.arange(n) / FS
    if cls == "walk_run":
        rate = rng.uniform(1.5, 2.2) if rng.random() < 0.6 else rng.uniform(2.6, 3.4)
        ts = _times(rng, n, rate, 0.08)
        return (_render(rng, n, ts, 20, 60, 0.04, 0.09),
                _render(rng, n, ts, 60, 200, 0.02, 0.05) + 0.2 * _bandnoise(rng, n, 150, 900) * _bursts(rng, n, ts, 0.05, 0.12))
    if cls == "vehicle":
        f0 = rng.uniform(12, 35)
        mod = 1 + 0.3 * np.sin(2 * np.pi * rng.uniform(0.5, 3) * t)
        center, width = rng.uniform(0.3, 0.7) * n / FS, rng.uniform(0.2, 0.35) * n / FS
        env = 0.2 + np.exp(-0.5 * ((t - center) / width) ** 2)
        v = sum((1.0 / k) * np.sin(2 * np.pi * k * f0 * t + rng.uniform(0, 6.28)) for k in range(1, 5)) * mod * env
        fa = rng.uniform(40, 120)
        a = (sum((1.0 / k) * np.sin(2 * np.pi * k * fa * t + rng.uniform(0, 6.28)) for k in range(1, 7)) * mod
             + 0.6 * _bandnoise(rng, n, 100, 1200)) * env
        return v + 0.3 * _brown(rng, n) * env, a
    if cls == "digging":
        rate = rng.uniform(0.45, 0.95)
        ts = _times(rng, n, rate, 0.25)
        bursts = _bursts(rng, n, ts, 0.3, 0.6)
        v = _render(rng, n, ts, 30, 90, 0.08, 0.2) + 0.5 * _bandnoise(rng, n, 100, 300) * bursts
        a = 0.8 * _bandnoise(rng, n, 300, 1500) * bursts + _render(rng, n, ts, 50, 150, 0.03, 0.06)
        return v, a
    if cls == "climbing_cutting":
        if rng.random() < 0.5:   # climbing: irregular metallic rattle plus thumps
            ts = _times(rng, n, rng.uniform(0.8, 2.0), 0.5)
            v = _render(rng, n, ts, 150, 400, 0.05, 0.15) + 0.6 * _render(rng, n, ts, 20, 40, 0.05, 0.1)
            a = _render(rng, n, ts, 800, 1800, 0.05, 0.15) + 0.5 * _bandnoise(rng, n, 600, 1800) * _bursts(rng, n, ts, 0.1, 0.3)
            return v, a
        stroke = rng.uniform(1.5, 3.5)   # cutting: stroke-modulated buzz
        env = (0.5 + 0.5 * np.sin(2 * np.pi * stroke * t)) ** 2
        return (_bandnoise(rng, n, 120, 350) * env,
                _bandnoise(rng, n, 700, 1800) * env + 0.4 * np.sin(2 * np.pi * rng.uniform(1000, 1500) * t) * env)
    raise ValueError(cls)


def synth_recording(cls, duration, rng):
    """One recording -> (acoustic, vibration), float32 arrays in [-1, 1] at FS."""
    n = int(duration * FS)
    t = np.arange(n) / FS
    base_v = _unit(_pink(rng, n)) * rng.uniform(0.8, 1.2)
    base_a = _unit(_pink(rng, n)) * rng.uniform(0.8, 1.2)
    # background: slow wind gusts that raise the low-frequency level (also in event classes)
    gust = np.convolve(np.abs(_white(rng, n)), np.ones(FS * 2) / (FS * 2), mode="same")
    gust = _unit(gust) * 0.5 + 1.0
    if cls == "normal_noise":
        wind_v = _unit(_brown(rng, n)) * rng.uniform(0.3, 1.8) * np.clip(gust, 0.3, None)
        wind_a = _unit(_bandnoise(rng, n, 100, 700)) * rng.uniform(0.2, 1.2) * np.clip(gust, 0.3, None)
        a = base_a + wind_a
        for _ in range(int(rng.integers(0, 8))):      # occasional bird chirps
            i = int(rng.uniform(0, duration - 0.5) * FS)
            tt = np.arange(int(0.2 * FS)) / FS
            a[i:i + len(tt)] += 0.8 * np.sin(2 * np.pi * rng.uniform(1000, 1800) * tt) * np.hanning(len(tt))
        v, ac = base_v + wind_v, a
    else:
        sv, sa = _signal_for(cls, rng, n)
        mask = np.ones(n) if cls == "vehicle" else _smooth_gate(rng, n, rng.uniform(0.7, 1.0))
        snr_v, snr_a = rng.uniform(-2, 12), rng.uniform(-4, 10)
        v = base_v + _unit(sv) * 10 ** (snr_v / 20) * mask
        ac = base_a + _unit(sa) * 10 ** (snr_a / 20) * mask
        v = v + _unit(_brown(rng, n)) * 0.3 * np.clip(gust, 0.3, None)   # wind leaks into every class
    peak = rng.uniform(0.7, 0.95)
    v = v / (np.max(np.abs(v)) + 1e-9) * peak
    ac = ac / (np.max(np.abs(ac)) + 1e-9) * peak
    return ac.astype(np.float32), v.astype(np.float32)


def make_scenario(segments, seed=0):
    """segments: list of (class_name, seconds). Returns concatenated (acoustic, vibration)."""
    rng = np.random.default_rng(seed)
    acs, vibs = [], []
    for cls, secs in segments:
        a, v = synth_recording(cls, secs, rng)
        acs.append(a)
        vibs.append(v)
    return np.concatenate(acs), np.concatenate(vibs)


def write_wav(path, acoustic, vibration=None):
    data = acoustic if vibration is None else np.stack([acoustic, vibration], axis=1)
    wavfile.write(str(path), FS, (np.clip(data, -1, 1) * 32767).astype(np.int16))


def generate_dataset(out_dir, n_per_class=12, duration=60.0, seed=0, mono=False):
    """Writes out_dir/<class>/<class>_NNN.wav. Stereo = [acoustic, vibration]; mono = acoustic only."""
    rng = np.random.default_rng(seed)
    for cls in CLASSES:
        (out_dir / cls).mkdir(parents=True, exist_ok=True)
        for old in (out_dir / cls).glob("*.wav"):   # never mix with files from an earlier run
            old.unlink()
        for i in range(n_per_class):
            ac, vib = synth_recording(cls, duration, rng)
            write_wav(out_dir / cls / f"{cls}_{i + 1:03d}.wav", ac, None if mono else vib)
    return out_dir
