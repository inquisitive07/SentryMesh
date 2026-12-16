# SentryMesh -- Computer Vision Prototype

## Executive Summary

SentryMesh's current work is focused on building a
**computer-vision-only perimeter surveillance prototype** using a live
webcam or CCTV feed. The prototype detects people, estimates their body
poses, tracks individuals across frames, and checks whether they enter
or leave a user-defined restricted zone.

The current implementation is a foundation, not a finished
intrusion-detection system. The pretrained model detects people and
poses; it does **not** inherently understand whether an action is
suspicious. Behaviour detection---such as climbing a fence, digging,
cutting/tampering, loitering, fighting, or unauthorised entry---will be
added in later stages using movement analysis, temporal logic, and, if
needed, custom-trained models.

The development approach is incremental: validate detection and tracking
first, then add spatial and movement reasoning, and only later collect
data and fine-tune models.

------------------------------------------------------------------------

## 1. Current Project Scope

### In scope

-   Live webcam input for development and testing.
-   Person detection and pose estimation.
-   Persistent person IDs using object tracking.
-   A manually selected polygon representing the restricted area.
-   Entry/exit event detection.
-   Movement trajectory visualisation.
-   Later analysis of movement relative to the perimeter.

### Out of scope for the current prototype

-   ESP32, LoRa, MQTT, sensors, or the wider SentryMesh hardware
    architecture.
-   A complete access-control or identity-verification system.
-   Reliable detection of all suspicious actions.
-   Production CCTV deployment or multi-camera tracking.

**Important:** Being inside the restricted zone does not automatically
mean a person is unauthorised. A later access-policy layer will be
needed to distinguish authorised workers/security from unauthorised
people.

------------------------------------------------------------------------

## 2. Technology Stack

  Component                              Technology
  -------------------------------------- --------------------------
  Programming language                   Python
  Person detection and pose estimation   Ultralytics YOLO26n-Pose
  Person tracking                        ByteTrack
  Video capture and visualisation        OpenCV
  Numerical operations                   NumPy
  Model inference format                 OpenVINO
  Current inference device               OpenVINO CPU execution

The laptop has Intel integrated graphics, but the latest observed
tracking output reported OpenVINO **CPU** execution. The code may
request `device="GPU"`, but the runtime output is the best indication of
the device actually being used. CPU execution is acceptable for the
current prototype; GPU optimisation can be investigated later.

------------------------------------------------------------------------

## 3. Work Completed

### 3.1 Python environment and dependencies

-   Created the project working directory: `C:\sentrymesh\cv`.
-   Created and used a Python virtual environment at
    `C:\sentrymesh\venv`.
-   Installed the core packages:
    -   `ultralytics`
    -   `opencv-python`
    -   `numpy`
    -   `openvino`

### 3.2 YOLO pose model export

Loaded the pretrained `yolo26n-pose.pt` model and exported it to
OpenVINO format.

The export created:

``` text
yolo26n-pose_openvino_model/
```

The exported model is used by the subsequent webcam scripts.

### 3.3 Webcam person detection and pose estimation

Tested the exported model against the laptop webcam. - The webcam opened
successfully. - People were detected. - Pose/keypoint skeletons were
displayed. - Inference output showed detections and timing information.

### 3.4 Person tracking with ByteTrack

Created and tested `tracking_test.py`. - Uses `model.track()` with
`persist=True`. - Uses `bytetrack.yaml`. - Filters detections to the
person class (`classes=[0]`). - Displays person IDs and pose results.

The runtime requested/installed the `lap` dependency for tracking. The
tracking test subsequently worked and displayed IDs.

### 3.5 Restricted-zone detection

Created and tested `zone_detection.py`. - The user selects a polygon by
clicking points on the webcam frame. - Pressing Enter finishes the
polygon selection. - The script tracks people and checks the
bottom-centre point of each bounding box against the polygon using
`cv2.pointPolygonTest`. - It prints zone-entry and zone-exit events.

