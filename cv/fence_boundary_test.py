
from ultralytics import YOLO
import cv2
import numpy as np

# Load the existing OpenVINO pose model
model = YOLO("yolo26n-pose_openvino_model")

cap = cv2.VideoCapture(0)

if not cap.isOpened():
    print("Cannot open webcam")
    exit()

# Capture a frame for fence selection
ret, first_frame = cap.read()

if not ret:
    print("Cannot read webcam")
    cap.release()
    exit()

points = []
window_name = "Select Fence Boundary"


def mouse_callback(event, x, y, flags, param):
    if event == cv2.EVENT_LBUTTONDOWN and len(points) < 2:
        points.append((x, y))
        print(f"Fence point selected: {x}, {y}")


cv2.namedWindow(window_name)
cv2.setMouseCallback(window_name, mouse_callback)

print("\nSELECT THE FENCE BOUNDARY")
print("Click TWO endpoints of the visible fence.")
print("Press ENTER to confirm.")
print("Press R to reset.\n")

# Fence selection screen
while True:
    display = first_frame.copy()

    for point in points:
        cv2.circle(display, point, 6, (0, 255, 255), -1)

    if len(points) == 2:
        cv2.line(
            display, points[0], points[1],
            (0, 0, 255), 3
        )

    cv2.imshow(window_name, display)

    key = cv2.waitKey(1) & 0xFF

    if key == ord("r"):
        points.clear()
        print("Selection reset")

    elif key in (10, 13):
        if len(points) == 2:
            break
        print("Please select two points first.")

    elif key == ord("q"):
        cap.release()
        cv2.destroyAllWindows()
        exit()

cv2.destroyWindow(window_name)

p1 = np.array(points[0], dtype=float)
p2 = np.array(points[1], dtype=float)

if np.linalg.norm(p2 - p1) == 0:
    print("Invalid fence line: select two different points.")
    cap.release()
    cv2.destroyAllWindows()
    exit()


def distance_from_fence(point, start, end):
    point = np.array(point, dtype=float)

    line = end - start
    length_squared = np.dot(line, line)

    t = np.dot(point - start, line) / length_squared
    t = np.clip(t, 0, 1)

    closest_point = start + t * line

    return np.linalg.norm(point - closest_point)


print("\nFence boundary configured!")
print("Starting monitoring...\n")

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
        verbose=False
    )

    # Draw the selected fence
    cv2.line(
        frame,
        tuple(p1.astype(int)),
        tuple(p2.astype(int)),
        (0, 0, 255),
        3
    )

    cv2.putText(
        frame,
        "FENCE BOUNDARY",
        tuple(p1.astype(int)),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.6,
        (0, 0, 255),
        2
    )

    for result in results:

        if result.boxes is None or result.boxes.id is None:
            continue

        boxes = result.boxes.xyxy.cpu().numpy()
        ids = result.boxes.id.int().cpu().tolist()

        for box, track_id in zip(boxes, ids):

            x1, y1, x2, y2 = map(int, box)

            # Estimate person's ground position
            foot_point = (
                (x1 + x2) // 2,
                y2
            )

            distance = distance_from_fence(
                foot_point, p1, p2
            )

            cv2.rectangle(
                frame,
                (x1, y1),
                (x2, y2),
                (0, 255, 0),
                2
            )

            cv2.circle(
                frame,
                foot_point,
                5,
                (255, 255, 0),
                -1
            )

            label = f"ID {track_id} | Fence: {distance:.1f}px"

            cv2.putText(
                frame,
                label,
                (x1, max(y1 - 10, 20)),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.5,
                (0, 255, 0),
                2
            )

    cv2.imshow("SentryMesh - Fence Analysis", frame)

    if cv2.waitKey(1) & 0xFF == ord("q"):
        break

cap.release()
cv2.destroyAllWindows()
