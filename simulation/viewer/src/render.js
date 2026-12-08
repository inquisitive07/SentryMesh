// Render on demand (scene.requestRenderMode): Cesium draws a frame only when the camera moves, a tile loads, or we
// ask. Layers register "is something animating?" sources; while any is true a requestAnimationFrame loop keeps
// requesting frames, otherwise the scene sits still (cheap on integrated GPUs). Data changes call request().
export class Animator {
  constructor(viewer) {
    this.scene = viewer.scene;
    this.sources = [];
    const loop = () => {
      if (this.sources.some((f) => f())) this.scene.requestRender();
      requestAnimationFrame(loop);
    };
    requestAnimationFrame(loop);
  }

  /** fn() -> true while the layer needs continuous frames (pulses, moving actors, rain, a camera flight...). */
  add(fn) {
    this.sources.push(fn);
  }

  request() {
    this.scene.requestRender();
  }
}
