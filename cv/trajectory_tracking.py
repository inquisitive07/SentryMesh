"""
Shows each person's recent movement trail.

  python trajectory_tracking.py
  python trajectory_tracking.py --source http://192.168.1.5:8080/video
Press Q to stop.
"""
import argparse
import os
from collections import defaultdict, deque

import cv2
from ultralytics import YOLO

from camera_source import VideoSource, add_source_argument

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
MODEL_PATH = os.path.join(SCRIPT_DIR, "yolo26n-pose_openvino_model")

parser = argparse.ArgumentParser()
add_source_argument(parser)
args = parser.parse_args()

model = YOLO(MODEL_PATH, task="pose")
trajectories = defaultdict(lambda: deque(maxlen=30))   # recent foot points per person

source = VideoSource(args.source)
print(f"Video source: {source.label}")
print("Starting trajectory tracking... Press Q to quit.")

cv2.namedWindow("SentryMesh - Movement Tracking", cv2.WINDOW_NORMAL)
try:
    while True:
        ret, frame = source.read()
        if not ret:
            break

        # FIX: removed device="GPU" (it ran on CPU anyway)
        results = model.track(frame, persist=True, tracker="bytetrack.yaml", classes=[0],
                              conf=0.4, imgsz=640, verbose=False)

        for result in results:
            if result.boxes is None or result.boxes.id is None:
                continue
            boxes = result.boxes.xyxy.cpu().numpy()
            ids = result.boxes.id.int().cpu().tolist()

            for box, track_id in zip(boxes, ids):
                x1, y1, x2, y2 = map(int, box)

                # FIX: the comment said bottom-centre but the code used the box centre.
                # The feet are what matter for fences, so use the bottom-centre.
                foot = ((x1 + x2) // 2, y2)
                trajectories[track_id].append(foot)

                cv2.rectangle(frame, (x1, y1), (x2, y2), (0, 255, 0), 2)
                cv2.putText(frame, f"Person {track_id}", (x1, max(y1 - 10, 20)),
                            cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 255, 0), 2)

                points = list(trajectories[track_id])
                for i in range(1, len(points)):
                    cv2.line(frame, points[i - 1], points[i], (255, 0, 0), 2)

        cv2.imshow("SentryMesh - Movement Tracking", frame)
        if cv2.waitKey(1) & 0xFF == ord("q"):
            break
finally:
    source.release()
    cv2.destroyAllWindows()
