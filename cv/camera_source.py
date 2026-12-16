"""
camera_source.py - one place that opens the video for every SentryMesh script.

--source can be:
    0                                   laptop webcam (1, 2 ... for other cameras)
    http://192.168.1.5:8080/video       phone running "IP Webcam" (Android)
    http://192.168.1.5:4747/video       phone running "DroidCam"
    rtsp://user:pass@192.168.1.20/...   real CCTV / NVR stream
    C:\\videos\\clip.mp4                 recorded video file

Phone/CCTV streams are read in a background thread that keeps only the newest
frame, so the picture does not fall further and further behind (lag).
"""

import argparse
import threading
import time

import cv2


def add_source_argument(parser: argparse.ArgumentParser):
    parser.add_argument(
        "--source",
        default="0",
        help="0 = webcam, http://PHONE-IP:8080/video = phone, rtsp://... = CCTV, or a video file path",
    )


class VideoSource:
    def __init__(self, spec: str, reconnect_delay: float = 2.0):
        self.spec = str(spec).strip()
        self.is_webcam = self.spec.isdigit()
        self.is_stream = self.spec.lower().startswith(("http://", "https://", "rtsp://", "rtsps://"))
        self.is_file = not (self.is_webcam or self.is_stream)
        self.reconnect_delay = reconnect_delay

        self._start = time.monotonic()
        self._frame_count = 0
        self.fps = 25.0

        self._cap = self._open()
        if self.is_file:
            fps = self._cap.get(cv2.CAP_PROP_FPS)
            if fps and fps > 1:
                self.fps = fps

        # Background reader for phone/CCTV streams
        self._latest = None
        self._latest_id = 0
        self._returned_id = 0
        self._running = True
        self._lock = threading.Lock()
        if self.is_stream:
            self._thread = threading.Thread(target=self._reader, daemon=True)
            self._thread.start()

    @property
    def label(self) -> str:
        if self.is_webcam:
            return f"webcam {self.spec}"
        if self.is_stream:
            return f"stream {self.spec}"
        return f"video file {self.spec}"

    def _open(self):
        target = int(self.spec) if self.is_webcam else self.spec
        cap = cv2.VideoCapture(target)
        if not cap.isOpened():
            if self.is_stream:
                print(f"[CAMERA] Cannot reach {self.spec} yet - check phone app is running "
                      f"and phone + laptop are on the same Wi-Fi. Retrying...")
            else:
                raise RuntimeError(f"Cannot open video source: {self.spec}")
        return cap

    def _reader(self):
        while self._running:
            ok, frame = self._cap.read() if self._cap is not None else (False, None)
            if ok:
                with self._lock:
                    self._latest = frame
                    self._latest_id += 1
                continue
            print(f"[CAMERA] Stream lost. Reconnecting in {self.reconnect_delay:.0f}s ...")
            time.sleep(self.reconnect_delay)
            try:
                self._cap.release()
            except Exception:
                pass
            self._cap = self._open()

    def read(self, timeout: float = 10.0):
        """Return (ok, frame). ok=False means the video ended or the stream is gone."""
        if not self.is_stream:
            ok, frame = self._cap.read()
            if ok:
                self._frame_count += 1
            return ok, frame

        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            with self._lock:
                if self._latest_id != self._returned_id:
                    self._returned_id = self._latest_id
                    self._frame_count += 1
                    return True, self._latest.copy()
            time.sleep(0.005)
        print("[CAMERA] No frames for 10 seconds.")
        return False, None

    def now(self) -> float:
        """Seconds since start. Video files use their own timeline, so timers
        (dwell, confirmations) behave the same however fast the file is processed."""
        if self.is_file:
            return self._frame_count / self.fps
        return time.monotonic() - self._start

    def release(self):
        self._running = False
        if self._cap is not None:
            self._cap.release()
