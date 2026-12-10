// Simulated actors from sentrymesh/sim/truth (ground truth, SIMULATION ONLY): people as simple animated figures,
// vehicles as box models, animals as small boxes. Positions are smoothly interpolated between 0.5 s ticks.
// glTF hook: set a URI below (e.g. "/models/person.glb" in viewer/public/models) to use a model instead.
import * as Cesium from "cesium";
import { labelStyle } from "./site.js";

export const MODEL_URIS = { person: null, vehicle: null, animal: null };

const KIND = { walk_run: "person", climbing_cutting: "person", digging: "person", vehicle: "vehicle", animal: "animal" };
const COLORS = { walk_run: "#f97316", climbing_cutting: "#dc2626", digging: "#a16207", vehicle: "#e5e7eb", animal: "#92400e" };
const LABELS = { walk_run: "walker (truth)", climbing_cutting: "climber (truth)", digging: "digger (truth)", vehicle: "vehicle (truth)", animal: "animal (truth)" };
const REMOVE_AFTER_MS = 1500;

/** Offset a base Cartesian3 by (east, north, up) metres. */
function enu(base, e, n, u) {
  const m = Cesium.Transforms.eastNorthUpToFixedFrame(base);
  return Cesium.Matrix4.multiplyByPoint(m, new Cesium.Cartesian3(e, n, u), new Cesium.Cartesian3());
}

export class ActorLayer {
  constructor(viewer, site, tickS) {
    this.viewer = viewer;
    this.site = site;
    this.tickMs = (tickS || 0.5) * 1000;
    this.actors = {};
  }

  update(truth) {
    const now = Date.now();
    const seen = new Set();
    for (const ev of truth.events || []) {
      seen.add(ev.id);
      let a = this.actors[ev.id];
      const target = { lat: ev.lat, lon: ev.lon };
      if (!a) a = this.actors[ev.id] = this.create(ev, target);
      a.from = this.current(a);
      a.to = target;
      a.t0 = now;
      a.lastSeen = now;
      if (ev.heading_deg !== null && ev.heading_deg !== undefined) a.heading = ev.heading_deg;
      a.moving = (ev.speed_mps || 0) > 0;
    }
    for (const [id, a] of Object.entries(this.actors)) {
      if (!seen.has(id) && now - a.lastSeen > REMOVE_AFTER_MS) {
        for (const e of a.entities) this.viewer.entities.remove(e);
        delete this.actors[id];
      }
    }
  }

  current(a) {
    const f = Math.min((Date.now() - a.t0) / this.tickMs, 1);
    return { lat: a.from.lat + f * (a.to.lat - a.from.lat), lon: a.from.lon + f * (a.to.lon - a.from.lon) };
  }

  groundPos(a, up = 0) {
    const p = this.current(a);
    return this.site.pos(p.lat, p.lon, up);
  }

  orientation(a, pitch = 0, roll = 0) {
    // Cesium heading 0 = east, positive = clockwise; compass bearing 0 = north.
    return Cesium.Transforms.headingPitchRollQuaternion(
      this.groundPos(a), new Cesium.HeadingPitchRoll(Cesium.Math.toRadians(a.heading - 90), pitch, roll));
  }

