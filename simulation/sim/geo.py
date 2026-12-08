"""Geo-referencing: local fence metres <-> WGS84 lat/lon (flat-earth ENU, fine for a site of a few hundred metres).

Used by the simulator, the correlator and (through the retained sentrymesh/sim/layout message) the viewer.
Local frame: x, y in metres. With `geo.anchor`, perimeter point 0 is at (lat, lon) and the local +x axis points
at compass bearing `heading_deg` (clockwise from north); +y is 90 deg to the left of +x.
With fence corners in lat/lon (the active site in `geo.sites`, or the older `geo.perimeter_latlon`), the corners are
put in counter-clockwise order (so a positive fence offset is inside), the first of them is the origin and the frame
is east/north (heading 90).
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


def _signed_area_en(corners: list) -> float:
    """Shoelace area of lat/lon corners in an east/north plane (> 0 = counter-clockwise)."""
    lat0 = float(corners[0][0])
    c = math.cos(math.radians(lat0))
    pts = [(float(lon) * c, float(lat)) for lat, lon in corners]
    return 0.5 * sum(pts[i][0] * pts[(i + 1) % len(pts)][1] - pts[(i + 1) % len(pts)][0] * pts[i][1]
                     for i in range(len(pts)))


def ccw_corners(corners: list) -> list[list[float]]:
    """Corners as [[lat, lon], ...] in counter-clockwise order (reversed if given clockwise)."""
    pts = [[float(lat), float(lon)] for lat, lon in corners]
    return pts if _signed_area_en(pts) > 0 else pts[::-1]


def sites(cfg: dict) -> list[dict]:
    """All configured sites (geo.sites); corners may be null for sites not surveyed yet."""
    return list((cfg.get("geo") or {}).get("sites") or [])


def active_site(cfg: dict) -> dict | None:
    """The site the simulation runs on (geo.active_site), if it has corners."""
    g = cfg.get("geo") or {}
    want = g.get("active_site")
    for st in sites(cfg):
        if st.get("id") == want:
            if not st.get("corners"):
                raise ValueError(f"geo.active_site {want!r} has no corners yet")
            return st
    if want:
        raise ValueError(f"geo.active_site {want!r} is not in geo.sites")
    return None


def fence_latlon(cfg: dict) -> list[list[float]] | None:
    """Counter-clockwise fence corners in lat/lon: active site, else geo.perimeter_latlon, else None."""
    st = active_site(cfg)
    if st is not None:
        return ccw_corners(st["corners"])
    g = cfg.get("geo") or {}
    if g.get("perimeter_latlon"):
        return ccw_corners(g["perimeter_latlon"])
    return None


def frame_from_config(cfg: dict) -> GeoFrame | None:
    corners = fence_latlon(cfg)
    if corners:
        return GeoFrame(corners[0][0], corners[0][1], 90.0)
    a = (cfg.get("geo") or {}).get("anchor")
    if a and a.get("lat") is not None and a.get("lon") is not None:
        return GeoFrame(float(a["lat"]), float(a["lon"]), float(a.get("heading_deg", 90.0)))
    return None


def local_perimeter(cfg: dict) -> np.ndarray:
    """Fence corners in local metres: from lat/lon corners if configured (replace world.perimeter), else
    world.perimeter."""
    corners = fence_latlon(cfg)
    if corners:
        frame = frame_from_config(cfg)
        return np.array([frame.to_local(lat, lon) for lat, lon in corners], dtype=float)
    return np.asarray(cfg["world"]["perimeter"], dtype=float)


def point_in_polygon(lat: float, lon: float, corners: list) -> bool:
    """Ray casting in a local east/north plane (fine for a site of a few km)."""
    c = math.cos(math.radians(float(corners[0][0])))
    x, y = float(lon) * c, float(lat)
    pts = [(float(b) * c, float(a)) for a, b in corners]
    inside = False
    for i in range(len(pts)):
        (x1, y1), (x2, y2) = pts[i], pts[(i + 1) % len(pts)]
        if (y1 > y) != (y2 > y) and x < x1 + (y - y1) * (x2 - x1) / (y2 - y1):
            inside = not inside
    return inside


def site_at(cfg: dict, lat: float, lon: float) -> dict | None:
    """The first configured site (with corners) whose fence contains the point, else None."""
    for st in sites(cfg):
        if st.get("corners") and point_in_polygon(lat, lon, st["corners"]):
            return st
    return None


def camera_center(cam: dict, frame: GeoFrame | None) -> np.ndarray:
    """A camera may be given as local `center: [x, y]` or as `center_latlon: [lat, lon]`."""
    if cam.get("center_latlon") is not None:
        if frame is None:
            raise ValueError(f"camera {cam.get('id')} uses center_latlon but config has no geo section")
        return np.array(frame.to_local(*cam["center_latlon"]), dtype=float)
    return np.asarray(cam["center"], dtype=float)
