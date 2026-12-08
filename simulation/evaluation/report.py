"""Results tables, summary.md and figures from finished evaluation runs (called by run_all; or
python -m evaluation.report [--quick] [--seeds tuning]).

Every number comes from the runs' result.json files. Aggregation: per seed first (pooling a setting's scenarios
where a table says "pooled"), then mean and 95% CI (Student t) over seeds.
"""
from __future__ import annotations

import argparse
import csv
import json
import math
from collections import defaultdict
from pathlib import Path

from sim.world import World

from .metrics import MODES
from .runner import EXPERIMENTS, FROZEN, file_sha, git_commit, load_yaml, site_config
from .stats import fmt_ci, mean_ci

MODE_LABEL = {"raw": "Raw node alerts", "alerts_only": "Correlated (alerts only)",
              "alerts_telemetry": "Correlated (alerts + telemetry)"}
MODE_SHORT = {"raw": "raw", "alerts_only": "corr. alerts", "alerts_telemetry": "corr. alerts+tel."}
MODE_COLOR = {"raw": "#f47230", "alerts_only": "#00b894", "alerts_telemetry": "#257de0"}   # fixed per mode
MODE_MARKER = {"raw": "o", "alerts_only": "s", "alerts_telemetry": "D"}
SITE_LABEL = {"dj_hostel": "DJ Hostel (210 m fence)", "rect_100x60": "100 x 60 m rectangle (320 m fence)"}
SC_SHORT = {"intruder_walk_along_fence": "walk along fence", "intruder_climb_at_one_point": "climb at one point",
            "vehicle_at_gate": "vehicle at gate", "digging_near_post": "digging near post",
            "storm_wind_rain": "storm (no intruder)", "storm_with_intruder": "storm + climb",
            "cctv_down_then_intruder": "CCTV down + climbs", "node_failure_during_intrusion": "node failure + walk",
            "quiet_baseline": "quiet (no intruder)", "quiet_30min": "quiet", "storm_30min": "storm (wind + rain)",
            "wind_only_30min": "wind only", "rain_only_30min": "rain only"}

CSV_COLS = ["experiment", "site", "param", "value", "scenario", "seed", "mode", "duration_s", "raw_alerts",
            "alarms", "incidents", "true_events", "detected_events", "detection_rate", "false_alarms",
            "false_alarms_per_h", "latency_mean_s", "loc_error_mean_m", "git_commit", "config_sha"]


# --- loading --------------------------------------------------------------------------------------
def load_rows(root: Path, exp: str, seeds: set[int], sha: str) -> list[dict]:
    rows = []
    for p in sorted((root / exp / "runs").rglob("result.json")):
        r = json.loads(p.read_text(encoding="utf-8"))
        if r["seed"] not in seeds or r["config_sha"] != sha:
            continue
        for mode in MODES:
            m = r["modes"][mode]
            rows.append({"experiment": exp, "site": r["site"], "param": r["param"] or "", "value": r["value"],
                         "scenario": r["scenario"], "seed": r["seed"], "mode": mode, "duration_s": r["duration_s"],
                         "raw_alerts": r["raw_alerts"], "git_commit": r["git"], "config_sha": r["config_sha"],
                         **{k: m[k] for k in CSV_COLS if k in m}})
    return rows


def write_csv(path: Path, rows: list[dict]):
    def f(v):
        return "" if v is None else (round(v, 4) if isinstance(v, float) else v)
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=CSV_COLS)
        w.writeheader()
        for r in rows:
            w.writerow({k: f(r.get(k)) for k in CSV_COLS})


# --- aggregation ----------------------------------------------------------------------------------
def per_seed(runs: list[dict]) -> dict:
    """Pool one seed's runs (one or several scenarios) into seed-level values."""
    true = sum(r["true_events"] for r in runs)
    hours = sum(r["duration_s"] for r in runs) / 3600.0
    vals = lambda k: [r[k] for r in runs if r[k] is not None]  # noqa: E731
    mean = lambda v: sum(v) / len(v) if v else None             # noqa: E731
    return {"detection_rate": sum(r["detected_events"] for r in runs) / true if true else None,
            "false_alarms": mean([r["false_alarms"] for r in runs]),
            "false_alarms_per_h": sum(r["false_alarms"] for r in runs) / hours if hours else None,
            "latency_mean_s": mean(vals("latency_mean_s")), "loc_error_mean_m": mean(vals("loc_error_mean_m")),
            "alarms": mean([r["alarms"] for r in runs]), "raw_alerts": mean([r["raw_alerts"] for r in runs])}


