"""Perimeter geometry: closed fence polyline, node placement, distances and fence positions."""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .geo import GeoFrame, active_site, camera_center, frame_from_config, local_perimeter


@dataclass(frozen=True)
class NodeSite:
    node_id: str
    s: float          # arc-length position along the fence (m)
    xy: np.ndarray    # local coordinates (m)


class World:
    def __init__(self, cfg: dict):
        w = cfg["world"]
        self.geo: GeoFrame | None = frame_from_config(cfg)
        pts = local_perimeter(cfg)   # geo.perimeter_latlon replaces world.perimeter when set
        if len(pts) < 3:
            raise ValueError("perimeter needs at least 3 points")
        self.vertices = pts
        self.seg_a = pts
        self.seg_b = np.roll(pts, -1, axis=0)
        seg_len = np.linalg.norm(self.seg_b - self.seg_a, axis=1)
        self.seg_len = seg_len
        self.seg_start_s = np.concatenate([[0.0], np.cumsum(seg_len)[:-1]])
        self.length = float(seg_len.sum())
        site = active_site(cfg)
        gate = dict(w["gate"])
        if site is not None and site.get("gate"):
            gate.update(site["gate"])   # the site's gate replaces world.gate (s: null -> use side)
        if gate.get("s") is not None:
            self.gate_s = float(gate["s"]) % self.length
        elif gate.get("side"):
            self.gate_s = self.side_midpoint_s(gate["side"])
        else:
            raise ValueError("gate needs s (arc length) or side (north/south/east/west)")
        self.gate_width = float(gate.get("width_m", 0.0))
        self.gate_xy = self.point_at(self.gate_s)

        n = w["nodes"]
        offset = float(n.get("offset_m", 0.0))
        if n.get("spacing_m"):
            spacing = float(n["spacing_m"])
            count = int(self.length // spacing)
        else:
            count = int(n["count"])
            spacing = self.length / count
        first = int(n.get("first_id", 2))
        self.nodes = [
            NodeSite(f"sim_{first + i:02d}", (offset + i * spacing) % self.length,
                     self.point_at((offset + i * spacing) % self.length))
            for i in range(count)
        ]
        self.node_xy = np.array([nd.xy for nd in self.nodes])
        # CCTV cameras with local centres (config may give center or center_latlon)
        self.cameras = [dict(c, center=camera_center(c, self.geo).tolist()) for c in cfg.get("cctv", {}).get("cameras", [])]

    def side_midpoint_s(self, side: str) -> float:
        """Arc length of the middle of the fence side that faces compass `side` (north/south/east/west): the segment
        whose outward normal points most that way (ties: the longer one). Needs a geo frame or an east/north
        local frame."""
        bearing = {"north": 0.0, "east": 90.0, "south": 180.0, "west": 270.0}[str(side).lower()]
        heading = self.geo.heading_deg if self.geo is not None else 90.0
        best, best_key = 0, None
        for i in range(len(self.seg_a)):
            d = (self.seg_b[i] - self.seg_a[i]) / self.seg_len[i]
            out = np.array([d[1], -d[0]])   # right of travel = outside for a counter-clockwise fence
            b = (heading - np.degrees(np.arctan2(out[1], out[0]))) % 360.0
            key = (round(np.cos(np.radians(b - bearing)), 2), self.seg_len[i])
            if best_key is None or key > best_key:
                best, best_key = i, key
        return float(self.seg_start_s[best] + self.seg_len[best] / 2)

    def latlon(self, x: float, y: float) -> tuple[float, float] | None:
        return None if self.geo is None else self.geo.to_latlon(x, y)

    def point_at(self, s: float) -> np.ndarray:
        """Point on the fence at arc-length s (wraps around)."""
        s = s % self.length
        i = int(np.searchsorted(self.seg_start_s, s, side="right") - 1)
        frac = (s - self.seg_start_s[i]) / self.seg_len[i]
        return self.seg_a[i] + frac * (self.seg_b[i] - self.seg_a[i])

    def project(self, p) -> tuple[float, float]:
        """(arc-length of the closest fence point, distance from p to the fence)."""
        p = np.asarray(p, dtype=float)
        d = self.seg_b - self.seg_a
        t = np.clip(np.einsum("ij,ij->i", p - self.seg_a, d) / (self.seg_len ** 2), 0.0, 1.0)
        closest = self.seg_a + t[:, None] * d
        dist = np.linalg.norm(closest - p, axis=1)
        i = int(np.argmin(dist))
        return float(self.seg_start_s[i] + t[i] * self.seg_len[i]), float(dist[i])

    def distances(self, p) -> np.ndarray:
        """Straight-line distance from p to every node, in node order."""
        return np.linalg.norm(self.node_xy - np.asarray(p, dtype=float), axis=1)

    def fence_offset_point(self, s: float, offset_m: float) -> np.ndarray:
        """Point at arc-length s, moved offset_m perpendicular to the fence (positive = left of travel
        direction; for a counter-clockwise perimeter that is inside)."""
        s = s % self.length
        i = int(np.searchsorted(self.seg_start_s, s, side="right") - 1)
        d = (self.seg_b[i] - self.seg_a[i]) / self.seg_len[i]
        normal = np.array([-d[1], d[0]])
        return self.point_at(s) + offset_m * normal
