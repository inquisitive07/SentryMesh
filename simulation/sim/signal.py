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


class NonUniformWeather:
    """Spatially non-uniform wind and rain (config signal.environment.nonuniform; off = uniform weather).

    - Wind gusts travel across the site with the wind at front_speed_m_s (random direction per run): every node sees
      the same gust process, delayed by the front's travel time to it, so a gust sweeps along the fence node by node.
    - Shelter: a fixed per-node wind factor (log-normal, shelter_std_db), normalised to mean power 1.
    - Patchy rain: rain intensity x (1 + patch_std * f), f a smooth unit-variance random field with cells of
      patch_size_m drifting with the wind at patch_drift_m_s; normalised to mean power ~1.
    Overall weather energy matches the uniform model; only its spatial structure changes. Uses its own RNG stream
    (one draw from the run's RNG), so the uniform model's random numbers are unchanged when this is off."""

    N_WAVES = 8

    def __init__(self, c: dict, world: World, dt: float, tau: float, std: float, rng: np.random.Generator):
        self.enabled = bool(c.get("enabled", False))
        if not self.enabled:
            return
        self.rng = np.random.default_rng(int(rng.integers(2 ** 63)))
        self.dt, self.a, self.std = dt, float(np.exp(-dt / tau)), std
        xy = np.asarray(world.node_xy, dtype=float)
        self.xy = xy
        th = self.rng.uniform(0, 2 * np.pi)
        self.u = np.array([np.cos(th), np.sin(th)])                     # wind direction
        proj = xy @ self.u
        self.lag = np.round((proj - proj.min()) / float(c["front_speed_m_s"]) / dt).astype(int)
        sh = 10 ** (self.rng.normal(0.0, float(c["shelter_std_db"]), size=len(xy)) / 20)
        self.shelter = sh / np.sqrt(np.mean(sh ** 2))
        self.patch_std = float(c["patch_std"])
        self.drift = self.u * float(c["patch_drift_m_s"])
        ang = self.rng.uniform(0, 2 * np.pi, self.N_WAVES)
        self.k = (2 * np.pi / float(c["patch_size_m"])) * np.stack([np.cos(ang), np.sin(ang)], axis=1)
        self.phi = self.rng.uniform(0, 2 * np.pi, self.N_WAVES)
        self.hist: dict[str, np.ndarray] = {}                            # event id -> gust values, newest last

    def _gust(self, ev_id: str) -> np.ndarray:
        h = self.hist.get(ev_id)
        b = self.std * np.sqrt(1 - self.a * self.a)
        if h is None:                         # stationary start: warm up a history as long as the longest lag
            g, vals = 1.0 + self.std * self.rng.normal(), []
            for _ in range(int(self.lag.max()) + 1):
                g = 1.0 + (g - 1.0) * self.a + b * self.rng.normal()
                vals.append(max(g, 0.0))
            h = np.array(vals)
        else:
            g = 1.0 + (h[-1] - 1.0) * self.a + b * self.rng.normal()
            h = np.append(h[1:], max(g, 0.0))
        self.hist[ev_id] = h
        return h

    def factor(self, ev, t: float) -> np.ndarray:
        """Per-node multiplier of the environmental amplitude, shape (n_nodes,)."""
        h = self._gust(ev.id)
        g = h[len(h) - 1 - self.lag]
        if ev.type == "wind":
            return g * self.shelter
        p = self.xy - self.drift * t
        f = np.sqrt(2.0 / self.N_WAVES) * np.cos(p @ self.k.T + self.phi).sum(axis=1)
        patch = np.maximum(1.0 + self.patch_std * f, 0.0) / np.sqrt(1.0 + self.patch_std ** 2)
        return g * patch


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
        self.nu = NonUniformWeather(env.get("nonuniform") or {}, world, self.dt, self.gust_tau, self.gust_std, rng)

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
                if self.nu.enabled:
                    g = self.nu.factor(ev, t)[:, None]          # per node: travelling gusts, shelter, rain patches
                else:
                    g = self._gust_step(ev)                     # one gust value shared by every node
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
