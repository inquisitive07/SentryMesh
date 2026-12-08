"""Phase 4b diagnosis (TUNING seeds 1-20 only): why does v2 miss a stationary cutter midway between nodes on the
40 m rectangle? Replays storm_stationary_cutter_midway with v1, A only, B only, A+B (= v2) and records per tick:
the two nodes next to the cutter (level, own baseline, rise, local peak?), the weather flag, and the class-score
share of the nearest incident's fused class. No config is changed; v2 stays frozen.

    python -m evaluation.diag_v2_cutter --weather uniform   (then --weather T1; each < 2 min)
      -> results_tuning_v2/diag_<site>_<weather>.json; evaluation/diag_v2_cutter.md covers what exists
Simulations are cached with evaluation/tune_v2's cache (results_tuning_v2/cache, gitignored).
"""
from __future__ import annotations

import argparse
import copy
import gzip
import json
import multiprocessing as mp
import pickle
import time
from collections import defaultdict
from datetime import timedelta

import numpy as np

from correlator.engine import Correlator
from correlator.nodes import NodeMap
from sim.engine import deep_merge

from .runner import EVAL_DIR, EXPERIMENTS, START, load_yaml
from .tune_v2 import CACHE, SEEDS, cache_path, simulate

SCENARIO = "storm_stationary_cutter_midway"
WEATHERS = ("uniform", "T1")          # tuning weather only (never E2N's constants)
CONFIGS = {"v1": {}, "A only": {"baseline_window_s": 60.0}, "B only": {"consistency_share": 0.7},
           "A+B (v2)": {"baseline_window_s": 60.0, "consistency_share": 0.7}}
T0, T1_, END = 600.0, 780.0, 800.0    # cutter active 600-780 s; replay stops at 800 s (the correlator is causal)
OUT = EVAL_DIR / "diag_v2_cutter.md"
OUT_JSON = EVAL_DIR / "diag_v2_cutter.json"   # means per weather/config (committed; read by compare_v2)


def jobs(site: str, weathers=WEATHERS) -> list[dict]:
    spec = load_yaml(EXPERIMENTS)["sites"][site] or {}
    return [{"set": "diag", "weather": w, "scenario": SCENARIO, "site": site, "spec": spec, "seed": s}
            for w in weathers for s in SEEDS]


def _share(cor: Correlator, inc) -> float | None:
    """Fused-class share of the class score (as Correlator._consistent) over the track's non-suppressed votes."""
    score = defaultdict(float)
    for e in cor._track_evidence(inc):
        if e.votes and not e.suppressed:
            score[e.cls] += e.conf * (1.0 if e.kind == "alert" else cor.tel_vote_w)
    return max(score.values()) / sum(score.values()) if score else None


def replay(args) -> dict:
    path, site = args
    with gzip.open(path, "rb") as f:
        d = pickle.load(f)
    ev = [r for r in d["events"] if r["event_id"] == "cutter"]
    s_cut = float(ev[0]["fence_s"])
    out = {"weather": d["job"]["weather"], "seed": d["job"]["seed"], "res": {}}
    for name, ov in CONFIGS.items():
        cfg = copy.deepcopy(d["cfg"])
        cfg["correlator"]["weather"] = deep_merge(cfg["correlator"]["weather"], {"baseline_window_s": None,
                                                                                  "consistency_share": None, **ov})
        cfg["correlator"]["use_telemetry"] = True
        nodes = NodeMap.from_config(cfg)
        cor = Correlator(cfg, nodes, lambda t: (START + timedelta(seconds=t)).isoformat(), 0.5)
        adj = sorted(nodes.nodes, key=lambda n: nodes.arc_dist(nodes.s_of(n), s_cut))[:2]
        tol = d["tol"]
        rec = defaultdict(list)
        msgs, i, k = d["msgs"], 0, 0
        while True:
            t = round(k * 0.5, 6)
            if t > END:
                break
            while i < len(msgs) and msgs[i][0] <= t + 1e-9:
                cor.on_message(*msgs[i])
                i += 1
            cor.advance(t)
            k += 1
            if T0 <= t <= T1_:
                w = cor.weather
                lv, pk = w.current_levels(t), w.peak_levels(t)
                rec["t"].append(t)
                rec["env"].append(w.active)
                rec["level"].append(np.mean([lv.get(n, np.nan) for n in adj]))
                rec["rise"].append(np.mean([pk.get(n, np.nan) for n in adj]))
                rec["peak"].append(any(w.is_local_peak(n, t) for n in adj if n in lv))
                near = [c for c in cor.incidents if not c.closed and nodes.arc_dist(c.position, s_cut) <= tol]
                sts = [(cor.state(c)["confirmed"], _share(cor, c)) for c in near]
                rec["confirmed"].append(any(c for c, _ in sts))
                shares = [s for _, s in sts if s is not None]
                rec["share"].append(max(shares) if shares else np.nan)
        evs = [e for c in cor.incidents for e in c.evidence if e.node_id in adj and T0 <= e.t <= T1_]
        r = {k: np.asarray(v, float) for k, v in rec.items()}
        late = r["t"] >= T0 + 60
        early = r["t"] < T0 + 30
        out["res"][name] = {
            "detected": float(r["confirmed"].any()), "held_after_60": float(r["confirmed"][late].mean()),
            "env": float(r["env"].mean()), "peak_early": float(r["peak"][early].mean()),
            "peak_late": float(r["peak"][late].mean()), "level": float(np.nanmean(r["level"])),
            "rise_early": float(np.nanmean(r["rise"][early])), "rise_late": float(np.nanmean(r["rise"][late])),
            "share": float(np.nanmean(r["share"])) if np.isfinite(r["share"]).any() else float("nan"),
            "share_below": float(np.nanmean(r["share"] < 0.7)) if np.isfinite(r["share"]).any() else float("nan"),
            "votes": float(len([e for e in evs if e.votes])),
            "suppressed": float(np.mean([e.suppressed for e in evs if e.votes])) if any(e.votes for e in evs)
            else float("nan"),
            "cut_votes_share": float(np.mean([e.cls == "climbing_cutting" for e in evs if e.votes]))
            if any(e.votes for e in evs) else float("nan"),
        }
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--workers", type=int, default=7)
    ap.add_argument("--site", default="rect_100x60")
    ap.add_argument("--weather", choices=WEATHERS, help="replay this weather (without: rebuild the report only)")
    a = ap.parse_args(argv)
    CACHE.mkdir(parents=True, exist_ok=True)
    t0 = time.monotonic()
    if a.weather:
        run_weather(a.site, a.weather, a.workers)
    report(a.site)
    print(f"{time.monotonic() - t0:.0f} s -> {OUT}")


