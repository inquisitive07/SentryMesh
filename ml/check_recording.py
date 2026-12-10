"""Quality check for SentryMesh recordings (2-channel WAV: mic, piezo, 4 kHz, from live_mic_bridge.py --record).

Checks every file and prints PASS / CHECK / FAIL with the reason:
  - length            at least 20 s
  - clipping          share of samples stuck at 0 or 4095 (FAIL if > 1%)
  - baseline          resting level of each channel (mic ~1900, piezo ~2300); FAIL if stuck near 0 or 4095
  - activity          loudest second vs quietest second, per channel (CHECK if the event barely shows;
                      skipped for files with 'noise' in the name, where nothing should happen)

Run:
    python check_recording.py recordings\\s1          # every .wav in a folder
    python check_recording.py s1_walk_1m_P1_01.wav    # one file
"""
import sys
import wave
from pathlib import Path

import numpy as np

FS = 4000


def load(path):
    with wave.open(str(path), "rb") as w:
        if w.getnchannels() != 2 or w.getframerate() != FS:
            raise ValueError(f"expected 2 channels at {FS} Hz, got {w.getnchannels()} ch at {w.getframerate()} Hz")
        data = np.frombuffer(w.readframes(w.getnframes()), dtype="<i2").reshape(-1, 2).astype(np.float32)
    return data[:, 0], data[:, 1]


def channel_report(x, name, expect_event=True):
    problems, notes = [], []
    clip = np.mean((x <= 5) | (x >= 4090))
    level = float(np.median(x))
    secs = [x[i:i + FS] for i in range(0, len(x) - FS + 1, FS)]
    swings = np.array([s.max() - s.min() for s in secs]) if secs else np.array([0.0])
    ratio = (swings.max() + 1) / (np.percentile(swings, 10) + 1)
    if level < 150 or level > 3900:
        problems.append(f"{name} stuck at {level:.0f} (wiring or saturation)")
    if clip > 0.01:
        problems.append(f"{name} clipping {clip:.1%} of samples (too close / too loud)")
    if expect_event and ratio < 2:
        notes.append(f"{name} event barely visible (loudest/quietest second = {ratio:.1f}x)")
    return problems, notes, level, ratio


def check(path):
    try:
        mic, piezo = load(path)
    except Exception as e:
        print(f"FAIL   {path.name}: cannot read ({e})")
        return "FAIL"
    dur = len(mic) / FS
    problems, notes = [], []
    if dur < 20:
        notes.append(f"short ({dur:.0f} s, aim for 30-60 s)")
    stats = []
    for x, name in ((mic, "mic"), (piezo, "piezo")):
        p, n, level, ratio = channel_report(x, name, expect_event="noise" not in path.stem.lower())
        problems += p; notes += n
        stats.append(f"{name} level {level:.0f}, activity {ratio:.1f}x")
    verdict = "FAIL" if problems else ("CHECK" if notes else "PASS")
    print(f"{verdict:6s} {path.name}  ({dur:.0f} s; {'; '.join(stats)})")
    for m in problems + notes:
        print(f"         - {m}")
    return verdict


def main():
    if len(sys.argv) < 2:
        print(__doc__); return
    target = Path(sys.argv[1])
    files = sorted(target.glob("*.wav")) if target.is_dir() else [target]
    if not files:
        print("No .wav files found."); return
    results = [check(f) for f in files]
    print(f"\n{results.count('PASS')} PASS, {results.count('CHECK')} CHECK, {results.count('FAIL')} FAIL "
          f"out of {len(results)} files")
    if results.count("FAIL"):
        print("Re-record the FAIL files. Listen to or look at the CHECK files before keeping them.")


if __name__ == "__main__":
    main()
