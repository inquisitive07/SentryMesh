"""
SentryMesh - perimeter monitoring (prototype, corrected version)

Two camera situations (chosen with --mode when you calibrate):

  both   : the camera sees BOTH sides of the wall/fence.
           -> ALERT when someone CROSSES the line into the restricted side.
  inside : the camera only sees the INSIDE (the wall blocks the outside).
           -> no crossing can be seen, so we watch the LANDING STRIP: anyone who
              suddenly APPEARS right inside the wall (not walking in from the edge
              of the picture) most likely came over it.

In both modes:
  * LANDING STRIP alert  - a new person appears in the strip along the inside of the wall
  * CLIMBING alert       - feet seen ON the wall face (needs the optional wall-top line)
  * Re-acquired alert    - if an intruder's tracking ID is lost and a "new" person
                           appears at the same spot moments later, the alert carries over

Calibration (wall line, restricted side, strip width, optional wall top) is drawn once
and saved to perimeter_calibration.json. Next runs load it automatically.

Examples:
  python movement_analysis.py --source 0 --mode both --recalibrate
  python movement_analysis.py --source http://192.168.1.5:8080/video --mode inside --recalibrate
  python movement_analysis.py --source http://192.168.1.5:8080/video
  python movement_analysis.py --source "C:\\videos\\test.mp4" --headless

Send alerts to the SentryMesh dashboard backend (optional; without --backend-url nothing changes):
  python movement_analysis.py --source 0 --backend-url http://127.0.0.1:8000
  python movement_analysis.py --source clip.mp4 --headless --print-events      (show the JSON events, send nothing)
"""

import argparse
import csv
import json
import os
import time
from collections import defaultdict, deque
from datetime import datetime

import cv2
import numpy as np
from ultralytics import YOLO

from camera_source import VideoSource, add_source_argument
from event_publisher import CVEventPublisher, describe_source

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))

# =====================================================
# 1. CONFIGURATION (all thresholds in one place)
# =====================================================

MODEL_PATH = os.path.join(SCRIPT_DIR, "yolo26n-pose_openvino_model")
DEFAULT_CALIBRATION = os.path.join(SCRIPT_DIR, "perimeter_calibration.json")
LOG_DIR = os.path.join(SCRIPT_DIR, "logs")

# Original values (unchanged)
NEAR_DISTANCE_PX = 80
EXIT_DISTANCE_PX = 100
DWELL_THRESHOLD = 5
APPROACH_THRESHOLD = 8
ZONE_CONFIRM_FRAMES = 5
BOUNDARY_MARGIN_PX = 15          # was 5: your webcam data jitters +/-12 px even when standing still
TRACK_LOST_GRACE = 1.5

# Corrections / new rules
FENCE_EXTENT_MARGIN = 0.05      # crossings only count alongside the fence (5% beyond its ends)
DEFAULT_STRIP_WIDTH_PX = 120    # landing strip width on the restricted side (adjust with + / -)
STRIP_CONFIRM_FRAMES = 5        # new person must stay in the strip this many frames
EDGE_MARGIN_PX = 40             # people first seen this close to the picture edge walked in normally
ON_WALL_CONFIRM_FRAMES = 6      # frames with feet on the wall face before CLIMBING alert
ON_WALL_TOP_MARGIN = 0.15       # ignore the top 15% of the wall face (people standing behind the wall)
FOOT_EDGE_MARGIN_PX = 8         # box bottom this close to the picture bottom = feet are cut off
ALERT_COOLDOWN_SECONDS = 10     # same alert for the same person is not repeated within this time
ALERT_MEMORY_SECONDS = 3.0      # an alerted person who vanishes and "reappears" within this time ...
ALERT_MEMORY_RADIUS_PX = 100    # ... and this distance keeps the alert

parser = argparse.ArgumentParser(description="SentryMesh perimeter monitoring")
add_source_argument(parser)
parser.add_argument("--mode", choices=["both", "inside"],
                    help="both = camera sees both sides of the wall; inside = only the inside")
parser.add_argument("--recalibrate", action="store_true", help="draw the wall/fence again")
parser.add_argument("--calibration", default=DEFAULT_CALIBRATION, help="calibration file to load/save")
parser.add_argument("--headless", action="store_true",
                    help="no video window (needs a saved calibration); useful for video files")
