"""Dataset loader: WAV folders -> 4 kHz -> session-based split -> filtered 1 s windows -> features.

Expected layout (folder name = class, exact enum string):
    ml/data/raw/<normal_noise|walk_run|vehicle|digging|climbing_cutting>/*.wav

WAV channel convention: stereo = [acoustic, vibration], mono = acoustic only (vibration proxy is derived).

THE SPLIT HAPPENS BEFORE WINDOWING, by recording (one WAV file = one session), so overlapping windows of
one recording can never land in both train and test. A class with a single file falls back to a block
split inside that file (first part train, last part test, with a gap so no window overlaps).

Usage (from the project root):
    python -m ml.data.prepare_data --synthetic             # generate proxy data, then prepare it
    python -m ml.data.prepare_data --synthetic --mono      # same, audio-only (tests the proxy path)
    python -m ml.data.prepare_data                         # real clips in ml/data/raw/<class>/
"""
import argparse
import json
import math
import sys
from pathlib import Path

import numpy as np
from scipy import signal
from scipy.io import wavfile

from ml.common import CLASSES, FEATURES_FILE, FS, META_FILE, PROCESSED_DIR, RAW_DIR, SYNTH_DIR
from ml.features.extract import FEATURE_NAMES, extract_batch
from ml.preprocessing.pipeline import preprocess_recording, slice_windows


def read_wav(path):
    """Returns (data[n, channels] float32 in [-1, 1], sample_rate)."""
    try:
        import soundfile as sf
        data, fs = sf.read(str(path), dtype="float32", always_2d=True)
        return data, fs
    except ImportError:
        fs, data = wavfile.read(str(path))
        if data.dtype == np.int16:
            data = data.astype(np.float32) / 32768.0
        elif data.dtype == np.int32:
            data = data.astype(np.float32) / 2147483648.0
        elif data.dtype == np.uint8:
            data = (data.astype(np.float32) - 128.0) / 128.0
        else:
            data = data.astype(np.float32)
        return (data[:, None] if data.ndim == 1 else data), fs


