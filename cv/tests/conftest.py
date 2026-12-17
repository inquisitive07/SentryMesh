import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # cv/


import json  # noqa: E402
import socket  # noqa: E402
import tempfile  # noqa: E402
import threading  # noqa: E402
import time  # noqa: E402
import urllib.request  # noqa: E402

import pytest  # noqa: E402

LIVE_KEY = "live-key"


@pytest.fixture(scope="module")
def live_backend():
    """The real FastAPI backend on a free local port with a throwaway DB (skips if its deps are missing)."""
    uvicorn = pytest.importorskip("uvicorn")
    pytest.importorskip("fastapi")
    tmp = tempfile.mkdtemp(prefix="sentrymesh_live_")
    os.environ.setdefault("SENTRYMESH_DB", os.path.join(tmp, "live.db"))
    os.environ["SENTRYMESH_SNAPSHOT_DIR"] = os.path.join(tmp, "snapshots")
    os.environ["SENTRYMESH_API_KEY"] = LIVE_KEY
    backend_dir = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "backend")
    sys.path.insert(0, backend_dir)
    import app as backend

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    srv = uvicorn.Server(uvicorn.Config(backend.app, host="127.0.0.1", port=port, log_level="warning"))
    t = threading.Thread(target=srv.run, daemon=True)
    t.start()
    end = time.monotonic() + 8
    while not srv.started and time.monotonic() < end:
        time.sleep(0.05)
    assert srv.started

    class B:
        url = f"http://127.0.0.1:{port}"
        key = LIVE_KEY

        @staticmethod
        def get(path):
            with urllib.request.urlopen(B.url + path, timeout=3) as r:
                return r.status, r.headers, r.read()

        @staticmethod
        def events(node_id):
            rows = json.loads(B.get("/events?source=cv&limit=500")[2])
            return [e for e in rows if e["node_id"] == node_id]

    yield B
    srv.should_exit = True
    t.join(timeout=5)
    os.environ.pop("SENTRYMESH_API_KEY", None)
