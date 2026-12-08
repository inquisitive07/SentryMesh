"""Simulator service for the live demo / 3D viewer: python -m sim.serve [--host 127.0.0.1] [--port 1883]

- Keeps all sim nodes online (heartbeats, telemetry) in quiet conditions (an endless empty "idle" scenario).
- Listens on sentrymesh/sim/control:
      {"cmd": "start", "scenario": "<name>", "seed": 1}   run a scenario at speed 1, writing a normal run folder
      {"cmd": "stop"}                                      stop it and go back to idle
- Publishes (viewer-only, SIMULATION topics; the backend and correlator ignore them):
      sentrymesh/sim/layout  retained: fence/nodes/gate/cameras in lat/lon + local metres
      sentrymesh/sim/state   retained: mode, scenario, seed, t, duration, run folder, available scenarios
      sentrymesh/sim/truth   every tick: simulated ground truth (active events, weather, CCTV, offline nodes)
Node topics (alert/heartbeat/status/telemetry) are exactly the same as with sim.run.
"""
from __future__ import annotations

import argparse
import json
import math
import queue
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

from .engine import Simulation
from .geo import active_site, ccw_corners, sites
from .publisher import MqttPublisher
from .run import SCENARIO_DIR, SIM_DIR, RunLog, load_yaml, scenario_path
from .world import World

IDLE = {"name": "idle", "description": "quiet conditions, no events", "duration": 1e12, "events": []}
STATE_EVERY_S = 1.0


class PersistentPublisher(MqttPublisher):
    """Node clients survive scenario switches: connect() is a no-op for a node that is already connected.
    A node killed by a scenario (node_failures) disconnects and reconnects when the next scenario starts."""

    def connect(self, node_id: str, status_topic: str):
        if node_id not in self.clients:
            super().connect(node_id, status_topic)

    def close(self):  # only at service shutdown (shutdown() below)
        pass

    def shutdown(self):
        super().close()


def scenario_list() -> list[dict]:
    out = []
    for p in sorted(SCENARIO_DIR.glob("*.yaml")):
        sc = load_yaml(p)
        out.append({"name": sc.get("name", p.stem), "description": " ".join(str(sc.get("description", "")).split()),
                    "duration": sc.get("duration")})
    return out


def layout_message(cfg: dict) -> dict:
    """Everything the viewer needs to draw the site, in lat/lon (and local metres)."""
    w = World(cfg)
    if w.geo is None:
        raise SystemExit("config.yaml has no geo section (anchor or perimeter_latlon): the viewer needs it.")

    def ll(xy):
        lat, lon = w.geo.to_latlon(float(xy[0]), float(xy[1]))
        return {"lat": round(lat, 8), "lon": round(lon, 8), "x": round(float(xy[0]), 3), "y": round(float(xy[1]), 3)}

    nodes = [{"id": n.node_id, "s": round(n.s, 2), "real": False, **ll(n.xy)} for n in w.nodes]
    for rn in cfg["world"].get("real_nodes") or []:
        s = float(rn["s"]) % w.length
        nodes.append({"id": rn["id"], "s": round(s, 2), "real": True, **ll(w.point_at(s))})
    spacing = (cfg.get("correlator") or {}).get("node_spacing_m") or w.length / max(len(w.nodes), 1)
    act = active_site(cfg)
    site_list = [{"id": st.get("id"), "name": st.get("name"), "active": act is not None and st.get("id") == act.get("id"),
                  "gate_side": (st.get("gate") or {}).get("side"),
                  "corners": [{"lat": lat, "lon": lon} for lat, lon in ccw_corners(st["corners"])]}
                 for st in sites(cfg) if st.get("corners")]
    return {
        "geo": {"lat0": w.geo.lat0, "lon0": w.geo.lon0, "heading_deg": w.geo.heading_deg},
        "site": {"id": act.get("id"), "name": act.get("name")} if act else None,
        "sites": site_list,   # every configured site with corners (the active one is also the fence below)
        "length": w.length,
        "spacing": spacing,
        "perimeter": [{**ll(p), "s": round(float(s), 3)} for p, s in zip(w.vertices, w.seg_start_s)],
        "gate": {"s": w.gate_s, "width_m": w.gate_width, **ll(w.gate_xy)},
        "nodes": sorted(nodes, key=lambda n: n["s"]),
        "cameras": [{"id": c["id"], "radius_m": float(c["radius_m"]), **ll(c["center"])} for c in w.cameras],
        "thresholds": {"raised_db": float(cfg["correlator"]["weather"]["raised_db"]),
                       "detect_snr_db": float(cfg["node"]["detect_snr_db"])},
        "tick_s": float(cfg["node"]["tick_s"]),
    }


