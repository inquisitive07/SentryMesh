"""Phase 4b: tune correlator config v2 on TUNING seeds 1-20 only (never 101-150).

    python -m evaluation.tune_v2 build [--workers 7]            simulate the tuning set once, cache the messages
    python -m evaluation.tune_v2 eval <cand.yaml> [--workers 7]  replay the correlator per candidate, score, print

Tuning set (all seeds 1-20, both sites):
  objective : storm_30min under uniform weather and two TUNING non-uniform weather settings (TUNE_WEATHER, both
              different from E2N's constants, which are used only for the final evaluation)
  constraints: the E1 scenarios (uniform weather); storm_with_intruder under the tuning non-uniform settings (guard)
The simulation is identical for every candidate (only the correlator changes), so it is simulated once and the
node messages are cached in evaluation/results_tuning_v2/cache/ (gitignored). Candidates file (yaml):
  {name: {correlator overrides}, ...}; "v1" = no overrides (frozen_config.yaml as it is) is always added.
"""
from __future__ import annotations

import argparse
import copy
import gzip
import json
import multiprocessing as mp
import pickle
import statistics
import sys
import time
from collections import defaultdict
from datetime import timedelta
from pathlib import Path

import numpy as np

from correlator.output import incident_row
from correlator.replay import run_correlator
from sim.engine import Simulation, deep_merge
from sim.world import World

from .runner import EVAL_DIR, EXPERIMENTS, FROZEN, START, load_scenario, load_yaml, remap_scenario, score_logs, \
    site_config

ROOT = EVAL_DIR / "results_tuning_v2"
CACHE = ROOT / "cache"
SEEDS = list(range(1, 21))

# Tuning weather: deliberately NOT E2N's constants (front 5 m/s, shelter 3 dB, patch_std 0.5, 80 m cells, 2 m/s).
# T1 harsher and faster, T2 milder and slower; E2N is only used for the final evaluation on seeds 101-150.
TUNE_WEATHER = {
    "uniform": None,
    "T1": {"enabled": True, "front_speed_m_s": 8.0, "shelter_std_db": 4.0, "patch_std": 0.7,
           "patch_size_m": 50.0, "patch_drift_m_s": 3.0},
    "T2": {"enabled": True, "front_speed_m_s": 3.0, "shelter_std_db": 2.0, "patch_std": 0.3,
           "patch_size_m": 120.0, "patch_drift_m_s": 1.0},
}
E1_SCENARIOS = ["intruder_walk_along_fence", "intruder_climb_at_one_point", "vehicle_at_gate", "digging_near_post",
                "storm_wind_rain", "storm_with_intruder", "cctv_down_then_intruder", "node_failure_during_intrusion",
                "quiet_baseline"]


def tuning_jobs() -> list[dict]:
    ex = load_yaml(EXPERIMENTS)
    jobs = []
    for site, spec in ex["sites"].items():
        for seed in SEEDS:
            for w in TUNE_WEATHER:
                jobs.append({"set": "storm", "weather": w, "scenario": "storm_30min", "site": site, "spec": spec or {},
                             "seed": seed})
            for sc in E1_SCENARIOS:
                jobs.append({"set": "E1", "weather": "uniform", "scenario": sc, "site": site, "spec": spec or {},
                             "seed": seed})
            for w in ("T1", "T2"):
                jobs.append({"set": "guard", "weather": w, "scenario": "storm_with_intruder", "site": site,
                             "spec": spec or {}, "seed": seed})
    return jobs


def cache_path(j: dict) -> Path:
    return CACHE / f"{j['set']}_{j['weather']}_{j['site']}_{j['scenario']}_s{j['seed']}.pkl.gz"


def simulate(j: dict) -> str | None:
    """Same steps as runner.run_job (no correlator): simulate and cache messages + ground truth."""
    try:
        ex = load_yaml(EXPERIMENTS)
        base = load_yaml(FROZEN)
        cfg, src, dst = site_config(base, j["spec"])
        sc = remap_scenario(load_scenario(j["scenario"], ex["inline_scenarios"]), src, dst)
        nu = TUNE_WEATHER[j["weather"]]
        if nu:
            cfg = deep_merge(cfg, {"signal": {"environment": {"nonuniform": nu}}})
        sim = Simulation(cfg, sc, seed=j["seed"])
        sim.start(START)
        events, ticks, alerts, msgs = [], [], [], []
        while not sim.done():
            r = sim.step(START + timedelta(seconds=sim.t))
            events += r.events
            ticks += r.ticks
            alerts += r.alerts
            msgs += [(m["t"], m["topic"], m["payload"]) for m in r.messages]
        sim.stop()
        baseline_spacing = World(site_config(base, j["spec"])[0]).length / int(base["world"]["nodes"]["count"])
        keep_ticks = [{k: t[k] for k in ("t", "predicted_class", "confidence", "dominant_source")} for t in ticks
                      if t["predicted_class"] and t["predicted_class"] != "normal_noise"]
        d = {"job": j, "cfg": sim.cfg, "msgs": msgs, "events": events, "alerts": alerts, "ticks": keep_ticks,
             "node_s": {n.node_id: n.s for n in sim.world.nodes}, "length": sim.world.length,
             "tol": float(ex["match"]["tolerance_spacings"]) * baseline_spacing, "grace": float(ex["match"]["grace_s"]),
             "carry": float(ex["match"]["carryover_s"]), "duration": sim.duration,
             "vote": float(base["correlator"]["incident"]["telemetry_min_conf"])}
        with gzip.open(cache_path(j), "wb", compresslevel=1) as f:
            pickle.dump(d, f, protocol=pickle.HIGHEST_PROTOCOL)
        return None
    except Exception as e:   # noqa: BLE001
        return f"{cache_path(j).name}: {type(e).__name__}: {e}"


