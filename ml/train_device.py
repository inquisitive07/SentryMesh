"""Train the final device-adapted mic model (used by live_mic_bridge.py):
ESC-50 (clean) + ESC-50 mixed with background from our recordings + all device recordings (weight 3).
Recipe chosen by improve.py on held-out rounds/spots (outputs/real/improve.txt). Output: models/acoustic_device.joblib
"""
import json
import joblib, numpy as np
from sklearn.ensemble import HistGradientBoostingClassifier
from config import ROOT
from features import acoustic_features
import real_eval as R, improve as I

CODES = {"noise": "normal_noise", "walk": "walk_run", "dig": "digging", "cut": "climbing_cutting", "vehicle": "vehicle"}

def main():
    rng = np.random.default_rng(0)
    rows, h = R.load()
    y = np.array([R.RCLS.index(r["cls"]) for r in rows])
    X = np.array([acoustic_features(r["mic"]) for r in rows]); rms = np.array([np.sqrt(np.mean(r["mic"] ** 2)) for r in rows])
    clips = I.esc_clips()
    Xc = np.array([acoustic_features(w) for _, ws in clips for w in ws]); yc = np.array([c for c, ws in clips for _ in ws])
    bg = [rows[i]["mic"] for i in np.flatnonzero(y == R.RCLS.index("noise"))]
    Xm, ym = I.mixed_features(clips, bg, rms, rng, 1)
    Xtr = np.vstack([X, Xc, Xm]); ytr = np.concatenate([y, yc, ym])
    w = np.concatenate([np.full(len(y), 3.0), np.ones(len(yc) + len(ym))])
    m = HistGradientBoostingClassifier(max_iter=250, learning_rate=0.08, random_state=42, class_weight="balanced").fit(Xtr, ytr, sample_weight=w)
    ev = json.loads((ROOT / "outputs/real/improve.json").read_text())["results"]["+ESC clean+mixed, real x3"]
    card = dict(name="acoustic_device", data_hash=h, n_device_windows=len(y), n_esc_windows=len(yc) + len(ym),
                classes=[CODES[c] for c in R.RCLS], smoothing_windows=3,
                held_out=dict(leave_one_round_out=ev["LORO"]["smooth3"], spot_A_to_B=ev["spotA->B"]["smooth3"], spot_B_to_A=ev["spotB->A"]["smooth3"]),
                note="Device data: sounds played near the node and recorded through its mic/ADC at two spots, plus live walking takes.")
    joblib.dump(dict(model=m, classes=card["classes"], card=card), ROOT / "models/acoustic_device.joblib", compress=3)
    (ROOT / "models/acoustic_device_card.json").write_text(json.dumps(card, indent=1))
    print(json.dumps(card, indent=1))

if __name__ == "__main__":
    main()
