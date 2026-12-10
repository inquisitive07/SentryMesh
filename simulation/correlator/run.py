"""Live correlator: python -m correlator.run [--host 127.0.0.1] [--port 1883] [--alerts-only] [--quiet]

Subscribes to sentrymesh/+/alert, +/telemetry, +/status, +/heartbeat (all sim_* nodes and the real node_01),
publishes incidents on sentrymesh/system/incident, WATCH-level (unconfirmed) ones on sentrymesh/system/watch,
the weather state on sentrymesh/system/weather ({"environmental": bool}, retained, on change + every 5 s), prints a live summary and writes
simulation/runs/live_<timestamp>/incidents.csv + messages.csv (so a live session can be replayed later).
Time = seconds since start (receive time), so windows are real seconds: run the simulator at --speed 1.
Demo sessions: when sim.serve announces a NEW scenario run on sentrymesh/sim/state, open incidents are closed and a
fresh correlator session starts (so back-to-back demo runs do not link into each other's tracks). Only that run
boundary is used, never the simulated ground truth. Disable with --no-session-reset.
"""
from __future__ import annotations

import argparse
import csv
import json
import queue
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

import yaml

from .engine import Correlator
from .nodes import NodeMap
from .output import DEFAULT_CONFIG, RUNS_DIR, IncidentCsv, correlator_config, describe, load_yaml, payload

