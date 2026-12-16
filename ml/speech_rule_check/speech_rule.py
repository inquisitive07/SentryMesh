"""Speech (voicing) rule for the 4 kHz mic channel.
A 1 s window is "speech" if most of its louder 50 ms frames are voiced (a clear pitch period at 85-300 Hz in the
normalised autocorrelation) and the window is not impulsive (kurtosis below a limit). Footsteps, digging and
sawing strokes are impulsive or unpitched; a voice is harmonic and smooth.
Thresholds fixed in advance (not tuned on the recordings):"""
import numpy as np
from scipy.signal import butter, sosfiltfilt
from scipy.stats import kurtosis

FS = 4000
FRAME = 200                     # 50 ms
VOICED_R = 0.5                  # autocorrelation peak needed for a voiced frame
VOICED_FRAC = 0.4               # share of loud frames that must be voiced
MAX_KURT = 6.0                  # windows more impulsive than this are not speech
LAGS = (FS // 300, FS // 85)    # 13..47 samples = 300..85 Hz pitch
_SOS = butter(4, [80, 900], btype="band", fs=FS, output="sos")

def voicing(x):
    x = sosfiltfilt(_SOS, np.asarray(x, np.float64) - np.mean(x))
    frames = x[: len(x) // FRAME * FRAME].reshape(-1, FRAME)
    e = (frames ** 2).mean(1)
    loud = e >= np.median(e)                     # only the louder half of the frames
    voiced = []
    for f in frames[loud]:
        f = f - f.mean(); d = np.dot(f, f)
        if d <= 0: voiced.append(False); continue
        r = max(np.dot(f[:-k], f[k:]) / d for k in range(LAGS[0], LAGS[1] + 1))
        voiced.append(r >= VOICED_R)
    return float(np.mean(voiced)) if voiced else 0.0

def is_speech(x):
    v = voicing(x)
    k = float(kurtosis(x, fisher=False))
    return (v >= VOICED_FRAC and k < MAX_KURT), v, k
