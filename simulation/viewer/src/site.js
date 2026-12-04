// Site geometry from the retained sentrymesh/sim/layout message (lat/lon computed by sim/geo.py, so the viewer
// needs no projection maths of its own), terrain heights, and the static scene: fence wall, gate, CCTV cameras.
import * as Cesium from "cesium";

const M_PER_DEG_LAT = 111320;

export class Site {
  constructor(layout) {
    this.layout = layout;
    this.length = layout.length;
    this.spacing = layout.spacing;
    this.per = layout.perimeter; // [{lat, lon, x, y, s}] corners in order
    this.heightAt = () => 0;
  }

  /** Terrain height grid over the site (one batch request), then bilinear lookup. */
  async sampleHeights(terrainProvider, marginM = 90, stepM = 5) {
    const lats = this.per.map((p) => p.lat);
    const lons = this.per.map((p) => p.lon);
    const lat0 = Math.min(...lats), lat1 = Math.max(...lats);
    const cosLat = Math.cos(Cesium.Math.toRadians((lat0 + lat1) / 2));
    const dLat = marginM / M_PER_DEG_LAT, dLon = marginM / (M_PER_DEG_LAT * cosLat);
    const g = { lat0: lat0 - dLat, lon0: Math.min(...lons) - dLon };
    g.lat1 = lat1 + dLat;
    g.lon1 = Math.max(...lons) + dLon;
    g.stepLat = stepM / M_PER_DEG_LAT;
    g.stepLon = stepM / (M_PER_DEG_LAT * cosLat);
    g.ny = Math.ceil((g.lat1 - g.lat0) / g.stepLat) + 1;
    g.nx = Math.ceil((g.lon1 - g.lon0) / g.stepLon) + 1;
    const carts = [];
    for (let j = 0; j < g.ny; j++)
      for (let i = 0; i < g.nx; i++)
        carts.push(Cesium.Cartographic.fromDegrees(g.lon0 + i * g.stepLon, g.lat0 + j * g.stepLat));
    let h = new Float64Array(carts.length);
    if (!(terrainProvider instanceof Cesium.EllipsoidTerrainProvider)) {
      try {
        const res = await Cesium.sampleTerrainMostDetailed(terrainProvider, carts);
        h = Float64Array.from(res.map((c) => c.height || 0));
      } catch (e) {
        console.warn("terrain sampling failed; using height 0", e);
      }
    }
    this.heightAt = (lat, lon) => {
      const fx = Math.min(Math.max((lon - g.lon0) / g.stepLon, 0), g.nx - 1.001);
      const fy = Math.min(Math.max((lat - g.lat0) / g.stepLat, 0), g.ny - 1.001);
      const i = Math.floor(fx), j = Math.floor(fy), u = fx - i, v = fy - j;
      const at = (a, b) => h[b * g.nx + a];
      return (at(i, j) * (1 - u) + at(i + 1, j) * u) * (1 - v) + (at(i, j + 1) * (1 - u) + at(i + 1, j + 1) * u) * v;
    };
    this.baseHeight = h.reduce((a, b) => a + b, 0) / h.length;
  }

  pos(lat, lon, dh = 0) {
    return Cesium.Cartesian3.fromDegrees(lon, lat, this.heightAt(lat, lon) + dh);
  }

  wrap(s) {
    return ((s % this.length) + this.length) % this.length;
  }

  /** Point on the fence at arc length s (linear between corners, like sim World.point_at). */
  pointAt(s) {
    s = this.wrap(s);
    const n = this.per.length;
    for (let i = 0; i < n; i++) {
      const a = this.per[i], b = this.per[(i + 1) % n];
      const sEnd = i === n - 1 ? this.length : b.s;
      if (s <= sEnd + 1e-9) {
        const f = (s - a.s) / Math.max(sEnd - a.s, 1e-9);
        return { lat: a.lat + f * (b.lat - a.lat), lon: a.lon + f * (b.lon - a.lon) };
      }
    }
    return { lat: this.per[0].lat, lon: this.per[0].lon };
  }

  /** Points along the fence from s0 to s1 (going up in s, wrapping), every step metres, corners included. */
  fenceLine(s0, s1, step = 2) {
    let span = s1 - s0;
    if (span <= 0) span += this.length;
    const pts = [];
    const corners = this.per.map((p) => p.s);
    const ss = [];
    for (let d = 0; d < span; d += step) ss.push(s0 + d);
    for (const c of corners) for (const k of [0, this.length]) if (c + k > s0 && c + k < s0 + span) ss.push(c + k);
    ss.push(s0 + span);
    ss.sort((a, b) => a - b);
    for (const s of ss) pts.push(this.pointAt(s));
    return pts;
  }

  center() {
    const lat = this.per.reduce((a, p) => a + p.lat, 0) / this.per.length;
    const lon = this.per.reduce((a, p) => a + p.lon, 0) / this.per.length;
    return { lat, lon };
  }

  radius() {
    const c = this.center();
    return Math.max(...this.per.map((p) => Math.hypot((p.lat - c.lat) * M_PER_DEG_LAT,
      (p.lon - c.lon) * M_PER_DEG_LAT * Math.cos(Cesium.Math.toRadians(c.lat)))));
  }
}

