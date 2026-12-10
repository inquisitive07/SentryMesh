"""Piezo (vibration) classifier: SIMULATION-TRAINED, with REAL sensor noise from our node.

Signals: simulate_vibration.py class signatures (+ a digging model added here), placed on top of real quiet
windows of our piezo channel (ADC noise, glitches, mains pickup), scaled like live_mic_bridge.py ((counts-mid)/2048).
No ground-coupled field recordings exist yet, so the accuracy below is on SIMULATED test windows; it shows the
model and pipeline work, not field accuracy. We also report it on the field-session piezo, which was not
ground-coupled (held against the playback phone), as a transparency check.
    python train_piezo.py -> models/piezo_sim.joblib (+card), outputs/real/piezo_report.txt
"""
import json
import joblib, numpy as np
from scipy.io import wavfile
from sklearn.ensemble import RandomForestClassifier
from sklearn.metrics import accuracy_score, f1_score, confusion_matrix
from config import FS, WIN, HOP, ROOT, RF_PARAMS
from features import vibration_features
import simulate_vibration as S
import real_eval as R

CODES = ["normal_noise", "walk_run", "digging", "climbing_cutting", "vehicle"]
QUIET_MAX_STD = 10.0   # counts: lead-in windows quieter than this are used as the real noise bank

def _digging(rng, site, x):
    """Spade/pickaxe into soil: 0-2 heavy, low-frequency ground thuds per second (long decay), plus scraping."""
    t = rng.uniform(0, 0.8)
    while t < 1.0:
        f = site.ground * rng.uniform(0.7, 1.2)
        n = int(0.4 * FS); tt = np.arange(n) / FS
        S._add(x, S._amp(rng, -1.2, 0) * np.sin(2 * np.pi * f * tt) * np.exp(-tt / rng.uniform(0.05, 0.15)), int(t * FS))
        t += rng.uniform(0.6, 1.6)
    if rng.random() < 0.6:   # scrape / soil movement
        x += S._amp(rng, -2.2, -1.2) * S._band(rng, 40, 300)
S._GEN["digging"] = _digging

def noise_bank(rounds):
    bank = []
    for r in rounds:
        for f in sorted((ROOT / "real" / r).glob("*.wav")):
            _, x = wavfile.read(f); p = x[:3 * FS, 1].astype(np.float32)        # 3 s quiet lead-in only
            for s in range(0, len(p) - WIN + 1, HOP // 2):
                w = p[s:s + WIN]
                if np.std(w) < QUIET_MAX_STD:
                    bank.append((w - np.median(w)) / 2048.0)
    return bank

def make(n_per_class, bank, rng):
    X, y = [], []
    for k, c in enumerate(CODES):
        for _ in range(n_per_class):
            sig = S.simulate(c, rng) if c != "digging" else _sim_dig(rng)
            if c == "normal_noise" and rng.random() < 0.3:
                sig = np.zeros(WIN, np.float32)                                # just the real sensor at rest
            w = np.clip(sig * 0.5 + bank[rng.integers(len(bank))], -0.95, 0.95)
            X.append(vibration_features(w)); y.append(k)
    return np.array(X), np.array(y)

def _sim_dig(rng):
    site = S.Site(rng); x = site.bg * rng.standard_normal(WIN)
    if rng.random() < 0.3: S._noise(rng, site, x)
    _digging(rng, site, x); return np.clip(x, -1, 1).astype(np.float32)

def main():
    rng = np.random.default_rng(1)
    bank_tr, bank_te = noise_bank(R.MORNING), noise_bank(R.AFTERNOON)     # test noise from rounds not used in training
    Xtr, ytr = make(1500, bank_tr, rng)
    Xte, yte = make(400, bank_te, np.random.default_rng(2))
    m = RandomForestClassifier(**RF_PARAMS).fit(Xtr, ytr)
    p = m.predict(Xte)
    sim = dict(acc=accuracy_score(yte, p), macro_f1=f1_score(yte, p, average="macro"),
               cm=confusion_matrix(yte, p).tolist(), n_train=len(ytr), n_test=len(yte),
               noise_bank_windows=dict(train=len(bank_tr), test=len(bank_te)))
    # transparency check: field-session piezo (not ground-coupled)
    rows, h = R.load(); RC = {"noise": 0, "walk": 1, "dig": 2, "cut": 3, "vehicle": 4}
    yf = np.array([RC[r["cls"]] for r in rows]); Xf = np.array([vibration_features(r["pz"]) for r in rows])
    pf = m.predict(Xf)
    field = dict(acc=accuracy_score(yf, pf), macro_f1=f1_score(yf, pf, average="macro"), data_hash=h,
                 note="piezo held against the playback phone, not ground-coupled: not a valid field test")
    imp = sorted(zip(m.feature_importances_, __import__("features").VIB_NAMES), reverse=True)[:6]
    card = dict(name="piezo_sim", classes=CODES, training="simulated vibration signatures + real piezo noise (rounds R1,R4)",
                simulated_test=sim, field_session_piezo=field, top_features=[[n, round(float(v), 3)] for v, n in imp])
    joblib.dump(dict(model=m, classes=CODES, card=card), ROOT / "models/piezo_sim.joblib", compress=3)
    (ROOT / "models/piezo_sim_card.json").write_text(json.dumps(card, indent=1, default=float))
    txt = (f"Piezo model (simulation-trained, real sensor noise)\n"
           f"  simulated test (noise from unseen rounds R5,R6): acc {sim['acc']:.2f}, macro-F1 {sim['macro_f1']:.2f}  (chance 0.20)\n"
           f"  confusion (rows true {CODES}):\n" + "\n".join("   " + str(r) for r in sim["cm"]) +
           f"\n  field-session piezo (NOT ground-coupled, transparency only): acc {field['acc']:.2f}, macro-F1 {field['macro_f1']:.2f}\n"
           f"  top features: " + ", ".join(f"{n} {v:.2f}" for v, n in imp))
    (ROOT / "outputs/real/piezo_report.txt").write_text(txt); print(txt)

if __name__ == "__main__":
    main()
