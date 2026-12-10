import { defineConfig } from "vite";

// Dashboard uses 5173; the 3D viewer runs on 5174.
export default defineConfig({
  server: { port: 5174, strictPort: true },
  preview: { port: 5174, strictPort: true },
  build: { chunkSizeWarningLimit: 8000 },
});
