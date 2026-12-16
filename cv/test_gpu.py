
from ultralytics import YOLO

# Load exported OpenVINO model
model = YOLO("yolo26n-pose_openvino_model")

# Run webcam inference
results = model.predict(
    source=0,
    device="GPU",
    show=True,
    imgsz=640
)
