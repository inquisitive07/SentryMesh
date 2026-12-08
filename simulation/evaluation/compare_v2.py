"""Correlator config v1 vs v2 (Phase 4b), side by side, from the finished evaluation runs:
evaluation/results/ (v1, frozen_config.yaml) and evaluation/results_v2/ (v2, frozen_config_v2.yaml).

Appended to summary.md and key_results.md by evaluation.report whenever both have results (same seeds); or
    python -m evaluation.compare_v2      -> prints the section (and writes evaluation/results_v2/v1_vs_v2.md)
Every number comes from the runs' result.json files (same aggregation as the report: per seed, then mean ± 95% CI).
The simulation is the same for v1 and v2 (only the correlator differs): the raw-alert rows check that.
"""
from __future__ import annotations

import csv
import gzip
import json
import statistics
from pathlib import Path

import numpy as np

from .runner import EVAL_DIR, FROZEN_BY_VERSION, file_sha, load_yaml, EXPERIMENTS
from .metrics import arc_dist
from .stats import fmt_ci, mean_ci

ROOTS = {"v1": EVAL_DIR / "results", "v2": EVAL_DIR / "results_v2"}
SITES = ("dj_hostel", "rect_100x60")
T, TW, AO, RAW = "alerts_telemetry", "alerts_telemetry_watch", "alerts_only", "raw"
INTRUSION_E1 = ["intruder_walk_along_fence", "intruder_climb_at_one_point", "vehicle_at_gate", "digging_near_post",
                "storm_with_intruder", "cctv_down_then_intruder", "node_failure_during_intrusion"]


STRESS = {"storm_stationary_cutter_node": "at a node", "storm_stationary_cutter_midway": "midway between nodes"}
HOLD_AFTER_S = 60.0   # confirmation "held" is checked from event start + this to the event end
HOLD_MIN = 0.9        # ... "lost" if a matching confirmed incident covers less than this share of that window


