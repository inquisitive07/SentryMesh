"""Phase 4: evaluation metrics (matching, false alarms, CI), site mapping, one end-to-end job + replay view."""
import json
import math

import numpy as np
import pytest

from evaluation import metrics
from evaluation.replay_view import build_data
from evaluation.runner import (EXPERIMENTS, FROZEN, apply_setting, confusion, load_yaml, remap_point, rescore_dir,
                               run_job, site_config)
from evaluation.stats import fmt_ci, mean_ci, t975

def normalised_sha(p) -> str:
    """sha256[:12] of a file with CRLF -> LF, so frozen-config checks pass on Windows and Linux checkouts."""
    import hashlib
    from pathlib import Path
    return hashlib.sha256(Path(p).read_bytes().replace(b"\r\n", b"\n")).hexdigest()[:12]


L = 200.0


def ev_rows(eid, typ, t0, t1, s0, v=0.0, tick=0.5):
    """events.csv-style rows: event at s0 + v*(t - t0), active t0 <= t < t1."""
    return [{"t": t, "event_id": eid, "type": typ, "fence_s": (s0 + v * (t - t0)) % L}
            for t in np.arange(t0, t1, tick)]


# --- matching ------------------------------------------------------------------------------------
def test_event_tracks_ignores_weather_and_empty_positions():
    rows = ev_rows("w1", "walk_run", 10, 20, 50) + [{"t": 0, "event_id": "wind", "type": "wind", "fence_s": ""}]
    tr = metrics.event_tracks(rows)
    assert list(tr) == ["w1"] and tr["w1"]["start"] == 10.0 and len(tr["w1"]["t"]) == 20


def test_detection_latency_and_loc_error():
    truth = metrics.event_tracks(ev_rows("c", "climbing_cutting", 10, 40, 100))
    rows = [{"t": 9.0, "s": 100, "group": "early", "fix": True},      # before the event: false
            {"t": 14.0, "s": 106, "group": "A", "fix": True},         # matches, latency 4 s, error 6 m
            {"t": 15.0, "s": 103, "group": "A", "fix": True}]
    m = metrics.score(rows, truth, L, tol_m=20, grace_s=5, duration_s=3600)
    assert m["detection_rate"] == 1.0 and m["latency_mean_s"] == pytest.approx(4.0)
    assert m["loc_error_mean_m"] == pytest.approx(4.5)
    assert m["alarms"] == 2 and m["false_alarms"] == 1 and m["false_alarms_per_h"] == pytest.approx(1.0)


def test_tolerance_and_wraparound():
    truth = metrics.event_tracks(ev_rows("c", "digging", 0, 10, 195))
    near = [{"t": 5.0, "s": 5.0, "group": 1, "fix": True}]       # 10 m across s = 0
    far = [{"t": 5.0, "s": 30.0, "group": 1, "fix": True}]       # 35 m
    assert metrics.score(near, truth, L, 20, 5, 60)["detected_events"] == 1
    m = metrics.score(far, truth, L, 20, 5, 60)
    assert m["detected_events"] == 0 and m["false_alarms"] == 1


def test_grace_window_uses_position_at_last_active_tick():
    truth = metrics.event_tracks(ev_rows("w", "walk_run", 0, 10, 50, v=1.0))   # ends at s = 59.5, t = 9.5
    ok = [{"t": 13.0, "s": 59.0, "group": 1, "fix": True}]        # 3.5 s after the end: within grace
    late = [{"t": 16.0, "s": 59.0, "group": 1, "fix": True}]      # 6.5 s after: false
    assert metrics.score(ok, truth, L, 10, 5, 60)["detected_events"] == 1
    assert metrics.score(late, truth, L, 10, 5, 60)["false_alarms"] == 1