parser.add_argument("--backend-url", default=os.getenv("SENTRYMESH_BACKEND_URL"),
                    help="SentryMesh backend, e.g. http://127.0.0.1:8000 (omit = alerts stay local, as before)")
parser.add_argument("--node-id", default="cam_01", help="camera id reported to the backend (default cam_01)")
parser.add_argument("--api-key", default=None,
                    help="backend API key (default: the SENTRYMESH_API_KEY environment variable)")
parser.add_argument("--print-events", action="store_true",
                    help="print the JSON event of every alert instead of sending it (dry run)")
args = parser.parse_args()

# =====================================================
# 2. LOAD MODEL AND VIDEO SOURCE
# =====================================================

if not os.path.exists(MODEL_PATH):
    raise SystemExit(f"Model folder not found: {MODEL_PATH}\nRun export_model.py first.")

print(f"Loading model: {MODEL_PATH}")
model = YOLO(MODEL_PATH, task="pose")

source = VideoSource(args.source)
print(f"Video source: {source.label}")

ret, first_frame = source.read()
if not ret:
    source.release()
    raise SystemExit("Cannot read a frame from the video source.")

frame_h, frame_w = first_frame.shape[:2]

# FIX: the first model call loads OpenVINO (~3 s). Do it now so that delay is not
# counted as time spent near the fence.
print("Warming up the model (first run takes a few seconds)...")
model.predict(first_frame, classes=[0], imgsz=640, verbose=False)

# =====================================================
# 3. CALIBRATION: LOAD SAVED OR DRAW NEW
# =====================================================


def click_points(window, frame, count, instructions, draw_extra=None, optional=False, allow_width=False,
                 width_holder=None):
    """Let the user click `count` points. ENTER confirms, R resets, Q quits.
    If optional=True, ENTER with zero points skips this step."""
    points = []

    def on_mouse(event, x, y, flags, param):
        if event == cv2.EVENT_LBUTTONDOWN and len(points) < count:
            points.append((x, y))

    cv2.namedWindow(window)
    cv2.setMouseCallback(window, on_mouse)
    print("\n" + "\n".join(instructions))

    while True:
        display = frame.copy()
        if draw_extra:
            draw_extra(display, points)
        for p in points:
            cv2.circle(display, p, 6, (0, 255, 255), -1)
        if len(points) == 2 and count == 2:
            cv2.line(display, points[0], points[1], (0, 255, 255), 2)
        cv2.rectangle(display, (0, 0), (display.shape[1], 30), (30, 30, 30), -1)
        cv2.putText(display, instructions[0], (8, 21), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (255, 255, 255), 1)
        cv2.imshow(window, display)
        key = cv2.waitKey(20) & 0xFF

        if key == ord("r"):
            points.clear()
        elif allow_width and key in (ord("+"), ord("=")):
            width_holder[0] += 10
        elif allow_width and key in (ord("-"), ord("_")):
            width_holder[0] = max(20, width_holder[0] - 10)
        elif key in (10, 13):
            if len(points) == count or (optional and not points):
                break
            print(f"Please click exactly {count} point(s)" + (" (or none to skip)." if optional else "."))
        elif key == ord("q"):
            source.release()
            cv2.destroyAllWindows()
            raise SystemExit

    cv2.destroyWindow(window)
    return points


def strip_polygon(a, b, inward_unit, width):
    return np.array([a, b, b + inward_unit * width, a + inward_unit * width], dtype=np.int32)


def inward_normal(a, b, side):
    line = b - a
    n = np.array([-line[1], line[0]], dtype=float)
    n /= np.linalg.norm(n)
    if np.dot(side - a, n) < 0:
        n = -n
    return n


