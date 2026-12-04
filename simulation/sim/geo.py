"""Geo-referencing: local fence metres <-> WGS84 lat/lon (flat-earth ENU, fine for a site of a few hundred metres).

Used by the simulator, the correlator and (through the retained sentrymesh/sim/layout message) the viewer.
Local frame: x, y in metres. With `geo.anchor`, perimeter point 0 is at (lat, lon) and the local +x axis points
at compass bearing `heading_deg` (clockwise from north); +y is 90 deg to the left of +x.
With `geo.perimeter_latlon`, the first corner is the origin and the frame is east/north (heading 90).
"""
from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

EARTH_R = 6378137.0  # WGS84 equatorial radius (m)


@dataclass(frozen=True)
class GeoFrame:
    lat0: float
    lon0: float
    heading_deg: float = 90.0   # compass bearing of the local +x axis

    def _en(self, x: float, y: float) -> tuple[float, float]:
        h = math.radians(self.heading_deg)
        east = x * math.sin(h) - y * math.cos(h)
        north = x * math.cos(h) + y * math.sin(h)
        return east, north

    def to_latlon(self, x: float, y: float) -> tuple[float, float]:
        east, north = self._en(float(x), float(y))
        lat = self.lat0 + math.degrees(north / EARTH_R)
        lon = self.lon0 + math.degrees(east / (EARTH_R * math.cos(math.radians(self.lat0))))
        return lat, lon

    def to_local(self, lat: float, lon: float) -> tuple[float, float]:
        north = math.radians(lat - self.lat0) * EARTH_R
        east = math.radians(lon - self.lon0) * EARTH_R * math.cos(math.radians(self.lat0))
        h = math.radians(self.heading_deg)
        # inverse of _en (rotation matrix is orthonormal)
        x = east * math.sin(h) + north * math.cos(h)
        y = -east * math.cos(h) + north * math.sin(h)
        return x, y

    def bearing_deg(self, dx: float, dy: float) -> float:
        """Compass bearing of a local direction (dx, dy)."""
        return (self.heading_deg - math.degrees(math.atan2(dy, dx))) % 360.0


def frame_from_config(cfg: dict) -> GeoFrame | None:
    g = cfg.get("geo") or {}
    if g.get("perimeter_latlon"):
        lat, lon = g["perimeter_latlon"][0]
        return GeoFrame(float(lat), float(lon), 90.0)
    a = g.get("anchor")
    if a and a.get("lat") is not None and a.get("lon") is not None:
        return GeoFrame(float(a["lat"]), float(a["lon"]), float(a.get("heading_deg", 90.0)))
    return None


def local_perimeter(cfg: dict) -> np.ndarray:
    """Fence corners in local metres: geo.perimeter_latlon if set (replaces world.perimeter), else world.perimeter."""
    g = cfg.get("geo") or {}
    if g.get("perimeter_latlon"):
        frame = frame_from_config(cfg)
        return np.array([frame.to_local(float(lat), float(lon)) for lat, lon in g["perimeter_latlon"]], dtype=float)
    return np.asarray(cfg["world"]["perimeter"], dtype=float)


def camera_center(cam: dict, frame: GeoFrame | None) -> np.ndarray:
    """A camera may be given as local `center: [x, y]` or as `center_latlon: [lat, lon]`."""
    if cam.get("center_latlon") is not None:
        if frame is None:
            raise ValueError(f"camera {cam.get('id')} uses center_latlon but config has no geo section")
        return np.array(frame.to_local(*cam["center_latlon"]), dtype=float)
    return np.asarray(cam["center"], dtype=float)