def correlate(args) -> dict:
    """Replay one cached run with each candidate; returns per-candidate scored modes."""
    path, cands, modes_run = args
    with gzip.open(path, "rb") as f:
        d = pickle.load(f)
    out = {"job": d["job"], "duration": d["duration"], "res": {}}
    for name, ov in cands.items():
        incs = {}
        for mode, use_tel in (("alerts_telemetry", True), ("alerts_only", False)):
            if mode not in modes_run:
                incs[mode] = []
                continue
            ccfg = copy.deepcopy(d["cfg"])
            ccfg["correlator"] = deep_merge(ccfg["correlator"], ov or {})
            ccfg["correlator"]["use_telemetry"] = use_tel
            rows = []
            run_correlator(ccfg, d["msgs"], START, lambda em, rows=rows: rows.append(incident_row(em)))
            incs[mode] = rows          # same in-memory rows as runner.run_job scores
        modes = score_logs(d["events"], d["alerts"], incs, d["node_s"], d["length"], d["tol"], d["grace"],
                           d["duration"], d["carry"], d["ticks"], d["vote"])
        out["res"][name] = {m: {k: v for k, v in r.items() if k != "per_event"} | {"per_event": r["per_event"]}
                            for m, r in modes.items() if m in ("alerts_telemetry", "alerts_only",
                                                               "alerts_telemetry_watch")}
    return out


# --- summary --------------------------------------------------------------------------------------
def _mean(v):
    v = [x for x in v if x is not None]
    return float(np.mean(v)) if v else float("nan")


def summarise(results: list[dict], names: list[str]) -> dict:
    """Pre-declared objective + constraints (PROGRESS.md, Phase 4b) per candidate."""
    S = {}
    for n in names:
        s = {}
        by = defaultdict(list)
        for r in results:
            by[(r["job"]["set"], r["job"]["weather"], r["job"]["site"], r["job"]["scenario"])].append(r)
        # objective: storm FA/h, alerts+telemetry, mean over the 6 cells (3 weathers x 2 sites); also alerts-only
        for mode in ("alerts_telemetry", "alerts_only"):
            cells = {}
            for (st, w, site, sc), rs in by.items():
                if st == "storm":
                    cells[(w, site)] = _mean([x["res"][n][mode]["false_alarms_per_h"] for x in rs])
            s[f"storm_fa_{mode}"] = cells
        s["objective"] = _mean(list(s["storm_fa_alerts_telemetry"].values()))
        for site in ("dj_hostel", "rect_100x60"):
            e1 = [r for r in results if r["job"]["set"] == "E1" and r["job"]["site"] == site]
            for mode, key in (("alerts_telemetry", "det"), ("alerts_telemetry_watch", "det_watch")):
                per_seed = defaultdict(lambda: [0, 0])
                for r in e1:
                    m = r["res"][n][mode]
                    if m["true_events"]:
                        per_seed[r["job"]["seed"]][0] += m["detected_events"]
                        per_seed[r["job"]["seed"]][1] += m["true_events"]
                s[f"{key}_{site}"] = _mean([a / b for a, b in per_seed.values()])
            walk = [r["res"][n]["alerts_telemetry"]["per_event"].get("intruder1", {}).get("latency_s")
                    for r in e1 if r["job"]["scenario"] == "intruder_walk_along_fence"]
            walk = [x for x in walk if x is not None]
            s[f"walk_delay_med_{site}"] = statistics.median(walk) if walk else float("nan")
            s[f"walk_missed_{site}"] = sum(1 for r in e1 if r["job"]["scenario"] == "intruder_walk_along_fence") - len(walk)
            s[f"veh_fi_{site}"] = _mean([r["res"][n]["alerts_telemetry"]["false_alarms"] for r in e1
                                         if r["job"]["scenario"] == "vehicle_at_gate"])
            s[f"e1_fa_{site}"] = _mean([r["res"][n]["alerts_telemetry"]["false_alarms"] for r in e1])
            g = [r for r in results if r["job"]["set"] == "guard" and r["job"]["site"] == site]
            s[f"guard_det_{site}"] = _mean([r["res"][n]["alerts_telemetry"]["detection_rate"] for r in g])
        S[n] = s
    return S