def run_calibration(mode):
    # Step 1: wall/fence base line
    base = click_points(
        "Calibrate 1/3 - wall or fence", first_frame, 2,
        ["STEP 1/3: click the TWO ends of the wall/fence BASE (where it meets the ground). ENTER = confirm",
         "Tip: leave out gates and doors - only mark wall that nobody should come over.",
         "R = reset, Q = quit."])
    a, b = np.array(base[0], float), np.array(base[1], float)
    if np.linalg.norm(b - a) < 10:
        raise SystemExit("The two wall points are too close together.")

    # Step 2: restricted side + strip width
    width = [DEFAULT_STRIP_WIDTH_PX]

    def draw_side(display, pts):
        cv2.line(display, tuple(a.astype(int)), tuple(b.astype(int)), (0, 0, 255), 3)
        if pts:
            side = np.array(pts[0], float)
            n = inward_normal(a, b, side)
            poly = strip_polygon(a, b, n, width[0])
            overlay = display.copy()
            cv2.fillPoly(overlay, [poly], (0, 200, 255))
            cv2.addWeighted(overlay, 0.3, display, 0.7, 0, display)
            cv2.putText(display, f"LANDING STRIP ({width[0]} px)  + / - to resize",
                        tuple(poly[3] + [5, -5]), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (0, 200, 255), 2)

    side_pts = click_points(
        "Calibrate 2/3 - restricted side", first_frame, 1,
        ["STEP 2/3: click ONE point on the RESTRICTED (inside) side. + / - = strip width. ENTER = confirm",
         "The orange area is the landing strip: where someone lands after coming over the wall.",
         "Make it cover roughly 1-2 metres of ground inside the wall."],
        draw_extra=draw_side, allow_width=True, width_holder=width)
    side = np.array(side_pts[0], float)
    cross = (b - a)[0] * (side - a)[1] - (b - a)[1] * (side - a)[0]
    if abs(cross) < 1:
        raise SystemExit("That point is on the line. Click clearly to one side.")

    # Step 3: optional wall top
    def draw_top(display, pts):
        draw_side(display, [tuple(side.astype(int))])
        if len(pts) == 2:
            cv2.line(display, pts[0], pts[1], (0, 0, 150), 2)

    top = click_points(
        "Calibrate 3/3 - wall top (optional)", first_frame, 2,
        ["STEP 3/3 (optional): click the TWO ends of the wall TOP edge, or just press ENTER to skip",
         "This enables the CLIMBING alert (feet seen on the wall face)."],
        draw_extra=draw_top, optional=True)

    if top:
        mid = (np.array(top[0], float) + np.array(top[1], float)) / 2
        top_cross = (b - a)[0] * (mid - a)[1] - (b - a)[1] * (mid - a)[0]
        if np.sign(top_cross) == np.sign(cross):
            print("WARNING: the wall top is on the RESTRICTED side, so the wall face overlaps the landing strip.\n"
                  "         People standing in the strip could trigger CLIMBING. The wall top is meant for\n"
                  "         --mode inside (wall face above the base line, inside ground below it).")

    calib = {
        "mode": mode,
        "frame_size": [frame_w, frame_h],
        "source": args.source,
        "fence_base": [list(map(int, a)), list(map(int, b))],
        "restricted_side_point": list(map(int, side)),
        "strip_width_px": int(width[0]),
        "wall_top": [list(p) for p in top] if top else None,
        "created": datetime.now().isoformat(timespec="seconds"),
    }
    with open(args.calibration, "w", encoding="utf-8") as fh:
        json.dump(calib, fh, indent=2)
    print(f"\nCalibration saved to {args.calibration}")
    return calib


calib = None
if os.path.exists(args.calibration) and not args.recalibrate:
    with open(args.calibration, encoding="utf-8") as fh:
        calib = json.load(fh)
    if calib["frame_size"] != [frame_w, frame_h]:
        source.release()
        raise SystemExit(
            f"Saved calibration is for a {calib['frame_size'][0]}x{calib['frame_size'][1]} picture, "
            f"but this source is {frame_w}x{frame_h}.\nAdd --recalibrate to draw the wall again for this camera.")
    print(f"Loaded calibration from {args.calibration} (created {calib.get('created')})")
elif args.headless:
    source.release()
    raise SystemExit("No saved calibration. Run once without --headless and with --recalibrate first.")
else:
    calib = run_calibration(args.mode or "both")

MODE = args.mode or calib.get("mode", "both")
print(f"Mode: {MODE.upper()} "
      f"({'camera sees both sides' if MODE == 'both' else 'camera sees only the inside'})")

# =====================================================
# 4. GEOMETRY FROM CALIBRATION
# =====================================================

p1 = np.array(calib["fence_base"][0], dtype=float)
p2 = np.array(calib["fence_base"][1], dtype=float)
fence_line = p2 - p1
fence_length = np.linalg.norm(fence_line)
fence_length_squared = np.dot(fence_line, fence_line)

side_point = np.array(calib["restricted_side_point"], dtype=float)
sample_cross = fence_line[0] * (side_point[1] - p1[1]) - fence_line[1] * (side_point[0] - p1[0])
restricted_sign = 1 if sample_cross > 0 else -1