def test_group_counts_once_and_is_true_if_any_row_matches():
    truth = metrics.event_tracks(ev_rows("w", "walk_run", 0, 10, 50))
    rows = [{"t": 2.0, "s": 150, "group": "I1", "fix": True}, {"t": 3.0, "s": 52, "group": "I1", "fix": True},
            {"t": 4.0, "s": 150, "group": "I2", "fix": True}, {"t": 5.0, "s": 151, "group": "I2", "fix": True}]
    m = metrics.score(rows, truth, L, 10, 5, 3600)
    assert m["alarms"] == 2 and m["false_alarms"] == 1 and m["loc_error_mean_m"] == pytest.approx(2.0)


def test_closing_row_does_not_detect_a_later_event():
    """Phase 4 finding: an incident's closing row (old position, sent after the evidence stopped) must not be
    credited with an event that starts at the same spot after the evidence ended."""
    truth = metrics.event_tracks(ev_rows("climb", "climbing_cutting", 25, 55, 130)
                                 + ev_rows("inside", "walk_run", 55, 70, 131, v=1.4))
    inc = [{"t": 50, "incident_id": "I1", "confirmed": 1, "predicted": 0, "status": "update", "position_m": 128},
           {"t": 59.5, "incident_id": "I1", "confirmed": 1, "predicted": 0, "status": "closed", "position_m": 128}]
    m = metrics.score(metrics.incident_alarm_rows(inc), truth, L, 80, 5, 90)
    assert m["per_event"]["climb"]["latency_s"] == 25.0 and m["per_event"]["inside"]["latency_s"] is None


def test_carry_over_needs_new_support_after_the_window():
    """An incident open before an event starts (same spot) is credited only by a non-predicted row more than
    carry_s after the event start; then latency = its first matching row (continuous tracking keeps its latency)."""
    truth = metrics.event_tracks(ev_rows("climb", "climbing_cutting", 25, 55, 130)
                                 + ev_rows("inside", "walk_run", 55, 75, 131, v=1.4))
    base = [{"t": 50, "incident_id": "I1", "confirmed": 1, "predicted": 0, "status": "new", "position_m": 128,
             "suppressed_reason": ""},
            {"t": 57, "incident_id": "I1", "confirmed": 1, "predicted": 0, "status": "update", "position_m": 133,
             "suppressed_reason": ""}]
    m = metrics.score(metrics.incident_alarm_rows(base), truth, L, 80, 5, 90, carry_s=5)
    assert m["per_event"]["inside"]["latency_s"] is None and m["false_alarms"] == 0
    # ... unless the sensors heard the new event meanwhile: a walker alert at 56 s joined the open incident
    sup = metrics.support_times([{"t": "56.0", "source_event_id": "inside"}])
    m = metrics.score(metrics.incident_alarm_rows(base), truth, L, 80, 5, 90, carry_s=5, support=sup)
    assert m["per_event"]["inside"]["latency_s"] == pytest.approx(2.0)
    late_sup = metrics.support_times([{"t": "58.0", "source_event_id": "inside"}])   # after the only row: no credit
    assert metrics.score(metrics.incident_alarm_rows(base), truth, L, 80, 5, 90, carry_s=5, support=late_sup)[
        "per_event"]["inside"]["latency_s"] is None
    later = base + [{"t": 61, "incident_id": "I1", "confirmed": 1, "predicted": 0, "status": "update",
                     "position_m": 139, "suppressed_reason": ""}]
    m = metrics.score(metrics.incident_alarm_rows(later), truth, L, 80, 5, 90, carry_s=5)
    assert m["per_event"]["inside"]["latency_s"] == pytest.approx(2.0)
    pred = base + [{"t": 61, "incident_id": "I1", "confirmed": 1, "predicted": 1, "status": "update",
                    "position_m": 139, "suppressed_reason": ""}]
    assert metrics.score(metrics.incident_alarm_rows(pred), truth, L, 80, 5, 90, carry_s=5)[
        "per_event"]["inside"]["latency_s"] is None                # prediction alone is not new support
    new_inc = base + [{"t": 56, "incident_id": "I2", "confirmed": 1, "predicted": 0, "status": "new",
                       "position_m": 132, "suppressed_reason": ""}]
    assert metrics.score(metrics.incident_alarm_rows(new_inc), truth, L, 80, 5, 90, carry_s=5)[
        "per_event"]["inside"]["latency_s"] == pytest.approx(1.0)  # a new incident is always fresh


