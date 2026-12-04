// SentryMesh 3D perimeter view. Shows the simulation (sentrymesh/sim/*) and the correlator (sentrymesh/system/*)
// live over MQTT websockets. Adds no detection logic of its own.
import "cesium/Build/Cesium/Widgets/widgets.css";
import "./style.css";
import * as Cesium from "cesium";
import mqtt from "mqtt";
import { ActorLayer } from "./actors.js";
import { IncidentLayer, kindOf } from "./incidents.js";
import { NodeLayer } from "./nodes.js";
import { createScene } from "./scene.js";
import { CameraLayer, Site, drawFence } from "./site.js";
import { UI } from "./ui.js";
import { Weather } from "./weather.js";

const MQTT_URL = import.meta.env.VITE_MQTT_URL || "ws://127.0.0.1:9001";
const P = "sentrymesh";

const app = { site: null, nodes: null, actors: null, incidents: null, cams: null, pending: [], truth: null, simState: null, env: false };

const ui = new UI({
  onStart: (scenario, seed) => send({ cmd: "start", scenario, seed: Number.isFinite(seed) ? seed : 1 }),
  onStop: () => send({ cmd: "stop" }),
});

const { viewer, mode, terrainProvider, notes, hasToken } = await createScene("cesiumContainer");
ui.setSceneMode(mode, hasToken);
ui.notice(notes);
const weather = new Weather(viewer);
weather.setNight(false);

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
  if (!app.site) return void app.pending.push([topic, text]); // layout first
  handle(topic, text);
});

function send(cmd) {
  client.publish(`${P}/sim/control`, JSON.stringify(cmd), { qos: 1 });
}

async function onLayout(layout) {
  if (app.site) return; // the layout is static for a running sim.serve (reload the page after changing config)
  const site = new Site(layout);
  app.site = site;
  await site.sampleHeights(terrainProvider);
  drawFence(viewer, site);
  app.cams = new CameraLayer(viewer, site);
  app.nodes = new NodeLayer(viewer, site);
  app.actors = new ActorLayer(viewer, site, layout.tick_s);
  app.incidents = new IncidentLayer(viewer, site);
  weather.setNight(weather.night, site.center().lon);
  flyTo("overview", 0);
  for (const [t, m] of app.pending.splice(0)) handle(t, m);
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
      app.cams.update(msg.cctv);
      weather.setRain((msg.weather?.rain || 0) > 0);
    } else if (parts[2] === "state") {
      app.simState = msg;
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
    return;
  }
  const id = parts[1];
  if (parts[2] === "telemetry") app.nodes.onTelemetry(id, msg);
  else if (parts[2] === "alert") app.nodes.onAlert(id, msg);
  else if (parts[2] === "status") app.nodes.onStatus(id, msg);
}

// periodic UI refresh (node chips fade from alerting/raised back to quiet without new messages)
setInterval(() => {
  if (!app.site) return;
  ui.setNodes(app.nodes.list());
  ui.setConditions({ weather: app.truth?.weather, cctv: app.truth?.cctv, environmental: app.env, simMode: app.simState?.mode });
  if (app.simState?.mode === "down") ui.setBanner(false);
  if (follow) followStep();
}, 500);

// --- camera presets ---------------------------------------------------------------------------------
let follow = false;
let followAt = 0;

function flyTo(preset, duration = 2) {
  const site = app.site;
  if (!site) return;
  follow = preset === "follow";
  for (const b of document.querySelectorAll("[data-cam]")) b.classList.toggle("active", b.dataset.cam === preset);
  if (preset === "overview") {
    const c = site.center();
    const sphere = new Cesium.BoundingSphere(site.pos(c.lat, c.lon, 0), site.radius() * 1.15);
    viewer.camera.flyToBoundingSphere(sphere, { duration,
      offset: new Cesium.HeadingPitchRange(Cesium.Math.toRadians(20), Cesium.Math.toRadians(-38), site.radius() * 2.6) });
  } else if (preset === "gate") {
    const g = site.layout.gate;
    viewer.camera.flyToBoundingSphere(new Cesium.BoundingSphere(site.pos(g.lat, g.lon, 1), 10), { duration,
      offset: new Cesium.HeadingPitchRange(Cesium.Math.toRadians(0), Cesium.Math.toRadians(-25), 70) });
  } else if (preset === "follow") {
    followAt = 0;
    followStep(duration);
  }
}

function followStep(duration = 1.0) {
  if (Date.now() - followAt < 1000) return;
  followAt = Date.now();
  const p = app.incidents?.followTarget() || app.actors?.firstIntruder();
  if (!p) return;
  const heading = viewer.camera.heading;
  viewer.camera.flyToBoundingSphere(new Cesium.BoundingSphere(app.site.pos(p.lat, p.lon, 1), 8), { duration,
    offset: new Cesium.HeadingPitchRange(heading, Cesium.Math.toRadians(-30), 55),
    easingFunction: Cesium.EasingFunction.LINEAR_NONE });
}

for (const b of document.querySelectorAll("[data-cam]")) b.onclick = () => flyTo(b.dataset.cam);
// any manual camera interaction ends follow mode
viewer.screenSpaceEventHandler.setInputAction(() => {
  if (follow) flyTo("none");
}, Cesium.ScreenSpaceEventType.LEFT_DOWN);

document.getElementById("dayNight").onclick = (e) => {
  weather.setNight(!weather.night);
  e.target.textContent = weather.night ? "Day" : "Night";
};