STRIP_WIDTH_PX = calib["strip_width_px"]
inward = inward_normal(p1, p2, side_point)
STRIP_POLY = strip_polygon(p1, p2, inward, STRIP_WIDTH_PX)

WALL_TOP = None
WALL_BAND = None
if calib.get("wall_top"):
    t1, t2 = (np.array(p, dtype=float) for p in calib["wall_top"])
    if np.linalg.norm(t1 - p1) > np.linalg.norm(t2 - p1):  # pair top ends with base ends
        t1, t2 = t2, t1
    top_mid = (t1 + t2) / 2
    top_cross = fence_line[0] * (top_mid - p1)[1] - fence_line[1] * (top_mid - p1)[0]
    if (1 if top_cross > 0 else -1) == restricted_sign:
        # FIX: the wall face would overlap the landing strip and make every person standing
        # in the strip look like a climber. Disable climbing instead of only warning.
        print("NOTE: the saved wall-top line is on the RESTRICTED side, so CLIMBING detection is OFF.\n"
              "      Recalibrate and press ENTER to skip step 3/3 (normal for --mode both).")
    else:
        WALL_TOP = (t1, t2)
        WALL_BAND = np.array([p1, p2, t2, t1], dtype=np.int32)

# =====================================================
# 5. GEOMETRY FUNCTIONS
# =====================================================


def distance_from_fence(point):
    point = np.array(point, dtype=float)
    t = np.clip(np.dot(point - p1, fence_line) / fence_length_squared, 0, 1)
    return float(np.linalg.norm(point - (p1 + t * fence_line)))


def signed_fence_distance(point):
    # Positive = restricted side; negative = outside side.
    rel = np.array(point, dtype=float) - p1
    cross = fence_line[0] * rel[1] - fence_line[1] * rel[0]
    return restricted_sign * cross / fence_length


def alongside_fence(point):
    # FIX: only count a side change as a crossing if it happens alongside the fence,
    # not when someone walks around the end of it.
    t = np.dot(np.array(point, dtype=float) - p1, fence_line) / fence_length_squared
    return -FENCE_EXTENT_MARGIN <= t <= 1 + FENCE_EXTENT_MARGIN


def in_landing_strip(point):
    return cv2.pointPolygonTest(STRIP_POLY, (float(point[0]), float(point[1])), False) >= 0


def near_frame_edge(point):
    x, y = point
    return x < EDGE_MARGIN_PX or x > frame_w - EDGE_MARGIN_PX or y > frame_h - EDGE_MARGIN_PX or y < EDGE_MARGIN_PX


def line_distance(point, a, b):
    d = b - a
    rel = np.array(point, dtype=float) - a
    return abs(d[0] * rel[1] - d[1] * rel[0]) / np.linalg.norm(d)


def feet_on_wall(point):
    """Feet inside the wall face (between base and top), ignoring the top margin where
    the cut-off bottom of a person standing BEHIND the wall would land."""
    if WALL_BAND is None:
        return False
    if cv2.pointPolygonTest(WALL_BAND, (float(point[0]), float(point[1])), False) < 0:
        return False
    d_base = line_distance(point, p1, p2)
    d_top = line_distance(point, *WALL_TOP)
    return d_top >= ON_WALL_TOP_MARGIN * (d_base + d_top)


# =====================================================
# 6. PERSON STATE
# =====================================================

distance_history = defaultdict(lambda: deque(maxlen=45))
position_history = defaultdict(lambda: deque(maxlen=45))
near_since = {}
last_seen = {}
last_foot = {}

zone_states = {}            # True = on restricted side
zone_candidates = {}
alert_reason = {}           # track_id -> why it is in ALERT (None = no alert)
strip_birth = {}            # track_id -> frames counted since appearing in the landing strip
on_wall_frames = defaultdict(int)
recent_lost_alerts = []     # (foot position, time lost, reason) of alerted people who vanished
event_log = []              # last few alert messages for the screen
track_conf = {}             # track_id -> latest YOLO person confidence (read by raise_alert for the backend)
track_dwell = {}            # track_id -> seconds near the fence (read by raise_alert for the backend)

# =====================================================
# 7. LOGGING (one CSV per session + alert snapshots)
# =====================================================

