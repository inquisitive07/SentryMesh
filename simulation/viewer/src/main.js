// SentryMesh 3D perimeter view. Shows the simulation (sentrymesh/sim/*) and the correlator (sentrymesh/system/*)
// live over MQTT websockets. Adds no detection logic of its own.
// URL flags: ?debug=1 FPS counter | ?rain=0 no rain particles | ?scene=fallback|google
// Keys: 1 Overview, 2 Gate, 3 Follow intruder, 4 / R Reset view.
import "cesium/Build/Cesium/Widgets/widgets.css";
import "./style.css";
import * as Cesium from "cesium";
import mqtt from "mqtt";
import { ActorLayer } from "./actors.js";
import { IncidentLayer, kindOf } from "./incidents.js";
import { NodeLayer } from "./nodes.js";
import { Animator } from "./render.js";
import { createScene } from "./scene.js";
import { CameraLayer, Site, drawFence, drawSites, insidePolygon } from "./site.js";
import { UI } from "./ui.js";
import { Weather } from "./weather.js";

const MQTT_URL = import.meta.env.VITE_MQTT_URL || "ws://127.0.0.1:9001";
const P = "sentrymesh";

const app = { site: null, nodes: null, actors: null, incidents: null, cams: null, pending: [], truth: null, simState: null,
  env: false, runKey: null, ready: false };

const ui = new UI({
  onStart: (scenario, seed) => send({ cmd: "start", scenario, seed: Number.isFinite(seed) ? seed : 1 }),
  onStop: () => {
    send({ cmd: "stop" });
    clearRun();
  },
});

const { viewer, mode, terrainProvider, notes, hasToken } = await createScene("cesiumContainer");
ui.setSceneMode(mode, hasToken);
ui.notice(notes);
const weather = new Weather(viewer);
weather.setNight(false);
const anim = new Animator(viewer);
if (new URLSearchParams(location.search).get("debug") === "1") window.sentrymesh = { viewer, app }; // console/test access
let flying = false;
anim.add(() => flying || follow);
anim.add(() => weather.raining);
anim.add(() => !!app.nodes?.isAnimating());
anim.add(() => !!app.incidents?.isAnimating());
anim.add(() => !!app.actors?.isAnimating());

// --- MQTT ---------------------------------------------------------------------------------------------
const client = mqtt.connect(MQTT_URL, { clientId: `sentrymesh-viewer-${Math.random().toString(16).slice(2, 8)}`, reconnectPeriod: 2000 });
client.on("connect", () => {
  ui.setConnection(`connected (${MQTT_URL})`, true);
  client.subscribe([`${P}/sim/layout`, `${P}/sim/state`, `${P}/sim/truth`, `${P}/+/telemetry`, `${P}/+/alert`,
    `${P}/+/status`, `${P}/system/incident`, `${P}/system/watch`, `${P}/system/weather`]);
});
client.on("reconnect", () => ui.setConnection(`reconnecting to ${MQTT_URL} (broker with websocket listener running?)`, false));
client.on("error", (e) => ui.setConnection(`error: ${e.message}`, false));
client.on("message", (topic, buf) => {
  const text = buf.toString();
  if (topic === `${P}/sim/layout`) return onLayout(JSON.parse(text));
  if (!app.ready) return void app.pending.push([topic, text]); // layout + layers first
  handle(topic, text);
});

function send(cmd) {
  client.publish(`${P}/sim/control`, JSON.stringify(cmd), { qos: 1 });
}

async function onLayout(layout) {
  if (app.site) return; // the layout is static for a running sim.serve (reload the page after changing config)
  const site = new Site(layout);
  app.site = site; // messages keep queueing in app.pending until app.ready (heights load asynchronously)
  await site.sampleHeights(terrainProvider);
  if (mode === "google") console.info(`3D tiles height offset ${(await site.alignTo3DTiles(viewer.scene)).toFixed(2)} m`);
  drawFence(viewer, site);
  drawSites(viewer, layout.sites);
  app.cams = new CameraLayer(viewer, site);
  app.nodes = new NodeLayer(viewer, site);
  app.actors = new ActorLayer(viewer, site, layout.tick_s);
  app.incidents = new IncidentLayer(viewer, site);
  ui.setSite(layout.site?.name || "");
  weather.setNight(weather.night, site.center().lon);
  setupCameraLimits();
  flyTo("reset", 0);
  app.ready = true;
  for (const [t, m] of app.pending.splice(0)) handle(t, m);
  anim.request();
}