def resample(x, fs_in, fs_out=FS):
    if fs_in == fs_out:
        return x.astype(np.float32)
    g = math.gcd(int(fs_in), int(fs_out))
    return signal.resample_poly(x, fs_out // g, fs_in // g).astype(np.float32)


def normalise(x, mode):
    if mode == "peak":
        return x / (np.max(np.abs(x)) + 1e-9)
    if mode == "rms":
        return x / (np.sqrt(np.mean(x * x)) + 1e-9) * 0.1
    return x


def load_recording(path, norm="none"):
    """Returns (acoustic, vibration_or_None) at FS."""
    data, fs = read_wav(path)
    acoustic = normalise(resample(data[:, 0], fs), norm)
    vibration = normalise(resample(data[:, 1], fs), norm) if data.shape[1] >= 2 else None
    return acoustic, vibration


def windows_and_features(acoustic, vibration, silence_rms):
    """Filter the whole recording once (continuous), slice 1 s windows, drop digital silence, extract features."""
    vib, ac = preprocess_recording(acoustic, vibration)
    vw, aw = slice_windows(vib), slice_windows(ac)
    keep = np.sqrt(np.mean(aw.astype(np.float64) ** 2, axis=1)) >= silence_rms
    idx = np.arange(len(vw))
    return extract_batch(vw[keep], aw[keep]), idx[keep]


def split_files(files, test_size, rng):
    """File-level split. Returns (train_files, test_files). One file -> ([f], [f]) meaning 'block split'."""
    files = list(files)
    rng.shuffle(files)
    if len(files) < 2:
        return files, files
    n_test = min(len(files) - 1, max(1, round(test_size * len(files))))
    return files[n_test:], files[:n_test]


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--raw", type=Path, default=RAW_DIR, help="folder with one sub-folder per class")
    p.add_argument("--synthetic", action="store_true", help="generate proxy recordings first (into ml/data/synthetic)")
    p.add_argument("--mono", action="store_true", help="with --synthetic: write audio-only WAVs (vibration proxy path)")
    p.add_argument("--n-per-class", type=int, default=12, help="synthetic recordings per class")
    p.add_argument("--duration", type=float, default=60.0, help="synthetic seconds per recording")
    p.add_argument("--test-size", type=float, default=0.25, help="fraction of recordings held out for testing")
    p.add_argument("--normalize", choices=["none", "peak", "rms"], default="none",
                   help="per-recording level normalisation. Use 'rms' for mixed public clips; keep 'none' for real piezo data")
    p.add_argument("--silence-rms", type=float, default=1e-4, help="drop windows whose filtered RMS is below this (padding)")
    p.add_argument("--seed", type=int, default=0)
    a = p.parse_args()

    rng = np.random.default_rng(a.seed)
    raw = a.raw
    if a.synthetic:
        from ml.data.synthetic import generate_dataset
        raw = SYNTH_DIR
        print(f"Generating synthetic data in {raw} ({a.n_per_class} x {a.duration:g}s per class, "
              f"{'mono' if a.mono else 'stereo acoustic+vibration'}) ...")
        generate_dataset(raw, a.n_per_class, a.duration, a.seed, a.mono)

    Xs, ys, gs, sp, ws, group_names, files_by_split = [], [], [], [], [], [], {"train": [], "test": []}

    def add(feats, widx, cls_idx, name, split):
        if len(feats) == 0:
            return
        gid = len(group_names)
        group_names.append(name)
        Xs.append(feats); ys.append(np.full(len(feats), cls_idx)); gs.append(np.full(len(feats), gid))
        sp.append(np.full(len(feats), split)); ws.append(widx)
        files_by_split["train" if split == 0 else "test"].append(name)

    for ci, cls in enumerate(CLASSES):
        files = sorted((raw / cls).glob("*.wav")) if (raw / cls).is_dir() else []
        if not files:
            print(f"WARNING: no .wav files in {raw / cls}", file=sys.stderr)
            continue
        train_f, test_f = split_files(files, a.test_size, rng)
        block = len(files) < 2
        if block:
            print(f"WARNING: {cls} has a single recording; using a block split inside it", file=sys.stderr)
        for f in files:
            in_train, in_test = f in train_f, f in test_f
            acoustic, vibration = load_recording(f, a.normalize)
            feats, widx = windows_and_features(acoustic, vibration, a.silence_rms)
            rid = f"{cls}/{f.name}"
            if block:
                n = len(feats)
                cut = int(n * (1 - a.test_size))
                add(feats[:cut], widx[:cut], ci, rid + "#train", 0)
                add(feats[cut + 2:], widx[cut + 2:], ci, rid + "#test", 1)   # 2-window gap: no overlap with train
            elif in_train:
                add(feats, widx, ci, rid, 0)
            elif in_test:
                add(feats, widx, ci, rid, 1)

    if not Xs:
        sys.exit(f"No data found. Put WAV files in {raw}/<class>/ or run with --synthetic.")
    X, y = np.concatenate(Xs), np.concatenate(ys)
    group, split, widx = np.concatenate(gs), np.concatenate(sp), np.concatenate(ws)

    PROCESSED_DIR.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(FEATURES_FILE, X=X.astype(np.float32), y=y.astype(np.int16), group=group.astype(np.int32),
                        split=split.astype(np.int8), widx=widx.astype(np.int32))
    meta = {"classes": CLASSES, "feature_names": FEATURE_NAMES, "group_names": group_names, "fs": FS,
            "synthetic": bool(a.synthetic), "mono": bool(a.mono), "normalize": a.normalize, "seed": a.seed,
            "test_size": a.test_size, "files": files_by_split}
    META_FILE.write_text(json.dumps(meta, indent=2))

    print(f"\nSaved {len(X)} windows x {X.shape[1]} features -> {FEATURES_FILE}")
    print(f"{'class':<18}{'train win':>10}{'test win':>10}{'train rec':>10}{'test rec':>10}")
    for ci, cls in enumerate(CLASSES):
        m = y == ci
        tr, te = int(np.sum(m & (split == 0))), int(np.sum(m & (split == 1)))
        gtr, gte = len(set(group[m & (split == 0)])), len(set(group[m & (split == 1)]))
        flag = "   <-- too few test windows" if te < 20 else ""
        print(f"{cls:<18}{tr:>10}{te:>10}{gtr:>10}{gte:>10}{flag}")
    if a.synthetic:
        print("\nNOTE: synthetic data only verifies the pipeline. Do not quote its accuracy as a result.")


if __name__ == "__main__":
    main()