def _json(site, w):
    return CACHE.parent / f"diag_{site}_{w}.json"


def run_weather(site: str, w: str, workers: int):
    js = jobs(site, (w,))
    todo = [j for j in js if not cache_path(j).exists()]
    with mp.Pool(workers) as pool:
        errs = [e for e in pool.map(simulate, todo) if e]
        if errs:
            raise SystemExit("\n".join(errs))
        res = pool.map(replay, [(str(cache_path(j)), site) for j in js])
    _json(site, w).write_text(json.dumps(res), encoding="utf-8")


def report(site: str):
    res = [r for w in WEATHERS if _json(site, w).exists()
           for r in json.loads(_json(site, w).read_text(encoding="utf-8"))]
    cols = [("detected", "confirmed at all", 2), ("held_after_60", "confirmed share of [60 s, end]", 2),
            ("env", "weather flag on", 2), ("level", "adjacent-node level (dB over floor)", 1),
            ("rise_early", "rise used by peak test, first 30 s", 1), ("rise_late", "rise used by peak test, after 60 s", 1),
            ("peak_early", "adjacent node is a local peak, first 30 s", 2),
            ("peak_late", "adjacent node is a local peak, after 60 s", 2),
            ("suppressed", "adjacent-node class votes suppressed", 2), ("votes", "adjacent-node class votes / run", 0),
            ("cut_votes_share", "of those votes, climbing_cutting", 2),
            ("share", "fused-class share of nearest incident (mean)", 2),
            ("share_below", "ticks with fused-class share < 0.7", 2)]
    lines = [f"# v2 diagnosis: stationary cutter midway between nodes ({site}, tuning seeds 1-20)", "",
             f"_Generated by `python -m evaluation.diag_v2_cutter --site {site} --weather <w>`; tuning seeds {SEEDS[0]}-{SEEDS[-1]} "
             "only, tuning weather (uniform, T1), never E2N's constants. Cutter 600-780 s; mean over seeds. "
             "\"Rise\" = level over the floor for v1/B only, level over the node's own 60 s median for A / A+B._", ""]
    means = {}
    for w in WEATHERS:
        rs = [r for r in res if r["weather"] == w]
        if not rs:
            continue
        means[w] = {n: {key: float(np.nanmean([r["res"][n][key] for r in rs])) for key, _, _ in cols} | {"runs": len(rs)}
                    for n in CONFIGS}
        lines += [f"## Weather: {w} ({len(rs)} runs)", "",
                  "| metric | " + " | ".join(CONFIGS) + " |", "|---|" + "---|" * len(CONFIGS)]
        for key, lab, dg in cols:
            vals = [np.nanmean([r["res"][n][key] for r in rs]) for n in CONFIGS]
            lines.append(f"| {lab} | " + " | ".join(f"{v:.{dg}f}" for v in vals) + " |")
        lines.append("")
    OUT.write_text("\n".join(lines), encoding="utf-8")
    OUT_JSON.write_text(json.dumps({"site": site, "seeds": [SEEDS[0], SEEDS[-1]], "means": means}, indent=1),
                        encoding="utf-8")
    print("\n".join(lines))


if __name__ == "__main__":
    mp.freeze_support()
    main()
