"""Offline backup view: python -m evaluation.replay_view runs\\<run> [--out file.html] [--no-open]

Builds ONE self-contained HTML file (2D canvas, no map tiles, no CDN, no MQTT) that replays a run folder: fence,
gate, cameras, nodes coloured by state, true actors with trails, correlator WATCH / INCIDENT markers with track
trails, weather banner, play/pause, speed and time sliders. Works fully offline (demo fallback).

Accepts sim.run folders (runs/<ts>_<scenario>_s<seed>/: config_used.yaml, events/ticks/alerts/messages.csv;
incidents.csv is made by correlator.replay if missing) and evaluation run folders (meta.json with layout, *.csv.gz).
Writes <run>/replay.html (or --out) and opens it in the default browser.
"""
from __future__ import annotations

import argparse
import csv
import gzip
import json
import webbrowser
from pathlib import Path

import yaml

from sim.world import World

TEMPLATE = Path(__file__).resolve().parent / "replay_view.html"


def read_csv(run: Path, name: str) -> list[dict] | None:
    for p, opener in ((run / f"{name}.csv", open), (run / f"{name}.csv.gz", gzip.open)):
        if p.exists():
            with opener(p, "rt", newline="", encoding="utf-8") as f:
                return list(csv.DictReader(f))
    return None


def layout_of(run: Path) -> tuple[dict, dict]:
    """(layout, meta) from an evaluation run's meta.json or a sim.run folder's config_used.yaml."""
    meta_p = run / "meta.json"
    meta = json.loads(meta_p.read_text(encoding="utf-8")) if meta_p.exists() else {}
    if "layout" in meta:
        return meta["layout"], meta
    with open(run / "config_used.yaml", encoding="utf-8") as f:
        cfg = yaml.safe_load(f)
    w = World(cfg)
    scen = {}
    if (run / "scenario.yaml").exists():
        scen = yaml.safe_load((run / "scenario.yaml").read_text(encoding="utf-8")) or {}
    layout = {"length": w.length, "perimeter": w.vertices.round(2).tolist(),
              "gate": {"s": w.gate_s, "xy": w.gate_xy.round(2).tolist(), "width_m": w.gate_width},
              "nodes": [{"id": n.node_id, "s": round(n.s, 2), "xy": n.xy.round(2).tolist()} for n in w.nodes],
              "cameras": w.cameras, "tick_s": float(cfg["node"]["tick_s"]), "duration": float(scen.get("duration", 0))}
    meta.setdefault("scenario_used", scen)
    meta.setdefault("cctv_outages", scen.get("cctv_outages", []))
    meta.setdefault("node_failures", scen.get("node_failures", []))
    return layout, meta


def build_data(run: Path) -> dict:
    run = Path(run)
    layout, meta = layout_of(run)
    events = read_csv(run, "events") or []
    incidents = read_csv(run, "incidents")
    if incidents is None and (run / "messages.csv").exists():
        from correlator.replay import replay
        replay(run, quiet=True)
        incidents = read_csv(run, "incidents")
    incidents = incidents or []
    ticks = read_csv(run, "ticks") or []
    alerts = read_csv(run, "alerts") or []
    tick = float(layout.get("tick_s", 0.5))
    t_end = max([float(r["t"]) for r in events + ticks + incidents] + [float(layout.get("duration") or 0)])
    n = int(round(t_end / tick)) + 1

    actors, weather = {}, {}
    for r in events:
        k = int(round(float(r["t"]) / tick))
        if r["x"] == "":
            w = weather.setdefault(r["event_id"], {"type": r["type"], "strength": float(r["strength"]),
                                                   "start": float(r["t"]), "end": float(r["t"])})
            w["end"] = float(r["t"]) + tick
        else:
            a = actors.setdefault(r["event_id"], {"type": r["type"], "pts": []})
            a["pts"].append([k, round(float(r["x"]), 2), round(float(r["y"]), 2)])

    states = {nd["id"]: ["."] * n for nd in layout["nodes"]}
    for r in ticks:
        s = states.get(r["node_id"])
        if s is None:
            continue
        k = int(round(float(r["t"]) / tick))
        if 0 <= k < n:
            s[k] = "o" if r["online"] == "0" else ("a" if r["alert"] == "1" else ("d" if r["detected"] == "1" else "."))
    if not ticks:   # no tick log: mark alerts and scenario failures only
        for r in alerts:
            k = int(round(float(r["t"]) / tick))
            if r["node_id"] in states and 0 <= k < n:
                states[r["node_id"]][k] = "a"
        for f in meta.get("node_failures", []):
            if f["node"] in states:
                for k in range(int(float(f["at"]) / tick), n):
                    states[f["node"]][k] = "o"

    inc = [[float(r["t"]), r["incident_id"], r["track_id"], r["status"], r["class"], float(r["x"]), float(r["y"]),
            int(r["confirmed"]), 1 if r["suppressed_reason"] else 0, int(r["predicted"]), r["nodes"],
            r.get("verification", ""), float(r["position_m"])] for r in incidents]
    al = [[float(r["t"]), r["node_id"], r["class"], float(r["confidence"]), r.get("source_type", "")] for r in alerts]
    title = meta.get("scenario") or (meta.get("scenario_used") or {}).get("name") or run.name
    sub = ", ".join(str(x) for x in (f"seed {meta['seed']}" if "seed" in meta else None,
                                     meta.get("site"), f"{meta['param']}={meta['value']}" if meta.get("param") else None)
                    if x)
    return {"title": title, "subtitle": sub, "run": run.name, "tick": tick, "frames": n, "layout": layout,
            "actors": actors, "weather": list(weather.values()), "states": {k: "".join(v) for k, v in states.items()},
            "alerts": al, "incidents": inc, "cctv_outages": meta.get("cctv_outages", []),
            "description": ((meta.get("scenario_used") or {}).get("description") or "").strip()}


def render(run: Path, out: Path | None = None) -> Path:
    data = build_data(run)
    blob = json.dumps(data, separators=(",", ":")).replace("</", "<\\/")
    html = TEMPLATE.read_text(encoding="utf-8").replace("/*__DATA__*/null", blob)
    out = Path(out) if out else Path(run) / "replay.html"
    out.write_text(html, encoding="utf-8")
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("run_dir")
    ap.add_argument("--out", help="output HTML (default <run>/replay.html)")
    ap.add_argument("--no-open", action="store_true", help="do not open the browser")
    a = ap.parse_args(argv)
    run = Path(a.run_dir)
    if not run.is_dir():
        raise SystemExit(f"{run} is not a run folder")
    out = render(run, a.out)
    print(f"Wrote {out}")
    if not a.no_open:
        webbrowser.open(out.resolve().as_uri())


if __name__ == "__main__":
    main()
