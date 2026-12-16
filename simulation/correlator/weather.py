"""Weather (environmental) rejection.

Wind and rain raise the level at EVERY node at the same time and by similar amounts; an intruder raises the level
at one or two nodes. Each tick we check: are at least `min_fraction` of the online nodes raised, spread along the
fence, with similar levels? If that holds in at least half the ticks of the last `on_window_s`, the system is in an
ENVIRONMENTAL period (kept `hold_s` after the condition last held). Not weather: several raised nodes
reporting the same non-noise class (a loud vehicle is heard along much of the fence, but heard as a vehicle). Detections in that period are suppressed unless
the node is a clear local peak above the other nodes and its neighbours.

Config v2 (Phase 4b) option, off when absent (= v1): `baseline_window_s` - the local-peak test uses each node's RISE
over its own rolling baseline (median of its excess over the last baseline_window_s) instead of its absolute level,
so a node that is always louder in wind (exposed, no shelter) does not stand out from its neighbours.

Config v3 (Phase 4c) options for that baseline, off when absent (= v2 behaviour):
- `baseline_percentile` (default 50 = median): a low percentile over a longer window keeps a stationary intruder
  (present for part of the window) out of the baseline.
- `baseline_freeze_s`: the baseline of a node stops updating while the node has class evidence in an open incident
  (`hold_nodes`, set by the Correlator each tick), for at most this many seconds per freeze, so a stationary
  intruder is not absorbed into it; after the cap the node's baseline updates again (a storm-long weather incident
  cannot freeze it for ever).
- `source_window_s` + `source_min_share`: the "real source, not weather" test counts, per raised node, its DOMINANT
  non-noise class over the last source_window_s (the class must hold >= source_min_share of that node's telemetry
  ticks in the window) instead of the class of the current tick only. A ~50%-accurate node hearing a vehicle says
  "vehicle" on ~1/3 of its ticks and weather says it on ~1/7: per tick the two look alike, over a few seconds not.
"""
from __future__ import annotations

import statistics
from collections import defaultdict, deque

import numpy as np

from .messages import Telemetry
from .nodes import NodeMap

FRESH_S = 1.5   # telemetry older than this is not "current" (3 ticks)


