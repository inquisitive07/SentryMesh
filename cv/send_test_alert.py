"""Send one synthetic CV alert to the SentryMesh backend (no camera or YOLO needed).

  python cv/send_test_alert.py                                   # local backend, no key (loopback only)
  python cv/send_test_alert.py --backend-url http://<laptop2-ip>:8000 --api-key <key>

Each run uses a throwaway spool, so a failed test never pollutes the real cv/logs/unsent_alerts.jsonl
and never replays on the next run.
Exit code 0 = delivered, 1 = not delivered.
"""
import argparse
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from event_publisher import DEFAULT_BACKEND_URL, CVEventPublisher  # noqa: E402



def make_snapshot() -> str | None:
    """A 640x360 synthetic frame, if OpenCV + numpy are installed."""
    try:
        import cv2
        import numpy as np
    except ImportError:
        return None
    img = np.zeros((360, 640, 3), np.uint8)
    img[:] = np.linspace(40, 120, 640, dtype=np.uint8)[None, :, None]
    cv2.putText(img, "SENTRYMESH TEST ALERT", (40, 190), cv2.FONT_HERSHEY_SIMPLEX, 1.1, (255, 255, 255), 2)
    path = os.path.join(tempfile.gettempdir(), "sentrymesh_test_snapshot.jpg")
    cv2.imwrite(path, img)
    return path


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--backend-url", default=DEFAULT_BACKEND_URL)
    ap.add_argument("--api-key", default=None, help="falls back to SENTRYMESH_API_KEY")
    ap.add_argument("--node-id", default="cam_01")
    ap.add_argument("--reason", default="CROSSED INTO RESTRICTED AREA")
    ap.add_argument("--count", type=int, default=1)
    ap.add_argument("--no-snapshot", action="store_true")
    a = ap.parse_args()

    pub = CVEventPublisher(a.backend_url, node_id=a.node_id, api_key=a.api_key,
                           spool_path=os.path.join(tempfile.mkdtemp(prefix="sm_test_spool_"), "unsent.jsonl"),
                           heartbeat_interval_s=0, retry_delays=(0.25, 0.5))
    ok, msg = pub.check_backend()
    print(("OK:   " if ok else "FAIL: ") + msg)
    snap = None if a.no_snapshot else make_snapshot()
    for i in range(a.count):
        pub.publish_alert(track_id=900 + i, reason=a.reason, person_confidence=0.91, mode="both",
                          dwell_seconds=1.5, snapshot_path=snap, source_name="send_test_alert")
    pub.flush(15)
    pub.close()
    s = pub.stats
    print(f"sent={s['sent']} spooled={s['spooled']} rejected={s['rejected']}")
    return 0 if s["sent"] == a.count else 1


if __name__ == "__main__":
    sys.exit(main())
