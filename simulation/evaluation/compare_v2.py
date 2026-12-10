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


def stress_runs(seeds) -> dict:
    """(version, exp, site, scenario) -> [stress_run(...)] for the finished stress runs."""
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
    return acc


def stress_table(acc: dict) -> list[str]:
    """Markdown rows: stationary cutter in a storm (E2 uniform / E2N non-uniform), v1 vs v2, per site."""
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


DIAG_JSON = EVAL_DIR / "diag_v2_cutter.json"   # evaluation/diag_v2_cutter.py (tuning seeds 1-20)


def _pct(x: float) -> str:
    return f"{x:.0%}"


def findings(seeds, data, acc) -> list[str]:
    """The v1 vs v2 write-up; every number is computed here from the runs (and the tuning-seed diagnosis file)."""
    from .report import aggregate
    D, R = "dj_hostel", "rect_100x60"

    def cell(v, exp, keys, key, metric):
        return aggregate(data[v][0][exp], keys)[key][metric][0]

    def fa(v, exp, site, sc):
        return cell(v, exp, ("site", "scenario", "mode"), (site, sc, T), "false_alarms_per_h")

    def pooled(v, exp, site, scen, metric, mode=T, value=None):
        rows = [r for r in data[v][0][exp] if r["scenario"] in scen and (value is None or r["value"] == value)]
        return aggregate(rows, ("site", "mode"))[(site, mode)][metric][0]

    def walk_med(v, site):
        lat = [r["latency_s"] for r in data[v][1]["E1"] if r["site"] == site and r["event"] == "intruder1"
               and r["scenario"] == "intruder_walk_along_fence" and r["mode"] == T and r["latency_s"] is not None]
        return statistics.median(lat)

    def st(v, exp, site, sc, key):
        vals = [x[key] for x in acc[(v, exp, site, sc)] if x[key] is not None]
        return float(np.mean(vals)) if vals else float("nan")

    mid, node = "storm_stationary_cutter_midway", "storm_stationary_cutter_node"
    sweeps = [("E5", ["intruder_walk_along_fence", "intruder_climb_at_one_point"], (0, 1, 2, 3)),
              ("E3R", ["intruder_walk_along_fence", "intruder_climb_at_one_point", "vehicle_at_gate",
                       "digging_near_post"], (6, 8, 10, 12, 16))]
    sweep_diff = max(abs(pooled("v1", e, s, sc, "detection_rate", value=k) - pooled("v2", e, s, sc, "detection_rate", value=k))
                     for e, sc, ks in sweeps for k in ks for s in (D, R))
    e1_diff = max(abs(pooled("v1", "E1", s, INTRUSION_E1, "detection_rate", m) -
                      pooled("v2", "E1", s, INTRUSION_E1, "detection_rate", m)) for s in (D, R) for m in (T, TW))
    ok_cells = [(e, s, sc) for e in ("E2", "E2N") for s, sc in ((D, mid), (D, node), (R, node))]
    ok_det = min(st("v2", *c, "detected") for c in ok_cells)
    ok_held = min(st("v2", *c, "coverage") for c in ok_cells)
    ok_delay = max(st("v2", *c, "latency_s") - st("v1", *c, "latency_s") for c in ok_cells)
    veh = [cell(v, "E1", ("site", "scenario", "mode"), (D, "vehicle_at_gate", T), "false_alarms") for v in ("v1", "v2")]
    out = ["**Findings (v1 vs v2).**", "",
           f"1. **Non-uniform weather false alarms mostly removed.** E2N storm: {fa('v1', 'E2N', D, 'storm_30min'):.1f} -> "
           f"{fa('v2', 'E2N', D, 'storm_30min'):.1f} false alarms/h on DJ Hostel, {fa('v1', 'E2N', R, 'storm_30min'):.1f} -> "
           f"{fa('v2', 'E2N', R, 'storm_30min'):.1f} on the rectangle (wind only {fa('v1', 'E2N', D, 'wind_only_30min'):.1f} -> "
           f"{fa('v2', 'E2N', D, 'wind_only_30min'):.1f}; rain only {fa('v1', 'E2N', D, 'rain_only_30min'):.1f} -> "
           f"{fa('v2', 'E2N', D, 'rain_only_30min'):.1f}, the smallest gain). Uniform weather (E2) stays at "
           f"{fa('v2', 'E2', D, 'storm_30min'):.1f}/h. v2 is now better than alerts-only correlation in non-uniform "
           f"weather ({fa('v2', 'E2N', D, 'storm_30min'):.1f} vs "
           f"{cell('v2', 'E2N', ('site', 'scenario', 'mode'), (D, 'storm_30min', AO), 'false_alarms_per_h'):.1f}/h).",
           f"2. **No cost in the standard intrusion tests.** E1 detection (confirmed and WATCH-or-confirmed) "
           f"{'is unchanged' if e1_diff < 0.005 else f'differs by at most {e1_diff:.2f}'}, median walker confirmation delay {walk_med('v1', D):.1f} -> {walk_med('v2', D):.1f} s "
           f"[{walk_med('v1', R):.1f} -> {walk_med('v2', R):.1f} s]; E5 (failed nodes) and E3R (spacing) detection differ "
           f"by at most {sweep_diff:.2f}. DJ vehicle_at_gate false confirmed incidents {veh[0]:.2f} -> {veh[1]:.2f}/run "
           "(slightly worse, within the CI). These tests have no long stationary intrusion in weather.",
           f"3. **Cost: a long stationary intrusion midway between nodes 40 m apart.** Stationary cutter (3 min) midway "
           f"between rectangle nodes: confirmed in {st('v1', 'E2', R, mid, 'detected'):.2f} -> "
           f"{st('v2', 'E2', R, mid, 'detected'):.2f} of runs (uniform weather) and {st('v1', 'E2N', R, mid, 'detected'):.2f} "
           f"-> {st('v2', 'E2N', R, mid, 'detected'):.2f} (non-uniform); confirmation lost after 60 s in "
           f"{st('v2', 'E2', R, mid, 'lost'):.2f} / {st('v2', 'E2N', R, mid, 'lost'):.2f} of v2 runs (v1 "
           f"{st('v1', 'E2', R, mid, 'lost'):.2f} / {st('v1', 'E2N', R, mid, 'lost'):.2f}: v1 is also weak there). At a node, "
           f"and midway on DJ Hostel (26 m spacing), v2 confirms in {_pct(ok_det)} of runs, holds confirmation "
           f"{_pct(ok_held)} of the time after 60 s (worst cell), and is at most {ok_delay:.1f} s slower to confirm "
           "than v1."]
    if DIAG_JSON.exists():
        dj = json.loads(DIAG_JSON.read_text(encoding="utf-8"))
        u, t1 = dj["means"].get("uniform"), dj["means"].get("T1")
        if u and t1:
            A, B, AB = "A only", "B only", "A+B (v2)"
            out.append(
                f"4. **Cause (diagnosis on tuning seeds {dj['seeds'][0]}-{dj['seeds'][1]}, rectangle midway cutter, "
                "`evaluation/diag_v2_cutter.md`).** Mechanism A's own baseline (60 s median) absorbs a stationary "
                f"intruder: the rise used by the local-peak test falls from {u['v1']['rise_late']:.1f} dB (v1, level over the "
                f"floor) to {u[A]['rise_early']:.1f} dB in the first 30 s and {u[A]['rise_late']:.1f} dB after 60 s; the "
                f"adjacent nodes stop being local peaks and {_pct(u[A]['suppressed'])} of their class votes are suppressed "
                f"(v1 {_pct(u['v1']['suppressed'])}). This causes most of the misses: uniform weather, confirmed in "
                f"{u['v1']['detected']:.2f} (v1) -> {u[A]['detected']:.2f} (A only), {u[B]['detected']:.2f} (B only), "
                f"{u[AB]['detected']:.2f} (A+B). B adds misses under non-uniform weather (tuning setting T1), where it is "
                "the larger single cause: confirmed in "
                f"{t1['v1']['detected']:.2f} -> {t1[A]['detected']:.2f} (A only), {t1[B]['detected']:.2f} (B only), "
                f"{t1[AB]['detected']:.2f} (A+B), as weather votes mixed into the incident push the fused class below 70% "
                f"in {_pct(t1[B]['share_below'])} of ticks.")
    out += [
        "5. **Trade-off and recommendation.** v2 removes most false alarms in non-uniform storms but usually loses a "
        "long stationary intrusion midway between widely spaced nodes; v1 keeps more of those (it still loses some) "
        f"but gives {fa('v1', 'E2N', D, 'storm_30min'):.1f}-{fa('v1', 'E2N', R, 'storm_30min'):.1f} false alarms/h in "
        "non-uniform storms. **v2 is recommended for ~26 m spacing (DJ Hostel: no detection loss in any test, stress "
        "included); it is not "
        "validated for 40 m spacing** (there, use v1 or a future v3).",
        "6. **Possible v3 (not implemented).** Freeze a node's baseline while it has non-noise class evidence or belongs "
        "to an open incident, or use a low percentile over a longer window. Any v3 must be tuned on seeds 1-20 "
        "including the stress scenarios, and evaluated on new seeds 151-200: seeds "
        f"{seeds[0]}-{seeds[-1]} have now been used to evaluate v1 and v2 (including the stress scenarios) and must not "
        "be used to choose or evaluate a v3.", ""]
    return out