class WeatherMonitor:
    def __init__(self, cfg: dict, nodes: NodeMap, tick_s: float = 0.5):
        w = cfg["weather"]
        self.nodes = nodes
        self.raised_db = float(w["raised_db"])
        self.weak_conf = float(w["weak_conf"])
        self.min_fraction = float(w["min_fraction"])
        self.min_span = float(w["min_span_spacings"]) * nodes.spacing
        self.similar_db = float(w["similar_db"])
        self.on_window = float(w["on_window_s"])
        self.hold = float(w["hold_s"])
        self.peak_margin = float(w["peak_margin_db"])
        self.peak_neighbour = float(w["peak_neighbour_db"])
        self.source_agree = int(w["source_agree_nodes"])
        self.source_min_conf = float(w["source_min_conf"])
        bw = w.get("baseline_window_s")
        self.baseline_window = None if bw is None else float(bw)
        self.level_hist: dict[str, deque] = defaultdict(deque)   # node -> (t, excess) over baseline_window
        self.baseline: dict[str, float] = {}
        bp = w.get("baseline_percentile")               # config v3; absent/null = median (v2)
        self.baseline_pct = 50.0 if bp is None else float(bp)
        bf = w.get("baseline_freeze_s")                 # config v3; absent/null = never frozen (v2)
        self.freeze_cap = None if bf is None else float(bf)
        self.hold_nodes: set[str] = set()               # nodes with class evidence in an open incident (Correlator)
        self.freeze_start: dict[str, float] = {}
        sw = w.get("source_window_s")                   # config v3; absent/null = per-tick agreement (v1/v2)
        self.source_window = None if sw is None else float(sw)
        self.source_min_share = float(w.get("source_min_share") or 0.0)
        self.class_hist: dict[str, deque] = defaultdict(deque)    # node -> (t, class or None) per telemetry tick
        self.history: deque[tuple[float, bool]] = deque()
        self.last_on = -np.inf
        self.active = False
        self.periods: list[list[float]] = []   # [start, end] of environmental periods (end = nan while open)
        self.telemetry: dict[str, tuple[float, Telemetry]] = {}
        self.weak_alerts: dict[str, float] = {}  # node -> time of last weak non-noise alert

    # --- inputs -----------------------------------------------------------------------------------
    def on_telemetry(self, t: float, tel: Telemetry):
        self.telemetry[tel.node_id] = (t, tel)
        if self.source_window is not None:
            vote = tel.top_class if (tel.top_class != "normal_noise" and tel.top_conf is not None
                                     and tel.top_conf >= self.source_min_conf) else None
            h = self.class_hist[tel.node_id]
            h.append((t, vote))
            while h and h[0][0] <= t - self.source_window:
                h.popleft()

    def on_alert(self, t: float, node_id: str, cls: str, conf: float):
        if cls != "normal_noise" and conf < self.weak_conf:
            self.weak_alerts[node_id] = t

    # --- per tick ---------------------------------------------------------------------------------
    def current_levels(self, t: float) -> dict[str, float]:
        """Excess level (dB over own floor) of online nodes with fresh telemetry."""
        out = {}
        for n in self.nodes.online():
            rec = self.telemetry.get(n.node_id)
            if rec and t - rec[0] <= FRESH_S:
                out[n.node_id] = rec[1].excess_db
        return out

    def raised_nodes(self, t: float) -> tuple[list[str], int, dict[str, float]]:
        levels = self.current_levels(t)
        raised = []
        n_total = 0
        for n in self.nodes.online():
            tel = self.telemetry.get(n.node_id)
            weak = t - self.weak_alerts.get(n.node_id, -np.inf) <= self.on_window
            if n.node_id in levels:
                n_total += 1
                rec = tel[1]
                weak_tel = rec.top_class != "normal_noise" and rec.top_conf is not None and rec.top_conf < self.weak_conf
                if levels[n.node_id] >= self.raised_db or weak_tel or weak:
                    raised.append(n.node_id)
            elif tel is None or t - tel[0] > FRESH_S:   # alerts-only node (e.g. node_01, or use_telemetry off)
                n_total += 1
                if weak:
                    raised.append(n.node_id)
        return raised, n_total, levels

    def condition(self, t: float) -> bool:
        raised, n_total, levels = self.raised_nodes(t)
        if n_total < 2 or len(raised) < self.min_fraction * n_total or len(raised) < 2:
            return False
        if self._span([self.nodes.s_of(n) for n in raised]) < self.min_span:
            return False
        lv = [levels[n] for n in raised if n in levels]
        if len(lv) >= 2 and float(np.std(lv)) > self.similar_db:
            return False
        # Weather is heard as noise. If several raised nodes agree on the same non-noise class
        # (e.g. a loud vehicle heard along the whole fence) it is a real source, not weather.
        agree = defaultdict(int)
        if self.source_window is not None:
            for n in raised:
                h = [c for tt, c in self.class_hist.get(n, ()) if tt > t - self.source_window]
                votes = defaultdict(int)
                for c in h:
                    if c is not None:
                        votes[c] += 1
                if votes:
                    c = max(votes, key=votes.get)
                    if votes[c] >= self.source_min_share * len(h):
                        agree[c] += 1
            return not agree or max(agree.values()) < self.source_agree
        for n in raised:
            rec = self.telemetry.get(n)
            if rec and t - rec[0] <= FRESH_S:
                tel = rec[1]
                if tel.top_class != "normal_noise" and tel.top_conf is not None and tel.top_conf >= self.source_min_conf:
                    agree[tel.top_class] += 1
        return not agree or max(agree.values()) < self.source_agree

    def _span(self, positions: list[float]) -> float:
        """Length of fence covered by the positions: perimeter minus the largest empty gap."""
        if len(positions) < 2:
            return 0.0
        p = sorted(positions)
        gaps = [b - a for a, b in zip(p, p[1:])] + [p[0] + self.nodes.length - p[-1]]
        return self.nodes.length - max(gaps)

    def update(self, t: float):
        if self.baseline_window is not None:
            self._update_baseline(t)
        self.history.append((t, self.condition(t)))
        while self.history and self.history[0][0] <= t - self.on_window:
            self.history.popleft()
        if sum(c for _, c in self.history) * 2 >= len(self.history) and self.history[-1][1]:
            self.last_on = t
        was = self.active
        self.active = t - self.last_on <= self.hold
        if self.active and not was:
            self.periods.append([t, float("nan")])
        elif was and not self.active:
            self.periods[-1][1] = t

    def _update_baseline(self, t: float):
        for nid, lv in self.current_levels(t).items():
            if self.freeze_cap is not None and nid in self.baseline:
                if nid in self.hold_nodes:
                    t0 = self.freeze_start.setdefault(nid, t)
                    if t - t0 <= self.freeze_cap:
                        continue                  # frozen: keep the baseline from before the evidence
                else:
                    self.freeze_start.pop(nid, None)
            h = self.level_hist[nid]
            h.append((t, lv))
            while h and h[0][0] <= t - self.baseline_window:
                h.popleft()
            vals = [v for _, v in h]
            # statistics.median = np.median (same middle value / mean of the two middle values), much faster on
            # these short lists (the replay's hot spot)
            self.baseline[nid] = float(statistics.median(vals) if self.baseline_pct == 50.0
                                       else np.percentile(vals, self.baseline_pct))

    def peak_levels(self, t: float) -> dict[str, float]:
        """Levels used by the local-peak test: excess over the floor (v1), or rise over the node's own rolling
        baseline (baseline_window_s set)."""
        levels = self.current_levels(t)
        if self.baseline_window is None:
            return levels
        return {k: v - self.baseline.get(k, v) for k, v in levels.items()}

    # --- exception: a clear local peak ------------------------------------------------------------
    def is_local_peak(self, node_id: str, t: float, conf: float | None = None) -> bool:
        levels = self.peak_levels(t)
        if node_id not in levels:
            # no telemetry for this node: only a confident (not weak) detection can stand out
            return conf is not None and conf >= self.weak_conf
        others = [v for k, v in levels.items() if k != node_id]
        if not others:
            return True
        me = levels[node_id]
        if me < float(np.median(others)) + self.peak_margin:
            return False
        for nb in self._online_neighbours(node_id):
            if nb in levels and me < levels[nb] + self.peak_neighbour:
                return False
        return True

    def _online_neighbours(self, node_id: str) -> list[str]:
        order = [n for n in self.nodes.ordered() if n.state == "online" or n.node_id == node_id]
        ids = [n.node_id for n in order]
        if len(ids) < 2:
            return []
        i = ids.index(node_id)
        return list({ids[i - 1], ids[(i + 1) % len(ids)]} - {node_id})
