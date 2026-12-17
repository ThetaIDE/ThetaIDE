// Rebuilds ghostty-vt.wasm from Ghostty's source at GHOSTTY_COMMIT.
// Needs git and the official Zig release Ghostty asks for (0.16.0 at the current commit);
// set ZIG to its path if it is not `zig` on PATH. The official Zig build reproduces the
// committed file byte for byte; a distribution's Zig may produce a different, valid one.
import {execFileSync} from "node:child_process";
import {copyFile, readFile} from "node:fs/promises";
import {existsSync} from "node:fs";
import {createHash} from "node:crypto";
import path from "node:path";
import {fileURLToPath} from "node:url";

process.chdir(path.dirname(fileURLToPath(import.meta.url)));
const commit = (await readFile("GHOSTTY_COMMIT", "utf8")).trim();
const src = "ghostty";
const run = (cmd, args, cwd = ".") => execFileSync(cmd, args, {cwd, stdio: "inherit"});

if (!existsSync(path.join(src, ".git"))) {
  run("git", ["clone", "--filter=blob:none", "https://github.com/ghostty-org/ghostty.git", src]);
}
run("git", ["fetch", "--quiet", "origin", commit], src);
run("git", ["checkout", "--quiet", "--detach", commit], src);
run(process.env.ZIG || "zig", ["build", "-Demit-lib-vt", "-Dtarget=wasm32-freestanding", "-Doptimize=ReleaseSmall"], src);
await copyFile(path.join(src, "zig-out", "bin", "ghostty-vt.wasm"), "ghostty-vt.wasm");
await copyFile(path.join(src, "LICENSE"), path.join("licenses", "ghostty-LICENSE"));
const sha = createHash("sha256").update(await readFile("ghostty-vt.wasm")).digest("hex");
console.log(`Built ghostty-vt.wasm from Ghostty ${commit} (sha256 ${sha}). Run npm run build next.`);
