"""Simulation engine: advances time, computes signals, ticks nodes, returns ground-truth records.

No pacing, no file I/O, no visualisation: sim/run.py (or any future front-end) drives it.
"""
from __future__ import annotations

import copy
from dataclasses import dataclass, field
from datetime import datetime
from typing import Callable

import numpy as np

from .events import Event, event_from_dict
from .node import Classifier, SimNode
from .publisher import NullPublisher
from .signal import SignalModel
from .world import World


def deep_merge(base: dict, override: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in (override or {}).items():
        out[k] = deep_merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out


@dataclass
class StepResult:
    t: float
    timestamp: str
    ticks: list[dict] = field(default_factory=list)
    alerts: list[dict] = field(default_factory=list)
    events: list[dict] = field(default_factory=list)
    messages: list[dict] = field(default_factory=list)   # everything nodes published this step


class RecordingPublisher:
    """Wraps the real/null publisher and keeps a copy of every published message (-> messages.csv),
    so the correlator can replay exactly what it would have received over MQTT."""

    def __init__(self, inner):
        self.inner = inner
        self.buffer: list[tuple[str, str]] = []

    @property
    def enabled(self):
        return self.inner.enabled

    def __getattr__(self, name):  # host, port, ...
        return getattr(self.inner, name)

    def connect(self, node_id, status_topic):
        self.inner.connect(node_id, status_topic)

    def publish(self, node_id, topic, payload, retain=False):
        self.buffer.append((topic, payload))
        self.inner.publish(node_id, topic, payload, retain=retain)

    def disconnect(self, node_id):
        self.inner.disconnect(node_id)

    def close(self):
        self.inner.close()

    def drain(self) -> list[tuple[str, str]]:
        out, self.buffer = self.buffer, []
        return out


class Simulation:
    def __init__(self, cfg: dict, scenario: dict, seed: int = 1, publisher=None):
        self.cfg = deep_merge(cfg, scenario.get("config_overrides", {}))
        self.scenario = scenario
        self.rng = np.random.default_rng(seed)
        self.world = World(self.cfg)
        self.events: list[Event] = [event_from_dict(d, self.world, i) for i, d in enumerate(scenario.get("events", []))]
        self.signal = SignalModel(self.cfg, self.world, self.rng)
        self.classifier = Classifier(self.cfg, self.rng)
        self.pub = RecordingPublisher(publisher or NullPublisher())
        floor_db = 20 * np.log10(self.signal.floor.max(axis=1))
        self.nodes = [SimNode(site.node_id, self.cfg, self.classifier, self.pub, floor_db[i])
                      for i, site in enumerate(self.world.nodes)]
        self.dt = float(self.cfg["node"]["tick_s"])
        self.duration = float(scenario["duration"])
        self.cameras = self.cfg["cctv"]["cameras"]
        self.cctv_outages = scenario.get("cctv_outages", [])
        self.failures = {f["node"]: float(f["at"]) for f in scenario.get("node_failures", [])}
        unknown = set(self.failures) - {n.node_id for n in self.nodes}
        if unknown:
            raise ValueError(f"node_failures name unknown nodes: {sorted(unknown)}")
        self.t = 0.0
        self.started = False

    # --- CCTV -------------------------------------------------------------------------------------
    def camera_online(self, cam_id: str, t: float) -> bool:
        for o in self.cctv_outages:
            if o["camera"] in (cam_id, "all") and float(o.get("start", 0)) <= t < float(o.get("end", np.inf)):
                return False
        return True

    def verified(self, ev: Event | None, t: float) -> bool:
        if ev is None or ev.is_environment:
            return False
        p = ev.position(t)
        return any(self.camera_online(c["id"], t)
                   and np.linalg.norm(p - np.asarray(c["center"], float)) <= float(c["radius_m"])
                   for c in self.cameras)

    # --- stepping ---------------------------------------------------------------------------------
    def start(self, now: datetime):
        for node in self.nodes:
            node.start(0.0, now)
        self.started = True

    def done(self) -> bool:
        return self.t > self.duration + 1e-9

    def step(self, now: datetime) -> StepResult:
        t = self.t
        ts = now.isoformat()
        res = StepResult(t, ts)
        for node in self.nodes:
            if node.online and node.node_id in self.failures and t >= self.failures[node.node_id]:
                node.kill()

        active = [e for e in self.events if e.active(t)]
        for ev in active:
            row = {"t": t, "timestamp": ts, "event_id": ev.id, "type": ev.type, "strength": ev.strength,
                   "x": "", "y": "", "fence_s": "", "fence_dist_m": ""}
            p = ev.position(t)
            if p is not None:
                s, dist = self.world.project(p)
                row.update(x=round(p[0], 2), y=round(p[1], 2), fence_s=round(s, 2), fence_dist_m=round(dist, 2))
            res.events.append(row)

        sigs = self.signal.step(t, self.events)
        sources = [(e, self.world.distances(e.position(t))) for e in active if not e.is_environment]
        input_map = self.cfg["classifier"]["input_class"]

        for i, (node, sig) in enumerate(zip(self.nodes, sigs)):
            ev = sig.dominant
            true_cls = input_map["background" if ev is None else ev.type]
            out = node.tick(t, now, sig, true_cls, self.verified(ev, t))
            near_ev, near_d = None, np.nan
            for e, d in sources:
                if np.isnan(near_d) or d[i] < near_d:
                    near_ev, near_d = e, float(d[i])
            res.ticks.append({
                "t": t, "timestamp": ts, "node_id": node.node_id, "online": int(node.online),
                "nearest_event_id": near_ev.id if near_ev else "", "nearest_event_type": near_ev.type if near_ev else "",
                "nearest_distance_m": "" if near_ev is None else round(near_d, 2),
                "dominant_source": "background" if ev is None else ev.id,
                "classifier_input": true_cls,
                "snr_vib_db": round(float(sig.snr_db[0]), 2), "snr_ac_db": round(float(sig.snr_db[1]), 2),
                "detected": int(out.detected),
                "predicted_class": out.predicted if node.online else "",
                "confidence": "" if out.confidence is None else out.confidence,
                "alert": int(out.alert is not None),
            })
            if out.alert:
                res.alerts.append({
                    "t": t, "timestamp": ts, "node_id": node.node_id, "class": out.alert["class"],
                    "confidence": out.alert["confidence"], "verified": out.alert["verified"],
                    "source_event_id": "background" if ev is None else ev.id,
                    "source_type": "background" if ev is None else ev.type,
                    "source_distance_m": "" if np.isnan(sig.dominant_distance) else round(sig.dominant_distance, 2),
                    "published": int(self.pub.enabled), "payload": _json(out.alert),
                })
        res.messages = [{"t": t, "timestamp": ts, "topic": tp, "payload": p} for tp, p in self.pub.drain()]
        self.t = round(t + self.dt, 6)
        return res

    def stop(self):
        self.pub.close()


def _json(d: dict) -> str:
    import json
    return json.dumps(d)


def run_headless(cfg: dict, scenario: dict, seed: int, clock: Callable[[float], datetime]) -> list[StepResult]:
    """Run a whole scenario without MQTT or pacing (used by tests and evaluation)."""
    sim = Simulation(cfg, scenario, seed)
    sim.start(clock(0.0))
    out = []
    while not sim.done():
        out.append(sim.step(clock(sim.t)))
    sim.stop()
    return out
