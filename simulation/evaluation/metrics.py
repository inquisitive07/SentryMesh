"""Scoring one run against ground truth, for any alarm source (raw node alerts or correlator incidents).

Truth: events.csv rows of intrusion events (walk_run, climbing_cutting, digging, vehicle), one row per tick while
the event is active, with the event's projected fence position fence_s. Wind, rain and animals are not intrusions.

Alarm rows: {"t", "s", "group", "fix", "opened", "predicted"}. A group is one alarm the operator sees: one raw
alert, or one correlator incident (its confirmed rows; or, for the WATCH-or-confirmed view, its WATCH rows too).
"opened" = the group's first row time. A row MATCHES an event if the event was active at some tick te in
[t - grace_s, t] and arc_dist(s, event fence_s at the latest such te) <= tol_m.
- CARRY-OVER rule: a row of a group opened before the event started is FRESH for that event only if the sensors
  produced evidence of that event between its start and t (support: an alert caused by it, or - telemetry modes -
  a node class vote caused by it), or the row is not predicted and t > event start + carry_s. (An incident stays
  open for the 5 s window after its last evidence; without new evidence its rows must not be credited with a new
  event at the same spot - found in Phase 4: the climb incident "detected" the inside walk that starts where the
  climb ends, while the walker was heard below the vote threshold.) Raw alerts are always fresh.
- An event is DETECTED if some group has a fresh matching row for it; detection time = that group's first matching
  row (fresh or not, so a continuously tracked vehicle keeps its true latency); latency = that - event start.
- A group is a FALSE ALARM if none of its rows matches any event (fresh or carried over).
- Localisation error = arc distance of each fresh matching row with fix=True to the nearest such event.
"""
from __future__ import annotations

import math
from collections import defaultdict

import numpy as np

INTRUSION_TYPES = ("walk_run", "climbing_cutting", "digging", "vehicle")
MODES = ("raw", "alerts_only", "alerts_telemetry")                       # confirmed incidents (headline)
WATCH_MODES = ("alerts_only_watch", "alerts_telemetry_watch")            # WATCH or confirmed


def arc_dist(a: float, b: float, length: float) -> float:
    d = (b - a) % length
    return min(d, length - d)


def event_tracks(event_rows) -> dict[str, dict]:
    """Intrusion events: id -> {type, start, t (array), s (array)} from events.csv-style rows."""
    acc: dict[str, dict] = {}
    for r in event_rows:
        if r["type"] not in INTRUSION_TYPES or r["fence_s"] in ("", None):
            continue
        e = acc.setdefault(r["event_id"], {"type": r["type"], "t": [], "s": []})
        e["t"].append(float(r["t"]))
        e["s"].append(float(r["fence_s"]))
    out = {}
    for eid, e in acc.items():
        order = np.argsort(e["t"])
        t = np.asarray(e["t"])[order]
        out[eid] = {"type": e["type"], "start": float(t[0]), "t": t, "s": np.asarray(e["s"])[order]}
    return out


def _event_pos(ev: dict, t: float, grace_s: float) -> float | None:
    """Fence position of the event at the latest active tick in [t - grace_s, t], or None."""
    i = int(np.searchsorted(ev["t"], t + 1e-6, side="right")) - 1
    if i < 0 or ev["t"][i] < t - grace_s - 1e-6:
        return None
    return float(ev["s"][i])


def match_alarms(rows, events: dict, length: float, tol_m: float, grace_s: float, carry_s: float = 0.0,
                 support: dict | None = None) -> dict:
    """support: event id -> sorted times of sensor evidence caused by that event (for the carry-over rule)."""
    support = support or {}
    groups: dict = {}
    first_hit: dict = {}                 # (group, event) -> first matching row time
    fresh: set = set()                   # (group, event) with a fresh matching row
    loc_err: list[float] = []
    for r in rows:
        g, t = r["group"], float(r["t"])
        groups.setdefault(g, False)
        opened = float(r.get("opened", t))
        hits = []
        for eid, ev in events.items():
            s_ev = _event_pos(ev, t, grace_s)
            if s_ev is None:
                continue
            d = arc_dist(float(r["s"]), s_ev, length)
            if d > tol_m:
                continue
            groups[g] = True
            first_hit[(g, eid)] = min(first_hit.get((g, eid), math.inf), t)
            sup = support.get(eid)
            supported = sup is not None and len(sup) > 0 and                 ev["start"] - 1e-6 <= sup[min(int(np.searchsorted(sup, ev["start"] - 1e-6)), len(sup) - 1)] <= t + 1e-6
            is_fresh = (opened >= ev["start"] - 1e-6 or supported
                        or (not r.get("predicted", False) and t > ev["start"] + carry_s))
            if is_fresh:
                fresh.add((g, eid))
                hits.append((d, eid))
        if hits and r.get("fix", True):
            loc_err.append(min(hits)[0])
    detected_at: dict[str, float] = {}
    for g, eid in fresh:
        detected_at[eid] = min(detected_at.get(eid, math.inf), first_hit[(g, eid)])
    return {"groups": len(groups), "false_groups": sum(1 for v in groups.values() if not v),
            "detected_at": detected_at, "loc_errors": loc_err}


