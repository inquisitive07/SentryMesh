"""Simulated sensor node: detection, classification (confusion matrix), alert gate, heartbeats, failure."""
from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime

import numpy as np

from .signal import NodeSignal

NOISE = "normal_noise"


class Classifier:
    """Draws a predicted class from the confusion-matrix row of the true class; confidence rises with SNR."""

    def __init__(self, cfg: dict, rng: np.random.Generator):
        c = cfg["classifier"]
        self.classes: list[str] = list(c["classes"])
        self.confusion = {}
        for true_cls, row in c["confusion"].items():
            row = np.asarray(row, dtype=float)
            if len(row) != len(self.classes) or abs(row.sum() - 1.0) > 1e-6:
                raise ValueError(f"confusion row {true_cls!r} must have {len(self.classes)} entries summing to 1")
            self.confusion[true_cls] = row
        self.input_class = dict(c["input_class"])
        k = c["confidence"]
        self.c_min, self.c_max = float(k["c_min"]), float(k["c_max"])
        self.scale = float(k["snr_scale_db"])
        self.noise = float(k["noise_std"])
        self.wrong_scale = float(k["wrong_class_scale"])
        self.thr = float(cfg["node"]["detect_snr_db"])
        self.rng = rng

    def classify(self, true_cls: str, snr_db: float) -> tuple[str, float]:
        pred = self.classes[self.rng.choice(len(self.classes), p=self.confusion[true_cls])]
        excess = max(snr_db - self.thr, 0.0)
        conf = self.c_min + (self.c_max - self.c_min) * (1 - np.exp(-excess / self.scale))
        if pred != true_cls:
            conf *= self.wrong_scale
        conf += self.rng.normal(0.0, self.noise)
        return pred, round(float(np.clip(conf, 0.0, 1.0)), 2)


class AlertGate:
    """Same rule as the real node: the same non-noise class on N consecutive ticks with confidence >= min,
    and at most one alert per class per cooldown period."""

    def __init__(self, min_conf: float = 0.5, consecutive: int = 2, cooldown_s: float = 3.0):
        self.min_conf = min_conf
        self.consecutive = consecutive
        self.cooldown_s = cooldown_s
        self.streak_cls: str | None = None
        self.streak = 0
        self.last_alert: dict[str, float] = {}

    def update(self, t: float, cls: str, conf: float | None) -> bool:
        if cls == NOISE or conf is None or conf < self.min_conf:
            self.streak_cls, self.streak = None, 0
            return False
        if cls == self.streak_cls:
            self.streak += 1
        else:
            self.streak_cls, self.streak = cls, 1
        if self.streak >= self.consecutive and t - self.last_alert.get(cls, -np.inf) >= self.cooldown_s:
            self.last_alert[cls] = t
            self.streak_cls, self.streak = None, 0
            return True
        return False


@dataclass
class TickOutput:
    detected: bool
    true_cls: str
    predicted: str | None
    confidence: float | None
    alert: dict | None


class SimNode:
    def __init__(self, node_id: str, cfg: dict, classifier: Classifier, publisher, noise_floor_db: float = 0.0):
        self.node_id = node_id
        # Quiet noise floor (dB re nominal) the node measured at installation; reported in telemetry.
        self.noise_floor_db = round(float(noise_floor_db), 2)
        self.telemetry = bool((cfg.get("telemetry") or {}).get("enabled", False))
        n = cfg["node"]
        self.thr = float(n["detect_snr_db"])
        self.heartbeat_s = float(n["heartbeat_s"])
        self.firmware = cfg["mqtt"]["firmware_version"]
        prefix = cfg["mqtt"]["topic_prefix"]
        self.topic = {k: f"{prefix}/{node_id}/{k}" for k in ("alert", "heartbeat", "status", "telemetry")}
        self.gate = AlertGate(float(n["alert_min_confidence"]), int(n["alert_consecutive_ticks"]),
                              float(n["alert_cooldown_s"]))
        self.classifier = classifier
        self.pub = publisher
        self.online = False
        self.started_t = 0.0
        self.next_heartbeat = 0.0

    def start(self, t: float, now: datetime):
        self.online = True
        self.started_t = t
        self.pub.connect(self.node_id, self.topic["status"])
        self.pub.publish(self.node_id, self.topic["status"], "online", retain=True)
        self.next_heartbeat = t  # heartbeat right away so the backend marks us online

    def kill(self):
        """Node failure: stop heartbeats and alerts, publish offline."""
        if not self.online:
            return
        self.online = False
        self.pub.publish(self.node_id, self.topic["status"], "offline", retain=True)
        self.pub.disconnect(self.node_id)

    def heartbeat(self, t: float, now: datetime):
        payload = {"timestamp": now.isoformat(), "firmware_version": self.firmware, "ip": "127.0.0.1",
                   "uptime_s": int(t - self.started_t)}
        self.pub.publish(self.node_id, self.topic["heartbeat"], json.dumps(payload))

    def tick(self, t: float, now: datetime, sig: NodeSignal, true_cls: str, verified: bool) -> TickOutput:
        if not self.online:
            return TickOutput(False, true_cls, None, None, None)
        if t >= self.next_heartbeat:
            self.heartbeat(t, now)
            self.next_heartbeat = t + self.heartbeat_s

        snr = float(np.max(sig.snr_db))
        detected = snr > self.thr
        if detected:
            pred, conf = self.classifier.classify(true_cls, snr)
        else:
            pred, conf = NOISE, None
        alert = None
        if self.gate.update(t, pred, conf):
            alert = {"node_id": self.node_id, "timestamp": now.isoformat(), "class": pred,
                     "confidence": conf, "verified": bool(verified)}
            self.pub.publish(self.node_id, self.topic["alert"], json.dumps(alert))
        if self.telemetry:
            self.pub.publish(self.node_id, self.topic["telemetry"], json.dumps({
                "node_id": self.node_id, "timestamp": now.isoformat(),
                "vib_level": round(float(sig.snr_db[0]), 2), "aud_level": round(float(sig.snr_db[1]), 2),
                "noise_floor": self.noise_floor_db, "top_class": pred, "top_conf": conf}))
        return TickOutput(detected, true_cls, pred, conf, alert)
