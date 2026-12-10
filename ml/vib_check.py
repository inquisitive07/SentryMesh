"""Check the vibration detector on the field recordings' piezo channel (behaviour only: the piezo was not
ground-coupled in that session, so this tests the quiet baseline, handling artefacts and health checks)."""
import numpy as np
from scipy.io import wavfile
from config import FS, WIN, HOP, ROOT
from vibration_detector import VibrationDetector
for r in ["R1", "R4", "R5", "R6"]:
    for f in sorted((ROOT / "real" / r).glob("*.wav")):
        _, x = wavfile.read(f); p = x[:, 1].astype(np.float32)
        wins = [p[s:s + WIN] for s in range(0, len(p) - WIN + 1, HOP)]
        d = VibrationDetector(); d.calibrate(wins[:5])            # first ~3 s = the quiet lead-in
        out = [d.update(w) for w in wins[5:]]
        lv = [o["level"] for o in out]; hl = [o["health"] for o in out]
        print(f"{r} {f.stem[5:]:16s} base {d.base_rms:6.1f}  vib {lv.count('vibration')/len(lv):4.0%}  strong {lv.count('strong')/len(lv):4.0%}  health " +
              ",".join(sorted(set(hl))))
