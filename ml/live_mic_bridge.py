"""Live bridge: ESP32 mic -> mic model -> MQTT alert -> backend -> dashboard.

The ESP32 runs firmware/sensor_stream/sensor_stream.ino and streams the mic (GPIO4) and piezo (GPIO5)
at 4 kHz over USB. This script:
  1. reads the stream and keeps the last 1 s of mic samples
  2. every 0.5 s classifies the latest 1 s window with the mic model (same features as training)
  3. treats near-silent windows as Normal/Noise without running the model
  4. applies the alert gate: the same intrusion class on 2 windows in a row with confidence >= --conf
  5. publishes the alert in the backend's format on sentrymesh/<node>/alert (verified=false: no CCTV yet)
  6. sends status online/offline and heartbeats so the node shows on the dashboard
  7. every 0.5 s publishes telemetry on sentrymesh/<node>/telemetry in the simulator nodes' format (for the
     correlator; the backend ignores it): {"node_id","timestamp","vib_level","aud_level","noise_floor",
     "top_class","top_conf"}. Levels in dB: aud_level = mic RMS in dBFS; noise_floor = the mic's quiet RMS from the
     3 s calibration (dBFS); vib_level = piezo RMS in dB over the piezo's own calibrated quiet RMS, added to the
     same floor (so each channel's excess over noise_floor is its rise above its own quiet level). top_class/top_conf
     = this window's class; quiet windows (no model run) send normal_noise with top_conf null, like an idle sim node.
     --no-telemetry turns this off.

Run (broker + backend + dashboard running, Serial Monitor CLOSED):
    python live_mic_bridge.py --port COM12
    python live_mic_bridge.py --port COM12 --no-mqtt          # print only, no backend
    python live_mic_bridge.py --port COM12 --record session1  # also save raw mic+piezo to session1.wav
    python live_mic_bridge.py --wav demo_clips/footsteps_2.wav # no ESP32: replay an audio file as if live
    python live_mic_bridge.py --port COM12 --no-telemetry     # alerts/heartbeats only (old behaviour)
"""
import argparse
import json
import threading
import time
import wave
from collections import deque
from datetime import datetime, timezone
from types import SimpleNamespace

import numpy as np

from config import FS, HOP, WIN
from features import acoustic_features
from predict_audio import LABELS, load_models

HEADER = b"\xa5\x5a"
BLOCK = 200
PACKET = 2 + BLOCK * 4
FIRMWARE = "mic-bridge-0.1"
NOISE = "normal_noise"
EPS = 1e-6          # RMS floor (normalised ADC units) so a silent channel gives a finite dB level


def db(x):
    return float(20.0 * np.log10(max(float(x), EPS)))


def window_rms(w):
    """DC-removed window in normalised ADC units (2048 counts = 1.0, i.e. dBFS) and its RMS."""
    x = (w - w.mean()) / 2048.0
    return x, float(np.sqrt(np.mean(x ** 2)))


def telemetry_packet(node, mic_rms, piezo_rms, mic_floor, piezo_floor, cls, conf):
    """Same JSON as the simulator nodes (simulation/sim/node.py)."""
    floor_db = db(mic_floor)
    return {"node_id": node, "timestamp": datetime.now(timezone.utc).isoformat(),
            "vib_level": round(floor_db + db(piezo_rms) - db(piezo_floor), 2), "aud_level": round(db(mic_rms), 2),
            "noise_floor": round(floor_db, 2), "top_class": cls, "top_conf": None if conf is None else round(conf, 2)}


