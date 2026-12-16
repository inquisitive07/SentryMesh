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

    def calibrate(self, windows, pct=50.0):
        """Quiet baseline = the pct-th percentile of the windows' RMS (50 = median; the live bridge uses 20, so
        movement during part of the calibration does not inflate it)."""
        rms = [np.std(w) for w in windows]
        self.base_rms = max(float(np.percentile(rms, pct)), MIN_RMS)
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


# --- Footstep rule (piezo only; NOT field-validated) -----------------------------------------------------------
# Footsteps on the ground near the post = separate impacts at a walking rate. Fixed in advance from gait numbers
# (walking ~1.5-2 steps/s, running up to ~3), not fitted to recordings: the field-session piezo was held against
# the playback phone, so there is no ground-coupled data. Only evidence so far: one live log where walking gave
# "vib strong" while the mic stayed quiet.
STEP_WINDOW_S = 3.0      # look back this long
STEP_MIN_COUNT = 3       # >= 3 impacts in the window (~1/s) ...
STEP_MAX_COUNT = 10      # ... and <= 10 (~3/s + slack); more = rattle / continuous vibration
STEP_MIN_GAP_S = 0.05    # an impact starts only after >= 50 ms below the impulse threshold (continuous vibration
                         # gives no onsets; same 50 ms as the detector's impulse count)
STEP_REFRACTORY_S = 0.15 # onsets < 0.15 s apart = one impact (bounces). Kept short so a fast rattle (> 3/s) is
                         # counted fully and rejected by the count / interval limits instead of aliasing to walking
STEP_INTERVAL_S = (0.30, 1.10)   # median onset interval must be a walking/running step period
STEP_MIN_SPAN_S = 1.2    # first to last impact must span >= 1.2 s (a quick burst of knocks is not walking)


class FootstepRule:
    """Counts impact onsets in the piezo stream (fed in contiguous chunks) and decides "footsteps" over the last
    STEP_WINDOW_S. Uses the VibrationDetector's calibrated baseline for its impulse threshold.
    update(chunk, det) -> None, or dict(strength 0-1, steps, rate_hz, regularity)."""

    def __init__(self, fs=4000):
        self.fs = fs
        self.reset()

    def reset(self):
        self.n = 0                    # samples seen
        self.onsets = []              # sample index of each impact onset
        self.last_above = -10 ** 9    # last sample above the threshold

    def update(self, chunk, det):
        x = np.asarray(chunk, dtype=np.float32)
        x = x - np.median(x)
        thr = max(IMPULSE_SIGMA * det.base_rms, IMPULSE_MIN)
        if len(x) >= 3:
            med3 = np.concatenate([[0.0], np.median(np.stack([x[:-2], x[1:-1], x[2:]]), axis=0), [0.0]])
        else:
            med3 = x
        gap, refr = STEP_MIN_GAP_S * self.fs, STEP_REFRACTORY_S * self.fs
        for i in np.flatnonzero(np.abs(med3) > thr):
            idx = self.n + int(i)
            if idx - self.last_above > gap and (not self.onsets or idx - self.onsets[-1] >= refr):
                self.onsets.append(idx)
            self.last_above = idx
        self.n += len(x)
        lo = self.n - STEP_WINDOW_S * self.fs
        self.onsets = [o for o in self.onsets if o >= lo]
        k = len(self.onsets)
        if not (STEP_MIN_COUNT <= k <= STEP_MAX_COUNT):
            return None
        if (self.onsets[-1] - self.onsets[0]) / self.fs < STEP_MIN_SPAN_S:
            return None
        iv = np.diff(self.onsets) / self.fs
        med = float(np.median(iv))
        if not (STEP_INTERVAL_S[0] <= med <= STEP_INTERVAL_S[1]):
            return None
        regularity = float(max(0.0, 1.0 - np.std(iv) / med))          # 1 = metronome, 0 = CV >= 1
        count_part = min(1.0, (k - STEP_MIN_COUNT + 1) / 3.0)          # 3 steps 0.33 ... 5+ steps 1.0
        strength = round(0.5 + 0.25 * regularity + 0.25 * count_part, 2)
        return dict(strength=strength, steps=k, rate_hz=round(1.0 / med, 2), regularity=round(regularity, 2))