def test_support_times_from_alerts_and_telemetry_votes():
    alerts = [{"t": "3.0", "source_event_id": "w"}]
    ticks = [{"t": "1.0", "predicted_class": "walk_run", "confidence": "0.6", "dominant_source": "w"},
             {"t": "2.0", "predicted_class": "walk_run", "confidence": "0.4", "dominant_source": "w"},   # weak
             {"t": "2.5", "predicted_class": "normal_noise", "confidence": "0.9", "dominant_source": "w"},
             {"t": "4.0", "predicted_class": "", "confidence": "", "dominant_source": "w"}]                # offline
    assert metrics.support_times(alerts)["w"].tolist() == [3.0]
    assert metrics.support_times(alerts, ticks, 0.5)["w"].tolist() == [1.0, 3.0]


def test_watch_rows_include_unconfirmed_but_not_suppressed():
    inc = [{"t": 1, "incident_id": "I1", "confirmed": 0, "predicted": 0, "status": "new", "position_m": 5,
            "suppressed_reason": ""},
           {"t": 1, "incident_id": "I2", "confirmed": 0, "predicted": 0, "status": "new", "position_m": 50,
            "suppressed_reason": "environmental (weather)"},
           {"t": 2, "incident_id": "I3", "confirmed": 1, "predicted": 0, "status": "new", "position_m": 90,
            "suppressed_reason": ""}]
    assert {r["group"] for r in metrics.incident_alarm_rows(inc)} == {"I3"}
    assert {r["group"] for r in metrics.incident_alarm_rows(inc, watch=True)} == {"I1", "I3"}


def test_no_events_gives_undefined_detection():
    m = metrics.score([{"t": 1.0, "s": 0, "group": 0, "fix": True}], {}, L, 10, 5, 1800)
    assert m["detection_rate"] is None and m["latency_mean_s"] is None
    assert m["false_alarms"] == 1 and m["false_alarms_per_h"] == pytest.approx(2.0)


def test_raw_and_incident_rows():
    raw = metrics.raw_alarm_rows([{"t": "1.5", "node_id": "sim_02"}, {"t": "2.0", "node_id": "node_99"}],
                                 {"sim_02": 13.1})
    assert raw == [{"t": 1.5, "s": 13.1, "group": 0, "fix": True, "opened": 1.5, "predicted": False}]
    inc = [{"t": 1, "incident_id": "I1", "confirmed": 0, "predicted": 0, "status": "new", "position_m": 5},
           {"t": 2, "incident_id": "I1", "confirmed": 1, "predicted": 0, "status": "update", "position_m": 6},
           {"t": 3, "incident_id": "I1", "confirmed": "1", "predicted": "1", "status": "update", "position_m": 7},
           {"t": 4, "incident_id": "I1", "confirmed": 1, "predicted": 0, "status": "closed", "position_m": 7}]
    rows = metrics.incident_alarm_rows(inc)
    assert [r["t"] for r in rows] == [2.0, 3.0] and [r["fix"] for r in rows] == [True, False]   # closing row skipped
    assert metrics.count_incidents(inc) == 1


# --- confidence intervals -----------------------------------------------------------------------
def test_t_quantiles():
    assert t975(1) == pytest.approx(12.706) and t975(4) == pytest.approx(2.776)
    assert t975(49) == pytest.approx(2.010, abs=0.002)        # exact 2.0096
    assert t975(10_000) == pytest.approx(1.960, abs=0.001)
    assert t975(30) > t975(49) > t975(60)


