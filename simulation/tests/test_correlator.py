"""Correlator tests: synthetic MQTT messages on the fixed test rectangle (tests/geometry.py: sim_02..sim_09 at s = 20, 60, ..., 300 m,
node_01 at s = 40 m, spacing 40 m, perimeter 320 m). Scenario tests at the end use the real config
(geo.active_site). No broker needed."""
import copy
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
import yaml

SIM_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(SIM_DIR))

from correlator.engine import REQUIRED_KEYS, Correlator  # noqa: E402
from correlator.nodes import NodeMap  # noqa: E402
from correlator.replay import replay  # noqa: E402
from sim.engine import Simulation, run_headless  # noqa: E402
from geometry import rect_cfg  # noqa: E402

REAL_CFG = yaml.safe_load(open(SIM_DIR / "config.yaml", encoding="utf-8"))   # scenario runs
CFG = rect_cfg(REAL_CFG)   # synthetic-message logic tests
T0 = datetime(2026, 1, 1, tzinfo=timezone.utc)
SIM_NODES = [f"sim_{i:02d}" for i in range(2, 10)]


def clock(t):
    return (T0 + timedelta(seconds=t)).isoformat()


class Feed:
    """Drives a Correlator like the replay does: messages, then advance() on the 0.5 s grid."""

    def __init__(self, cfg=None, online=SIM_NODES):
        self.cfg = copy.deepcopy(cfg or CFG)
        self.nodes = NodeMap.from_config(self.cfg)
        self.cor = Correlator(self.cfg, self.nodes, clock)
        self.out = []
        self.t = 0.0
        for n in online:
            self.cor.on_message(0.0, f"sentrymesh/{n}/status", "online")

    def alert(self, node, cls, conf, verified=False):
        self.cor.on_message(self.t, f"sentrymesh/{node}/alert", json.dumps(
            {"node_id": node, "timestamp": clock(self.t), "class": cls, "confidence": conf, "verified": verified}))

    def tel(self, node, level, cls="normal_noise", conf=None, floor=0.0):
        self.cor.on_message(self.t, f"sentrymesh/{node}/telemetry", json.dumps(
            {"node_id": node, "timestamp": clock(self.t), "vib_level": level, "aud_level": level - 3,
             "noise_floor": floor, "top_class": cls, "top_conf": conf}))

    def status(self, node, st):
        self.cor.on_message(self.t, f"sentrymesh/{node}/status", st)

    def step(self, quiet_level=0.5):
        """Background telemetry for nodes that got none this tick, then advance."""
        got = {m.node_id for tm, m in self.cor.pending if tm == self.t and hasattr(m, "vib_level")}
        for n in SIM_NODES:
            if n not in got and self.nodes.nodes[n].state == "online":
                self.tel(n, quiet_level)
        self.out += self.cor.advance(self.t)
        self.t = round(self.t + 0.5, 6)

    def finish(self):
        self.out += self.cor.finish(self.t)
        return self.out

    def published(self):
        return [e["msg"] for e in self.out if e["publish"]]


# --- localisation ---------------------------------------------------------------------------------
def test_localisation_weighted_by_level_between_two_nodes():
    f = Feed()
    for _ in range(4):
        f.alert("sim_05", "climbing_cutting", 0.9)   # s = 140
        f.tel("sim_05", 20.0, "climbing_cutting", 0.9)   # power excess 99
        f.tel("sim_06", 10.0)                             # s = 180, power excess 9 (level-only)
        f.step()
    inc = f.cor.incidents[0]
    assert inc.position == pytest.approx(140 + 40 * 9 / (99 + 9), abs=0.01)
    x, y = f.nodes.xy(inc.position)
    assert (x, y) == pytest.approx((100.0, 40 + (inc.position - 140)))   # east side, x = 100


