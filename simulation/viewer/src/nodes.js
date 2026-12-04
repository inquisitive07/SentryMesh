// Sensor nodes: posts with a glowing marker coloured by state, pulse rings on detections, and the
// coverage-gap highlight on an offline node's stretch of fence.
//   quiet (green) | raised level (yellow, telemetry level >= raised_db over floor) | alerting (red, 3 s after
//   an alert) | offline (grey) | no data (dim; e.g. node_01 when its bridge is not running)
import * as Cesium from "cesium";
import { labelStyle } from "./site.js";

export const STATE_COLORS = {
  quiet: "#22c55e",
  raised: "#eab308",
  alerting: "#ef4444",
  offline: "#64748b",
  nodata: "#475569",
};
const ALERT_HOLD_MS = 3000;
const TELEMETRY_STALE_MS = 3000;
const PULSE_MS = 1600;
const PULSE_MIN_GAP_MS = 900;
const POST_H = 1.6;

let glowCanvas = null;
export function glowImage() {
  if (glowCanvas) return glowCanvas;
  const c = document.createElement("canvas");
  c.width = c.height = 64;
  const g = c.getContext("2d");
  const grad = g.createRadialGradient(32, 32, 0, 32, 32, 32);
  grad.addColorStop(0, "rgba(255,255,255,1)");
  grad.addColorStop(0.25, "rgba(255,255,255,0.95)");
  grad.addColorStop(0.5, "rgba(255,255,255,0.35)");
  grad.addColorStop(1, "rgba(255,255,255,0)");
  g.fillStyle = grad;
  g.fillRect(0, 0, 64, 64);
  glowCanvas = c;
  return c;
}

export class NodeLayer {
  constructor(viewer, site) {
    this.viewer = viewer;
    this.site = site;
    this.raisedDb = site.layout.thresholds.raised_db;
    this.nodes = {};
    this.pulses = [];
    this.gaps = {}; // node id -> entities
    this.flaggedGaps = new Set(); // nodes named in an incident's coverage_gap flag
    for (const n of site.layout.nodes) this.add(n);
    viewer.scene.preRender.addEventListener(() => this.tick());
  }

  add(n) {
    const st = { info: n, status: n.real ? "unknown" : "online", excess: null, telT: 0, alertT: 0, lastPulse: 0, alertCls: "" };
    this.nodes[n.id] = st;
    const color = () => Cesium.Color.fromCssColorString(STATE_COLORS[this.state(n.id)]);
    const ground = this.site.heightAt(n.lat, n.lon);
    this.viewer.entities.add({
      position: Cesium.Cartesian3.fromDegrees(n.lon, n.lat, ground + POST_H / 2),
      cylinder: { length: POST_H, topRadius: 0.09, bottomRadius: 0.12, material: Cesium.Color.fromCssColorString(n.real ? "#0ea5e9" : "#94a3b8") },
    });
    this.viewer.entities.add({
      position: Cesium.Cartesian3.fromDegrees(n.lon, n.lat, ground + POST_H + 0.15),
      box: { dimensions: new Cesium.Cartesian3(0.35, 0.25, 0.3), material: Cesium.Color.fromCssColorString(n.real ? "#0369a1" : "#334155") },
    });
    this.viewer.entities.add({
      position: Cesium.Cartesian3.fromDegrees(n.lon, n.lat, ground + POST_H + 0.6),
      billboard: {
        image: glowImage(),
        color: new Cesium.CallbackProperty(() => color(), false),
        scale: new Cesium.CallbackProperty(() => (this.state(n.id) === "alerting" ? 0.75 + 0.15 * Math.sin(Date.now() / 120) : 0.6), false),
        disableDepthTestDistance: Number.POSITIVE_INFINITY,
        scaleByDistance: new Cesium.NearFarScalar(30, 1.0, 1200, 0.35),
      },
      label: {
        ...labelStyle(n.real ? `${n.id}  REAL` : n.id, n.real ? "#38bdf8" : "#e2e8f0", n.real ? 14 : 12),
        pixelOffset: new Cesium.Cartesian2(0, -22),
      },
    });
    if (n.real) {
      // the real node: a blue ring around the post so it is recognisable from far away
      this.viewer.entities.add({
        position: Cesium.Cartesian3.fromDegrees(n.lon, n.lat, ground),
        ellipse: {
          semiMajorAxis: 2.2,
          semiMinorAxis: 2.2,
          height: ground + 0.12,
          material: Cesium.Color.fromCssColorString("#38bdf8").withAlpha(0.25),
          outline: true,
          outlineColor: Cesium.Color.fromCssColorString("#38bdf8"),
        },
      });
    }
  }

  state(id) {
    const st = this.nodes[id];
    if (!st) return "nodata";
    const now = Date.now();
    if (st.status === "offline") return "offline";
    if (now - st.alertT < ALERT_HOLD_MS) return "alerting";
    if (st.status === "unknown") return "nodata";
    if (st.excess !== null && now - st.telT < TELEMETRY_STALE_MS && st.excess >= this.raisedDb) return "raised";
    return "quiet";
  }

