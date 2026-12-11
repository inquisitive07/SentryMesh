"""Phase 5d: YAMNet audio embeddings for 1 s windows of our 4 kHz mic audio.

YAMNet (Google, AudioSet-trained MobileNet v1) expects 16 kHz mono in [-1, 1] and returns one 1024-d embedding per
0.96 s frame (0.48 s hop). Our device audio is sampled at 4 kHz (content up to 2 kHz), so every window is upsampled
4 kHz -> 16 kHz; ESC-50 goes through 4 kHz first (improve.esc_clips) so training and device audio have the same
bandwidth. YAMNet's mel bands go to 7.5 kHz, so the bands above 2 kHz are empty for all our audio (limitation).
Window feature = [mean, std] of the frame embeddings (2048-d).

The model is downloaded once from TF Hub into models/tfhub_cache/ (gitignored) and then loads offline.
    python embeddings.py --bench    # per-window latency on this machine (resample + YAMNet + MFCC for reference)
"""
import os, sys, time
import numpy as np
from scipy.signal import resample_poly
from config import FS, ROOT

YAMNET_URL = "https://tfhub.dev/google/yamnet/1"
SR_YAMNET = 16000
CACHE_DIR = ROOT / "models" / "tfhub_cache"
_model = None


def load():
    global _model
    if _model is None:
        os.environ.setdefault("TFHUB_CACHE_DIR", str(CACHE_DIR))
        os.environ.setdefault("TF_CPP_MIN_LOG_LEVEL", "2")
        import tensorflow_hub as hub
        _model = hub.load(YAMNET_URL)
    return _model


def to16k(x):
    """4 kHz window (float, ~[-1, 1]) -> 16 kHz float32, clipped to [-1, 1]"""
    return np.clip(resample_poly(np.asarray(x, np.float64), SR_YAMNET, FS), -1, 1).astype(np.float32)


def frame_embeddings(x4k):
    _, emb, _ = load()(to16k(x4k))
    return emb.numpy()                                     # (n_frames, 1024)


def embed_features(x4k):
    e = frame_embeddings(x4k)
    return np.concatenate([e.mean(0), e.std(0)]).astype(np.float32)   # 2048


def embed_many(wins, label=""):
    out = np.zeros((len(wins), 2048), np.float32); t0 = time.time()
    for i, w in enumerate(wins):
        out[i] = embed_features(w)
        if (i + 1) % 500 == 0 or i + 1 == len(wins):
            el = time.time() - t0
            print(f"  {label} {i + 1}/{len(wins)}  {el:.0f} s, eta {el / (i + 1) * (len(wins) - i - 1):.0f} s", flush=True)
    return out


def bench(n=200, model_path=None):
    """median / p95 time per 1 s window, on random-noise windows at a typical level"""
    from features import acoustic_features
    rng = np.random.default_rng(0)
    wins = [rng.normal(0, 0.05, FS).astype(np.float32) for _ in range(n)]
    load(); embed_features(wins[0])                        # warm-up (graph tracing)
    clf = None
    if model_path:
        import joblib; clf = joblib.load(model_path)["model"]
    t_e, t_m = [], []
    for w in wins:
        t = time.perf_counter(); f = embed_features(w)
        if clf is not None: clf.predict_proba(f[None, :])
        t_e.append(time.perf_counter() - t)
        t = time.perf_counter(); acoustic_features(w); t_m.append(time.perf_counter() - t)
    nf = frame_embeddings(wins[0]).shape[0]
    q = lambda a: (1000 * np.median(a), 1000 * np.percentile(a, 95))
    print(f"YAMNet frames per 1 s window: {nf}")
    print(f"embed{' + classifier' if clf is not None else ''}: median {q(t_e)[0]:.1f} ms, p95 {q(t_e)[1]:.1f} ms "
          f"(n={n}; budget 200 ms)")
    print(f"MFCC features (reference): median {q(t_m)[0]:.2f} ms, p95 {q(t_m)[1]:.2f} ms")
    return dict(frames=nf, median_ms=q(t_e)[0], p95_ms=q(t_e)[1])


if __name__ == "__main__":
    if "--bench" in sys.argv:
        mp = sys.argv[sys.argv.index("--model") + 1] if "--model" in sys.argv else None
        bench(model_path=mp)
    else:
        print(__doc__)