def aggregate(rows: list[dict], keys: tuple[str, ...]) -> dict:
    """{key tuple: {metric: (mean, ci half-width, n)}}; per seed first, then over seeds."""
    groups = defaultdict(lambda: defaultdict(list))
    for r in rows:
        groups[tuple(r[k] for k in keys)][r["seed"]].append(r)
    out = {}
    for k, by_seed in groups.items():
        seed_vals = [per_seed(rs) for rs in by_seed.values()]
        out[k] = {m: mean_ci([s[m] for s in seed_vals]) for m in seed_vals[0]}
    return out


# --- markdown -------------------------------------------------------------------------------------
def md_table(header: list[str], body: list[list[str]]) -> str:
    lines = ["| " + " | ".join(header) + " |", "|" + "|".join("---" for _ in header) + "|"]
    lines += ["| " + " | ".join(r) + " |" for r in body]
    return "\n".join(lines)


def c(agg: dict, metric: str, digits: int = 2) -> str:
    return fmt_ci(*agg[metric], digits=digits)


def spacing_m(site: str, count: int, exp_cfg: dict, base: dict) -> float:
    cfg = site_config(base, exp_cfg["sites"][site] or {})[0]
    return World(cfg).length / count


# --- figures --------------------------------------------------------------------------------------
def _plt():
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    plt.rcParams.update({"font.size": 10, "axes.titlesize": 10.5, "axes.labelsize": 10, "legend.fontsize": 9,
                         "axes.spines.top": False, "axes.spines.right": False, "axes.grid": True,
                         "grid.color": "#e6e6e6", "grid.linewidth": 0.8, "axes.axisbelow": True,
                         "axes.edgecolor": "#888888", "xtick.color": "#444444", "ytick.color": "#444444",
                         "axes.titlelocation": "left"})
    return plt


def _save(fig, path: Path, note: str):
    fig.savefig(path, dpi=150, bbox_inches="tight", metadata={"Comment": note})
    import matplotlib.pyplot as plt
    plt.close(fig)


def _finish(fig, axes, title):
    """Title top-left, one legend row under it (outside the data), then layout."""
    h = fig.get_size_inches()[1]
    handles, labels = axes[0][0].get_legend_handles_labels()
    fig.suptitle(title, x=0.01, y=1 - 0.12 / h, ha="left", va="top", fontsize=11.5)
    fig.legend(handles, labels, loc="upper left", bbox_to_anchor=(0.01, 1 - 0.42 / h), ncol=3, frameon=False)
    fig.tight_layout(rect=(0, 0, 1, 1 - 0.62 / h))


def _err(a):
    m, h, n = a
    return (m if n else math.nan), (0.0 if (n < 2 or math.isnan(h)) else h)


def fig_grouped_bars(path, agg, sites, cats, metric, ylabel, title, note, cat_label=lambda x: x):
    """One panel per site; groups = cats, one bar per mode, with 95% CI whiskers."""
    plt = _plt()
    fig, axes = plt.subplots(1, len(sites), figsize=(5.2 * len(sites), 4.2), sharey=True, squeeze=False)
    w = 0.26
    for ax, site in zip(axes[0], sites):
        for j, mode in enumerate(MODES):
            xs, ys, es = [], [], []
            for i, cat in enumerate(cats):
                a = agg.get((site, cat, mode))
                if a is None:
                    continue
                y, e = _err(a[metric])
                xs.append(i + (j - 1) * w)
                ys.append(y)
                es.append(e)
            ax.bar(xs, ys, width=w - 0.03, color=MODE_COLOR[mode], label=MODE_LABEL[mode], yerr=es,
                   error_kw={"elinewidth": 1, "capsize": 2.5, "ecolor": "#333333"})
            for x, y in zip(xs, ys):
                if y == 0:   # a zero bar is invisible: say it
                    ax.annotate("0", (x, 0), xytext=(0, 2), textcoords="offset points", ha="center",
                                va="bottom", fontsize=8, color="#444444")
        ax.set_xticks(range(len(cats)))
        ax.set_xticklabels([cat_label(x) for x in cats], rotation=0)
        ax.set_title(SITE_LABEL.get(site, site))
        ax.grid(axis="x", visible=False)
    axes[0][0].set_ylabel(ylabel)
    _finish(fig, axes, title)
    _save(fig, path, note)