  onTelemetry(id, m) {
    const st = this.nodes[id];
    if (!st) return;
    st.status = st.status === "offline" ? "offline" : "online";
    st.excess = Math.max(m.vib_level, m.aud_level) - (m.noise_floor || 0);
    st.telT = Date.now();
    if (m.top_conf !== null && m.top_conf !== undefined) this.pulse(id, st.excess); // the node detected something
  }

  onAlert(id, m) {
    const st = this.nodes[id];
    if (!st) return;
    if (st.status === "unknown") st.status = "online";
    st.alertT = Date.now();
    st.alertCls = m.class;
    st.lastPulse = 0;
    this.pulse(id, st.excess !== null && Date.now() - st.telT < TELEMETRY_STALE_MS ? st.excess + 4 : 14);
  }

  onStatus(id, text) {
    const st = this.nodes[id];
    if (!st) return;
    let s = String(text).trim();
    if (s.startsWith("{")) {
      try { s = JSON.parse(s).status; } catch { return; }
    }
    s = String(s).toLowerCase();
    if (s === "online" || s === "offline") st.status = s;
    this.updateGaps();
  }

  setFlaggedGaps(ids) {
    this.flaggedGaps = new Set(ids);
  }

  /** Expanding ring; radius grows with the received level (dB over floor). */
  pulse(id, excessDb) {
    const st = this.nodes[id];
    const now = Date.now();
    if (now - st.lastPulse < PULSE_MIN_GAP_MS) return;
    st.lastPulse = now;
    const n = st.info;
    const ground = this.site.heightAt(n.lat, n.lon);
    const rMax = Math.min(Math.max(4 + 1.3 * (excessDb || 0), 4), 30);
    const t0 = now;
    const color = Cesium.Color.fromCssColorString(this.state(id) === "alerting" ? STATE_COLORS.alerting : STATE_COLORS.raised);
    const frac = () => Math.min((Date.now() - t0) / PULSE_MS, 1);
    // one radius per frame (set in tick) for both axes: two clock reads could make minor > major
    const ring = { r: 0.5 };
    const radius = new Cesium.CallbackProperty(() => ring.r, false);
    const e = this.viewer.entities.add({
      position: Cesium.Cartesian3.fromDegrees(n.lon, n.lat, ground),
      ellipse: {
        semiMajorAxis: radius,
        semiMinorAxis: radius,
        height: ground + 0.2,
        material: new Cesium.ColorMaterialProperty(new Cesium.CallbackProperty(() => color.withAlpha(0.45 * (1 - frac())), false)),
        outline: false,
      },
    });
    this.pulses.push({ e, end: t0 + PULSE_MS, ring, update: () => { ring.r = 0.5 + rMax * frac(); } });
  }

  tick() {
    const now = Date.now();
    for (const p of this.pulses) p.update();
    if (this.pulses.length && this.pulses[0].end < now) {
      this.pulses = this.pulses.filter((p) => {
        if (p.end >= now) return true;
        this.viewer.entities.remove(p.e);
        return false;
      });
    }
  }

  /** Coverage gap: highlight the offline node's stretch (s +/- spacing/2); red when an incident track is
   *  being predicted through it (coverage_gap flag), grey-orange otherwise. */
  updateGaps() {
    for (const [id, st] of Object.entries(this.nodes)) {
      const off = st.status === "offline";
      if (off && !this.gaps[id]) {
        const n = st.info, half = this.site.spacing / 2;
        const pts = this.site.fenceLine(n.s - half, n.s + half, 1.5);
        const col = () => Cesium.Color.fromCssColorString(this.flaggedGaps.has(id) ? "#ef4444" : "#f97316")
          .withAlpha(0.55 + 0.35 * Math.abs(Math.sin(Date.now() / 450)));
        const line = this.viewer.entities.add({
          polyline: {
            positions: pts.map((p) => this.site.pos(p.lat, p.lon, 2.6)),
            width: 10,
            material: new Cesium.PolylineGlowMaterialProperty({ glowPower: 0.3, color: new Cesium.CallbackProperty(col, false) }),
          },
        });
        const label = this.viewer.entities.add({
          position: this.site.pos(n.lat, n.lon, 5.5),
          label: {
            ...labelStyle("", "#f97316", 13),
            text: new Cesium.CallbackProperty(() => `COVERAGE GAP ${id}${this.flaggedGaps.has(id) ? " (track predicted)" : ""}`, false),
          },
        });
        this.gaps[id] = [line, label];
      } else if (!off && this.gaps[id]) {
        for (const e of this.gaps[id]) this.viewer.entities.remove(e);
        delete this.gaps[id];
      }
    }
  }

  list() {
    return this.site.layout.nodes.map((n) => ({ id: n.id, real: n.real, state: this.state(n.id), cls: this.nodes[n.id].alertCls }));
  }
}
