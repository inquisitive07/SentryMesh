"""Tracks: successive incidents of the same moving intruder, linked when the movement is physically plausible.

Linking rule: a new incident at s_new, time t joins the closest live track if
    |arc(s_track, s_new)| - pos_tol <= vmax(track class) * (t - track.last_t)
Velocity: least-squares slope of the incidents' centroids (t, unwrapped s) over the last few incidents,
or of one incident's own position fixes when the track has a single incident (e.g. a vehicle heard by 2 nodes).
Coverage gaps: if the track heads towards an OFFLINE node, it is kept alive by prediction (s + v*dt).
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from .nodes import NodeMap

MIN_SPEED = 0.2          # m/s; below this a track is "stationary"
MIN_FIX_SPAN_S = 3.0     # single-incident velocity needs fixes spread over at least this long


@dataclass
class Track:
    track_id: str
    incidents: list = field(default_factory=list)     # Incident objects, oldest first
    last_t: float = -np.inf                           # time of the latest evidence in any of its incidents
    gaps: list[str] = field(default_factory=list)     # offline nodes this track was predicted through
    closed: bool = False
    velocity: float = 0.0                             # m/s along increasing s (signed)

    @property
    def direction(self) -> str:
        if abs(self.velocity) < MIN_SPEED:
            return "stationary"
        return "+s" if self.velocity > 0 else "-s"


class Tracker:
    def __init__(self, cfg: dict, nodes: NodeMap):
        t = cfg["tracking"]
        self.nodes = nodes
        self.vmax = {k: float(v) for k, v in t["max_speed_mps"].items()}
        self.pos_tol = float(t["position_tolerance_spacings"]) * nodes.spacing
        self.timeout = float(t["timeout_s"])
        self.vel_incidents = int(t.get("velocity_incidents", 3))
        self.gap_hold = float(cfg["gap"]["hold_s"])
        self.tracks: list[Track] = []
        self._n = 0

    def max_speed(self, cls: str | None) -> float:
        return self.vmax.get(cls or "default", self.vmax["default"])

    def live(self, t: float) -> list[Track]:
        return [tr for tr in self.tracks if not tr.closed]

    def plausible(self, tr: Track, s: float, t: float, cls: str | None) -> tuple[bool, float]:
        last = tr.incidents[-1]
        dist = self.nodes.arc_dist(last.position, s)
        dt = max(t - tr.last_t, 0.0)
        return dist - self.pos_tol <= self.max_speed(cls) * dt, dist

    def link(self, incident, t: float) -> Track:
        """Attach a new incident to the closest plausible live track, or start a new track."""
        best, best_d = None, np.inf
        for tr in self.live(t):
            if t - tr.last_t > self.timeout:
                continue
            ok, d = self.plausible(tr, incident.position, t, tr.incidents[-1].cls)
            if ok and d < best_d:
                best, best_d = tr, d
        if best is None:
            self._n += 1
            best = Track(f"T{self._n:04d}")
            self.tracks.append(best)
        best.incidents.append(incident)
        best.last_t = max(best.last_t, t)
        return best

    # --- velocity ---------------------------------------------------------------------------------
    def update_velocity(self, tr: Track):
        incs = [i for i in tr.incidents if i.fixes][-self.vel_incidents:]
        if len(incs) >= 2:
            ts, ss = [], []
            ref = incs[0].centroid()[1]
            prev = ref
            for inc in incs:
                tc, sc = inc.centroid()
                prev = prev + self.nodes.arc_diff(prev, sc)   # unwrap relative to the previous centroid
                ts.append(tc)
                ss.append(prev)
            tr.velocity = _slope(ts, ss)
            if abs(ss[-1] - ss[0]) < self.pos_tol:   # has not really moved: localisation noise only
                tr.velocity = 0.0
        elif len(incs) == 1:
            fx = incs[0].fixes
            if fx[-1][0] - fx[0][0] >= MIN_FIX_SPAN_S:
                ref = fx[0][1]
                tr.velocity = _slope([f[0] for f in fx], [ref + self.nodes.arc_diff(ref, f[1]) for f in fx])
                if abs(tr.velocity) * (fx[-1][0] - fx[0][0]) < self.pos_tol:
                    tr.velocity = 0.0
            else:
                tr.velocity = 0.0
        # cap at the class maximum (noisy fixes must not predict impossible jumps)
        cls = tr.incidents[-1].cls if tr.incidents else None
        vmax = self.max_speed(cls)
        tr.velocity = float(np.clip(tr.velocity, -vmax, vmax))

    # --- coverage gaps ----------------------------------------------------------------------------
    def gap_ahead(self, tr: Track, s: float) -> str | None:
        """Offline node the track is heading into (next known node beyond the current node's stretch)."""
        if tr.direction == "stationary":
            return None
        sign = 1.0 if tr.velocity > 0 else -1.0
        ahead = []
        for n in self.nodes.nodes.values():
            if n.state == "unknown":
                continue  # never heard from (e.g. node_01 not running): not a known gap
            d = sign * self.nodes.arc_diff(s, n.s)
            if d > 0.25 * self.nodes.spacing:
                ahead.append((d, n))
        if not ahead:
            return None
        d, n = min(ahead, key=lambda x: x[0])
        return n.node_id if n.state == "offline" else None


def _slope(ts, ss) -> float:
    ts, ss = np.asarray(ts, float), np.asarray(ss, float)
    if len(ts) < 2 or np.ptp(ts) < 1e-6:
        return 0.0
    tc = ts - ts.mean()
    return float((tc * (ss - ss.mean())).sum() / (tc ** 2).sum())
