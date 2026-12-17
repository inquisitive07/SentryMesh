"""ML node: real model inference over a stream of 1 s windows -> MQTT alerts that match schema.py.
Replaces the random class generator in fake_node.py. Place this file next to app.py / fake_node.py.

Sources (pick one):
  --demo               scripted scenario built from synthetic waveforms (noise, walking, digging, vehicle, climbing/cutting)
  --wav FILE_OR_DIR    play WAV file(s) through the pipeline (stereo = [acoustic, vibration]; mono = acoustic only)
  --mic                live microphone (needs: pip install sounddevice). Vibration is a proxy from the audio.

Examples:
  python ml_node.py --demo                      # real-time demo, publishes to localhost:1883
  python ml_node.py --demo --fast               # as fast as possible
  python ml_node.py --demo --fast --no-mqtt     # dry run: print the alert JSON only
  python ml_node.py --wav ml/data/raw/digging/clip1.wav --node node_02
  python ml_node.py --mic --verified            # sends verified=true (ignored by the backend for real nodes: only a CV Camera link verifies)

Alerts are published only when the gate fires (confidence threshold + consecutive windows), once at onset and then
every --cooldown seconds while the same activity continues. verified defaults to false: nothing confirms the alert
until the cloud CCTV path exists.
"""
import argparse
import json
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

from ml.common import CLASSES, FS, HOP, MODEL_FILE
from ml.features.extract import extract_features
from ml.inference import ConsecutiveGate, IntrusionClassifier
from ml.preprocessing.pipeline import StreamingPreprocessor

CHUNK = HOP   # 0.5 s of audio per step: one new window per chunk once the stream is warm


def check_schema():
    """If schema.py is importable, make sure the class strings match exactly."""
    try:
        from schema import IntrusionClass
    except ImportError:
        return
    if [c.value for c in IntrusionClass] != CLASSES:
        sys.exit("ml/common.py CLASSES do not match schema.IntrusionClass; fix one of them.")


def chunks_from_arrays(acoustic, vibration):
    for i in range(0, len(acoustic) - CHUNK + 1, CHUNK):
        yield acoustic[i:i + CHUNK], (None if vibration is None else vibration[i:i + CHUNK])


def mic_chunks(device, samplerate):
    try:
        import queue
        import sounddevice as sd
    except (ImportError, OSError):
        sys.exit("Live microphone needs the 'sounddevice' package and PortAudio: pip install sounddevice")
    from ml.data.prepare_data import resample
    q = queue.Queue()
    with sd.InputStream(samplerate=samplerate, channels=1, blocksize=int(samplerate * CHUNK / FS), device=device,
                        callback=lambda indata, frames, t, status: q.put(indata[:, 0].copy())):
        while True:
            yield resample(q.get(), samplerate, FS), None   # per-chunk resampling: fine for a demo


class Publisher:
    """MQTT with Last Will, online status and heartbeats, same behaviour as fake_node.py. Dry-run if enabled."""

    def __init__(self, args):
        self.args, self.client = args, None
        self.alert_topic = f"sentrymesh/{args.node}/alert"
        self.status_topic = f"sentrymesh/{args.node}/status"
        self.heartbeat_topic = f"sentrymesh/{args.node}/heartbeat"
        self.stop, self.started = threading.Event(), time.time()
        if args.no_mqtt:
            return
        import paho.mqtt.client as mqtt
        self.client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
        self.client.will_set(self.status_topic, "offline", qos=1, retain=True)
        self.client.on_connect = lambda c, u, f, rc, p=None: c.publish(self.status_topic, "online", qos=1, retain=True)
        self.client.connect(args.host, args.port)
        self.client.loop_start()
        if not args.no_heartbeat:
            threading.Thread(target=self._heartbeat, daemon=True).start()

    def _heartbeat(self):
        while not self.stop.is_set():
            self.client.publish(self.heartbeat_topic, json.dumps({
                "timestamp": datetime.now(timezone.utc).isoformat(), "firmware_version": "ml-node-0.1",
                "ip": "127.0.0.1", "uptime_s": int(time.time() - self.started)}), qos=1)
            self.stop.wait(self.args.heartbeat_interval)

    def alert(self, label, confidence):
        packet = {"node_id": self.args.node, "timestamp": datetime.now(timezone.utc).isoformat(), "class": label,
                  "confidence": round(min(max(float(confidence), 0.0), 1.0), 3), "verified": bool(self.args.verified)}
        if self.client:
            self.client.publish(self.alert_topic, json.dumps(packet), qos=1)
        else:
            print("  [dry-run] " + json.dumps(packet))
        return packet

    def close(self):
        self.stop.set()
        if self.client:
            self.client.publish(self.status_topic, "offline", qos=1, retain=True).wait_for_publish(timeout=3)
            self.client.loop_stop()
            self.client.disconnect()


