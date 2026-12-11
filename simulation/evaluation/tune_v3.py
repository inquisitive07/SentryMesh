"""Phase 4c: tune correlator config v3 on TUNING seeds 1-20 only, for the MEASURED node classifier (primary) and the
assumed 0.80 classifier (must not break). Never seeds 101-250.

    python -m evaluation.tune_v3 build --clf measured|assumed [--sets storm,E1,guard,stress] [--workers 7]
    python -m evaluation.tune_v3 eval <cand.yaml> --clf measured|assumed [--names a,b] [--sets ..] [--sites ..]
    python -m evaluation.tune_v3 table <cand.yaml> --clf measured|assumed [--names a,b]     (v1 and v2 always added)

Tuning set per classifier (seeds 1-20, both sites):
  storm  : storm_30min, weather uniform / T1 / T2 (tune_v2.TUNE_WEATHER; not E2N's constants)  -> objective
  E1     : the 9 E1 scenarios, uniform weather                                                   -> constraints
  guard  : storm_with_intruder under T1 and T2                                                   -> constraint
  stress : storm_stationary_cutter_node / _midway under uniform, T1, T2                          -> constraint
Simulated once, messages cached in evaluation/results_tuning_v3/cache/ (gitignored); the assumed classifier's
storm/E1/guard runs are the identical simulations already cached by tune_v2 and are read from there.
Candidates file (yaml): {name: {correlator overrides on top of frozen_config.yaml (v1)}}; v1 and v2 are always added;
names starting with "_" are skipped (yaml anchors).
`eval` replays the (candidate, set, site) chunks not stored yet (results_tuning_v3/res/, so each call stays short);
`table` summarises the stored chunks with the pre-declared objective/constraints -> summary_<clf>_<stem>.json.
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

from . import tune_v2
from .compare_v2 import HOLD_AFTER_S, HOLD_MIN, confirmed_coverage
from .runner import EVAL_DIR, EXPERIMENTS, FROZEN, FROZEN_BY_VERSION, START, load_scenario, load_yaml, \
    remap_scenario, score_logs, site_config

ROOT = EVAL_DIR / "results_tuning_v3"
CACHE = ROOT / "cache"
SEEDS = tune_v2.SEEDS                     # 1-20
TUNE_WEATHER = tune_v2.TUNE_WEATHER
E1_SCENARIOS = tune_v2.E1_SCENARIOS
STRESS = ["storm_stationary_cutter_node", "storm_stationary_cutter_midway"]
SITES = ("dj_hostel", "rect_100x60")
SETS = ("storm", "E1", "guard", "stress")
V2 = {"weather": {k: load_yaml(FROZEN_BY_VERSION["v2"])["correlator"]["weather"][k]
                  for k in ("baseline_window_s", "consistency_share")}}


def tuning_jobs(clf: str, sets=SETS, sites=SITES) -> list[dict]:
    ex = load_yaml(EXPERIMENTS)
    jobs = []
    for site, spec in ex["sites"].items():
        if site not in sites:
            continue
        for seed in SEEDS:
            base = {"clf": clf, "site": site, "spec": spec or {}, "seed": seed}
            if "storm" in sets:
                jobs += [{**base, "set": "storm", "weather": w, "scenario": "storm_30min"} for w in TUNE_WEATHER]
            if "E1" in sets:
                jobs += [{**base, "set": "E1", "weather": "uniform", "scenario": sc} for sc in E1_SCENARIOS]
            if "guard" in sets:
                jobs += [{**base, "set": "guard", "weather": w, "scenario": "storm_with_intruder"} for w in ("T1", "T2")]
            if "stress" in sets:
                jobs += [{**base, "set": "stress", "weather": w, "scenario": sc} for sc in STRESS for w in TUNE_WEATHER]
    return jobs


def cache_path(j: dict) -> Path:
    if j["clf"] == "assumed" and j["set"] != "stress":     # identical simulation, cached by tune_v2
        return tune_v2.cache_path(j)
    return CACHE / f"{j['clf']}_{j['set']}_{j['weather']}_{j['site']}_{j['scenario']}_s{j['seed']}.pkl.gz"


def simulate(j: dict) -> str | None:
    """Same steps as runner.run_job / tune_v2.simulate, with the job's node classifier."""
    try:
        ex = load_yaml(EXPERIMENTS)
        base = load_yaml(FROZEN)
        cfg, src, dst = site_config(base, j["spec"])
        if j["clf"] == "measured":
            from .measured_confusion import load as load_measured
            cfg["classifier"]["confusion"] = load_measured()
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


