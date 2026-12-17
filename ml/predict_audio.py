"""Live demo: classify a sound with the trained acoustic (Sensor 2) model.

Uses models/acoustic_device.joblib (device-adapted, 5 classes, from train_device.py) if present; with --legacy
(or --small/--robust) the older ESC-50 models: acoustic_robust.joblib (augmented, from train_robust.py) if present,
else acoustic_holdout.joblib.
Both are trained on ESC-50 folds 1-4 only. The clips in demo_clips/
come from fold 5, so the model has never seen them.

Examples:
    python predict_audio.py demo_clips/footsteps_1.wav      # classify an audio file (wav/flac/ogg)
    python predict_audio.py demo_clips                       # classify every file in a folder
    python predict_audio.py --mic 5                          # record 5 s from the laptop mic, then classify

How it works: the audio is resampled to 4 kHz (same as the ESP32), cut into 1 s windows with 50% overlap,
each window is turned into the 30 acoustic features (MFCCs, spectral centroid, roll-off, ZCR, RMS),
the Random Forest classifies each window, and the window probabilities are averaged for the final answer.
"""
import argparse
from pathlib import Path

import joblib
import numpy as np
from scipy.signal import resample_poly

from config import ESC50_MAP, FS, HOP, ROOT, WIN
from features import acoustic_features

LABELS = {"normal_noise": "Normal/Noise", "walk_run": "Walk/Run", "vehicle": "Vehicle",
          "climbing_cutting": "Climbing/Cutting", "digging": "Digging"}


def load(path):
    try:
        import soundfile as sf
        audio, sr = sf.read(path, dtype="float32", always_2d=True)
        return audio.mean(1), sr
    except ImportError:
        from scipy.io import wavfile
        sr, audio = wavfile.read(path)
        audio = audio.astype(np.float32)
        if np.max(np.abs(audio)) > 2.0:
            audio = audio / 32768.0
        return (audio.mean(1) if audio.ndim > 1 else audio), sr


def record(seconds, sr=16000):
    import sounddevice as sd
    input(f"Press Enter, then make the sound ({seconds:g} s of recording)... ")
    print("Recording...")
    audio = sd.rec(int(seconds * sr), samplerate=sr, channels=1, dtype="float32")
    sd.wait()
    print("Done.")
    return audio[:, 0], sr


ENSEMBLE_SMALL_WEIGHT = 0.3  # tested on unseen fold 5: best clean accuracy, near-best on laptop-mic-like audio


def load_models(a):
    use_old = getattr(a, "legacy", False) or a.small or a.robust
    model_ver = getattr(a, "model", "v2")
    dev_v2 = ROOT / "models" / "acoustic_device_v2.joblib"
    if not use_old and model_ver != "v1":
        if dev_v2.exists():
            try:
                from features_v2 import EnsemblePredictorV2
                d = joblib.load(dev_v2)
                pred = EnsemblePredictorV2(d)
                print("Model: device-adapted v2 (CNN + MLP + ExtraTrees on augmented device + ESC-50 data)")
                return dict(models=[], predict_windows=pred.predict_proba_windows,
                            classes=d["classes"], smooth=d["card"]["smoothing_windows"])
            except Exception as exc:
                print(f"WARNING: failed to load {dev_v2.name} ({exc}); falling back to v1")
        else:
            print(f"WARNING: {dev_v2.name} not found (run download_v2.py or train_augmented.py); falling back to v1")
    dev = ROOT / "models" / "acoustic_device.joblib"
    if dev.exists() and not use_old:
        d = joblib.load(dev)
        print("Model: device-adapted v1 (ESC-50 + recordings through our node)")
        return dict(models=[("device", d["model"], 1.0)], classes=d["classes"], smooth=d["card"]["smoothing_windows"])
    small = joblib.load(ROOT / "models" / "acoustic_holdout.joblib")
    robust_path = ROOT / "models" / "acoustic_robust.joblib"
    if a.small or not robust_path.exists():
        print("Model: small Random Forest (ESP32 size)")
        return dict(models=[("small", small["model"], 1.0)], classes=small["classes"])
    robust = joblib.load(robust_path)
    if a.robust:
        print("Model: robust (augmented, gradient boosting)")
        return dict(models=[("robust", robust["model"], 1.0)], classes=robust["classes"])
    w = ENSEMBLE_SMALL_WEIGHT
    print(f"Model: ensemble = {w:.0%} small Random Forest + {1 - w:.0%} robust model")
    return dict(models=[("small", small["model"], w), ("robust", robust["model"], 1 - w)], classes=robust["classes"])


