"""Score correlator output against ground truth:
    python -m correlator.score runs/<run_folder> [more folders or globs, e.g. runs/*storm_wind_rain*] [--replay]

Truth = events.csv rows of intrusion events (walk_run, climbing_cutting, digging, vehicle; not wind/rain/animal).
A confirmed incident row "matches" an event that is active at that time and within match_spacings x spacing of
the incident position (arc distance along the fence to the event's projected fence position).
Per run: raw alerts, incidents, confirmed incidents, tracks, true events detected, false confirmed incidents,
localisation error of matched (non-predicted) confirmed rows, first-detection latency. Writes <run>/score.json.
Replays first if incidents.csv is missing (or --replay).
"""
from __future__ import annotations

import argparse
import csv
import glob
import json
from collections import defaultdict
from pathlib import Path

import numpy as np

from .nodes import NodeMap
from .output import DEFAULT_CONFIG, correlator_config, load_yaml
from .replay import replay

INTRUSION_TYPES = {"walk_run", "climbing_cutting", "digging", "vehicle"}


def _rows(path: Path) -> list[dict]:
    if not path.exists():
        return []
    with open(path, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def score_run(run_dir: Path, config_path=DEFAULT_CONFIG, alerts_only=False, force_replay=False,
              match_spacings: float = 2.0) -> dict:
    run_dir = Path(run_dir)
    name = "incidents_alerts_only.csv" if alerts_only else "incidents.csv"
    if force_replay or not (run_dir / name).exists():
        replay(run_dir, config_path, alerts_only, quiet=True)
    cfg = correlator_config(load_yaml(run_dir / "config_used.yaml"), config_path, alerts_only)
    nodes = NodeMap.from_config(cfg)
    tol = match_spacings * nodes.spacing

    events = [e for e in _rows(run_dir / "events.csv") if e["type"] in INTRUSION_TYPES and e["fence_s"] != ""]
    ev_at = defaultdict(list)                     # t -> [(event_id, fence_s)]
    ev_start = {}
    for e in events:
        t = round(float(e["t"]), 3)
        ev_at[t].append((e["event_id"], float(e["fence_s"])))
        ev_start.setdefault(e["event_id"], t)
    alerts = _rows(run_dir / "alerts.csv")
    inc_rows = _rows(run_dir / name)

    by_inc = defaultdict(list)
    for r in inc_rows:
        by_inc[r["incident_id"]].append(r)
    confirmed = {i: rs for i, rs in by_inc.items() if any(r["confirmed"] == "1" for r in rs)}
    tracks_all = {r["track_id"] for r in inc_rows}
    tracks_conf = {rs[0]["track_id"] for rs in confirmed.values()}
    suppressed = {i for i, rs in by_inc.items() if any(r["suppressed_reason"] for r in rs)}

    detected_at: dict[str, float] = {}
    loc_err: list[float] = []
    false_inc = []
    for iid, rs in confirmed.items():
        matched = False
        for r in rs:
            if r["confirmed"] != "1":
                continue
            t = round(float(r["t"]), 3)
            pos = float(r["position_m"])
            cands = [(nodes.arc_dist(pos, s), eid) for eid, s in ev_at.get(t, [])]
            cands = [c for c in cands if c[0] <= tol]
            if not cands:
                continue
            matched = True
            d, eid = min(cands)
            if r["predicted"] != "1":
                loc_err.append(d)
            for _, e2 in cands:
                detected_at[e2] = min(detected_at.get(e2, np.inf), t)
        if not matched:
            false_inc.append(iid)

    latency = {e: round(detected_at[e] - ev_start[e], 1) for e in detected_at}
    walk_track = {}
    for tid in tracks_conf:
        rs = [r for r in inc_rows if r["track_id"] == tid and r["confirmed"] == "1"]
        walk_track[tid] = {"incidents": len({r["incident_id"] for r in rs}),
                           "class": rs[-1]["class"], "direction": rs[-1]["direction"],
                           "speed_mps": float(rs[-1]["speed_mps"]),
                           "s_first": float(rs[0]["position_m"]), "s_last": float(rs[-1]["position_m"]),
                           "flags": sorted({f for r in rs for f in r["flags"].split(";") if f})}
    res = {
        "run": run_dir.name, "mode": "alerts_only" if alerts_only else "alerts+telemetry",
        "raw_alerts": len(alerts), "incidents": len(by_inc), "confirmed_incidents": len(confirmed),
        "suppressed_incidents": len(suppressed), "tracks": len(tracks_all), "confirmed_tracks": len(tracks_conf),
        "true_events": len(ev_start), "true_events_detected": len(detected_at),
        "false_confirmed_incidents": len(false_inc),
        "loc_error_mean_m": round(float(np.mean(loc_err)), 1) if loc_err else None,
        "loc_error_max_m": round(float(np.max(loc_err)), 1) if loc_err else None,
        "latency_s": latency, "confirmed_track_details": walk_track,
    }
    with open(run_dir / ("score_alerts_only.json" if alerts_only else "score.json"), "w", encoding="utf-8") as f:
        json.dump(res, f, indent=2)
    return res


def fmt(r: dict) -> str:
    le = "-" if r["loc_error_mean_m"] is None else f"{r['loc_error_mean_m']:.1f}/{r['loc_error_max_m']:.1f}"
    lines = [f"{r['run']} [{r['mode']}]",
             f"  alerts {r['raw_alerts']} -> incidents {r['incidents']} (confirmed {r['confirmed_incidents']}, "
             f"weather-suppressed {r['suppressed_incidents']}), tracks {r['tracks']} (confirmed {r['confirmed_tracks']})",
             f"  true events detected {r['true_events_detected']}/{r['true_events']}, false confirmed incidents "
             f"{r['false_confirmed_incidents']}, loc error mean/max {le} m, latency {r['latency_s'] or '-'}"]
    for tid, d in r["confirmed_track_details"].items():
        lines.append(f"  track {tid}: {d['incidents']} confirmed incident(s), {d['class']}, s {d['s_first']:.0f} -> "
                     f"{d['s_last']:.0f} m, {d['direction']} {d['speed_mps']:.1f} m/s"
                     + (f", flags {','.join(d['flags'])}" if d["flags"] else ""))
    return "\n".join(lines)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("runs", nargs="+", help="run folders or glob patterns")
    ap.add_argument("--alerts-only", action="store_true")
    ap.add_argument("--replay", action="store_true", help="re-run the replay even if incidents.csv exists")
    ap.add_argument("--config", default=str(DEFAULT_CONFIG))
    a = ap.parse_args(argv)
    dirs = []
    for pat in a.runs:
        hits = sorted(glob.glob(pat)) or [pat]
        dirs += [Path(h) for h in hits if Path(h).is_dir() and not Path(h).name.startswith("live_")]
    if not dirs:
        raise SystemExit("no run folders found")
    results = [score_run(d, a.config, a.alerts_only, a.replay) for d in dirs]
    for r in results:
        print(fmt(r))
    if len(results) > 1:
        tot = lambda k: sum(r[k] for r in results)  # noqa: E731
        print(f"TOTAL over {len(results)} runs: alerts {tot('raw_alerts')}, incidents {tot('incidents')}, "
              f"confirmed {tot('confirmed_incidents')}, false confirmed {tot('false_confirmed_incidents')}, "
              f"true events detected {tot('true_events_detected')}/{tot('true_events')}")


if __name__ == "__main__":
    main()
