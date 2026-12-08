"""Offline replay: python -m correlator.replay runs/<run_folder> [--alerts-only] [--config config.yaml] [--quiet]

Feeds the run's messages.csv (every MQTT message the nodes published) through the correlator on the 0.5 s tick grid
and writes <run>/incidents.csv (or incidents_alerts_only.csv). Deterministic: same run + config = same output.
Node layout comes from the run's config_used.yaml; correlator parameters from the current config.yaml.
"""
from __future__ import annotations

import argparse
import csv
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .engine import Correlator
from .nodes import NodeMap
from .output import DEFAULT_CONFIG, IncidentCsv, correlator_config, describe, load_yaml


def load_messages(run_dir: Path) -> list[tuple[float, str, str]]:
    p = run_dir / "messages.csv"
    if not p.exists():
        raise SystemExit(f"{p} not found: re-run the scenario with the Phase 2 simulator (it writes messages.csv).")
    with open(p, newline="", encoding="utf-8") as f:
        return [(float(r["t"]), r["topic"], r["payload"]) for r in csv.DictReader(f)]


def run_correlator(cfg: dict, msgs: list[tuple[float, str, str]], start: datetime, on_emission=None) -> Correlator:
    """Feed (t, topic, payload) messages through a new Correlator on the tick grid, then let open incidents close.
    Calls on_emission(em) for every emission; returns the correlator (for incidents, tracks, stats)."""
    tick = float(cfg["node"]["tick_s"])
    nodes = NodeMap.from_config(cfg)
    cor = Correlator(cfg, nodes, lambda t: (start + timedelta(seconds=t)).isoformat(), tick)
    last = msgs[-1][0] if msgs else 0.0
    end = last + cor.window + cor.gap_hold + tick   # after the last message, let open incidents close normally
    emit = on_emission or (lambda em: None)
    i, k = 0, 0
    while True:
        t = round(k * tick, 6)
        while i < len(msgs) and msgs[i][0] <= t + 1e-9:
            cor.on_message(msgs[i][0], msgs[i][1], msgs[i][2])
            i += 1
        for em in cor.advance(t):
            emit(em)
        k += 1
        if i >= len(msgs) and t >= last and (t >= end or all(inc.closed for inc in cor.incidents)):
            break
    for em in cor.finish(t):
        emit(em)
    return cor


def replay(run_dir: Path, config_path=DEFAULT_CONFIG, alerts_only: bool = False, quiet: bool = True,
           out_name: str | None = None) -> dict:
    run_dir = Path(run_dir)
    cfg = correlator_config(load_yaml(run_dir / "config_used.yaml"), config_path, alerts_only)
    meta_p = run_dir / "meta.json"
    start = datetime.fromisoformat(json.load(open(meta_p))["start_utc"]) if meta_p.exists() else         datetime(2026, 1, 1, tzinfo=timezone.utc)
    msgs = load_messages(run_dir)
    out_name = out_name or ("incidents_alerts_only.csv" if alerts_only else "incidents.csv")
    out = IncidentCsv(run_dir / out_name)
    published = 0

    def handle(em):
        nonlocal published
        out.write(em)
        published += em["publish"]
        if not quiet and (line := describe(em)):
            print(line)

    cor = run_correlator(cfg, msgs, start, handle)
    out.close()
    return {"incidents_csv": str(out.path), "rows": out.rows, "published": published,
            "incidents": len(cor.incidents), "tracks": len(cor.tracker.tracks),
            "environmental_periods": cor.weather.periods, "stats": dict(cor.stats)}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("run_dir")
    ap.add_argument("--alerts-only", action="store_true", help="ignore telemetry (alerts-only correlation)")
    ap.add_argument("--config", default=str(DEFAULT_CONFIG), help="correlator parameters (default: config.yaml)")
    ap.add_argument("--quiet", action="store_true")
    a = ap.parse_args(argv)
    r = replay(Path(a.run_dir), a.config, a.alerts_only, quiet=a.quiet)
    env = ", ".join(f"{p[0]:.0f}s-{'end' if p[1] != p[1] else f'{p[1]:.0f}s'}" for p in r["environmental_periods"]) or "none"
    print(f"Replayed {a.run_dir}: {r['stats'].get('alerts', 0)} alerts -> {r['incidents']} incidents in "
          f"{r['tracks']} tracks; environmental periods: {env}. Wrote {r['incidents_csv']}")


if __name__ == "__main__":
    main()
