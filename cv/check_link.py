"""Check that this computer can reach the SentryMesh backend and that the API key is accepted.

  python cv/check_link.py                                  # backend on this computer
  python cv/check_link.py --backend-url http://<ip>:8000   # backend on another laptop
  python cv/check_link.py --send-test                      # also send ONE labelled test alert

The key is taken from --api-key or SENTRYMESH_API_KEY and is never printed. A test alert that cannot be
delivered is discarded, never replayed. Exit code 0 = OK, 1 = problem.
"""
import argparse
import json
import os
import socket
import sys
import tempfile
import urllib.error
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from event_publisher import DEFAULT_BACKEND_URL, CVEventPublisher  # noqa: E402


def preflight(url: str, api_key: str | None, timeout: float = 3.0) -> tuple[bool, str]:
    """GET /ingest/check. Returns (ok, explanation). Uses urllib directly to tell failures apart."""
    url = url.rstrip("/")
    headers = {"X-SentryMesh-Key": api_key} if api_key else {}
    timed_out = (f"No answer from {url} within {timeout:g}s. Check the IP address, that both laptops are on the "
                 "same network, and that Windows Firewall on the backend laptop allows TCP port 8000.")
    try:
        with urllib.request.urlopen(urllib.request.Request(url + "/ingest/check", headers=headers),
                                    timeout=timeout) as resp:
            body = json.loads(resp.read(2000))
        if not (isinstance(body, dict) and body.get("ok") is True):
            raise ValueError("unexpected reply")
    except urllib.error.HTTPError as exc:
        detail = exc.read(2000).decode("utf-8", "replace")
        if exc.code == 401:
            return False, ("The backend is running but needs an API key and none was sent. "
                           "Set SENTRYMESH_API_KEY to the server's key.")
        if exc.code == 403 and "not set on the server" in detail:
            return False, ("The backend has no API key, so it only accepts its own computer. "
                           "Start it with serve.py (or run_server.cmd), which creates one.")
        if exc.code == 403:
            return False, "Wrong API key. Use exactly the SENTRYMESH_API_KEY value from the server's backend/.env."
        if exc.code == 404:
            return False, f"{url} answered, but has no /ingest/check. Wrong port, or an old backend version."
        return False, f"The backend answered HTTP {exc.code}. Look at the server window for the error."
    except urllib.error.URLError as exc:
        if isinstance(exc.reason, socket.gaierror):
            return False, f"Cannot find a computer by that name in {url}. Check the spelling, or use the IP address."
        if isinstance(exc.reason, socket.timeout):
            return False, timed_out
        return False, f"Cannot connect to {url} ({exc.reason}). Is the backend running, and is the port right?"
    except socket.timeout:
        return False, timed_out
    except ValueError:  # not JSON, not ours, or an unusable URL
        return False, f"{url} is not a SentryMesh backend URL (expected something like http://192.168.1.20:8000)."
    except OSError as exc:
        return False, f"Connection to {url} failed: {exc}"
    if body.get("auth") == "key":
        return True, f"Backend reachable at {url}. API key accepted."
    return True, (f"Backend reachable at {url}. The server has no API key, so none was checked "
                  "(only this computer can send alerts).")


def send_test(url: str, api_key: str | None, node_id: str) -> bool:
    """One labelled CV alert through the real publisher, with a throwaway spool."""
    with tempfile.TemporaryDirectory(prefix="sm_check_", ignore_cleanup_errors=True) as tmp:
        pub = CVEventPublisher(url, node_id=node_id, api_key=api_key, spool_path=os.path.join(tmp, "unsent.jsonl"),
                               heartbeat_interval_s=0, retry_delays=(0.25, 0.5))
        pub.publish_alert(track_id=0, reason="TEST ALERT (check_link, not a real breach)",
                          source_name="check_link")
        pub.flush(3 * pub.timeout_s + 2)
        pub.close()
        return pub.stats["sent"] == 1


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--backend-url", default=os.getenv("SENTRYMESH_BACKEND_URL") or DEFAULT_BACKEND_URL)
    ap.add_argument("--api-key", default=None, help="falls back to SENTRYMESH_API_KEY")
    ap.add_argument("--node-id", default="cam_01")
    ap.add_argument("--timeout", type=float, default=3.0, help="seconds to wait for the backend (default 3)")
    ap.add_argument("--send-test", action="store_true", help="send one test alert (it will show on the dashboard)")
    a = ap.parse_args(argv)
    key = (a.api_key or os.getenv("SENTRYMESH_API_KEY") or "").strip() or None
    if key and not (key.isascii() and key.isprintable()):
        print("FAIL: the API key contains characters that cannot be sent. Copy it again from backend/.env.")
        return 1

    ok, message = preflight(a.backend_url, key, a.timeout)
    print(("OK:   " if ok else "FAIL: ") + message)
    if not ok:
        if a.send_test:
            print("Test alert not sent.")
        return 1
    if not a.send_test:
        return 0
    if send_test(a.backend_url, key, a.node_id):
        print(f"OK:   test alert delivered. Look for it on the dashboard under CV (camera {a.node_id}).")
        return 0
    print("FAIL: test alert not delivered. It was discarded and will not be replayed.")
    return 1


if __name__ == "__main__":
    sys.exit(main())
