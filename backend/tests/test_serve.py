"""backend/serve.py: .env handling and a real launch from outside the backend folder."""
import json
import os
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import pytest

import serve


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for name in ("SENTRYMESH_API_KEY", "MQTT_PORT"):
        monkeypatch.setenv(name, "")  # registers restore
        monkeypatch.delenv(name)


def test_key_generated_once_then_reused(tmp_path):
    env = tmp_path / ".env"
    assert serve.load_settings(env) == "generated"
    key = os.environ["SENTRYMESH_API_KEY"]
    assert len(key) >= 32
    before = env.read_bytes()
    del os.environ["SENTRYMESH_API_KEY"]
    assert serve.load_settings(env) == "file"
    assert os.environ["SENTRYMESH_API_KEY"] == key and env.read_bytes() == before


def test_empty_key_is_filled_and_other_lines_kept(tmp_path):
    env = tmp_path / ".env"
    env.write_text("\ufeff# mine\nSENTRYMESH_API_KEY=\nMQTT_PORT=1999\n", encoding="utf-8")
    assert serve.load_settings(env) == "generated"
    text = env.read_text(encoding="utf-8")
    assert "# mine" in text and "MQTT_PORT=1999" in text and text.count("SENTRYMESH_API_KEY=") == 1
    assert os.environ["MQTT_PORT"] == "1999"


def test_terminal_variable_wins_and_nothing_is_written(tmp_path, monkeypatch):
    monkeypatch.setenv("SENTRYMESH_API_KEY", "from-terminal")
    env = tmp_path / ".env"
    assert serve.load_settings(env) == "terminal"
    assert os.environ["SENTRYMESH_API_KEY"] == "from-terminal" and not env.exists()


def test_launch_from_another_folder(tmp_path):
    """Flat imports must work, the key must be enforced and never printed."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    key = "launch-test-key"
    env = {**os.environ, "SENTRYMESH_API_KEY": key, "SENTRYMESH_DB": str(tmp_path / "s.db"), "MQTT_PORT": "1"}
    script = Path(__file__).resolve().parents[1] / "serve.py"
    proc = subprocess.Popen([sys.executable, str(script), "--host", "127.0.0.1", "--port", str(port)],
                            cwd=tmp_path, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    try:
        req = urllib.request.Request(f"http://127.0.0.1:{port}/ingest/check", headers={"X-SentryMesh-Key": key})
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        end = time.monotonic() + 15
        while True:
            try:
                with opener.open(req, timeout=2) as r:
                    assert json.load(r) == {"ok": True, "auth": "key"}
                break
            except OSError:
                assert proc.poll() is None and time.monotonic() < end, "server did not start"
                time.sleep(0.1)
    finally:
        proc.terminate()
        output = proc.communicate(timeout=10)[0]
    assert key not in output