def stress_metrics(d: dict, rows: list[dict], latency) -> dict:
    ev = [e for e in d["events"] if e["event_id"] == "cutter"]
    t0, t1 = min(float(e["t"]) for e in ev), max(float(e["t"]) for e in ev)
    cov = confirmed_coverage(rows, float(ev[0]["fence_s"]), t0 + HOLD_AFTER_S, t1, d["length"], d["tol"])
    return {"detected": int(latency is not None), "coverage": cov, "lost": int(cov < HOLD_MIN)}


def correlate(args) -> dict:
    """Replay one cached run with each candidate (alerts + telemetry); scored like runner.run_job."""
    path, cands = args
    with gzip.open(path, "rb") as f:
        d = pickle.load(f)
    j = dict(d["job"])
    out = {"job": {k: j.get(k) for k in ("set", "weather", "site", "scenario", "seed")}, "res": {}}
    for name, ov in cands.items():
        ccfg = copy.deepcopy(d["cfg"])
        base_corr = load_yaml(FROZEN)["correlator"]          # candidates are overrides on v1's correlator
        ccfg["correlator"] = deep_merge(base_corr, ov or {})
        ccfg["correlator"]["use_telemetry"] = True
        rows = []
        run_correlator(ccfg, d["msgs"], START, lambda em, rows=rows: rows.append(incident_row(em)))
        modes = score_logs(d["events"], d["alerts"], {"alerts_telemetry": rows, "alerts_only": []}, d["node_s"],
                           d["length"], d["tol"], d["grace"], d["duration"], d["carry"], d["ticks"], d["vote"])
        res = {m: modes[m] for m in ("alerts_telemetry", "alerts_telemetry_watch")}
        if out["job"]["set"] == "stress":
            res["stress"] = stress_metrics(d, rows, modes["alerts_telemetry"]["per_event"]["cutter"]["latency_s"])
        out["res"][name] = res
    return out


# --- summary (objective and constraints declared in PROGRESS.md before scoring) ------------------
def _mean(v):
    v = [x for x in v if x is not None and not (isinstance(x, float) and np.isnan(x))]
    return float(np.mean(v)) if v else float("nan")


def summarise(results: list[dict], names: list[str]) -> dict:
    S = {}
    for n in names:
        s = {}
        sel = lambda st, site=None, sc=None: [r for r in results if r["job"]["set"] == st  # noqa: E731
                                              and (site is None or r["job"]["site"] == site)
                                              and (sc is None or r["job"]["scenario"] == sc)]
        cells = {}
        for r in sel("storm"):
            cells.setdefault(f"{r['job']['weather']}|{r['job']['site']}", []).append(
                r["res"][n]["alerts_telemetry"]["false_alarms_per_h"])
        s["storm_fa"] = {k: _mean(v) for k, v in cells.items()}
        s["objective"] = _mean(list(s["storm_fa"].values())) if cells else float("nan")
        for site in SITES:
            e1 = sel("E1", site)
            for mode, key in (("alerts_telemetry", "det"), ("alerts_telemetry_watch", "watch")):
                per_seed = defaultdict(lambda: [0, 0])
                for r in e1:
                    m = r["res"][n][mode]
                    if m["true_events"]:
                        per_seed[r["job"]["seed"]][0] += m["detected_events"]
                        per_seed[r["job"]["seed"]][1] += m["true_events"]
                s[f"{key}|{site}"] = _mean([a / b for a, b in per_seed.values()])
            walk = [r["res"][n]["alerts_telemetry"]["per_event"].get("intruder1", {}).get("latency_s")
                    for r in e1 if r["job"]["scenario"] == "intruder_walk_along_fence"]
            walk = [x for x in walk if x is not None]
            s[f"walk|{site}"] = statistics.median(walk) if walk else float("nan")
            s[f"veh|{site}"] = _mean([r["res"][n]["alerts_telemetry"]["false_alarms"]
                                      for r in e1 if r["job"]["scenario"] == "vehicle_at_gate"])
            s[f"guard|{site}"] = _mean([r["res"][n]["alerts_telemetry"]["detection_rate"] for r in sel("guard", site)])
            for sc, lab in ((STRESS[0], "node"), (STRESS[1], "mid")):
                st = [r["res"][n]["stress"] for r in sel("stress", site, sc)]
                s[f"lost_{lab}|{site}"] = _mean([x["lost"] for x in st])
                s[f"det_{lab}|{site}"] = _mean([x["detected"] for x in st])
        S[n] = s
    return S


