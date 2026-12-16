"""Correlator: node alerts (+ telemetry) from all nodes -> system-level incidents.

Pure logic: time is passed in, nothing reads the clock, so live (MQTT) and offline replay give the same result.
    on_message(t, topic, payload)   buffer a message (status is applied at once)
    advance(t) -> [emission, ...]   update weather, turn buffered messages into evidence, update incidents,
                                    return the incident messages to log/publish
Steps (see config.yaml `correlator:`): evidence -> incident formation -> localisation -> tracking ->
class fusion -> neighbour confirmation -> weather suppression -> CCTV fusion -> coverage gaps -> outputs.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from typing import Callable

import numpy as np

from .messages import Alert, Heartbeat, Status, Telemetry, parse
from .nodes import NodeMap
from .tracking import Track, Tracker
from .weather import WeatherMonitor

NOISE = "normal_noise"
SUPPRESSED_WEATHER = "environmental (weather)"
UNVERIFIED = "unverified (sensors only)"
REQUIRED_KEYS = ["incident_id", "track_id", "status", "class", "confidence", "position_m", "x", "y", "nodes",
                 "verified", "confirmed", "suppressed_reason", "timestamp"]


@dataclass
class Evidence:
    t: float
    node_id: str
    s: float
    kind: str                 # alert | telemetry
    cls: str | None           # class vote (None = level-only telemetry)
    conf: float
    excess_db: float | None   # telemetry level over the node's floor
    verified: bool = False
    suppressed: bool = False  # inside an environmental period and not a local peak
    env: bool = False         # arrived during an environmental period

    @property
    def votes(self) -> bool:
        return self.cls is not None and self.cls != NOISE


@dataclass
class Incident:
    incident_id: str
    opened_t: float
    position: float
    evidence: list[Evidence] = field(default_factory=list)
    fixes: list[tuple[float, float]] = field(default_factory=list)   # (t, position) after each new evidence
    track: Track | None = None
    last_t: float = 0.0
    closed: bool = False
    predicting: bool = False
    predict_from: tuple[float, float] | None = None   # (t, s) of the last real fix when prediction started
    cls: str | None = None
    confidence: float = 0.0
    loc_nodes: int = 1        # nodes used in the last localisation (for the uncertainty radius)
    # output bookkeeping
    emitted: bool = False
    published: bool = False
    last_emit_t: float = -np.inf
    last_state: dict | None = None

    def centroid(self) -> tuple[float, float]:
        ts = np.array([f[0] for f in self.fixes])
        ss = np.array([f[1] for f in self.fixes])
        return float(ts.mean()), float(ss[np.argmin(np.abs(ts - ts.mean()))])


class Correlator:
    def __init__(self, cfg: dict, nodes: NodeMap, clock: Callable[[float], str], tick_s: float = 0.5):
        """cfg = the full config (uses cfg['correlator'] and cfg['mqtt']['topic_prefix'])."""
        c = cfg["correlator"]
        self.c = c
        self.prefix = cfg.get("mqtt", {}).get("topic_prefix", "sentrymesh")
        self.nodes = nodes
        self.clock = clock
        self.use_telemetry = bool(c.get("use_telemetry", True))
        inc = c["incident"]
        self.group_d = float(inc["group_spacings"]) * nodes.spacing
        self.window = float(inc["window_s"])
        self.loc_window = float(inc["loc_window_s"])
        self.tel_min_conf = float(inc["telemetry_min_conf"])
        self.level_margin = float(inc["level_margin_db"])
        self.level_join_d = float(inc["level_join_spacings"]) * nodes.spacing
        self.tel_vote_w = float(inc["telemetry_vote_weight"])
        cf = c["confirm"]
        self.min_nodes = int(cf["min_nodes"])
        self.repeat_alerts = int(cf["repeat_alerts"])
        self.repeat_min_conf = float(cf["repeat_min_conf"])
        cs = c["weather"].get("consistency_share")   # config v2 (Phase 4b); absent/null = v1
        self.consistency_share = None if cs is None else float(cs)
        # config v3 (Phase 4c): class-specific consistency threshold = the share a WEATHER source gives that class
        # (from the node classifier's normal_noise confusion row, `weather_class_share`) + consistency_margin.
        # Replaces consistency_share when set; absent/null = v2 rule.
        cm = c["weather"].get("consistency_margin")
        self.consistency_margin = None if cm is None else float(cm)
        self.weather_class_share = dict(c["weather"].get("weather_class_share") or {})
        if self.consistency_margin is not None and not self.weather_class_share:
            raise ValueError("weather.consistency_margin needs weather.weather_class_share")
        self.gap_hold = float(c["gap"]["hold_s"])
        out = c["output"]
        self.update_interval = float(out["update_min_interval_s"])
        self.move_threshold = float(out["move_threshold_m"])
        self.weather = WeatherMonitor(c, nodes, tick_s)
        self.tracker = Tracker(c, nodes)
        self.incidents: list[Incident] = []
        self.pending: list[tuple[float, object]] = []
        self.stats = defaultdict(int)
        self._n = 0
        self.t = 0.0

    # --- input ------------------------------------------------------------------------------------
    def on_message(self, t: float, topic: str, payload) -> None:
        parts = topic.split("/")
        if len(parts) == 3 and parts[1] != "system" and not self.nodes.known(parts[1]):
            self.stats["unknown_node_messages"] += 1
            return
        try:
            msg = parse(topic, payload, self.prefix)
        except (ValueError, KeyError, TypeError) as e:
            self.stats["bad_messages"] += 1
            self.last_error = f"{topic}: {e}"
            return
        if msg is None:
            return
        node_id = parts[1]   # the topic names the node (payload node_id is informational)
        if isinstance(msg, Status):
            self.nodes.set_status(node_id, msg.status, t)
            return
        if isinstance(msg, Telemetry) and not self.use_telemetry:
            return
        self.nodes.seen(node_id, t)
        if isinstance(msg, Heartbeat):
            return
        if isinstance(msg, Telemetry):
            self.nodes.nodes[node_id].has_telemetry = True
            self.weather.on_telemetry(t, msg)
            self.stats["telemetry"] += 1
        else:
            self.weather.on_alert(t, node_id, msg.cls, msg.confidence)
            self.stats["alerts"] += 1
        self.pending.append((t, msg))

    # --- main step --------------------------------------------------------------------------------
    def advance(self, t: float) -> list[dict]:
        """Process everything received up to t; returns emissions [{'msg': {...}, 'publish': bool, 't': t}]."""
        self.t = t
        if self.weather.freeze_cap is not None:   # config v3: nodes whose baseline must not absorb a source
            self.weather.hold_nodes = {e.node_id for inc in self.incidents if not inc.closed
                                       for e in inc.evidence if e.votes and t - e.t <= self.window}
        self.weather.update(t)
        pending, self.pending = self.pending, []
        touched: set[str] = set()
        for tm, msg in pending:
            ev = self._evidence(tm, msg)
            if ev is not None:
                inc = self._assign(ev)
                if inc is not None:
                    touched.add(inc.incident_id)
        out = []
        for inc in self.incidents:
            if inc.closed:
                continue
            if inc.incident_id in touched:
                inc.predicting = False
                self._localise(inc)
                inc.fixes.append((inc.last_t, inc.position))
                self.tracker.update_velocity(inc.track)
            elif t - inc.last_t > self.window:
                if not self._predict(inc, t):
                    inc.closed = True
            self._fuse(inc)
            out.extend(self._emit(inc, t))
        for tr in self.tracker.live(t):
            if all(i.closed for i in tr.incidents) and t - tr.last_t > max(self.tracker.timeout, self.window):
                tr.closed = True
        return out

    def finish(self, t: float) -> list[dict]:
        """End of input: close everything that is still open."""
        out = []
        for inc in self.incidents:
            if not inc.closed:
                inc.closed = True
                inc.predicting = False
                self._fuse(inc)
                out.extend(self._emit(inc, t))
        for tr in self.tracker.tracks:
            tr.closed = True
        return out

    # --- evidence ---------------------------------------------------------------------------------
    def _evidence(self, t: float, msg) -> Evidence | None:
        s = self.nodes.s_of(msg.node_id)
        if isinstance(msg, Alert):
            if msg.cls == NOISE:
                return None
            ev = Evidence(t, msg.node_id, s, "alert", msg.cls, msg.confidence, None, msg.verified)
            # alerts-only node: its excess level comes from current telemetry if it has any
            lv = self.weather.current_levels(t).get(msg.node_id)
            ev.excess_db = lv
        else:
            tel: Telemetry = msg
            votes = tel.top_class != NOISE and tel.top_conf is not None and tel.top_conf >= self.tel_min_conf
            if not votes and tel.excess_db < self.level_margin:
                return None
            ev = Evidence(t, tel.node_id, s, "telemetry", tel.top_class if votes else None,
                          tel.top_conf or 0.0, tel.excess_db)
        ev.env = self.weather.active
        if self.weather.active and not self.weather.is_local_peak(ev.node_id, t, ev.conf if ev.kind == "alert" else None):
            ev.suppressed = True
        return ev

    # --- incident formation -----------------------------------------------------------------------
    def _assign(self, ev: Evidence) -> Incident | None:
        best, best_d = None, np.inf
        for inc in self.incidents:
            if inc.closed:
                continue
            if inc.predicting and not ev.votes:
                continue   # only a real (class) detection ends a prediction, not a level blip
            if not inc.predicting and ev.t - inc.last_t > self.window:
                continue
            d = self.nodes.arc_dist(inc.position, ev.s)
            if d <= (self.group_d if ev.votes else self.level_join_d) and d < best_d:
                best, best_d = inc, d
        if best is None:
            if ev.kind != "alert":
                return None   # telemetry alone never opens an incident
            self._n += 1
            best = Incident(f"I{self._n:04d}", ev.t, ev.s, last_t=ev.t)
            self.incidents.append(best)
            best.evidence.append(ev)
            best.track = self.tracker.link(best, ev.t)
            return best
        best.evidence.append(ev)
        if ev.votes:   # level-only telemetry refines the position but does not keep an incident alive
            best.last_t = max(best.last_t, ev.t)
            best.track.last_t = max(best.track.last_t, ev.t)
        return best

    # --- localisation -----------------------------------------------------------------------------
    def _localise(self, inc: Incident):
        """Weighted average of node positions over the last loc_window_s of evidence.
        Weights: power excess over floor (10^(dB/10) - 1) when every contributing node has a level;
        otherwise (alerts only, or a node without telemetry such as node_01) summed confidence."""
        recent = [e for e in inc.evidence if e.t >= inc.last_t - self.loc_window]
        use = [e for e in recent if not e.suppressed] or recent
        per_node: dict[str, list[Evidence]] = defaultdict(list)
        for e in use:
            per_node[e.node_id].append(e)
        by_level = all(any(e.excess_db is not None for e in evs) for evs in per_node.values())
        weights = {}
        for nid, evs in per_node.items():
            if by_level:
                lv = [e.excess_db for e in evs if e.excess_db is not None]
                weights[nid] = float(np.mean([max(10 ** (x / 10) - 1.0, 0.0) for x in lv]))
            else:
                weights[nid] = float(sum(e.conf for e in evs if e.kind == "alert" or e.votes))
        if sum(weights.values()) <= 0:
            weights = {nid: 1.0 for nid in per_node}
        inc.loc_nodes = len(weights)
        ref = self.nodes.s_of(max(weights, key=weights.get))
        tot = sum(weights.values())
        off = sum(w * self.nodes.arc_diff(ref, self.nodes.s_of(nid)) for nid, w in weights.items()) / tot
        inc.position = self.nodes.wrap(ref + off)

    # --- coverage gaps ----------------------------------------------------------------------------
    def _predict(self, inc: Incident, t: float) -> bool:
        """Keep the incident alive by prediction if its track heads into an offline node's stretch."""
        tr = inc.track
        if t - inc.last_t > self.gap_hold or tr is None or tr.incidents[-1] is not inc:
            return False
        if not inc.predicting:
            gap = self.tracker.gap_ahead(tr, inc.position)
            if gap is None:
                return False
            inc.predicting = True
            inc.predict_from = (inc.last_t, inc.position)
            if gap not in tr.gaps:
                tr.gaps.append(gap)
        t0, s0 = inc.predict_from
        inc.position = self.nodes.wrap(s0 + tr.velocity * (t - t0))
        return True

    # --- class fusion, confirmation, CCTV ---------------------------------------------------------
    def _track_evidence(self, inc: Incident) -> list[Evidence]:
        return [e for i in inc.track.incidents for e in i.evidence]

    def _fuse(self, inc: Incident):
        evs = self._track_evidence(inc)
        use = [e for e in evs if e.votes and not e.suppressed] or [e for e in evs if e.votes]
        score = defaultdict(float)
        confs = defaultdict(list)
        for e in use:
            score[e.cls] += e.conf * (1.0 if e.kind == "alert" else self.tel_vote_w)
            confs[e.cls].append(e.conf)
        if not score:
            return
        cls = max(score, key=score.get)
        inc.cls = cls
        inc.confidence = round(score[cls] / sum(score.values()) * float(np.mean(confs[cls])), 3)

    def _rule(self, inc_evs: list[Evidence], track_evs: list[Evidence]) -> bool:
        """Neighbour confirmation: >= min_nodes neighbouring nodes with class evidence (incident or its track),
        or one node repeating >= repeat_alerts alerts at >= repeat_min_conf."""
        nodes = sorted({e.node_id for e in track_evs if e.votes}, key=self.nodes.s_of)
        if len(nodes) >= self.min_nodes:
            for i, a in enumerate(nodes):
                close = [b for b in nodes if self.nodes.arc_dist(self.nodes.s_of(a), self.nodes.s_of(b)) <= self.group_d]
                if len(close) >= self.min_nodes:
                    return True
        strong = defaultdict(int)
        for e in inc_evs:
            if e.kind == "alert" and e.conf >= self.repeat_min_conf:
                strong[e.node_id] += 1
        return any(v >= self.repeat_alerts for v in strong.values())

    def _consistent(self, inc_evs: list[Evidence], track_evs: list[Evidence]) -> tuple[list, list]:
        """Class consistency in weather (config v2, `weather.consistency_share`): if any of the track's class
        evidence came in during an environmental period, only evidence of the fused class counts for confirmation,
        and that class must hold >= consistency_share of the class score (same weights as _fuse). Weather is heard
        as scattered classes; an intruder as one class."""
        if (self.consistency_share is None and self.consistency_margin is None) or                 not any(e.env and e.votes for e in track_evs):
            return inc_evs, track_evs
        score = defaultdict(float)
        for e in track_evs:
            if e.votes:
                score[e.cls] += e.conf * (1.0 if e.kind == "alert" else self.tel_vote_w)
        if not score:
            return inc_evs, track_evs
        cls = max(score, key=score.get)
        need = (self.consistency_share if self.consistency_margin is None
                else min(1.0, float(self.weather_class_share.get(cls, 0.0)) + self.consistency_margin))
        if score[cls] < need * sum(score.values()):
            return [], []
        return [e for e in inc_evs if e.cls == cls], [e for e in track_evs if e.cls == cls]

    def state(self, inc: Incident) -> dict:
        tevs = self._track_evidence(inc)
        raw_ok = self._rule(inc.evidence, tevs)
        ok = self._rule(*self._consistent([e for e in inc.evidence if not e.suppressed],
                                          [e for e in tevs if not e.suppressed]))
        verified_by = sorted({e.node_id for e in inc.evidence if e.kind == "alert" and e.verified})
        x, y = self.nodes.xy(inc.position)
        ll = self.nodes.world.latlon(x, y)
        tr = inc.track
        # Uncertainty radius (display): one node -> anywhere in its half-spacing; several -> a quarter spacing;
        # while predicting it grows with the distance travelled since the last real fix.
        unc = self.nodes.spacing / (2.0 if inc.loc_nodes <= 1 else 4.0)
        if inc.predicting and inc.predict_from:
            unc = self.nodes.spacing / 2.0 + 0.25 * abs(tr.velocity) * max(self.t - inc.predict_from[0], 0.0)
        flags = [f"coverage_gap:{g}" for g in tr.gaps]
        return {
            "incident_id": inc.incident_id,
            "track_id": tr.track_id,
            "status": "",
            "class": inc.cls,
            "confidence": inc.confidence,
            "position_m": round(inc.position, 1),
            "x": round(x, 1),
            "y": round(y, 1),
            "nodes": sorted({e.node_id for e in inc.evidence}, key=self.nodes.s_of),
            "verified": bool(verified_by),
            "confirmed": bool(ok),
            "suppressed_reason": SUPPRESSED_WEATHER if raw_ok and not ok else "",
            "timestamp": "",
            "verification": f"cctv ({', '.join(verified_by)})" if verified_by else UNVERIFIED,
            "direction": tr.direction,
            "speed_mps": round(abs(tr.velocity), 2),
            "predicted": inc.predicting,
            "flags": flags,
            "lat": None if ll is None else round(ll[0], 7),
            "lon": None if ll is None else round(ll[1], 7),
            "uncertainty_m": round(unc, 1),
            "_raise": bool(raw_ok),   # internal: neighbour rule passes (publish, possibly as suppressed)
        }

    # --- outputs ----------------------------------------------------------------------------------
    def _emit(self, inc: Incident, t: float) -> list[dict]:
        st = self.state(inc)
        publish = st.pop("_raise")
        prev = inc.last_state
        status = None
        if inc.closed:
            status = "closed"
        elif not inc.emitted or (publish and not inc.published):
            status = "new"
        elif prev is not None:
            changed = (st["class"] != prev["class"] or st["confirmed"] != prev["confirmed"]
                       or st["suppressed_reason"] != prev["suppressed_reason"] or st["nodes"] != prev["nodes"]
                       or st["predicted"] != prev["predicted"] or st["flags"] != prev["flags"]
                       or st["verified"] != prev["verified"])
            moved = self.nodes.arc_dist(st["position_m"], prev["position_m"]) > self.move_threshold
            urgent = st["confirmed"] != prev["confirmed"] or st["suppressed_reason"] != prev["suppressed_reason"]
            if urgent or ((changed or moved) and t - inc.last_emit_t >= self.update_interval):
                status = "update"
        if status is None:
            return []
        st["status"] = status
        st["timestamp"] = self.clock(t)
        pub = publish or (status == "closed" and inc.published)
        inc.emitted = True
        inc.published = inc.published or pub
        inc.last_emit_t = t
        inc.last_state = st
        return [{"t": t, "msg": st, "publish": pub}]