def test_mean_ci():
    m, h, n = mean_ci([1, 2, 3, 4, 5])
    assert (m, n) == (3.0, 5) and h == pytest.approx(2.776 * math.sqrt(2.5) / math.sqrt(5))
    assert mean_ci([2, 2, 2])[1] == 0.0
    m, h, n = mean_ci([None, "", 4.0, float("nan")])
    assert (m, n) == (4.0, 1) and math.isnan(h)
    assert mean_ci([])[2] == 0 and fmt_ci(*mean_ci([])) == "-"
    assert fmt_ci(1.0, 0.25, 5) == "1.00 ± 0.25"


# --- settings and sites --------------------------------------------------------------------------
def test_confusion_rows_sum_to_one_and_default_unchanged():
    classes = ["normal_noise", "walk_run", "vehicle", "digging", "climbing_cutting"]
    for p in (0.6, 0.7, 0.8, 0.9):
        cm = confusion(p, classes)
        assert all(sum(r) == pytest.approx(1.0) and r[i] == p for i, r in enumerate(cm.values()))
    assert confusion(0.8, classes) == load_yaml(FROZEN)["classifier"]["confusion"]


def test_rectangle_site_keeps_relative_positions():
    base = load_yaml(FROZEN)
    rect = load_yaml(EXPERIMENTS)["sites"]["rect_100x60"]
    cfg, src, dst = site_config(base, rect)
    assert dst.length == pytest.approx(320.0) and cfg["world"]["real_nodes"] == []
    k = dst.length / src.length
    for a, b in zip(src.nodes, dst.nodes):
        assert b.s == pytest.approx(a.s * k, abs=0.05)
    assert dst.gate_s == pytest.approx(src.gate_s * k, abs=0.05)
    p = src.fence_offset_point(86.0, -4.0)                    # 4 m outside at s = 86
    q = np.array(remap_point(p, src, dst))
    s, d = dst.project(q)
    assert s == pytest.approx(86.0 * k, abs=0.1) and d == pytest.approx(4.0, abs=0.05)


def test_failed_nodes_setting_is_seeded_and_separate():
    base = load_yaml(FROZEN)
    cfg, _, _ = site_config(base, {})
    sc = {"duration": 60, "events": []}
    _, a = apply_setting("failed_nodes", 2, cfg, sc, 101, [5, 40])
    _, b = apply_setting("failed_nodes", 2, cfg, sc, 101, [5, 40])
    assert a["node_failures"] == b["node_failures"] and len({f["node"] for f in a["node_failures"]}) == 2
    assert all(5 <= f["at"] <= 40 for f in a["node_failures"]) and "node_failures" not in sc
    c2, _ = apply_setting("node_count", 12, cfg, sc, 101, [5, 40])
    assert c2["world"]["nodes"]["count"] == 12 and c2["world"]["nodes"]["spacing_m"] is None


# --- end to end ---------------------------------------------------------------------------------
def test_run_job_and_replay_view(tmp_path):
    exp = load_yaml(EXPERIMENTS)
    inline = {"tiny_climb": {"duration": 30, "events": [
        {"id": "climb", "type": "climbing_cutting", "start": 5, "duration": 15, "fence_s": 86}]}}
    job = {"exp": "T", "site": "dj_hostel", "site_spec": {}, "param": None, "value": None, "scenario": "tiny_climb",
           "seed": 101, "out_root": str(tmp_path), "inline": inline, "match": exp["match"],
           "failure_window": exp["failure_window_s"], "git": "test", "config_sha": "test"}
    r1 = run_job(job)
    r2 = run_job(job)
    assert r1 == r2                                            # reproducible
    assert set(r1["modes"]) == set(metrics.MODES) | set(metrics.WATCH_MODES)
    assert r1["modes"]["alerts_telemetry"]["detection_rate"] == 1.0
    assert r1["modes"]["raw"]["alarms"] == r1["raw_alerts"] > 0
    run = tmp_path / "T" / "runs" / "dj_hostel" / "base" / "tiny_climb" / "s101"
    assert json.loads((run / "result.json").read_text())["config_sha"] == "test"
    re = rescore_dir(run, "rescored", float(exp["match"]["carryover_s"]))                         # from the gzipped logs = same as in memory
    assert re["scoring_git"] == "rescored" and re["git"] == "test"
    for mode, m in r1["modes"].items():                       # layout is saved to 0.01 m: tiny float differences
        for k, v in m.items():
            assert re["modes"][mode][k] == (pytest.approx(v, abs=1e-3) if isinstance(v, float) else v)
    d = build_data(run)
    assert d["frames"] >= 60 and "climb" in d["actors"] and len(d["states"]) == 8
    assert any(row[7] == 1 for row in d["incidents"])         # a confirmed incident to show


