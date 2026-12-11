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
     Phase 5 adds "vibration", "piezo_health", "vib_class", "vib_conf" (see 8-10).
  8. mic model: the device-adapted model (models/acoustic_device.joblib, 5 classes incl. digging) unless --legacy.
     If the bundle has "smooth" = N, class probabilities are averaged over the last N SOUND windows (causal; the
     history is cleared by a quiet window, so smoothing never delays the first windows of a new sound) before the
     alert gate. The mic model alone decides the alert class and confidence.
  9. piezo: vibration_detector.VibrationDetector (rule-based) is calibrated on the same quiet calibration windows
     (raw piezo counts) and updated every window -> "vibration" (none|vibration|strong) and "piezo_health"
     (ok|stuck|offset). When vibration != none, models/piezo_sim.joblib (SIMULATION-trained, not field-validated)
     classifies the piezo window ((counts-median)/2048 -> vibration_features) -> "vib_class", "vib_conf"
     (null otherwise). These go into telemetry and the alert JSON (extra fields: the backend ignores them;
     verified stays false). piezo_health also goes into every heartbeat.
 10. --wav: a 2-channel 4 kHz recording from record_session.py / --record (real/R*/...) is replayed as raw
     mic+piezo counts; any other file is the mic only, with a quiet simulated piezo (mid 1950, noise ~4 counts).
 11. threat score = 1 - P(normal_noise) from the (smoothed) mic-model probabilities; 0.0 on quiet windows.
     Added as "threat" (0-1, 2 decimals) to telemetry and the alert JSON; the console shows THREAT xx%.
     Information only: the alert gate (class, confidence, consecutive windows) is unchanged. Offline evaluation:
     threat_eval/threat_eval.py -> threat_eval/outputs/real/threat.json.
 12. --udp PORT: the ESP32 streams over Wi-Fi (firmware/sensor_stream_wifi, packets with a sequence number;
     udp_link.UdpSource). A sequence gap empties the window buffers (and the smoothing / consecutive-window
     history), so every classified window is made of real, contiguous samples: missing samples are never filled
     in. Packet loss % and jitter (last 10 s) are shown on each console line and sent in telemetry as
     "link_loss_pct", "link_jitter_ms". No packets for 5 s -> status "offline" (heartbeats paused); packets again
     -> "online". Heartbeat "ip" = the ESP32's address. Everything after the source is unchanged.
     The bridge answers its node with b"SMGW" so a broadcasting node switches to unicast (udp_link docstring).
     Only one node is used: the first sender (or --node-ip); other senders are ignored and reported.
 13. --tcp PORT: same packets over a TCP connection from the ESP32 (plan B if UDP loses > 1% on the bench test);
     same gap/offline handling (udp_link.TcpSource).

Run (broker + backend + dashboard running, Serial Monitor CLOSED):
    python live_mic_bridge.py --port COM12
    python live_mic_bridge.py --port COM12 --no-mqtt          # print only, no backend
    python live_mic_bridge.py --port COM12 --record session1  # also save raw mic+piezo to session1.wav
    python live_mic_bridge.py --wav demo_clips/footsteps_2.wav # no ESP32: replay an audio file as if live
    python live_mic_bridge.py --port COM12 --no-telemetry     # alerts/heartbeats only (old behaviour)
    python live_mic_bridge.py --wav real/R1/s1_A_cut_5m_01.wav --no-mqtt   # device recording (mic + piezo)
    python live_mic_bridge.py --port COM12 --legacy            # old ESC-50 ensemble instead of the device model
    python live_mic_bridge.py --udp 5005                       # ESP32 over Wi-Fi (or fake_udp_node.py)
    python live_mic_bridge.py --tcp 5005                       # ESP32 over Wi-Fi, TCP (plan B for packet loss)