A debounce change was added to reduce repeated entry/exit events caused
by small detection movements near the polygon boundary. The user
reported that the updated code was working acceptably.

**Testing note:** The polygon selected so far represents a restricted
area. It is not yet a separate representation of the physical fence
line.

### 3.6 Trajectory tracking -- code provided, execution not yet confirmed

A separate script, `trajectory_tracking.py`, was provided to: - Maintain
a short history of each tracked person's bottom-centre position. - Draw
a visible movement trail. - Display the person's bounding box and
tracking ID.

This is the next checkpoint to run and verify. Do not mark it as
validated until it has been tested successfully.

------------------------------------------------------------------------

## 4. Project Structure

The working directory should look approximately like this:

``` text
C:\sentrymesh\
│
├── venv\
│
└── cv\
    ├── yolo26n-pose_openvino_model\
    │   └── ... OpenVINO model files
    │
    ├── tracking_test.py
    ├── zone_detection.py
    └── trajectory_tracking.py
```

The exact contents may vary. The `.pt` model file may also be present if
it has not been removed.

------------------------------------------------------------------------

## 5. Setup and Execution

### 5.1 Open PowerShell and enter the project directory

``` powershell
cd C:\sentrymesh\cv
```

### 5.2 Activate the virtual environment

``` powershell
C:\sentrymesh\venv\Scripts\Activate.ps1
```

If PowerShell blocks activation, use the appropriate execution-policy
setting for your environment or run the Python executable directly:

``` powershell
C:\sentrymesh\venv\Scripts\python.exe --version
```

### 5.3 Install dependencies (initial setup or if missing)

``` powershell
python -m pip install ultralytics opencv-python numpy openvino
```

ByteTrack may also require:

``` powershell
python -m pip install lap
```

### 5.4 Run the scripts

Run one script at a time. Close the webcam window with **Q** where
supported.

**Person detection / pose estimation:** Use the webcam test script
created during setup, if retained.

**Person tracking:**

``` powershell
python tracking_test.py
```

**Restricted-zone detection:**

``` powershell
python zone_detection.py
```

When prompted: 1. Click at least three points around the restricted
area. 2. Press Enter to finish selecting the polygon. 3. Press R to
reset the points if needed. 4. Observe the entry/exit messages. 5. Press
Q to close the monitoring window.

**Trajectory visualisation:**

``` powershell
python trajectory_tracking.py
```

Expected display: - Bounding box around each detected person. - Person
tracking ID. - A short trail showing recent movement.

The trajectory script has been provided but still needs to be run and
checked.

------------------------------------------------------------------------

## 6. Remaining Work and Proposed Roadmap

The following is the proposed development sequence. These are **planned
tasks**, not features already completed.

### Step 4 -- Validate trajectory tracking

-   Run `trajectory_tracking.py`.
-   Check whether trails follow people smoothly.
-   Check whether IDs remain stable while people move.
-   Observe whether trails jump when a person stands still.
-   Adjust trail length and tracking settings only if necessary.

### Step 5 -- Represent the fence boundary separately

The current restricted-zone polygon alone cannot tell whether someone is
approaching the fence, moving parallel to it, or moving away from it.

Add a separate representation of the actual fence: - Mark the fence line
or define a narrow fence-band region. - Keep the restricted-area polygon
as a separate region. - Test with a person walking parallel to the
fence, approaching it, and moving away.

### Step 6 -- Add movement and dwell-time analysis

For each tracked person, maintain position history and estimate: -
Direction of movement. - Approximate movement speed in image
coordinates. - Whether distance to the fence is decreasing. - How long a
person remains near the fence. - Whether a person crosses into the
restricted area.

Start with simple rules and visual debugging. Webcam movement and
perspective can affect these measurements; pixel distances are not
real-world distances unless the camera view is calibrated.

### Step 7 -- Introduce behaviour states

Use conservative states rather than immediately labelling a person
suspicious:

-   **NORMAL:** Ordinary movement with no relevant indicators.
-   **WATCH:** A behaviour or location pattern needs further
    observation.
