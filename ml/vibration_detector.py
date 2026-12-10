"""Rule-based piezo vibration detector + sensor health checks (no training data needed).

Works on the raw ADC counts of the piezo channel (12-bit, ~1950 mid-rail), one 1 s window at a time.
  calibrate(windows)  learn the quiet baseline (median RMS, mid level) from the first quiet windows
  update(window)      -> dict(level, ratio, impulses, health)
     level  : "none" | "vibration" (energy >= ENERGY_X x baseline or a sharp impulse) | "strong" (>= STRONG_X:
              knock on the box / handling / tamper)
     health : "ok" | "stuck" (no variation at all: disconnected or ADC stuck) | "offset" (mid level moved
              > OFFSET_COUNTS: loose wire / clamp-diode leak)
Thresholds are relative to the calibrated baseline, so they adapt to how the sensor is mounted. They were checked
against the field recordings' quiet segments and handling artefacts (see vib_check.py); a distance calibration
needs ground-coupled takes (future work).
"""
import numpy as np

ENERGY_X = 3.0        # vibration if window RMS >= 3 x quiet baseline
STRONG_X = 30.0       # knock / handling / tamper
IMPULSE_SIGMA = 8.0   # impulse = deviation > 8 x baseline RMS ...
IMPULSE_MIN = 40.0    # ... and > 40 counts, after a 3-sample median filter (ignores single-sample ADC glitches)
OFFSET_WINDOWS = 4    # offset must persist this many quiet windows
MIN_RMS = 2.0         # ADC counts: floor for the baseline (12-bit ADC noise)
STUCK_P2P = 1.0       # counts: p95-p5 at or below this = no signal at all
OFFSET_COUNTS = 300   # counts: mid-level away from the circuit's reference that indicates a wiring fault
NOMINAL_MID = 1950.0  # counts: piezo mid level with the 1.65 V buffered reference (measured, all good takes)


class VibrationDetector:
    def __init__(self):
        self.base_rms = None
        self.base_mid = None
        self.off_run = 0

    def calibrate(self, windows):
        rms = [np.std(w) for w in windows]
        self.base_rms = max(float(np.median(rms)), MIN_RMS)
        self.base_mid = float(np.median([np.median(w) for w in windows]))

    def update(self, w):
        w = np.asarray(w, dtype=np.float32)
        mid = float(np.median(w))
        dev = w - mid
        rms = float(np.std(w))
        ratio = rms / self.base_rms
        thr = max(IMPULSE_SIGMA * self.base_rms, IMPULSE_MIN)
        med3 = np.median(np.stack([dev[:-2], dev[1:-1], dev[2:]]), axis=0)
        above = np.flatnonzero(np.abs(med3) > thr)
        impulses = 0 if len(above) == 0 else 1 + int(np.sum(np.diff(above) > 0.05 * 4000))
        p2p = float(np.percentile(w, 95) - np.percentile(w, 5))
        if p2p <= STUCK_P2P:
            health = "stuck"
        else:
            shifted = abs(mid - NOMINAL_MID) > OFFSET_COUNTS
            self.off_run = self.off_run + 1 if shifted else 0
            health = "offset" if self.off_run >= OFFSET_WINDOWS else "ok"
        if health != "ok":
            level = "none"
        elif ratio >= STRONG_X:
            level = "strong"
        elif ratio >= ENERGY_X or impulses >= 1:
            level = "vibration"
        else:
            level = "none"
        return dict(level=level, ratio=round(ratio, 1), impulses=impulses, health=health)