"""
import argparse
import json
import threading
import time
import wave
from collections import deque
from datetime import datetime, timezone
from types import SimpleNamespace

from pathlib import Path

import numpy as np

from config import FS, HOP, ROOT, WIN
from features import acoustic_features, vibration_features
from predict_audio import LABELS, load_models
from udp_link import TcpSource, UdpSource
from vibration_detector import VibrationDetector

HEADER = b"\xa5\x5a"
BLOCK = 200
PACKET = 2 + BLOCK * 4
FIRMWARE = "mic-bridge-0.2"
NOISE = "normal_noise"
EPS = 1e-6          # RMS floor (normalised ADC units) so a silent channel gives a finite dB level


def db(x):
    return float(20.0 * np.log10(max(float(x), EPS)))


def window_rms(w):
    """DC-removed window in normalised ADC units (2048 counts = 1.0, i.e. dBFS) and its RMS."""
    x = (w - w.mean()) / 2048.0
    return x, float(np.sqrt(np.mean(x ** 2)))


def telemetry_packet(node, mic_rms, piezo_rms, mic_floor, piezo_floor, cls, conf, piezo=None, threat=None):
    """Same JSON as the simulator nodes (simulation/sim/node.py), plus the piezo fields (piezo_fields)."""
    floor_db = db(mic_floor)
    out = {"node_id": node, "timestamp": datetime.now(timezone.utc).isoformat(),
           "vib_level": round(floor_db + db(piezo_rms) - db(piezo_floor), 2), "aud_level": round(db(mic_rms), 2),
           "noise_floor": round(floor_db, 2), "top_class": cls, "top_conf": None if conf is None else round(conf, 2)}
    if piezo:
        out.update(piezo_fields(piezo))
    if threat is not None:
        out["threat"] = round(threat, 2)
    return out


def threat_score(proba, classes):
    """1 - P(normal_noise); None if the model has no normal_noise class."""
    return float(1.0 - proba[classes.index(NOISE)]) if NOISE in classes else None


def piezo_fields(pz):
    return {"vibration": pz["level"], "piezo_health": pz["health"], "vib_class": pz["vib_class"],
            "vib_conf": pz["vib_conf"]}


class ProbaSmoother:
    """Causal average of the class probabilities over the last n sound windows; reset() on a quiet window."""
    def __init__(self, n):
        self.hist = deque(maxlen=max(1, int(n or 1)))

    def reset(self):
        self.hist.clear()

    def __call__(self, proba):
        self.hist.append(np.asarray(proba, dtype=float))
        return np.mean(self.hist, axis=0)


class PiezoAnalyzer:
    """Rule-based vibration detector + health; the simulation-trained piezo classifier runs only on vibration."""
    def __init__(self, model_path=ROOT / "models" / "piezo_sim.joblib"):
        self.det = VibrationDetector()
        self.model = self.classes = None
        if model_path is not None and Path(model_path).exists():
            import joblib
            b = joblib.load(model_path)
            self.model, self.classes = b["model"], b["classes"]

    def calibrate(self, windows):
        self.det.calibrate([np.asarray(w, dtype=np.float32) for w in windows])

    def update(self, w):
        w = np.asarray(w, dtype=np.float32)
        r = self.det.update(w)
        vib_class = vib_conf = None
        if r["level"] != "none" and self.model is not None:
            proba = self.model.predict_proba(vibration_features((w - np.median(w)) / 2048.0)[None, :])[0]
            k = int(proba.argmax())
            vib_class, vib_conf = self.classes[k], round(float(proba[k]), 2)
        return dict(r, vib_class=vib_class, vib_conf=vib_conf)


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
        rng = np.random.default_rng(0)
        info = sf.info(path)
        if info.channels == 2 and info.samplerate == FS and info.subtype == "PCM_16":
            a, _ = sf.read(path, dtype="int16", always_2d=True)       # device recording: raw ADC counts
            self.raw, self.piezo = a[:, 0].astype(np.float32), a[:, 1].astype(np.float32)
            self.device = True
        else:
            a, sr = sf.read(path, dtype="float32", always_2d=True)
            a = resample_poly(a.mean(1), FS, sr)
            self.raw = np.clip(1900 + a / (np.max(np.abs(a)) + 1e-9) * 1500, 0, 4095)
            self.raw = np.concatenate([np.full(3 * FS, 1900.0) + rng.normal(0, 20, 3 * FS), self.raw])
            self.piezo = np.round(1950.0 + rng.normal(0, 4, len(self.raw))).astype(np.float32)  # quiet piezo
            self.device = False
        self.pos, self.realtime = 0, realtime

    def read(self):
        if self.pos >= len(self.raw):
            raise EOFError
        mic = self.raw[self.pos:self.pos + BLOCK].astype(np.float32)
        piezo = self.piezo[self.pos:self.pos + BLOCK]
        self.pos += BLOCK
        if self.realtime:
            time.sleep(BLOCK / FS)
        return mic, piezo


class Publisher:
    def __init__(self, host, port, node, ip="usb-serial"):
        import paho.mqtt.client as mqtt
        self.node, self.started = node, time.time()
        self.piezo_health = None
        self.ip = ip                  # --udp/--tcp: "udp:<port>"/"tcp:<port>" until the ESP32's address is known
        self.link_online = True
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
            self.send_heartbeat()
            self.stop.wait(10)

    def send_heartbeat(self):
        if not self.link_online:      # a heartbeat would mark the node online in the backend
            return
        self.c.publish(self.hb_topic, json.dumps({
            "timestamp": datetime.now(timezone.utc).isoformat(), "firmware_version": FIRMWARE,
            "ip": self.ip, "uptime_s": int(time.time() - self.started), "piezo_health": self.piezo_health}), qos=1)

    def set_piezo_health(self, health):
        """Heartbeats carry piezo_health; a change is sent at once (not after up to 10 s)."""
        if health != self.piezo_health:
            self.piezo_health = health
            self.send_heartbeat()

    def set_link_online(self, online):
        """Wi-Fi link watchdog: retained status offline/online; heartbeats only while online."""
        self.link_online = online
        self.c.publish(self.status_topic, "online" if online else "offline", qos=1, retain=True)
        if online:
            self.send_heartbeat()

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
    p.add_argument("--udp", type=int, metavar="PORT", help="ESP32 over Wi-Fi: listen for UDP packets on PORT")
    p.add_argument("--tcp", type=int, metavar="PORT", help="ESP32 over Wi-Fi via TCP: listen for the node on PORT")
    p.add_argument("--node-ip", help="--udp/--tcp: accept only this node address (default: the first node seen)")
    p.add_argument("--offline-after", type=float, default=5.0, help="--udp/--tcp: status offline after this many s without packets")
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
    p.add_argument("--legacy", action="store_true", help="old ESC-50 mic models instead of the device-adapted one")
    p.add_argument("--no-piezo-model", action="store_true", help="vibration detector only, no piezo classifier")
    a = p.parse_args()
    if sum(x is not None for x in (a.port, a.wav, a.udp, a.tcp)) != 1:
        p.error("give one of --port COM12 (ESP32 over USB), --udp 5005 / --tcp 5005 (ESP32 over Wi-Fi) or --wav file")

    bundle = load_models(SimpleNamespace(small=a.small, robust=a.robust, legacy=a.legacy))
    classes = bundle["classes"]
    smoother = ProbaSmoother(bundle.get("smooth", 1))
    if bundle.get("smooth"):
        print(f"Smoothing: class probabilities averaged over the last {bundle['smooth']} sound windows")
    piezo_an = PiezoAnalyzer(None if a.no_piezo_model else ROOT / "models" / "piezo_sim.joblib")
    print("Piezo: rule-based vibration detector" + (" + simulation-trained piezo classifier (not field-validated)"
                                                    if piezo_an.model is not None else " only (no piezo model)"))
    if a.udp is not None or a.tcp is not None:
        kind = "UDP" if a.udp is not None else "TCP"
        src = (UdpSource if kind == "UDP" else TcpSource)(a.udp if kind == "UDP" else a.tcp, offline_after=a.offline_after,
                                                           node_ip=a.node_ip)
        print(f"Listening for the ESP32 on {kind} port {src.port}" + (f" (node {a.node_ip} only)" if a.node_ip else "")
              + f"; status offline after {a.offline_after:g} s without packets")
    else:
        src = SerialSource(a.port) if a.port else WavSource(a.wav)
    udp = src if (a.udp is not None or a.tcp is not None) else None   # the Wi-Fi link (UDP or TCP)
    pub = None if a.no_mqtt else Publisher(a.host, a.mqtt_port, a.node,
                                           ip=f"{kind.lower()}:{src.port}" if udp else "usb-serial")
    if udp:
        def link_change(online):
            now_s = datetime.now().strftime("%H:%M:%S")
            print(f"{now_s}  LINK {'ONLINE again (packets resumed)' if online else f'OFFLINE: no packets for {a.offline_after:g} s'}"
                  + ("" if pub else " (status not sent: --no-mqtt)"))
            if pub:
                pub.set_link_online(online)
        udp.on_offline = lambda: link_change(False)
        udp.on_online = lambda: link_change(True)
    rec = None
    if a.record:
        rec = wave.open(f"{a.record}.wav", "wb")
        rec.setnchannels(2); rec.setsampwidth(2); rec.setframerate(FS)

    mic_buf = deque(maxlen=WIN)
    piezo_buf = deque(maxlen=WIN)
    since_last = 0
    baseline, calib = None, []
    piezo_base, piezo_calib, piezo_wins = None, [], []
    run_cls, run_len = None, 0
    last_alert = {}
    print("Calibrating: stay quiet for 3 seconds...")
    try:
        while True:
            mic, piezo = src.read()
            if udp:
                if pub and udp.peer:
                    pub.ip = udp.peer
                if udp.take_gap():         # samples missing: drop every window that would span the gap
                    mic_buf.clear(); piezo_buf.clear(); since_last = 0
                    smoother.reset(); run_cls, run_len = None, 0
                    st = udp.stats.summary()
                    print(f"{datetime.now().strftime('%H:%M:%S')}  LINK GAP: window dropped (lost {st['lost']} "
                          f"packets so far, {st['restarts']} node restarts)")
            if rec:
                rec.writeframes(np.column_stack([mic, piezo]).astype("<i2").tobytes())
            mic_buf.extend(mic)
            piezo_buf.extend(piezo)
            since_last += len(mic)
            if len(mic_buf) < WIN or since_last < HOP:
                continue
            since_last = 0
            x, rms = window_rms(np.array(mic_buf, dtype=np.float32))
            pw = np.array(piezo_buf, dtype=np.float32)
            _, prms = window_rms(pw)
            if baseline is None:
                calib.append(rms)
                piezo_calib.append(prms)
                piezo_wins.append(pw)
                if len(calib) >= 5:
                    baseline = float(np.median(calib))
                    piezo_base = float(np.median(piezo_calib))
                    piezo_an.calibrate(piezo_wins)
                    print(f"Baseline loudness {baseline:.4f} (noise floor {db(baseline):.1f} dBFS), "
                          f"piezo {piezo_base:.4f} (detector base {piezo_an.det.base_rms:.1f} counts, mid "
                          f"{piezo_an.det.base_mid:.0f}). Listening... (Ctrl+C to stop)\n")
                continue

            pz = piezo_an.update(pw)
            if pub:
                pub.set_piezo_health(pz["health"])

            now = datetime.now().strftime("%H:%M:%S")
            if rms < a.quiet_factor * baseline:
                cls, conf, tag = NOISE, 1.0, "quiet"
                threat = 0.0
                smoother.reset()
            else:
                feats = acoustic_features(x)[None, :]
                proba = smoother(sum(wt * m.predict_proba(feats) for _, m, wt in bundle["models"])[0])
                k = int(proba.argmax())
                cls, conf, tag = classes[k], float(proba[k]), "sound"
                threat = threat_score(proba, list(classes))

            link = udp.stats.summary() if udp else None
            if pub and not a.no_telemetry:
                tel = telemetry_packet(a.node, rms, prms, baseline, piezo_base, cls,
                                       None if tag == "quiet" else conf, pz, threat)
                if link:
                    tel.update(link_loss_pct=link["loss_pct"], link_jitter_ms=link["jitter_ms"])
                pub.telemetry(tel)

            if cls != NOISE and conf >= a.conf:
                run_len = run_len + 1 if cls == run_cls else 1
                run_cls = cls
            else:
                run_cls, run_len = None, 0

            vib = pz["level"] + ("" if pz["health"] == "ok" else f"({pz['health']})")
            vc = f"{LABELS[pz['vib_class']]} {pz['vib_conf']:.0%}" if pz["vib_class"] else "-"
            thr = "THREAT  -- " if threat is None else f"THREAT {threat:4.0%}"
            line = (f"{now}  loud {rms / baseline:5.1f}x  {tag:5s}  {thr}  mic {LABELS[cls]:17s} {conf:4.0%}  "
                    f"vib {vib:9s} {vc}")
            if link:
                jit = "--" if link["jitter_ms"] is None else f"{link['jitter_ms']:.0f}"
                line += f"  link loss {link['loss_pct']:.1f}% jit {jit}ms"
            fire = run_len >= a.consecutive and time.time() - last_alert.get(cls, 0) > a.cooldown
            if fire:
                last_alert[cls] = time.time()
                packet = {"node_id": a.node, "timestamp": datetime.now(timezone.utc).isoformat(),
                          "class": cls, "confidence": round(conf, 2), "verified": False,
                          "vibration": pz["level"], "vib_class": pz["vib_class"], "vib_conf": pz["vib_conf"],
                          "threat": None if threat is None else round(threat, 2)}
                line += "   >>> ALERT" + (" sent to dashboard" if pub else " (not sent: --no-mqtt)")
                if pub:
                    pub.alert(packet)
            print(line)
    except (KeyboardInterrupt, EOFError):
        print("\nStopping.")
    finally:
        if udp:
            st = udp.stats.summary()
            print(f"Link summary: received {st['received']}, lost {st['lost']} ({st['loss_pct_total']:.2f}%), late/dup "
                  f"{st['late']}, bad {st['bad']}, gaps {st['gaps']}, node restarts {st['restarts']}; last 10 s: "
                  f"jitter {st['jitter_ms']} ms, ignored from other nodes {st['foreign']}, max interval {st['max_interval_ms']} ms")
            udp.close()
        if rec:
            rec.close(); print(f"Saved recording to {a.record}.wav")
        if pub:
            pub.close()


if __name__ == "__main__":
    main()
