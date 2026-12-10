// Copies Cesium's static assets (workers, widgets, assets, third-party) into public/cesium/, where
// index.html points CESIUM_BASE_URL. Skips the copy when the installed Cesium version is already there.
import { cpSync, existsSync, readFileSync, writeFileSync, rmSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const root = join(dirname(fileURLToPath(import.meta.url)), "..");
const src = join(root, "node_modules", "cesium", "Build", "Cesium");
const dst = join(root, "public", "cesium");
const version = JSON.parse(readFileSync(join(root, "node_modules", "cesium", "package.json"), "utf8")).version;
const stamp = join(dst, "VERSION");
if (existsSync(stamp) && readFileSync(stamp, "utf8") === version) process.exit(0);
rmSync(dst, { recursive: true, force: true });
for (const dir of ["Workers", "ThirdParty", "Assets", "Widgets"]) cpSync(join(src, dir), join(dst, dir), { recursive: true });
writeFileSync(stamp, version);
console.log(`copied Cesium ${version} assets to public/cesium`);
