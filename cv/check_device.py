import openvino as ov

core = ov.Core()

print("Available OpenVINO devices:")

for device in core.available_devices:
    print(device)