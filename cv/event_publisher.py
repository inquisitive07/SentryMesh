"""Non-blocking HTTP alert publisher for the SentryMesh CV pipeline (stdlib only; OpenCV optional for snapshots).

Flow: publish_alert() only enqueues, so the CV frame loop never waits on the network. A worker thread posts to
POST /alerts. If the backend is unreachable (or rejects the key) alerts go to an on-disk spool and the publisher
switches to offline mode: it probes GET /ingest/check with backoff, and when the backend is back it replays the
spool oldest-first (metadata.replayed = true). Every alert carries an event_uid, so a replay after an ambiguous
timeout can never create a duplicate on the server.

Outcomes per POST /alerts:
  200/201            delivered (200 = the server already had this event_uid)
  400/413/422/...    rejected for good -> logs/rejected_alerts.jsonl, never retried
  401/403            auth problem -> spooled, loud log, slow probes (fix the key, no restart needed for the server)
  network, 5xx, 408/429 -> retried a few times, then spooled
"""

import base64
import json
import os
import queue
import threading
import time
import urllib.error
import urllib.request
import uuid
from datetime import datetime, timezone
from urllib.parse import urlsplit

# Fixed per-rule confidence scores: rule heuristic, NOT a probability.
RULE_CONFIDENCE = {
    "CROSSED INTO RESTRICTED AREA": 0.90,
    "CLIMBING WALL": 0.85,
    "APPEARED IN LANDING STRIP (possible wall climb)": 0.80,
    "RE-ACQUIRED INTRUDER": 0.75,
}
DEFAULT_RULE_CONFIDENCE = 0.70

DEFAULT_BACKEND_URL = "http://127.0.0.1:8000"
_LOG_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "logs")
DEFAULT_SPOOL_PATH = os.path.join(_LOG_DIR, "unsent_alerts.jsonl")
SPOOL_MAX_EVENTS = 500

SNAPSHOT_MAX_SIDE = 640      # px, longest side
SNAPSHOT_JPEG_QUALITY = 70
SNAPSHOT_MAX_BYTES = 1_400_000  # backend limit is 1,500,000 decoded


def describe_source(spec) -> str:
    """Safe label of a video source for the backend: no credentials, no local folders.

    0 -> 'webcam 0'; rtsp://user:pass@10.0.0.5:554/stream1?token=x -> 'rtsp://10.0.0.5:554';
    C:\\videos\\clip.mp4 -> 'clip.mp4'."""
    spec = str(spec).strip()
    if spec.isdigit():
        return f"webcam {spec}"
    if spec.lower().startswith(("http://", "https://", "rtsp://", "rtsps://")):
        parts = urlsplit(spec)
        host = parts.hostname or "?"
        if ":" in host:  # IPv6 literal
            host = f"[{host}]"
        port = f":{parts.port}" if parts.port else ""
        return f"{parts.scheme}://{host}{port}"[:128]
    return (spec.replace("\\", "/").rsplit("/", 1)[-1] or spec)[:128]