/** New scenario run, back to idle, or Stop: remove trails, markers, pulses, actors and the feed. */
function clearRun() {
  app.incidents?.clear();
  app.nodes?.clear();
  app.actors?.clear();
  ui.clearFeed();
  app.nodes?.setFlaggedGaps([]);
  anim.request();
}

function handle(topic, text) {
  const parts = topic.split("/");
  let msg;
  try {
    msg = text.startsWith("{") ? JSON.parse(text) : text;
  } catch {
    return;
  }
  if (parts[1] === "sim") {
    if (parts[2] === "truth") {
      app.truth = msg;
      app.actors.update(msg);
      app.nodes.setTruthOffline(msg.offline_nodes);
      if (app.cams.update(msg.cctv)) anim.request();
      weather.setRain((msg.weather?.rain || 0) > 0);
    } else if (parts[2] === "state") {
      app.simState = msg;
      const key = msg.mode === "scenario" ? `run:${msg.scenario}:${msg.run_dir || ""}:${msg.seed}` : msg.mode;
      if (app.runKey !== null && key !== app.runKey) clearRun();
      app.runKey = key;
      ui.setSimState(msg);
    }
    return;
  }
  if (parts[1] === "system") {
    if (parts[2] === "weather") {
      app.env = !!msg.environmental;
      ui.setBanner(app.env);
      weather.setStorm(app.env);
    } else {
      app.incidents.onMessage(msg, topic);
      ui.feedMessage(msg, kindOf(msg, topic));
      app.nodes.setFlaggedGaps(app.incidents.flaggedGaps());
    }
    anim.request();
    return;
  }
  const id = parts[1];
  if (parts[2] === "telemetry") app.nodes.onTelemetry(id, msg); // batched: applied in the 4 Hz refresh
  else if (parts[2] === "alert") {
    app.nodes.onAlert(id, msg);
    anim.request();
  } else if (parts[2] === "status") app.nodes.onStatus(id, msg);
}

// 4 Hz: apply batched telemetry, node/incident state changes (only changed entities are touched)
setInterval(() => {
  if (!app.ready) return;
  const a = app.nodes.refresh();
  const b = app.incidents.refresh();
  if (a || b) anim.request();
}, 250);

// 2 Hz: DOM panels, follow camera
setInterval(() => {
  if (!app.ready) return;
  ui.setNodes(app.nodes.list());
  ui.setConditions({ weather: app.truth?.weather, cctv: app.truth?.cctv, environmental: app.env, simMode: app.simState?.mode });
  if (app.simState?.mode === "down") ui.setBanner(false);
  if (follow) followStep();
}, 500);

// --- camera presets & limits ---------------------------------------------------------------------------
let follow = false;
let followAt = 0;
const PITCH_MIN = Cesium.Math.toRadians(-89); // straight down
const PITCH_MAX = Cesium.Math.toRadians(-10); // never level with / above the horizon

function siteSphere() {
  const pts = app.site.fenceLine(0, app.site.length, 5).map((p) => app.site.pos(p.lat, p.lon, 2));
  return Cesium.BoundingSphere.fromPoints(pts);
}

function fly(sphere, heading, pitch, range, duration, extra = {}) {
  flying = true;
  const done = () => { flying = false; anim.request(); };
  viewer.camera.flyToBoundingSphere(sphere, { duration, complete: done, cancel: done,
    offset: new Cesium.HeadingPitchRange(Cesium.Math.toRadians(heading), Cesium.Math.toRadians(pitch), range), ...extra });
}

function flyTo(preset, duration = 1.5) {
  const site = app.site;
  if (!site) return;
  follow = preset === "follow";
  for (const b of document.querySelectorAll("[data-cam]")) b.classList.toggle("active", b.dataset.cam === preset);
  if (preset === "overview") {
    const s = siteSphere();
    fly(s, 20, -40, s.radius * 2.9, duration);
  } else if (preset === "reset") {
    const s = siteSphere();
    fly(s, 0, -60, s.radius * 2.6, duration);
  } else if (preset === "gate") {
    const g = site.layout.gate;
    // look at the gate from inside the site, towards the outside
    fly(new Cesium.BoundingSphere(site.pos(g.lat, g.lon, 1), 10), gateHeading(), -25, 55, duration);
  } else if (preset === "follow") {
    followAt = 0;
    followStep(duration);
  }
  anim.request();
}

