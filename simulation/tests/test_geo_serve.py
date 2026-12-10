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
from sim.geo import GeoFrame, ccw_corners, frame_from_config, site_at  # noqa: E402
from sim.sites import main as sites_main  # noqa: E402
from sim.serve import layout_message, truth_message  # noqa: E402
from sim.world import World  # noqa: E402
from geometry import rect_cfg  # noqa: E402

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
    cfg = rect_cfg(CFG)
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
    cfg["geo"] = {"active_site": None, "anchor": None, "perimeter_latlon": [list(p) for p in tri]}
    cfg["world"]["gate"] = {"s": 50.0, "width_m": 6.0}
    cfg["cctv"]["cameras"] = [{"id": "c1", "center_latlon": list(f.to_latlon(75, 0)), "radius_m": 10}]
    w = World(cfg)
    assert np.allclose(w.vertices[1], [150, 0], atol=1e-6)
    assert w.length == pytest.approx(150 + 90 + 150 + 2 * np.hypot(20, 45))
    assert len(w.nodes) == 8 and w.nodes[1].s - w.nodes[0].s == pytest.approx(w.length / 8)
    assert np.allclose(w.cameras[0]["center"], [75, 0], atol=1e-6)
    Simulation(cfg, {"duration": 1, "events": []})   # whole engine accepts it


def test_active_site_dj_hostel():
    """config.yaml runs on DJ Hostel: corners given clockwise are stored counter-clockwise (SW corner first),
    gate in the middle of the south side, 8 nodes."""
    w = World(CFG)
    site = CFG["geo"]["sites"][0]
    assert CFG["geo"]["active_site"] == site["id"] == "dj_hostel"
    assert w.length == pytest.approx(210.2, abs=0.1) and len(w.nodes) == 8
    assert frame_from_config(CFG).lat0 == pytest.approx(12.922809)   # SW corner = origin, s = 0
    assert ccw_corners(site["corners"]) == [list(map(float, p)) for p in site["corners"][::-1]]
    area = sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(w.vertices, np.roll(w.vertices, -1, axis=0)))
    assert area > 0   # counter-clockwise: positive fence offset = inside
    assert w.gate_s == pytest.approx(w.seg_len[0] / 2)   # south side is segment 0
    assert w.nodes[0].s < w.gate_s < w.nodes[1].s
    inside = w.latlon(*w.fence_offset_point(w.gate_s, 2.0))
    outside = w.latlon(*w.fence_offset_point(w.gate_s, -2.0))
    assert site_at(CFG, *inside)["id"] == "dj_hostel" and site_at(CFG, *outside) is None


def test_gate_side_picks_the_facing_side():
    cfg = rect_cfg(CFG)
    for side, s in [("south", 50), ("east", 130), ("north", 210), ("west", 290)]:
        cfg["world"]["gate"] = {"s": None, "side": side, "width_m": 6.0}
        assert World(cfg).gate_s == pytest.approx(s)


def test_site_lookup_and_sites_without_corners(capsys):
    cfg = copy.deepcopy(CFG)
    f = GeoFrame(12.95, 77.55, 90.0)
    far = [list(f.to_latlon(x, y)) for x, y in [(0, 0), (0, 50), (80, 50), (80, 0)]]   # clockwise on purpose
    cfg["geo"]["sites"][1]["corners"] = far
    assert site_at(cfg, *f.to_latlon(40, 25))["id"] == cfg["geo"]["sites"][1]["id"]
    assert site_at(cfg, *f.to_latlon(90, 25)) is None
    assert site_at(CFG, *f.to_latlon(40, 25)) is None   # real config: that site has no corners yet
    assert World(CFG).length == pytest.approx(210.2, abs=0.1)   # other sites never change the simulation
    sites_main(["--list"])
    out = capsys.readouterr().out
    assert "dj_hostel" in out and "(active" in out and "corners to be added" in out


def test_layout_message():
    lay = json.loads(json.dumps(layout_message(CFG)))
    ids = [n["id"] for n in lay["nodes"]]
    assert ids[:2] == ["sim_02", "node_01"] and len(ids) == 9
    assert [n for n in lay["nodes"] if n["real"]][0]["id"] == "node_01"
    assert len(lay["perimeter"]) == 5 and lay["spacing"] == pytest.approx(210.24 / 8, abs=0.01)
    assert lay["site"]["id"] == "dj_hostel" and lay["gate"]["s"] == pytest.approx(31.55, abs=0.01)
    assert [s["id"] for s in lay["sites"]] == ["dj_hostel"]   # only sites with corners are drawn
    assert lay["sites"][0]["active"] and len(lay["sites"][0]["corners"]) == 5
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
    # walking east along the south side, which runs at a compass bearing of about 86 deg
    assert ev["type"] == "walk_run" and ev["heading_deg"] == pytest.approx(85.7, abs=0.5)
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
    site = [n for n in nodes.world.nodes if n.node_id == "sim_05"][0]
    lat, lon = nodes.world.latlon(*site.xy)   # one node: the incident sits on sim_05
    assert st["lat"] == pytest.approx(lat, abs=1e-6) and st["lon"] == pytest.approx(lon, abs=1e-6)
    assert st["uncertainty_m"] == pytest.approx(nodes.spacing / 2, abs=0.05)   # one node: half a spacing (0.1 m rounding)