class SerialSource:
    def __init__(self, port):
        import serial
        self.ser = serial.Serial(port, 921600, timeout=1)
        self.ser.reset_input_buffer()
        self.buf = bytearray()

    def read(self):
        """Return (mic, piezo) arrays for one packet."""
        while True:
            self.buf += self.ser.read(PACKET)
            i = self.buf.find(HEADER)
            if i < 0:
                self.buf = self.buf[-1:]
                continue
            if len(self.buf) - i < PACKET:
                self.buf = self.buf[i:]
                continue
            data = np.frombuffer(bytes(self.buf[i + 2:i + PACKET]), dtype="<u2").reshape(-1, 2)
            self.buf = self.buf[i + PACKET:]
            if data.max() > 4095:  # misaligned packet, resync
                continue
            return data[:, 0].astype(np.float32), data[:, 1].astype(np.float32)


class WavSource:
    """Replays an audio file in real time, shaped like the ESP32 stream (for testing without hardware)."""
    def __init__(self, path, realtime=True):
        import soundfile as sf
        from scipy.signal import resample_poly
        a, sr = sf.read(path, dtype="float32", always_2d=True)
        a = resample_poly(a.mean(1), FS, sr)
        self.raw = np.clip(1900 + a / (np.max(np.abs(a)) + 1e-9) * 1500, 0, 4095)
        self.raw = np.concatenate([np.full(3 * FS, 1900.0) + np.random.default_rng(0).normal(0, 20, 3 * FS), self.raw])
        self.pos, self.realtime = 0, realtime

    def read(self):
        if self.pos >= len(self.raw):
            raise EOFError
        mic = self.raw[self.pos:self.pos + BLOCK].astype(np.float32)
        self.pos += BLOCK
        if self.realtime:
            time.sleep(BLOCK / FS)
        return mic, np.full(len(mic), 2300.0, dtype=np.float32)