# metric -> (direction, allowed slack vs v1 [measured]); "+" = higher is better
CONSTRAINTS = {"det": ("+", 0.02), "watch": ("+", 0.01), "walk": ("-", 1.5), "lost_node": ("-", 0.05),
               "lost_mid": ("-", 0.05), "veh": ("-", 0.0), "guard": ("+", 0.05)}
ASSUMED_SLACK = 0.02      # assumed classifier: no constraint metric worse than v2's by more than this


def check(S: dict, n: str, ref: str, slack: float | None = None) -> list[str]:
    bad = []
    for k, (direction, sl) in CONSTRAINTS.items():
        sl = sl if slack is None else slack
        for site in SITES:
            c, v = S[n].get(f"{k}|{site}"), S[ref].get(f"{k}|{site}")
            if c is None or v is None or np.isnan(v):
                continue
            if np.isnan(c) or (c < v - sl - 1e-9 if direction == "+" else c > v + sl + 1e-9):
                bad.append(f"{k} {site[:2]}")
    return bad


def table(S: dict, clf: str) -> str:
    keys = ["det", "watch", "walk", "veh", "guard", "det_node", "lost_node", "det_mid", "lost_mid"]
    hdr = ["candidate", "objective"] + [f"{w} {s[:2]}" for s in SITES for w in TUNE_WEATHER] + \
          [f"{k} dj/re" for k in keys] + ["violations"]
    out = ["| " + " | ".join(hdr) + " |", "|" + "---|" * len(hdr)]
    ref = "v1" if clf == "measured" else "v2"
    for n, s in S.items():
        row = [n, f"{s['objective']:.2f}"]
        row += [f"{s['storm_fa'].get(f'{w}|{site}', float('nan')):.1f}" for site in SITES for w in TUNE_WEATHER]
        for k in keys:
            dg = 1 if k == "walk" else 2
            row.append(f"{s.get(f'{k}|dj_hostel', float('nan')):.{dg}f} / {s.get(f'{k}|rect_100x60', float('nan')):.{dg}f}")
        viol = check(S, n, ref, None if clf == "measured" else ASSUMED_SLACK) if n != ref else []
        row.append(",".join(viol) or "ok")
        out.append("| " + " | ".join(row) + " |")
    return "\n".join(out)


RES = ROOT / "res"     # per (classifier, candidate, set, site) replay results, reused across calls


def chunk_path(clf: str, name: str, st: str, site: str) -> Path:
    return RES / clf / f"{name}__{st}__{site}.json.gz"


def load_chunk(clf, name, st, site, ov) -> list | None:
    p = chunk_path(clf, name, st, site)
    if not p.exists():
        return None
    with gzip.open(p, "rt", encoding="utf-8") as f:
        d = json.load(f)
    if d["overrides"] != json.loads(json.dumps(ov or {})):
        raise SystemExit(f"{p.name}: stored with other overrides; rename the candidate")
    return d["runs"]


def save_chunk(clf, name, st, site, ov, runs):
    p = chunk_path(clf, name, st, site)
    p.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(p, "wt", encoding="utf-8") as f:
        json.dump({"overrides": ov or {}, "runs": runs}, f)


def candidates_from(path: str | None, names: str | None) -> dict:
    cands = {"v1": {}, "v2": V2}
    if path:
        cands.update({k: v for k, v in (load_yaml(path) or {}).items() if not k.startswith("_")})
    if names:
        keep = {x.strip() for x in names.split(",")}
        cands = {k: v for k, v in cands.items() if k in keep}
    return cands


