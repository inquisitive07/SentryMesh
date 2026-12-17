"""LAN launcher for the SentryMesh backend. It does not change how the backend works.

    python serve.py                      # listens on 0.0.0.0:8000
    python serve.py --host 127.0.0.1     # this computer only

Settings come from backend/.env (KEY=VALUE lines). If there is no SENTRYMESH_API_KEY yet, one is generated
and saved there, so every later launch uses the same key. The key is never printed. A variable already set
in the terminal takes priority over the file.
"""
import argparse
import importlib.util
import os
import secrets
import socket
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent
ENV_PATH = BACKEND_DIR / ".env"
KEY_NAME = "SENTRYMESH_API_KEY"
REQUIRED = ("fastapi", "uvicorn", "paho")


def read_env(path: Path) -> dict:
    try:
        text = path.read_text(encoding="utf-8-sig")  # -sig: Notepad may add a BOM
    except FileNotFoundError:
        return {}
    except UnicodeError:
        raise SystemExit(f"Cannot read {path}: save it as UTF-8 (in Notepad: Save As > Encoding > UTF-8).")
    values = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        name, value = line.split("=", 1)
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        values[name.strip()] = value
    return values


def save_key(path: Path, key: str) -> None:
    """Set the key line, keeping every other line of an existing file."""
    if path.exists():
        lines = path.read_text(encoding="utf-8-sig").splitlines()
    else:
        lines = ["# SentryMesh local settings. Contains a secret: never commit or share this file."]
    lines = [ln for ln in lines if ln.split("=", 1)[0].strip() != KEY_NAME]
    lines.append(f"{KEY_NAME}={key}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def load_settings(path: Path = ENV_PATH) -> str:
    """Put .env values into os.environ, creating the API key if needed. Returns where the key came from."""
    from_terminal = os.environ.get(KEY_NAME, "").strip()
    values = read_env(path)
    for name, value in values.items():
        if value and not os.environ.get(name):
            os.environ[name] = value
    if from_terminal:
        source = "terminal"
    elif values.get(KEY_NAME):
        source = "file"
    else:
        key = secrets.token_urlsafe(32)
        save_key(path, key)
        os.environ[KEY_NAME] = key
        source = "generated"
    key = os.environ[KEY_NAME].strip()
    if not (key.isascii() and key.isprintable()):
        raise SystemExit(f"{KEY_NAME} may only contain plain English letters, digits and symbols.")
    os.environ[KEY_NAME] = key
    return source


def lan_ip() -> str | None:
    """This computer's address on the local network (sends no data)."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("10.255.255.255", 1))
            return s.getsockname()[0]
    except OSError:
        return None


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Start the SentryMesh backend")
    ap.add_argument("--host", default="0.0.0.0", help="default 0.0.0.0 (reachable from the local network)")
    ap.add_argument("--port", type=int, default=8000)
    args = ap.parse_args(argv)

    missing = [m for m in REQUIRED if importlib.util.find_spec(m) is None]
    if missing:
        print(f"Missing Python packages: {', '.join(missing)}\nInstall them with:\n"
              f'  "{sys.executable}" -m pip install -r "{BACKEND_DIR / "requirements.txt"}"')
        return 1

    source = load_settings()
    if source == "generated":
        print(f"Created a new API key and saved it in {ENV_PATH}")
    elif source == "file":
        print(f"Using the API key saved in {ENV_PATH}")
    else:
        print(f"Using the {KEY_NAME} set in this terminal (it overrides backend/.env)")
    ip = lan_ip()
    print(f"Backend on this computer: http://127.0.0.1:{args.port}")
    if args.host == "0.0.0.0" and ip:
        print(f"From another laptop:      http://{ip}:{args.port}")

    # The backend uses flat imports (import db), so run from inside backend/.
    os.chdir(BACKEND_DIR)
    sys.path.insert(0, str(BACKEND_DIR))
    import uvicorn

    uvicorn.run("app:app", host=args.host, port=args.port)
    return 0


if __name__ == "__main__":
    sys.exit(main())
