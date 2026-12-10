// Correlator output: WATCH (amber, sentrymesh/system/watch) and confirmed INCIDENT (red, sentrymesh/system/incident)
// markers at the estimated position, with an uncertainty circle, a fading track trail drawn ALONG THE FENCE, a
// direction arrow, the class label and a verified/unverified badge. Weather-suppressed incidents are drawn grey.
// Performance: colours, label text and the circle are set once per message (no per-frame callbacks); only the
// marker's position glides (LERP_MS) after an update. Trails fade in steps from refresh().
import * as Cesium from "cesium";
import { glowImage } from "./nodes.js";
import { labelStyle } from "./site.js";

const COLORS = { watch: "#f59e0b", incident: "#ef4444", suppressed: "#94a3b8" };
const TRAIL_FADE_MS = 90000;
const TRAIL_FADE_STEP_MS = 2000;
const CLOSED_KEEP_MS = 6000;
const LERP_MS = 800;
const MARKER_H = 3.2;
const col = (kind, a = 1) => Cesium.Color.fromCssColorString(COLORS[kind]).withAlpha(a);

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
    this.trails = {}; // track id -> {last, lastS, segs: [{e, t, color, dashed}], updated}
    this.lastFade = 0;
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
    this.style(it);
    if (msg.status !== "closed") this.addTrail(msg, kind);
  }

  current(it) {
    const f = Math.min((Date.now() - it.t0) / LERP_MS, 1);
    return { lat: it.from.lat + f * (it.to.lat - it.from.lat), lon: it.from.lon + f * (it.to.lon - it.from.lon) };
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
    if (m.status === "closed") extra.push("closed");
    return `${head} ${m.incident_id}\n${m.class || "?"}${conf}  ${badge}${extra.length ? "\n" + extra.join(" | ") : ""}`;
  }

  create(msg) {
    const it = { from: { lat: msg.lat, lon: msg.lon }, to: { lat: msg.lat, lon: msg.lon }, t0: Date.now(), msg, kind: "watch" };
    const pos = (dh) => new Cesium.CallbackProperty(() => {
      const p = this.current(it);
      return this.site.pos(p.lat, p.lon, dh);
    }, false);
    it.marker = this.viewer.entities.add({ position: pos(MARKER_H),
      billboard: { image: glowImage(), disableDepthTestDistance: Number.POSITIVE_INFINITY,
        scaleByDistance: new Cesium.NearFarScalar(30, 1.0, 1500, 0.4) },
      label: { ...labelStyle("", "#ffffff", 14, null), pixelOffset: new Cesium.Cartesian2(0, -26), showBackground: true,
        backgroundColor: Cesium.Color.fromCssColorString("#020617").withAlpha(0.75),
        backgroundPadding: new Cesium.Cartesian2(14, 10) } });
    // vertical stalk from the ground to the marker
    it.stalk = this.viewer.entities.add({ polyline: { positions: new Cesium.CallbackProperty(() => {
      const p = this.current(it);
      return [this.site.pos(p.lat, p.lon, 0.2), this.site.pos(p.lat, p.lon, MARKER_H)];
    }, false), width: 2 } });
    // uncertainty circle (moved per message, not per frame)
    it.circle = this.viewer.entities.add({ position: this.site.pos(msg.lat, msg.lon, 0),
      ellipse: { semiMajorAxis: 10, semiMinorAxis: 10, outline: true } });
    // direction arrow along the fence
    it.arrow = this.viewer.entities.add({ polyline: { positions: [], width: 16 } });
    return it;
  }

  /** Colours, text, circle and arrow for the incident's current message. */
  style(it) {
    const m = it.msg, k = it.kind, a = it.closedAt ? 0.45 : 1;
    it.marker.billboard.color = col(k, a);
    it.marker.billboard.scale = k === "incident" ? 1.1 : 0.8;
    it.marker.label.text = this.text(it);
    it.marker.label.fillColor = col(k, 1).brighten(0.35, new Cesium.Color());
    it.stalk.polyline.material = col(k, 0.8 * a);
    const r = Math.max(m.uncertainty_m || 10, 1);
    it.circle.position = this.site.pos(m.lat, m.lon, 0);
    it.circle.ellipse.semiMinorAxis = Math.min(r, it.circle.ellipse.semiMajorAxis.getValue());
    it.circle.ellipse.semiMajorAxis = r;
    it.circle.ellipse.semiMinorAxis = r;
    it.circle.ellipse.height = this.site.heightAt(m.lat, m.lon) + 0.3;
    it.circle.ellipse.material = col(k, 0.07 * a);
    it.circle.ellipse.outlineColor = col(k, 0.9 * a);
    let arrow = [];
    if (!it.closedAt && m.direction !== "stationary" && m.position_m !== undefined && m.position_m !== null) {
      const sign = m.direction === "-s" ? -1 : 1;
      const len = 8 + 3 * (m.speed_mps || 0);
      arrow = this.site.fencePath(m.position_m, m.position_m + sign * len, 2).map((p) => this.site.pos(p.lat, p.lon, 2.8));
    }
    it.arrow.polyline.positions = arrow;
    it.arrow.polyline.material = new Cesium.PolylineArrowMaterialProperty(col(k, 0.95));
    it.arrow.polyline.depthFailMaterial = new Cesium.PolylineArrowMaterialProperty(col(k, 0.5));
  }

  /** Trail segment from the track's previous position to this one, following the fence (position_m) the shorter
   *  way round; a straight line only if the message has no fence position. */
  addTrail(msg, kind) {
    let tr = this.trails[msg.track_id];
    const p = { lat: msg.lat, lon: msg.lon };
    const s = Number.isFinite(msg.position_m) ? msg.position_m : null;
    if (!tr) {
      this.trails[msg.track_id] = { last: p, lastS: s, segs: [], updated: Date.now() };
      return;
    }
    const dLat = (p.lat - tr.last.lat) * 111320, dLon = (p.lon - tr.last.lon) * 111320 * Math.cos(p.lat * Math.PI / 180);
    if (Math.hypot(dLat, dLon) < 1.0) return;
    const pts = s !== null && tr.lastS !== null ? this.site.fencePath(tr.lastS, s, 1.5) : [tr.last, p];
    const t = Date.now();
    const color = Cesium.Color.fromCssColorString(COLORS[kind]);
    const dashed = !!msg.predicted;
    const e = this.viewer.entities.add({ polyline: {
      positions: pts.map((q) => this.site.pos(q.lat, q.lon, 1.0)),
      width: 5,
      material: this.trailMaterial(color, 0.9, dashed),
      depthFailMaterial: this.trailMaterial(color, 0.45, dashed), // still visible behind buildings / trees
    } });
    tr.segs.push({ e, t, color, dashed });
    tr.last = p;
    tr.lastS = s;
    tr.updated = t;
  }

  trailMaterial(color, alpha, dashed) {
    const c = color.withAlpha(alpha);
    return dashed ? new Cesium.PolylineDashMaterialProperty({ color: c, dashLength: 12 })
      : new Cesium.PolylineGlowMaterialProperty({ glowPower: 0.25, color: c });
  }

  /** Called a few times per second: drop closed incidents, fade trails in steps. Returns true if anything changed. */
  refresh() {
    const now = Date.now();
    let changed = false;
    for (const [id, it] of Object.entries(this.inc)) {
      if (it.closedAt && now - it.closedAt > CLOSED_KEEP_MS) {
        this.removeIncident(it);
        delete this.inc[id];
        changed = true;
      }
    }
    const fade = now - this.lastFade > TRAIL_FADE_STEP_MS;
    if (fade) this.lastFade = now;
    for (const [id, tr] of Object.entries(this.trails)) {
      while (tr.segs.length && now - tr.segs[0].t > TRAIL_FADE_MS) {
        this.viewer.entities.remove(tr.segs.shift().e);
        changed = true;
      }
      if (fade) {
        for (const sg of tr.segs) {
          const a = 0.9 * (1 - (now - sg.t) / TRAIL_FADE_MS);
          sg.e.polyline.material = this.trailMaterial(sg.color, a, sg.dashed);
          sg.e.polyline.depthFailMaterial = this.trailMaterial(sg.color, a / 2, sg.dashed);
        }
        if (tr.segs.length) changed = true;
      }
      if (!tr.segs.length && now - tr.updated > TRAIL_FADE_MS) delete this.trails[id];
    }
    return changed;
  }

  removeIncident(it) {
    for (const e of [it.marker, it.stalk, it.circle, it.arrow]) this.viewer.entities.remove(e);
  }

  /** Everything off the map (new scenario run / Stop). */
  clear() {
    for (const it of Object.values(this.inc)) this.removeIncident(it);
    for (const tr of Object.values(this.trails)) for (const sg of tr.segs) this.viewer.entities.remove(sg.e);
    this.inc = {};
    this.trails = {};
  }

  /** A marker is still gliding to its new position. */
  isAnimating() {
    const now = Date.now();
    return Object.values(this.inc).some((it) => now - it.t0 < LERP_MS);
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