STATUS_EVERY_S = 5.0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", default=str(DEFAULT_CONFIG))
    ap.add_argument("--host")
    ap.add_argument("--port", type=int)
    ap.add_argument("--alerts-only", action="store_true", help="ignore telemetry")
    ap.add_argument("--quiet", action="store_true", help="no periodic status line")
    ap.add_argument("--no-session-reset", action="store_true",
                    help="do not start a new correlator session when sim.serve starts a new scenario run")
    a = ap.parse_args(argv)

    import paho.mqtt.client as mqtt

    base = load_yaml(a.config)
    cfg = correlator_config(base, a.config, a.alerts_only)
    host = a.host or cfg["mqtt"]["host"]
    port = a.port or int(cfg["mqtt"]["port"])
    prefix = cfg["mqtt"]["topic_prefix"]
    out_topic = cfg["correlator"]["output"]["topic"]
    watch_topic = f"{prefix}/system/watch"
    weather_topic = f"{prefix}/system/weather"
    tick = float(cfg["node"]["tick_s"])
    nodes = NodeMap.from_config(cfg)
    cor = Correlator(cfg, nodes, lambda t: datetime.now(timezone.utc).isoformat(), tick)

    start = datetime.now(timezone.utc)
    run_dir = RUNS_DIR / f"live_{start.strftime('%Y%m%d_%H%M%S')}"
    run_dir.mkdir(parents=True, exist_ok=True)
    with open(run_dir / "config_used.yaml", "w", encoding="utf-8") as f:
        yaml.safe_dump(cfg, f, sort_keys=False)
    inc_csv = IncidentCsv(run_dir / "incidents.csv")
    msg_f = open(run_dir / "messages.csv", "w", newline="", encoding="utf-8")
    msg_w = csv.writer(msg_f)
    msg_w.writerow(["t", "timestamp", "topic", "payload"])

    inbox: queue.Queue = queue.Queue()
    state_topic = f"{prefix}/sim/state"
    session = {"run": None}
    t0 = time.monotonic()
    connected = threading.Event()

    def on_connect(client, userdata, flags, reason_code, properties=None):
        client.subscribe([(f"{prefix}/+/{k}", 1) for k in ("alert", "telemetry", "status", "heartbeat")]
                         + ([] if a.no_session_reset else [(f"{prefix}/sim/state", 1)]))
        connected.set()

    def on_message(client, userdata, m):
        inbox.put((time.monotonic() - t0, m.topic, m.payload.decode("utf-8", errors="replace")))

    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="sentrymesh-correlator")
    client.on_connect = on_connect
    client.on_message = on_message
    try:
        client.connect(host, port, keepalive=30)
    except OSError as e:
        raise SystemExit(f"Cannot reach MQTT broker at {host}:{port} ({e}). Start it first (amqtt).")
    client.loop_start()
    if not connected.wait(5):
        raise SystemExit(f"MQTT broker at {host}:{port} did not accept the connection.")
    print(f"Correlator live on {host}:{port} ({'alerts only' if a.alerts_only else 'alerts + telemetry'}); "
          f"nodes: {', '.join(f'{n.node_id}@{n.s:.0f}m' for n in nodes.ordered())}; spacing {nodes.spacing:.0f} m")
    print(f"Publishing on {out_topic}; logs in {run_dir}. Ctrl+C to stop.")

    def handle(ems):
        for em in ems:
            inc_csv.write(em)
            # confirmed / weather-suppressed -> incident topic; unconfirmed (CSV-only before) -> watch topic
            client.publish(out_topic if em["publish"] else watch_topic, payload(em["msg"]), qos=1)
            if line := describe(em):
                print(line, flush=True)

    k, next_status = 0, STATUS_EVERY_S
    last_env, next_weather = None, 0.0
    try:
        while True:
            k += 1
            t_tick = k * tick
            delay = t0 + t_tick - time.monotonic()
            if delay > 0:
                time.sleep(delay)
            while True:
                try:
                    tm, topic, pl = inbox.get_nowait()
                except queue.Empty:
                    break
                if topic == state_topic:   # session boundary only (see module doc)
                    run_id = _scenario_run(pl)
                    if run_id and run_id != session["run"]:
                        if session["run"] is not None or cor.incidents:
                            handle(cor.finish(tm))
                            cor = Correlator(cfg, nodes, lambda t: datetime.now(timezone.utc).isoformat(), tick)
                            print(f"[t={tm:6.1f}s] new demo run {run_id}: new correlator session", flush=True)
                        session["run"] = run_id
                    continue
                msg_w.writerow([round(tm, 3), datetime.now(timezone.utc).isoformat(), topic, pl])
                cor.on_message(tm, topic, pl)
            handle(cor.advance(t_tick))
            env = cor.weather.active
            if env != last_env or t_tick >= next_weather:
                client.publish(weather_topic, payload({"environmental": env, "timestamp": datetime.now(
                    timezone.utc).isoformat()}), qos=1, retain=True)
                last_env, next_weather = env, t_tick + STATUS_EVERY_S
            inc_csv.flush()   # live logs survive a hard kill
            msg_f.flush()
            if not a.quiet and t_tick >= next_status:
                next_status += STATUS_EVERY_S
                open_inc = [i for i in cor.incidents if not i.closed]
                on = ",".join(n.node_id for n in nodes.ordered() if n.state == "online") or "-"
                off = ",".join(n.node_id for n in nodes.offline()) or "-"
                print(f"[t={t_tick:6.1f}s] online {on} | offline {off} | alerts {cor.stats['alerts']} | "
                      f"open incidents {len(open_inc)} | weather {'ENVIRONMENTAL' if cor.weather.active else 'normal'}",
                      flush=True)
    except KeyboardInterrupt:
        print("stopping")
    finally:
        handle(cor.finish(time.monotonic() - t0))
        client.loop_stop()
        client.disconnect()
        inc_csv.close()
        msg_f.close()
        print(f"{cor.stats['alerts']} alerts -> {len(cor.incidents)} incidents in {len(cor.tracker.tracks)} tracks. "
              f"Logs in {run_dir}")


def _scenario_run(payload: str) -> str | None:
    """Run folder name from a sim.serve state message when a scenario is running, else None."""
    try:
        st = json.loads(payload)
    except ValueError:
        return None
    return st.get("run_dir") if st.get("mode") == "scenario" else None


if __name__ == "__main__":
    main()
