"""Feature extraction for 1 s windows. Pure NumPy so the same maths can be ported to the ESP32.

Vibration (Sensor 1): RMS, zero-crossing rate, crest factor, kurtosis, impulse count,
                      3 dominant spectral peaks (freq + relative magnitude), 4 band-energy ratios.
Acoustic  (Sensor 2): 13 MFCC means + 13 MFCC stds, spectral centroid, roll-off, ZCR, RMS.
"""
import numpy as np

from config import FS

# ---------- helpers ----------

def _zcr(x):
    return float(np.mean(np.abs(np.diff(np.signbit(x).astype(np.int8)))))


def _mel(f):
    return 2595.0 * np.log10(1.0 + f / 700.0)


def _imel(m):
    return 700.0 * (10 ** (m / 2595.0) - 1.0)


def _mel_filterbank(n_filters=26, n_fft=256, fs=FS, fmin=20.0, fmax=None):
    fmax = fmax or fs / 2
    mels = np.linspace(_mel(fmin), _mel(fmax), n_filters + 2)
    bins = np.floor((n_fft + 1) * _imel(mels) / fs).astype(int)
    fb = np.zeros((n_filters, n_fft // 2 + 1))
    for i in range(1, n_filters + 1):
        l, c, r = bins[i - 1], bins[i], bins[i + 1]
        for k in range(l, c):
            fb[i - 1, k] = (k - l) / max(c - l, 1)
        for k in range(c, r):
            fb[i - 1, k] = (r - k) / max(r - c, 1)
    return fb


_N_FFT = 256
_HOP = 128
_FB = _mel_filterbank(n_fft=_N_FFT)
_N_MFCC = 13
_DCT = np.cos(np.pi / _FB.shape[0] * (np.arange(_FB.shape[0]) + 0.5)[None, :] * np.arange(_N_MFCC)[:, None])
_HANN = np.hanning(_N_FFT)
_FREQS = np.fft.rfftfreq(_N_FFT, 1 / FS)


def _frames(x):
    n = 1 + (len(x) - _N_FFT) // _HOP
    idx = np.arange(_N_FFT)[None, :] + _HOP * np.arange(n)[:, None]
    return x[idx] * _HANN

# ---------- Sensor 1: vibration ----------

VIB_NAMES = (["vib_rms", "vib_zcr", "vib_crest", "vib_kurtosis", "vib_impulses"]
             + [f"vib_peak{i}_{k}" for i in (1, 2, 3) for k in ("hz", "mag")]
             + ["vib_band_0_50", "vib_band_50_150", "vib_band_150_500", "vib_band_500_2000"])


def vibration_features(x):
    x = x - np.mean(x)
    rms = np.sqrt(np.mean(x ** 2)) + 1e-9
    crest = np.max(np.abs(x)) / rms
    kurt = np.mean((x / rms) ** 4)
    # impulses: separate threshold crossings at least 50 ms apart
    thr = 4 * np.median(np.abs(x)) + 1e-6
    above = np.flatnonzero(np.abs(x) > thr)
    impulses = 0 if len(above) == 0 else 1 + int(np.sum(np.diff(above) > 0.05 * FS))
    spec = np.abs(np.fft.rfft(x * np.hanning(len(x))))
    freqs = np.fft.rfftfreq(len(x), 1 / FS)
    spec[freqs < 2] = 0
    total = spec.sum() + 1e-9
    top = np.argsort(spec)[::-1]
    peaks = []
    for k in top:  # 3 peaks at least 5 Hz apart
        if all(abs(freqs[k] - freqs[p]) > 5 for p in peaks):
            peaks.append(k)
        if len(peaks) == 3:
            break
    peak_feats = []
    for k in peaks:
        peak_feats += [freqs[k], spec[k] / spec[peaks[0]]]
    p2 = spec ** 2
    e = p2.sum() + 1e-9
    bands = [p2[(freqs >= a) & (freqs < b)].sum() / e for a, b in ((0, 50), (50, 150), (150, 500), (500, 2000))]
    return np.array([np.log10(rms), _zcr(x), crest, np.log10(kurt), impulses] + peak_feats + bands, dtype=np.float32)

# ---------- Sensor 2: acoustic ----------

AUD_NAMES = ([f"mfcc{i}_mean" for i in range(_N_MFCC)] + [f"mfcc{i}_std" for i in range(_N_MFCC)]
             + ["aud_centroid", "aud_rolloff", "aud_zcr", "aud_rms"])


def acoustic_features(x):
    x = x - np.mean(x)
    rms = np.sqrt(np.mean(x ** 2)) + 1e-9
    # level-normalise so mic gain does not dominate (level is kept separately as aud_rms)
    xn = x / rms
    mag = np.abs(np.fft.rfft(_frames(xn), axis=1))
    power = mag ** 2 / _N_FFT
    mel = np.log(power @ _FB.T + 1e-10)
    mfcc = mel @ _DCT.T
    s = mag.sum(axis=1) + 1e-9
    centroid = (mag @ _FREQS) / s
    cum = np.cumsum(mag, axis=1)
    rolloff = _FREQS[np.argmax(cum >= 0.85 * cum[:, -1:], axis=1)]
    return np.concatenate([mfcc.mean(0), mfcc.std(0),
                           [centroid.mean(), rolloff.mean(), _zcr(x), np.log10(rms)]]).astype(np.float32)
