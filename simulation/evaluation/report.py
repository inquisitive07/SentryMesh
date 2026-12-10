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

from .metrics import MODES, WATCH_MODES
from .runner import EXPERIMENTS, FROZEN, file_sha, git_commit, load_yaml, site_config
from .stats import fmt_ci, mean_ci

MODE_LABEL = {"raw": "Raw node alerts", "alerts_only": "Correlated (alerts only)",
              "alerts_telemetry": "Correlated (alerts + telemetry)"}
MODE_SHORT = {"raw": "raw", "alerts_only": "corr. alerts", "alerts_telemetry": "corr. alerts+tel.",
              "alerts_only_watch": "corr. alerts, WATCH or conf.",
              "alerts_telemetry_watch": "corr. alerts+tel., WATCH or conf."}
MODE_COLOR = {"raw": "#f47230", "alerts_only": "#00b894", "alerts_telemetry": "#257de0"}   # fixed per mode
MODE_MARKER = {"raw": "o", "alerts_only": "s", "alerts_telemetry": "D"}
SITE_LABEL = {"dj_hostel": "DJ Hostel (210 m fence)", "rect_100x60": "100 x 60 m rectangle (320 m fence)"}
SC_SHORT = {"intruder_walk_along_fence": "walk along fence", "intruder_climb_at_one_point": "climb at one point",
            "vehicle_at_gate": "vehicle at gate", "digging_near_post": "digging near post",
            "storm_wind_rain": "storm (no intruder)", "storm_with_intruder": "storm + climb",
            "cctv_down_then_intruder": "CCTV down + climbs", "node_failure_during_intrusion": "node failure + walk",
            "quiet_baseline": "quiet (no intruder)", "quiet_30min": "quiet", "storm_30min": "storm (wind + rain)",
            "wind_only_30min": "wind only", "rain_only_30min": "rain only"}

SC_2LINE = {"intruder_walk_along_fence": "walk", "intruder_climb_at_one_point": "climb",
            "vehicle_at_gate": "vehicle", "digging_near_post": "digging", "storm_with_intruder": "storm\n+ climb",
            "cctv_down_then_intruder": "CCTV down\n+ climbs", "node_failure_during_intrusion": "node fail\n+ walk"}

CSV_COLS = ["experiment", "site", "param", "value", "scenario", "seed", "mode", "duration_s", "raw_alerts",
            "alarms", "incidents", "true_events", "detected_events", "detection_rate", "false_alarms",
            "false_alarms_per_h", "latency_mean_s", "loc_error_mean_m", "git_commit", "scoring_commit", "config_sha"]


# --- loading --------------------------------------------------------------------------------------
def load_rows(root: Path, exp: str, seeds: set[int], sha: str) -> list[dict]:
    rows = []
    for p in sorted((root / exp / "runs").rglob("result.json")):
        r = json.loads(p.read_text(encoding="utf-8"))
        if r["seed"] not in seeds or r["config_sha"].split("+")[0] != sha:
            continue
        for mode in MODES + WATCH_MODES:
            if mode not in r["modes"]:
                continue
            m = r["modes"][mode]
            rows.append({"experiment": exp, "site": r["site"], "param": r["param"] or "", "value": r["value"],
                         "scenario": r["scenario"], "seed": r["seed"], "mode": mode, "duration_s": r["duration_s"],
                         "raw_alerts": r["raw_alerts"], "git_commit": r["git"],
                         "scoring_commit": r.get("scoring_git", r["git"]), "config_sha": r["config_sha"],
                         **{k: m[k] for k in CSV_COLS if k in m}})
    return rows


EVENT_COLS = ["experiment", "site", "param", "value", "scenario", "event", "event_type", "seed", "mode", "detected",
              "latency_s", "git_commit", "scoring_commit", "config_sha"]


def load_event_rows(root: Path, exp: str, seeds: set[int], sha: str) -> list[dict]:
    """One row per (run, intrusion event, mode): detected 0/1 and latency."""
    rows = []
    for p in sorted((root / exp / "runs").rglob("result.json")):
        r = json.loads(p.read_text(encoding="utf-8"))
        if r["seed"] not in seeds or r["config_sha"].split("+")[0] != sha:
            continue
        for mode, m in r["modes"].items():
            for eid, ev in m["per_event"].items():
                rows.append({"experiment": exp, "site": r["site"], "param": r["param"] or "", "value": r["value"],
                             "scenario": r["scenario"], "event": eid, "event_type": ev["type"], "seed": r["seed"],
                             "mode": mode, "detected": int(ev["latency_s"] is not None), "latency_s": ev["latency_s"],
                             "git_commit": r["git"], "scoring_commit": r.get("scoring_git", r["git"]),
                             "config_sha": r["config_sha"]})
    return rows


