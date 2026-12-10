// Storm visuals (rain particles around the camera, darker sky) and day/night lighting.
// Rain follows the SIMULATED weather (sim/truth); the "WEATHER - SUPPRESSED" banner follows the CORRELATOR
// (sentrymesh/system/weather environmental flag): they are different things and are shown separately.
import * as Cesium from "cesium";

const RAIN_RADIUS = 150; // m around the camera (light rain: integrated GPUs)
const FALL_PER_FRAME = 4.0; // m per frame

function rainImage() {
  const c = document.createElement("canvas");
  c.width = 4;
  c.height = 32;
  const g = c.getContext("2d");
  const grad = g.createLinearGradient(0, 0, 0, 32);
  grad.addColorStop(0, "rgba(200,220,255,0)");
  grad.addColorStop(1, "rgba(200,220,255,0.9)");
  g.fillStyle = grad;
  g.fillRect(1, 0, 2, 32);
  return c;
}

export class Weather {
  constructor(viewer) {
    this.viewer = viewer;
    this.rain = null;
    this.raining = false;
    this.night = false;
    this.storm = false;
    this.brightness = Cesium.PostProcessStageLibrary.createBrightnessStage();
    this.brightness.uniforms.brightness = 1.0;
    this.brightness.enabled = false;
    viewer.scene.postProcessStages.add(this.brightness);
    viewer.scene.preUpdate.addEventListener(() => {
      if (this.rain) this.rain.modelMatrix = Cesium.Matrix4.fromTranslation(viewer.scene.camera.positionWC);
    });
  }

  setRain(on) {
    if (new URLSearchParams(location.search).get("rain") === "0") on = false; // ?rain=0: no particles (slow GPUs)
    if (on === this.raining) return;
    this.raining = on;
    const scene = this.viewer.scene;
    if (on) {
      const scratch = new Cesium.Cartesian3();
      this.rain = scene.primitives.add(new Cesium.ParticleSystem({
        modelMatrix: Cesium.Matrix4.fromTranslation(scene.camera.positionWC),
        speed: -1.0,
        lifetime: 1.0,
        emitter: new Cesium.SphereEmitter(RAIN_RADIUS),
        startScale: 1.0,
        endScale: 0.6,
        image: rainImage(),
        emissionRate: 600.0,
        startColor: new Cesium.Color(0.7, 0.8, 1.0, 0.0),
        endColor: new Cesium.Color(0.7, 0.8, 1.0, 0.7),
        imageSize: new Cesium.Cartesian2(2, 16),
        updateCallback: (particle) => {
          // fall towards the Earth's centre (down) every frame
          Cesium.Cartesian3.normalize(particle.position, scratch);
          Cesium.Cartesian3.multiplyByScalar(scratch, -FALL_PER_FRAME, scratch);
          Cesium.Cartesian3.add(particle.position, scratch, particle.position);
        },
      }));
    } else if (this.rain) {
      scene.primitives.remove(this.rain);
      this.rain = null;
    }
    this.apply();
  }

  setStorm(active) {
    if (active === this.storm) return;
    this.storm = active;
    this.apply();
  }

  setNight(on, siteLon) {
    this.night = on;
    if (siteLon !== undefined) this.lon = siteLon;
    const viewer = this.viewer;
    viewer.scene.globe.enableLighting = on;
    // fix the clock at local solar noon / 22:00 at the site's longitude
    const lon = this.lon ?? 0;
    const now = new Date();
    const utcHour = ((on ? 22 : 12) - lon / 15 + 48) % 24;
    const d = new Date(Date.UTC(now.getUTCFullYear(), now.getUTCMonth(), now.getUTCDate(), 0, 0, 0));
    d.setUTCMinutes(Math.round(utcHour * 60));
    viewer.clock.currentTime = Cesium.JulianDate.fromDate(d);
    viewer.clock.shouldAnimate = true;
    viewer.clock.multiplier = 1;
    this.apply();
  }

  apply() {
    let b = 1.0;
    if (this.night) b *= 0.45;
    if (this.raining || this.storm) b *= 0.8;
    this.brightness.enabled = b < 0.999;
    this.brightness.uniforms.brightness = b;
    const atm = this.viewer.scene.skyAtmosphere;
    if (atm) {
      atm.brightnessShift = this.raining ? -0.4 : 0.0;
      atm.saturationShift = this.raining ? -0.6 : 0.0;
    }
    this.viewer.scene.fog.density = this.raining ? 0.0005 : 0.0002;
  }
}
