"""Guided recording session for SentryMesh field data.

Walks you through a short shot list, records each take for exactly 30 s from the ESP32 node
(mic + piezo), names the files automatically and writes the metadata log. No typing of file names.

Setup: flash firmware/sensor_stream/sensor_stream.ino, close the Arduino Serial Monitor.

Run (from the ml folder, venv active):
    python record_session.py --port COM12 --spot A
    python record_session.py --port COM12 --spot B          # second spot, 20-30 m away
    python record_session.py --fake --spot A                # practice without the ESP32

Files go to recordings/<session>/  e.g. recordings/s1/s1_A_dig_5m_03.wav
Log:        recordings/<session>/metadata.csv  (one row per file)
At each take: Enter = start, s = skip, q = quit. After a take: Enter = keep, r = redo.
"""
import argparse
import csv
import subprocess
import sys
import time
import wave
from datetime import datetime
from pathlib import Path

import numpy as np

FS = 4000
TAKE_S = int(__import__("os").environ.get("TAKE_S", 30))
QUIET_S = 3

# class code, number of takes, what to do, default distance
SHOT_LIST = [
    ("noise",   3, "BACKGROUND: no activity close by (quiet moment, people talking far away, wind)", "0m"),
    ("walk",    3, "WALK/RUN: a teammate walks (2 takes) or runs (1 take) past the box", "1m"),
    ("dig",     3, "DIGGING: workers digging by hand with a spade or pickaxe", "5m"),
    ("cut",     3, "CUTTING: grinder, hacksaw or rod cutting (or tapping/shaking the site sheet, with permission)", "5m"),
    ("vehicle", 2, "VEHICLE: truck, tractor, mixer or JCB idling or passing", "10m"),
]
LOG_COLS = ["file", "session", "spot", "class", "take", "distance", "start_time", "duration_s", "notes"]


class FakeSource:
    """Synthetic signal for practising without the ESP32."""
    def __init__(self):
        self.rng = np.random.default_rng()

    def read(self):
        time.sleep(200 / FS)
        n = 200
        return (1900 + self.rng.normal(0, 40, n)).astype(np.float32), (2300 + self.rng.normal(0, 20, n)).astype(np.float32)


def open_source(a):
    if a.fake:
        return FakeSource()
    from live_mic_bridge import SerialSource
    return SerialSource(a.port)


def record(src, seconds):
    """Read `seconds` of mic+piezo, showing a simple live loudness bar."""
    mic_all, pz_all = [], []
    need = seconds * FS
    got, last_print = 0, -1
    while got < need:
        mic, pz = src.read()
        mic_all.append(mic); pz_all.append(pz)
        got += len(mic)
        sec = got // FS
        if sec != last_print:
            last_print = sec
            m = np.concatenate(mic_all[-5:])
            p = np.concatenate(pz_all[-5:])
            bar_m = "#" * min(20, int((m.max() - m.min()) / 100))
            bar_p = "#" * min(20, int((p.max() - p.min()) / 100))
            print(f"\r  {sec:2d}/{seconds}s  mic {bar_m:20s} piezo {bar_p:20s}", end="", flush=True)
    print()
    return np.concatenate(mic_all)[:need], np.concatenate(pz_all)[:need]


def save_wav(path, mic, pz):
    with wave.open(str(path), "wb") as w:
        w.setnchannels(2); w.setsampwidth(2); w.setframerate(FS)
        w.writeframes(np.column_stack([mic, pz]).astype("<i2").tobytes())


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--port", help="ESP32 COM port, e.g. COM12")
    p.add_argument("--fake", action="store_true", help="practice without the ESP32")
    p.add_argument("--session", default="s1")
    p.add_argument("--spot", default="A", help="A, B, ... (move 20-30 m between spots)")
    a = p.parse_args()
    if not (a.port or a.fake):
        p.error("give --port COM12 (or --fake to practise)")

    out = Path("recordings") / a.session
    out.mkdir(parents=True, exist_ok=True)
    log_path = out / "metadata.csv"
    new_log = not log_path.exists()
    log = open(log_path, "a", newline="")
    writer = csv.DictWriter(log, fieldnames=LOG_COLS)
    if new_log:
        writer.writeheader()

    src = open_source(a)
    total = sum(n for _, n, _, _ in SHOT_LIST)
    print(f"\nSession {a.session}, spot {a.spot}: {total} takes of {TAKE_S} s (+{QUIET_S} s quiet at the start)")
    print("Box on firm ground, mic side facing the activity. Keep the box and cable still.\n")

    done = 0
    try:
        for code, n, what, dist_default in SHOT_LIST:
            for k in range(1, n + 1):
                done += 1
                print(f"[{done}/{total}] {what}  (take {k}/{n})")
                dist = input(f"  Distance to the activity? [{dist_default}] ").strip() or dist_default
                dist = dist.replace(" ", "")
                if not dist.endswith("m"):
                    dist += "m"
                while True:
                    cmd = input("  Enter = start, s = skip, q = quit: ").strip().lower()
                    if cmd == "q":
                        raise KeyboardInterrupt
                    if cmd == "s":
                        break
                    name = f"{a.session}_{a.spot}_{code}_{dist}_{k:02d}"
                    print(f"  QUIET for {QUIET_S} s...")
                    start = datetime.now().isoformat(timespec="seconds")
                    q_mic, q_pz = record(src, QUIET_S)
                    print("  >>> GO: activity now")
                    mic, pz = record(src, TAKE_S)
                    path = out / f"{name}.wav"
                    if path.exists():   # never overwrite an earlier round: add the time
                        path = out / f"{name}_{datetime.now():%H%M%S}.wav"
                    save_wav(path, np.concatenate([q_mic, mic]), np.concatenate([q_pz, pz]))
                    ans = input(f"  Saved {path.name}. Enter = keep, r = redo: ").strip().lower()
                    if ans == "r":
                        path.unlink(missing_ok=True)
                        continue
                    notes = input("  Notes (other activity, anything odd; Enter = none): ").strip()
                    writer.writerow({"file": path.name, "session": a.session, "spot": a.spot, "class": code,
                                     "take": k, "distance": dist, "start_time": start,
                                     "duration_s": QUIET_S + TAKE_S, "notes": notes})
                    log.flush()
                    break
                print()
    except KeyboardInterrupt:
        print("\nStopped. Everything recorded so far is saved.")
    finally:
        log.close()

    print(f"\nChecking recordings in {out} ...")
    subprocess.run([sys.executable, "check_recording.py", str(out)])
    print(f"\nLog: {log_path}. Zip the folder {out} and upload it when both spots are done.")


if __name__ == "__main__":
    main()