def test_localisation_wraps_around_perimeter_start():
    f = Feed()
    for _ in range(3):
        f.alert("sim_09", "digging", 0.9)          # s = 300
        f.tel("sim_09", 15.0, "digging", 0.9)
        f.tel("sim_02", 15.0, "digging", 0.9)      # s = 20 (40 m away across s = 0)
        f.step()
    assert f.nodes.arc_dist(f.cor.incidents[0].position, 0.0) < 0.5   # midway between 300 and 20 = s 0 (= 320)


def test_alerts_only_localisation_uses_confidence():
    cfg = copy.deepcopy(CFG)
    cfg["correlator"]["use_telemetry"] = False
    f = Feed(cfg)
    f.alert("sim_03", "climbing_cutting", 0.9)   # s = 60
    f.alert("sim_04", "climbing_cutting", 0.3)   # s = 100
    f.step()
    assert f.cor.incidents[0].position == pytest.approx(60 + 40 * 0.3 / 1.2)


# --- tracking -------------------------------------------------------------------------------------
def walk(f, nodes_times, cls="walk_run"):
    """Alerts (two per node, 3 s apart) at the given (node, t) pairs."""
    events = sorted([(t, n) for n, t0 in nodes_times for t in (t0, t0 + 3)])
    end = events[-1][0] + 30
    while f.t <= end:
        for t, n in events:
            if abs(t - f.t) < 1e-9:
                f.alert(n, cls, 0.7)
                f.tel(n, 9.0, cls, 0.7)
        f.step()


def test_plausible_movement_links_into_one_track():
    f = Feed()
    walk(f, [("sim_02", 5), ("sim_03", 33), ("sim_04", 61)])   # 40 m per 28 s = 1.4 m/s
    tracks = {m["track_id"] for m in f.published()}
    assert len(f.cor.incidents) == 3 and len(tracks) == 1
    last = [m for m in f.published() if m["status"] != "closed"][-1]
    assert last["class"] == "walk_run" and last["direction"] == "+s"
    assert last["speed_mps"] == pytest.approx(1.43, abs=0.15)
    assert last["confirmed"]   # neighbouring nodes along the track


def test_too_fast_movement_starts_a_new_track():
    f = Feed()
    walk(f, [("sim_02", 5), ("sim_06", 10)])   # 160 m in 5 s: impossible on foot
    assert len(f.cor.tracker.tracks) == 2


def test_single_weak_alert_is_unconfirmed_and_not_published():
    f = Feed()
    f.alert("sim_04", "walk_run", 0.6)
    for _ in range(20):
        f.step()
    f.finish()
    assert f.out and not f.published()
    assert all(not e["msg"]["confirmed"] for e in f.out)


def test_repeated_confident_alerts_confirm_alone():
    f = Feed()
    for k in range(10):
        if k % 6 == 0:
            f.alert("sim_05", "climbing_cutting", 0.9)
        f.step()
    pub = f.published()
    assert pub and pub[-1]["confirmed"] and pub[0]["status"] == "new"


# --- weather --------------------------------------------------------------------------------------
def storm_tick(f, base=6.0, extra=None):
    for i, n in enumerate(SIM_NODES):
        lv = base + 0.3 * (i % 3)
        if extra and n in extra:
            f.tel(n, extra[n][0], extra[n][1], extra[n][2])
        else:
            f.tel(n, lv)


def test_weather_suppresses_storm_detections():
    f = Feed()
    for k in range(60):
        storm_tick(f)
        if k in (20, 26):
            f.alert("sim_04", "walk_run", 0.55)
            f.alert("sim_05", "walk_run", 0.6)
        f.step()
    f.finish()
    assert f.cor.weather.periods and f.cor.weather.periods[0][0] <= 5
    assert not any(e["msg"]["confirmed"] for e in f.out)
    sup = [m for m in f.published() if m["suppressed_reason"]]
    assert sup and sup[0]["suppressed_reason"] == "environmental (weather)"


