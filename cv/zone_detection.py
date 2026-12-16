
import cv2
import numpy as np
from ultralytics import YOLO

# ----------------------------------------
# CONFIGURATION
# ----------------------------------------

MODEL_PATH = "yolo26n-pose_openvino_model"

model = YOLO(MODEL_PATH)

cap = cv2.VideoCapture(0)

if not cap.isOpened():
    raise RuntimeError("Cannot access webcam")

# Polygon points selected by mouse
zone_points = []
zone_ready = False

# Track each person's previous zone status
track_states = {}
track_candidates = {}
# ----------------------------------------
# MOUSE CALLBACK
# ----------------------------------------

def select_zone(event, x, y, flags, param):

    global zone_points

    if event == cv2.EVENT_LBUTTONDOWN:
        zone_points.append((x, y))
        print(f"Point added: {x}, {y}")


# ----------------------------------------
# SELECT RESTRICTED ZONE
# ----------------------------------------

ret, frame = cap.read()

if not ret:
    raise RuntimeError("Cannot capture camera frame")

selection_frame = frame.copy()

cv2.namedWindow("Select Restricted Zone")
cv2.setMouseCallback("Select Restricted Zone", select_zone)

print("\nSELECT YOUR RESTRICTED ZONE")
print("Click at least 3 points around the area.")
print("Press ENTER when finished.")
print("Press R to reset points.")

while True:

    display = selection_frame.copy()

    for point in zone_points:
        cv2.circle(display, point, 6, (0, 255, 255), -1)

    if len(zone_points) > 1:
        cv2.polylines(
            display,
            [np.array(zone_points)],
            False,
            (0, 255, 255),
            2
        )

    cv2.putText(
        display,
        "Click restricted area corners | ENTER = Finish | R = Reset",
        (15, 30),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.55,
        (255, 255, 255),
        2
    )

    cv2.imshow("Select Restricted Zone", display)

    key = cv2.waitKey(1) & 0xFF

    if key == 13 and len(zone_points) >= 3:
        zone_ready = True
        break

    elif key == ord('r'):
        zone_points.clear()

    elif key == ord('q'):
        cap.release()
        cv2.destroyAllWindows()
        raise SystemExit

cv2.destroyWindow("Select Restricted Zone")

polygon = np.array(zone_points, dtype=np.int32)

print("\nRestricted zone configured!")
print("Starting live monitoring...")


# ----------------------------------------
# LIVE DETECTION AND ZONE ANALYSIS
# ----------------------------------------

try:

    while True:

        ret, frame = cap.read()

        if not ret:
            break

        results = model.track(
            frame,
            persist=True,
            tracker="bytetrack.yaml",
            classes=[0],
            conf=0.4,
            imgsz=640,
            device="CPU",
            verbose=False
        )

        result = results[0]

        annotated = frame.copy()

        # Draw restricted zone
        overlay = annotated.copy()

        cv2.fillPoly(
            overlay,
            [polygon],
            (0, 0, 255)
        )

        annotated = cv2.addWeighted(
            overlay, 0.20,
            annotated, 0.80,
            0
        )

        cv2.polylines(
            annotated,
            [polygon],
            True,
            (0, 0, 255),
            3
        )

        # Process tracked people
        if result.boxes is not None and result.boxes.id is not None:

            boxes = result.boxes.xyxy.cpu().numpy()
            track_ids = result.boxes.id.int().cpu().tolist()

            for box, track_id in zip(boxes, track_ids):

                x1, y1, x2, y2 = map(int, box)

                # Bottom centre of bounding box
                foot_x = int((x1 + x2) / 2)
                foot_y = y2

                # Check whether person is inside polygon
                inside = cv2.pointPolygonTest(
                    polygon,
                    (foot_x, foot_y),
                    False
                ) >= 0


                # Confirm transitions over multiple frames
                previous = track_states.get(track_id, False)

                if inside == previous:
                    track_candidates.pop(track_id, None)

                else:
                    candidate = track_candidates.get(track_id)

                    if candidate is None or candidate["state"] != inside:
                        track_candidates[track_id] = {
                            "state": inside,
                            "frames": 1
                        }
                    else:
                        candidate["frames"] += 1

                    # Require 5 consecutive frames
                    if track_candidates[track_id]["frames"] >= 5:

                        track_states[track_id] = inside

                        if inside:
                            print(f"[ZONE ENTRY] Person ID: {track_id}")
                        else:
                            print(f"[ZONE EXIT] Person ID: {track_id}")

                        track_candidates.pop(track_id, None)

                # Visual indicators
                if inside:
                    color = (0, 0, 255)
                    status = "INSIDE ZONE"
                else:
                    color = (0, 255, 0)
                    status = "OUTSIDE ZONE"

                cv2.rectangle(
                    annotated,
                    (x1, y1),
                    (x2, y2),
                    color,
                    2
                )

                cv2.circle(
                    annotated,
                    (foot_x, foot_y),
                    5,
                    color,
                    -1
                )

                cv2.putText(
                    annotated,
                    f"ID {track_id}: {status}",
                    (x1, max(y1 - 10, 20)),
                    cv2.FONT_HERSHEY_SIMPLEX,
                    0.55,
                    color,
                    2
                )

        cv2.putText(
            annotated,
            "RESTRICTED ZONE MONITORING",
            (15, 30),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.7,
            (255, 255, 255),
            2
        )

        cv2.imshow(
            "Industrial Perimeter Monitoring",
            annotated
        )

        if cv2.waitKey(1) & 0xFF == ord('q'):
            break

finally:

    cap.release()
    cv2.destroyAllWindows()
    print("Monitoring stopped.")