  create(ev, target) {
    const a = { id: ev.id, type: ev.type, kind: KIND[ev.type] || "person", from: target, to: target, t0: Date.now(),
      heading: ev.heading_deg ?? 0, moving: false, entities: [], phase: Math.random() * 6 };
    const color = Cesium.Color.fromCssColorString(COLORS[ev.type] || "#f97316");
    const add = (spec) => a.entities.push(this.viewer.entities.add(spec));
    const uri = MODEL_URIS[a.kind];
    const label = { ...labelStyle(`${LABELS[ev.type] || ev.type}`, "#fdba74", 14, 250), pixelOffset: new Cesium.Cartesian2(0, -6) };

    if (uri) {
      add({ position: new Cesium.CallbackProperty(() => this.groundPos(a), false),
        orientation: new Cesium.CallbackProperty(() => this.orientation(a), false),
        model: { uri, minimumPixelSize: 24 } });
      add({ position: new Cesium.CallbackProperty(() => this.groundPos(a, 2.4), false), label });
      return a;
    }

    const t = () => Date.now() / 1000 + a.phase;
    if (a.kind === "vehicle") {
      add({ position: new Cesium.CallbackProperty(() => this.groundPos(a, 0.75), false),
        orientation: new Cesium.CallbackProperty(() => this.orientation(a), false),
        box: { dimensions: new Cesium.Cartesian3(4.5, 1.9, 1.1), material: color } });
      add({ position: new Cesium.CallbackProperty(() => {
          const h = Cesium.Math.toRadians(a.heading);
          return enu(this.groundPos(a), -0.4 * Math.sin(h), -0.4 * Math.cos(h), 1.6);
        }, false),
        orientation: new Cesium.CallbackProperty(() => this.orientation(a), false),
        box: { dimensions: new Cesium.Cartesian3(2.4, 1.7, 0.8), material: Cesium.Color.fromCssColorString("#1e3a8a").withAlpha(0.85) } });
      add({ position: new Cesium.CallbackProperty(() => this.groundPos(a, 3.2), false), label });
      return a;
    }
    if (a.kind === "animal") {
      add({ position: new Cesium.CallbackProperty(() => this.groundPos(a, 0.45 + (a.moving ? 0.05 * Math.abs(Math.sin(t() * 8)) : 0)), false),
        orientation: new Cesium.CallbackProperty(() => this.orientation(a), false),
        box: { dimensions: new Cesium.Cartesian3(1.0, 0.35, 0.45), material: color } });
      add({ position: new Cesium.CallbackProperty(() => this.groundPos(a, 1.3), false), label });
      return a;
    }

    // person: legs, body, head. Walking -> leg swing + bob; climbing -> rises up and down the fence;
    // digging -> body bends forward and back.
    const lift = () => (a.type === "climbing_cutting" ? 0.8 * (0.5 - 0.5 * Math.cos(t() * 1.6)) : 0);
    const bob = () => (a.moving ? 0.04 * Math.abs(Math.sin(t() * 6)) : 0);
    const bend = () => (a.type === "digging" ? 0.45 * (0.5 - 0.5 * Math.cos(t() * 2.5)) : 0);
    const swing = () => (a.moving ? 0.5 * Math.sin(t() * 6) : 0);
    const side = (k) => () => {
      const h = Cesium.Math.toRadians(a.heading + 90);
      return enu(this.groundPos(a), k * 0.12 * Math.sin(h), k * 0.12 * Math.cos(h), 0.45 + lift());
    };
    for (const k of [-1, 1]) {
      add({ position: new Cesium.CallbackProperty(side(k), false),
        orientation: new Cesium.CallbackProperty(() => this.orientation(a, k * swing()), false),
        box: { dimensions: new Cesium.Cartesian3(0.16, 0.14, 0.9), material: Cesium.Color.fromCssColorString("#1f2937") } });
    }
    add({ position: new Cesium.CallbackProperty(() => this.groundPos(a, 1.25 + lift() + bob()), false),
      orientation: new Cesium.CallbackProperty(() => this.orientation(a, -bend()), false),
      box: { dimensions: new Cesium.Cartesian3(0.3, 0.45, 0.75), material: color } });
    add({ position: new Cesium.CallbackProperty(() => {
        const h = Cesium.Math.toRadians(a.heading);
        const fwd = 0.35 * bend();
        return enu(this.groundPos(a), fwd * Math.sin(h), fwd * Math.cos(h), 1.8 + lift() + bob() - 0.15 * bend());
      }, false),
      ellipsoid: { radii: new Cesium.Cartesian3(0.13, 0.13, 0.15), material: Cesium.Color.fromCssColorString("#fcd34d") } });
    add({ position: new Cesium.CallbackProperty(() => this.groundPos(a, 2.3 + lift()), false), label });
    return a;
  }

  /** Actors move and animate (legs, climbing): continuous frames while any is on the map. */
  isAnimating() {
    return Object.keys(this.actors).length > 0;
  }

  /** Remove all actors (new scenario run / Stop). */
  clear() {
    for (const a of Object.values(this.actors)) for (const e of a.entities) this.viewer.entities.remove(e);
    this.actors = {};
  }

  /** Position of the first intruder-type actor (for the camera "follow" fallback). */
  firstIntruder() {
    const a = Object.values(this.actors).find((x) => x.type !== "animal");
    return a ? this.current(a) : null;
  }
}