def test_local_peak_during_storm_is_still_raised():
    f = Feed()
    for k in range(40):
        peak = {"sim_05": (24.0, "climbing_cutting", 0.92)} if k >= 20 else None
        storm_tick(f, extra=peak)
        if k in (20, 27):
            f.alert("sim_05", "climbing_cutting", 0.9)
        f.step()
    assert f.cor.weather.active
    pub = f.published()
    assert pub and pub[-1]["confirmed"] and not pub[-1]["suppressed_reason"]
    assert pub[-1]["class"] == "climbing_cutting"


# --- config v2 (Phase 4b): own-baseline peak test + class consistency in weather -------------------
def v2_cfg(**weather):
    """CFG (config.yaml, which carries v3) set to v2 explicitly (v3's freeze off); v2_cfg(off) = v1 behaviour."""
    cfg = copy.deepcopy(CFG)
    cfg["correlator"]["weather"].update({"baseline_window_s": 60.0, "consistency_share": 0.7,
                                         "baseline_freeze_s": None})
    cfg["correlator"]["weather"].update(weather)
    return cfg


V1 = v2_cfg(baseline_window_s=None, consistency_share=None)


def test_v1_config_keeps_v2_switches_off():
    import hashlib
    frozen = SIM_DIR / "evaluation" / "frozen_config.yaml"
    # v1 untouched; hash with CRLF normalised to LF so it is the same on Windows and Linux checkouts
    assert hashlib.sha256(frozen.read_bytes().replace(b"\r\n", b"\n")).hexdigest()[:12] == "25b0fe439d56"
    v1 = yaml.safe_load(open(frozen, encoding="utf-8"))["correlator"]["weather"]
    assert "baseline_window_s" not in v1 and "consistency_share" not in v1
    f = Feed(rect_cfg(yaml.safe_load(open(frozen, encoding="utf-8"))))
    assert f.cor.consistency_share is None and f.cor.weather.baseline_window is None
    v2 = yaml.safe_load(open(SIM_DIR / "evaluation" / "frozen_config_v2.yaml", encoding="utf-8"))
    assert v2["correlator"]["weather"]["consistency_share"] == 0.7
    assert v2["correlator"]["weather"]["baseline_window_s"] == 60.0


def test_exposed_node_is_a_peak_in_v1_but_not_over_its_own_baseline():
    """A node that is always 8 dB louder in the storm (exposed) passes v1's local-peak test; v2 compares rises."""
    exposed = {"sim_05": (14.0, "normal_noise", None)}
    for cfg, expect in ((V1, True), (v2_cfg(), False)):
        f = Feed(cfg)
        for _ in range(60):
            storm_tick(f, extra=exposed)
            f.step()
        assert f.cor.weather.active
        assert f.cor.weather.is_local_peak("sim_05", f.t - 0.5) is expect


@pytest.mark.parametrize("cfg", [V1, v2_cfg()], ids=["v1", "v2"])
def test_intruder_in_storm_is_confirmed_in_v1_and_v2(cfg):
    """Sudden rise at one node with one consistent class: still raised and confirmed with the v2 switches on."""
    f = Feed(cfg)
    for k in range(40):
        peak = {"sim_05": (24.0, "climbing_cutting", 0.92)} if k >= 20 else None
        storm_tick(f, extra=peak)
        if k in (20, 27):
            f.alert("sim_05", "climbing_cutting", 0.9)
        f.step()
    pub = f.published()
    assert pub and pub[-1]["confirmed"] and pub[-1]["class"] == "climbing_cutting"


