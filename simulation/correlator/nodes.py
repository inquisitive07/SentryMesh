"""Node positions along the fence (sim nodes + real nodes) and their online state."""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from sim.world import World  # geometry only (perimeter, point_at); no ground truth


@dataclass
class NodeInfo:
    node_id: str
    s: float                 # position along the fence (m)
    xy: tuple[float, float]
    real: bool = False
    state: str = "unknown"   # unknown | online | offline
    has_telemetry: bool = False
    last_seen: float = -np.inf


@dataclass
class NodeMap:
    length: float
    spacing: float
    world: World
    nodes: dict[str, NodeInfo] = field(default_factory=dict)

    @classmethod
    def from_config(cls, cfg: dict) -> "NodeMap":
        world = World(cfg)
        spacing = (cfg.get("correlator") or {}).get("node_spacing_m") or world.length / max(len(world.nodes), 1)
        nm = cls(world.length, float(spacing), world)
        for site in world.nodes:
            nm.nodes[site.node_id] = NodeInfo(site.node_id, float(site.s), tuple(map(float, site.xy)))
        for rn in cfg["world"].get("real_nodes") or []:
            s = float(rn["s"]) % world.length
            nm.nodes[rn["id"]] = NodeInfo(rn["id"], s, tuple(map(float, world.point_at(s))), real=True)
        return nm

    # --- geometry ---------------------------------------------------------------------------------
    def arc_diff(self, a: float, b: float) -> float:
        """Signed shortest arc from a to b (positive = increasing s), in (-L/2, L/2]."""
        d = (b - a) % self.length
        return d - self.length if d > self.length / 2 else d

    def arc_dist(self, a: float, b: float) -> float:
        return abs(self.arc_diff(a, b))

    def wrap(self, s: float) -> float:
        return s % self.length

    def xy(self, s: float) -> tuple[float, float]:
        p = self.world.point_at(s)
        return float(p[0]), float(p[1])

    def known(self, node_id: str) -> bool:
        return node_id in self.nodes

    def s_of(self, node_id: str) -> float:
        return self.nodes[node_id].s

    def ordered(self) -> list[NodeInfo]:
        return sorted(self.nodes.values(), key=lambda n: n.s)

    def neighbours(self, node_id: str) -> tuple[NodeInfo, NodeInfo]:
        """Previous and next node along the fence (all nodes, any state)."""
        order = self.ordered()
        i = [n.node_id for n in order].index(node_id)
        return order[i - 1], order[(i + 1) % len(order)]

    def online(self) -> list[NodeInfo]:
        return [n for n in self.nodes.values() if n.state == "online"]

    def offline(self) -> list[NodeInfo]:
        return [n for n in self.nodes.values() if n.state == "offline"]

    # --- state ------------------------------------------------------------------------------------
    def seen(self, node_id: str, t: float):
        n = self.nodes.get(node_id)
        if n is not None:
            n.last_seen = t
            if n.state != "offline":  # an explicit 'offline' wins until the node says 'online' again
                n.state = "online"

    def set_status(self, node_id: str, status: str, t: float):
        n = self.nodes.get(node_id)
        if n is not None and status in ("online", "offline"):
            n.state = status
            n.last_seen = t
