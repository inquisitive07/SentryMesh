"""Scoring one run against ground truth, for any alarm source (raw node alerts or correlator incidents).

Truth: events.csv rows of intrusion events (walk_run, climbing_cutting, digging, vehicle), one row per tick while
the event is active, with the event's projected fence position fence_s. Wind, rain and animals are not intrusions.

Alarm rows: {"t", "s", "group", "fix"}. A group is one alarm the operator sees: one raw alert, or one confirmed
incident (all its confirmed rows). A row MATCHES an event if the event was active at some tick te in
[t - grace_s, t] and arc_dist(s, event fence_s at the latest such te) <= tol_m.
- An event is DETECTED if any row matches it; detection time = first matching row; latency = that - event start.
- A group is a FALSE ALARM if none of its rows matches any event.
- Localisation error = arc distance of each matching row with fix=True to the nearest matched event.
"""
from __future__ import annotations

import math
from collections import defaultdict

import numpy as np

INTRUSION_TYPES = ("walk_run", "climbing_cutting", "digging", "vehicle")
MODES = ("raw", "alerts_only", "alerts_telemetry")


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


def match_alarms(rows, events: dict, length: float, tol_m: float, grace_s: float) -> dict:
    groups: dict = {}
    detected_at: dict[str, float] = {}
    loc_err: list[float] = []
    for r in rows:
        g = r["group"]
        groups.setdefault(g, False)
        hits = []
        for eid, ev in events.items():
            s_ev = _event_pos(ev, float(r["t"]), grace_s)
            if s_ev is None:
                continue
            d = arc_dist(float(r["s"]), s_ev, length)
            if d <= tol_m:
                hits.append((d, eid))
        if not hits:
            continue
        groups[g] = True
        for _, eid in hits:
            detected_at[eid] = min(detected_at.get(eid, math.inf), float(r["t"]))
        if r.get("fix", True):
            loc_err.append(min(hits)[0])
    return {"groups": len(groups), "false_groups": sum(1 for v in groups.values() if not v),
            "detected_at": detected_at, "loc_errors": loc_err}


def raw_alarm_rows(alerts, node_s: dict[str, float]) -> list[dict]:
    """Every node alert is its own alarm, located at its node."""
    return [{"t": float(a["t"]), "s": node_s[a["node_id"]], "group": i, "fix": True}
            for i, a in enumerate(alerts) if a["node_id"] in node_s]


def incident_alarm_rows(inc_rows) -> list[dict]:
    """Confirmed rows of correlator incidents; one alarm per incident that was ever confirmed. Predicted rows and
    the closing row (a repeat of the last estimate) do not count for localisation error."""
    out = []
    for r in inc_rows:
        if str(r["confirmed"]) != "1":
            continue
        out.append({"t": float(r["t"]), "s": float(r["position_m"]), "group": r["incident_id"],
                    "fix": str(r["predicted"]) != "1" and r["status"] != "closed"})
    return out


def score(rows, events: dict, length: float, tol_m: float, grace_s: float, duration_s: float) -> dict:
    """Run-level metrics for one alarm source. None = not defined for this run (e.g. no intrusion events)."""
    m = match_alarms(rows, events, length, tol_m, grace_s)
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


def count_incidents(inc_rows) -> int:
    return len({r["incident_id"] for r in inc_rows})


def by_group(rows, key):
    d = defaultdict(list)
    for r in rows:
        d[key(r)].append(r)
    return d