def truth_message(sim: Simulation, t: float, now: datetime, mode: str) -> dict:
    """Simulated ground truth at sim time t (viewer only; never used by the correlator)."""
    events, weather = [], {"wind": 0.0, "rain": 0.0}
    for ev in sim.events:
        if not ev.active(t):
            continue
        if ev.is_environment:
            weather[ev.type] = max(weather.get(ev.type, 0.0), float(ev.strength))
            continue
        p = ev.position(t)
        q = ev.position(min(t + sim.dt, ev.end))
        dx, dy = float(q[0] - p[0]), float(q[1] - p[1])
        moving = math.hypot(dx, dy) > 1e-6
        lat, lon = sim.world.geo.to_latlon(p[0], p[1])
        s, dist = sim.world.project(p)
        events.append({"id": ev.id, "type": ev.type, "strength": float(ev.strength),
                       "x": round(float(p[0]), 2), "y": round(float(p[1]), 2),
                       "lat": round(lat, 8), "lon": round(lon, 8), "fence_s": round(s, 2),
                       "heading_deg": round(sim.world.geo.bearing_deg(dx, dy), 1) if moving else None,
                       "speed_mps": round(float(ev.speed), 2) if moving else 0.0})
    return {
        "simulation": True,
        "timestamp": now.isoformat(),
        "mode": mode,
        "scenario": sim.scenario.get("name", ""),
        "t": round(t, 2),
        "events": events,
        "weather": weather,
        "cctv": {c["id"]: sim.camera_online(c["id"], t) for c in sim.cameras},
        "offline_nodes": [n.node_id for n in sim.nodes if not n.online],
    }


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", default=str(SIM_DIR / "config.yaml"))
    ap.add_argument("--host")
    ap.add_argument("--port", type=int)
    a = ap.parse_args(argv)

    import paho.mqtt.client as mqtt

    cfg = load_yaml(Path(a.config))
    m = cfg["mqtt"]
    host, port, qos = a.host or m["host"], a.port or int(m["port"]), int(m.get("qos", 1))
    prefix = m["topic_prefix"]
    topic = {k: f"{prefix}/sim/{k}" for k in ("control", "layout", "state", "truth")}
    layout = layout_message(cfg)
    scenarios = scenario_list()

    control: queue.Queue = queue.Queue()
    ready = threading.Event()

    def on_connect(client, userdata, flags, reason_code, properties=None):
        client.subscribe(topic["control"], qos=1)
        ready.set()

    def on_message(client, userdata, msg):
        try:
            control.put(json.loads(msg.payload.decode("utf-8")))
        except (ValueError, UnicodeDecodeError):
            print(f"ignored bad control message: {msg.payload[:100]!r}")

    svc = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="sentrymesh-sim-serve")
    svc.on_connect, svc.on_message = on_connect, on_message
    svc.will_set(topic["state"], json.dumps({"mode": "down", "simulation": True}), qos=1, retain=True)
    try:
        svc.connect(host, port, keepalive=30)
    except OSError as e:
        raise SystemExit(f"Cannot reach MQTT broker at {host}:{port} ({e}). Start it: amqtt -c simulation\\amqtt.yaml")
    svc.loop_start()
    if not ready.wait(5):
        raise SystemExit(f"MQTT broker at {host}:{port} did not accept the connection.")
    svc.publish(topic["layout"], json.dumps(layout), qos=1, retain=True)

    pub = PersistentPublisher(host, port, qos)
    cur = {"sim": None, "log": None, "mode": "idle", "seed": 0, "wall0": 0.0}

    def begin(scenario: dict, seed: int, mode: str):
        sim = Simulation(cfg, scenario, seed=seed, publisher=pub)
        sim.start(datetime.now(timezone.utc))
        cur.update(sim=sim, mode=mode, seed=seed, wall0=time.monotonic(), log=None)
        if mode == "scenario":
            cur["log"] = RunLog(scenario.get("name", "scenario"), seed, sim.cfg, scenario, datetime.now(timezone.utc),
                                {"speed": 1.0, "mqtt": True, "service": "sim.serve"})
            print(f"START {scenario.get('name')} seed {seed} ({sim.duration:.0f} s) -> {cur['log'].dir}")

    def end(reason: str):
        if cur["log"] is not None:
            cur["log"].close(sim_end_t=cur["sim"].t, ended=reason)
            print(f"END {cur['sim'].scenario.get('name')} ({reason}): {cur['log'].n_alerts} alerts. "
                  f"Logs in {cur['log'].dir}")
        cur["log"] = None

    def publish_state():
        sim = cur["sim"]
        svc.publish(topic["state"], json.dumps({
            "simulation": True, "mode": cur["mode"], "scenario": sim.scenario.get("name", ""), "seed": cur["seed"],
            "t": round(sim.t, 1), "duration": None if cur["mode"] == "idle" else sim.duration,
            "run_dir": str(cur["log"].dir.name) if cur["log"] else None, "scenarios": scenarios,
            "timestamp": datetime.now(timezone.utc).isoformat()}), qos=1, retain=True)

    begin(IDLE, 0, "idle")
    print(f"sim.serve on {host}:{port}: {len(cur['sim'].nodes)} sim nodes online, idle. "
          f"Control: {topic['control']}  (Ctrl+C to stop)")
    next_state = 0.0
    try:
        while True:
            sim = cur["sim"]
            delay = cur["wall0"] + sim.t - time.monotonic()   # speed 1
            if delay > 0:
                time.sleep(delay)
            while not control.empty():
                c = control.get()
                if c.get("cmd") == "start":
                    try:
                        sc = load_yaml(scenario_path(str(c.get("scenario", ""))))
                    except SystemExit as e:
                        print(e)
                        continue
                    end("replaced")
                    begin(sc, int(c.get("seed", 1)), "scenario")
                elif c.get("cmd") == "stop" and cur["mode"] == "scenario":
                    end("stopped")
                    print("STOP -> idle")
                    begin(IDLE, 0, "idle")
                next_state = 0.0
            sim = cur["sim"]
            now = datetime.now(timezone.utc)
            t = sim.t
            res = sim.step(now)
            if cur["log"] is not None:
                cur["log"].write(res)
            svc.publish(topic["truth"], json.dumps(truth_message(sim, t, now, cur["mode"])), qos=0)
            if time.monotonic() >= next_state:
                publish_state()
                next_state = time.monotonic() + STATE_EVERY_S
            if sim.done():
                end("finished")
                begin(IDLE, 0, "idle")
    except KeyboardInterrupt:
        print("stopping")
    finally:
        end("service stopped")
        svc.publish(topic["state"], json.dumps({"mode": "down", "simulation": True}), qos=1, retain=True)
        pub.shutdown()
        time.sleep(0.3)
        svc.loop_stop()
        svc.disconnect()


if __name__ == "__main__":
    main()