def classify(audio, sr, bundle, name):
    audio = resample_poly(audio, FS, sr).astype(np.float32) if sr != FS else audio
    if len(audio) < WIN:
        audio = np.pad(audio, (0, WIN - len(audio)))
    wins = [audio[s:s + WIN] for s in range(0, len(audio) - WIN + 1, HOP)]
    rms = np.array([np.sqrt(np.mean(w ** 2)) for w in wins])
    keep = [w for w, r in zip(wins, rms) if r >= max(1e-3, 0.1 * rms.max())]
    if not keep:
        print(f"\n{name}: too quiet, nothing to classify")
        return None
    classes = bundle["classes"]
    if "predict_windows" in bundle:
        proba = bundle["predict_windows"](keep)
        parts = []
    else:
        X = np.array([acoustic_features(w) for w in keep])
        parts = [(n, m.predict_proba(X), w) for n, m, w in bundle["models"]]
        proba = sum(w * p for _, p, w in parts)
    print(f"\n=== {name} ===  ({len(keep)} windows of 1 s)")
    print("  per window: " + "  ".join(LABELS[classes[i]] for i in proba.argmax(1)))
    mean = proba.mean(0)
    if len(parts) > 1:
        print("  each model:  " + "   ".join(f"{n}: {LABELS[classes[p.mean(0).argmax()]]} ({p.mean(0).max():.0%})" for n, p, _ in parts))
    for i in np.argsort(mean)[::-1]:
        bar = "#" * int(round(mean[i] * 30))
        print(f"  {LABELS[classes[i]]:17s} {mean[i]:5.0%}  {bar}")
    result = classes[mean.argmax()]
    truth = true_class(name)
    tag = "" if truth is None else ("   [correct]" if truth == result else f"   [wrong, true: {LABELS[truth]}]")
    print(f"  RESULT: {LABELS[result]}  ({mean.max():.0%} confidence){tag}")
    return result


def true_class(name):
    """Demo clips are named <esc50_category>_<n>.wav, so the true label is known."""
    cat = Path(name).stem.rsplit("_", 1)[0]
    return ESC50_MAP.get(cat)


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("path", nargs="?", help="audio file or folder")
    p.add_argument("--mic", type=float, metavar="SECONDS", help="record from the laptop microphone instead")
    p.add_argument("--small", action="store_true", help="use only the small ESP32-sized Random Forest")
    p.add_argument("--robust", action="store_true", help="use only the robust (augmented, boosted) model")
    p.add_argument("--legacy", action="store_true", help="ignore the device-adapted model (old ESC-50 ensemble)")
    p.add_argument("--model", choices=("v1", "v2"), default="v2", help="device model version (default v2)")
    a = p.parse_args()
    bundle = load_models(a)
    if a.mic:
        while True:
            audio, sr = record(a.mic)
            classify(audio, sr, bundle, "microphone")
            if input("\nAgain? [Y/n] ").strip().lower() == "n":
                break
    elif a.path:
        path = Path(a.path)
        files = sorted(f for f in path.iterdir() if f.suffix.lower() in (".wav", ".flac", ".ogg")) if path.is_dir() else [path]
        right = known = 0
        for f in files:
            audio, sr = load(f)
            result = classify(audio, sr, bundle, f.name)
            truth = true_class(f.name)
            if truth is not None and result is not None:
                known += 1
                right += result == truth
        if known > 1:
            print(f"\nSCORE: {right}/{known} recordings classified correctly ({right / known:.0%})")
    else:
        p.print_help()


if __name__ == "__main__":
    main()
