# Terminal engine source

`terminal.html` runs Ghostty's terminal engine, libghostty-vt compiled to WebAssembly, with the
TypeScript in `src/`: the xterm.js-shaped `Terminal`, WebGL and canvas renderers, input,
selection, links and `FitAddon`. Theta loads the bundle `../vendor/ghostty-web.js` locally through
Qt WebEngine, with the WebAssembly embedded. Node, npm and Zig are build-time tools only.

`src/` began as AurigaX's fork (0.3.9) of Coder's ghostty-web, both MIT
(`licenses/ghostty-web-LICENSE`). It is Theta's code now and tracks neither project. Changes
since the fork:

- **Keys.** While a program has turned on the Kitty keyboard protocol, or application cursor mode
  for Home and End, keys go through libghostty-vt's own encoder, which follows the program's
  modes (`encodeForTerminalModes`).
- **Mouse.** A held button is followed on the whole document until it comes up, so a drag
  released outside the terminal still ends (a tmux border drag used to keep resizing). Every move
  checks the browser's button state, and losing focus releases held buttons. Positions are
  clamped to the grid. Wheel deltas add up to whole lines, at most one report per event.
- **No scrollbar.** The built-in scrollbar is gone, and `FitAddon` holds back no width for one.
- **Powerline.** Separators U+E0B0–U+E0BF (triangles, half circles, diagonals) are drawn from
  geometry across the whole cell, as Ghostty draws them, so status-line segments meet their caps.
- **Trimmed.** Only what the page uses: no search add-on, headless terminal or file/URL WASM
  loader. `Terminal` takes the loaded engine as `options.ghostty`.

## Building

```sh
npm ci
npm run typecheck
npm run build        # src/ + ghostty-vt.wasm -> ../vendor/ghostty-web.js and the notices
```

`ghostty-vt.wasm` is committed, built from Ghostty at `GHOSTTY_COMMIT`. To move to another Ghostty
commit, change `GHOSTTY_COMMIT` and run `npm run build:wasm`, then `npm run build`. It needs git and
the official Zig release that commit asks for (0.16.0 now; set `ZIG` if it is not on PATH). The
official Zig reproduces the committed file byte for byte. libghostty-vt's C API is not stable
yet, but `src/abi.ts` reads struct layouts from the library itself, so a moved field fails loudly.
Run the terminal tests after any change:

```sh
QT_QPA_PLATFORM=offscreen venv/bin/python -m pytest tests/test_terminal_engine.py tests/test_terminal.py
```

Commit `src/`, `ghostty-vt.wasm`, `GHOSTTY_COMMIT`, `package-lock.json`, the bundle and
`../vendor/THIRD_PARTY_LICENSES.txt` together.

See [the terminal engine notes](../../../docs/development/TERMINAL_ENGINE.md) for what the page
adds and how it is tested.
