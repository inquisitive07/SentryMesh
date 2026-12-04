"""Geo-referencing (sim/geo.py) and the sim.serve viewer messages (layout, truth)."""
import copy
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pytest
import yaml

SIM_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(SIM_DIR))

from correlator.engine import Correlator  # noqa: E402
from correlator.nodes import NodeMap  # noqa: E402
from sim.engine import Simulation  # noqa: E402
from sim.geo import GeoFrame, frame_from_config  # noqa: E402
from sim.serve import layout_message, truth_message  # noqa: E402
from sim.world import World  # noqa: E402

CFG = yaml.safe_load(open(SIM_DIR / "config.yaml", encoding="utf-8"))
NOW = datetime(2026, 1, 1, tzinfo=timezone.utc)


def test_geo_round_trip_and_heading():
    f = GeoFrame(12.0, 77.0, 90.0)   # x = east, y = north
    lat, lon = f.to_latlon(100.0, 0.0)
    assert lat == pytest.approx(12.0) and lon > 77.0
    lat, lon = f.to_latlon(0.0, 100.0)
    assert lat > 12.0 and lon == pytest.approx(77.0)
    assert (lat - 12.0) * np.pi / 180 * 6378137.0 == pytest.approx(100.0, rel=1e-6)
    g = GeoFrame(37.4, -122.1, 30.0)
    for x, y in [(0, 0), (100, 0), (100, 60), (-35.5, 250.2)]:
        assert g.to_local(*g.to_latlon(x, y)) == pytest.approx((x, y), abs=1e-6)
    assert f.bearing_deg(1, 0) == pytest.approx(90.0) and f.bearing_deg(0, 1) == pytest.approx(0.0)
    assert g.bearing_deg(1, 0) == pytest.approx(30.0)


def test_heading_rotates_the_rectangle():
    cfg = copy.deepcopy(CFG)
    cfg["geo"] = {"anchor": {"lat": 0.0, "lon": 0.0, "heading_deg": 0.0}}   # local +x points north
    w = World(cfg)
    lat, lon = w.latlon(100.0, 0.0)
    assert lat > 0 and lon == pytest.approx(0.0, abs=1e-12)
    lat, lon = w.latlon(0.0, 60.0)   # +y is left of +x: west
    assert lon < 0 and lat == pytest.approx(0.0, abs=1e-12)


def test_perimeter_latlon_replaces_rectangle_and_spacing_logic_stays():
    cfg = copy.deepcopy(CFG)
    f = GeoFrame(37.0, -122.0, 90.0)
    tri = [f.to_latlon(0, 0), f.to_latlon(150, 0), f.to_latlon(150, 90), f.to_latlon(0, 90), f.to_latlon(-20, 45)]
    cfg["geo"] = {"anchor": None, "perimeter_latlon": [list(p) for p in tri]}
    cfg["cctv"]["cameras"] = [{"id": "c1", "center_latlon": list(f.to_latlon(75, 0)), "radius_m": 10}]
    w = World(cfg)
    assert np.allclose(w.vertices[1], [150, 0], atol=1e-6)
    assert w.length == pytest.approx(150 + 90 + 150 + 2 * np.hypot(20, 45))
    assert len(w.nodes) == 8 and w.nodes[1].s - w.nodes[0].s == pytest.approx(w.length / 8)
    assert np.allclose(w.cameras[0]["center"], [75, 0], atol=1e-6)
    Simulation(cfg, {"duration": 1, "events": []})   # whole engine accepts it


def test_default_config_still_uses_rectangle():
    w = World(CFG)
    assert w.length == pytest.approx(320) and frame_from_config(CFG) is not None


def test_layout_message():
    lay = json.loads(json.dumps(layout_message(CFG)))
    ids = [n["id"] for n in lay["nodes"]]
    assert ids[:2] == ["sim_02", "node_01"] and len(ids) == 9
    assert [n for n in lay["nodes"] if n["real"]][0]["id"] == "node_01"
    assert len(lay["perimeter"]) == 4 and lay["spacing"] == pytest.approx(40)
    assert {c["id"] for c in lay["cameras"]} == {"cam_gate", "cam_ne"}
    for item in lay["nodes"] + lay["cameras"] + lay["perimeter"] + [lay["gate"]]:
        assert -90 <= item["lat"] <= 90 and -180 <= item["lon"] <= 180


def _scenario(name):
    return yaml.safe_load(open(SIM_DIR / "scenarios" / f"{name}.yaml", encoding="utf-8"))


def test_truth_message_walk_storm_failure_cctv():
    sim = Simulation(CFG, _scenario("intruder_walk_along_fence"), 1)
    sim.start(NOW)
    m = truth_message(sim, 20.0, NOW, "scenario")
    assert m["simulation"] and len(m["events"]) == 1
    ev = m["events"][0]
    assert ev["type"] == "walk_run" and ev["heading_deg"] == pytest.approx(90.0)   # walking east on the south side
    assert m["weather"] == {"wind": 0.0, "rain": 0.0} and m["cctv"] == {"cam_gate": True, "cam_ne": True}
    json.dumps(m)

    sim = Simulation(CFG, _scenario("storm_wind_rain"), 1)
    m = truth_message(sim, 60.0, NOW, "scenario")
    assert m["events"] == [] and m["weather"]["rain"] == 1.0 and m["weather"]["wind"] == 1.0

    sim = Simulation(CFG, _scenario("cctv_down_then_intruder"), 1)
    assert truth_message(sim, 40.0, NOW, "scenario")["cctv"] == {"cam_gate": False, "cam_ne": False}

    sim = Simulation(CFG, _scenario("node_failure_during_intrusion"), 1)
    sim.start(NOW)
    while sim.t <= 41:
        sim.step(NOW)
    assert truth_message(sim, sim.t, NOW, "scenario")["offline_nodes"] == ["sim_06"]


def test_incident_carries_latlon_and_uncertainty():
    nodes = NodeMap.from_config(CFG)
    cor = Correlator(CFG, nodes, lambda t: NOW.isoformat())
    for k in range(8):
        if k % 6 == 0:
            cor.on_message(k * 0.5, "sentrymesh/sim_05/alert", json.dumps(
                {"node_id": "sim_05", "timestamp": "", "class": "digging", "confidence": 0.9, "verified": False}))
        cor.advance(k * 0.5)
    st = cor.state(cor.incidents[0])
    lat, lon = nodes.world.latlon(100.0, 40.0)   # sim_05 at s = 140 = (100, 40)
    assert st["lat"] == pytest.approx(lat, abs=1e-6) and st["lon"] == pytest.approx(lon, abs=1e-6)
    assert st["uncertainty_m"] == pytest.approx(20.0)   # one node: half a spacing
