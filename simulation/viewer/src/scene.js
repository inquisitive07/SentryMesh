// Cesium viewer + scene: World Terrain; Google Photorealistic 3D Tiles if the ion token can use them,
// else Cesium OSM Buildings + ion imagery (automatic fallback). Without any token: OpenStreetMap imagery,
// flat terrain. Attributions stay visible (Cesium credit container is never hidden).
import * as Cesium from "cesium";

export async function createScene(containerId) {
  const token = (import.meta.env.VITE_CESIUM_ION_TOKEN || "").trim();
  const notes = [];
  if (token) Cesium.Ion.defaultAccessToken = token;
  else notes.push("No Cesium ion token: set VITE_CESIUM_ION_TOKEN in simulation/viewer/.env.local (see .env.example).");

  let terrainProvider = new Cesium.EllipsoidTerrainProvider();
  if (token) {
    try {
      terrainProvider = await Cesium.createWorldTerrainAsync();
    } catch (e) {
      console.warn("World Terrain unavailable, using flat terrain", e);
      notes.push("Cesium World Terrain unavailable (token?): flat terrain.");
    }
  }

  const viewer = new Cesium.Viewer(containerId, {
    terrainProvider,
    baseLayer: token
      ? undefined // default ion imagery (Bing aerial)
      : Cesium.ImageryLayer.fromProviderAsync(
          Promise.resolve(new Cesium.OpenStreetMapImageryProvider({ url: "https://tile.openstreetmap.org/" })),
        ),
    baseLayerPicker: false,
    geocoder: false, // no geocoder at all (Google tiles may only be used with Google's geocoder)
    homeButton: false,
    sceneModePicker: false,
    navigationHelpButton: false,
    animation: false,
    timeline: false,
    fullscreenButton: false,
    infoBox: false,
    selectionIndicator: false,
    shouldAnimate: true,
    showRenderLoopErrors: false,
  });
  // A demo must not freeze on one bad frame: log the error and restart the render loop.
  viewer.scene.renderError.addEventListener((_scene, err) => {
    console.error("render error (render loop restarted)", err);
    setTimeout(() => { viewer.useDefaultRenderLoop = true; }, 250);
  });
  viewer.scene.globe.depthTestAgainstTerrain = true;
  viewer.scene.postProcessStages.fxaa.enabled = true;

  const want = (new URLSearchParams(location.search).get("scene") || import.meta.env.VITE_SCENE || "auto").toLowerCase();
  let mode = "fallback";
  if (token && want !== "fallback") {
    try {
      const tileset = await Cesium.createGooglePhotorealistic3DTileset({ onlyUsingWithGoogleGeocoder: true });
      viewer.scene.primitives.add(tileset);
      viewer.scene.globe.show = false; // the photorealistic tiles include the ground
      mode = "google";
    } catch (e) {
      console.warn("Google Photorealistic 3D Tiles unavailable on this token: using fallback scene", e);
      if (want === "google") notes.push("Google Photorealistic 3D Tiles unavailable on this token: fallback scene.");
    }
  }
  if (mode === "fallback" && token) {
    try {
      viewer.scene.primitives.add(await Cesium.createOsmBuildingsAsync());
    } catch (e) {
      console.warn("OSM Buildings unavailable", e);
    }
  }
  return { viewer, mode, terrainProvider, notes, hasToken: !!token };
}
