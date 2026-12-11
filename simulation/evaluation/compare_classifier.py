"""Phase 5c: assumed 0.80 confusion matrix vs the device mic model's MEASURED matrix, correlator v1 vs v2,
on the new seeds 151-200 (E1, E2N incl. stress, E5). Every number is read from the runs' result.json / logs.

    python -m evaluation.compare_classifier        -> prints the table, writes evaluation/classifier_compare.md
    python -m evaluation.compare_classifier --v3   -> Phase 4c: v1 | v2 | v3 x assumed | measured on seeds 201-250,
                                                      writes evaluation/v3_compare.md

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


def load_all(seeds: list[int], cols=COLS, seed_set: str = "new") -> dict:
    data = {}
    for clf, v in cols:
        root, sha, s = out_root(seed_set, False, v, clf), file_sha(FROZEN_BY_VERSION[v]), set(seeds)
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


def build(seeds: list[int], cols=COLS, seed_set: str = "new") -> str:
    data = load_all(seeds, cols, seed_set)
    body = []
    blank = "|" + " |" * len(cols)

    def row(label, fn, d=2):
        body.append(f"| {label} | " + " | ".join(_cell(lambda s, D=data[k]: fn(D, s), d) for k in cols) + " |")

    def pooled(D, exp, scenarios=None, keys=("site", "mode")):
        rs = [r for r in D["rows"][exp] if scenarios is None or r["scenario"] in scenarios]
        return aggregate(rs, keys)

    def e1(mode, metric):
        return lambda D, s: pooled(D, "E1", INTRUSION_E1)[(s, mode)][metric]

    body += ["| **E1: 7 intrusion scenarios (pooled)** " + blank]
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

    body += ["| **E2N: non-uniform weather, no intruder** " + blank]
    for mode, lab in ((RAW, "raw"), (AO, "alerts only"), (T, "alerts+tel.")):
        row(f"storm 30 min: false alarms/h, {lab}",
            lambda D, s, m=mode: pooled(D, "E2N", ["storm_30min"])[(s, m)]["false_alarms_per_h"], 1)
    row("all 4 conditions pooled: false alarms/h, alerts+tel.",
        lambda D, s: pooled(D, "E2N", ["quiet_30min", "storm_30min", "wind_only_30min", "rain_only_30min"])[
            (s, T)]["false_alarms_per_h"], 1)

    body += ["| **E2N stress: stationary cutter 3 min in a storm (alerts+tel.)** " + blank]
    for sc, plab in STRESS.items():
        for key, lab in (("detected", "confirmed detection"), ("lost", f"confirmation lost after {HOLD_AFTER_S:.0f} s")):
            row(f"cutter {plab}: {lab}", lambda D, s, sc=sc, key=key: mean_ci([x[key] for x in D["stress"][(s, sc)]]))

    body += ["| **E5: failed nodes (walk + climb scenarios)** " + blank]
    for k, mode, lab in ((0, T, "0 failed, confirmed"), (3, T, "3 failed, confirmed"), (3, RAW, "3 failed, raw")):
        row(f"detection, {lab}",
            lambda D, s, k=k, mode=mode: aggregate(D["rows"]["E5"], ("site", "value", "mode"))[(s, k, mode)][
                "detection_rate"])

    if cols != COLS:
        head = [f"## Phase 4c: correlator v1 | v2 | v3, assumed 0.80 and MEASURED node classifier (seeds "
                f"{seeds[0]}-{seeds[-1]})", "",
                "Auto-generated by `python -m evaluation.compare_classifier --v3` from `results[_v2|_v3]_v3eval"
                "[_measured]/`. Cells: DJ Hostel [rectangle], mean ± 95% CI over seeds; n/a = not run. v3 was tuned "
                "on seeds 1-20 only (`evaluation/tuning_v3.md`) and frozen before these runs; seeds 201-250 are its "
                "single final evaluation. Only the correlator config differs between v1, v2, v3; only the confusion "
                "matrix between assumed and measured.", "",
                "| Metric | " + " | ".join(f"{v}, {'assumed 0.80' if c == 'assumed' else 'measured'}" for c, v in cols)
                + " |", "|---|" + "---|" * len(cols)]
        return "\n".join(head + body) + "\n"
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


V3_COLS = [(c, v) for c in ("assumed", "measured") for v in ("v1", "v2", "v3")]
V3_OUT = EVAL_DIR / "v3_compare.md"


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--v3", action="store_true", help="Phase 4c table (seeds 201-250, v1/v2/v3)")
    a = ap.parse_args(argv)
    exp_cfg = load_yaml(EXPERIMENTS)
    if a.v3:
        md, out = build(seeds_for(exp_cfg, "v3eval", False), V3_COLS, "v3eval"), V3_OUT
    else:
        md, out = build(seeds_for(exp_cfg, "new", False)), OUT
    out.write_text(md, encoding="utf-8")
    print(md)
    print(f"Wrote {out}")


if __name__ == "__main__":
    main()
