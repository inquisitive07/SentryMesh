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
     calibration (dBFS; 16); vib_level = piezo RMS in dB over the piezo's own calibrated quiet RMS, added to the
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
 14. --quiet-factor F: a window is "quiet" (no model run, Normal/Noise) below F x the calibrated loudness. Lower =
     more windows reach the mic model (table: ml/README). Default from the preset (16).
 15. Footstep rule (vibration_detector.FootstepRule, NOT field-validated; --no-footstep-rule turns it off): 3-10
     separate piezo impacts over the last 3 s at a step period of 0.3-1.1 s -> alert class walk_run with
     "source": "vibration", confidence = threat = rule strength (0.5-1.0), verified=false. Works when the mic is
     quiet. Shares the walk_run cooldown with the mic; a mic alert in the same window wins. Mic alerts carry
     "source": "mic". The backend ignores "source".
 16. Presets. LIVE (automatic for --port/--udp/--tcp, or --live): quiet gate 1.5x, calibration 10 s, baselines =
     20th percentile of the calibration windows' RMS (mic and piezo), so moving during part of the start-up does not
     inflate them. REPLAY (--wav, evaluation): quiet gate 2.0x, calibration 3 s, median (= the behaviour before).
     --quiet-factor / --calib-s / --calib-pct override single values. The calibrated values are printed, plus
     warnings: piezo baseline high (still sensor: ~2-6 counts), piezo off-centre (mid far from ~1950), mic baseline
     high, or a large spread over the calibration (movement / noise).
 17. Recalibrate without restarting: press r in the bridge window, or publish "recalibrate" to
     sentrymesh/<node>/control (MQTT). The next --calib-s seconds become the new calibration.
 18. --diag: each line also shows mic dBFS, piezo ratio over its baseline, impulse count, piezo mid level and the
     footstep rule's impacts in the last 3 s, so "why is nothing detected" can be read off live.
 19. Group display (Phase 5e, device model only): raw class probabilities averaged over the last 9 sound windows
     (5 s; reset on a quiet window), summed into background / person / tool (dig + cut) / vehicle; shown as
     "group tool 72%" or "group type unclear (tool 45%)" when the top group is under 0.6. Mic alerts add "group"
     (or "unclear") and "group_conf". Display only: alert class, gate and threat score unchanged.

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
from vibration_detector import (ENERGY_X, IMPULSE_MIN, IMPULSE_SIGMA, NOMINAL_MID, FootstepRule,
                                VibrationDetector)

HEADER = b"\xa5\x5a"
BLOCK = 200
PACKET = 2 + BLOCK * 4
FIRMWARE = "mic-bridge-0.2"
NOISE = "normal_noise"
WALK = "walk_run"
EPS = 1e-6          # RMS floor (normalised ADC units) so a silent channel gives a finite dB level


# Presets (16). LIVE values chosen for the observed live problem (baseline inflated by start-up movement, walking only
# 1.2-1.5x); REPLAY = the behaviour all recorded/evaluated numbers were made with.
PRESETS = {"live": dict(quiet_factor=1.5, calib_s=10.0, calib_pct=20.0),
           "replay": dict(quiet_factor=2.0, calib_s=3.0, calib_pct=50.0)}
# Calibration warnings (thresholds set by hand, to be checked on the hardware):
PIEZO_BASE_HIGH = 15.0       # counts: a still piezo reads ~2-6 counts RMS (ADC noise); recordings with handling 20-340
PIEZO_MID_WARN = 200.0       # counts from NOMINAL_MID (~1950, buffered 1.65 V reference); the detector's fault = 300
MIC_BASE_HIGH_DBFS = -18.0   # quiet-room mic floor above this = loud room or movement (recordings: -28..-11 dBFS,
                             # the loud ones are playback-noise takes)
CALIB_SPREAD_X = 3.0         # 80th / 20th percentile of the calibration windows' RMS: above = it was not quiet


def calib_windows(calib_s):
    """Number of 1 s windows (0.5 s hop) in calib_s seconds of stream; 3 s -> 5 (the old calibration)."""
    return max(1, int(round((calib_s - WIN / FS) / (HOP / FS))) + 1)


