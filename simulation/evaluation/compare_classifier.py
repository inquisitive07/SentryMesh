"""Phase 5c: assumed 0.80 confusion matrix vs the device mic model's MEASURED matrix, correlator v1 vs v2,
on the new seeds 151-200 (E1, E2N incl. stress, E5). Every number is read from the runs' result.json / logs.

    python -m evaluation.compare_classifier   -> prints the table, writes evaluation/classifier_compare.md

Folders (python -m evaluation.run_all --seeds new [--config v2] [--classifier measured] --only E1,E2N,E5):
results_new/, results_v2_new/, results_new_measured/, results_v2_new_measured/.
Cells: DJ Hostel [rectangle], mean ± 95% CI over seeds (per seed first, as the main report); n/a = not run.
"""
from __future__ import annotations

import json
from pathlib import Path

from .compare_v2 import INTRUSION_E1, STRESS, HOLD_AFTER_S, stress_run
from .report import aggregate, aggregate_events, load_event_rows, load_rows
from .run_all import out_root, seeds_for
from .runner import EVAL_DIR, EXPERIMENTS, FROZEN_BY_VERSION, file_sha, load_yaml
from .stats import fmt_ci, mean_ci

OUT = EVAL_DIR / "classifier_compare.md"
COLS = [("assumed", "v1"), ("assumed", "v2"), ("measured", "v1"), ("measured", "v2")]
SITES = ("dj_hostel", "rect_100x60")
T, TW, AO, RAW = "alerts_telemetry", "alerts_telemetry_watch", "alerts_only", "raw"


def _stress(root: Path, seeds: set, sha: str) -> dict:
    acc = {}
    for site in SITES:
        for sc in STRESS:
            vals = []
            for p in sorted((root / "E2N" / "runs" / site / "base" / sc).glob("s*/result.json")):
                r = json.loads(p.read_text(encoding="utf-8"))
                if r["seed"] in seeds and r["config_sha"].split("+")[0] == sha:
                    vals.append(stress_run(p.parent))
            acc[(site, sc)] = vals
    return acc


def load_all(seeds: list[int]) -> dict:
    data = {}
    for clf, v in COLS:
        root, sha, s = out_root("new", False, v, clf), file_sha(FROZEN_BY_VERSION[v]), set(seeds)
        rows = {e: load_rows(root, e, s, sha) for e in ("E1", "E2N", "E5")}
        if clf == "measured":   # guard: only runs made with the measured matrix ("+cm<hash>" in config_sha)
            rows = {e: [r for r in rs if "+cm" in r["config_sha"]] for e, rs in rows.items()}
        data[(clf, v)] = {"rows": rows, "ev": load_event_rows(root, "E1", s, sha), "stress": _stress(root, s, sha)}
    return data


def _cell(get, d: int) -> str:
    out = []
    for site in SITES:
        try:
            a = get(site)
        except (KeyError, ValueError):
            a = None
        out.append("n/a" if a is None or a[2] == 0 else fmt_ci(*a, digits=d))
    return f"{out[0]} [{out[1]}]"


