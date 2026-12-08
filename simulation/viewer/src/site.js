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
    this.tileOffset = 0; // photoreal 3D tiles ground minus World Terrain (alignTo3DTiles)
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
    this.heightAt = (lat, lon) => this.terrainAt(lat, lon) + this.tileOffset;
    this.terrainAt = (lat, lon) => {
      const fx = Math.min(Math.max((lon - g.lon0) / g.stepLon, 0), g.nx - 1.001);
      const fy = Math.min(Math.max((lat - g.lat0) / g.stepLat, 0), g.ny - 1.001);
      const i = Math.floor(fx), j = Math.floor(fy), u = fx - i, v = fy - j;
      const at = (a, b) => h[b * g.nx + a];
      return (at(i, j) * (1 - u) + at(i + 1, j) * u) * (1 - v) + (at(i, j + 1) * (1 - u) + at(i + 1, j + 1) * u) * v;
    };
    this.baseHeight = h.reduce((a, b) => a + b, 0) / h.length;
  }

  /** Google Photorealistic tiles sit at a different height than World Terrain (here several metres higher), which
   *  buried the fence and trails under the mesh. Sample the tiles at the nodes and fence corners and shift every
   *  height by the MEDIAN difference (robust to the odd tree or roof over a sample point). Returns the offset (m). */
  async alignTo3DTiles(scene) {
    const pts = this.per.map((p) => [p.lat, p.lon]).concat(this.layout.nodes.map((n) => [n.lat, n.lon]),
      [[this.layout.gate.lat, this.layout.gate.lon]]);
    try {
      const carts = await scene.sampleHeightMostDetailed(pts.map(([lat, lon]) => Cesium.Cartographic.fromDegrees(lon, lat)));
      const d = carts.map((c, i) => c.height - this.terrainAt(pts[i][0], pts[i][1])).filter(Number.isFinite).sort((a, b) => a - b);
      if (d.length) this.tileOffset = d[Math.floor(d.length / 2)];
    } catch (e) {
      console.warn("3D tiles height sampling failed; keeping World Terrain heights", e);
    }
    return this.tileOffset;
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

  /** Fence points from s0 to s1 along the SHORTER way round (s1 may be behind s0): trails follow the fence. */
  fencePath(s0, s1, step = 2) {
    const fwd = this.wrap(s1 - s0);
    if (fwd <= this.length / 2) return this.fenceLine(s0, s0 + Math.max(fwd, 1e-6), step);
    return this.fenceLine(s1, s1 + (this.length - fwd), step).reverse();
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
      depthFailMaterial: Cesium.Color.fromCssColorString("#e2e8f0").withAlpha(0.35),
    },
  });
  viewer.entities.add({
    position: site.pos(gate.lat, gate.lon, FENCE_H + 2.2),
    label: labelStyle("GATE", "#fbbf24", 15, null),
  });
}

/** Crisp labels: glyphs rasterised at 2x and drawn at scale 0.5, white-ish text with a dark outline, always on top.
 *  maxDist: hide the label beyond this camera distance (m) so node/camera names do not pile up when zoomed out;
 *  null = always shown. */
export function labelStyle(text, color = "#ffffff", size = 15, maxDist = 1500) {
  return {
    text,
    font: `700 ${size * 2}px "Segoe UI", system-ui, sans-serif`,
    scale: 0.5,
    fillColor: Cesium.Color.fromCssColorString(color),
    outlineColor: Cesium.Color.fromCssColorString("#020617"),
    outlineWidth: 6,
    style: Cesium.LabelStyle.FILL_AND_OUTLINE,
    verticalOrigin: Cesium.VerticalOrigin.BOTTOM,
    disableDepthTestDistance: Number.POSITIVE_INFINITY,
    distanceDisplayCondition: maxDist ? new Cesium.DistanceDisplayCondition(0, maxDist) : undefined,
    scaleByDistance: new Cesium.NearFarScalar(60, 1.0, 600, 0.75),
  };
}

/** Point-in-polygon on lat/lon corners (local east/north plane; fine for a site of a few km). */
export function insidePolygon(lat, lon, corners) {
  const c = Math.cos(Cesium.Math.toRadians(corners[0].lat));
  const x = lon * c, y = lat;
  let inside = false;
  for (let i = 0, j = corners.length - 1; i < corners.length; j = i++) {
    const xi = corners[i].lon * c, yi = corners[i].lat, xj = corners[j].lon * c, yj = corners[j].lat;
    if ((yi > y) !== (yj > y) && x < xi + ((y - yi) * (xj - xi)) / (yj - yi)) inside = !inside;
  }
  return inside;
}

