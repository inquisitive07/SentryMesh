// Cesium viewer + scene: World Terrain; Google Photorealistic 3D Tiles if the ion token can use them,
// else Cesium OSM Buildings + ion imagery (automatic fallback). Without any token: OpenStreetMap imagery,
// flat terrain. Attributions stay visible (Cesium credit container is never hidden).
// Performance (integrated GPUs): render on demand (see render.js), no shadows, coarser 3D-tile detail, capped tile
// cache. Sharpness: native resolution (devicePixelRatio, capped at 2) + FXAA. ?debug=1 shows the FPS counter.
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
    shadows: false,
    terrainShadows: Cesium.ShadowMode.DISABLED,
    requestRenderMode: true, // draw only on change (camera, tiles, data) or while something animates
    maximumRenderTimeChange: 1.0, // plus a slow refresh as the (real-time) clock advances: lighting stays right
  });
  const params = new URLSearchParams(location.search);
  viewer.resolutionScale = Math.min(window.devicePixelRatio || 1, 2);
  viewer.scene.debugShowFramesPerSecond = params.get("debug") === "1";
  viewer.scene.globe.maximumScreenSpaceError = 3; // default 2: slightly coarser terrain/imagery, far fewer tiles
  viewer.scene.globe.tileCacheSize = 200;
  // A demo must not freeze on one bad frame: log the error and restart the render loop.
  viewer.scene.renderError.addEventListener((_scene, err) => {
    console.error("render error (render loop restarted)", err);
    setTimeout(() => { viewer.useDefaultRenderLoop = true; }, 250);
  });
  viewer.scene.globe.depthTestAgainstTerrain = true;
  viewer.scene.postProcessStages.fxaa.enabled = true;

  const tileOpts = { maximumScreenSpaceError: 24, cacheBytes: 256 * 1024 * 1024, maximumCacheOverflowBytes: 128 * 1024 * 1024 };
  const want = (params.get("scene") || import.meta.env.VITE_SCENE || "auto").toLowerCase();
  let mode = "fallback";
  if (token && want !== "fallback") {
    try {
      const tileset = await Cesium.createGooglePhotorealistic3DTileset({ onlyUsingWithGoogleGeocoder: true }, { ...tileOpts });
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
      viewer.scene.primitives.add(await Cesium.createOsmBuildingsAsync({ ...tileOpts }));
    } catch (e) {
      console.warn("OSM Buildings unavailable", e);
    }
  }
  return { viewer, mode, terrainProvider, notes, hasToken: !!token };
}