def check(S: dict, n: str) -> list[str]:
    """Constraint violations of candidate n vs v1 (pre-declared, PROGRESS.md)."""
    v, c, bad = S["v1"], S[n], []
    for site in ("dj_hostel", "rect_100x60"):
        if c[f"det_{site}"] < v[f"det_{site}"] - 0.02:
            bad.append(f"det {site}")
        if c[f"det_watch_{site}"] < v[f"det_watch_{site}"] - 0.01:
            bad.append(f"watch {site}")
        if c[f"walk_delay_med_{site}"] > v[f"walk_delay_med_{site}"] + 1.0:
            bad.append(f"walk delay {site}")
        if c[f"veh_fi_{site}"] > v[f"veh_fi_{site}"] + 1e-9:
            bad.append(f"vehicle FI {site}")
        if c[f"guard_det_{site}"] < v[f"guard_det_{site}"] - 0.05:
            bad.append(f"guard {site}")
    return bad


def print_table(S: dict):
    W = list(TUNE_WEATHER)
    hdr = ["cand", "OBJ"] + [f"{w[:2]}-{s[:2]}" for s in ("dj", "re") for w in W] + \
          ["AOobj", "det dj/re", "watch dj/re", "walk med dj/re", "veh dj/re", "guard dj/re", "violations"]
    print(" | ".join(hdr))
    for n, s in S.items():
        cells = s["storm_fa_alerts_telemetry"]
        row = [n, f"{s['objective']:.2f}"]
        row += [f"{cells.get((w, site), float('nan')):.1f}" for site in ("dj_hostel", "rect_100x60") for w in W]
        row.append(f"{_mean(list(s['storm_fa_alerts_only'].values())):.2f}")
        for k, dg in (("det", 3), ("det_watch", 3), ("walk_delay_med", 1), ("veh_fi", 2), ("guard_det", 3)):
            row.append(f"{s[f'{k}_dj_hostel']:.{dg}f}/{s[f'{k}_rect_100x60']:.{dg}f}")
        row.append(",".join(check(S, n)) or "ok")
        print(" | ".join(row))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["build", "eval"])
    ap.add_argument("candidates", nargs="?")
    ap.add_argument("--workers", type=int, default=7)
    ap.add_argument("--v1-cached", action="store_true", help="take v1 from summary_v1.json instead of replaying it")
    ap.add_argument("--no-ao", action="store_true", help="skip the alerts-only replay (faster; its column = 0)")
    ap.add_argument("--sets", default="storm,E1,guard", help="subset of the tuning set to replay")
    a = ap.parse_args(argv)
    CACHE.mkdir(parents=True, exist_ok=True)
    t0 = time.monotonic()
    if a.cmd == "build":
        todo = [j for j in tuning_jobs() if not cache_path(j).exists()]
        todo.sort(key=lambda j: -int("30min" in j["scenario"]))
        with mp.Pool(a.workers) as pool:
            errs = [e for e in pool.imap_unordered(simulate, todo, chunksize=2) if e]
        print(f"cached {len(todo)} runs in {time.monotonic() - t0:.0f} s, {len(errs)} errors")
        for e in errs:
            print("ERROR", e, file=sys.stderr)
        return
    cands = {} if a.v1_cached else {"v1": {}}
    if a.candidates:
        cands.update(load_yaml(a.candidates) or {})
    sets = set(a.sets.split(","))
    modes_run = ("alerts_telemetry",) if a.no_ao else ("alerts_telemetry", "alerts_only")
    jobs = [(str(cache_path(j)), cands, modes_run) for j in tuning_jobs() if j["set"] in sets]
    jobs.sort(key=lambda x: -int("30min" in x[0]))
    with mp.Pool(a.workers) as pool:
        results = list(pool.imap_unordered(correlate, jobs, chunksize=1))
    S = summarise(results, list(cands))
    if a.v1_cached:   # v1 summary from `eval` without candidates (same cache, same code path)
        v1 = json.loads((ROOT / "summary_v1.json").read_text(encoding="utf-8"))["v1"]
        for k in ("storm_fa_alerts_telemetry", "storm_fa_alerts_only"):
            v1[k] = {tuple(kk.strip("()").replace("'", "").split(", ")): vv for kk, vv in v1[k].items()}
        S = {"v1": v1, **S}
    print_table(S)
    out = ROOT / f"summary_{Path(a.candidates).stem if a.candidates else 'v1'}.json"
    out.write_text(json.dumps({n: {k: (v if not isinstance(v, dict) else {str(kk): vv for kk, vv in v.items()})
                                   for k, v in s.items()} for n, s in S.items()}, indent=1), encoding="utf-8")
    print(f"{len(results)} runs x {len(cands)} candidates in {time.monotonic() - t0:.0f} s -> {out}")


if __name__ == "__main__":
    mp.freeze_support()
    main()