# --- non-uniform weather (E2N) -------------------------------------------------------------------
def _nu_model(enabled=True, seed=3):
    from sim.events import Event
    from sim.signal import SignalModel
    from sim.world import World
    cfg = load_yaml(FROZEN)
    nu = dict(load_yaml(EXPERIMENTS)["experiments"]["E2N"]["sim_overrides"]["signal"]["environment"]["nonuniform"])
    nu["enabled"] = enabled
    cfg["signal"]["environment"]["nonuniform"] = nu
    w = World(cfg)
    return SignalModel(cfg, w, np.random.default_rng(seed)), Event("wind", "wind", 0.0, 1e9)


def test_nonuniform_weather_values_match_config_yaml():
    from pathlib import Path
    main = load_yaml(Path(FROZEN).parent.parent / "config.yaml")["signal"]["environment"]["nonuniform"]
    e2n = load_yaml(EXPERIMENTS)["experiments"]["E2N"]["sim_overrides"]["signal"]["environment"]["nonuniform"]
    assert main["enabled"] is False and e2n["enabled"] is True
    assert {k: v for k, v in main.items() if k != "enabled"} == {k: v for k, v in e2n.items() if k != "enabled"}


def test_nonuniform_off_keeps_uniform_random_stream():
    """Disabled (or absent) non-uniform block: the signal model draws exactly the same numbers as before."""
    from sim.signal import SignalModel
    from sim.world import World
    cfg = load_yaml(FROZEN)
    assert "nonuniform" not in cfg["signal"]["environment"]
    a, ev = _nu_model(enabled=False)
    b = SignalModel(cfg, World(cfg), np.random.default_rng(3))
    for t in np.arange(0, 20, 0.5):
        assert np.array_equal([x.snr_db for x in a.step(t, [ev])], [x.snr_db for x in b.step(t, [ev])])


def test_nonuniform_gusts_travel_and_shelter_is_normalised():
    m, ev = _nu_model()
    nu = m.nu
    assert nu.enabled and abs(np.mean(nu.shelter ** 2) - 1.0) < 1e-9 and nu.shelter.std() > 0
    far, near = int(np.argmax(nu.lag)), int(np.argmin(nu.lag))
    lag = int(nu.lag[far] - nu.lag[near])
    assert lag > 0
    seen = []
    for k in range(lag + 5):
        seen.append(nu.factor(ev, k * nu.dt) / nu.shelter)       # pure gust value per node
    for k in range(lag, lag + 5):                                 # the far node sees what the near node saw `lag` ticks ago
        assert seen[k][far] == pytest.approx(seen[k - lag][near])


def test_sim_overrides_only_simulation_and_marked_in_config_sha(tmp_path):
    from evaluation.run_all import build_jobs
    exp = load_yaml(EXPERIMENTS)
    jobs = build_jobs(exp, {"E2", "E2N"}, [101], tmp_path, "g", "abc")
    shas = {j["exp"]: j["config_sha"] for j in jobs}
    assert shas["E2"] == "abc" and shas["E2N"].startswith("abc+")
    bad = {**exp, "experiments": {"X": {"title": "x", "scenarios": ["quiet_30min"],
                                        "sim_overrides": {"correlator": {"incident": {}}}}}}
    with pytest.raises(ValueError):
        build_jobs(bad, None, [101], tmp_path, "g", "abc")


