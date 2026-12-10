"""Fixed test geometry: the original 100 x 60 m rectangle (320 m, 8 sim nodes at s = 20, 60, ..., 300, node_01 at
s = 40, gate at s = 50). Logic tests use it so their hand-computed positions do not depend on the deployment site
in config.yaml (geo.active_site). Scenario tests use the real config."""
import copy


def rect_cfg(cfg: dict) -> dict:
    c = copy.deepcopy(cfg)
    c["geo"] = {"active_site": None, "sites": cfg["geo"].get("sites"), "perimeter_latlon": None,
                "anchor": {"lat": 12.922809, "lon": 77.502865, "heading_deg": 90.0}}
    c["world"]["perimeter"] = [[0, 0], [100, 0], [100, 60], [0, 60]]
    c["world"]["gate"] = {"s": 50.0, "width_m": 6.0}
    c["world"]["nodes"]["offset_m"] = 20.0
    c["world"]["real_nodes"] = [{"id": "node_01", "s": 40.0}]
    c["cctv"]["cameras"] = [{"id": "cam_gate", "center": [50, 0], "radius_m": 15.0},
                            {"id": "cam_ne", "center": [100, 60], "radius_m": 15.0}]
    return c
