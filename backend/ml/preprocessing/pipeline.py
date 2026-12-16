"""Preprocessing: causal Butterworth band-pass filters (biquad/SOS, C-portable), vibration proxy,
windowing, and a streaming version that gives identical windows to the batch version.

Channel convention:
  acoustic  = microphone (Sensor 2)
  vibration = piezo (Sensor 1). If only audio exists, a low-frequency PROXY is derived from the audio.
  The proxy is NOT real ground vibration; it only lets audio-only datasets exercise the pipeline.
"""
import numpy as np
from scipy import signal

from ml.common import FS, HOP, WINDOW

VIB_BAND = (5.0, 500.0)      # removes DC/drift below 5 Hz and noise above 500 Hz
AC_BAND = (100.0, 1900.0)    # below the 2 kHz Nyquist limit at 4 kHz
PROXY_BAND = (5.0, 300.0)    # low-frequency band taken from audio when no vibration channel exists
ORDER = 4


def design_bandpass(low, high, fs=FS, order=ORDER):
    """Second-order sections (rows: b0 b1 b2 1 a1 a2). Same arrays can be pasted into firmware."""
    return signal.butter(order, [low, high], btype="bandpass", fs=fs, output="sos")


SOS_VIB = design_bandpass(*VIB_BAND)
SOS_AC = design_bandpass(*AC_BAND)
SOS_PROXY = design_bandpass(*PROXY_BAND)


def _zi(sos):
    return np.zeros((sos.shape[0], 2))


def bandpass(x, sos, zi=None):
    """Causal filter. Returns (filtered float32, final state) so a stream can continue seamlessly."""
    x = np.asarray(x, dtype=np.float64)
    y, zf = signal.sosfilt(sos, x, zi=_zi(sos) if zi is None else zi)
    return y.astype(np.float32), zf


def derive_vibration_proxy(audio):
    """Low-frequency proxy for the vibration channel from single-channel audio."""
    return bandpass(audio, SOS_PROXY)[0]


def preprocess_recording(acoustic, vibration=None):
    """Filter a whole recording. Returns (vibration, acoustic), both float32 at FS."""
    ac, _ = bandpass(acoustic, SOS_AC)
    if vibration is None:
        vib = derive_vibration_proxy(acoustic)
    else:
        vib, _ = bandpass(vibration, SOS_VIB)
    return vib, ac


def slice_windows(x, window=WINDOW, hop=HOP):
    """(n_windows, window) view-copy; window k covers samples [k*hop, k*hop + window)."""
    x = np.asarray(x, dtype=np.float32)
    if len(x) < window:
        return np.zeros((0, window), dtype=np.float32)
    n = 1 + (len(x) - window) // hop
    idx = np.arange(window)[None, :] + hop * np.arange(n)[:, None]
    return x[idx]


class StreamingPreprocessor:
    """Chunk-by-chunk version of preprocess_recording + slice_windows.

    Feed it audio (and optionally vibration) in any chunk size. It returns every 1 s window (0.5 s hop)
    that became complete, exactly equal to what the batch path produces for the same signal.
    """

    def __init__(self, has_vibration=False):
        self.has_vibration = has_vibration
        self._zi_ac = _zi(SOS_AC)
        self._zi_vib = _zi(SOS_VIB if has_vibration else SOS_PROXY)
        self._buf_ac = np.zeros(0, dtype=np.float32)
        self._buf_vib = np.zeros(0, dtype=np.float32)

    def push(self, acoustic, vibration=None):
        if self.has_vibration and vibration is None:
            raise ValueError("this stream was created with has_vibration=True")
        ac, self._zi_ac = bandpass(acoustic, SOS_AC, self._zi_ac)
        if self.has_vibration:
            vib, self._zi_vib = bandpass(vibration, SOS_VIB, self._zi_vib)
        else:
            vib, self._zi_vib = bandpass(acoustic, SOS_PROXY, self._zi_vib)
        self._buf_ac = np.concatenate([self._buf_ac, ac])
        self._buf_vib = np.concatenate([self._buf_vib, vib])
        out = []
        while len(self._buf_ac) >= WINDOW:
            out.append((self._buf_vib[:WINDOW].copy(), self._buf_ac[:WINDOW].copy()))
            self._buf_ac = self._buf_ac[HOP:]
            self._buf_vib = self._buf_vib[HOP:]
        return out