# --- Phase 4b: config v2 ------------------------------------------------------------------------
def test_config_v2_paths_and_only_correlator_weather_differs():
    from evaluation.run_all import out_root
    from evaluation.runner import EVAL_DIR, FROZEN_BY_VERSION, file_sha, load_yaml
    assert out_root("evaluation", False) == EVAL_DIR / "results"            # v1 paths unchanged
    assert out_root("tuning", False) == EVAL_DIR / "results_tuning"
    assert out_root("evaluation", False, "v2") == EVAL_DIR / "results_v2"
    assert out_root("tuning", True, "v2") == EVAL_DIR / "results_v2_tuning"
    assert normalised_sha(FROZEN_BY_VERSION["v1"]) == "25b0fe439d56"
    v1, v2 = (load_yaml(FROZEN_BY_VERSION[k]) for k in ("v1", "v2"))
    w2 = v2["correlator"]["weather"]
    assert {k: w2.pop(k) for k in ("baseline_window_s", "consistency_share")} == \
        {"baseline_window_s": 60.0, "consistency_share": 0.7}
    assert v1 == v2                                                          # nothing else differs


def test_tuning_weather_differs_from_e2n():
    from evaluation.runner import EXPERIMENTS, load_yaml
    from evaluation.tune_v2 import SEEDS, TUNE_WEATHER
    e2n = load_yaml(EXPERIMENTS)["experiments"]["E2N"]["sim_overrides"]["signal"]["environment"]["nonuniform"]
    for name in ("T1", "T2"):
        for k, v in TUNE_WEATHER[name].items():
            if k != "enabled":
                assert v != e2n[k], (name, k)
    assert max(SEEDS) <= 20   # tuning seeds only


def test_v1_vs_v2_comparison_table_from_result_files(tmp_path, monkeypatch):
    """Synthetic result.json files (not real runs): the table reads both folders, marks missing experiments n/a."""
    from evaluation import compare_v2
    from evaluation.runner import FROZEN_BY_VERSION, file_sha
    roots = {"v1": tmp_path / "results", "v2": tmp_path / "results_v2"}
    monkeypatch.setattr(compare_v2, "ROOTS", roots)
    for v, det in (("v1", 1), ("v2", 0)):
        for site in compare_v2.SITES:
            for seed in (101, 102):
                m = {"alarms": 2, "true_events": 1, "detected_events": det, "detection_rate": float(det),
                     "false_alarms": 1 - det, "false_alarms_per_h": 0.0, "latency_mean_s": 5.0 if det else None,
                     "loc_error_mean_m": 3.0, "incidents": 2,
                     "per_event": {"intruder1": {"type": "walk_run", "start": 0.0, "latency_s": 5.0 + seed - 101 if det else None}}}
                d = roots[v] / "E1" / "runs" / site / "base" / "intruder_walk_along_fence" / f"s{seed}"
                d.mkdir(parents=True)
                (d / "result.json").write_text(json.dumps({
                    "exp": "E1", "site": site, "param": None, "value": None, "scenario": "intruder_walk_along_fence",
                    "seed": seed, "git": f"abc{v}", "config_sha": file_sha(FROZEN_BY_VERSION[v]), "duration_s": 60,
                    "raw_alerts": 3, "scoring_git": f"abc{v}",
                    "modes": {k: m for k in ("raw", "alerts_only", "alerts_telemetry", "alerts_only_watch",
                                             "alerts_telemetry_watch")}}), encoding="utf-8")
    md = compare_v2.build_comparison([101, 102])
    assert f"v1: config {file_sha(FROZEN_BY_VERSION['v1'])}, simulated at git abcv1" in md and "simulated at git abcv2" in md
    line = next(l for l in md.splitlines() if l.startswith("| detection, confirmed"))
    assert [c.strip(" |") for c in line.split(" | ")[1:5]] == ["1.00 ± 0.00", "0.00 ± 0.00"] * 2
    med = next(l for l in md.splitlines() if l.startswith("| walker confirmation delay, median"))
    assert "5.5 (0 missed)" in med and "- (2 missed)" not in med
    assert "| E2N storm (wind + rain) | n/a | n/a | n/a | n/a |" in md