def fig_lines(path, agg, sites, xs_by_site, values, metrics_, title, note, xlabel):
    """Grid: rows = metrics, columns = sites; one line per mode with 95% CI bands."""
    plt = _plt()
    fig, axes = plt.subplots(len(metrics_), len(sites), figsize=(5.0 * len(sites), 2.9 * len(metrics_) + 0.6),
                             sharey="row", squeeze=False)
    for r, (metric, ylabel, ylim) in enumerate(metrics_):
        for col, site in enumerate(sites):
            ax = axes[r][col]
            for mode in MODES:
                pts = [(xs_by_site[site][i], *_err(agg[(site, v, mode)][metric]))
                       for i, v in enumerate(values) if (site, v, mode) in agg]
                pts = [p for p in pts if not math.isnan(p[1])]
                if not pts:
                    continue
                x, y, e = zip(*pts)
                ax.plot(x, y, color=MODE_COLOR[mode], marker=MODE_MARKER[mode], markersize=5, linewidth=2,
                        label=MODE_LABEL[mode])
                ax.fill_between(x, [a - b for a, b in zip(y, e)], [a + b for a, b in zip(y, e)],
                                color=MODE_COLOR[mode], alpha=0.12, linewidth=0)
            if ylim:
                ax.set_ylim(*ylim)
            if r == 0:
                ax.set_title(SITE_LABEL.get(site, site))
            if col == 0:
                ax.set_ylabel(ylabel)
            if r == len(metrics_) - 1:
                ax.set_xlabel(xlabel if isinstance(xlabel, str) else xlabel[site])
    _finish(fig, axes, title)
    _save(fig, path, note)


def fig_loc_error(path, agg, sites, scenarios, note):
    """Dot plot: localisation error per scenario (rows), modes as markers, 95% CI whiskers; one panel per site."""
    plt = _plt()
    fig, axes = plt.subplots(1, len(sites), figsize=(5.2 * len(sites), 0.45 * len(scenarios) + 2.0), sharey=True,
                             squeeze=False)
    for ax, site in zip(axes[0], sites):
        for j, mode in enumerate(MODES):
            ys, xs, es = [], [], []
            for i, sc in enumerate(scenarios):
                a = agg.get((site, sc, mode))
                if a is None or not a["loc_error_mean_m"][2]:
                    continue
                x, e = _err(a["loc_error_mean_m"])
                ys.append(i + (j - 1) * 0.22)
                xs.append(x)
                es.append(e)
            ax.errorbar(xs, ys, xerr=es, fmt=MODE_MARKER[mode], color=MODE_COLOR[mode], markersize=6,
                        elinewidth=1, capsize=2, label=MODE_LABEL[mode])
        ax.set_yticks(range(len(scenarios)))
        ax.set_yticklabels([SC_SHORT.get(s, s) for s in scenarios])
        ax.invert_yaxis()
        ax.set_xlabel("Localisation error along the fence (m)")
        ax.set_xlim(left=0)
        ax.set_title(SITE_LABEL.get(site, site))
        ax.grid(axis="y", visible=False)
    _finish(fig, axes, "Localisation error per scenario (mean over seeds, 95% CI)")
    _save(fig, path, note)


# --- report ---------------------------------------------------------------------------------------
LIMITATIONS = """## Limitations
- **Simulation only.** Every number above comes from simulated runs of `simulation/sim` scored against the
  simulator's own ground truth. Nothing here is a field measurement.
- **Uncalibrated constants.** Signal attenuation, source levels, environmental noise, detection threshold and the
  confidence model (all marked CAL in `frozen_config.yaml`) are not yet calibrated from field recordings (Phase 5).
  Absolute rates (false alarms per hour, detection ranges, latencies) depend on them; the comparisons between raw
  alerts and correlation under the same conditions are the more robust result.
- **Node accuracy** is a symmetric confusion matrix (default 0.80 correct, below the real mic model's ~83% on unseen
  ESC-50 clips). Real errors are class-dependent (Walk/Run is the weakest class); E4 shows the sensitivity.
- **Known weaknesses of the correlator (not tuned away for this evaluation):**
  - *Vehicles* raise many nodes at once and are heard across a small site: on DJ Hostel a vehicle at the gate can
    give a false confirmed track on the far side (see E1 vehicle_at_gate false alarms), and a loud vehicle in a
    storm risks being treated like weather.
  - *Walker confirmation delay:* a walker's first node only gives a WATCH; the incident is confirmed when a second
    node hears it, so walk latency is mostly the time to reach the next node (grows with node spacing, E3).
  - Two intruders close together merge into one incident; the climb scenario's outside approach walk is often missed.
- **Scoring choices** (see `evaluation/metrics.py`): an alarm matches an intrusion within 2 baseline node spacings
  along the fence and 5 s; localisation error is measured along the fence (arc length), not in 2D.
- The rectangle site reuses the DJ Hostel scenarios mapped by relative arc length (same distance from the fence),
  so the comparison isolates fence length / node spacing, not different intrusion behaviour.
"""


