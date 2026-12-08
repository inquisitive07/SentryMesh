"""Which configured site (geo.sites in config.yaml) is a location inside?

    python -m sim.sites 12.92300 77.50310          -> the site name, or "outside all sites"
    python -m sim.sites --list                      -> all sites (corners filled in or still to be added)
"""
from __future__ import annotations

import argparse
from pathlib import Path

import yaml

from .geo import active_site, site_at, sites

CONFIG = Path(__file__).resolve().parent.parent / "config.yaml"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("lat", nargs="?", type=float)
    ap.add_argument("lon", nargs="?", type=float)
    ap.add_argument("--list", action="store_true", help="list the configured sites")
    ap.add_argument("--config", default=str(CONFIG))
    a = ap.parse_args(argv)
    cfg = yaml.safe_load(open(a.config, encoding="utf-8"))
    if a.list or a.lat is None or a.lon is None:
        act = (active_site(cfg) or {}).get("id")
        for st in sites(cfg):
            n = len(st.get("corners") or [])
            mark = " (active: simulation runs here)" if st.get("id") == act else ""
            print(f"{st.get('id')}: {st.get('name')} - {f'{n} corners' if n else 'corners to be added'}{mark}")
        return
    st = site_at(cfg, a.lat, a.lon)
    print(f"inside {st['id']}: {st['name']}" if st else "outside all sites")


if __name__ == "__main__":
    main()
