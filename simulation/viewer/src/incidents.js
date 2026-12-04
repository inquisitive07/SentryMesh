// Correlator output: WATCH (amber, sentrymesh/system/watch) and confirmed INCIDENT (red, sentrymesh/system/incident)
// markers at the estimated position, with an uncertainty circle, a fading track trail, a direction arrow, the class
// label and a verified/unverified badge. Weather-suppressed incidents are drawn grey with their reason.
import * as Cesium from "cesium";
import { glowImage } from "./nodes.js";
import { labelStyle } from "./site.js";

const COLORS = { watch: "#f59e0b", incident: "#ef4444", suppressed: "#94a3b8" };
const TRAIL_FADE_MS = 90000;
const CLOSED_FADE_MS = 6000;
const LERP_MS = 800;
const MARKER_H = 3.2;

export function kindOf(msg, topic) {
  if (topic.endsWith("/watch")) return "watch";
  if (msg.confirmed) return "incident";
  if (msg.suppressed_reason) return "suppressed";
  return "watch";
}

export class IncidentLayer {
  constructor(viewer, site) {
    this.viewer = viewer;
    this.site = site;
    this.inc = {};
    this.trails = {}; // track id -> {last, segs: [{e, t}]}
    viewer.scene.preRender.addEventListener(() => this.tick());
  }

  onMessage(msg, topic) {
    if (msg.lat === null || msg.lat === undefined) return;
    const kind = kindOf(msg, topic);
    let it = this.inc[msg.incident_id];
    if (!it) it = this.inc[msg.incident_id] = this.create(msg);
    // never downgrade a confirmed incident back to a watch marker because of an out-of-order watch message
    if (!(it.kind === "incident" && kind === "watch")) it.kind = kind;
    it.from = this.current(it);
    it.to = { lat: msg.lat, lon: msg.lon };
    it.t0 = Date.now();
    it.msg = msg;
    it.closedAt = msg.status === "closed" ? Date.now() : null;
    if (msg.status !== "closed") this.addTrail(msg, kind);
  }

  current(it) {
    const f = Math.min((Date.now() - it.t0) / LERP_MS, 1);
    return { lat: it.from.lat + f * (it.to.lat - it.from.lat), lon: it.from.lon + f * (it.to.lon - it.from.lon) };
  }

  alpha(it) {
    return it.closedAt ? Math.max(1 - (Date.now() - it.closedAt) / CLOSED_FADE_MS, 0) : 1;
  }

  color(it, a = 1) {
    return Cesium.Color.fromCssColorString(COLORS[it.kind]).withAlpha(a * this.alpha(it));
  }

  text(it) {
    const m = it.msg;
    const head = it.kind === "incident" ? "INCIDENT" : it.kind === "suppressed" ? "SUPPRESSED" : "WATCH";
    const conf = m.confidence !== null && m.confidence !== undefined ? ` ${Math.round(m.confidence * 100)}%` : "";
    const badge = m.verified ? "VERIFIED (CCTV)" : "UNVERIFIED (sensors only)";
    const extra = [];
    if (m.suppressed_reason) extra.push(m.suppressed_reason);
    for (const f of m.flags || []) extra.push(f.replace("coverage_gap:", "coverage gap at "));
    if (m.predicted) extra.push("predicted");
    return `${head} ${m.incident_id} / ${m.track_id}\n${m.class || "?"}${conf}  ${badge}${extra.length ? "\n" + extra.join(" | ") : ""}`;
  }

