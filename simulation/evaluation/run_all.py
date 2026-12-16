"""Batch evaluation: python -m evaluation.run_all [--quick] [--only E1,E3] [--seeds evaluation|tuning]
                                                 [--workers N] [--force] [--rescore] [--report-only]

Runs every experiment of evaluation/experiments.yaml headless (no MQTT, as fast as possible) in parallel over CPU
cores, skips runs that are already finished with the same frozen config (resumable: just run it again after an
interruption), then writes results.csv per experiment, summary.md and figures (evaluation.report).
Output: evaluation/results/ (evaluation seeds 101-150), results_quick/ (--quick), results_tuning/ (tuning seeds).
--config v2 (correlator config v2, frozen_config_v2.yaml): results_v2/, results_v2_quick/, results_v2_tuning/.
Phase 4c: --config v3, --seeds v3eval (201-250) -> results[_v2|_v3]_v3eval[_measured]/; compare_classifier --v3.
Phase 5c: --seeds new (151-200) -> results[_v2]_new/; --classifier measured -> ..._measured/ (device mic model's
measured confusion matrix, evaluation/measured_confusion.yaml); compare with python -m evaluation.compare_classifier.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import multiprocessing as mp
import os
import sys
import time
from pathlib import Path

from .runner import EVAL_DIR, EXPERIMENTS, FROZEN_BY_VERSION, file_sha, git_commit, job_dir, load_yaml, rescore_dir, run_job


def out_root(seed_set: str, quick: bool, version: str = "v1", classifier: str = "assumed") -> Path:
    v = "" if version == "v1" else f"_{version}"
    if seed_set == "tuning" and classifier == "assumed":
        return EVAL_DIR / ("results_tuning" if not v else f"results{v}_tuning")
    if seed_set == "evaluation" and classifier == "assumed":
        return EVAL_DIR / (f"results{v}_quick" if quick else f"results{v}")
    # Phase 5c: results{v}_new (seeds 151-200), + _measured (measured confusion matrix), + _quick
    name = f"results{v}" + ("" if seed_set == "evaluation" else f"_{seed_set}")
    name += "_measured" if classifier == "measured" else ""
    return EVAL_DIR / (name + ("_quick" if quick else ""))


def seeds_for(exp_cfg: dict, seed_set: str, quick: bool) -> list[int]:
    lo, hi = exp_cfg["seeds"][seed_set]
    seeds = list(range(int(lo), int(hi) + 1))
    return seeds[: int(exp_cfg["seeds"]["quick"])] if quick else seeds


SIM_OVERRIDE_KEYS = {"signal"}     # what an experiment may change on top of the frozen config (never the correlator)


def build_jobs(exp_cfg: dict, only: set[str] | None, seeds: list[int], root: Path, git: str, sha: str,
               frozen: Path | None = None, classifier: str = "assumed") -> list[dict]:
    jobs = []
    if classifier == "measured":     # the measured matrix is part of the config: its file hash goes in the sha
        from .measured_confusion import file_hash
        sha = f"{sha}+cm{file_hash()}"
    for exp, e in exp_cfg["experiments"].items():
        if only and exp not in only:
            continue
        sweep = e.get("sweep") or {"param": None, "values": [None]}
        if classifier == "measured" and sweep["param"] == "node_accuracy":
            raise ValueError(f"{exp}: the node_accuracy sweep replaces the confusion matrix; run it with "
                             "--classifier assumed")
        ov = e.get("sim_overrides") or {}
        bad = set(ov) - SIM_OVERRIDE_KEYS
        if bad:
            raise ValueError(f"{exp}: sim_overrides may only change {sorted(SIM_OVERRIDE_KEYS)}, not {sorted(bad)}")
        job_sha = sha + ("+" + hashlib.sha1(json.dumps(ov, sort_keys=True).encode()).hexdigest()[:8] if ov else "")
        for site, spec in exp_cfg["sites"].items():
            for value in sweep["values"]:
                for sc in e["scenarios"] + (e.get("stress_scenarios") or []):
                    for seed in seeds:
                        jobs.append({"exp": exp, "site": site, "site_spec": spec or {}, "param": sweep["param"],
                                     "value": value, "scenario": sc, "seed": seed, "out_root": str(root),
                                     "inline": exp_cfg.get("inline_scenarios") or {}, "match": exp_cfg["match"],
                                     "failure_window": exp_cfg["failure_window_s"], "git": git, "config_sha": job_sha,
                                     "sim_overrides": ov, "frozen": str(frozen) if frozen else None,
                                     "classifier": classifier})
    return jobs


def is_done(job: dict) -> bool:
    p = job_dir(Path(job["out_root"]), job) / "result.json"
    if not p.exists():
        return False
    try:
        return json.loads(p.read_text(encoding="utf-8")).get("config_sha") == job["config_sha"]
    except (OSError, ValueError):
        return False


def _work(job: dict) -> tuple[str, str | None]:
    try:
        run_job(job)
        return job["exp"], None
    except Exception as e:   # report and continue; the run stays unfinished and is retried next time
        return job["exp"], f"{job['exp']} {job['site']} {job['param']}={job['value']} {job['scenario']} " \
                           f"s{job['seed']}: {type(e).__name__}: {e}"


def _rescore(args: tuple[str, str, float]) -> str | None:
    try:
        rescore_dir(Path(args[0]), args[1], args[2])
        return None
    except Exception as e:
        return f"{args[0]}: {type(e).__name__}: {e}"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--quick", action="store_true", help="5 seeds per setting (fast check)")
    ap.add_argument("--seeds", choices=["evaluation", "tuning", "new", "v3eval"], default="evaluation",
                    help="seed set from experiments.yaml: evaluation 101-150, tuning 1-20, new 151-200 (Phase 5c), "
                         "v3eval 201-250 (Phase 4c)")
    ap.add_argument("--classifier", choices=["assumed", "measured"], default="assumed",
                    help="node confusion matrix: assumed = frozen config (0.80 diagonal); measured = device mic "
                    "model, evaluation/measured_confusion.yaml (Phase 5c)")
    ap.add_argument("--config", choices=sorted(FROZEN_BY_VERSION), default="v1",
                    help="correlator config version: v1 = frozen_config.yaml, v2 = frozen_config_v2.yaml")
    ap.add_argument("--only", help="comma-separated experiment ids, e.g. E1,E2")
    ap.add_argument("--workers", type=int, default=max(1, (os.cpu_count() or 2) - 1))
    ap.add_argument("--force", action="store_true", help="re-run finished runs too (e.g. after committing, so the "
                    "results record a clean git commit)")
    ap.add_argument("--rescore", action="store_true", help="re-score finished runs from their saved logs with the "
                    "current metrics (no re-simulation), then rebuild the report")
    ap.add_argument("--report-only", action="store_true", help="only rebuild results.csv, summary.md, figures")
    a = ap.parse_args(argv)

    exp_cfg = load_yaml(EXPERIMENTS)
    only = {x.strip() for x in a.only.split(",")} if a.only else None
    root = out_root(a.seeds, a.quick, a.config, a.classifier)
    root.mkdir(parents=True, exist_ok=True)
    frozen = FROZEN_BY_VERSION[a.config]
    git, sha = git_commit(), file_sha(frozen)
    seeds = seeds_for(exp_cfg, a.seeds, a.quick)

    if a.rescore:
        jobs = [j for j in build_jobs(exp_cfg, only, seeds, root, git, sha, frozen, a.classifier)
                if is_done(j)]
        t0 = time.monotonic()
        with mp.Pool(a.workers) as pool:
            errs = [e for e in pool.imap_unordered(_rescore, [(str(job_dir(root, j)), git, float(exp_cfg["match"]["carryover_s"])) for j in jobs], chunksize=8)
                    if e]
        print(f"Re-scored {len(jobs)} runs in {time.monotonic() - t0:.0f} s with scoring commit {git}, "
              f"{len(errs)} errors")
        for e in errs:
            print("ERROR", e, file=sys.stderr)
    elif not a.report_only:
        jobs = build_jobs(exp_cfg, only, seeds, root, git, sha, frozen, a.classifier)
        todo = [j for j in jobs if a.force or not is_done(j)]
        # long runs first so the pool does not end on one slow job
        todo.sort(key=lambda j: -int("30min" in j["scenario"]))
        print(f"{len(jobs)} runs ({len(jobs) - len(todo)} already done), {a.seeds} seeds {seeds[0]}-{seeds[-1]}, "
              f"{a.workers} workers, frozen config {sha}, git {git} -> {root}")
        t0 = time.monotonic()
        errors = []
        if todo:
            with mp.Pool(a.workers) as pool:
                for i, (_, err) in enumerate(pool.imap_unordered(_work, todo, chunksize=4), 1):
                    if err:
                        errors.append(err)
                        print("ERROR", err, file=sys.stderr)
                    if i % 200 == 0 or i == len(todo):
                        el = time.monotonic() - t0
                        print(f"  {i}/{len(todo)} runs, {el:.0f} s elapsed, ~{el / i * (len(todo) - i):.0f} s left",
                              flush=True)
        print(f"Simulation done in {time.monotonic() - t0:.0f} s, {len(errors)} errors")
        if errors:
            raise SystemExit("some runs failed (see above); re-run to retry them")

    from .report import build_report
    # the report always covers every experiment, except in the Phase 5c folders (only E1, E2N, E5 are run there)
    rep_only = (only or set(exp_cfg["experiments"])) if (a.seeds in ("new", "v3eval") or a.classifier == "measured")         else None
    build_report(root, exp_cfg, rep_only, seeds, git, sha, frozen=frozen,
                 note=f"Node classifier: **{a.classifier}** confusion matrix"
                      + (" (`evaluation/measured_confusion.yaml`)." if a.classifier == "measured"
                         else " (frozen config, 0.80 diagonal)."))


if __name__ == "__main__":
    mp.freeze_support()
    main()