os.makedirs(os.path.join(LOG_DIR, "alerts"), exist_ok=True)
SESSION = datetime.now().strftime("%Y%m%d_%H%M%S")
CSV_FILE = os.path.join(LOG_DIR, f"monitoring_{SESSION}.csv")
log_file = open(CSV_FILE, "w", newline="", encoding="utf-8")
csv_writer = csv.DictWriter(log_file, fieldnames=[
    "timestamp", "elapsed_seconds", "person_id", "distance_px", "movement", "dwell_seconds",
    "proximity_state", "fence_position", "status", "foot_x", "foot_y", "reason", "mode"])
csv_writer.writeheader()
last_log_time = {}


# Optional link to the SentryMesh backend (HTTP). Never blocks the video loop; undelivered alerts are spooled to
# cv/logs/unsent_alerts.jsonl and replayed when the backend is reachable again.
publisher = None
SOURCE_NAME = describe_source(source.spec)    # no credentials / local folders
if args.print_events or args.backend_url:
    publisher = CVEventPublisher(args.backend_url or "http://127.0.0.1:8000", node_id=args.node_id,
                                 api_key=args.api_key, dry_run=args.print_events)
    publisher.set_status(source_name=SOURCE_NAME)
    if args.print_events:
        print("[cv-pub] --print-events: alert events are printed, nothing is sent")
    else:
        backend_ok, backend_msg = publisher.check_backend()
        print(f"[cv-pub] {backend_msg}" if backend_ok else
              f"[cv-pub] WARNING: {backend_msg}\n"
              f"         Monitoring continues; alerts are spooled and sent once the backend is reachable.")
else:
    print("[cv-pub] no --backend-url: alerts stay local (CSV + snapshots only)")

last_alert_time = {}        # (track_id, reason) -> when it was last announced


def raise_alert(track_id, reason, frame, box, now):
    """Keep the person in ALERT, but only announce (print + snapshot) the same
    reason for the same person once per ALERT_COOLDOWN_SECONDS."""
    alert_reason[track_id] = reason
    key = (track_id, reason)
    if now - last_alert_time.get(key, -1e9) < ALERT_COOLDOWN_SECONDS:
        return
    last_alert_time[key] = now
    msg = f"[ALERT] Person {track_id}: {reason}"
    print(msg)
    event_log.append(msg)
    del event_log[:-4]
    snap = frame.copy()
    x1, y1, x2, y2 = box
    cv2.rectangle(snap, (x1, y1), (x2, y2), (0, 0, 255), 3)
    cv2.putText(snap, f"{reason} {datetime.now():%H:%M:%S}", (10, frame_h - 15),
                cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 0, 255), 2)
    # Time suffix: a later alert for the same person/reason must not overwrite the snapshot of an earlier
    # one that may still be waiting in the backend spool.
    name = f"{SESSION}_id{track_id}_{reason.split()[0].lower()}_{datetime.now():%H%M%S}.jpg"
    snap_path = os.path.join(LOG_DIR, "alerts", name)
    saved = cv2.imwrite(snap_path, snap)
    if publisher is not None:
        publisher.publish_alert(track_id=track_id, reason=reason, person_confidence=track_conf.get(track_id),
                                mode=MODE, dwell_seconds=track_dwell.get(track_id, 0.0),
                                snapshot_path=snap_path if saved else None, source_name=SOURCE_NAME)


def draw_panel(frame, x, y, width, height, color):
    overlay = frame.copy()
    cv2.rectangle(overlay, (x, y), (x + width, y + height), (25, 25, 25), -1)
    cv2.addWeighted(overlay, 0.78, frame, 0.22, 0, frame)
    cv2.rectangle(frame, (x, y), (x + width, y + height), color, 2)


def draw_geometry(frame):
    overlay = frame.copy()
    cv2.fillPoly(overlay, [STRIP_POLY], (0, 200, 255))
    if WALL_BAND is not None:
        cv2.fillPoly(overlay, [WALL_BAND], (0, 0, 160))
    cv2.addWeighted(overlay, 0.18, frame, 0.82, 0, frame)
    cv2.line(frame, tuple(p1.astype(int)), tuple(p2.astype(int)), (0, 0, 255), 3)
    if WALL_TOP is not None:
        cv2.line(frame, tuple(WALL_TOP[0].astype(int)), tuple(WALL_TOP[1].astype(int)), (0, 0, 160), 2)
    cv2.circle(frame, tuple(side_point.astype(int)), 6, (0, 255, 0), -1)


# =====================================================
# 8. START MONITORING
# =====================================================