def collect(clf: str, cands: dict, sets, sites) -> list[dict]:
    """Per-run results for every candidate (from stored chunks); missing chunks -> SystemExit."""
    by_run: dict[tuple, dict] = {}
    for name, ov in cands.items():
        for st in sets:
            for site in sites:
                runs = load_chunk(clf, name, st, site, ov)
                if runs is None:
                    raise SystemExit(f"missing results: eval --clf {clf} --sets {st} --sites {site} (candidate {name})")
                for r in runs:
                    key = tuple(r["job"][k] for k in ("set", "weather", "site", "scenario", "seed"))
                    by_run.setdefault(key, {"job": r["job"], "res": {}})["res"][name] = r["res"][name]
    return list(by_run.values())


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["build", "eval", "table"])
    ap.add_argument("candidates", nargs="?")
    ap.add_argument("--clf", choices=["measured", "assumed"], required=True)
    ap.add_argument("--sets", default=",".join(SETS))
    ap.add_argument("--sites", default=",".join(SITES))
    ap.add_argument("--names", help="only these candidates (comma-separated; v1, v2 included only if named)")
    ap.add_argument("--workers", type=int, default=7)
    a = ap.parse_args(argv)
    CACHE.mkdir(parents=True, exist_ok=True)
    sets = tuple(x for x in a.sets.split(",") if x)
    sites = tuple(x for x in a.sites.split(",") if x)
    t0 = time.monotonic()
    jobs = tuning_jobs(a.clf, sets, sites)
    if a.cmd == "build":
        todo = [j for j in jobs if not cache_path(j).exists()]
        todo.sort(key=lambda j: -int("30min" in j["scenario"] or "stationary" in j["scenario"]))
        with mp.Pool(a.workers) as pool:
            errs = [e for e in pool.imap_unordered(simulate, todo, chunksize=2) if e]
        print(f"cached {len(todo)} runs ({len(jobs) - len(todo)} already cached) in {time.monotonic() - t0:.0f} s, "
              f"{len(errs)} errors")
        for e in errs:
            print("ERROR", e, file=sys.stderr)
        return
    cands = candidates_from(a.candidates, a.names)
    if a.cmd == "eval":       # replay only the (candidate, set, site) chunks not stored yet
        missing = [j for j in jobs if not cache_path(j).exists()]
        if missing:
            raise SystemExit(f"{len(missing)} runs not cached: run build --clf {a.clf} --sets {a.sets} first")
        todo = {}
        for name, ov in cands.items():
            for st in sets:
                for site in sites:
                    if load_chunk(a.clf, name, st, site, ov) is None:
                        todo[name] = ov
        if todo:
            args = sorted(((str(cache_path(j)), todo) for j in jobs), key=lambda x: -int("storm_" in x[0]))
            with mp.Pool(a.workers) as pool:
                results = list(pool.imap_unordered(correlate, args, chunksize=1))
            for name, ov in todo.items():
                for st in sets:
                    for site in sites:
                        runs = [{"job": r["job"], "res": {name: r["res"][name]}} for r in results
                                if r["job"]["set"] == st and r["job"]["site"] == site]
                        if load_chunk(a.clf, name, st, site, ov) is None:
                            save_chunk(a.clf, name, st, site, ov, runs)
        print(f"replayed {len(jobs)} runs x {len(todo)} candidates ({', '.join(todo) or 'none'}) in "
              f"{time.monotonic() - t0:.0f} s")
        return
    # table: every set and site must be stored for every candidate (v1/v2 added as references)
    cands = {"v1": {}, "v2": V2, **cands}
    S = summarise(collect(a.clf, cands, sets, sites), list(cands))
    print(table(S, a.clf))
    stem = Path(a.candidates).stem if a.candidates else "base"
    out = ROOT / f"summary_{a.clf}_{stem}.json"
    out.write_text(json.dumps(S, indent=1), encoding="utf-8")
    print(f"-> {out}")


if __name__ == "__main__":
    mp.freeze_support()
    main()
