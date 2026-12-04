"""Parse MQTT topic + payload into typed messages. Bad messages are skipped (and counted), never fatal."""
from __future__ import annotations

import json
from dataclasses import dataclass


@dataclass
class Alert:
    node_id: str
    cls: str
    confidence: float
    verified: bool
    timestamp: str


@dataclass
class Telemetry:
    node_id: str
    vib_level: float
    aud_level: float
    noise_floor: float
    top_class: str
    top_conf: float | None

    @property
    def level(self) -> float:
        """Received level in dB re nominal floor: the louder channel."""
        return max(self.vib_level, self.aud_level)

    @property
    def excess_db(self) -> float:
        return self.level - self.noise_floor


@dataclass
class Status:
    node_id: str
    status: str   # online | offline


@dataclass
class Heartbeat:
    node_id: str


def parse(topic: str, payload: str | bytes, prefix: str = "sentrymesh"):
    """Returns Alert | Telemetry | Status | Heartbeat, or None for other topics. Raises ValueError on a bad payload."""
    parts = topic.split("/")
    if len(parts) != 3 or parts[0] != prefix or parts[1] == "system":
        return None
    node_id, kind = parts[1], parts[2]
    if isinstance(payload, bytes):
        payload = payload.decode("utf-8", errors="replace")
    if kind == "status":
        txt = payload.strip()
        if txt.startswith("{"):
            txt = str(json.loads(txt).get("status", ""))
        txt = txt.strip().lower()
        if txt not in ("online", "offline"):
            raise ValueError(f"bad status {payload!r}")
        return Status(node_id, txt)
    if kind == "heartbeat":
        return Heartbeat(node_id)
    if kind == "alert":
        d = json.loads(payload)
        return Alert(str(d.get("node_id", node_id)), str(d["class"]), float(d["confidence"]),
                     bool(d.get("verified", False)), str(d.get("timestamp", "")))
    if kind == "telemetry":
        d = json.loads(payload)
        conf = d.get("top_conf")
        return Telemetry(str(d.get("node_id", node_id)), float(d["vib_level"]), float(d["aud_level"]),
                         float(d.get("noise_floor", 0.0)), str(d.get("top_class", "normal_noise")),
                         None if conf is None else float(conf))
    return None