  create(msg) {
    const it = { from: { lat: msg.lat, lon: msg.lon }, to: { lat: msg.lat, lon: msg.lon }, t0: Date.now(), msg, kind: "watch", entities: [] };
    const pos = (dh) => new Cesium.CallbackProperty(() => {
      const p = this.current(it);
      return this.site.pos(p.lat, p.lon, dh);
    }, false);
    const add = (spec) => it.entities.push(this.viewer.entities.add(spec));
    add({ position: pos(MARKER_H),
      billboard: {
        image: glowImage(),
        color: new Cesium.CallbackProperty(() => this.color(it), false),
        scale: new Cesium.CallbackProperty(() => (it.kind === "incident" ? 1.0 + 0.2 * Math.sin(Date.now() / 150) : 0.8), false),
        disableDepthTestDistance: Number.POSITIVE_INFINITY,
        scaleByDistance: new Cesium.NearFarScalar(30, 1.0, 1500, 0.4),
      },
      label: { ...labelStyle("", "#f8fafc", 12), text: new Cesium.CallbackProperty(() => this.text(it), false),
        fillColor: new Cesium.CallbackProperty(() => this.color(it), false),
        pixelOffset: new Cesium.Cartesian2(0, -26), showBackground: true,
        backgroundColor: Cesium.Color.fromCssColorString("#0b1120").withAlpha(0.7) } });
    // vertical stalk from the ground to the marker
    add({ polyline: { positions: new Cesium.CallbackProperty(() => {
        const p = this.current(it);
        return [this.site.pos(p.lat, p.lon, 0.2), this.site.pos(p.lat, p.lon, MARKER_H)];
      }, false), width: 2, material: new Cesium.ColorMaterialProperty(new Cesium.CallbackProperty(() => this.color(it, 0.8), false)) } });
    // uncertainty circle
    const r = new Cesium.CallbackProperty(() => Math.max(it.msg.uncertainty_m || 10, 1), false);
    add({ position: pos(0),
      ellipse: { semiMajorAxis: r, semiMinorAxis: r,
        height: new Cesium.CallbackProperty(() => { const p = this.current(it); return this.site.heightAt(p.lat, p.lon) + 0.3; }, false),
        material: new Cesium.ColorMaterialProperty(new Cesium.CallbackProperty(() => this.color(it, 0.07), false)),
        outline: true, outlineColor: new Cesium.CallbackProperty(() => this.color(it, 0.9), false) } });
    // direction arrow along the fence
    add({ polyline: {
      positions: new Cesium.CallbackProperty(() => {
        const m = it.msg;
        if (!m || m.direction === "stationary" || m.position_m === undefined) return [];
        const sign = m.direction === "-s" ? -1 : 1;
        const len = 8 + 3 * (m.speed_mps || 0);
        const a = this.site.pointAt(m.position_m), b = this.site.pointAt(m.position_m + sign * len);
        return [this.site.pos(a.lat, a.lon, 2.8), this.site.pos(b.lat, b.lon, 2.8)];
      }, false),
      width: 16, material: new Cesium.PolylineArrowMaterialProperty(new Cesium.CallbackProperty(() => this.color(it, 0.95), false)) } });
    return it;
  }

  addTrail(msg, kind) {
    let tr = this.trails[msg.track_id];
    const p = { lat: msg.lat, lon: msg.lon };
    if (!tr) {
      this.trails[msg.track_id] = { last: p, segs: [], updated: Date.now() };
      return;
    }
    const dLat = (p.lat - tr.last.lat) * 111320, dLon = (p.lon - tr.last.lon) * 111320 * Math.cos(p.lat * Math.PI / 180);
    if (Math.hypot(dLat, dLon) < 1.0) return;
    const t = Date.now();
    const col = Cesium.Color.fromCssColorString(COLORS[kind]);
    const fade = () => col.withAlpha(0.9 * Math.max(1 - (Date.now() - t) / TRAIL_FADE_MS, 0));
    const e = this.viewer.entities.add({ polyline: {
      positions: [this.site.pos(tr.last.lat, tr.last.lon, 1.0), this.site.pos(p.lat, p.lon, 1.0)],
      width: 5,
      material: msg.predicted
        ? new Cesium.PolylineDashMaterialProperty({ color: new Cesium.CallbackProperty(fade, false), dashLength: 12 })
        : new Cesium.PolylineGlowMaterialProperty({ glowPower: 0.25, color: new Cesium.CallbackProperty(fade, false) }),
    } });
    tr.segs.push({ e, t });
    tr.last = p;
    tr.updated = t;
  }

  tick() {
    const now = Date.now();
    for (const [id, it] of Object.entries(this.inc)) {
      if (it.closedAt && now - it.closedAt > CLOSED_FADE_MS) {
        for (const e of it.entities) this.viewer.entities.remove(e);
        delete this.inc[id];
      }
    }
    for (const [id, tr] of Object.entries(this.trails)) {
      while (tr.segs.length && now - tr.segs[0].t > TRAIL_FADE_MS) this.viewer.entities.remove(tr.segs.shift().e);
      if (!tr.segs.length && now - tr.updated > TRAIL_FADE_MS) delete this.trails[id];
    }
  }

  /** Nodes named in coverage_gap flags of open incidents. */
  flaggedGaps() {
    const out = new Set();
    for (const it of Object.values(this.inc)) {
      if (it.closedAt) continue;
      for (const f of it.msg.flags || []) if (f.startsWith("coverage_gap:")) out.add(f.slice(13));
    }
    return [...out];
  }

  /** Position to follow: newest open confirmed incident, else newest open watch. */
  followTarget() {
    const open = Object.values(this.inc).filter((it) => !it.closedAt);
    const pick = open.filter((it) => it.kind === "incident").at(-1) || open.at(-1);
    return pick ? this.current(pick) : null;
  }
}