def test_confirmed_coverage_holds_and_loses():
    """Stress metric: share of a window with a confirmed incident near the event (state holds until the next row)."""
    from evaluation.compare_v2 import confirmed_coverage
    row = lambda t, inc, st, conf, s: {"t": t, "incident_id": inc, "status": st, "confirmed": conf, "position_m": s}  # noqa
    rows = [row(0, "I1", "new", "1", 100.0), row(50, "I1", "update", "0", 100.0),   # unconfirmed (suppressed) at 50
            row(70, "I1", "update", "1", 100.0), row(80, "I1", "closed", "1", 100.0),
            row(80, "I2", "new", "1", 300.0), row(99, "I2", "closed", "1", 300.0)]   # far away: does not count
    cov = confirmed_coverage(rows, 100.0, 0.0, 99.5, 320.0, 50.0)
    assert abs(cov - 0.6) < 1e-9               # [0, 50) and [70, 80): 60 s of the 100 s window
    assert confirmed_coverage(rows[:1], 100.0, 0.0, 10.0, 320.0, 50.0) == 1.0   # open, never closed
    assert confirmed_coverage([], 100.0, 0.0, 10.0, 320.0, 50.0) == 0.0


# --- Phase 5c: measured node classifier ---------------------------------------------------------
def _fake_measured(tmp_path, monkeypatch):
    """A synthetic matrix file (NOT the measured one): only the plumbing is tested here."""
    from evaluation import measured_confusion as mc
    classes = load_yaml(FROZEN)["classifier"]["classes"]
    cm = {c: [1.0 if j == (i + 1) % len(classes) else 0.0 for j in range(len(classes))] for i, c in enumerate(classes)}
    p = tmp_path / "measured_confusion.yaml"
    p.write_text(json.dumps({"classes": classes, "confusion": cm}), encoding="utf-8")   # JSON is valid YAML
    monkeypatch.setattr(mc, "OUT", p)
    return cm


def test_measured_classifier_paths_seeds_and_sha(tmp_path, monkeypatch):
    from evaluation.run_all import build_jobs, out_root, seeds_for
    from evaluation.runner import EVAL_DIR
    _fake_measured(tmp_path, monkeypatch)
    exp = load_yaml(EXPERIMENTS)
    assert seeds_for(exp, "new", False) == list(range(151, 201))
    assert out_root("evaluation", False, "v1", "assumed") == EVAL_DIR / "results"          # unchanged
    assert out_root("new", False, "v1", "assumed") == EVAL_DIR / "results_new"
    assert out_root("new", False, "v2", "measured") == EVAL_DIR / "results_v2_new_measured"
    jobs = build_jobs(exp, {"E1", "E2N", "E5"}, [151], tmp_path, "g", "abc", classifier="measured")
    assert all(j["classifier"] == "measured" and j["config_sha"].startswith("abc+cm") for j in jobs)
    assert any(j["scenario"] == "storm_stationary_cutter_midway" for j in jobs)           # stress included
    assert {j["config_sha"] for j in build_jobs(exp, {"E1"}, [151], tmp_path, "g", "abc")} == {"abc"}
    with pytest.raises(ValueError):
        build_jobs(exp, {"E4"}, [151], tmp_path, "g", "abc", classifier="measured")