def build(seeds: list[int]) -> str:
    data = load_all(seeds)
    body = []

    def row(label, fn, d=2):
        body.append(f"| {label} | " + " | ".join(_cell(lambda s, D=data[k]: fn(D, s), d) for k in COLS) + " |")

    def pooled(D, exp, scenarios=None, keys=("site", "mode")):
        rs = [r for r in D["rows"][exp] if scenarios is None or r["scenario"] in scenarios]
        return aggregate(rs, keys)

    def e1(mode, metric):
        return lambda D, s: pooled(D, "E1", INTRUSION_E1)[(s, mode)][metric]

    body += ["| **E1: 7 intrusion scenarios (pooled)** | | | | |"]
    row("raw alerts per run", e1(RAW, "alarms"), 1)
    row("confirmed incidents per run (alerts+tel.)", e1(T, "alarms"), 1)
    row("detection, confirmed (alerts+tel.)", e1(T, "detection_rate"))
    row("detection, WATCH or confirmed", e1(TW, "detection_rate"))
    row("detection, raw alerts", e1(RAW, "detection_rate"))
    row("false confirmed incidents per run (alerts+tel.)", e1(T, "false_alarms"))
    row("false raw alerts per run", e1(RAW, "false_alarms"), 1)
    row("localisation error, confirmed (m)", e1(T, "loc_error_mean_m"), 1)

    def walk_lat(mode):
        return lambda D, s: aggregate_events(D["ev"], ("site", "scenario", "event", "mode"))[
            (s, "intruder_walk_along_fence", "intruder1", mode)]["latency_s"]
    row("walker: first confirmed alarm (s)", walk_lat(T), 1)

    def vehicle(D, s):
        return pooled(D, "E1", ["vehicle_at_gate"])[(s, T)]["false_alarms"]
    row("vehicle_at_gate: false confirmed incidents per run", vehicle)

    body += ["| **E2N: non-uniform weather, no intruder** | | | | |"]
    for mode, lab in ((RAW, "raw"), (AO, "alerts only"), (T, "alerts+tel.")):
        row(f"storm 30 min: false alarms/h, {lab}",
            lambda D, s, m=mode: pooled(D, "E2N", ["storm_30min"])[(s, m)]["false_alarms_per_h"], 1)
    row("all 4 conditions pooled: false alarms/h, alerts+tel.",
        lambda D, s: pooled(D, "E2N", ["quiet_30min", "storm_30min", "wind_only_30min", "rain_only_30min"])[
            (s, T)]["false_alarms_per_h"], 1)

    body += [f"| **E2N stress: stationary cutter 3 min in a storm (alerts+tel.)** | | | | |"]
    for sc, plab in STRESS.items():
        for key, lab in (("detected", "confirmed detection"), ("lost", f"confirmation lost after {HOLD_AFTER_S:.0f} s")):
            row(f"cutter {plab}: {lab}", lambda D, s, sc=sc, key=key: mean_ci([x[key] for x in D["stress"][(s, sc)]]))

    body += ["| **E5: failed nodes (walk + climb scenarios)** | | | | |"]
    for k, mode, lab in ((0, T, "0 failed, confirmed"), (3, T, "3 failed, confirmed"), (3, RAW, "3 failed, raw")):
        row(f"detection, {lab}",
            lambda D, s, k=k, mode=mode: aggregate(D["rows"]["E5"], ("site", "value", "mode"))[(s, k, mode)][
                "detection_rate"])

    head = ["## Phase 5c: assumed 0.80 vs MEASURED node classifier, correlator v1 vs v2 (seeds "
            f"{seeds[0]}-{seeds[-1]})", "",
            "Auto-generated by `python -m evaluation.compare_classifier` from the run folders "
            "`results_new`, `results_v2_new`, `results_new_measured`, `results_v2_new_measured`. "
            "Cells: DJ Hostel [rectangle], mean ± 95% CI over seeds; n/a = not run. Measured = device mic model, "
            "leave-one-round-out, 3-window smoothed (`evaluation/measured_confusion.yaml`); assumed = frozen 0.80 "
            "diagonal. Only the confusion matrix differs between assumed and measured; only the correlator config "
            "between v1 and v2. Seeds 151-200 were never used for tuning or earlier evaluation.", "",
            "| Metric | assumed 0.80, v1 | assumed 0.80, v2 | measured, v1 | measured, v2 |",
            "|---|---|---|---|---|"]
    return "\n".join(head + body) + "\n"


def main():
    exp_cfg = load_yaml(EXPERIMENTS)
    md = build(seeds_for(exp_cfg, "new", False))
    OUT.write_text(md, encoding="utf-8")
    print(md)
    print(f"Wrote {OUT}")


if __name__ == "__main__":
    main()