def calibration_warnings(mic_rms, piezo_rms_counts, mic_base, det):
    """Hints printed after a calibration. mic_rms: normalised window RMS; piezo_rms_counts: window RMS in counts."""
    out = []
    if det.base_rms > PIEZO_BASE_HIGH:
        out.append(f"piezo baseline high ({det.base_rms:.1f} counts; a still sensor gives ~2-6): keep the box still "
                   f"and press r")
    if abs(det.base_mid - NOMINAL_MID) > PIEZO_MID_WARN:
        out.append(f"piezo off-centre (mid {det.base_mid:.0f} counts, expected ~{NOMINAL_MID:.0f}): check wiring "
                   f"(piezo, 1.65 V reference, GPIO5)")
    if db(mic_base) > MIC_BASE_HIGH_DBFS:
        out.append(f"mic baseline high ({db(mic_base):.1f} dBFS): quiet the room, keep still and press r")
    for name, v in (("mic", mic_rms), ("piezo", piezo_rms_counts)):
        lo, hi = np.percentile(v, [20, 80])
        if lo > 0 and hi / lo > CALIB_SPREAD_X:
            out.append(f"{name} level varied {hi / lo:.0f}x during calibration (movement or noise): press r when "
                       f"still")
    return out


class Keys:
    """Single key presses in the console window (Windows msvcrt); no-op elsewhere."""
    def __init__(self):
        try:
            import msvcrt
            self.m = msvcrt
        except ImportError:
            self.m = None

    def poll(self):
        out = []
        while self.m and self.m.kbhit():
            ch = self.m.getwch()
            if ch in ("\x00", "\xe0"):
                self.m.getwch()
                continue
            out.append(ch.lower())
        return out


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


def footstep_alert(node, step, pz):
    """Alert from the piezo footstep rule (not the mic): walk_run, confidence = threat = rule strength."""
    return {"node_id": node, "timestamp": datetime.now(timezone.utc).isoformat(), "class": WALK,
            "confidence": step["strength"], "verified": False, "source": "vibration", "threat": step["strength"],
            "vibration": pz["level"], "vib_class": pz["vib_class"], "vib_conf": pz["vib_conf"],
            "steps": step["steps"], "step_rate_hz": step["rate_hz"]}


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


GROUP_OF_CODE = {"normal_noise": "background", "walk_run": "person", "digging": "tool", "climbing_cutting": "tool",
                 "vehicle": "vehicle"}     # = phase5e.GROUP_OF_CODE (test_phase5e checks the offline helpers)
GROUP_ABSTAIN = 0.6


class GroupDisplay:
    """4-class display (19): mean of the raw class probabilities over the last k sound windows (5 s), summed per
    group (background / person / tool = dig + cut / vehicle). 'type unclear' when the top group is under 0.6.
    reset() on a quiet window (like the smoother). Display only: the alert gate and the threat score are unchanged."""
    GROUPS = ["background", "person", "tool", "vehicle"]

    def __init__(self, classes, k=9, thr=GROUP_ABSTAIN):
        self.hist = deque(maxlen=k)
        self.thr = thr
        self.M = np.zeros((len(classes), 4))
        for i, c in enumerate(classes):
            self.M[i, self.GROUPS.index(GROUP_OF_CODE[c])] = 1.0

    def reset(self):
        self.hist.clear()

    def __call__(self, proba):
        self.hist.append(np.asarray(proba, dtype=float))
        g = np.mean(self.hist, axis=0) @ self.M
        k = int(g.argmax())
        return self.GROUPS[k], float(g[k]), bool(g[k] >= self.thr)

    @staticmethod
    def text(group, conf, sure):
        return f"{group} {conf:.0%}" if sure else f"type unclear ({group} {conf:.0%})"