def test_scattered_classes_in_weather_are_not_confirmed_with_consistency():
    """A loud node in a storm whose class keeps changing (weather misclassification) confirms in v1 (repeat rule:
    confident alerts of any class) but not with consistency_share: no class holds 70% of the class score."""
    classes = ["vehicle", "digging", "walk_run", "climbing_cutting"]
    for cfg, expect in ((V1, True), (v2_cfg(baseline_window_s=None), False)):
        f = Feed(cfg)
        for k in range(40):
            c = classes[(k // 2) % 4]
            storm_tick(f, extra={"sim_05": (24.0, c, 0.8)} if k >= 20 else None)
            if k >= 20 and k % 3 == 0:
                f.alert("sim_05", c, 0.8)
            f.step()
        f.finish()
        assert f.cor.weather.active
        assert any(e["msg"]["confirmed"] for e in f.out) is expect
        if not expect:
            assert any(m["suppressed_reason"] == "environmental (weather)" for m in f.published())


# --- node failure / coverage gap ------------------------------------------------------------------
def test_track_survives_offline_node_with_coverage_gap_flag():
    f = Feed()
    events = [(t, n) for n, t0 in (("sim_04", 5), ("sim_05", 33)) for t in (t0, t0 + 3)]
    events += [(t, "sim_07") for t in (89, 92)]   # after the 56 s gap where sim_06 would have heard it
    while f.t <= 130:
        if f.t == 20:
            f.status("sim_06", "offline")
        for t, n in events:
            if abs(t - f.t) < 1e-9:
                f.alert(n, "walk_run", 0.7)
                f.tel(n, 9.0, "walk_run", 0.7)
        f.step()
    f.finish()
    assert len(f.cor.tracker.tracks) == 1
    pub = f.published()
    assert any(m["predicted"] and "coverage_gap:sim_06" in m["flags"] for m in pub)
    assert "sim_07" in pub[-1]["nodes"] and "coverage_gap:sim_06" in pub[-1]["flags"]
    pred = [m["position_m"] for m in pub if m["predicted"]]
    assert pred == sorted(pred) and 140 < pred[-1] < 230     # prediction moves forward through the gap


def test_no_gap_flag_when_next_node_online():
    f = Feed()
    walk(f, [("sim_04", 5), ("sim_05", 33)])
    assert not any(m["flags"] for m in f.published())


# --- CCTV + JSON shape ----------------------------------------------------------------------------
def test_incident_json_shape_and_cctv_reason():
    f = Feed()
    for k in range(10):
        if k % 6 == 0:
            f.alert("sim_03", "climbing_cutting", 0.9, verified=(k == 6))
        f.step()
    f.finish()
    pub = f.published()
    for m in pub:
        for k in REQUIRED_KEYS:
            assert k in m
        json.dumps(m)
        assert m["status"] in ("new", "update", "closed")
        assert isinstance(m["nodes"], list) and isinstance(m["confidence"], float)
        assert isinstance(m["position_m"], float) and isinstance(m["x"], float) and isinstance(m["y"], float)
        assert isinstance(m["verified"], bool) and isinstance(m["confirmed"], bool)
        datetime.fromisoformat(m["timestamp"])
    assert pub[-1]["status"] == "closed" and pub[-1]["verified"]
    assert pub[-1]["verification"] == "cctv (sim_03)"
    assert f.out[0]["msg"]["verification"] == "unverified (sensors only)"   # before the verified alert


def test_real_node_01_is_placed_and_accepted():
    f = Feed(online=SIM_NODES + ["node_01"])
    assert f.nodes.s_of("node_01") == pytest.approx(40.0)
    for k in range(8):
        if k % 6 == 0:
            f.alert("node_01", "climbing_cutting", 0.9)
        f.step()
    assert f.published() and f.published()[-1]["nodes"] == ["node_01"]


def test_unknown_node_and_bad_payload_are_ignored():
    f = Feed()
    f.cor.on_message(0.0, "sentrymesh/sim_99/alert", "{}")
    f.cor.on_message(0.0, "sentrymesh/sim_02/alert", "not json")
    f.cor.on_message(0.0, "sentrymesh/system/incident", "{}")
    f.step()
    assert f.cor.stats["unknown_node_messages"] == 1 and f.cor.stats["bad_messages"] == 1


# --- simulator telemetry + replay -----------------------------------------------------------------
def _scenario(name):
    return yaml.safe_load(open(SIM_DIR / "scenarios" / f"{name}.yaml", encoding="utf-8"))


def _clock_dt(t):
    return T0 + timedelta(seconds=t)


def test_sim_telemetry_shape_and_flag():
    steps = run_headless(REAL_CFG, _scenario("intruder_climb_at_one_point"), 1, _clock_dt)
    tel = [json.loads(m["payload"]) for s in steps for m in s.messages if m["topic"].endswith("/telemetry")]
    assert len(tel) == 8 * len(steps)
    assert set(tel[0]) == {"node_id", "timestamp", "vib_level", "aud_level", "noise_floor", "top_class", "top_conf"}
    assert any(d["top_class"] == "climbing_cutting" for d in tel)
    off = copy.deepcopy(REAL_CFG)
    off["telemetry"]["enabled"] = False
    steps = run_headless(off, _scenario("intruder_climb_at_one_point"), 1, _clock_dt)
    assert not any(m["topic"].endswith("/telemetry") for s in steps for m in s.messages)
    assert any(m["topic"].endswith("/status") for m in steps[0].messages)


def _write_run(tmp_path, name, seed=1):
    import csv
    sim = Simulation(REAL_CFG, _scenario(name), seed)
    sim.start(_clock_dt(0))
    with open(tmp_path / "messages.csv", "w", newline="", encoding="utf-8") as fm, \
            open(tmp_path / "events.csv", "w", newline="", encoding="utf-8") as fe, \
            open(tmp_path / "alerts.csv", "w", newline="", encoding="utf-8") as fa:
        wm = csv.DictWriter(fm, ["t", "timestamp", "topic", "payload"])
        we = csv.DictWriter(fe, ["t", "timestamp", "event_id", "type", "strength", "x", "y", "fence_s", "fence_dist_m"])
        wa = csv.DictWriter(fa, ["t", "node_id"], extrasaction="ignore")
        for w in (wm, we, wa):
            w.writeheader()
        while not sim.done():
            r = sim.step(_clock_dt(sim.t))
            wm.writerows(r.messages)
            we.writerows(r.events)
            wa.writerows(r.alerts)
    with open(tmp_path / "config_used.yaml", "w", encoding="utf-8") as f:
        yaml.safe_dump(sim.cfg, f)
    (tmp_path / "meta.json").write_text(json.dumps({"start_utc": T0.isoformat()}))


def test_replay_is_deterministic_and_climb_is_one_confirmed_incident(tmp_path):
    from correlator.score import score_run
    _write_run(tmp_path, "intruder_climb_at_one_point")
    replay(tmp_path)
    a = (tmp_path / "incidents.csv").read_text()
    replay(tmp_path)
    assert (tmp_path / "incidents.csv").read_text() == a
    r = score_run(tmp_path)
    assert r["confirmed_incidents"] == 1 and r["false_confirmed_incidents"] == 0
    spacing = NodeMap.from_config(REAL_CFG).spacing
    assert r["loc_error_mean_m"] < spacing / 2   # half a node spacing


def test_live_summary_reads_session(tmp_path, capsys):
    import csv
    import json
    from correlator import live_summary
    from correlator.output import INCIDENT_COLS
    with open(tmp_path / "messages.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["t", "timestamp", "topic", "payload"])
        for i in range(10):
            tel = {"node_id": "node_01", "timestamp": "x", "vib_level": -40.0, "aud_level": -40.0 + i,
                   "noise_floor": -40.0, "top_class": "walk_run" if i > 7 else "normal_noise",
                   "top_conf": 0.9 if i > 7 else None}
            w.writerow([i * 0.5, "x", "sentrymesh/node_01/telemetry", json.dumps(tel)])
            w.writerow([i * 0.5, "x", "sentrymesh/sim_02/telemetry", json.dumps({**tel, "node_id": "sim_02"})])
        w.writerow([4.5, "x", "sentrymesh/node_01/alert", json.dumps(
            {"node_id": "node_01", "timestamp": "x", "class": "walk_run", "confidence": 0.9, "verified": False})])
    with open(tmp_path / "incidents.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, INCIDENT_COLS)
        w.writeheader()
        w.writerow({**{k: "" for k in INCIDENT_COLS}, "t": 4.5, "incident_id": "INC-1", "class": "walk_run",
                    "position_m": 26.3, "nodes": "node_01;sim_02", "confirmed": "1"})
    live_summary.main([str(tmp_path)])
    out = capsys.readouterr().out
    assert "node_01 telemetry: 10 messages" in out and "'walk_run': 2" in out
    assert "node_01 alerts: 1" in out and "INC-1" in out and "CONFIRMED" in out


# --- config v3 (Phase 4c) switches: baseline percentile / freeze, class-specific consistency, source window -----
WCS = {"walk_run": 0.1008, "vehicle": 0.4034, "digging": 0.1765, "climbing_cutting": 0.3193}


def _stationary(cfg, seconds=160):
    """Storm; from t=60 s sim_05 is 18 dB louder with a steady class (a stationary cutter), alerting every 3 s."""
    f = Feed(cfg)
    for k in range(int(seconds * 2)):
        on = k >= 120
        storm_tick(f, extra={"sim_05": (24.0, "climbing_cutting", 0.8)} if on else None)
        if on and k % 6 == 0:
            f.alert("sim_05", "climbing_cutting", 0.8)
        f.step()
    return f


@pytest.mark.parametrize("extra, absorbed", [({}, True), ({"baseline_freeze_s": 300.0}, False),
                                             ({"baseline_percentile": 10.0, "baseline_window_s": 300.0}, False)],
                         ids=["v2 median", "freeze", "p10 over 300 s"])
def test_stationary_source_absorbed_by_median_but_not_by_freeze_or_low_percentile(extra, absorbed):
    f = _stationary(v2_cfg(**extra))
    rise = f.cor.weather.peak_levels(f.t - 0.5)["sim_05"]
    assert (rise < 3.0) is absorbed, rise


def test_class_specific_consistency_lets_a_50pct_walker_confirm_in_weather():
    """Walker heard as walk_run on ~50% of class votes (a ~50%-accurate node): fails share 0.7, passes walk's
    weather share (0.10) + margin 0.15."""
    classes = ["walk_run", "vehicle", "walk_run", "digging", "walk_run", "climbing_cutting"]
    for cfg, expect in ((v2_cfg(baseline_window_s=None), False),
                        (v2_cfg(baseline_window_s=None, consistency_share=None, consistency_margin=0.15,
                                weather_class_share=WCS), True)):
        f = Feed(cfg)
        for k in range(40):
            c = classes[k % len(classes)]
            storm_tick(f, extra={"sim_05": (24.0, c, 0.8)} if k >= 20 else None)
            if k >= 20 and k % 3 == 0:
                f.alert("sim_05", c, 0.8)
            f.step()
        f.finish()
        assert f.cor.weather.active
        assert any(e["msg"]["confirmed"] for e in f.out) is expect


def test_margin_needs_weather_class_share():
    with pytest.raises(ValueError):
        Feed(v2_cfg(consistency_margin=0.15))


def test_source_window_tells_a_scattered_vehicle_from_weather():
    """All nodes raised; at each tick only 2 nodes say 'vehicle' (never the 3 the per-tick rule needs), but every
    node says it on 1/4 of its ticks: weather for v1/v2, a real source with source_window_s."""
    for cfg, expect_weather in ((v2_cfg(), True), (v2_cfg(source_window_s=5.0, source_min_share=0.2), False)):
        f = Feed(cfg)
        for k in range(40):
            extra = {n: (6.0, "vehicle", 0.6) for i, n in enumerate(SIM_NODES) if (k + i) % 4 == 0}
            storm_tick(f, extra=extra)
            f.step()
        assert f.cor.weather.active is expect_weather


def test_live_config_correlator_is_frozen_v3():
    frozen = SIM_DIR / "evaluation" / "frozen_config_v3.yaml"
    live = yaml.safe_load(open(SIM_DIR / "config.yaml", encoding="utf-8"))["correlator"]
    assert live == yaml.safe_load(open(frozen, encoding="utf-8"))["correlator"]
