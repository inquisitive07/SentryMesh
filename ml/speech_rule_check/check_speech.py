import glob, os, numpy as np
from scipy.io import wavfile
from speech_rule import is_speech, FS
GATE = 1.4
res = {}
for f in sorted(glob.glob("real/*/*.wav")):
    _, x = wavfile.read(f); m = x[:, 0].astype(float)
    cls = os.path.basename(f).split("_")[2]
    base = np.median([np.std(m[s:s+FS]) for s in range(0, 3*FS - FS + 1, FS//2)])
    n = sp = 0
    for s in range(3*FS, len(m) - FS + 1, FS//2):
        w = m[s:s+FS]
        if np.std(w) < GATE * base: continue
        n += 1; sp += is_speech((w - w.mean()) / 2048)[0]
    res.setdefault(cls, []).append((n, sp))
print(f"{'class':8s} takes  gated windows  flagged speech   takes with >50% flagged")
for c, v in res.items():
    n = sum(a for a, _ in v); s = sum(b for _, b in v)
    tk = sum(1 for a, b in v if a and b / a > 0.5)
    print(f"{c:8s} {len(v):5d}  {n:13d}  {s:6d} ({s/max(n,1):5.1%})   {tk}/{len(v)}")