def aggregate_events(ev_rows: list[dict], keys: tuple[str, ...]) -> dict:
    """{key: {"detected": ci, "latency_s": ci}} over seeds (one value per seed and key)."""
    g = defaultdict(list)
    for r in ev_rows:
        g[tuple(r[k] for k in keys)].append(r)
    return {k: {"detected": mean_ci([r["detected"] for r in rs]), "latency_s": mean_ci([r["latency_s"] for r in rs])}
            for k, rs in g.items()}


def write_csv(path: Path, rows: list[dict], cols=None):
    cols = cols or CSV_COLS
    def f(v):
        return "" if v is None else (round(v, 4) if isinstance(v, float) else v)
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=cols)
        w.writeheader()
        for r in rows:
            w.writerow({k: f(r.get(k)) for k in cols})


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
        ax.set_xticklabels([cat_label(x) for x in cats], rotation=0, fontsize=8.5)
        ax.set_title(SITE_LABEL.get(site, site))
        ax.grid(axis="x", visible=False)
    axes[0][0].set_ylabel(ylabel)
    _finish(fig, axes, title)
    _save(fig, path, note)


def fig_lines(path, agg, sites, xs_by_site, values, metrics_, title, note, xlabel, ticks_at_data=False):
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
            if ticks_at_data:
                ax.set_xticks(xs_by_site[site])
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
- **Known weaknesses of the correlator (seen in these results, not tuned away):**
  - *Vehicles on a small site:* a vehicle at the DJ Hostel gate is heard by far nodes and gives false confirmed
    incidents on the far side (E1 vehicle at gate; none on the larger rectangle). With telemetry the many raised
    nodes first look like weather, which delays vehicle confirmation. Raw vehicle false alarms there RISE with node
    accuracy (E4): they are correctly classified vehicle alerts from far nodes - a location problem, not a
    classification one.
  - *Walker confirmation delay:* a walker's first node only gives a WATCH; the incident is confirmed when a second
    node hears it, so correlated walk latency is several seconds above raw alerts and grows with node spacing (E3).
  - *Missed short events:* correlation trades detection for far fewer false alarms. Brief single-node events (the
    climb scenario's approach and inside walks) are often never confirmed, so correlated detection is below raw
    detection there, more on the rectangle (wider spacing), with alerts only, and with failed nodes (E5): the
    correlator flags coverage gaps but cannot recover what a dead node did not hear.
  - Two intruders close together merge into one incident.
- **Weather:** E2/E6 use spatially uniform weather (both sites then get identical raw weather alerts per seed). E2N
  adds a non-uniform model (travelling gusts, per-node shelter, patchy rain) whose constants are guesses, not
  measurements; real weather can be patchier or more correlated than either model.
- **Scoring choices** (see `evaluation/metrics.py`): an alarm matches an intrusion within 2 baseline node spacings
  along the fence and 5 s; localisation error is measured along the fence (arc length), not in 2D. Two carry-over
  rules (found in Phase 4, both had inflated correlated detection): an incident's closing message never counts, and
  an incident already open when an event starts at the same spot is credited with it only if the sensors produced
  evidence of that event (an alert, or a telemetry class vote) or the incident is still open 5 s later.
- **E3 uses one fixed node layout per count**, so single events can sit next to a node or midway between nodes
  depending on the count (placement artefact, see the E3 note); E3R randomises the layout and is the one to use for
  spacing trends.
- The rectangle site reuses the DJ Hostel scenarios mapped by relative arc length (same distance from the fence),
  so the comparison isolates fence length / node spacing, not different intrusion behaviour.
"""


def _site(site: str) -> str:
    return SITE_LABEL[site].split(" (")[0]


def _event_table(ev_agg: dict, site: str, value, scenarios: list[str], modes: list[str], ev_order: dict) -> str:
    body = []
    for sc in scenarios:
        for eid in ev_order.get(sc, []):
            cells = []
            for mode in modes:
                a = ev_agg.get((site, value, sc, eid, mode))
                cells.append("-" if a is None else fmt_ci(*a["detected"]))
            lat = ev_agg.get((site, value, sc, eid, "alerts_telemetry"))
            cells.append("-" if lat is None else fmt_ci(*lat["latency_s"], digits=1))
            body.append([SC_SHORT.get(sc, sc), eid, *cells])
    return md_table(["Scenario", "Event", *[MODE_SHORT[m] for m in modes], "Latency corr. alerts+tel. (s)"], body)


def _fa_by_scenario(rows: list[dict], sites, vals, scenarios, label) -> str:
    """False alarms / h per scenario (vehicle at gate in its own column) + pooled without the vehicle."""
    per = aggregate(rows, ("site", "value", "scenario", "mode"))
    nv = aggregate([r for r in rows if r["scenario"] != "vehicle_at_gate"], ("site", "value", "mode"))
    body = []
    for site in sites:
        for v in vals:
            for mode in MODES:
                cells = []
                for sc in scenarios:
                    a = per.get((site, v, sc, mode))
                    cells.append("-" if a is None else c(a, "false_alarms_per_h", 1))
                a = nv.get((site, v, mode))
                body.append([_site(site), label(site, v), MODE_SHORT[mode], *cells,
                             "-" if a is None else c(a, "false_alarms_per_h", 1)])
    return md_table(["Site", "Setting", "Mode", *[f"FA/h {SC_SHORT.get(s, s)}" for s in scenarios],
                     "FA/h pooled without vehicle"], body)


def _pooled(rows, scenarios=None):
    sel = [r for r in rows if scenarios is None or r["scenario"] in scenarios]
    return aggregate(sel, ("site", "mode"))


def build_key_results(root: Path, all_rows: dict, all_ev: dict, sites, seeds, sim_git, score_git, sha,
                      frozen_name: str = "frozen_config.yaml") -> str:
    """One page for a project report; every number recomputed from the runs (regenerated on every re-score)."""
    f = lambda a, m, d=1: fmt_ci(*a[m], digits=d)  # noqa: E731
    out = ["# SentryMesh: key results (simulation)", "",
           f"_Auto-generated by `python -m evaluation.report`; simulated at git {sim_git}, scored at git {score_git}, "
           f"frozen config {sha}. Values: mean ± 95% CI over {len(seeds)} seeds. Full tables: `summary.md`._", "",
           f"**Protocol.** One frozen configuration (`evaluation/{frozen_name}`, correlator not tuned on these "
           f"runs) evaluated on held-out seeds {seeds[0]}-{seeds[-1]} (tuning only on seeds 1-20), on the real DJ "
           "Hostel fence (210 m, 8 nodes) and a generic 100 x 60 m fence (320 m); all results are from simulation "
           "with signal constants not yet calibrated from field recordings.", "",
           "## Headline results (DJ Hostel; rectangle in brackets)", ""]
    have = lambda e: bool(all_rows.get(e))  # noqa: E731
    i = 0
    if have("E2"):
        a = aggregate(all_rows["E2"], ("site", "scenario", "mode"))
        d, r = ("dj_hostel", "storm_30min"), ("rect_100x60", "storm_30min")
        i += 1
        out.append(f"{i}. **Weather false alarms (E2, 30-min storm):** {f(a[d + ('raw',)], 'false_alarms_per_h')} "
                   f"false alarms/h from raw node alerts -> {f(a[d + ('alerts_only',)], 'false_alarms_per_h')} with "
                   f"alerts-only correlation -> {f(a[d + ('alerts_telemetry',)], 'false_alarms_per_h')} with "
                   f"alerts + telemetry [{f(a[r + ('alerts_telemetry',)], 'false_alarms_per_h')}].")
    if have("E2N"):
        a = aggregate(all_rows["E2N"], ("site", "scenario", "mode"))
        d, r = ("dj_hostel", "storm_30min"), ("rect_100x60", "storm_30min")
        out.append(f"   With non-uniform weather (E2N: travelling gusts, sheltered nodes, patchy rain; same seeds): "
                   f"{f(a[d + ('raw',)], 'false_alarms_per_h')} raw -> {f(a[d + ('alerts_only',)], 'false_alarms_per_h')} "
                   f"alerts-only -> {f(a[d + ('alerts_telemetry',)], 'false_alarms_per_h')} alerts + telemetry "
                   f"[{f(a[r + ('raw',)], 'false_alarms_per_h')} -> {f(a[r + ('alerts_telemetry',)], 'false_alarms_per_h')}].")
    if have("E6"):
        a = aggregate(all_rows["E6"], ("site", "value", "mode"))
        k = ("dj_hostel", 1.0)
        i += 1
        out.append(f"{i}. **Robust to over-confident node errors (E6):** if wrong guesses are as confident as right "
                   f"ones, storm false alarms are {f(a[k + ('raw',)], 'false_alarms_per_h')}/h raw vs "
                   f"{f(a[k + ('alerts_telemetry',)], 'false_alarms_per_h')}/h correlated "
                   f"[{f(a[('rect_100x60', 1.0, 'alerts_telemetry')], 'false_alarms_per_h')}].")
    if have("E1"):
        intr = sorted({r["scenario"] for r in all_rows["E1"]} - {"quiet_baseline", "storm_wind_rain"})
        a = _pooled(all_rows["E1"], intr)
        i += 1
        out.append(f"{i}. **Operator load (E1, 7 intrusion scenarios):** {f(a[('dj_hostel', 'raw')], 'alarms')} raw "
                   f"alerts per scenario run become {f(a[('dj_hostel', 'alerts_telemetry')], 'alarms')} confirmed "
                   f"incidents [{f(a[('rect_100x60', 'raw')], 'alarms')} -> "
                   f"{f(a[('rect_100x60', 'alerts_telemetry')], 'alarms')}].")
        i += 1
        out.append(f"{i}. **Localisation (E1):** mean error along the fence {f(a[('dj_hostel', 'alerts_telemetry')], 'loc_error_mean_m')} m "
                   f"for confirmed incidents vs {f(a[('dj_hostel', 'raw')], 'loc_error_mean_m')} m for the alerting "
                   f"node [{f(a[('rect_100x60', 'alerts_telemetry')], 'loc_error_mean_m')} vs "
                   f"{f(a[('rect_100x60', 'raw')], 'loc_error_mean_m')} m].")
        aw = _pooled(all_rows["E1"], intr)
        i += 1
        out.append(f"{i}. **Detection (E1, all intrusion events incl. short walks):** "
                   f"{f(aw[('dj_hostel', 'alerts_telemetry')], 'detection_rate', 2)} confirmed, "
                   f"{f(aw[('dj_hostel', 'alerts_telemetry_watch')], 'detection_rate', 2)} as WATCH or confirmed, vs "
                   f"{f(aw[('dj_hostel', 'raw')], 'detection_rate', 2)} raw [{f(aw[('rect_100x60', 'alerts_telemetry')], 'detection_rate', 2)}, "
                   f"{f(aw[('rect_100x60', 'alerts_telemetry_watch')], 'detection_rate', 2)}, "
                   f"{f(aw[('rect_100x60', 'raw')], 'detection_rate', 2)}].")
    out += ["", "## Main costs and limitations", ""]
    if have("E1"):
        ev = aggregate_events(all_ev["E1"], ("site", "scenario", "event", "mode"))
        w = lambda s, m: fmt_ci(*ev[(s, "intruder_walk_along_fence", "intruder1", m)]["latency_s"], digits=1)  # noqa
        out.append(f"- **Confirmation delay for walkers (E1):** first confirmed alarm {w('dj_hostel', 'alerts_telemetry')} s "
                   f"after a walk starts vs {w('dj_hostel', 'raw')} s for the first raw alert "
                   f"[{w('rect_100x60', 'alerts_telemetry')} vs {w('rect_100x60', 'raw')} s]: the first node only gives a WATCH.")
        a = aggregate(all_rows["E1"], ("site", "scenario", "mode"))
        v = lambda s: f(a[(s, "vehicle_at_gate", "alerts_telemetry")], "false_alarms", 2)  # noqa: E731
        out.append(f"- **Vehicles on a small site (E1):** {v('dj_hostel')} false confirmed incidents per vehicle run on "
                   f"DJ Hostel (heard by far nodes) [{v('rect_100x60')} on the larger rectangle].")
        cl = lambda s, e, m: fmt_ci(*ev[(s, "intruder_climb_at_one_point", e, m)]["detected"])  # noqa: E731
        R, D, T, W = "rect_100x60", "dj_hostel", "alerts_telemetry", "alerts_telemetry_watch"
        out.append(f"- **Short walks heard by one node (E1 climb scenario):** on the rectangle (40 m spacing) the "
                   f"approach walk is confirmed in {cl(R, 'approach', T)} of runs but shown as WATCH or confirmed in "
                   f"{cl(R, 'approach', W)}; the inside walk after the climb is confirmed in {cl(R, 'inside', T)} "
                   f"(WATCH or confirmed {cl(R, 'inside', W)}), vs raw alerts {cl(R, 'approach', 'raw')} and "
                   f"{cl(R, 'inside', 'raw')}. On DJ Hostel (26 m spacing): approach {cl(D, 'approach', T)}, "
                   f"inside {cl(D, 'inside', T)}. Alerts-only correlation is much weaker here (see summary.md).")
    if have("E2N") and have("E2"):
        a = aggregate(all_rows["E2N"], ("site", "scenario", "mode"))
        u = aggregate(all_rows["E2"], ("site", "scenario", "mode"))
        k = lambda m: ("dj_hostel", "storm_30min", m)  # noqa: E731
        out.append(f"- **Non-uniform weather (E2N):** storm false alarms with alerts + telemetry rise from "
                   f"{f(u[k('alerts_telemetry')], 'false_alarms_per_h')}/h to {f(a[k('alerts_telemetry')], 'false_alarms_per_h')}/h "
                   f"and are then above alerts-only correlation ({f(a[k('alerts_only')], 'false_alarms_per_h')}/h): "
                   "weather is still detected (more incident rows are suppressed than in E2), but a node hit harder "
                   "than its neighbours (exposed, or under a gust or rain patch) looks like a local peak and gets "
                   "through (likely cause, from the incident logs). Still far below raw alerts; the model's constants "
                   "are uncalibrated.")
    if have("E5"):
        a = aggregate(all_rows["E5"], ("site", "value", "mode"))
        out.append(f"- **Failed nodes (E5):** with 3 of 8 nodes failed, detection falls to "
                   f"{f(a[('dj_hostel', 3, 'alerts_telemetry')], 'detection_rate', 2)} correlated / "
                   f"{f(a[('dj_hostel', 3, 'raw')], 'detection_rate', 2)} raw "
                   f"[{f(a[('rect_100x60', 3, 'alerts_telemetry')], 'detection_rate', 2)} / "
                   f"{f(a[('rect_100x60', 3, 'raw')], 'detection_rate', 2)}]; the correlator reports the coverage gap "
                   "but cannot recover what a dead node did not hear.")
    out += ["- **Simulation only, uncalibrated:** absolute rates depend on uncalibrated signal constants; the raw vs "
            "correlated comparison under identical conditions is the robust result.", ""]
    return "\n".join(out)


def build_report(root: Path, exp_cfg: dict, only=None, seeds=None, git=None, sha=None, frozen=None, note=""):
    frozen = frozen or FROZEN
    base = load_yaml(frozen)
    git, sha = git or git_commit(), sha or file_sha(frozen)
    lo, hi = exp_cfg["seeds"]["evaluation"]
    seeds = seeds or list(range(lo, hi + 1))
    seedset = set(seeds)
    figs = root / "figures"
    figs.mkdir(parents=True, exist_ok=True)
    sites = list(exp_cfg["sites"])
    exps = [e for e in exp_cfg["experiments"] if not only or e in only]
    all_rows = {exp: load_rows(root, exp, seedset, sha) for exp in exps}
    all_ev = {exp: load_event_rows(root, exp, seedset, sha) for exp in exps}
    sim_git = ", ".join(sorted({r["git_commit"] for rs in all_rows.values() for r in rs})) or git
    score_git = ", ".join(sorted({r["scoring_commit"] for rs in all_rows.values() for r in rs})) or git
    note = (f"SentryMesh Phase 4 evaluation; simulated at git {sim_git}; scored at git {score_git}; "
            f"frozen config {sha}; seeds {seeds[0]}-{seeds[-1]}")
    md = [f"# SentryMesh evaluation summary",
          "",
          f"Auto-generated by `python -m evaluation.run_all`. Simulated at git commit **{sim_git}**, scored at "
          f"git commit **{score_git}**, frozen config sha **{sha}** "
          f"(`evaluation/{Path(frozen).name}`), seeds **{seeds[0]}-{seeds[-1]}** ({len(seeds)} per setting; "
          f"tuning seeds {exp_cfg['seeds']['tuning'][0]}-{exp_cfg['seeds']['tuning'][1]} were never used here). "
          "One-page version: `key_results.md`." + (f" {note}" if note else ""),
          "",
          "Values: mean ± 95% CI half-width over seeds (Student t). Modes: **raw** = every node alert is an alarm; "
          "**corr. alerts** = correlator confirmed incidents from alerts only; **corr. alerts+tel.** = the full "
          "correlator (alerts + telemetry); **WATCH or conf.** = the same correlator, also counting unconfirmed "
          "(WATCH) incidents. Detection rate = fraction of intrusion events with at least one matching "
          "alarm. False alarms = alarms (alerts, or confirmed incidents) that match no intrusion. Latency = first "
          "matching alarm - event start. Localisation error = distance along the fence. `-` = not defined "
          "(e.g. no intrusion in the scenario). An incident already open when an event starts is credited with "
          "that event only if the sensors produced evidence of it, or the incident is still open (not predicted) "
          "more than 5 s after its start (no carry-over credit).",
          ""]
    for exp in exps:
        e = exp_cfg["experiments"][exp]
        rows, ev_rows = all_rows[exp], all_ev[exp]
        if not rows:
            md += [f"## {exp}: {e['title']}", "", "_no finished runs_", ""]
            continue
        write_csv(root / exp / "results.csv", rows)
        write_csv(root / exp / "events_results.csv", ev_rows, EVENT_COLS)
        n_runs = len({(r["site"], r["value"], r["scenario"], r["seed"]) for r in rows})
        md += [f"## {exp}: {e['title']}", "",
               f"{n_runs} runs; per-run rows in `{exp}/results.csv`, per-event rows in `{exp}/events_results.csv`.", ""]
        ev_order = defaultdict(list)
        for r in ev_rows:
            if r["event"] not in ev_order[r["scenario"]]:
                ev_order[r["scenario"]].append(r["event"])
        if exp == "E1":
            agg = aggregate(rows, ("site", "scenario", "mode"))
            ev_agg = aggregate_events(ev_rows, ("site", "value", "scenario", "event", "mode"))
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
                                 "Latency (s)", "Loc. error (m)", "Alarms / run (raw: alerts)"], body), "",
                       f"Detection per event, correlated counted two ways (confirmed incident; WATCH or confirmed) "
                       f"- {_site(site)}:", "",
                       _event_table(ev_agg, site, None, e["scenarios"],
                                    ["raw", "alerts_only", "alerts_only_watch", "alerts_telemetry",
                                     "alerts_telemetry_watch"], ev_order), ""]
            intr = [s for s in e["scenarios"] if not s.startswith(("storm_wind", "quiet"))]
            fig_loc_error(figs / "E1_localisation_error.png", agg, sites, intr, note)
            fig_grouped_bars(figs / "E1_alarms_per_run.png", agg, sites, intr, "alarms", "Alarms per run",
                             "Operator load: raw alerts vs confirmed incidents per run", note,
                             cat_label=lambda s: SC_2LINE.get(s, SC_SHORT.get(s, s)))
            md += ["![](figures/E1_localisation_error.png)", "", "![](figures/E1_alarms_per_run.png)", ""]
        elif exp == "E2N":
            agg = aggregate(rows, ("site", "scenario", "mode"))
            uni = aggregate(all_rows.get("E2") or load_rows(root, "E2", seedset, sha), ("site", "scenario", "mode"))
            body = []
            for site in sites:
                for sc in e["scenarios"]:
                    for mode in MODES:
                        a, u = agg.get((site, sc, mode)), uni.get((site, sc, mode))
                        if a:
                            body.append([_site(site), SC_SHORT.get(sc, sc), MODE_SHORT[mode],
                                         "-" if u is None else c(u, "false_alarms_per_h", 1),
                                         c(a, "false_alarms_per_h", 1), c(a, "false_alarms")])
            md += [E2N_NOTE, "",
                   md_table(["Site", "Condition", "Mode", "FA/h uniform (E2)", "FA/h non-uniform (E2N)",
                             "False alarms / run (E2N)"], body), ""]
            fig_grouped_bars(figs / "E2N_weather_false_alarms.png", agg, sites, e["scenarios"], "false_alarms_per_h",
                             "False alarms per hour",
                             "False alarms per hour, non-uniform weather (no intruders)", note,
                             cat_label=lambda s: SC_SHORT.get(s, s))
            md += ["![](figures/E2N_weather_false_alarms.png)", ""]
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
                            body.append([_site(site), SC_SHORT.get(cat, str(cat)), MODE_SHORT[mode],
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
        else:   # sweeps pooled over scenarios: E3, E3R, E4, E5
            vals = e["sweep"]["values"]
            spacing_exp = exp in ("E3", "E3R")
            label = (lambda st, v: f"{v} ({spacing_m(st, v, exp_cfg, base):.1f} m)") if spacing_exp else \
                (lambda st, v: str(v))
            agg = aggregate(rows, ("site", "value", "mode"))
            body = []
            for site in sites:
                for v in vals:
                    for mode in MODES:
                        a = agg.get((site, v, mode))
                        if not a:
                            continue
                        body.append([_site(site), label(site, v), MODE_SHORT[mode], c(a, "detection_rate"),
                                     c(a, "false_alarms_per_h", 1), c(a, "latency_mean_s", 1),
                                     c(a, "loc_error_mean_m", 1)])
            first = {"E3": "Nodes (spacing)", "E3R": "Nodes (spacing)", "E4": "Node accuracy",
                     "E5": "Failed nodes"}[exp]
            md += [f"Pooled over scenarios: {', '.join(SC_SHORT.get(s, s) for s in e['scenarios'])}.", "",
                   md_table(["Site", first, "Mode", "Detection rate", "False alarms / h (all scenarios)",
                             "Latency (s)", "Loc. error (m)"], body), ""]
            if exp in ("E3", "E3R", "E4"):
                md += ["False alarms per hour by scenario (vehicle at gate separate) and pooled without the vehicle:",
                       "", _fa_by_scenario(rows, sites, vals, e["scenarios"], label), ""]
            if spacing_exp:
                ev_agg = aggregate_events(ev_rows, ("site", "value", "scenario", "event", "mode"))
                for site in sites:
                    body = []
                    for sc in e["scenarios"]:
                        for eid in ev_order[sc]:
                            cells = []
                            for v in vals:
                                ra, ca = ev_agg.get((site, v, sc, eid, "raw")), ev_agg.get(
                                    (site, v, sc, eid, "alerts_telemetry"))
                                cells.append("-" if ra is None else f"{ra['detected'][0]:.2f} / {ca['detected'][0]:.2f}")
                            body.append([SC_SHORT.get(sc, sc), eid, *cells])
                    md += [f"Detection per event, raw / corr. alerts+tel. (mean over seeds) - {_site(site)}:", "",
                           md_table(["Scenario", "Event", *[label(site, v) for v in vals]], body), ""]
            if exp == "E3":
                md += [E3_PLACEMENT_NOTE, ""]
            det = ("detection_rate", "Detection rate", (0, 1.05))
            if spacing_exp:
                xs = {s: [spacing_m(s, v, exp_cfg, base) for v in vals] for s in sites}
                what = "fixed node layout" if exp == "E3" else "node layout shifted at random per seed"
                fig_lines(figs / f"{exp}_node_spacing.png", agg, sites, xs, vals,
                          [det, ("latency_mean_s", "First-alarm latency (s)", None),
                           ("loc_error_mean_m", "Localisation error (m)", None)],
                          f"Detection, latency and localisation vs node spacing ({what})", note,
                          "Node spacing (m)")
                md += [f"![](figures/{exp}_node_spacing.png)", ""]
            elif exp == "E4":
                nv = aggregate([r for r in rows if r["scenario"] != "vehicle_at_gate"], ("site", "value", "mode"))
                vh = aggregate([r for r in rows if r["scenario"] == "vehicle_at_gate"], ("site", "value", "mode"))
                for k in agg:
                    agg[k]["fa_no_vehicle"] = nv[k]["false_alarms_per_h"]
                    agg[k]["fa_vehicle"] = vh[k]["false_alarms_per_h"]
                xs = {s: [float(v) for v in vals] for s in sites}
                fig_lines(figs / "E4_node_accuracy.png", agg, sites, xs, vals,
                          [det, ("fa_no_vehicle", "False alarms / h\n(without vehicle)", None),
                           ("fa_vehicle", "False alarms / h\n(vehicle at gate)", None)],
                          "System detection and false alarms vs node classification accuracy", note,
                          "Node accuracy (confusion-matrix correct rate)", ticks_at_data=True)
                md += ["![](figures/E4_node_accuracy.png)", ""]
            else:
                xs = {s: [int(v) for v in vals] for s in sites}
                fig_lines(figs / "E5_node_failures.png", agg, sites, xs, vals,
                          [det, ("latency_mean_s", "First-alarm latency (s)", None)],
                          "Detection vs number of failed nodes (walk and climb scenarios)", note,
                          "Failed nodes (random, failing 5-40 s into the run)", ticks_at_data=True)
                md += ["![](figures/E5_node_failures.png)", ""]
    md += [LIMITATIONS]
    (root / "summary.md").write_text("\n".join(md), encoding="utf-8")
    if not only:
        (root / "key_results.md").write_text(
            build_key_results(root, all_rows, all_ev, sites, seeds, sim_git, score_git, sha, Path(frozen).name),
            encoding="utf-8")
    # v1 vs v2 side by side (Phase 4b) when both evaluation folders have results for these seeds
    from .compare_v2 import ROOTS, build_comparison_pair
    if Path(root).resolve() in {r.resolve() for r in ROOTS.values()} and seeds == list(range(lo, hi + 1)):
        cmp_md, cmp_short = build_comparison_pair(seeds)
        if cmp_md:
            parts = {"summary.md": cmp_md}
            if not only:
                parts["key_results.md"] = cmp_short   # findings only (one page)
            for name, md_part in parts.items():
                p = root / name
                p.write_text(p.read_text(encoding="utf-8").rstrip("\n") + "\n\n" + md_part, encoding="utf-8")
            (ROOTS["v2"] / "v1_vs_v2.md").write_text(cmp_md, encoding="utf-8")
    print(f"Wrote {root / 'summary.md'}, key_results.md, results.csv per experiment, figures in {figs}")


E2N_NOTE = """Same scenarios, seeds and frozen correlator as E2; only the simulated weather is non-uniform
(`config.yaml` `signal.environment.nonuniform`, all constants uncalibrated): gust fronts cross the site with the
wind at 5 m/s in a random direction per run, so each gust reaches the nodes one after another along the fence; each
node has a fixed shelter factor (3 dB spread); rain falls in patches (80 m, ±50%) drifting at 2 m/s. Total weather
energy matches the uniform model, so the change is only where and when it hits. Uniform-weather columns are E2's."""


E3_PLACEMENT_NOTE = """**Placement artefact in E3 (diagnosed).** E3 keeps the scenario events fixed and places the nodes at
fixed positions for each count, so an event can sit next to a node for one count and midway between nodes for another.
On the rectangle with 10-12 nodes the climb scenario's inside walk starts 12-13 m from the nearest node: it is heard at
about 6 dB SNR with walk confidence 0.34-0.45, below the node alert gate, so raw alerts never fire (raw detection
0.86 = 6/7 events). The latency spike at 32 m spacing is the same effect: the fixed digging spot is 12-20 m from the
nearest nodes with 10 nodes but 1.3 m with 12. These are properties of one fixed layout, not trends with spacing:
use **E3R** (the same sweep with the node layout shifted by a random fraction of a spacing per seed) for spacing
conclusions. The diagnosis also exposed a scoring carry-over (an incident still open after the climb was credited
with the inside walk); it is excluded by the carry-over rule above. No correlator bug was found."""


def main(argv=None):
    from .run_all import out_root, seeds_for
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--quick", action="store_true")
    ap.add_argument("--seeds", choices=["evaluation", "tuning"], default="evaluation")
    ap.add_argument("--only")
    ap.add_argument("--config", choices=["v1", "v2"], default="v1")
    a = ap.parse_args(argv)
    from .runner import FROZEN_BY_VERSION
    exp_cfg = load_yaml(EXPERIMENTS)
    only = {x.strip() for x in a.only.split(",")} if a.only else None
    build_report(out_root(a.seeds, a.quick, a.config), exp_cfg, only, seeds_for(exp_cfg, a.seeds, a.quick),
                 frozen=FROZEN_BY_VERSION[a.config])


if __name__ == "__main__":
    main()