def test_measured_classifier_replaces_only_the_confusion_matrix(tmp_path, monkeypatch):
    cm = _fake_measured(tmp_path, monkeypatch)
    exp = load_yaml(EXPERIMENTS)
    inline = {"tiny_climb": {"duration": 20, "events": [
        {"id": "climb", "type": "climbing_cutting", "start": 2, "duration": 15, "fence_s": 86}]}}
    job = {"exp": "T", "site": "dj_hostel", "site_spec": {}, "param": None, "value": None, "scenario": "tiny_climb",
           "seed": 151, "out_root": str(tmp_path / "o"), "inline": inline, "match": exp["match"],
           "failure_window": exp["failure_window_s"], "git": "t", "config_sha": "t", "classifier": "measured"}
    r = run_job(job)
    assert r["classifier"] == "measured"
    import gzip, csv
    run = tmp_path / "o" / "T" / "runs" / "dj_hostel" / "base" / "tiny_climb" / "s151"
    with gzip.open(run / "ticks.csv.gz", "rt", encoding="utf-8") as f:
        preds = {row["predicted_class"] for row in csv.DictReader(f)
                 if row["classifier_input"] == "climbing_cutting" and row["detected"] in ("True", "1")}
    classes = load_yaml(FROZEN)["classifier"]["classes"]
    assert preds == {classes[(classes.index("climbing_cutting") + 1) % len(classes)]}       # the fake matrix's choice
    assert json.loads((run / "meta.json").read_text())["classifier"] == "measured"


# --- Phase 4c: correlator config v3 ---------------------------------------------------------------
def test_config_v3_only_adds_baseline_freeze_and_v1_v2_unchanged():
    from evaluation.run_all import out_root, seeds_for
    from evaluation.runner import EVAL_DIR, FROZEN_BY_VERSION, file_sha
    assert normalised_sha(FROZEN_BY_VERSION["v1"]) == "25b0fe439d56"
    assert normalised_sha(FROZEN_BY_VERSION["v2"]) == "8c575d280883"
    v1, v3 = (load_yaml(FROZEN_BY_VERSION[k]) for k in ("v1", "v3"))
    w3 = v3["correlator"]["weather"]
    assert {k: w3.pop(k) for k in ("baseline_window_s", "baseline_freeze_s")} == \
        {"baseline_window_s": 60.0, "baseline_freeze_s": 300.0}
    assert v1 == v3                                                           # nothing else differs
    exp = load_yaml(EXPERIMENTS)
    assert seeds_for(exp, "v3eval", False) == list(range(201, 251))
    assert out_root("v3eval", False, "v3", "measured") == EVAL_DIR / "results_v3_v3eval_measured"
    assert out_root("v3eval", False, "v1", "assumed") == EVAL_DIR / "results_v3eval"


def test_tune_v3_constraints_follow_the_declared_rule():
    from evaluation import tune_v3 as T
    sites = T.SITES
    ref = {f"{k}|{s}": v for s in sites for k, v in
           {"det": 0.90, "watch": 0.96, "walk": 10.0, "lost_node": 0.0, "lost_mid": 0.38, "veh": 0.35,
            "guard": 1.0}.items()}
    ok = dict(ref, **{"det|rect_100x60": 0.88, "walk|dj_hostel": 11.5, "lost_mid|rect_100x60": 0.43})
    bad = dict(ref, **{"det|rect_100x60": 0.87, "lost_mid|rect_100x60": 0.44, "veh|dj_hostel": 0.36})
    S = {"v1": ref, "ok": ok, "bad": bad}
    assert T.check(S, "ok", "v1") == []
    assert set(T.check(S, "bad", "v1")) == {"det re", "lost_mid re", "veh dj"}
    assert T.check(S, "ok", "v1", T.ASSUMED_SLACK) == ["walk dj", "lost_mid re"]       # assumed: 0.02 slack on all
    assert max(T.SEEDS) <= 20 and T.TUNE_WEATHER is __import__("evaluation.tune_v2").tune_v2.TUNE_WEATHER