class CVEventPublisher:
    """Queues CV intrusion alerts and posts them to FastAPI POST /alerts on a daemon thread."""

    def __init__(
        self,
        backend_url: str = DEFAULT_BACKEND_URL,
        node_id: str = "cam_01",
        api_key: str | None = None,
        spool_path: str = DEFAULT_SPOOL_PATH,
        queue_size: int = 200,
        timeout_s: float = 3.0,
        retry_delays: tuple[float, ...] = (0.25, 0.5, 1.0),
        rejected_path: str | None = None,
        heartbeat_interval_s: float = 10.0,
        probe_min_s: float = 5.0,
        probe_max_s: float = 30.0,
        auth_probe_s: float = 60.0,
        spool_max: int = SPOOL_MAX_EVENTS,
        dry_run: bool = False,
    ):
        self.base = backend_url.rstrip("/")
        self.endpoint = self.base + "/alerts"
        self.node_id = node_id
        self.api_key = (api_key or os.getenv("SENTRYMESH_API_KEY") or "").strip() or None
        self.spool_path = spool_path
        self.rejected_path = rejected_path or os.path.join(os.path.dirname(spool_path), "rejected_alerts.jsonl")
        self.timeout_s = timeout_s
        self.retry_delays = retry_delays
        self.heartbeat_interval_s = heartbeat_interval_s
        self.probe_min_s = probe_min_s
        self.probe_max_s = probe_max_s
        self.auth_probe_s = auth_probe_s
        self.spool_max = spool_max
        self.dry_run = dry_run  # print events instead of sending them; no threads, no network, no spool

        self.stats = {"sent": 0, "replayed": 0, "spooled": 0, "rejected": 0, "dropped": 0}
        self._fps: float | None = None
        self._source_name: str | None = None

        self._queue: queue.Queue = queue.Queue(maxsize=queue_size)
        self._closing = threading.Event()
        self._abort = threading.Event()
        self._spool_lock = threading.Lock()
        self._inflight = None          # the queued alert the worker is delivering right now (see close())
        self._inflight_lock = threading.Lock()
        self._last_auth_log = float("-inf")

        # Leftovers from a previous run are replayed as soon as the backend answers.
        self._offline = self.spool_count() > 0
        self._probe_delay = probe_min_s
        self._next_probe = 0.0

        self._worker = None
        self._hb_thread = None
        if dry_run:
            return
        self._worker = threading.Thread(target=self._run, name="cv-event-publisher", daemon=True)
        self._worker.start()
        if heartbeat_interval_s and heartbeat_interval_s > 0:
            self._hb_thread = threading.Thread(target=self._hb_loop, name="cv-heartbeat", daemon=True)
            self._hb_thread.start()

    # ------------------------------------------------------------------ public API
    def build_event(
        self,
        *,
        track_id: int,
        reason: str,
        person_confidence: float | None = None,
        mode: str = "both",
        dwell_seconds: float = 0.0,
        snapshot_path: str | None = None,
        source_name: str | None = None,
    ) -> dict:
        confidence = RULE_CONFIDENCE.get(reason, DEFAULT_RULE_CONFIDENCE)
        return {
            "node_id": self.node_id,
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "class": "perimeter_breach",
            "source": "cv",
            "reason": reason[:120],
            "verified": False,
            "confidence": confidence,
            "event_uid": uuid.uuid4().hex,
            "metadata": {
                "track_id": int(track_id),
                "person_confidence": round(float(person_confidence), 4)
                if person_confidence is not None
                else None,
                "mode": mode,
                "dwell_seconds": round(float(dwell_seconds), 2),
                "source_name": source_name,
            },
            # Local only: read and uploaded at send time, stripped from the request. Never sent as a path.
            "snapshot_path": snapshot_path,
        }

    def publish_alert(
        self,
        *,
        track_id: int,
        reason: str,
        person_confidence: float | None = None,
        mode: str = "both",
        dwell_seconds: float = 0.0,
        snapshot_path: str | None = None,
        source_name: str | None = None,
    ) -> None:
        """Enqueue a CV alert without blocking or raising into the CV frame loop."""
        try:
            event = self.build_event(
                track_id=track_id,
                reason=reason,
                person_confidence=person_confidence,
                mode=mode,
                dwell_seconds=dwell_seconds,
                snapshot_path=snapshot_path,
                source_name=source_name,
            )
        except Exception as exc:
            print(f"[cv-pub] warning: failed to build alert: {exc}")
            return
        if self.dry_run:
            print("[cv-pub] event (not sent): " + json.dumps(event))
            return
        try:
            self._queue.put_nowait(event)
        except queue.Full:
            self._spool(event, "queue full")
        except Exception as exc:
            print(f"[cv-pub] warning: failed to enqueue alert: {exc}")

    def set_status(self, fps: float | None = None, source_name: str | None = None) -> None:
        """Optional live values included in the next heartbeat (cheap; safe to call every frame batch)."""
        if fps is not None:
            self._fps = float(fps)
        if source_name is not None:
            self._source_name = source_name

    def check_backend(self) -> tuple[bool, str]:
        """Startup preflight (GET /ingest/check). Never raises. Returns (ok, human-readable message)."""
        status, text = self._request("GET", "/ingest/check")
        kind = self._classify(status)
        if kind == "ok":
            return True, f"backend reachable at {self.base} (auth ok)"
        if kind == "auth":
            return False, (f"backend at {self.base} rejected the API key (HTTP {status}); "
                           "check --api-key / SENTRYMESH_API_KEY against the server's SENTRYMESH_API_KEY")
        if status is None:
            return False, f"cannot reach backend at {self.base}: {text}"
        return False, f"backend at {self.base} answered HTTP {status}: {text[:200]}"

    def spool_count(self) -> int:
        with self._spool_lock:
            return len(self._read_lines())

    def flush(self, timeout: float = 10.0) -> bool:
        """Wait until every queued alert has been handled (sent, spooled or rejected). For tests and tools."""
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if self._queue.unfinished_tasks == 0:
                return True
            time.sleep(0.02)
        return self._queue.unfinished_tasks == 0

    def close(self, timeout: float = 3.0) -> None:
        self._closing.set()
        if self._worker is None:  # dry run
            return
        self._worker.join(timeout=timeout)
        if self._worker.is_alive():
            self._abort.set()
            self._worker.join(timeout=1.0)
        if self._worker.is_alive():
            # Still blocked inside a network call (dead Wi-Fi; on Windows even a refused connect takes ~2 s) and the
            # process is about to exit, which would kill the daemon thread mid-call and lose the alert. Spool the
            # in-flight alert and everything still queued from here. The worker sees it no longer owns the alert
            # (_claim_inflight) so nothing is spooled twice. A replay after an ambiguous send is safe: event_uid.
            with self._inflight_lock:
                stuck, self._inflight = self._inflight, None
            if stuck is not None:
                self._spool(stuck, "publisher stopped during delivery")
            while True:
                try:
                    pending = self._queue.get_nowait()
                except queue.Empty:
                    break
                try:
                    self._spool(pending, "publisher stopped before delivery")
                finally:
                    self._queue.task_done()
        if self._hb_thread is not None:
            self._hb_thread.join(timeout=1.0)

    # ------------------------------------------------------------------ HTTP
    def _request(self, method: str, path: str, payload: dict | None = None, timeout: float | None = None):
        """Returns (status, body_text). status is None when the backend could not be reached at all."""
        data = json.dumps(payload).encode("utf-8") if payload is not None else None
        headers = {"Content-Type": "application/json"} if data is not None else {}
        if self.api_key:
            headers["X-SentryMesh-Key"] = self.api_key
        req = urllib.request.Request(self.base + path, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=timeout or self.timeout_s) as resp:
                return resp.status, resp.read(2000).decode("utf-8", "replace")
        except urllib.error.HTTPError as exc:
            try:
                text = exc.read(2000).decode("utf-8", "replace")
            except Exception:
                text = ""
            return exc.code, text
        except Exception as exc:  # URLError, timeout, connection reset, bad header encoding
            return None, str(exc)

    @staticmethod
    def _classify(status: int | None) -> str:
        if status is None:
            return "retry"
        if 200 <= status < 300:
            return "ok"
        if status in (401, 403):
            return "auth"
        if status in (408, 429) or status >= 500:
            return "retry"
        return "rejected"  # 400, 404, 413, 422, ...: resending the same bytes will not help

    def _encode_snapshot(self, path: str | None) -> str | None:
        """Resize to ~640px JPEG q70 (needs OpenCV) and base64 it. Falls back to the raw file if small enough."""
        if not path or not os.path.isfile(path):
            return None
        try:
            raw = None
            try:
                import cv2

                img = cv2.imread(path)
                if img is not None:
                    h, w = img.shape[:2]
                    scale = SNAPSHOT_MAX_SIDE / max(h, w)
                    if scale < 1.0:
                        img = cv2.resize(img, (int(w * scale), int(h * scale)), interpolation=cv2.INTER_AREA)
                    ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, SNAPSHOT_JPEG_QUALITY])
                    if ok:
                        raw = buf.tobytes()
            except ImportError:
                pass
            if raw is None:
                with open(path, "rb") as fh:
                    raw = fh.read(SNAPSHOT_MAX_BYTES + 1)
            if len(raw) > SNAPSHOT_MAX_BYTES:
                print(f"[cv-pub] warning: snapshot {path} too large to upload; sending the alert without it")
                return None
            return base64.b64encode(raw).decode("ascii")
        except Exception as exc:
            print(f"[cv-pub] warning: could not read snapshot {path}: {exc}")
            return None

    def _send(self, event: dict):
        payload = {k: v for k, v in event.items() if k != "snapshot_path"}
        snap = self._encode_snapshot(event.get("snapshot_path"))
        if snap:
            payload["snapshot_b64"] = snap
        status, text = self._request("POST", "/alerts", payload)
        return self._classify(status), status, text

    def _deliver(self, event: dict):
        """POST with retries for transient failures. Returns (kind, status, text) of the last attempt."""
        result = ("retry", None, "")
        for attempt in range(1 + len(self.retry_delays)):
            result = self._send(event)
            if result[0] != "retry":
                break
            if attempt < len(self.retry_delays) and (self._closing.is_set()
                                                     or self._closing.wait(self.retry_delays[attempt])):
                break  # shutting down: a failed alert is spooled and replayed next run, not retried here
        return result

    def _resolve(self, event: dict, kind: str, status, text: str, replay: bool = False) -> bool:
        """True when the event is finished (delivered or permanently rejected) and must not be spooled again."""
        if kind == "ok":
            self.stats["sent"] += 1
            if replay:
                self.stats["replayed"] += 1
            return True
        if kind == "rejected":
            self.stats["rejected"] += 1
            print(f"[cv-pub] ERROR: backend rejected alert (HTTP {status}); not retrying: {text[:200]}")
            self._append_line(self.rejected_path, json.dumps({"status": status, "error": text[:500], "event": event}))
            return True
        if kind == "auth":
            now = time.monotonic()
            if now - self._last_auth_log > 60:
                self._last_auth_log = now
                print(f"[cv-pub] ERROR: backend refused the API key (HTTP {status}). Alerts are being spooled; "
                      f"fix --api-key / SENTRYMESH_API_KEY. Retrying every {self.auth_probe_s:g}s.")
        return False

    # ------------------------------------------------------------------ spool (jsonl, oldest first)
    def _read_lines(self) -> list[str]:
        try:
            with open(self.spool_path, "r", encoding="utf-8") as fh:
                return [ln.rstrip("\n") for ln in fh if ln.strip()]
        except FileNotFoundError:
            return []

    def _write_lines(self, lines: list[str]) -> None:
        os.makedirs(os.path.dirname(self.spool_path) or ".", exist_ok=True)
        tmp = self.spool_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            fh.write("".join(ln + "\n" for ln in lines))
        os.replace(tmp, self.spool_path)

    @staticmethod
    def _append_line(path: str, line: str) -> None:
        try:
            os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
            with open(path, "a", encoding="utf-8") as fh:
                fh.write(line + "\n")
        except Exception as exc:
            print(f"[cv-pub] warning: could not write {path}: {exc}")

    def _spool(self, event: dict, why: str) -> None:
        try:
            with self._spool_lock:
                lines = self._read_lines()
                lines.append(json.dumps(event))
                if len(lines) > self.spool_max:
                    dropped = len(lines) - self.spool_max
                    lines = lines[dropped:]
                    self.stats["dropped"] += dropped
                    print(f"[cv-pub] warning: spool full ({self.spool_max}); dropped {dropped} oldest alert(s)")
                self._write_lines(lines)
            self.stats["spooled"] += 1
            print(f"[cv-pub] warning: alert not delivered ({why}); spooled to {self.spool_path}")
        except Exception as exc:
            print(f"[cv-pub] warning: failed to spool unsent alert ({why}; {exc})")

    def _spool_peek(self) -> str | None:
        with self._spool_lock:
            lines = self._read_lines()
            return lines[0] if lines else None

    def _spool_pop(self, line: str) -> None:
        with self._spool_lock:
            lines = self._read_lines()
            if line in lines:
                lines.remove(line)  # first occurrence; normally index 0
                self._write_lines(lines)

    # ------------------------------------------------------------------ worker
    def _go_offline(self, kind: str) -> None:
        if not self._offline:
            self._offline = True
            self._probe_delay = self.probe_min_s
            print("[cv-pub] backend unavailable: switching to offline mode (spooling alerts)")
        delay = self.auth_probe_s if kind == "auth" else self._probe_delay
        self._next_probe = time.monotonic() + delay

    def _claim_inflight(self, event: dict) -> bool:
        """True if `event` is still ours. False if close() already took it (and spooled it) while we were blocked."""
        with self._inflight_lock:
            mine = self._inflight is event
            if mine:
                self._inflight = None
            return mine

    def _process_queued(self, event: dict):
        """Try to deliver. Returns (why_to_spool, offline_kind); (None, None) when the event is finished."""
        if self._offline:
            return "offline", None
        kind, status, text = self._deliver(event)
        if self._resolve(event, kind, status, text):
            return None, None
        return (f"HTTP {status}" if status else text or "unreachable"), kind

    def _probe_and_drain(self) -> None:
        status, text = self._request("GET", "/ingest/check")
        kind = self._classify(status)
        if kind == "ok":
            self._offline = False
            self._probe_delay = self.probe_min_s
            n = self.spool_count()
            if n:
                print(f"[cv-pub] backend reachable again; replaying {n} spooled alert(s)")
            self._drain_spool()
            return
        if kind == "auth":
            self._resolve({}, "auth", status, text)  # rate-limited loud log
            self._next_probe = time.monotonic() + self.auth_probe_s
        else:
            self._probe_delay = min(self._probe_delay * 2, self.probe_max_s)
            self._next_probe = time.monotonic() + self._probe_delay

    def _drain_spool(self) -> None:
        while not self._abort.is_set():
            line = self._spool_peek()
            if line is None:
                return
            try:
                event = json.loads(line)
                if not isinstance(event, dict):
                    raise ValueError("not an object")
            except ValueError:
                print("[cv-pub] warning: dropping corrupt spool line")
                self._spool_pop(line)
                continue
            if isinstance(event.get("metadata"), dict):
                event["metadata"]["replayed"] = True
            kind, status, text = self._deliver(event)
            if self._resolve(event, kind, status, text, replay=True):
                self._spool_pop(line)
                continue
            self._go_offline(kind)  # keep the rest in the spool for the next probe
            return

    def _run(self) -> None:
        while not self._abort.is_set():
            try:
                event = self._queue.get(timeout=0.1)
            except queue.Empty:
                event = None
            if event is not None:
                with self._inflight_lock:
                    self._inflight = event
                why, kind = None, None
                try:
                    why, kind = self._process_queued(event)
                except Exception as exc:  # the worker must survive anything
                    print(f"[cv-pub] error handling alert: {exc!r}")
                    why, kind = "internal error", "retry"
                try:
                    if self._claim_inflight(event) and why:
                        self._spool(event, why)
                        if kind:
                            self._go_offline(kind)
                finally:
                    self._queue.task_done()
            elif self._closing.is_set():
                if self._offline and time.monotonic() >= self._next_probe:
                    # A short run (or a clip that ends at once) must still flush a spool left by an earlier run.
                    try:
                        self._probe_and_drain()
                    except Exception as exc:
                        print(f"[cv-pub] error during probe/replay: {exc!r}")
                break
            if self._offline and time.monotonic() >= self._next_probe:
                try:
                    self._probe_and_drain()
                except Exception as exc:
                    print(f"[cv-pub] error during probe/replay: {exc!r}")
                    self._next_probe = time.monotonic() + self.probe_max_s

        # Anything still queued when we stop goes to the spool, so a shutdown never loses an alert.
        while True:
            try:
                event = self._queue.get_nowait()
            except queue.Empty:
                break
            try:
                self._spool(event, "publisher stopped before delivery")
            finally:
                self._queue.task_done()

    def _hb_loop(self) -> None:
        """Link-status ping (POST /cv/heartbeat) so the dashboard can show whether this camera is connected."""
        while True:
            payload = {"node_id": self.node_id, "spooled": self.spool_count()}
            if self._fps is not None:
                payload["fps"] = round(self._fps, 2)
            if self._source_name:
                payload["source_name"] = self._source_name[:128]
            self._request("POST", "/cv/heartbeat", payload, timeout=2.0)  # failures are expected while offline
            if self._closing.wait(self.heartbeat_interval_s):
                return