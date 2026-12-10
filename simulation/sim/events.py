"""Scenario events: point/moving intrusion sources and spatially uniform environmental noise."""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from .world import World

INTRUSION_TYPES = ("walk_run", "climbing_cutting", "digging", "vehicle")
ENVIRONMENT_TYPES = ("wind", "rain")
SOURCE_TYPES = INTRUSION_TYPES + ("animal",)
ALL_TYPES = SOURCE_TYPES + ENVIRONMENT_TYPES


@dataclass
class Event:
    id: str
    type: str
    start: float
    duration: float
    strength: float = 1.0
    waypoints: np.ndarray | None = None   # (k, 2); a single row = fixed point
    speed: float = 0.0
    _cum: np.ndarray = field(default=None, repr=False)

    def __post_init__(self):
        if self.type not in ALL_TYPES:
            raise ValueError(f"unknown event type {self.type!r}; expected one of {ALL_TYPES}")
        if self.type in SOURCE_TYPES:
            if self.waypoints is None or len(self.waypoints) == 0:
                raise ValueError(f"event {self.id}: needs a position, fence_s, waypoints or fence_path")
            seg = np.linalg.norm(np.diff(self.waypoints, axis=0), axis=1)
            self._cum = np.concatenate([[0.0], np.cumsum(seg)])

    @property
    def is_environment(self) -> bool:
        return self.type in ENVIRONMENT_TYPES

    @property
    def is_intrusion(self) -> bool:
        return self.type in INTRUSION_TYPES

    @property
    def end(self) -> float:
        return self.start + self.duration

    def active(self, t: float) -> bool:
        return self.start <= t < self.end

    def position(self, t: float) -> np.ndarray | None:
        """Source position at time t (None for environmental events)."""
        if self.waypoints is None:
            return None
        if len(self.waypoints) == 1 or self.speed <= 0:
            return self.waypoints[0].copy()
        travelled = min(max(t - self.start, 0.0) * self.speed, self._cum[-1])
        i = int(np.searchsorted(self._cum, travelled, side="right") - 1)
        i = min(i, len(self.waypoints) - 2)
        seg = self._cum[i + 1] - self._cum[i]
        frac = 0.0 if seg == 0 else (travelled - self._cum[i]) / seg
        return self.waypoints[i] + frac * (self.waypoints[i + 1] - self.waypoints[i])


def _fence_path(world: World, from_s: float, to_s: float, offset_m: float, step_m: float = 1.0) -> np.ndarray:
    n = max(2, int(abs(to_s - from_s) / step_m) + 1)
    return np.array([world.fence_offset_point(s, offset_m) for s in np.linspace(from_s, to_s, n)])


def event_from_dict(d: dict, world: World, idx: int = 0) -> Event:
    """Build an Event from a scenario entry. Location forms (intrusion/animal only):
    position: [x, y] | fence_s: s (+ offset_m) | at: gate (+ offset_m)
    waypoints: [[x, y], ...] + speed | fence_path: {from_s, to_s, offset_m} + speed
    """
    etype = d["type"]
    wp = None
    if "position" in d:
        wp = np.array([d["position"]], dtype=float)
    elif "fence_s" in d:
        wp = np.array([world.fence_offset_point(float(d["fence_s"]), float(d.get("offset_m", 0.0)))])
    elif d.get("at") == "gate":
        wp = np.array([world.fence_offset_point(world.gate_s, float(d.get("offset_m", 0.0)))])
    elif "waypoints" in d:
        wp = np.array(d["waypoints"], dtype=float)
    elif "fence_path" in d:
        fp = d["fence_path"]
        wp = _fence_path(world, float(fp["from_s"]), float(fp["to_s"]), float(fp.get("offset_m", 0.0)))
    speed = float(d.get("speed", 0.0))

    duration = d.get("duration")
    if duration is None:
        if wp is not None and len(wp) > 1 and speed > 0:
            duration = float(np.linalg.norm(np.diff(wp, axis=0), axis=1).sum()) / speed
        else:
            raise ValueError(f"event {d.get('id', idx)}: needs a duration")
    return Event(id=str(d.get("id", f"ev{idx + 1}")), type=etype, start=float(d.get("start", 0.0)),
                 duration=float(duration), strength=float(d.get("strength", 1.0)), waypoints=wp, speed=speed)
