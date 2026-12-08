"""Incident outputs: incidents.csv, terminal lines, config loading shared by run/replay/score."""
from __future__ import annotations

import csv
import json
from pathlib import Path

import yaml

from sim.engine import deep_merge

SIM_DIR = Path(__file__).resolve().parent.parent
RUNS_DIR = SIM_DIR / "runs"
DEFAULT_CONFIG = SIM_DIR / "config.yaml"

INCIDENT_COLS = ["t", "timestamp", "published", "incident_id", "track_id", "status", "class", "confidence",
                 "position_m", "x", "y", "nodes", "verified", "confirmed", "suppressed_reason", "verification",
                 "direction", "speed_mps", "predicted", "flags"]


def load_yaml(path) -> dict:
    with open(path, encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def correlator_config(layout_cfg: dict, config_path=DEFAULT_CONFIG, alerts_only: bool = False) -> dict:
    """Node layout/world from layout_cfg (e.g. a run's config_used.yaml); correlator parameters and real-node
    positions from config_path (the current config.yaml), so the correlator can be re-tuned without re-simulating."""
    cur = load_yaml(config_path)
    cfg = deep_merge(layout_cfg, {"correlator": cur["correlator"]})
    if "real_nodes" in cur.get("world", {}):
        cfg["world"]["real_nodes"] = cur["world"]["real_nodes"]
    if alerts_only:
        cfg["correlator"]["use_telemetry"] = False
    return cfg


def incident_row(em: dict) -> dict:
    """One incidents.csv row (all values as written to the CSV) from a correlator emission."""
    m = em["msg"]
    row = {k: m.get(k, "") for k in INCIDENT_COLS}
    row.update(t=em["t"], published=int(em["publish"]), nodes=";".join(m["nodes"]),
               flags=";".join(m["flags"]), verified=int(m["verified"]), confirmed=int(m["confirmed"]),
               predicted=int(m["predicted"]))
    return row


class IncidentCsv:
    def __init__(self, path: Path):
        self.path = path
        self.f = open(path, "w", newline="", encoding="utf-8")
        self.w = csv.DictWriter(self.f, fieldnames=INCIDENT_COLS)
        self.w.writeheader()
        self.rows = 0

    def write(self, em: dict):
        self.w.writerow(incident_row(em))
        self.rows += 1

    def flush(self):
        self.f.flush()

    def close(self):
        self.f.close()


def payload(msg: dict) -> str:
    return json.dumps(msg)


def describe(em: dict) -> str | None:
    """One terminal line for a published new/closed message (updates are only in the CSV / MQTT)."""
    m = em["msg"]
    if not em["publish"] or m["status"] == "update":
        return None
    tag = "CONFIRMED" if m["confirmed"] else ("SUPPRESSED" if m["suppressed_reason"] else "unconfirmed")
    extra = f" {m['suppressed_reason']}" if m["suppressed_reason"] else ""
    gap = f" [{', '.join(m['flags'])}]" if m["flags"] else ""
    pred = " (predicted)" if m["predicted"] else ""
    return (f"[t={em['t']:6.1f}s] {m['status'].upper():<6} {m['incident_id']} {m['track_id']} {tag:<11} "
            f"{m['class'] or '?':<16} conf={m['confidence']:.2f} s={m['position_m']:6.1f}m{pred} "
            f"{m['direction']} {m['speed_mps']:.1f}m/s nodes={','.join(m['nodes'])} {m['verification']}{extra}{gap}")
