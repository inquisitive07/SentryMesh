import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pytest
import yaml

SIM_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(SIM_DIR))

from sim.engine import Simulation, run_headless  # noqa: E402
from sim.node import AlertGate  # noqa: E402
from sim.signal import attenuation  # noqa: E402
from sim.world import World  # noqa: E402
from geometry import rect_cfg  # noqa: E402

CFG = yaml.safe_load(open(SIM_DIR / "config.yaml", encoding="utf-8"))
T0 = datetime(2026, 1, 1, tzinfo=timezone.utc)


def clock(t):
    return T0 + timedelta(seconds=t)


def scenario(name):
    return yaml.safe_load(open(SIM_DIR / "scenarios" / f"{name}.yaml", encoding="utf-8"))


# --- attenuation --------------------------------------------------------------------------------
@pytest.mark.parametrize("channel", ["vibration", "acoustic"])
def test_attenuation_monotonic_decrease(channel):
    p = CFG["signal"]["attenuation"][channel]
    d = np.linspace(0, 300, 3001)
    a = attenuation(d, **p)
    assert np.all(np.diff(a) <= 0)
    assert np.all(np.diff(a[d > p["d0"]]) < 0)  # strictly decreasing past d0
    assert a[0] == pytest.approx(1.0)


def test_vibration_fades_faster_than_sound():
    att = CFG["signal"]["attenuation"]
    for d in (5, 20, 50):
        assert attenuation(d, **att["vibration"]) < attenuation(d, **att["acoustic"])


# --- world --------------------------------------------------------------------------------------
def test_world_layout_on_test_rectangle():
    w = World(rect_cfg(CFG))
    assert w.length == pytest.approx(320)
    assert [n.node_id for n in w.nodes] == [f"sim_{i:02d}" for i in range(2, 10)]
    assert np.allclose(w.gate_xy, [50, 0])
    s, dist = w.project([30, 5])
    assert s == pytest.approx(30) and dist == pytest.approx(5)
    assert w.distances(w.nodes[0].xy)[0] == pytest.approx(0)


# --- gate ---------------------------------------------------------------------------------------
def test_gate_needs_two_consecutive_same_class():
    g = AlertGate(0.5, 2, 3.0)
    assert not g.update(0.0, "digging", 0.9)
    assert g.update(0.5, "digging", 0.9)


def test_gate_class_change_resets_streak():
    g = AlertGate(0.5, 2, 3.0)
    assert not g.update(0.0, "digging", 0.9)
    assert not g.update(0.5, "walk_run", 0.9)
    assert g.update(1.0, "walk_run", 0.9)


def test_gate_low_confidence_and_noise_never_alert():
    g = AlertGate(0.5, 2, 3.0)
    for i in range(10):
        assert not g.update(i * 0.5, "vehicle", 0.49)
    for i in range(10):
        assert not g.update(10 + i * 0.5, "normal_noise", 0.99)
    assert not g.update(20.0, "vehicle", 0.9)
    assert not g.update(20.5, "vehicle", None)


def test_gate_cooldown_per_class():
    g = AlertGate(0.5, 2, 3.0)
    g.update(0.0, "digging", 0.9)
    assert g.update(0.5, "digging", 0.9)
    assert not any(g.update(t, "digging", 0.9) for t in (1.0, 1.5, 2.0, 2.5, 3.0))  # inside 3 s cooldown
    assert g.update(3.5, "digging", 0.9)  # cooldown over
    # another class is not blocked by digging's cooldown
    g2 = AlertGate(0.5, 2, 3.0)
    g2.update(0.0, "digging", 0.9)
    assert g2.update(0.5, "digging", 0.9)
    g2.update(1.0, "vehicle", 0.9)
    assert g2.update(1.5, "vehicle", 0.9)


# --- alert JSON validates against the backend schema --------------------------------------------
def test_alert_json_validates_against_backend_schema():
    pytest.importorskip("pydantic")
    sys.path.insert(0, str(SIM_DIR.parent / "backend"))
    from schema import Alert, Heartbeat, parse_status

    steps = run_headless(CFG, scenario("intruder_climb_at_one_point"), 1, clock)
    alerts = [a for s in steps for a in s.alerts]
    assert alerts, "scenario should produce alerts"
    for a in alerts:
        payload = json.loads(a["payload"])
        assert set(payload) == {"node_id", "timestamp", "class", "confidence", "verified"}
        Alert.model_validate_json(a["payload"])

    class Rec:  # captures what nodes would publish
        enabled = True
        def __init__(self): self.msgs = []
        def connect(self, *a): pass
        def publish(self, node_id, topic, payload, retain=False): self.msgs.append((topic, payload, retain))
        def disconnect(self, *a): pass
        def close(self): pass

    rec = Rec()
    sim = Simulation(CFG, scenario("node_failure_during_intrusion"), 1, rec)
    sim.start(clock(0))
    while not sim.done():
        sim.step(clock(sim.t))
    hb = [p for t, p, _ in rec.msgs if t.endswith("/heartbeat")]
    assert hb
    for p in hb:
        Heartbeat.model_validate_json(p)
    status = [(t, p, r) for t, p, r in rec.msgs if t.endswith("/status")]
    assert all(r and parse_status(p.encode()) in ("online", "offline") for t, p, r in status)
    assert ("sentrymesh/sim_06/status", "offline", True) in status
    for t, p, _ in rec.msgs:
        if t.endswith("/alert"):
            Alert.model_validate_json(p)


# --- behaviour --------------------------------------------------------------------------------
def test_failed_node_stops_alerting_and_heartbeating():
    steps = run_headless(CFG, scenario("node_failure_during_intrusion"), 1, clock)
    after = [r for s in steps if s.t >= 40 for r in s.ticks if r["node_id"] == "sim_06"]
    assert after and all(r["online"] == 0 and r["alert"] == 0 for r in after)


def test_cctv_outage_clears_verified():
    steps = run_headless(CFG, scenario("cctv_down_then_intruder"), 1, clock)
    alerts = [a for s in steps for a in s.alerts]
    assert all(a["verified"] for a in alerts if a["t"] < 30)
    assert all(not a["verified"] for a in alerts if a["t"] >= 30)


def test_same_seed_is_reproducible():
    a = run_headless(CFG, scenario("intruder_walk_along_fence"), 7, clock)
    b = run_headless(CFG, scenario("intruder_walk_along_fence"), 7, clock)
    assert [x["payload"] for s in a for x in s.alerts] == [x["payload"] for s in b for x in s.alerts]