class PiezoAnalyzer:
    """Rule-based vibration detector + health; the simulation-trained piezo classifier runs only on vibration."""
    def __init__(self, model_path=ROOT / "models" / "piezo_sim.joblib"):
        self.det = VibrationDetector()
        self.model = self.classes = None
        if model_path is not None and Path(model_path).exists():
            import joblib
            b = joblib.load(model_path)
            self.model, self.classes = b["model"], b["classes"]

    def calibrate(self, windows, pct=50.0):
        self.det.calibrate([np.asarray(w, dtype=np.float32) for w in windows], pct)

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
    def __init__(self, path, realtime=True, lead_s=3.0):
        from scipy.signal import resample_poly
        rng = np.random.default_rng(0)
        try:
            import soundfile as sf
            info = sf.info(path)
            if info.channels == 2 and info.samplerate == FS and info.subtype == "PCM_16":
                a, _ = sf.read(path, dtype="int16", always_2d=True)
                self.raw, self.piezo = a[:, 0].astype(np.float32), a[:, 1].astype(np.float32)
                self.device = True
            else:
                a, sr = sf.read(path, dtype="float32", always_2d=True)
                a = resample_poly(a.mean(1), FS, sr)
                self.raw = np.clip(1900 + a / (np.max(np.abs(a)) + 1e-9) * 1500, 0, 4095)
                n = int(lead_s * FS)
                self.raw = np.concatenate([np.full(n, 1900.0) + rng.normal(0, 20, n), self.raw])
                self.piezo = np.round(1950.0 + rng.normal(0, 4, len(self.raw))).astype(np.float32)
                self.device = False
        except ImportError:
            from scipy.io import wavfile
            sr, a = wavfile.read(path)
            if a.ndim == 2 and a.shape[1] == 2 and sr == FS and a.dtype == np.int16:
                self.raw, self.piezo = a[:, 0].astype(np.float32), a[:, 1].astype(np.float32)
                self.device = True
            else:
                af = a.astype(np.float32)
                if np.max(np.abs(af)) > 2.0:
                    af = af / 32768.0
                af = resample_poly(af.mean(1) if af.ndim > 1 else af, FS, sr)
                self.raw = np.clip(1900 + af / (np.max(np.abs(af)) + 1e-9) * 1500, 0, 4095)
                n = int(lead_s * FS)
                self.raw = np.concatenate([np.full(n, 1900.0) + rng.normal(0, 20, n), self.raw])
                self.piezo = np.round(1950.0 + rng.normal(0, 4, len(self.raw))).astype(np.float32)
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
        self.control_topic = f"sentrymesh/{node}/control"     # payload "recalibrate" (or {"cmd": "recalibrate"})
        self.recalibrate = threading.Event()
        self.c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
        self.c.will_set(self.status_topic, "offline", qos=1, retain=True)
        self.c.on_connect = self._on_connect
        self.c.on_message = self._on_message
        self.c.connect(host, port)
        self.c.loop_start()
        self.stop = threading.Event()
        threading.Thread(target=self._heartbeat, daemon=True).start()

    def _on_connect(self, c, u, f, rc, p=None):
        c.publish(self.status_topic, "online", qos=1, retain=True)
        c.subscribe(self.control_topic, qos=1)

    def _on_message(self, c, u, msg):
        try:
            text = msg.payload.decode("utf-8", "replace").strip()
            cmd = json.loads(text).get("cmd") if text.startswith("{") else text
        except (ValueError, AttributeError):
            return
        if str(cmd).lower() == "recalibrate":
            self.recalibrate.set()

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
    p.add_argument("--live", action="store_true",
                   help="LIVE preset (automatic for --port/--udp/--tcp): quiet 1.5x, 10 s calibration, 20th percentile")
    p.add_argument("--quiet-factor", type=float,
                   help="window is 'quiet' below this x baseline loudness (preset: live 1.5, replay 2.0)")
    p.add_argument("--calib-s", type=float, help="calibration length in s (preset: live 10, replay 3)")
    p.add_argument("--calib-pct", type=float, help="baseline percentile of the calibration windows (live 20, replay 50)")
    p.add_argument("--diag", action="store_true",
                   help="per window also print mic dBFS, piezo ratio, impulses, piezo mid, footstep impacts")
    p.add_argument("--no-footstep-rule", action="store_true",
                   help="turn off the piezo footstep rule (walk_run alerts from vibration impacts; not field-validated)")
    p.add_argument("--record", help="save raw mic+piezo to <name>.wav (2 channels, 4 kHz) for future training")
    p.add_argument("--small", action="store_true", help="use only the small model")
    p.add_argument("--robust", action="store_true", help="use only the robust model")
    p.add_argument("--no-telemetry", action="store_true", help="do not publish telemetry (alerts/heartbeats only)")
    p.add_argument("--legacy", action="store_true", help="old ESC-50 mic models instead of the device-adapted one")
    p.add_argument("--model", choices=("v1", "v2"), default="v2", help="device mic model version (default v2; v1 fallback)")
    p.add_argument("--no-piezo-model", action="store_true", help="vibration detector only, no piezo classifier")
    a = p.parse_args()
    if sum(x is not None for x in (a.port, a.wav, a.udp, a.tcp)) != 1:
        p.error("give one of --port COM12 (ESP32 over USB), --udp 5005 / --tcp 5005 (ESP32 over Wi-Fi) or --wav file")
    preset = "live" if (a.live or a.wav is None) else "replay"
    for k, v in PRESETS[preset].items():
        if getattr(a, k) is None:
            setattr(a, k, v)
    n_calib = calib_windows(a.calib_s)
    print(f"Preset {preset.upper()}: quiet gate {a.quiet_factor:g}x, calibration {a.calib_s:g} s ({n_calib} windows, "
          f"baseline = {a.calib_pct:g}th percentile)")

    bundle = load_models(SimpleNamespace(small=a.small, robust=a.robust, legacy=a.legacy, model=a.model))
    classes = bundle["classes"]
    smoother = ProbaSmoother(bundle.get("smooth", 1))
    if bundle.get("smooth"):
        print(f"Smoothing: class probabilities averaged over the last {bundle['smooth']} sound windows")
    groups = GroupDisplay(classes) if all(c in GROUP_OF_CODE for c in classes) and "digging" in classes else None
    if groups:
        print("Group display: background / person / tool / vehicle over the last 5 s of sound "
              f"('type unclear' under {GROUP_ABSTAIN:.0%}); alerts and threat unchanged")
    piezo_an = PiezoAnalyzer(None if a.no_piezo_model else ROOT / "models" / "piezo_sim.joblib")
    print("Piezo: rule-based vibration detector" + (" + simulation-trained piezo classifier (not field-validated)"
                                                    if piezo_an.model is not None else " only (no piezo model)"))
    footsteps = None if a.no_footstep_rule else FootstepRule(FS)
    print("Footstep rule: " + ("OFF" if footsteps is None else "on (piezo impacts at a walking rate -> walk_run; "
                                                               "NOT field-validated)"))
    if a.udp is not None or a.tcp is not None:
        kind = "UDP" if a.udp is not None else "TCP"
        src = (UdpSource if kind == "UDP" else TcpSource)(a.udp if kind == "UDP" else a.tcp, offline_after=a.offline_after,
                                                           node_ip=a.node_ip)
        print(f"Listening for the ESP32 on {kind} port {src.port}" + (f" (node {a.node_ip} only)" if a.node_ip else "")
              + f"; status offline after {a.offline_after:g} s without packets")
    else:
        src = SerialSource(a.port) if a.port else WavSource(a.wav, lead_s=a.calib_s)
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
    keys = Keys()
    print(f"Calibrating: keep the box still and quiet for {a.calib_s:g} s... (later: press r, or publish "
          f"'recalibrate' to sentrymesh/{a.node}/control, to recalibrate)")
    try:
        while True:
            mic, piezo = src.read()
            if udp:
                if pub and udp.peer:
                    pub.ip = udp.peer
                if udp.take_gap():         # samples missing: drop every window that would span the gap
                    mic_buf.clear(); piezo_buf.clear(); since_last = 0
                    smoother.reset(); run_cls, run_len = None, 0
                    if footsteps:
                        footsteps.reset()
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
            if "r" in keys.poll() or (pub and pub.recalibrate.is_set()):
                if pub:
                    pub.recalibrate.clear()
                baseline, calib, piezo_calib, piezo_wins = None, [], [], []
                smoother.reset(); run_cls, run_len = None, 0
                if footsteps:
                    footsteps.reset()
                print(f"{datetime.now().strftime('%H:%M:%S')}  RECALIBRATING: keep the box still and quiet for "
                      f"{a.calib_s:g} s...")
            if baseline is None:
                calib.append(rms)
                piezo_calib.append(prms)
                piezo_wins.append(pw)
                if len(calib) >= n_calib:
                    baseline = float(np.percentile(calib, a.calib_pct))
                    piezo_base = float(np.percentile(piezo_calib, a.calib_pct))
                    piezo_an.calibrate(piezo_wins, a.calib_pct)
                    d = piezo_an.det
                    print(f"Calibrated ({len(calib)} windows, {a.calib_pct:g}th pct): mic baseline {baseline:.4f} "
                          f"({db(baseline):.1f} dBFS; windows {db(min(calib)):.1f}..{db(max(calib)):.1f} dBFS; "
                          f"'sound' above {a.quiet_factor:g}x = {db(a.quiet_factor * baseline):.1f} dBFS)")
                    print(f"            piezo baseline {d.base_rms:.1f} counts RMS (windows "
                          f"{min(piezo_calib) * 2048:.1f}..{max(piezo_calib) * 2048:.1f}), mid {d.base_mid:.0f}; "
                          f"vibration >= {ENERGY_X:g}x = {ENERGY_X * d.base_rms:.0f} counts RMS or an impulse "
                          f"> {max(IMPULSE_SIGMA * d.base_rms, IMPULSE_MIN):.0f} counts")
                    for w in calibration_warnings(calib, [x * 2048 for x in piezo_calib], baseline, d):
                        print(f"  WARNING: {w}")
                    print("Listening... (r = recalibrate, Ctrl+C = stop)\n")
                continue

            pz = piezo_an.update(pw)
            step = None
            if footsteps:
                if pz["health"] == "ok":
                    step = footsteps.update(pw[-HOP:], piezo_an.det)    # the HOP new samples of this window
                else:
                    footsteps.reset()
            if pub:
                pub.set_piezo_health(pz["health"])

            now = datetime.now().strftime("%H:%M:%S")
            if rms < a.quiet_factor * baseline:
                cls, conf, tag = NOISE, 1.0, "quiet"
                threat = 0.0
                smoother.reset()
                if groups:
                    groups.reset()
                grp = ("background", 1.0, True) if groups else None
            else:
                if "predict_windows" in bundle:
                    raw = bundle["predict_windows"]([x])[0]
                else:
                    feats = acoustic_features(x)[None, :]
                    raw = sum(wt * m.predict_proba(feats) for _, m, wt in bundle["models"])[0]
                proba = smoother(raw)
                k = int(proba.argmax())
                cls, conf, tag = classes[k], float(proba[k]), "sound"
                threat = threat_score(proba, list(classes))
                grp = groups(raw) if groups else None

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
            if grp and tag == "sound":
                line += f"  group {GroupDisplay.text(*grp)}"
            if link:
                jit = "--" if link["jitter_ms"] is None else f"{link['jitter_ms']:.0f}"
                line += f"  link loss {link['loss_pct']:.1f}% jit {jit}ms"
            if a.diag:
                line += (f"  [diag mic {db(rms):.1f} dBFS | piezo {pz['ratio']:.1f}x imp {pz['impulses']} "
                         f"mid {float(np.median(pw)):.0f}" + (f" impacts3s {len(footsteps.onsets)}" if footsteps else "")
                         + "]")
            if step:
                line += f"  steps {step['steps']} @{step['rate_hz']:.1f}/s"
            fire = run_len >= a.consecutive and time.time() - last_alert.get(cls, 0) > a.cooldown
            packet = None
            if fire:
                last_alert[cls] = time.time()
                packet = {"node_id": a.node, "timestamp": datetime.now(timezone.utc).isoformat(),
                          "class": cls, "confidence": round(conf, 2), "verified": False, "source": "mic",
                          "vibration": pz["level"], "vib_class": pz["vib_class"], "vib_conf": pz["vib_conf"],
                          "threat": None if threat is None else round(threat, 2)}
                if grp:      # extra fields (the backend ignores them)
                    packet.update(group=grp[0] if grp[2] else "unclear", group_conf=round(grp[1], 2))
                line += "   >>> ALERT"
            elif step and time.time() - last_alert.get(WALK, 0) > a.cooldown:
                last_alert[WALK] = time.time()
                packet = footstep_alert(a.node, step, pz)
                line += f"   >>> ALERT Walk/Run (footsteps, vibration {step['strength']:.0%})"
            if packet:
                line += " sent to dashboard" if pub else " (not sent: --no-mqtt)"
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
