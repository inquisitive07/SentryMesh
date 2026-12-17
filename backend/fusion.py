"""Sensor + CV Camera fusion: the ONLY place a sensor alert may become verified=true.

A sensor alert (MQTT, source='iot') is "visually verified" only when it is linked to a stored CV Camera event
(HTTP POST /alerts, source='cv'). The link rule (all three must hold):
  1. coverage: the camera covers the alert's node (camera_map.json, {"cam_01": {"covers": ["node_01"]}});
  2. time:     the two events' backend receive times are within LINK_WINDOW_S (+-10 s), in either order;
  3. class:    the sensor class is camera-verifiable and the CV reason supports it (CLASS_RULES below).
Simulated nodes (sim_*) are not touched: they keep the verified flag the simulator set ("simulated camera").

cv_agreement, stored with every sensor alert:
  agreed       linked to a CV Camera event (verified=true, cv_event_id set)
  no_cv_event  a camera covers the node and the class is visual, but no matching CV event (yet)
  no_camera    no camera covers this node
  not_visual   the class cannot be seen by a camera (digging, vehicle, normal_noise)
  simulated    sim_* node: the simulator's own camera model decided `verified`
"""
import json
import os
from pathlib import Path

LINK_WINDOW_S = 10.0          # max |sensor receive time - CV receive time|, seconds
SIM_PREFIX = "sim_"

# Which CV reasons can confirm which sensor class. A function of the CV reason text (case-insensitive).
#   walk_run          <- any CV person event (crossed / appeared / proximity / climbing: all imply a person)
#   climbing_cutting  <- only CV reasons containing "climb"
#   digging, vehicle, normal_noise -> never camera-verifiable (the camera rules only track people at the fence)
CLASS_RULES = {
    "walk_run": lambda reason: True,
    "climbing_cutting": lambda reason: "climb" in (reason or "").lower(),
}
VISUAL_CLASSES = frozenset(CLASS_RULES)

DEFAULT_MAP_PATH = Path(__file__).with_name("camera_map.json")


def load_camera_map(path: str | Path | None = None) -> dict[str, list[str]]:
    """camera_id -> list of covered node ids. Missing file -> {} (no camera covers anything). Keys starting with
    '_' are comments and ignored."""
    p = Path(path or os.getenv("SENTRYMESH_CAMERA_MAP", str(DEFAULT_MAP_PATH)))
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
    except FileNotFoundError:
        print(f"[fusion] no camera map at {p}: no node is camera-covered")
        return {}
    out = {}
    for cam, spec in raw.items():
        if cam.startswith("_") or not isinstance(spec, dict):
            continue
        out[cam] = [str(n) for n in spec.get("covers", [])]
    return out


CAMERA_MAP: dict[str, list[str]] = load_camera_map()


def is_simulated(node_id: str) -> bool:
    return str(node_id).startswith(SIM_PREFIX)


def cameras_for(node_id: str, camera_map=None) -> list[str]:
    m = CAMERA_MAP if camera_map is None else camera_map
    return sorted(cam for cam, nodes in m.items() if node_id in nodes)


def nodes_for(camera_id: str, camera_map=None) -> list[str]:
    m = CAMERA_MAP if camera_map is None else camera_map
    return list(m.get(camera_id, []))


def cv_supports(cls: str, reason: str | None) -> bool:
    """True if a CV event with this reason can confirm a sensor alert of class `cls`."""
    rule = CLASS_RULES.get(cls)
    return bool(rule and rule(reason))


def initial_agreement(node_id: str, cls: str, camera_map=None) -> str:
    """cv_agreement of a freshly stored sensor alert, before any link."""
    if is_simulated(node_id):
        return "simulated"
    if cls not in VISUAL_CLASSES:
        return "not_visual"
    if not cameras_for(node_id, camera_map):
        return "no_camera"
    return "no_cv_event"


def check_verified_invariant(row: dict) -> None:
    """A real (non-sim) sensor alert is never verified without a linked CV event id. Raises if violated
    (an explicit raise, not `assert`, so it also holds under python -O)."""
    if row and row.get("source", "iot") == "iot" and not is_simulated(row["node_id"]) and row.get("verified") \
            and row.get("cv_event_id") is None:
        raise RuntimeError(f"invariant violated: sensor event {row.get('id')} verified without a linked CV event")
