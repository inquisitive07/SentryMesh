"""
Quick check: is YOLO detecting and tracking people from this camera?

  python tracking_test.py                                        (laptop webcam)
  python tracking_test.py --source http://192.168.1.5:8080/video   (phone)
Press Q in the window to stop.
"""
import argparse
import os

import cv2
from ultralytics import YOLO

from camera_source import VideoSource, add_source_argument

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
MODEL_PATH = os.path.join(SCRIPT_DIR, "yolo26n-pose_openvino_model")

parser = argparse.ArgumentParser()
add_source_argument(parser)
args = parser.parse_args()

model = YOLO(MODEL_PATH, task="pose")
source = VideoSource(args.source)
print(f"Video source: {source.label}  (press Q to stop)")

cv2.namedWindow("Industrial Surveillance - Tracking", cv2.WINDOW_NORMAL)
try:
    while True:
        ret, frame = source.read()
        if not ret:
            break

        # FIX: no device="GPU" here - it did not actually use the GPU (runtime reported CPU).
        # OpenVINO picks the device; check the startup log to see which one it used.
        results = model.track(
            source=frame,
            persist=True,
            tracker="bytetrack.yaml",
            classes=[0],
            conf=0.4,
            imgsz=640,
            verbose=False,
        )

        annotated = results[0].plot()      # boxes, IDs and skeletons
        cv2.imshow("Industrial Surveillance - Tracking", annotated)
        if cv2.waitKey(1) & 0xFF == ord("q"):
            break
finally:
    source.release()
    cv2.destroyAllWindows()