print(f"\nLogging to {CSV_FILE}")
print("Alert snapshots go to logs\\alerts\\")
print("Starting SentryMesh monitoring... (press Q in the video window to stop)\n")

if not args.headless:
    cv2.namedWindow("SentryMesh - Perimeter Monitoring", cv2.WINDOW_NORMAL)

# FIX: do not start monitoring on the stale calibration frame. For live cameras, throw away
# buffered frames and take a fresh one. Time (elapsed_seconds) now starts at 0 here.
if source.is_file:
    frame = first_frame
else:
    for _ in range(5):
        source.read()
    ret, frame = source.read()
    if not ret:
        raise SystemExit("Camera stopped after calibration.")
monitoring_start = source.now()
seen_ids = set()
fps_frames, fps_t0 = 0, time.monotonic()

try:
    while True:
        current_time = source.now() - monitoring_start
        if publisher is not None:                       # processing speed, shown on the dashboard heartbeat
            fps_frames += 1
            if time.monotonic() - fps_t0 >= 2.0:
                publisher.set_status(fps=fps_frames / (time.monotonic() - fps_t0))
                fps_frames, fps_t0 = 0, time.monotonic()

        results = model.track(frame, persist=True, tracker="bytetrack.yaml", classes=[0],
                              conf=0.4, imgsz=640, verbose=False)

        visible_ids = set()
        panel_records = []
        draw_geometry(frame)

        # -------------------------------------------------
        # 9. PROCESS EACH TRACKED PERSON
        # -------------------------------------------------
        for result in results:
            if result.boxes is None or result.boxes.id is None:
                continue
            boxes = result.boxes.xyxy.cpu().numpy()
            ids = result.boxes.id.int().cpu().tolist()
            confs = result.boxes.conf.cpu().tolist()

            for box, track_id, person_conf in zip(boxes, ids, confs):
                visible_ids.add(track_id)
                last_seen[track_id] = current_time
                x1, y1, x2, y2 = map(int, box)
                foot = ((x1 + x2) // 2, y2)            # bottom-centre = where the feet are
                last_foot[track_id] = foot
                first_sighting = track_id not in seen_ids
                seen_ids.add(track_id)

                # FIX: if the box touches the bottom of the picture the feet are cut off, so
                # "foot" is just the picture edge. Do not make fence decisions from it.
                foot_visible = y2 < frame_h - FOOT_EDGE_MARGIN_PX

                # ----- distance and movement (original logic) -----
                distance = distance_from_fence(foot)
                if foot_visible:
                    distance_history[track_id].append(distance)
                    position_history[track_id].append(foot)
                distances = list(distance_history[track_id])
                positions = list(position_history[track_id])

                movement_state = "COLLECTING DATA"
                if len(distances) >= 30:
                    change = np.median(distances[-15:]) - np.median(distances[:15])
                    moved = np.linalg.norm(np.array(positions[-1], float) - np.array(positions[0], float))
                    if change < -APPROACH_THRESHOLD:
                        movement_state = "APPROACHING"
                    elif change > APPROACH_THRESHOLD:
                        movement_state = "MOVING AWAY"
                    elif moved > 15:
                        movement_state = "MOVING PARALLEL"
                    else:
                        movement_state = "STATIONARY"

                # ----- proximity and dwell (original 80/100 px hysteresis) -----
                if foot_visible:
                    if track_id not in near_since:
                        if distance <= NEAR_DISTANCE_PX:
                            near_since[track_id] = current_time
                    elif distance > EXIT_DISTANCE_PX:
                        near_since.pop(track_id, None)
                dwell_time = current_time - near_since[track_id] if track_id in near_since else 0
                track_conf[track_id] = person_conf
                track_dwell[track_id] = dwell_time

                signed_distance = signed_fence_distance(foot)

                # ----- FIX: a "new" person where an intruder just vanished keeps the alert -----
                if first_sighting:
                    recent_lost_alerts[:] = [r for r in recent_lost_alerts
                                             if current_time - r[1] <= ALERT_MEMORY_SECONDS]
                    for i, (pos, _t, old_reason) in enumerate(recent_lost_alerts):
                        if np.linalg.norm(np.array(pos, float) - np.array(foot, float)) <= ALERT_MEMORY_RADIUS_PX:
                            raise_alert(track_id, "RE-ACQUIRED INTRUDER", frame, (x1, y1, x2, y2), current_time)
                            recent_lost_alerts.pop(i)
                            break

                # ----- NEW: landing strip - person APPEARS right inside the wall -----
                if first_sighting and foot_visible and in_landing_strip(foot) and not near_frame_edge(foot):
                    strip_birth[track_id] = 0
                if track_id in strip_birth and foot_visible:
                    if in_landing_strip(foot):
                        strip_birth[track_id] += 1
                        if strip_birth[track_id] >= STRIP_CONFIRM_FRAMES:
                            raise_alert(track_id, "APPEARED IN LANDING STRIP (possible wall climb)",
                                        frame, (x1, y1, x2, y2), current_time)
                            strip_birth.pop(track_id, None)
                    else:
                        strip_birth.pop(track_id, None)   # left the strip too quickly: ignore

                # ----- NEW: climbing - feet on the wall face -----
                if foot_visible and feet_on_wall(foot):
                    on_wall_frames[track_id] += 1
                    if on_wall_frames[track_id] >= ON_WALL_CONFIRM_FRAMES:
                        raise_alert(track_id, "CLIMBING WALL", frame, (x1, y1, x2, y2), current_time)
                elif foot_visible:
                    on_wall_frames[track_id] = 0

                # ----- crossing (mode BOTH only; the inside-only camera cannot see a crossing) -----
                if track_id not in zone_states:
                    if foot_visible:
                        zone_states[track_id] = signed_distance > 0   # starting side, no alert
                elif not foot_visible:
                    pass                                              # feet cut off: keep last known side
                elif MODE == "both":
                    previous_inside = zone_states[track_id]
                    current_inside = previous_inside
                    if alongside_fence(foot):                              # FIX
                        if signed_distance >= BOUNDARY_MARGIN_PX:
                            current_inside = True
                        elif signed_distance <= -BOUNDARY_MARGIN_PX:
                            current_inside = False

                    if current_inside == previous_inside:
                        zone_candidates.pop(track_id, None)
                    else:
                        cand = zone_candidates.get(track_id)
                        if cand is None or cand["state"] != current_inside:
                            zone_candidates[track_id] = {"state": current_inside, "frames": 1}
                        else:
                            cand["frames"] += 1
                        if zone_candidates[track_id]["frames"] >= ZONE_CONFIRM_FRAMES:
                            zone_states[track_id] = current_inside
                            zone_candidates.pop(track_id, None)
                            if current_inside:
                                raise_alert(track_id, "CROSSED INTO RESTRICTED AREA", frame, (x1, y1, x2, y2),
                                            current_time)
                            else:
                                print(f"[ZONE EXIT] Person {track_id} crossed OUT of restricted area.")
                                alert_reason[track_id] = None   # back outside: alert ends (original behaviour)
                else:
                    zone_states[track_id] = signed_distance > 0

                # ----- final decision -----
                reason = alert_reason.get(track_id)
                if reason:
                    final_state = "ALERT"
                elif not foot_visible:
                    final_state = "NORMAL"
                    reason = "FEET NOT VISIBLE - raise/move camera back"
                elif MODE == "both" and (dwell_time >= DWELL_THRESHOLD or distance <= NEAR_DISTANCE_PX
                                         or movement_state == "APPROACHING"):
                    final_state = "WATCH"
                elif MODE == "inside" and dwell_time >= DWELL_THRESHOLD:
                    final_state = "WATCH"                 # lingering at the wall from inside
                    reason = "LINGERING AT WALL"
                else:
                    final_state = "NORMAL"

                box_color = {"ALERT": (0, 0, 255), "WATCH": (0, 165, 255)}.get(final_state, (0, 200, 0))
                cv2.rectangle(frame, (x1, y1), (x2, y2), box_color, 2)
                cv2.circle(frame, foot, 5, (255, 255, 0), -1)
                cv2.putText(frame, f"ID {track_id}", (x1, max(y1 - 10, 20)),
                            cv2.FONT_HERSHEY_SIMPLEX, 0.55, box_color, 2)

                proximity_state = ("WATCH" if dwell_time >= DWELL_THRESHOLD
                                   else "NEAR FENCE" if track_id in near_since else "NORMAL")
                fence_position = ("UNKNOWN" if track_id not in zone_states
                                  else "RESTRICTED" if zone_states[track_id] else "OUTSIDE")

                if current_time - last_log_time.get(track_id, -1) >= 0.2:
                    csv_writer.writerow({
                        "timestamp": datetime.now().isoformat(timespec="milliseconds"),
                        "elapsed_seconds": round(current_time, 2), "person_id": track_id,
                        "distance_px": round(distance, 2), "movement": movement_state,
                        "dwell_seconds": round(dwell_time, 2), "proximity_state": proximity_state,
                        "fence_position": fence_position, "status": final_state,
                        "foot_x": foot[0], "foot_y": foot[1], "reason": reason or "", "mode": MODE})
                    log_file.flush()
                    last_log_time[track_id] = current_time

                panel_records.append({"id": track_id, "status": final_state, "color": box_color,
                                      "distance": distance, "movement": movement_state,
                                      "proximity": proximity_state, "dwell": dwell_time,
                                      "side": fence_position, "reason": reason or ""})

        # -------------------------------------------------
        # 10. CLEAN UP LOST TRACKS (FIX: remember alerted ones)
        # -------------------------------------------------
        for track_id in list(last_seen.keys()):
            if track_id not in visible_ids and current_time - last_seen[track_id] > TRACK_LOST_GRACE:
                if alert_reason.get(track_id):
                    recent_lost_alerts.append((last_foot[track_id], current_time, alert_reason[track_id]))
                for store in (near_since, distance_history, position_history, zone_states, zone_candidates,
                              alert_reason, strip_birth, on_wall_frames, last_seen, last_foot, last_log_time,
                              track_conf, track_dwell):
                    store.pop(track_id, None)
                seen_ids.discard(track_id)

        # -------------------------------------------------
        # 11. HUD
        # -------------------------------------------------
        if not args.headless:
            cv2.rectangle(frame, (0, 0), (frame.shape[1], 42), (30, 30, 30), -1)
            cv2.putText(frame, f"SENTRYMESH | MODE: {MODE.upper()} | {source.label[:40]}", (12, 27),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.6, (255, 255, 255), 2)
            px, py, pw, ph, gap = 10, 52, min(300, frame.shape[1] - 20), 128, 8
            if not panel_records:
                draw_panel(frame, px, py, pw, 48, (120, 120, 120))
                cv2.putText(frame, "No person detected", (px + 12, py + 30),
                            cv2.FONT_HERSHEY_SIMPLEX, 0.55, (220, 220, 220), 1)
            for i, rec in enumerate(panel_records):
                y = py + i * (ph + gap)
                if y + ph >= frame.shape[0]:
                    break
                draw_panel(frame, px, y, pw, ph, rec["color"])
                lines = [(f"PERSON ID: {rec['id']}", 0.48, (255, 255, 255), 1),
                         (f"STATUS: {rec['status']}", 0.53, rec["color"], 2),
                         (f"Fence distance: {rec['distance']:.1f} px", 0.43, (235, 235, 235), 1),
                         (f"Movement: {rec['movement']}", 0.43, (255, 255, 0), 1),
                         (f"{rec['side']} | {rec['proximity']} | {rec['dwell']:.1f}s", 0.39, (0, 200, 255), 1),
                         (rec["reason"][:40], 0.39, (0, 0, 255), 1)]
                for j, (text, scale, color, thick) in enumerate(lines):
                    cv2.putText(frame, text, (px + 10, y + 21 + j * 20), cv2.FONT_HERSHEY_SIMPLEX,
                                scale, color, thick)
            for k, msg in enumerate(reversed(event_log)):
                cv2.putText(frame, msg[:90], (12, frame.shape[0] - 15 - k * 24),
                            cv2.FONT_HERSHEY_SIMPLEX, 0.55, (0, 0, 255), 2)
            cv2.imshow("SentryMesh - Perimeter Monitoring", frame)
            if cv2.waitKey(1) & 0xFF == ord("q"):
                break

        ret, frame = source.read()
        if not ret:
            print("Video ended or camera stopped.")
            break

finally:
    source.release()
    if not args.headless:
        cv2.destroyAllWindows()
    log_file.close()
    if publisher is not None:
        publisher.close()          # anything undelivered stays in cv/logs/unsent_alerts.jsonl
        if not args.print_events:
            print(f"[cv-pub] sent={publisher.stats['sent']} spooled={publisher.stats['spooled']} "
                  f"rejected={publisher.stats['rejected']}")
    print("\nSentryMesh monitoring stopped.")
    print(f"Data saved to: {CSV_FILE}")