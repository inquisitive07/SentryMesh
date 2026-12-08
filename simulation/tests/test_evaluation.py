"""Phase 4: evaluation metrics (matching, false alarms, CI), site mapping, one end-to-end job + replay view."""
import json
import math

import numpy as np
import pytest

from evaluation import metrics
from evaluation.replay_view import build_data
from evaluation.runner import (EXPERIMENTS, FROZEN, apply_setting, confusion, load_yaml, remap_point, run_job,
                               site_config)
from evaluation.stats import fmt_ci, mean_ci, t975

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


def test_no_events_gives_undefined_detection():
    m = metrics.score([{"t": 1.0, "s": 0, "group": 0, "fix": True}], {}, L, 10, 5, 1800)
    assert m["detection_rate"] is None and m["latency_mean_s"] is None
    assert m["false_alarms"] == 1 and m["false_alarms_per_h"] == pytest.approx(2.0)


def test_raw_and_incident_rows():
    raw = metrics.raw_alarm_rows([{"t": "1.5", "node_id": "sim_02"}, {"t": "2.0", "node_id": "node_99"}],
                                 {"sim_02": 13.1})
    assert raw == [{"t": 1.5, "s": 13.1, "group": 0, "fix": True}]
    inc = [{"t": 1, "incident_id": "I1", "confirmed": 0, "predicted": 0, "status": "new", "position_m": 5},
           {"t": 2, "incident_id": "I1", "confirmed": 1, "predicted": 0, "status": "update", "position_m": 6},
           {"t": 3, "incident_id": "I1", "confirmed": "1", "predicted": "1", "status": "update", "position_m": 7},
           {"t": 4, "incident_id": "I1", "confirmed": 1, "predicted": 0, "status": "closed", "position_m": 7}]
    rows = metrics.incident_alarm_rows(inc)
    assert [r["t"] for r in rows] == [2.0, 3.0, 4.0] and [r["fix"] for r in rows] == [True, False, False]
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
    assert set(r1["modes"]) == set(metrics.MODES)
    assert r1["modes"]["alerts_telemetry"]["detection_rate"] == 1.0
    assert r1["modes"]["raw"]["alarms"] == r1["raw_alerts"] > 0
    run = tmp_path / "T" / "runs" / "dj_hostel" / "base" / "tiny_climb" / "s101"
    assert json.loads((run / "result.json").read_text())["config_sha"] == "test"
    d = build_data(run)
    assert d["frames"] >= 60 and "climb" in d["actors"] and len(d["states"]) == 8
    assert any(row[7] == 1 for row in d["incidents"])         # a confirmed incident to show
