"""Enhanced acoustic features (180-d), log-mel spectrograms, and FastConv1D + Ensemble wrapper for SentryMesh.

Designed for 4 kHz ESP32-S3 mic windows (1 s = 4000 samples).
Captures spectral shape, MFCC + delta/delta2, 32-band log-mel, 6-band spectral contrast,
7 sub-band energy ratios, envelope modulation spectrum (0.5-15 Hz), periodicity, and transients.
"""
import numpy as np
import torch
import torch.nn as nn
import torch.nn.functional as F

from config import FS, WIN
from features import _HOP, _N_FFT, _FREQS, _mel_filterbank

N_MELS = 32
_FB32 = _mel_filterbank(n_filters=N_MELS, n_fft=_N_FFT, fs=FS, fmin=20.0, fmax=2000.0).astype(np.float32)
_HANN = np.hanning(_N_FFT).astype(np.float32)
_DCT13 = np.cos(
    np.pi / N_MELS * (np.arange(N_MELS) + 0.5)[None, :] * np.arange(13)[:, None]
).astype(np.float32)

_CONTRAST_BANDS = [(20, 100), (100, 250), (250, 500), (500, 900), (900, 1400), (1400, 2000)]
_ENERGY_BANDS = [(20, 80), (80, 150), (150, 300), (300, 600), (600, 1000), (1000, 1500), (1500, 2000)]
_CONTRAST_MASKS = [(_FREQS >= a) & (_FREQS < b) for a, b in _CONTRAST_BANDS]
_ENERGY_MASKS = [(_FREQS >= a) & (_FREQS < b) for a, b in _ENERGY_BANDS]


def _stft_power(x):
    """Return DC-removed normalised frames, magnitude spectrum, and power spectrum for a 1 s window."""
    x = np.asarray(x, dtype=np.float32)
    x = x - np.mean(x)
    rms = float(np.sqrt(np.mean(x ** 2))) + 1e-9
    xn = x / rms
    n = 1 + (len(xn) - _N_FFT) // _HOP
    idx = np.arange(_N_FFT)[None, :] + _HOP * np.arange(n)[:, None]
    fr = xn[idx] * _HANN
    mag = np.abs(np.fft.rfft(fr, axis=1))
    power = (mag ** 2) / _N_FFT
    return xn, fr, mag, power, n


def _features_from_stft(xn, fr, mag, power, n):
    """Compute (logmel_spectrogram, 180-d feature vector) from precomputed STFT."""
    mel = np.log(power @ _FB32.T + 1e-10)
    mel_n = ((mel - mel.mean()) / (mel.std() + 1e-6)).T.astype(np.float32)
    mfcc = mel @ _DCT13.T
    d1 = np.diff(mfcc, axis=0)
    d2 = np.diff(d1, axis=0)

    # Frame RMS envelope & modulation spectrum (~31.25 Hz frame rate)
    frm_rms = np.sqrt(np.mean(fr ** 2, axis=1)) + 1e-9
    env_z = (frm_rms - frm_rms.mean()) / (frm_rms.std() + 1e-9)
    env_spec = np.abs(np.fft.rfft(env_z * np.hanning(n)))
    env_spec_n = env_spec / (env_spec.sum() + 1e-9)
    mod_low = float(env_spec_n[1:4].sum())    # ~1-3 Hz (footsteps / digging)
    mod_mid = float(env_spec_n[4:8].sum())    # ~4-7 Hz (fast steps / sawing)
    mod_hi = float(env_spec_n[8:].sum())      # >8 Hz (engine / chatter)
    mod_peak = float(np.argmax(env_spec_n[1:]) + 1)

    ac = np.correlate(env_z, env_z, mode="full")[n - 1:] / n
    ac_max = float(np.max(ac[3:25])) if len(ac) > 25 else 0.0
    ac_lag = float(np.argmax(ac[3:25]) + 3) if len(ac) > 25 else 0.0

    # Spectral contrast (90th - 10th percentile log power per band)
    contrast = []
    for m in _CONTRAST_MASKS:
        sub = np.log10(power[:, m] + 1e-12)
        c = np.percentile(sub, 90, axis=1) - np.percentile(sub, 10, axis=1)
        contrast.extend([float(c.mean()), float(c.std())])

    # Envelope dynamics & onset flux
    env_cv = float(np.std(frm_rms) / (np.mean(frm_rms) + 1e-9))
    env_p90_p10 = float(np.percentile(frm_rms, 90) / (np.percentile(frm_rms, 10) + 1e-9))
    env_max_med = float(np.max(frm_rms) / (np.median(frm_rms) + 1e-9))
    mel_flux = np.maximum(0.0, np.diff(mel, axis=0)).mean(axis=1)

    # Spectral shape & flatness
    gmean = np.exp(np.mean(np.log(power[:, 1:] + 1e-12), axis=1))
    amean = np.mean(power[:, 1:] + 1e-12, axis=1)
    flatness = gmean / amean
    s = mag.sum(axis=1) + 1e-9
    centroid = (mag @ _FREQS) / s
    bw = np.sqrt((((_FREQS[None, :] - centroid[:, None]) ** 2) * mag).sum(axis=1) / s)
    cum = np.cumsum(mag, axis=1)
    rolloff = _FREQS[np.argmax(cum >= 0.85 * cum[:, -1:], axis=1)]

    # Sub-band energy ratios
    tot_p = power.sum(axis=1) + 1e-12
    bands = []
    for m in _ENERGY_MASKS:
        bp = power[:, m].sum(axis=1) / tot_p
        bands.extend([float(np.mean(bp)), float(np.std(bp))])

    # Waveform time-domain transients
    crest = float(np.max(np.abs(xn)))
    kurt = float(np.log10(np.mean(xn ** 4) + 1e-9))
    zcr_frames = np.mean(np.abs(np.diff(np.signbit(fr).astype(np.int8), axis=1)), axis=1)
    above = np.flatnonzero(np.abs(xn) > 3.0)
    imp = 0 if len(above) == 0 else 1 + int(np.sum(np.diff(above) > 200))

    vec = np.concatenate([
        mfcc.mean(0), mfcc.std(0),
        d1.mean(0), d1.std(0),
        d2.std(0),
        mel.mean(0), mel.std(0),
        contrast, bands,
        [centroid.mean(), centroid.std(), bw.mean(), bw.std(), rolloff.mean(), rolloff.std(),
         flatness.mean(), flatness.std(), zcr_frames.mean(), zcr_frames.std(),
         env_cv, env_p90_p10, env_max_med, mel_flux.mean(), mel_flux.std(), mel_flux.max(),
         mod_low, mod_mid, mod_hi, mod_peak, ac_max, ac_lag, crest, kurt, float(imp)],
    ]).astype(np.float32)
    return mel_n, vec