def build_report(root: Path, exp_cfg: dict, only=None, seeds=None, git=None, sha=None):
    base = load_yaml(FROZEN)
    git, sha = git or git_commit(), sha or file_sha(FROZEN)
    lo, hi = exp_cfg["seeds"]["evaluation"]
    seeds = seeds or list(range(lo, hi + 1))
    seedset = set(seeds)
    figs = root / "figures"
    figs.mkdir(parents=True, exist_ok=True)
    sites = list(exp_cfg["sites"])
    note = f"SentryMesh Phase 4 evaluation; git {git}; frozen config {sha}; seeds {seeds[0]}-{seeds[-1]}"
    md = [f"# SentryMesh evaluation summary",
          "",
          f"Auto-generated by `python -m evaluation.run_all`. Git commit **{git}**, frozen config sha **{sha}** "
          f"(`evaluation/frozen_config.yaml`), seeds **{seeds[0]}-{seeds[-1]}** ({len(seeds)} per setting; "
          f"tuning seeds {exp_cfg['seeds']['tuning'][0]}-{exp_cfg['seeds']['tuning'][1]} were never used here).",
          "",
          "Values: mean ± 95% CI half-width over seeds (Student t). Modes: **raw** = every node alert is an alarm; "
          "**corr. alerts** = correlator confirmed incidents from alerts only; **corr. alerts+tel.** = the full "
          "correlator (alerts + telemetry). Detection rate = fraction of intrusion events with at least one matching "
          "alarm. False alarms = alarms (alerts, or confirmed incidents) that match no intrusion. Latency = first "
          "matching alarm - event start. Localisation error = distance along the fence. `-` = not defined "
          "(e.g. no intrusion in the scenario).",
          ""]
    exps = [e for e in exp_cfg["experiments"] if not only or e in only]
    for exp in exps:
        e = exp_cfg["experiments"][exp]
        rows = load_rows(root, exp, seedset, sha)
        if not rows:
            md += [f"## {exp}: {e['title']}", "", "_no finished runs_", ""]
            continue
        write_csv(root / exp / "results.csv", rows)
        n_runs = len(rows) // len(MODES)
        md += [f"## {exp}: {e['title']}", "", f"{n_runs} runs; per-run rows in `{exp}/results.csv`.", ""]
        if exp == "E1":
            agg = aggregate(rows, ("site", "scenario", "mode"))
            for site in sites:
                body = []
                for sc in e["scenarios"]:
                    for mode in MODES:
                        a = agg.get((site, sc, mode))
                        if a:
                            body.append([SC_SHORT.get(sc, sc), MODE_SHORT[mode], c(a, "detection_rate"),
                                         c(a, "false_alarms"), c(a, "false_alarms_per_h", 1), c(a, "latency_mean_s", 1),
                                         c(a, "loc_error_mean_m", 1), c(a, "alarms", 1)])
                md += [f"### {SITE_LABEL[site]}", "",
                       md_table(["Scenario", "Mode", "Detection rate", "False alarms / run", "False alarms / h",
                                 "Latency (s)", "Loc. error (m)", "Alarms / run (raw: alerts)"], body), ""]
            intr = [s for s in e["scenarios"] if not s.startswith(("storm_wind", "quiet"))]
            fig_loc_error(figs / "E1_localisation_error.png", agg, sites, intr, note)
            fig_grouped_bars(figs / "E1_alarms_per_run.png", agg, sites, intr, "alarms", "Alarms per run",
                             "Operator load: raw alerts vs confirmed incidents per run", note,
                             cat_label=lambda s: SC_SHORT.get(s, s).replace(" ", "\n", 1))
            md += ["![](figures/E1_localisation_error.png)", "", "![](figures/E1_alarms_per_run.png)", ""]
        elif exp in ("E2", "E6"):
            key = "scenario" if exp == "E2" else "value"
            agg = aggregate(rows, ("site", key, "mode"))
            cats = e["scenarios"] if exp == "E2" else e["sweep"]["values"]
            body = []
            for site in sites:
                for cat in cats:
                    for mode in MODES:
                        a = agg.get((site, cat, mode))
                        if a:
                            body.append([SITE_LABEL[site].split(" (")[0],
                                         SC_SHORT.get(cat, str(cat)), MODE_SHORT[mode],
                                         c(a, "false_alarms_per_h", 1), c(a, "false_alarms")])
            first = "Condition" if exp == "E2" else "Wrong-guess confidence scale"
            md += [md_table(["Site", first, "Mode", "False alarms / h", "False alarms / run"], body), ""]
            if exp == "E2":
                fig_grouped_bars(figs / "E2_weather_false_alarms.png", agg, sites, cats, "false_alarms_per_h",
                                 "False alarms per hour", "False alarms per hour by weather (no intruders)", note,
                                 cat_label=lambda s: SC_SHORT.get(s, s))
                md += ["![](figures/E2_weather_false_alarms.png)", ""]
            else:
                fig_grouped_bars(figs / "E6_storm_false_alarms_vs_wrong_conf.png", agg, sites, cats,
                                 "false_alarms_per_h", "False alarms per hour",
                                 "Storm false alarms vs confidence of wrong guesses", note,
                                 cat_label=lambda v: f"x{v:g}")
                md += ["![](figures/E6_storm_false_alarms_vs_wrong_conf.png)", ""]
        else:   # sweeps pooled over scenarios: E3, E4, E5
            vals = e["sweep"]["values"]
            agg = aggregate(rows, ("site", "value", "mode"))
            body = []
            for site in sites:
                for v in vals:
                    for mode in MODES:
                        a = agg.get((site, v, mode))
                        if not a:
                            continue
                        lab = f"{v} ({spacing_m(site, v, exp_cfg, base):.1f} m)" if exp == "E3" else str(v)
                        body.append([SITE_LABEL[site].split(" (")[0], lab, MODE_SHORT[mode], c(a, "detection_rate"),
                                     c(a, "false_alarms_per_h", 1), c(a, "latency_mean_s", 1),
                                     c(a, "loc_error_mean_m", 1)])
            first = {"E3": "Nodes (spacing)", "E4": "Node accuracy", "E5": "Failed nodes"}[exp]
            md += [f"Pooled over scenarios: {', '.join(SC_SHORT.get(s, s) for s in e['scenarios'])}.", "",
                   md_table(["Site", first, "Mode", "Detection rate", "False alarms / h", "Latency (s)",
                             "Loc. error (m)"], body), ""]
            det = ("detection_rate", "Detection rate", (0, 1.05))
            if exp == "E3":
                xs = {s: [spacing_m(s, v, exp_cfg, base) for v in vals] for s in sites}
                fig_lines(figs / "E3_node_spacing.png", agg, sites, xs, vals,
                          [det, ("latency_mean_s", "First-alarm latency (s)", None),
                           ("loc_error_mean_m", "Localisation error (m)", None)],
                          "Detection, latency and localisation vs node spacing (6, 8, 10, 12, 16 nodes)", note,
                          "Node spacing (m)")
                md += ["![](figures/E3_node_spacing.png)", ""]
            elif exp == "E4":
                xs = {s: [float(v) for v in vals] for s in sites}
                fig_lines(figs / "E4_node_accuracy.png", agg, sites, xs, vals,
                          [det, ("false_alarms_per_h", "False alarms per hour", None)],
                          "System detection and false alarms vs node classification accuracy", note,
                          "Node accuracy (confusion-matrix correct rate)")
                md += ["![](figures/E4_node_accuracy.png)", ""]
            else:
                xs = {s: [int(v) for v in vals] for s in sites}
                fig_lines(figs / "E5_node_failures.png", agg, sites, xs, vals,
                          [det, ("latency_mean_s", "First-alarm latency (s)", None)],
                          "Detection vs number of failed nodes (walk and climb scenarios)", note,
                          "Failed nodes (random, failing 5-40 s into the run)")
                md += ["![](figures/E5_node_failures.png)", ""]
    md += [LIMITATIONS]
    (root / "summary.md").write_text("\n".join(md), encoding="utf-8")
    print(f"Wrote {root / 'summary.md'}, results.csv per experiment, figures in {figs}")


def main(argv=None):
    from .run_all import out_root, seeds_for
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--quick", action="store_true")
    ap.add_argument("--seeds", choices=["evaluation", "tuning"], default="evaluation")
    ap.add_argument("--only")
    a = ap.parse_args(argv)
    exp_cfg = load_yaml(EXPERIMENTS)
    only = {x.strip() for x in a.only.split(",")} if a.only else None
    build_report(out_root(a.seeds, a.quick), exp_cfg, only, seeds_for(exp_cfg, a.seeds, a.quick))


if __name__ == "__main__":
    main()
