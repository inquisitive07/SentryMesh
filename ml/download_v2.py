"""Download acoustic_device_v2.joblib from the GitHub Release (tag ml-v2) into ml/models/.

Usage (from ml/):
    python download_v2.py
    python download_v2.py --force
"""
import argparse
import sys
import urllib.error
import urllib.request
from pathlib import Path

from config import ROOT

DEFAULT_URL = "https://github.com/inquisitive07/SentryMesh/releases/download/ml-v2/acoustic_device_v2.joblib"
DEST = ROOT / "models" / "acoustic_device_v2.joblib"


def download(url=DEFAULT_URL, dest=DEST, force=False):
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists() and not force:
        print(f"Already present: {dest} ({dest.stat().st_size / (1024 * 1024):.1f} MB). Use --force to re-download.")
        return dest
    tmp = dest.with_suffix(".joblib.part")
    print(f"Downloading {url} -> {dest} ...")
    try:
        with urllib.request.urlopen(url, timeout=60) as resp, open(tmp, "wb") as out:
            total = int(resp.headers.get("Content-Length") or 0)
            done = 0
            while True:
                chunk = resp.read(1024 * 1024)
                if not chunk:
                    break
                out.write(chunk)
                done += len(chunk)
                if total:
                    print(f"\r  {done / (1024 * 1024):.1f} / {total / (1024 * 1024):.1f} MB ({done / total:.0%})", end="", flush=True)
        print()
    except (urllib.error.URLError, OSError) as exc:
        if tmp.exists():
            tmp.unlink()
        sys.exit(
            f"Download failed ({exc}). Ensure release tag 'ml-v2' has asset 'acoustic_device_v2.joblib', "
            f"or place it manually in {dest.parent} (see ml/models/README_v2.md)."
        )
    if tmp.stat().st_size < 1_000_000:
        tmp.unlink()
        sys.exit("Downloaded file is unexpectedly small; aborting.")
    tmp.replace(dest)
    print(f"Saved {dest} ({dest.stat().st_size / (1024 * 1024):.1f} MB)")
    return dest


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--url", default=DEFAULT_URL, help="Release asset URL")
    ap.add_argument("--force", action="store_true", help="Overwrite existing file")
    args = ap.parse_args()
    download(url=args.url, force=args.force)
