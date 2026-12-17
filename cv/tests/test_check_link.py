"""cv/check_link.py: diagnoses, test alert delivery and clean-up after a failed delivery."""
import json
import socket
import tempfile
import threading
import urllib.error
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

import check_link


@pytest.fixture(autouse=True)
def isolated(monkeypatch, tmp_path):
    for name in ("SENTRYMESH_API_KEY", "SENTRYMESH_BACKEND_URL", "http_proxy", "HTTP_PROXY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))


def fake_server(get=(200, {"ok": True, "auth": "key"}), post_status=201):
    class H(BaseHTTPRequestHandler):
        def reply(self, status, body):
            data = body if isinstance(body, bytes) else json.dumps(body).encode()
            self.send_response(status)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            self.reply(*get)

        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            self.reply(post_status, {"id": 1})

        def log_message(self, *a):
            pass

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_port}"


@pytest.mark.parametrize("reply, ok, expected", [
    ((200, {"ok": True, "auth": "key"}), True, "API key accepted"),
    ((200, {"ok": True, "auth": "loopback"}), True, "none was checked"),
    ((401, {"detail": "Missing header"}), False, "none was sent"),
    ((403, {"detail": "Invalid API key"}), False, "Wrong API key"),
    ((403, {"detail": "SENTRYMESH_API_KEY is not set on the server"}), False, "has no API key"),
    ((404, {}), False, "no /ingest/check"),
    ((503, {}), False, "HTTP 503"),
    ((200, b"<html>"), False, "not a SentryMesh"),
])
def test_diagnoses(reply, ok, expected):
    srv, url = fake_server(get=reply)
    try:
        result = check_link.preflight(url, "k")
    finally:
        srv.shutdown()
    assert result[0] is ok and expected in result[1]
    if reply[1] == {"ok": True, "auth": "loopback"}:
        assert "accepted" not in result[1]


@pytest.mark.parametrize("error, expected", [
    (socket.timeout(), "No answer"),
    (urllib.error.URLError(socket.timeout()), "No answer"),
    (urllib.error.URLError(socket.gaierror()), "by that name"),
    (urllib.error.URLError(ConnectionRefusedError()), "Cannot connect"),
])
def test_network_errors(monkeypatch, error, expected):
    def boom(*a, **k):
        raise error

    monkeypatch.setattr(check_link.urllib.request, "urlopen", boom)
    ok, message = check_link.preflight("http://example:8000", None)
    assert not ok and expected in message


def test_failed_delivery_is_discarded(tmp_path, capsys):
    srv, url = fake_server(post_status=503)
    try:
        assert check_link.main(["--backend-url", url, "--api-key", "secret-key", "--send-test"]) == 1
    finally:
        srv.shutdown()
    out = capsys.readouterr().out
    assert "discarded and will not be replayed" in out and "secret-key" not in out
    assert list(tmp_path.iterdir()) == []


def test_send_test_against_real_backend(live_backend, capsys):
    args = ["--backend-url", live_backend.url, "--api-key", live_backend.key, "--node-id", "cam_check", "--send-test"]
    assert check_link.main(args) == 0
    events = live_backend.events("cam_check")
    assert len(events) == 1 and events[0]["reason"].startswith("TEST ALERT")
    assert live_backend.key not in capsys.readouterr().out
