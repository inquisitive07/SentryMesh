"""One evaluation run: build the site config + scenario for a job, simulate headless (no MQTT, no pacing),
correlate in memory twice (alerts only; alerts + telemetry), score three modes, write the run folder.

Run folder (evaluation/results*/<exp>/runs/<site>/<setting>/<scenario>/s<seed>/):
  meta.json (job, git commit, config sha, layout), events/ticks/alerts.csv.gz (ground truth + node ticks),
  incidents.csv.gz + incidents_alerts_only.csv.gz (correlator output), result.json (written last = finished).
"""
from __future__ import annotations

import copy
import csv
import gzip
import hashlib
import json
import subprocess
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import yaml

from correlator.output import INCIDENT_COLS, incident_row
from correlator.replay import run_correlator
from sim.engine import Simulation, deep_merge
from sim.run import ALERT_COLS, EVENT_COLS, SCENARIO_DIR, TICK_COLS
from sim.world import World

from . import metrics

EVAL_DIR = Path(__file__).resolve().parent
FROZEN = EVAL_DIR / "frozen_config.yaml"            # correlator config v1 (Phase 4)
FROZEN_BY_VERSION = {"v1": FROZEN, "v2": EVAL_DIR / "frozen_config_v2.yaml",     # v2: Phase 4b (correlator only)
                     "v3": EVAL_DIR / "frozen_config_v3.yaml"}                     # v3: Phase 4c (correlator only)
EXPERIMENTS = EVAL_DIR / "experiments.yaml"
START = datetime(2026, 1, 1, tzinfo=timezone.utc)   # fixed sim start time: runs are reproducible byte for byte


