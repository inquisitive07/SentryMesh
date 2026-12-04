"""Run a scenario: python -m sim.run --scenario <name> [--speed 2] [--no-mqtt] [--seed 1]

Writes simulation/runs/<timestamp>_<scenario>_s<seed>/ with events.csv, ticks.csv, alerts.csv, messages.csv
(every MQTT message the nodes published, for correlator replay) + scenario/config copies.
"""
from __future__ import annotations

import argparse
import csv
import json
import shutil
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import yaml

from .engine import Simulation
from .publisher import MqttPublisher, NullPublisher

SIM_DIR = Path(__file__).resolve().parent.parent
SCENARIO_DIR = SIM_DIR / "scenarios"
RUNS_DIR = SIM_DIR / "runs"

EVENT_COLS = ["t", "timestamp", "event_id", "type", "strength", "x", "y", "fence_s", "fence_dist_m"]
TICK_COLS = ["t", "timestamp", "node_id", "online", "nearest_event_id", "nearest_event_type", "nearest_distance_m",
             "dominant_source", "classifier_input", "snr_vib_db", "snr_ac_db", "detected", "predicted_class",
             "confidence", "alert"]
ALERT_COLS = ["t", "timestamp", "node_id", "class", "confidence", "verified", "source_event_id", "source_type",
              "source_distance_m", "published", "payload"]
MESSAGE_COLS = ["t", "timestamp", "topic", "payload"]


def load_yaml(path: Path) -> dict:
    with open(path, encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def scenario_path(name: str) -> Path:
    p = Path(name)
    if p.suffix in (".yaml", ".yml") and p.exists():
        return p
    p = SCENARIO_DIR / f"{name}.yaml"
    if not p.exists():
        names = sorted(x.stem for x in SCENARIO_DIR.glob("*.yaml"))
        raise SystemExit(f"Unknown scenario {name!r}. Available: {', '.join(names)}")
    return p


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--scenario", required=True, help="name in simulation/scenarios/ or a path to a .yaml")
    ap.add_argument("--speed", type=float, default=1.0, help="sim seconds per wall second (MQTT mode)")
    ap.add_argument("--no-mqtt", action="store_true", help="do not publish; run as fast as possible")
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--config", default=str(SIM_DIR / "config.yaml"))
    ap.add_argument("--host", help="override mqtt.host")
    ap.add_argument("--port", type=int, help="override mqtt.port")
    ap.add_argument("--quiet", action="store_true", help="do not print each alert")
    a = ap.parse_args(argv)
    if a.speed <= 0:
        ap.error("--speed must be > 0")

    cfg = load_yaml(Path(a.config))
    spath = scenario_path(a.scenario)
    scenario = load_yaml(spath)
    name = scenario.get("name", spath.stem)

    if a.no_mqtt:
        pub = NullPublisher()
    else:
        m = cfg["mqtt"]
        pub = MqttPublisher(a.host or m["host"], a.port or int(m["port"]), int(m.get("qos", 1)))

    sim = Simulation(cfg, scenario, seed=a.seed, publisher=pub)
    start_utc = datetime.now(timezone.utc)
    base = RUNS_DIR / f"{start_utc.strftime('%Y%m%d_%H%M%S')}_{name}_s{a.seed}"
    run_dir, k = base, 1
    while run_dir.exists():  # back-to-back runs in the same second must not overwrite each other
        k += 1
        run_dir = base.with_name(f"{base.name}_{k}")
    run_dir.mkdir(parents=True)
    shutil.copy(spath, run_dir / "scenario.yaml")
    with open(run_dir / "config_used.yaml", "w", encoding="utf-8") as f:
        yaml.safe_dump(sim.cfg, f, sort_keys=False)

    def clock(t: float) -> datetime:
        # MQTT mode: real wall-clock time (so the dashboard shows live times). Offline: start + sim time.
        return datetime.now(timezone.utc) if pub.enabled else start_utc + timedelta(seconds=t)

    print(f"Scenario {name}: {scenario.get('description', '').strip()}")
    print(f"Nodes: {', '.join(f'{s.node_id}@s={s.s:.0f}m' for s in sim.world.nodes)}")
    print(f"Duration {sim.duration:.0f} s, seed {a.seed}, "
          f"{'MQTT ' + str(pub.host) + ':' + str(pub.port) + f' at x{a.speed:g}' if pub.enabled else 'no MQTT'}")

    files = {k: open(run_dir / f"{k}.csv", "w", newline="", encoding="utf-8") for k in ("events", "ticks", "alerts", "messages")}
    writers = {k: csv.DictWriter(files[k], fieldnames=cols) for k, cols in
               (("events", EVENT_COLS), ("ticks", TICK_COLS), ("alerts", ALERT_COLS), ("messages", MESSAGE_COLS))}
    for w in writers.values():
        w.writeheader()

    n_alerts, killed = 0, set()
    try:
        sim.start(clock(0.0))
        wall0 = time.monotonic()  # pace from after all nodes are connected
        while not sim.done():
            if pub.enabled:
                delay = wall0 + sim.t / a.speed - time.monotonic()
                if delay > 0:
                    time.sleep(delay)
            res = sim.step(clock(sim.t))
            writers["events"].writerows(res.events)
            writers["ticks"].writerows(res.ticks)
            writers["alerts"].writerows(res.alerts)
            writers["messages"].writerows(res.messages)
            for n in sim.nodes:
                if not n.online and n.node_id not in killed:
                    killed.add(n.node_id)
                    print(f"[t={res.t:6.1f}s] {n.node_id} FAILED -> offline")
            for al in res.alerts:
                n_alerts += 1
                if not a.quiet:
                    print(f"[t={res.t:6.1f}s] ALERT {al['node_id']} {al['class']:<16} conf={al['confidence']:.2f} "
                          f"verified={al['verified']!s:<5} (truth: {al['source_type']} {al['source_event_id']})")
    except KeyboardInterrupt:
        print("interrupted")
    finally:
        sim.stop()
        for f in files.values():
            f.close()
        with open(run_dir / "meta.json", "w", encoding="utf-8") as f:
            json.dump({"scenario": name, "seed": a.seed, "speed": a.speed, "mqtt": pub.enabled,
                       "start_utc": start_utc.isoformat(), "sim_end_t": sim.t, "alerts": n_alerts,
                       "argv": sys.argv[1:]}, f, indent=2)
    print(f"Done: {n_alerts} alerts. Logs in {run_dir}")


if __name__ == "__main__":
    main()