const FENCE_H = 2.2;

export function drawFence(viewer, site) {
  const gate = site.layout.gate;
  const half = Math.max(gate.width_m / 2, 0.5);
  const wall = (pts, top, color, outline) => {
    viewer.entities.add({
      wall: {
        positions: pts.map((p) => site.pos(p.lat, p.lon, top)),
        minimumHeights: pts.map((p) => site.heightAt(p.lat, p.lon)),
        maximumHeights: pts.map((p) => site.heightAt(p.lat, p.lon) + top),
        material: color,
        outline: true,
        outlineColor: outline,
      },
    });
  };
  // fence (everything except the gate opening)
  wall(site.fenceLine(gate.s + half, gate.s - half, 2), FENCE_H,
    Cesium.Color.fromCssColorString("#cbd5e1").withAlpha(0.35), Cesium.Color.fromCssColorString("#e2e8f0"));
  // gate
  wall(site.fenceLine(gate.s - half, gate.s + half, 0.5), FENCE_H + 0.4,
    Cesium.Color.fromCssColorString("#f59e0b").withAlpha(0.55), Cesium.Color.fromCssColorString("#fbbf24"));
  // fence top rail for readability from far away
  viewer.entities.add({
    polyline: {
      positions: site.fenceLine(0, site.length, 2).map((p) => site.pos(p.lat, p.lon, FENCE_H)),
      width: 2,
      material: Cesium.Color.fromCssColorString("#e2e8f0").withAlpha(0.9),
    },
  });
  viewer.entities.add({
    position: site.pos(gate.lat, gate.lon, FENCE_H + 2.2),
    label: labelStyle("GATE", "#fbbf24"),
  });
}

export function labelStyle(text, color = "#f8fafc", size = 13) {
  return {
    text,
    font: `600 ${size}px system-ui, sans-serif`,
    fillColor: Cesium.Color.fromCssColorString(color),
    outlineColor: Cesium.Color.fromCssColorString("#0b1120"),
    outlineWidth: 3,
    style: Cesium.LabelStyle.FILL_AND_OUTLINE,
    verticalOrigin: Cesium.VerticalOrigin.BOTTOM,
    disableDepthTestDistance: Number.POSITIVE_INFINITY,
    distanceDisplayCondition: new Cesium.DistanceDisplayCondition(0, 1500),
    scaleByDistance: new Cesium.NearFarScalar(80, 1.0, 900, 0.6),
  };
}

const CAM_H = 8;

/** CCTV cameras: a mast + housing and a translucent downward view cone covering the camera's zone.
 *  Cones turn grey while the camera is down (state from sentrymesh/sim/truth cctv). */
export class CameraLayer {
  constructor(viewer, site) {
    this.state = {};
    this.cams = site.layout.cameras;
    const ok = Cesium.Color.fromCssColorString("#38bdf8");
    const down = Cesium.Color.fromCssColorString("#64748b");
    for (const c of this.cams) {
      this.state[c.id] = true;
      const color = () => (this.state[c.id] ? ok : down);
      viewer.entities.add({
        position: site.pos(c.lat, c.lon, CAM_H / 2),
        cylinder: {
          length: CAM_H,
          topRadius: 0.3,
          bottomRadius: c.radius_m,
          material: new Cesium.ColorMaterialProperty(new Cesium.CallbackProperty(() => color().withAlpha(this.state[c.id] ? 0.16 : 0.1), false)),
        },
      });
      const ring = [];
      for (let k = 0; k <= 64; k++) {
        const a = (k / 64) * 2 * Math.PI;
        const dLat = (c.radius_m * Math.sin(a)) / M_PER_DEG_LAT;
        const dLon = (c.radius_m * Math.cos(a)) / (M_PER_DEG_LAT * Math.cos(Cesium.Math.toRadians(c.lat)));
        ring.push(site.pos(c.lat + dLat, c.lon + dLon, 0.25));
      }
      viewer.entities.add({
        polyline: {
          positions: ring,
          width: 2,
          material: new Cesium.ColorMaterialProperty(new Cesium.CallbackProperty(() => color().withAlpha(0.8), false)),
        },
      });
      viewer.entities.add({
        position: site.pos(c.lat, c.lon, CAM_H / 2),
        cylinder: { length: CAM_H, topRadius: 0.08, bottomRadius: 0.08, material: Cesium.Color.fromCssColorString("#475569") },
      });
      viewer.entities.add({
        position: site.pos(c.lat, c.lon, CAM_H + 0.25),
        box: {
          dimensions: new Cesium.Cartesian3(0.7, 0.4, 0.4),
          material: new Cesium.ColorMaterialProperty(new Cesium.CallbackProperty(() => color(), false)),
        },
        label: {
          ...labelStyle("", "#38bdf8", 12),
          text: new Cesium.CallbackProperty(() => `${c.id}${this.state[c.id] ? "" : " (DOWN)"}`, false),
          pixelOffset: new Cesium.Cartesian2(0, -12),
        },
      });
    }
  }

  update(cctv) {
    for (const [id, on] of Object.entries(cctv || {})) this.state[id] = !!on;
  }
}