class Publisher:
    def __init__(self, host, port, node):
        import paho.mqtt.client as mqtt
        self.node, self.started = node, time.time()
        self.alert_topic = f"sentrymesh/{node}/alert"
        self.tel_topic = f"sentrymesh/{node}/telemetry"
        self.status_topic = f"sentrymesh/{node}/status"
        self.hb_topic = f"sentrymesh/{node}/heartbeat"
        self.c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
        self.c.will_set(self.status_topic, "offline", qos=1, retain=True)
        self.c.on_connect = lambda c, u, f, rc, p=None: c.publish(self.status_topic, "online", qos=1, retain=True)
        self.c.connect(host, port)
        self.c.loop_start()
        self.stop = threading.Event()
        threading.Thread(target=self._heartbeat, daemon=True).start()

    def _heartbeat(self):
        while not self.stop.is_set():
            self.c.publish(self.hb_topic, json.dumps({
                "timestamp": datetime.now(timezone.utc).isoformat(), "firmware_version": FIRMWARE,
                "ip": "usb-serial", "uptime_s": int(time.time() - self.started)}), qos=1)
            self.stop.wait(10)

    def alert(self, packet):
        self.c.publish(self.alert_topic, json.dumps(packet), qos=1)

    def telemetry(self, packet):
        self.c.publish(self.tel_topic, json.dumps(packet), qos=0)

    def close(self):
        self.stop.set()
        self.c.publish(self.status_topic, "offline", qos=1, retain=True).wait_for_publish(timeout=3)
        self.c.loop_stop()
        self.c.disconnect()


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--port", help="ESP32 serial port, e.g. COM12")
    p.add_argument("--wav", help="replay an audio file instead of the ESP32 (testing)")
    p.add_argument("--node", default="node_01")
    p.add_argument("--host", default="localhost")
    p.add_argument("--mqtt-port", type=int, default=1883)
    p.add_argument("--no-mqtt", action="store_true", help="print only, do not send to the backend")
    p.add_argument("--conf", type=float, default=0.5, help="minimum confidence for an alert (default 0.5)")
    p.add_argument("--consecutive", type=int, default=2, help="windows in a row needed for an alert")
    p.add_argument("--cooldown", type=float, default=3.0, help="seconds before the same class can alert again")
    p.add_argument("--quiet-factor", type=float, default=2.0, help="window is 'quiet' below this x baseline loudness")
    p.add_argument("--record", help="save raw mic+piezo to <name>.wav (2 channels, 4 kHz) for future training")
    p.add_argument("--small", action="store_true", help="use only the small model")
    p.add_argument("--robust", action="store_true", help="use only the robust model")
    p.add_argument("--no-telemetry", action="store_true", help="do not publish telemetry (alerts/heartbeats only)")
    a = p.parse_args()
    if not (a.port or a.wav):
        p.error("give --port COM12 (ESP32) or --wav file (test)")

    bundle = load_models(SimpleNamespace(small=a.small, robust=a.robust))
    classes = bundle["classes"]
    src = SerialSource(a.port) if a.port else WavSource(a.wav)
    pub = None if a.no_mqtt else Publisher(a.host, a.mqtt_port, a.node)
    rec = None
    if a.record:
        rec = wave.open(f"{a.record}.wav", "wb")
        rec.setnchannels(2); rec.setsampwidth(2); rec.setframerate(FS)

    mic_buf = deque(maxlen=WIN)
    piezo_buf = deque(maxlen=WIN)
    since_last = 0
    baseline, calib = None, []
    piezo_base, piezo_calib = None, []
    run_cls, run_len = None, 0
    last_alert = {}
    print("Calibrating: stay quiet for 3 seconds...")
    try:
        while True:
            mic, piezo = src.read()
            if rec:
                rec.writeframes(np.column_stack([mic, piezo]).astype("<i2").tobytes())
            mic_buf.extend(mic)
            piezo_buf.extend(piezo)
            since_last += len(mic)
            if len(mic_buf) < WIN or since_last < HOP:
                continue
            since_last = 0
            x, rms = window_rms(np.array(mic_buf, dtype=np.float32))
            _, prms = window_rms(np.array(piezo_buf, dtype=np.float32))
            if baseline is None:
                calib.append(rms)
                piezo_calib.append(prms)
                if len(calib) >= 5:
                    baseline = float(np.median(calib))
                    piezo_base = float(np.median(piezo_calib))
                    print(f"Baseline loudness {baseline:.4f} (noise floor {db(baseline):.1f} dBFS), "
                          f"piezo {piezo_base:.4f}. Listening... (Ctrl+C to stop)\n")
                continue

            now = datetime.now().strftime("%H:%M:%S")
            if rms < a.quiet_factor * baseline:
                cls, conf, tag = NOISE, 1.0, "quiet"
            else:
                feats = acoustic_features(x)[None, :]
                proba = sum(wt * m.predict_proba(feats) for _, m, wt in bundle["models"])[0]
                k = int(proba.argmax())
                cls, conf, tag = classes[k], float(proba[k]), "sound"

            if pub and not a.no_telemetry:
                pub.telemetry(telemetry_packet(a.node, rms, prms, baseline, piezo_base, cls,
                                               None if tag == "quiet" else conf))

            if cls != NOISE and conf >= a.conf:
                run_len = run_len + 1 if cls == run_cls else 1
                run_cls = cls
            else:
                run_cls, run_len = None, 0

            line = f"{now}  loud {rms / baseline:5.1f}x  {tag:5s}  {LABELS[cls]:17s} {conf:4.0%}"
            fire = run_len >= a.consecutive and time.time() - last_alert.get(cls, 0) > a.cooldown
            if fire:
                last_alert[cls] = time.time()
                packet = {"node_id": a.node, "timestamp": datetime.now(timezone.utc).isoformat(),
                          "class": cls, "confidence": round(conf, 2), "verified": False}
                line += "   >>> ALERT" + (" sent to dashboard" if pub else " (not sent: --no-mqtt)")
                if pub:
                    pub.alert(packet)
            print(line)
    except (KeyboardInterrupt, EOFError):
        print("\nStopping.")
    finally:
        if rec:
            rec.close(); print(f"Saved recording to {a.record}.wav")
        if pub:
            pub.close()


if __name__ == "__main__":
    main()