def build_comparison(seeds, short: bool = False) -> str:
    """Full section (summary.md) or short=True: findings only (key_results.md)."""
    full, brief = build_comparison_pair(seeds)
    return brief if short else full


def build_comparison_pair(seeds) -> tuple[str, str]:
    """(full section, findings-only section) from one load of the results; ("", "") without results."""
    from .report import aggregate, aggregate_events
    data = _load(seeds)
    if not any(data["v2"][0].values()) or not any(data["v1"][0].values()):
        return "", ""
    acc = stress_runs(seeds)
    try:
        notes = findings(seeds, data, acc)
    except (KeyError, ValueError, statistics.StatisticsError):   # incomplete results: tables only
        notes = []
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

    intro = [
        "## Correlator config v1 vs v2 (Phase 4b)", "",
        f"_Provenance: {prov('v1')}; {prov('v2')}. Seeds {seeds[0]}-{seeds[-1]}; mean ± 95% CI over seeds._", "",
        "v2 = v1 + two weather-rejection changes, tuned on seeds 1-20 only with tuning weather settings different "
        "from E2N's: (A) the local-peak exception compares each node's rise over its own 60 s median level (not its "
        "absolute level); (B) in weather, an incident confirms only on evidence of its fused class, which must hold "
        ">= 70% of the class score. The simulation is the same in both (raw-alert rows); only the correlator changes.",
        ""]
    brief = "\n".join(intro + notes + ["Full v1 vs v2 tables: `summary.md` (end) and `results_v2/v1_vs_v2.md`.", ""])
    return "\n".join([*intro, *notes, *head, *body, *stress_table(acc), ""]), brief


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