-   **ALERT:** Multiple relevant indicators have persisted long enough
    to justify an alert.

Do not generate an alert from a single unusual pose or a single frame.

### Step 8 -- Add action-specific detection

Potential behaviours to investigate: - Climbing or jumping over a
fence/barricade. - Digging near the perimeter. - Cutting or tampering
with the fence. - Loitering near a restricted boundary. - Fighting or
physical altercations. - Unauthorised entry.

A pretrained pose model does not reliably recognise all these activities
by itself. Some may need temporal action recognition, object detection,
a custom dataset, or a combination of methods.

### Step 9 -- Build and validate a suitable dataset

-   Find relevant public datasets where available.
-   Record representative clips from the intended camera viewpoint where
    permitted.
-   Include normal pedestrians outside the boundary.
-   Include authorised workers/security moving inside the area.
-   Include relevant suspicious-action examples.
-   Label clips consistently.
-   Split training and validation data by video/session, not by randomly
    selecting neighbouring frames from the same clip.

### Step 10 -- Fine-tune or train models if evaluation shows it is necessary

Fine-tuning is deliberately postponed until the baseline pipeline and
data are ready. First measure where the pretrained model and rule-based
logic fail. Then decide whether to fine-tune the detector, train an
action classifier, or add a temporal model.

### Step 11 -- Add authorisation logic and evaluate false alarms

-   Define how authorised workers/security are identified (for example,
    an approved schedule, access list, or another explicit
    access-control source).
-   Do not assume that every person inside the polygon is unauthorised.
-   Test ordinary and edge-case scenarios.
-   Measure missed detections and false alerts.
-   Tune thresholds using representative footage.

### Step 12 -- CCTV and deployment testing

After webcam validation: - Test with the intended CCTV/video source. -
Check resolution, frame rate, camera angle, lighting, and night-time
conditions. - Measure latency and CPU/GPU utilisation. - Review privacy,
retention, and deployment requirements.

------------------------------------------------------------------------

## 7. Important Design Considerations

1.  **A person detector is not an intent detector.** Detection of a
    person or pose does not establish suspicious intent.
2.  **Context matters.** Ordinary pedestrians outside the fence should
    not trigger intrusion alerts merely because they are visible.
3.  **Authorisation is separate from location.** Workers/security inside
    the restricted area may be legitimate.
4.  **Use temporal confirmation.** Confirm events across multiple frames
    to reduce flicker and false alarms.
5.  **Camera perspective matters.** Pixel movement and bounding-box size
    are affected by distance and camera angle.
6.  **Test normal behaviour as carefully as suspicious behaviour.**
    False-positive reduction is a core requirement.
7.  **Keep the first prototype simple.** Add one validated capability at
    a time before introducing custom training.

------------------------------------------------------------------------

## 8. Current Status Snapshot

  Capability                                    Status
  --------------------------------------------- ----------------------------------
  Python environment and core packages          Completed
  YOLO26n-Pose OpenVINO export                  Completed
  Webcam person detection and pose estimation   Tested successfully
  ByteTrack person tracking                     Tested successfully
  Manual restricted-zone polygon                Tested successfully
  Entry/exit event logging                      Tested; debounce adjustment made
  Trajectory trail                              Code provided; testing pending
  Separate fence-line representation            Pending
  Movement direction/speed analysis             Pending
  Dwell-time and approach analysis              Pending
  Suspicious-action recognition                 Pending
  Custom dataset and fine-tuning                Pending
  Authorised-person logic                       Pending
  CCTV deployment and evaluation                Pending

------------------------------------------------------------------------

## 9. Immediate Next Action

1.  Activate the virtual environment.
2.  Run `python trajectory_tracking.py`.
3.  Check the movement trails and tracking IDs.
4.  Record any issues before changing the code.
5.  Once the trajectory test is stable, implement the separate fence
    boundary and movement analysis.

**Current milestone:** The prototype can detect and track people from a
webcam and identify crossings of a manually defined restricted-zone
polygon. The next milestone is reliable movement analysis relative to a
separately marked fence boundary.