def run_stream(name, chunks, has_vibration, clf, pub, args):
    """Feed chunks through preprocess -> features -> model -> gate -> MQTT. Returns number of alerts published."""
    pre = StreamingPreprocessor(has_vibration=has_vibration)
    gate = ConsecutiveGate(args.threshold if args.threshold is not None else clf.threshold,
                           args.consecutive if args.consecutive is not None else clf.n_consec)
    print(f"--- stream: {name} ({'acoustic+vibration' if has_vibration else 'audio only, vibration proxy'})")
    published, last_pub, last_label, t_stream, deadline = 0, -1e9, None, 0.0, time.time()
    for ac, vib in chunks:
        for vw, aw in pre.push(ac, vib):
            t_stream += HOP / FS
            feats = extract_features(vw, aw)
            idx, conf, _ = clf.predict(feats)
            out = gate.update(CLASSES[int(idx[0])], float(conf[0]))
            send = out["active"] and (out["onset"] or out["label"] != last_label or t_stream - last_pub >= args.cooldown)
            if send:
                pub.alert(out["label"], out["confidence"])
                published += 1
                last_pub, last_label = t_stream, out["label"]
            if not out["active"]:
                last_label = None
            if not args.quiet:
                flag = "ALERT -> published" if send else ("alert (cooldown)" if out["active"] else "")
                low = " (low conf)" if out["low_confidence"] else ""
                print(f"{int(t_stream // 60):02d}:{t_stream % 60:04.1f}  window: {CLASSES[int(idx[0])]:<17}{float(conf[0]):.2f}{low:<11} "
                      f"gate: {out['label']:<17} {flag}")
        if not args.fast and not args.mic:
            deadline += CHUNK / FS / args.speed
            time.sleep(max(0.0, deadline - time.time()))
    return published


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    src = p.add_mutually_exclusive_group(required=True)
    src.add_argument("--demo", action="store_true")
    src.add_argument("--wav", type=Path)
    src.add_argument("--mic", action="store_true")
    p.add_argument("--model", type=Path, default=MODEL_FILE)
    p.add_argument("--node", default="node_01")
    p.add_argument("--host", default="localhost")
    p.add_argument("--port", type=int, default=1883)
    p.add_argument("--no-mqtt", action="store_true", help="dry run: print alert JSON instead of publishing")
    p.add_argument("--verified", action="store_true", help="send verified=true (the backend ignores it for real nodes; only a linked CV Camera event verifies)")
    p.add_argument("--threshold", type=float, default=None, help="override the model's confidence threshold")
    p.add_argument("--consecutive", type=int, default=None, help="override consecutive windows needed")
    p.add_argument("--cooldown", type=float, default=5.0, help="seconds between repeat alerts while an activity continues")
    p.add_argument("--fast", action="store_true", help="do not wait for real time (files/demo)")
    p.add_argument("--speed", type=float, default=1.0, help="playback speed for files/demo when not --fast")
    p.add_argument("--no-heartbeat", action="store_true")
    p.add_argument("--heartbeat-interval", type=float, default=10.0)
    p.add_argument("--mic-device", default=None)
    p.add_argument("--mic-rate", type=int, default=16000)
    p.add_argument("--seed", type=int, default=1, help="demo scenario seed (seed 0 has a hard digging segment; try other seeds to see misses)")
    p.add_argument("--quiet", action="store_true", help="print only alerts")
    args = p.parse_args()

    check_schema()
    if not args.model.exists():
        sys.exit(f"No model at {args.model}. Run the pipeline first (see README_ML.md): prepare_data, train, export_model.")
    clf = IntrusionClassifier(args.model)
    if clf.trained_on_synthetic:
        print("NOTE: this model was trained on SYNTHETIC data. Retrain on real recordings before relying on its alerts.")
    pub = Publisher(args)
    total = 0
    try:
        if args.demo:
            from ml.data.synthetic import make_scenario
            plan = [("normal_noise", 8), ("walk_run", 10), ("normal_noise", 5), ("digging", 10), ("vehicle", 8),
                    ("climbing_cutting", 8), ("normal_noise", 5)]
            print("Demo scenario: " + ", ".join(f"{c} {s}s" for c, s in plan))
            ac, vib = make_scenario(plan, args.seed)
            total += run_stream("demo", chunks_from_arrays(ac, vib), True, clf, pub, args)
        elif args.wav:
            from ml.data.prepare_data import load_recording
            files = sorted(args.wav.rglob("*.wav")) if args.wav.is_dir() else [args.wav]
            if not files:
                sys.exit(f"No .wav files found in {args.wav}")
            for f in files:
                ac, vib = load_recording(f)
                total += run_stream(f.name, chunks_from_arrays(ac, vib), vib is not None, clf, pub, args)
        else:
            dev = int(args.mic_device) if args.mic_device and args.mic_device.isdigit() else args.mic_device
            print("Listening on the microphone; press Ctrl+C to stop.")
            run_stream("microphone", mic_chunks(dev, args.mic_rate), False, clf, pub, args)
    except KeyboardInterrupt:
        pass
    finally:
        pub.close()
    print(f"Done. Alerts published: {total}")


if __name__ == "__main__":
    main()
