"""Output adapters: real MQTT (one client per node, with Last Will) or a no-op for offline runs."""
from __future__ import annotations

import time


class NullPublisher:
    """--no-mqtt: nothing leaves the process; alerts are still logged."""

    enabled = False

    def connect(self, node_id: str, status_topic: str):
        pass

    def publish(self, node_id: str, topic: str, payload: str, retain: bool = False):
        pass

    def disconnect(self, node_id: str):
        pass

    def close(self):
        pass


class MqttPublisher:
    enabled = True

    def __init__(self, host: str, port: int, qos: int = 1):
        import paho.mqtt.client as mqtt  # imported here so --no-mqtt works without paho
        self._mqtt = mqtt
        self.host, self.port, self.qos = host, port, qos
        self.clients: dict[str, object] = {}
        self.status_topics: dict[str, str] = {}

    def connect(self, node_id: str, status_topic: str):
        c = self._mqtt.Client(self._mqtt.CallbackAPIVersion.VERSION2, client_id=f"sentrymesh-sim-{node_id}")
        c.will_set(status_topic, "offline", qos=self.qos, retain=True)  # broker publishes this if we vanish
        try:
            c.connect(self.host, self.port, keepalive=30)
        except OSError as e:
            raise SystemExit(f"Cannot reach MQTT broker at {self.host}:{self.port} ({e}). "
                             f"Start it (amqtt) or run with --no-mqtt.")
        import threading
        ready = threading.Event()
        c.on_connect = lambda *a, **k: ready.set()
        c.loop_start()
        if not ready.wait(5):
            raise SystemExit(f"MQTT broker at {self.host}:{self.port} did not accept the connection for {node_id}.")
        self.clients[node_id] = c
        self.status_topics[node_id] = status_topic

    def publish(self, node_id: str, topic: str, payload: str, retain: bool = False):
        c = self.clients.get(node_id)
        if c is not None:
            c.publish(topic, payload, qos=self.qos, retain=retain)

    def disconnect(self, node_id: str):
        c = self.clients.pop(node_id, None)
        if c is not None:
            time.sleep(0.2)  # let queued QoS 1 messages (e.g. 'offline') go out
            c.loop_stop()
            c.disconnect()

    def close(self):
        """End of run: every remaining node says offline (a clean disconnect does not fire the Last Will)."""
        for node_id in list(self.clients):
            info = self.clients[node_id].publish(self.status_topics[node_id], "offline", qos=self.qos, retain=True)
            try:
                info.wait_for_publish(timeout=2)
            except (RuntimeError, ValueError):
                pass
            self.disconnect(node_id)