def raw_alarm_rows(alerts, node_s: dict[str, float]) -> list[dict]:
    """Every node alert is its own alarm, located at its node."""
    return [{"t": float(a["t"]), "s": node_s[a["node_id"]], "group": i, "fix": True, "opened": float(a["t"]),
             "predicted": False}
            for i, a in enumerate(alerts) if a["node_id"] in node_s]


def incident_alarm_rows(inc_rows, watch: bool = False) -> list[dict]:
    """Correlator incident rows as alarm rows. Default: confirmed rows (one alarm per incident ever confirmed while
    open). watch=True: also unconfirmed rows that are not weather-suppressed (what the dashboard shows as WATCH).
    The closing row is skipped: it only says the incident ended (sent window_s after the last evidence, repeating
    the old position). Predicted rows do not count for localisation error."""
    opened: dict = {}
    for r in inc_rows:
        opened[r["incident_id"]] = min(opened.get(r["incident_id"], math.inf), float(r["t"]))
    out = []
    for r in inc_rows:
        if r["status"] == "closed":
            continue
        conf = str(r["confirmed"]) == "1"
        if not conf and not (watch and not r["suppressed_reason"]):
            continue
        pred = str(r["predicted"]) == "1"
        out.append({"t": float(r["t"]), "s": float(r["position_m"]), "group": r["incident_id"], "fix": not pred,
                    "opened": opened[r["incident_id"]], "predicted": pred})
    return out


def score(rows, events: dict, length: float, tol_m: float, grace_s: float, duration_s: float,
          carry_s: float = 0.0, support: dict | None = None) -> dict:
    """Run-level metrics for one alarm source. None = not defined for this run (e.g. no intrusion events)."""
    m = match_alarms(rows, events, length, tol_m, grace_s, carry_s, support)
    lat = [m["detected_at"][e] - events[e]["start"] for e in m["detected_at"]]
    n_ev = len(events)
    hours = duration_s / 3600.0
    return {
        "alarms": m["groups"],
        "true_events": n_ev,
        "detected_events": len(m["detected_at"]),
        "detection_rate": (len(m["detected_at"]) / n_ev) if n_ev else None,
        "false_alarms": m["false_groups"],
        "false_alarms_per_h": m["false_groups"] / hours if hours > 0 else None,
        "latency_mean_s": float(np.mean(lat)) if lat else None,
        "loc_error_mean_m": float(np.mean(m["loc_errors"])) if m["loc_errors"] else None,
        "per_event": {e: {"type": events[e]["type"], "start": events[e]["start"],
                          "latency_s": (m["detected_at"][e] - events[e]["start"]) if e in m["detected_at"] else None}
                      for e in events},
    }


def support_times(alerts, ticks=None, vote_min_conf: float = 0.5) -> dict[str, np.ndarray]:
    """Event id -> sorted times of sensor evidence the event caused (ground-truth attribution): node alerts
    (source_event_id), plus, if ticks are given, telemetry class votes (non-noise class at >= vote_min_conf on a
    tick whose dominant source is the event) - what the correlator can use as new evidence."""
    acc = defaultdict(list)
    for a in alerts:
        acc[a["source_event_id"]].append(float(a["t"]))
    for k in ticks or []:
        cls, conf = k["predicted_class"], k["confidence"]
        if cls and cls != "normal_noise" and conf not in ("", None) and float(conf) >= vote_min_conf:
            acc[k["dominant_source"]].append(float(k["t"]))
    return {e: np.array(sorted(v)) for e, v in acc.items()}


def count_incidents(inc_rows) -> int:
    return len({r["incident_id"] for r in inc_rows})
