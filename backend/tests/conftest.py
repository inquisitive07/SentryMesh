"""Test setup: point the backend at a throwaway DB *before* app.py is imported (it opens the DB at import)."""
import os
import sys
import tempfile
from pathlib import Path

_tmp = tempfile.mkdtemp(prefix="sentrymesh_test_")
os.environ["SENTRYMESH_DB"] = str(Path(_tmp) / "test.db")
os.environ["SENTRYMESH_SNAPSHOT_DIR"] = str(Path(_tmp) / "snapshots")
os.environ.pop("SENTRYMESH_API_KEY", None)
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
