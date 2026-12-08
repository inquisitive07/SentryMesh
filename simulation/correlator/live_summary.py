"""Summary of a live correlator session (for the live test report):
python -m correlator.live_summary runs\\live_<timestamp> [--node node_01]

Reads the session's messages.csv (everything the correlator received) and incidents.csv, and prints:
- messages per node and topic (does node_01 send telemetry at ~2 Hz like the sim nodes?)
- node_01 telemetry: excess over its noise floor (median / 90th percentile / max, and share of windows above the
  correlator's level margin and weather "raised" thresholds), classes it voted
- node_01 alerts, and the incidents/WATCH rows that include node_01
"""
from __future__ import annotations

import argparse
import csv
import json
from collections import Counter
from pathlib import Path

import numpy as np

from .output import DEFAULT_CONFIG, load_yaml


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("run_dir")
    ap.add_argument("--node", default="node_01")
    a = ap.parse_args(argv)
    d = Path(a.run_dir)
    cfg = load_yaml(DEFAULT_CONFIG)["correlator"]
    margin, raised = float(cfg["incident"]["level_margin_db"]), float(cfg["weather"]["raised_db"])

    per = Counter()
    t0 = t1 = None
    tel, alerts = [], []
    with open(d / "messages.csv", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            parts = r["topic"].split("/")
            if len(parts) != 3:
                continue
            per[(parts[1], parts[2])] += 1
            t = float(r["t"])
            t0, t1 = (t if t0 is None else t0), t
            if parts[1] == a.node and parts[2] == "telemetry":
                m = json.loads(r["payload"])
                tel.append((t, max(m["vib_level"], m["aud_level"]) - m.get("noise_floor", 0.0),
                            m["top_class"], m["top_conf"]))
            elif parts[1] == a.node and parts[2] == "alert":
                m = json.loads(r["payload"])
                alerts.append((t, m["class"], m["confidence"]))
    span = (t1 - t0) if t0 is not None else 0.0
    print(f"Session {d.name}: {span:.0f} s of messages")
    nodes = sorted({n for n, _ in per})
    kinds = ("alert", "telemetry", "heartbeat", "status")
    print(f"{'node':<10}" + "".join(f"{k:>11}" for k in kinds) + "   telemetry/s")
    for n in nodes:
        rate = per[(n, "telemetry")] / span if span else 0.0
        print(f"{n:<10}" + "".join(f"{per[(n, k)]:>11}" for k in kinds) + f"   {rate:.2f}")

    print(f"\n{a.node} telemetry: {len(tel)} messages")
    if tel:
        ex = np.array([x[1] for x in tel])
        print(f"  excess over noise floor (dB): median {np.median(ex):.1f}, p90 {np.percentile(ex, 90):.1f}, "
              f"max {ex.max():.1f}")
        print(f"  windows >= level margin {margin} dB: {np.mean(ex >= margin):.0%}; "
              f">= weather 'raised' {raised} dB: {np.mean(ex >= raised):.0%}")
        votes = Counter(c for _, _, c, conf in tel if c != "normal_noise" and conf is not None)
        print(f"  class votes (non-noise windows): {dict(votes) or 'none'}")
    print(f"\n{a.node} alerts: {len(alerts)}")
    for t, c, conf in alerts:
        print(f"  t={t:7.1f}s {c} {conf}")

    inc = d / "incidents.csv"
    if inc.exists():
        with open(inc, encoding="utf-8") as f:
            rows = [r for r in csv.DictReader(f) if a.node in r["nodes"].split(";")]
        ids = sorted({r["incident_id"] for r in rows})
        print(f"\nIncidents with {a.node} as a source: {len(ids)}")
        for i in ids:
            rs = [r for r in rows if r["incident_id"] == i]
            conf = any(r["confirmed"] == "1" for r in rs)
            nodes_all = sorted({n for r in rs for n in r["nodes"].split(";") if n})
            print(f"  {i}: t={float(rs[0]['t']):.1f}-{float(rs[-1]['t']):.1f}s {rs[-1]['class']} "
                  f"{'CONFIRMED' if conf else 'WATCH only'} nodes={','.join(nodes_all)} "
                  f"s={float(rs[0]['position_m']):.1f}m {rs[-1]['suppressed_reason']}")


if __name__ == "__main__":
    main()
