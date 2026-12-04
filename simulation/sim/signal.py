"""Two-channel (vibration, acoustic) signal model: source x attenuation(distance) + noise.

All amplitudes are linear and relative to a node's nominal noise floor (= 1.0).
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .events import Event
from .world import World

CHANNELS = ("vibration", "acoustic")


def attenuation(d, d0: float, n: float, alpha: float):
    """A(d) = (d0 / max(d, d0))^n * exp(-alpha * d)."""
    d = np.asarray(d, dtype=float)
    return (d0 / np.maximum(d, d0)) ** n * np.exp(-alpha * d)


@dataclass
class NodeSignal:
    snr_db: np.ndarray          # per channel, shape (2,)
    dominant: Event | None      # strongest contributor (None = background noise floor)
    dominant_distance: float    # distance to the dominant source (nan if none / environmental)


class SignalModel:
    def __init__(self, cfg: dict, world: World, rng: np.random.Generator):
        self.world = world
        self.rng = rng
        s = cfg["signal"]
        self.att = [s["attenuation"][c] for c in CHANNELS]
        self.sources = {k: np.array([v[c] for c in CHANNELS], dtype=float) for k, v in s["sources"].items()}
        env = s["environment"]
        self.env = {k: np.array([env[k][c] for c in CHANNELS], dtype=float) for k in ("wind", "rain")}
        self.gust_tau = float(env["gust_tau_s"])
        self.gust_std = float(env["gust_std"])
        self.node_var = float(env["node_variation_std"])
        ncfg = cfg["node"]
        self.dt = float(ncfg["tick_s"])
        self.fluct_db = float(ncfg["noise_fluctuation_db"])
        n_nodes = len(world.nodes)
        # Fixed per-node noise floor (actual floor vs the nominal 1.0 the node was calibrated to).
        self.floor = 10 ** (rng.normal(0.0, float(ncfg["noise_floor_spread_db"]), size=(n_nodes, 2)) / 20)
        self._gust: dict[str, float] = {}

    def source_amplitude(self, ev: Event, distances: np.ndarray) -> np.ndarray:
        """Received signal amplitude per node and channel, shape (n_nodes, 2)."""
        base = self.sources[ev.type] * ev.strength
        return np.stack([base[c] * attenuation(distances, **self.att[c]) for c in range(2)], axis=1)

    def _gust_step(self, ev: Event) -> float:
        g = self._gust.get(ev.id, 1.0)
        a = np.exp(-self.dt / self.gust_tau)
        g = 1.0 + (g - 1.0) * a + self.gust_std * np.sqrt(1 - a * a) * self.rng.normal()
        g = max(g, 0.0)
        self._gust[ev.id] = g
        return g

    def step(self, t: float, events: list[Event]) -> list[NodeSignal]:
        n = len(self.world.nodes)
        active = [e for e in events if e.active(t)]
        signal_pow = np.zeros((n, 2))
        noise_pow = self.floor ** 2
        # candidates for "what is this node mostly hearing": score = max channel amplitude
        best_score = self.floor.max(axis=1).copy()
        best_ev: list[Event | None] = [None] * n
        best_dist = np.full(n, np.nan)

        for ev in active:
            if ev.is_environment:
                g = self._gust_step(ev)
                var = np.maximum(1.0 + self.node_var * self.rng.normal(size=(n, 1)), 0.0)
                amp = self.env[ev.type][None, :] * ev.strength * g * var
                noise_pow = noise_pow + amp ** 2
                dist = np.full(n, np.nan)
            else:
                dist = self.world.distances(ev.position(t))
                amp = self.source_amplitude(ev, dist)
                signal_pow = signal_pow + amp ** 2
            score = amp.max(axis=1)
            better = score > best_score
            best_score = np.where(better, score, best_score)
            best_dist = np.where(better, dist, best_dist)
            for i in np.flatnonzero(better):
                best_ev[i] = ev

        fluct = 10 ** (self.rng.normal(0.0, self.fluct_db, size=(n, 2)) / 20)
        received = np.sqrt(signal_pow + noise_pow) * fluct
        snr = 20 * np.log10(received)
        return [NodeSignal(snr[i], best_ev[i], float(best_dist[i])) for i in range(n)]