/** Camera heading that looks across the gate from the site's centre (so the gate is in front of the camera). */
function gateHeading() {
  const c = app.site.center(), g = app.site.layout.gate;
  const dE = (g.lon - c.lon) * Math.cos(Cesium.Math.toRadians(c.lat)), dN = g.lat - c.lat;
  return Cesium.Math.toDegrees(Math.atan2(dE, dN));
}

function followStep(duration = 1.0) {
  if (Date.now() - followAt < 1000) return;
  followAt = Date.now();
  const p = app.incidents?.followTarget() || app.actors?.firstIntruder();
  if (!p) return;
  const heading = Cesium.Math.toDegrees(viewer.camera.heading);
  fly(new Cesium.BoundingSphere(app.site.pos(p.lat, p.lon, 1), 8), heading, -30, 50, duration,
    { easingFunction: Cesium.EasingFunction.LINEAR_NONE });
}

function setupCameraLimits() {
  const s = siteSphere();
  const ctl = viewer.scene.screenSpaceCameraController;
  ctl.minimumZoomDistance = 5;
  ctl.maximumZoomDistance = Math.max(1500, 8 * s.radius);
  // keep the camera looking down at the site: clamp tilt after any user move
  viewer.scene.postRender.addEventListener(() => {
    if (flying) return;
    const cam = viewer.camera;
    if (cam.pitch > PITCH_MAX || cam.pitch < PITCH_MIN) {
      cam.setView({ orientation: { heading: cam.heading, pitch: Cesium.Math.clamp(cam.pitch, PITCH_MIN, PITCH_MAX), roll: 0 } });
    }
  });
  // wandered off (panned far away from the site)? come back to the overview
  viewer.camera.moveEnd.addEventListener(() => {
    if (flying) return;
    const d = Cesium.Cartesian3.distance(viewer.camera.positionWC, s.center);
    if (d > 1.5 * ctl.maximumZoomDistance) flyTo("overview");
  });
}

for (const b of document.querySelectorAll("[data-cam]")) b.onclick = () => flyTo(b.dataset.cam);
// any manual camera interaction ends follow mode
viewer.screenSpaceEventHandler.setInputAction(() => {
  if (follow) flyTo("none");
}, Cesium.ScreenSpaceEventType.LEFT_DOWN);

window.addEventListener("keydown", (e) => {
  if (e.target.closest("input, textarea, select") || e.ctrlKey || e.altKey || e.metaKey) return;
  const preset = { 1: "overview", 2: "gate", 3: "follow", 4: "reset", r: "reset", R: "reset" }[e.key];
  if (preset) {
    e.preventDefault();
    flyTo(preset);
  }
});

// click the map: which configured site (geo.sites) is this point inside?
viewer.screenSpaceEventHandler.setInputAction((ev) => {
  if (!app.site) return;
  // the click ray against a horizontal plane at the site's ground height (the bare ellipsoid would be ~900 m off
  // here: the campus is that high above it); a depth pick is used only if it lands near that plane
  const c0 = app.site.center();
  const ground = app.site.pos(c0.lat, c0.lon, 0);
  const plane = Cesium.Plane.fromPointNormal(ground, Cesium.Ellipsoid.WGS84.geodeticSurfaceNormal(ground, new Cesium.Cartesian3()));
  let p = Cesium.IntersectionTests.rayPlane(viewer.camera.getPickRay(ev.position), plane);
  const depth = viewer.scene.pickPositionSupported ? viewer.scene.pickPosition(ev.position) : undefined;
  if (depth && p && Cesium.Cartesian3.distance(depth, p) < 50) p = depth;
  if (!p) return;
  const c = Cesium.Cartographic.fromCartesian(p);
  const lat = Cesium.Math.toDegrees(c.latitude), lon = Cesium.Math.toDegrees(c.longitude);
  const st = (app.site.layout.sites || []).find((x) => insidePolygon(lat, lon, x.corners));
  ui.setPointed(`${lat.toFixed(6)}, ${lon.toFixed(6)}: ${st ? `inside ${st.name}` : "outside all sites"}`);
}, Cesium.ScreenSpaceEventType.LEFT_CLICK);

document.getElementById("dayNight").onclick = (e) => {
  weather.setNight(!weather.night);
  e.target.textContent = weather.night ? "Day" : "Night";
  anim.request();
};
