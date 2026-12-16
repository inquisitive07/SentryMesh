
from ultralytics import YOLO

# Load pretrained pose estimation model
model = YOLO("yolo26n-pose.pt")

# Export to Intel OpenVINO format
model.export(
    format="openvino",
    imgsz=640,
    half=False
)

print("Model export completed!")