def _gz(p: Path) -> list[dict]:
    with gzip.open(p, "rt", newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def confirmed_coverage(inc_rows: list[dict], s_ev: float, t0: float, t1: float, length: float, tol: float,
                       dt: float = 0.5) -> float:
    """Share of [t0, t1] during which some incident is CONFIRMED at a position within tol of s_ev. An incident's
    state (confirmed, position) holds from each of its rows to its next row; it ends at its closed row."""
    grid = np.arange(t0, t1 + 1e-9, dt)
    if len(grid) == 0:
        return float("nan")
    cov = np.zeros(len(grid), bool)
    by: dict[str, list[dict]] = {}
    for r in inc_rows:
        by.setdefault(r["incident_id"], []).append(r)
    for rows in by.values():
        rows.sort(key=lambda r: float(r["t"]))
        for a, b in zip(rows, rows[1:] + [None]):
            if a["status"] == "closed" or str(a["confirmed"]) != "1":
                continue
            if arc_dist(float(a["position_m"]), s_ev, length) > tol:
                continue
            end = float(b["t"]) if b is not None else np.inf
            cov |= (grid >= float(a["t"]) - 1e-9) & (grid < end - 1e-9)
    return float(cov.mean())


def stress_run(d: Path, mode: str = T) -> dict:
    """One stress run folder -> detected (confirmed), delay, confirmed coverage after HOLD_AFTER_S, lost."""
    meta = json.loads((d / "meta.json").read_text(encoding="utf-8"))
    res = json.loads((d / "result.json").read_text(encoding="utf-8"))
    ev = [r for r in _gz(d / "events.csv.gz") if r["event_id"] == "cutter"]
    t0, t1, s_ev = min(float(r["t"]) for r in ev), max(float(r["t"]) for r in ev), float(ev[0]["fence_s"])
    inc = _gz(d / ("incidents.csv.gz" if mode == T else "incidents_alerts_only.csv.gz"))
    lat = res["modes"][mode]["per_event"]["cutter"]["latency_s"]
    cov = confirmed_coverage(inc, s_ev, t0 + HOLD_AFTER_S, t1, meta["layout"]["length"], meta["tolerance_m"])
    return {"detected": int(lat is not None), "latency_s": lat, "coverage": cov, "lost": int(cov < HOLD_MIN)}


def stress_table(seeds) -> list[str]:
    """Markdown rows: stationary cutter in a storm (E2 uniform / E2N non-uniform), v1 vs v2, per site."""
    acc = {}
    for v, root in ROOTS.items():
        sha = file_sha(FROZEN_BY_VERSION[v])
        for exp in ("E2", "E2N"):
            for site in SITES:
                for sc in STRESS:
                    vals = []
                    for p in sorted((root / exp / "runs" / site / "base" / sc).glob("s*/result.json")):
                        r = json.loads(p.read_text(encoding="utf-8"))
                        if r["seed"] in seeds and r["config_sha"].split("+")[0] == sha:
                            vals.append(stress_run(p.parent))
                    acc[(v, exp, site, sc)] = vals
    if not any(acc.values()):
        return []
    out = ["", "**Stress: a stationary cutter (climbing_cutting) for 3 min from minute 10 of a 30-min storm** "
           f"(alerts + telemetry; n/a = not run). Held = a confirmed incident within the match tolerance during >= "
           f"{HOLD_MIN:.0%} of [start + {HOLD_AFTER_S:.0f} s, end]; lost = not held.", "",
           "| Weather / cutter position / metric | DJ v1 | DJ v2 | rect v1 | rect v2 |", "|---|---|---|---|---|"]
    for exp, wlab in (("E2", "uniform (E2)"), ("E2N", "non-uniform (E2N)")):
        for sc, plab in STRESS.items():
            for key, lab, d in (("detected", "confirmed detection", 2), ("latency_s", "confirmation delay (s)", 1),
                                ("coverage", f"confirmed share of [{HOLD_AFTER_S:.0f} s, end]", 2),
                                ("lost", f"runs with confirmation lost after {HOLD_AFTER_S:.0f} s", 2)):
                cells = []
                for site in SITES:
                    for v in ("v1", "v2"):
                        vals = acc[(v, exp, site, sc)]
                        cells.append(fmt_ci(*mean_ci([x[key] for x in vals]), digits=d) if vals else "n/a")
                out.append(f"| {wlab}, {plab}: {lab} | " + " | ".join(cells) + " |")
    return out


def _load(seeds):
    from .report import load_event_rows, load_rows
    data = {}
    for v, root in ROOTS.items():
        sha = file_sha(FROZEN_BY_VERSION[v])
        rows = {e: load_rows(root, e, set(seeds), sha) for e in ("E1", "E2", "E2N", "E3R", "E5", "E6")}
        ev = {e: load_event_rows(root, e, set(seeds), sha) for e in ("E1",)}
        data[v] = (rows, ev, sha)
    return data


def build_comparison(seeds) -> str:
    from .report import aggregate, aggregate_events
    data = _load(seeds)
    if not any(data["v2"][0].values()) or not any(data["v1"][0].values()):
        return ""
    body = []

    def row(label, fn, digits=2):
        cells = []
        for site in SITES:
            for v in ("v1", "v2"):
                try:
                    cells.append(fn(v, site, digits))
                except (KeyError, IndexError, ValueError):
                    cells.append("-")
        body.append(f"| {label} | " + " | ".join(cells) + " |")

    def agg_cell(exp, keys, key_fn, metric):
        def f(v, site, d):
            rows = data[v][0][exp]
            if not rows:
                return "n/a"
            return fmt_ci(*aggregate(rows, keys)[key_fn(site)][metric], digits=d)
        return f

    def pooled(exp, scenarios, mode, metric, value=None):
        def f(v, site, d):
            rows = [r for r in data[v][0][exp] if r["scenario"] in scenarios and (value is None or r["value"] == value)]
            if not rows:
                return "n/a"
            return fmt_ci(*aggregate(rows, ("site", "mode"))[(site, mode)][metric], digits=d)
        return f

    def walk(stat):
        def f(v, site, d):
            ev = [r for r in data[v][1]["E1"] if r["site"] == site and r["scenario"] == "intruder_walk_along_fence"
                  and r["event"] == "intruder1" and r["mode"] == T]
            if not ev:
                return "n/a"
            if stat == "mean":
                return fmt_ci(*aggregate_events(ev, ("site",))[(site,)]["latency_s"], digits=d)
            lat = [r["latency_s"] for r in ev if r["latency_s"] is not None]
            return f"{statistics.median(lat):.{d}f} ({len(ev) - len(lat)} missed)"
        return f

    sc_k = ("site", "scenario", "mode")
    head = ["| Metric (alerts + telemetry unless stated) | DJ v1 | DJ v2 | rect v1 | rect v2 |", "|---|---|---|---|---|"]
    body.append("| **Weather false alarms/h, uniform weather (E2)** | | | | |")
    for sc, lab in (("storm_30min", "storm (wind + rain)"), ("wind_only_30min", "wind only"),
                    ("rain_only_30min", "rain only"), ("quiet_30min", "quiet")):
        row(f"E2 {lab}", agg_cell("E2", sc_k, lambda s, sc=sc: (s, sc, T), "false_alarms_per_h"), 1)
    row("E2 storm, alerts-only correlation", agg_cell("E2", sc_k, lambda s: (s, "storm_30min", AO), "false_alarms_per_h"), 1)
    row("E6 storm, wrong guesses as confident as right (x1.0)",
        agg_cell("E6", ("site", "value", "mode"), lambda s: (s, 1.0, T), "false_alarms_per_h"), 1)
    body.append("| **Weather false alarms/h, non-uniform weather (E2N)** | | | | |")
    for sc, lab in (("storm_30min", "storm (wind + rain)"), ("wind_only_30min", "wind only"),
                    ("rain_only_30min", "rain only"), ("quiet_30min", "quiet")):
        row(f"E2N {lab}", agg_cell("E2N", sc_k, lambda s, sc=sc: (s, sc, T), "false_alarms_per_h"), 1)
    row("E2N storm, alerts-only correlation", agg_cell("E2N", sc_k, lambda s: (s, "storm_30min", AO), "false_alarms_per_h"), 1)
    row("E2N storm, raw node alerts (same sim)", agg_cell("E2N", sc_k, lambda s: (s, "storm_30min", RAW), "false_alarms_per_h"), 1)
    body.append("| **Intrusions (E1, uniform weather)** | | | | |")
    row("detection, confirmed (7 intrusion scenarios)", pooled("E1", INTRUSION_E1, T, "detection_rate"))
    row("detection, WATCH or confirmed", pooled("E1", INTRUSION_E1, TW, "detection_rate"))
    row("walker confirmation delay, mean (s)", walk("mean"), 1)
    row("walker confirmation delay, median over seeds (s)", walk("median"), 1)
    row("vehicle_at_gate false confirmed incidents/run",
        agg_cell("E1", sc_k, lambda s: (s, "vehicle_at_gate", T), "false_alarms"))
    row("storm_with_intruder detection", agg_cell("E1", sc_k, lambda s: (s, "storm_with_intruder", T), "detection_rate"))
    row("storm_with_intruder false incidents/run", agg_cell("E1", sc_k, lambda s: (s, "storm_with_intruder", T), "false_alarms"))
    row("localisation error (m)", pooled("E1", INTRUSION_E1, T, "loc_error_mean_m"), 1)
    row("raw alerts per run (identical simulation check)", pooled("E1", INTRUSION_E1, RAW, "alarms"), 1)
    body.append("| **Failed nodes (E5, walk + climb): detection** | | | | |")
    for k in (0, 1, 2, 3):
        row(f"{k} failed node{'s' if k != 1 else ''}", pooled("E5", ["intruder_walk_along_fence",
            "intruder_climb_at_one_point"], T, "detection_rate", value=k))
    body.append("| **Node spacing, random placement (E3R): detection** | | | | |")
    for k in (6, 8, 10, 12, 16):
        row(f"{k} nodes", pooled("E3R", ["intruder_walk_along_fence", "intruder_climb_at_one_point", "vehicle_at_gate",
                                         "digging_near_post"], T, "detection_rate", value=k))

    def prov(v):
        rows = [r for rs in data[v][0].values() for r in rs]
        sim = ", ".join(sorted({r["git_commit"] for r in rows})) or "-"
        sc = ", ".join(sorted({r["scoring_commit"] for r in rows})) or "-"
        return f"{v}: config {data[v][2]}, simulated at git {sim}, scored at git {sc}"

    return "\n".join([
        "## Correlator config v1 vs v2 (Phase 4b)", "",
        f"_Provenance: {prov('v1')}; {prov('v2')}. Seeds {seeds[0]}-{seeds[-1]}; mean ± 95% CI over seeds._", "",
        "v2 = v1 + two weather-rejection changes, tuned on seeds 1-20 only with tuning weather settings different "
        "from E2N's: (A) the local-peak exception compares each node's rise over its own 60 s median level (not its "
        "absolute level); (B) in weather, an incident confirms only on evidence of its fused class, which must hold "
        ">= 70% of the class score. The simulation is the same in both (raw-alert rows); only the correlator changes.",
        "", *head, *body, *stress_table(seeds), ""])


def main():
    exp_cfg = load_yaml(EXPERIMENTS)
    lo, hi = exp_cfg["seeds"]["evaluation"]
    md = build_comparison(list(range(lo, hi + 1)))
    if not md:
        raise SystemExit("need finished runs in both evaluation/results and evaluation/results_v2")
    (ROOTS["v2"] / "v1_vs_v2.md").write_text(md, encoding="utf-8")
    print(md)


if __name__ == "__main__":
    main()
