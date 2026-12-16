"""Deterministic feature extraction for one 1 s window (4000 samples at 4 kHz). 19 features:

  vibration (5):  RMS, zero-crossing rate, top-3 dominant FFT peak frequencies (5-500 Hz, Hz)
  acoustic (14):  13 MFCCs (mean over frames) + spectral centroid (Hz)

Plain loops and textbook formulas on purpose, so each step maps 1:1 to C (FFT via KissFFT/CMSIS-DSP).
"""
import numpy as np

from ml.common import FS, WINDOW

NFFT = 4096                  # zero-padded FFT for the whole window (0.98 Hz per bin)
N_MFCC = 13
FRAME = 256                  # 64 ms MFCC frame
FRAME_HOP = 128              # 32 ms -> 30 frames per window
N_MEL = 20
MEL_FMIN, MEL_FMAX = 100.0, 1900.0
PEAK_BAND = (5.0, 500.0)
N_PEAKS = 3
PEAK_MIN_SEP_BINS = 5        # peaks closer than ~5 Hz count as the same peak

FEATURE_NAMES = (
    ["vib_rms", "vib_zcr", "vib_peak1_hz", "vib_peak2_hz", "vib_peak3_hz"]
    + [f"mfcc_{i}" for i in range(N_MFCC)]
    + ["ac_spectral_centroid_hz"]
)
N_FEATURES = len(FEATURE_NAMES)

_FREQS = np.arange(NFFT // 2 + 1) * FS / NFFT
_HANN_WINDOW = np.hanning(WINDOW)
_HANN_FRAME = np.hanning(FRAME)


def _hz_to_mel(f):
    return 2595.0 * np.log10(1.0 + np.asarray(f) / 700.0)


def _mel_to_hz(m):
    return 700.0 * (10.0 ** (np.asarray(m) / 2595.0) - 1.0)


def _mel_filterbank():
    pts = _mel_to_hz(np.linspace(_hz_to_mel(MEL_FMIN), _hz_to_mel(MEL_FMAX), N_MEL + 2))
    bins = np.floor((FRAME + 1) * pts / FS).astype(int)
    fb = np.zeros((N_MEL, FRAME // 2 + 1))
    for m in range(1, N_MEL + 1):
        l, c, r = bins[m - 1], bins[m], bins[m + 1]
        for k in range(l, c):
            fb[m - 1, k] = (k - l) / max(c - l, 1)
        for k in range(c, r):
            fb[m - 1, k] = (r - k) / max(r - c, 1)
    return fb


_MEL_FB = _mel_filterbank()
_DCT = np.cos(np.pi / N_MEL * (np.arange(N_MEL)[None, :] + 0.5) * np.arange(N_MFCC)[:, None])


def _magnitude_spectrum(x):
    padded = np.zeros(NFFT)
    padded[:WINDOW] = x * _HANN_WINDOW
    return np.abs(np.fft.rfft(padded))


def rms(x):
    return float(np.sqrt(np.mean(x * x)))


def zero_crossing_rate(x):
    return float(np.mean(x[:-1] * x[1:] < 0.0))


def dominant_peaks(mag, n=N_PEAKS, band=PEAK_BAND, min_sep=PEAK_MIN_SEP_BINS):
    """Frequencies (Hz) of the n largest spectral peaks inside `band`, strongest first."""
    lo, hi = int(np.searchsorted(_FREQS, band[0])), int(np.searchsorted(_FREQS, band[1]))
    work = mag[lo:hi].copy()
    out = []
    for _ in range(n):
        i = int(np.argmax(work))
        out.append(float(_FREQS[lo + i]))
        work[max(0, i - min_sep): i + min_sep + 1] = -1.0
    return out


def mfcc(x):
    """13 MFCCs averaged over the 30 frames of the window."""
    acc = np.zeros(N_MFCC)
    n_frames = 0
    for start in range(0, WINDOW - FRAME + 1, FRAME_HOP):
        power = np.abs(np.fft.rfft(x[start:start + FRAME] * _HANN_FRAME)) ** 2
        acc += _DCT @ np.log(_MEL_FB @ power + 1e-10)
        n_frames += 1
    return acc / n_frames


def spectral_centroid(mag):
    power = mag * mag
    return float(np.sum(_FREQS * power) / (np.sum(power) + 1e-12))


def extract_features(vib, ac):
    """vib, ac: 1-D arrays of WINDOW samples (already band-pass filtered). Returns float32 (19,)."""
    vib = np.asarray(vib, dtype=np.float64)
    ac = np.asarray(ac, dtype=np.float64)
    if len(vib) != WINDOW or len(ac) != WINDOW:
        raise ValueError(f"windows must have {WINDOW} samples, got {len(vib)} and {len(ac)}")
    peaks = dominant_peaks(_magnitude_spectrum(vib))
    feats = [rms(vib), zero_crossing_rate(vib), *peaks, *mfcc(ac), spectral_centroid(_magnitude_spectrum(ac))]
    return np.asarray(feats, dtype=np.float32)


def extract_batch(vib_windows, ac_windows):
    if len(vib_windows) == 0:
        return np.zeros((0, N_FEATURES), dtype=np.float32)
    return np.stack([extract_features(v, a) for v, a in zip(vib_windows, ac_windows)])
