"""Replay held-out test recordings through the trained model and publish the decisions to the
SentryMesh backend over MQTT, in the same alert format the ESP32 will use.

The model used here (models/fused_holdout.joblib) was trained on ESC-50 folds 1-4 only, so every
recording replayed from fold 5 is unseen by the model.

Each recording = one event: windows are classified, the false-alarm gate is applied
(>= 2 consecutive windows, confidence >= 0.6), and the result is published.
verified=false because no CCTV result is fused in this replay (sensors-only path).

Run (backend + broker running):
    python replay_to_dashboard.py --node node_01 --interval 3
    python replay_to_dashboard.py --dry-run          # print only, no MQTT
"""
import argparse
import json
import time
from datetime import datetime, timezone

import joblib
import numpy as np

from config import CLASSES, DATA_DIR, ROOT
from train import NOISE, gate


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--host", default="localhost")
    p.add_argument("--port", type=int, default=1883)
    p.add_argument("--node", default="node_01")
    p.add_argument("--interval", type=float, default=3.0)
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--seed", type=int, default=1)
    a = p.parse_args()

    b = joblib.load(ROOT / "models" / "fused_holdout.joblib")
    d = np.load(DATA_DIR / "features.npz")
    X = np.hstack([d["X_vib"], d["X_aud"]])
    test = d["fold"] == b["test_fold"]
    clips = np.unique(d["clip"][test])
    np.random.default_rng(a.seed).shuffle(clips)

    client = None
    if not a.dry_run:
        import paho.mqtt.client as mqtt
        client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
        client.connect(a.host, a.port)
        client.loop_start()
    topic = f"sentrymesh/{a.node}/alert"

    correct = 0
    try:
        for n, c in enumerate(clips, 1):
            m = d["clip"] == c
            proba = b["model"].predict_proba(X[m])
            pred, conf = proba.argmax(1), proba.max(1)
            alert = gate(pred, conf)
            cls = NOISE if alert is None else alert
            confidence = float(conf[pred == cls].mean()) if np.any(pred == cls) else float(proba[:, cls].mean())
            truth = int(d["y"][m][0])
            correct += cls == truth
            packet = {"node_id": a.node, "timestamp": datetime.now(timezone.utc).isoformat(),
                      "class": CLASSES[cls], "confidence": round(confidence, 2), "verified": False}
            print(f"[{n}/{len(clips)}] {str(d['clip_names'][c]):22s} true={CLASSES[truth]:16s} "
                  f"-> {packet['class']:16s} {packet['confidence']:.2f}  (running acc {correct / n:.0%})")
            if client:
                client.publish(topic, json.dumps(packet), qos=1)
            time.sleep(0 if a.dry_run else a.interval)
    except KeyboardInterrupt:
        pass
    finally:
        if client:
            client.loop_stop(); client.disconnect()


if __name__ == "__main__":
    main()
