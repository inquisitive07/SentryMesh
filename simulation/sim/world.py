"""Perimeter geometry: closed fence polyline, node placement, distances and fence positions."""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .geo import GeoFrame, camera_center, frame_from_config, local_perimeter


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
        self.gate_s = float(w["gate"]["s"]) % self.length
        self.gate_width = float(w["gate"].get("width_m", 0.0))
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
