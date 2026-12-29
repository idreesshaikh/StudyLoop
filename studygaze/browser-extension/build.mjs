#!/usr/bin/env node
// Build the extension with esbuild, single-sourcing the version from package.json:
//  - puts it into background.ts as __BB_VERSION__
//  - keeps manifest.json's "version" in sync (Chrome reads that file directly)
// Run via `npm run build`.
import { build } from "esbuild";
import { copyFileSync, readFileSync, writeFileSync } from "fs";
import { fileURLToPath } from "url";
import { dirname, join } from "path";

const dir = dirname(fileURLToPath(import.meta.url));
const version = String(JSON.parse(readFileSync(join(dir, "package.json"), "utf8")).version || "0.0.0");

// Keep manifest.json in lockstep so chrome://extensions shows the same number.
const manifestPath = join(dir, "manifest.json");
const manifest = JSON.parse(readFileSync(manifestPath, "utf8"));
if (manifest.version !== version) {
  manifest.version = version;
  writeFileSync(manifestPath, JSON.stringify(manifest, null, 2) + "\n");
}

await build({
  entryPoints: [join(dir, "src/background.ts"), join(dir, "src/options.ts")],
  bundle: true,
  format: "iife",
  outdir: dir,
  target: "chrome116",
  define: { __BB_VERSION__: JSON.stringify(version) },
});

// What background.ts puts into pages, each a script of its own: the replay's recorder (with rrweb in it) and the watcher.
for (const [entry, file] of [["rrweb-record-entry", "rrweb-record"], ["watch-entry", "bb-watch"]]) {
  await build({
    entryPoints: [join(dir, `src/${entry}.ts`)],
    bundle: true,
    format: "iife",
    outfile: join(dir, `vendor/${file}.js`),
    target: "chrome116",
    legalComments: "none",
  });
}

// StudyGaze writes a session's replay page with this player (src/main/browser-bridge.ts).
copyFileSync(join(dir, "node_modules/rrweb-player/dist/rrweb-player.umd.min.cjs"), join(dir, "vendor/rrweb-player.js"));
copyFileSync(join(dir, "node_modules/rrweb-player/dist/style.min.css"), join(dir, "vendor/rrweb-player.css"));
console.log(`built StudyBrowser ${version}`);