def load_yaml(p) -> dict:
    with open(p, encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def file_sha(p: Path) -> str:
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()[:12]


# Code and inputs that determine a result: a change here (tracked or a new file) marks the commit "-dirty".
# Generated outputs (results folders, run logs, caches) never do, even while run_all is writing them.
DIRTY_PATHS = ("simulation/sim", "simulation/correlator", "simulation/scenarios", "simulation/evaluation",
               ":(exclude,glob)simulation/evaluation/results*/**", ":(exclude,glob)simulation/runs/**",
               ":(exclude,glob)**/__pycache__/**", ":(exclude,glob)simulation/evaluation/**/*.md")


def git_commit() -> str:
    try:
        root = EVAL_DIR.parent.parent
        h = subprocess.run(["git", "rev-parse", "--short=10", "HEAD"], cwd=root, capture_output=True, text=True,
                           check=True).stdout.strip()
        dirty = subprocess.run(["git", "status", "--porcelain", "--", *DIRTY_PATHS], cwd=root, capture_output=True,
                               text=True).stdout.strip()
        return h + ("-dirty" if dirty else "")
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


# --- sites ----------------------------------------------------------------------------------------
def _signed_offset(world: World, p) -> tuple[float, float]:
    s, d = world.project(p)
    inside = np.linalg.norm(world.fence_offset_point(s, d) - p) <= np.linalg.norm(world.fence_offset_point(s, -d) - p)
    return s, d if inside else -d


def remap_point(p, src: World, dst: World) -> list[float]:
    """Same relative arc position along the fence, same signed distance from it."""
    s, off = _signed_offset(src, np.asarray(p, float))
    q = dst.fence_offset_point(s * dst.length / src.length, off)
    return [round(float(q[0]), 2), round(float(q[1]), 2)]


def site_config(base: dict, site: dict) -> tuple[dict, World, World]:
    """(cfg for the site, base world, site world). Real nodes are dropped (not simulated)."""
    cfg = copy.deepcopy(base)
    cfg["world"]["real_nodes"] = []
    src = World(cfg)
    if not site.get("perimeter"):
        return cfg, src, src
    cfg["geo"]["active_site"] = None
    cfg["world"]["perimeter"] = site["perimeter"]
    dst_len = World(cfg).length
    k = dst_len / src.length
    cfg["world"]["gate"] = {"s": round(src.gate_s * k, 2), "width_m": src.gate_width}
    cfg["world"]["nodes"]["offset_m"] = round(float(cfg["world"]["nodes"]["offset_m"]) * k, 2)
    dst = World(cfg)
    cfg["cctv"]["cameras"] = [{"id": c["id"], "center": remap_point(c["center"], src, dst), "radius_m": c["radius_m"]}
                              for c in src.cameras]
    return cfg, src, World(cfg)


def remap_scenario(sc: dict, src: World, dst: World) -> dict:
    if src is dst:
        return sc
    k = dst.length / src.length
    sc = copy.deepcopy(sc)
    for e in sc.get("events", []):
        if "fence_s" in e:
            e["fence_s"] = round(float(e["fence_s"]) * k, 2)
        if "fence_path" in e:
            e["fence_path"]["from_s"] = round(float(e["fence_path"]["from_s"]) * k, 2)
            e["fence_path"]["to_s"] = round(float(e["fence_path"]["to_s"]) * k, 2)
        if "position" in e:
            e["position"] = remap_point(e["position"], src, dst)
        if "waypoints" in e:
            e["waypoints"] = [remap_point(p, src, dst) for p in e["waypoints"]]
    return sc


# --- settings -------------------------------------------------------------------------------------
def confusion(p: float, classes: list[str]) -> dict:
    """Diagonal p, the rest spread evenly (rows sum to 1)."""
    n = len(classes)
    off = (1.0 - p) / (n - 1)
    return {c: [round(p if j == i else off, 6) for j in range(n)] for i, c in enumerate(classes)}


def apply_setting(param: str | None, value, cfg: dict, sc: dict, seed: int, failure_window) -> tuple[dict, dict]:
    cfg, sc = copy.deepcopy(cfg), copy.deepcopy(sc)
    if param is None:
        pass
    elif param == "node_count":
        length = World(cfg).length
        cfg["world"]["nodes"].update(count=int(value), spacing_m=None, offset_m=round(length / (2 * int(value)), 2))
    elif param == "node_count_random_phase":
        # same node count, but the whole node layout is shifted by a random fraction of a spacing per seed, so the
        # fixed scenario events land at a random position relative to the nodes (placement-artefact check, E3R)
        length = World(cfg).length
        sp = length / int(value)
        phase = float(np.random.default_rng([seed, 777, int(value)]).uniform(0.0, sp))
        cfg["world"]["nodes"].update(count=int(value), spacing_m=None, offset_m=round(phase, 2))
    elif param == "node_accuracy":
        cfg["classifier"]["confusion"] = confusion(float(value), cfg["classifier"]["classes"])
    elif param == "wrong_class_scale":
        cfg["classifier"]["confidence"]["wrong_class_scale"] = float(value)
    elif param == "failed_nodes":
        k = int(value)
        if k:
            ids = [n.node_id for n in World(cfg).nodes]
            rng = np.random.default_rng([seed, 4242, k])      # separate stream: the sim's own RNG is untouched
            chosen = rng.choice(len(ids), size=k, replace=False)
            times = rng.uniform(float(failure_window[0]), float(failure_window[1]), size=k)
            sc["node_failures"] = [{"node": ids[i], "at": round(float(t), 1)} for i, t in zip(chosen, times)]
    else:
        raise ValueError(f"unknown sweep param {param!r}")
    return cfg, sc


def load_scenario(name: str, inline: dict) -> dict:
    if name in inline:
        return {"name": name, **copy.deepcopy(inline[name])}
    return load_yaml(SCENARIO_DIR / f"{name}.yaml")


# --- scoring ------------------------------------------------------------------------------------
def score_logs(events, alerts, incs: dict, node_s: dict, length: float, tol: float, grace: float,
               duration: float, carry: float, ticks=None, vote_min_conf: float = 0.5) -> dict:
    """Metrics for the scoring modes (metrics.MODES + metrics.WATCH_MODES) from a run's logs."""
    truth = metrics.event_tracks(events)
    sup_alerts = metrics.support_times(alerts)
    sup_tel = metrics.support_times(alerts, ticks, vote_min_conf)
    sources = {"raw": metrics.raw_alarm_rows(alerts, node_s)}
    for m_ in ("alerts_only", "alerts_telemetry"):
        sources[m_] = metrics.incident_alarm_rows(incs[m_])
        sources[m_ + "_watch"] = metrics.incident_alarm_rows(incs[m_], watch=True)
    modes = {}
    for mode, rows in sources.items():
        sup = sup_tel if mode.startswith("alerts_telemetry") else sup_alerts
        m = metrics.score(rows, truth, length, tol, grace, duration, carry, sup)
        m["incidents"] = len(alerts) if mode == "raw" else metrics.count_incidents(incs[mode.replace("_watch", "")])
        modes[mode] = m
    return modes


def _vote_conf() -> float:
    return float(load_yaml(FROZEN)["correlator"]["incident"]["telemetry_min_conf"])


def _read_gz(path: Path) -> list[dict]:
    with gzip.open(path, "rt", newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def rescore_dir(d: Path, git: str, carry: float) -> dict:
    """Re-score a finished run from its saved logs with the current metrics (no re-simulation). Keeps the
    simulation commit in "git" and records the scoring commit in "scoring_git"."""
    d = Path(d)
    meta = json.loads((d / "meta.json").read_text(encoding="utf-8"))
    res = json.loads((d / "result.json").read_text(encoding="utf-8"))
    lay = meta["layout"]
    incs = {"alerts_telemetry": _read_gz(d / "incidents.csv.gz"),
            "alerts_only": _read_gz(d / "incidents_alerts_only.csv.gz")}
    res["modes"] = score_logs(_read_gz(d / "events.csv.gz"), _read_gz(d / "alerts.csv.gz"), incs,
                              {n["id"]: n["s"] for n in lay["nodes"]}, lay["length"], meta["tolerance_m"],
                              meta["grace_s"], res["duration_s"], carry, _read_gz(d / "ticks.csv.gz"),
                              _vote_conf())
    res["scoring_git"] = git
    with open(d / "result.json", "w", encoding="utf-8") as f:
        json.dump(res, f, indent=1)
    return res


# --- one job --------------------------------------------------------------------------------------
def job_dir(out_root: Path, job: dict) -> Path:
    setting = "base" if job["param"] is None else f"{job['param']}={job['value']}"
    return out_root / job["exp"] / "runs" / job["site"] / setting / job["scenario"] / f"s{job['seed']}"


def _write_gz(path: Path, cols, rows):
    with gzip.open(path, "wt", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)


def run_job(job: dict) -> dict:
    """job: exp, site, site_spec, param, value, scenario, seed, out_root, inline, match, failure_window,
    git, config_sha, optional classifier (assumed | measured).
    Returns the result dict (also written to result.json)."""
    base = load_yaml(job.get("frozen") or FROZEN)
    cfg, src, dst = site_config(base, job["site_spec"])
    sc = remap_scenario(load_scenario(job["scenario"], job["inline"]), src, dst)
    if job.get("classifier", "assumed") == "measured":
        # Phase 5c: the device mic model's measured confusion matrix (evaluation/measured_confusion.yaml) replaces
        # the assumed 0.80 diagonal; everything else (confidence model, gate, correlator) is unchanged
        from .measured_confusion import load as load_measured
        cfg["classifier"]["confusion"] = load_measured()
    cfg, sc = apply_setting(job["param"], job["value"], cfg, sc, job["seed"], job["failure_window"])
    if job.get("sim_overrides"):
        cfg = deep_merge(cfg, job["sim_overrides"])

    sim = Simulation(cfg, sc, seed=job["seed"])
    sim.start(START)
    from datetime import timedelta
    events, ticks, alerts, msgs = [], [], [], []
    while not sim.done():
        r = sim.step(START + timedelta(seconds=sim.t))
        events += r.events
        ticks += r.ticks
        alerts += r.alerts
        msgs += [(m["t"], m["topic"], m["payload"]) for m in r.messages]
    sim.stop()

    incs = {}
    for mode, use_tel in (("alerts_telemetry", True), ("alerts_only", False)):
        ccfg = copy.deepcopy(sim.cfg)
        ccfg["correlator"]["use_telemetry"] = use_tel
        rows = []
        run_correlator(ccfg, msgs, START, lambda em, rows=rows: rows.append(incident_row(em)))
        incs[mode] = rows

    world = sim.world
    baseline_spacing = World(site_config(base, job["site_spec"])[0]).length / int(base["world"]["nodes"]["count"])
    tol = float(job["match"]["tolerance_spacings"]) * baseline_spacing
    grace = float(job["match"]["grace_s"])
    node_s = {n.node_id: n.s for n in world.nodes}
    modes = score_logs(events, alerts, incs, node_s, world.length, tol, grace, sim.duration,
                       float(job["match"]["carryover_s"]), ticks,
                       float(base["correlator"]["incident"]["telemetry_min_conf"]))

    d = job_dir(Path(job["out_root"]), job)
    d.mkdir(parents=True, exist_ok=True)
    layout = {"length": world.length, "perimeter": world.vertices.round(2).tolist(),
              "gate": {"s": world.gate_s, "xy": world.gate_xy.round(2).tolist(), "width_m": world.gate_width},
              "nodes": [{"id": n.node_id, "s": round(n.s, 2), "xy": n.xy.round(2).tolist()} for n in world.nodes],
              "cameras": world.cameras, "tick_s": sim.dt, "duration": sim.duration}
    meta = {k: job[k] for k in ("exp", "site", "param", "value", "scenario", "seed", "git", "config_sha")}
    meta.update(classifier=job.get("classifier", "assumed"), tolerance_m=round(tol, 2), grace_s=grace,
                scenario_used=sc, layout=layout,
                cctv_outages=sc.get("cctv_outages", []), node_failures=sc.get("node_failures", []))
    with open(d / "meta.json", "w", encoding="utf-8") as f:
        json.dump(meta, f, indent=1)
    _write_gz(d / "events.csv.gz", EVENT_COLS, events)
    _write_gz(d / "ticks.csv.gz", TICK_COLS, ticks)
    _write_gz(d / "alerts.csv.gz", ALERT_COLS, alerts)
    _write_gz(d / "incidents.csv.gz", INCIDENT_COLS, incs["alerts_telemetry"])
    _write_gz(d / "incidents_alerts_only.csv.gz", INCIDENT_COLS, incs["alerts_only"])
    result = {**{k: meta[k] for k in ("exp", "site", "param", "value", "scenario", "seed", "git", "config_sha")},
              "classifier": meta["classifier"], "duration_s": sim.duration, "raw_alerts": len(alerts), "scoring_git": job["git"], "modes": modes}
    with open(d / "result.json", "w", encoding="utf-8") as f:
        json.dump(result, f, indent=1)
    return result
