# Terminal engine

The embedded terminal (`frontend/terminal/`) runs Ghostty's terminal engine. libghostty-vt,
built to WebAssembly from Ghostty's source at a pinned commit, parses the shell's output and keeps
the screen. Theta's own TypeScript in `web/src/` (it began as a fork of ghostty-web) draws it with
WebGL, or a canvas when WebGL 2 is unavailable, inside a Qt WebEngine page. A pseudo-terminal
(ConPTY on Windows) connects the page to the shell over a QWebChannel bridge.

| Piece | File |
| --- | --- |
| PTY and shell | `pty_session.py`, `win_pty_session.py` |
| Qt widget, bridge, themes, context menu | `terminal_widget.py` |
| Page: engine setup, keys, clipboard, notifications, focus, drawing | `terminal.html` |
| Terminal source, engine and build | `web/src/`, `web/ghostty-vt.wasm`, `web/` ([README](../../frontend/terminal/web/README.md)) |
| Built bundle | `vendor/ghostty-web.js` |
| Fonts | `vendor/JetBrainsMono-*.ttf`, `vendor/SymbolsNerdFont*.ttf` |

## Why it replaced xterm.js

xterm.js measured character widths with Unicode 11 tables. tmux 3.6 (built with utf8proc) uses
current Unicode widths, so newer emoji, emoji with a variation selector (❤️), joined emoji
(👨‍👩‍👧) and similar characters took a different number of columns in each. tmux draws a pane
that is not focused by moving the cursor into it and writing. Wherever the two disagreed,
everything after such a character landed in the wrong columns and stale characters stayed behind,
so busy panes garbled each other. On a recorded tmux session with two busy panes, xterm.js put
17 of 77 pane rows in the wrong columns and libghostty-vt none. The canvas renderer the page used
was also removed from xterm.js 6 for drawing bugs.

## What the page adds

- **Replies come from the engine.** Device attributes (`ESC[?62;22c`), XTVERSION (`libghostty`),
  mode reports and the Kitty keyboard query are answered by libghostty-vt. The Windows session
  answers ConPTY's first DA1 itself with the same reply.
- **Keys.** Text goes through as typed. On macOS, Option acts as Meta. When the browser reports a
  composed glyph for a shortcut such as Option+period, the encoder uses the base punctuation key.
  Other keys use a legacy table unless
  the program has turned on the Kitty keyboard protocol or application cursor mode for Home and
  End; then libghostty-vt's encoder follows the program's modes. The page keeps zoom keys for
  the IDE and copy, paste, select-all and Cmd+K for the clipboard and clearing. On macOS it binds
  the text-editing keys as Ghostty does by default: Cmd+Left/Right send `^A`/`^E`,
  Cmd+Backspace `^U`, Option+Left/Right `ESC b`/`ESC f`.
- **Font.** JetBrains Mono, Ghostty's default, ships with the page, so the cell box (1.32em tall)
  never depends on the installed fonts. Nerd Font symbols fall back to the bundled Symbols Nerd
  Font. Box drawing, blocks and Powerline separators are drawn from geometry to fill the cell.
- **Size.** The grid has no padding and takes every whole cell that fits. It rests on the panel's
  bottom edge, so a tmux status line meets the IDE's status bar; the fraction of a row left over
  sits above it. There is no scrollbar; the wheel and tmux scroll.
- **Mouse.** Clicks, drags and the wheel reach programs that ask for them, as SGR reports when
  they ask for that. A drag is followed until the button comes up, even when the pointer leaves
  the terminal, and losing focus releases held buttons. Trackpad deltas add up to whole lines,
  at most one wheel report per event. Shift+drag selects in the terminal instead.
- **Clipboard.** OSC 52 writes (tmux `set-clipboard on`) go to the system clipboard through the
  bridge. Reads are never answered.
- **Notifications.** OSC 9 and OSC 777 requests go through the bridge to ThetaIDE's system tray,
  even when their shell is hidden. This also covers requests that tmux forwards with
  `allow-passthrough` enabled. With tmux's `on` setting, the sending pane must be visible in tmux.
  On macOS the running ThetaIDE bundle posts its own Notification Center alerts. Clicking an alert
  brings the sending window to the front and selects its shell if it is still open. The first
  request from a checkout may trigger the system's notification permission prompt.
- **Focus reports.** With DEC mode 1004 on, the page sends `ESC[I` and `ESC[O` as the terminal
  gains and loses focus, including when the panel is hidden.
- **Synchronized output.** While a program holds DEC mode 2026, the page parses but doesn't draw,
  for at most a second, so frames don't tear.
- **Hidden panels.** A hidden terminal keeps parsing but stops drawing and gives up its WebGL
  context; showing it redraws.
- **Clearing.** Cmd+K, *Clear Terminal* and restart send a full reset (RIS) and erase the
  scrollback in the same engine. `Terminal.reset()` replaces the engine but leaves the
  selection reading the old one, so the page doesn't call it.

`TERM` stays `xterm-256color`, so remote hosts need no extra terminfo. `TERM_PROGRAM=ghostty`,
because the emulation is Ghostty's. The renderer draws no images, so the Kitty graphics protocol
and sixel don't display.

## Tests

`tests/test_terminal_engine.py` loads the real page in Qt WebEngine. It replays
`tests/fixtures/terminal/tmux_busy_panes.bin`, a tmux 3.6a client stream with two panes
printing emoji, CJK, box drawing and spinners while a third has focus. It then checks every
pane cell against the column tmux chose. The test also covers engine replies, legacy, application
cursor, Kitty and macOS text-editing key encoding, the bundled font's cell height, the grid filling
the panel, no scrollbar, Powerline caps filling the cell, focus reports, OSC 52, drags released outside the terminal, a
missed release, focus loss mid-drag and trackpad wheel reports. `record_tmux_fixture.py` next to
the fixture regenerates it. It asks tmux for each character's column with cursor position reports.