def extract_acoustic_v2(x):
    """Extract 180 spectral, cepstral, contrast, and temporal modulation features from a 1 s 4 kHz window."""
    return _features_from_stft(*_stft_power(x))[1]


def logmel_spectrogram(x):
    """Return per-window standardised (N_MELS, n_frames) log-mel spectrogram for FastConv1D."""
    _, _, _, power, _ = _stft_power(x)
    mel = np.log(power @ _FB32.T + 1e-10)
    return ((mel - mel.mean()) / (mel.std() + 1e-6)).T.astype(np.float32)


def extract_both(x):
    """Single-STFT extraction of both (logmel_spectrogram, extract_acoustic_v2)."""
    return _features_from_stft(*_stft_power(x))


class FastConv1D(nn.Module):
    """Lightweight 1D temporal CNN over 32-band log-mel spectrograms."""

    def __init__(self, n_cls=5):
        super().__init__()
        self.net = nn.Sequential(
            nn.Conv1d(N_MELS, 64, 5, padding=2), nn.BatchNorm1d(64), nn.GELU(),
            nn.MaxPool1d(2), nn.Dropout(0.15),
            nn.Conv1d(64, 96, 3, padding=1), nn.BatchNorm1d(96), nn.GELU(),
            nn.MaxPool1d(2), nn.Dropout(0.2),
            nn.Conv1d(96, 128, 3, padding=1), nn.BatchNorm1d(128), nn.GELU(),
        )
        self.head = nn.Sequential(nn.Dropout(0.3), nn.Linear(256, n_cls))

    def forward(self, x):
        h = self.net(x)
        return self.head(torch.cat([h.mean(-1), h.amax(-1)], dim=1))


class EnsemblePredictorV2:
    """Callable predictor for live_mic_bridge.py and predict_audio.py from saved bundle dict."""

    def __init__(self, bundle):
        self.classes = bundle["classes"]
        self.weights = bundle["weights"]
        self.mlp = bundle["mlp"]
        self.et = bundle["et"]
        self.cnn = FastConv1D(len(self.classes))
        self.cnn.load_state_dict(bundle["cnn_state_dict"])
        self.cnn.eval()

    def predict_proba_windows(self, windows):
        """Return (N, n_classes) probability array for a sequence of 1 s 4 kHz waveforms."""
        M = np.array([logmel_spectrogram(w) for w in windows], dtype=np.float32)
        X = np.array([extract_acoustic_v2(w) for w in windows], dtype=np.float32)
        with torch.no_grad():
            p_cnn = F.softmax(self.cnn(torch.from_numpy(M)), dim=1).numpy()
        p_mlp = self.mlp.predict_proba(X)
        p_et = self.et.predict_proba(X)
        wc, wm, we = self.weights
        return wc * p_cnn + wm * p_mlp + we * p_et
