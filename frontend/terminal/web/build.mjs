// Bundles src/ (with ghostty-vt.wasm embedded) into ../vendor/ghostty-web.js for terminal.html.
import {build} from "esbuild";
import {readFile, writeFile} from "node:fs/promises";
import path from "node:path";
import {fileURLToPath} from "node:url";

process.chdir(path.dirname(fileURLToPath(import.meta.url)));

await build({
  entryPoints: ["src/index.ts"],
  bundle: true,
  minify: true,
  format: "iife",
  globalName: "GhosttyWeb",
  target: "chrome110",
  outfile: "../vendor/ghostty-web.js",
  legalComments: "none",
  loader: {".wasm": "binary"},
});

const commit = (await readFile("GHOSTTY_COMMIT", "utf8")).trim();
const bar = "=".repeat(72);
const section = async (title, file) => `${bar}\n${title}\n${bar}\n${await readFile(file, "utf8")}`;
await writeFile("../vendor/THIRD_PARTY_LICENSES.txt", `THETA TERMINAL — THIRD-PARTY NOTICES

vendor/ghostty-web.js bundles libghostty-vt, built to WebAssembly from Ghostty commit ${commit},
and the terminal code in frontend/terminal/web/src, which began as AurigaX's fork of Coder's
ghostty-web (0.3.9) and is maintained in this repository. vendor/JetBrainsMono-*.ttf are
JetBrains Mono 2.304, Ghostty's default font.

${await section(`Ghostty (libghostty-vt) ${commit}`, "licenses/ghostty-LICENSE")}
${await section("ghostty-web (Coder, AurigaX)", "licenses/ghostty-web-LICENSE")}
${await section("JetBrains Mono 2.304", "licenses/JetBrainsMono-OFL.txt")}`);
console.log(`Bundled the terminal with libghostty-vt from Ghostty ${commit.slice(0, 12)}.`);