/** Every configured site with corners (layout.sites). The active site is the full fence drawn above; the others get
 *  a ground-clamped outline and their name. */
export function drawSites(viewer, sites) {
  for (const st of sites || []) {
    if (st.active || !st.corners?.length) continue;
    const ring = st.corners.concat([st.corners[0]]);
    viewer.entities.add({
      polyline: { positions: ring.map((p) => Cesium.Cartesian3.fromDegrees(p.lon, p.lat)), width: 3, clampToGround: true,
        material: new Cesium.PolylineDashMaterialProperty({ color: Cesium.Color.fromCssColorString("#a78bfa"), dashLength: 16 }) },
    });
    const lat = st.corners.reduce((a, p) => a + p.lat, 0) / st.corners.length;
    const lon = st.corners.reduce((a, p) => a + p.lon, 0) / st.corners.length;
    viewer.entities.add({ position: Cesium.Cartesian3.fromDegrees(lon, lat, 30),
      label: { ...labelStyle(st.name, "#c4b5fd", 15, null), heightReference: Cesium.HeightReference.RELATIVE_TO_GROUND } });
  }
}

const CAM_H = 8;
const CAM_OK = Cesium.Color.fromCssColorString("#38bdf8");
const CAM_DOWN = Cesium.Color.fromCssColorString("#64748b");

/** CCTV cameras: a mast + housing and a translucent downward view cone covering the camera's zone.
 *  Cones turn grey while the camera is down (state from sentrymesh/sim/truth cctv). */
export class CameraLayer {
  constructor(viewer, site) {
    this.state = {};
    this.parts = {};
    this.cams = site.layout.cameras;
    for (const c of this.cams) {
      this.state[c.id] = true;
      const cone = viewer.entities.add({
        position: site.pos(c.lat, c.lon, CAM_H / 2),
        cylinder: { length: CAM_H, topRadius: 0.3, bottomRadius: c.radius_m, material: CAM_OK.withAlpha(0.16) },
      });
      const ring = [];
      for (let k = 0; k <= 64; k++) {
        const a = (k / 64) * 2 * Math.PI;
        const dLat = (c.radius_m * Math.sin(a)) / M_PER_DEG_LAT;
        const dLon = (c.radius_m * Math.cos(a)) / (M_PER_DEG_LAT * Math.cos(Cesium.Math.toRadians(c.lat)));
        ring.push(site.pos(c.lat + dLat, c.lon + dLon, 0.25));
      }
      const outline = viewer.entities.add({ polyline: { positions: ring, width: 2, material: CAM_OK.withAlpha(0.8) } });
      viewer.entities.add({
        position: site.pos(c.lat, c.lon, CAM_H / 2),
        cylinder: { length: CAM_H, topRadius: 0.08, bottomRadius: 0.08, material: Cesium.Color.fromCssColorString("#475569") },
      });
      const head = viewer.entities.add({
        position: site.pos(c.lat, c.lon, CAM_H + 0.25),
        box: { dimensions: new Cesium.Cartesian3(0.7, 0.4, 0.4), material: CAM_OK },
        label: { ...labelStyle(c.id, "#7dd3fc", 14, 400), pixelOffset: new Cesium.Cartesian2(0, -12) },
      });
      this.parts[c.id] = { cone, outline, head };
    }
  }

  /** Returns true if anything changed (the caller then requests a frame). */
  update(cctv) {
    let changed = false;
    for (const [id, v] of Object.entries(cctv || {})) {
      const on = !!v;
      if (this.state[id] === on || !this.parts[id]) continue;
      this.state[id] = on;
      changed = true;
      const col = on ? CAM_OK : CAM_DOWN, p = this.parts[id];
      p.cone.cylinder.material = col.withAlpha(on ? 0.16 : 0.1);
      p.outline.polyline.material = col.withAlpha(0.8);
      p.head.box.material = col;
      p.head.label.text = `${id}${on ? "" : " (DOWN)"}`;
    }
    return changed;
  }
}
