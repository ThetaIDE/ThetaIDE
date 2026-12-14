"""Record tmux_busy_panes.bin and tmux_busy_panes.json for tests/test_terminal_engine.py.

Runs tmux in a pseudo-terminal the way Theta's terminal does, makes two panes print emoji,
CJK, box drawing and spinners while a third pane has focus, and saves the bytes tmux sent to
its client. Then it asks tmux, with cursor position reports from a window the client is not
showing, which column every character of every pane row sits in. The test replays the bytes
into the terminal page and expects each character in the column tmux chose.

Needs tmux (3.6a recorded the committed fixture) and python3 on PATH. Run from anywhere:

    python3 tests/fixtures/terminal/record_tmux_fixture.py

Panes run /bin/sh with a bare environment and the status line shows no host or clock, so the
recording carries nothing about the machine it was made on.
"""
import fcntl
import json
import os
import pty
import select
import struct
import subprocess
import sys
import tempfile
import termios
import time
import tty
from pathlib import Path

HERE = Path(__file__).resolve().parent
SOCKET = "theta-fixture"
COLS, ROWS = 120, 40
SELF = Path(__file__).name

# What libghostty-vt answers, so tmux picks the features it picks in the app.
REPLIES = {
    b"\x1b[c": b"\x1b[?62;22c",
    b"\x1b[0c": b"\x1b[?62;22c",
    b"\x1b[>c": b"\x1b[>1;0;0c",
    b"\x1b[>0c": b"\x1b[>1;0;0c",
    b"\x1b[>q": b"\x1bP>|libghostty\x1b\\",
}

SAMPLES = [
    "plain ascii line",
    "\x1b[32mgreen\x1b[0m \x1b[1;35mbold magenta\x1b[0m \x1b[38;2;250;180;80mtruecolor\x1b[0m",
    "claude marks: ⏺ ✻ ⎿ ✶ · ✢ ✳ ✽ done",
    "box: ╭───╮ │ x │ ╰───╯",
    "emoji (old): ✅ \U0001F680 \U0001F9EA ok",
    "emoji (new): \U0001F972 \U0001FAE0 \U0001FABF \U0001FAE8 after",
    "variation selector: ❤️ ⚠️ ℹ️ after",
    "zwj family: \U0001F468‍\U0001F469‍\U0001F467 after",
    "cjk: 日本語の文字 after",
    "nerd font:    after",
]
SPINNER = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"
# A variation selector, joiner or combining mark widens the cell before it and starts none.
JOINERS = {0x200D, *range(0xFE00, 0xFE10), *range(0x300, 0x370)}


def workload(rounds: int) -> None:
    """Runs in a busy pane."""
    out = sys.stdout
    for r in range(rounds):
        for i, line in enumerate(SAMPLES):
            out.write(f"{r:02d}.{i} {line}\n")
            out.flush()
            time.sleep(0.01)
        for k in range(12):
            out.write(f"\r{SPINNER[k % len(SPINNER)]} working … {k:02d} \U0001F972 step")
            out.flush()
            time.sleep(0.01)
        out.write("\n")
    out.write("WORKLOAD-END\n")
    out.flush()


def probe(src: str, dst: str) -> None:
    """Runs in a hidden tmux window: the column after each codepoint of each line, as tmux sees it."""
    lines = json.loads(Path(src).read_text(encoding="utf-8"))
    fd = sys.stdin.fileno()
    saved = termios.tcgetattr(fd)
    tty.setraw(fd)
    columns = {}
    try:
        for line in lines:
            after = []
            for i in range(1, len(line) + 1):
                os.write(1, ("\r\x1b[2K" + line[:i] + "\x1b[6n").encode())
                reply = b""
                while not reply.endswith(b"R"):
                    reply += os.read(fd, 32)
                after.append(int(reply[reply.rindex(b"[") + 1:-1].split(b";")[1]) - 1)
            columns[line] = after
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, saved)
    Path(dst + ".tmp").write_text(json.dumps(columns, ensure_ascii=False), encoding="utf-8")
    os.rename(dst + ".tmp", dst)


def tmux(*args: str) -> str:
    return subprocess.check_output(["tmux", "-L", SOCKET, *args], text=True)


def record() -> None:
    work = Path(tempfile.mkdtemp(prefix="theta-tmux-fixture-"))
    script = work / SELF
    script.write_bytes(Path(__file__).read_bytes())
    conf = work / "tmux.conf"
    conf.write_text(
        'set -g status on\nset -g mouse on\nset -g focus-events on\nset -sg escape-time 10\n'
        'set -g default-terminal "tmux-256color"\nset -g history-limit 2000\n'
        "set -g default-shell /bin/sh\n"
        "set -g default-command \"env -i PATH=/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin HOME=/tmp "
        "TERM=tmux-256color LANG=en_US.UTF-8 LC_ALL=en_US.UTF-8 PS1='$ ' /bin/sh -i\"\n"
        'set -g status-left "[lab] "\nset -g status-right ""\nset -g automatic-rename off\n',
        encoding="utf-8")
    subprocess.run(["tmux", "-L", SOCKET, "kill-server"], stderr=subprocess.DEVNULL)

    master, slave = pty.openpty()
    fcntl.ioctl(master, termios.TIOCSWINSZ, struct.pack("HHHH", ROWS, COLS, 0, 0))
    env = {"PATH": os.environ["PATH"], "HOME": "/tmp", "TERM": "xterm-256color", "COLORTERM": "truecolor",
           "TERM_PROGRAM": "ghostty", "LANG": "en_US.UTF-8", "LC_ALL": "en_US.UTF-8"}
    client = subprocess.Popen(["tmux", "-L", SOCKET, "-f", str(conf), "new-session", "-n", "lab"],
                              stdin=slave, stdout=slave, stderr=slave, env=env, cwd=work,
                              start_new_session=True)
    os.close(slave)
    stream = bytearray()

    def pump(seconds: float) -> None:
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            ready, _, _ = select.select([master], [], [], 0.02)
            if ready:
                try:
                    chunk = os.read(master, 65536)
                except OSError:
                    return
                stream.extend(chunk)
                for query, reply in REPLIES.items():
                    if query in chunk:
                        os.write(master, reply)

    try:
        pump(1.0)
        # Left and bottom right print; top right has focus the whole time.
        tmux("split-window", "-h", "-c", str(work), "-t", "0")
        tmux("split-window", "-v", "-c", str(work), "-t", "0.1")
        focus, busy = "0.1", ["0.0", "0.2"]
        tmux("select-pane", "-t", focus)
        pump(0.5)
        tmux("send-keys", "-t", focus, "echo focused pane", "Enter")
        for n, pane in enumerate(busy):
            tmux("send-keys", "-t", pane, f"python3 {SELF} --workload {3 + n}", "Enter")
        for _ in range(80):
            pump(0.25)
            if all("WORKLOAD-END" in tmux("capture-pane", "-p", "-t", p) for p in busy):
                break
        else:
            raise SystemExit("the busy panes never finished")
        tmux("send-keys", "-t", focus, "echo still here", "Enter")
        pump(1.0)
        recorded = bytes(stream)

        panes = []
        geometry = tmux("list-panes", "-t", "0", "-F",
                        "#{pane_index} #{pane_left} #{pane_top} #{pane_width} #{pane_height}")
        for row in geometry.strip().split("\n"):
            index, left, top, width, height = map(int, row.split())
            lines = tmux("capture-pane", "-p", "-N", "-t", f"0.{index}").split("\n")[:height]
            panes.append({"index": index, "left": left, "top": top, "width": width, "height": height,
                          "lines": [line.rstrip() for line in lines]})

        src, dst = work / "probe_in.json", work / "columns.json"
        src.write_text(json.dumps(sorted({t for p in panes for t in p["lines"] if t}), ensure_ascii=False),
                       encoding="utf-8")
        tmux("new-window", "-d", "-c", str(work), "-n", "probe", "sleep 60")
        tmux("resize-window", "-t", "probe", "-x", "400", "-y", "10")
        tmux("respawn-pane", "-k", "-c", str(work), "-t", "probe", f"python3 {SELF} --probe {src} {dst}")
        for _ in range(1200):
            pump(0.05)
            if dst.exists():
                break
        else:
            raise SystemExit("the column probe never finished")
        columns = json.loads(dst.read_text(encoding="utf-8"))
    finally:
        subprocess.run(["tmux", "-L", SOCKET, "kill-server"], stderr=subprocess.DEVNULL)
        try:
            client.wait(timeout=5)
        except subprocess.TimeoutExpired:
            client.kill()

    for pane in panes:
        rows = []
        for text in pane.pop("lines"):
            cells, col = {}, 0
            for ch, after in zip(text, columns.get(text, [])):
                if after > col and ch != " " and ord(ch) not in JOINERS:
                    cells[str(col)] = ch
                col = after
            rows.append({"text": text, "cells": cells})
        pane["rows"] = rows
    version = subprocess.check_output(["tmux", "-V"], text=True).strip()
    fixture = {
        "about": f"{version} client output ({COLS}x{ROWS}) while two panes print emoji, CJK, box drawing and "
                 "spinners without focus. cells: the first codepoint tmux put at each pane column, read from "
                 "cursor position reports. Regenerate with record_tmux_fixture.py.",
        "cols": COLS, "rows": ROWS, "panes": panes,
    }
    (HERE / "tmux_busy_panes.bin").write_bytes(recorded)
    (HERE / "tmux_busy_panes.json").write_text(json.dumps(fixture, ensure_ascii=False, indent=1) + "\n",
                                               encoding="utf-8")
    print(f"recorded {len(recorded)} bytes and {sum(len(p['rows']) for p in panes)} pane rows")


if __name__ == "__main__":
    if sys.argv[1:2] == ["--workload"]:
        workload(int(sys.argv[2]))
    elif sys.argv[1:2] == ["--probe"]:
        probe(sys.argv[2], sys.argv[3])
    else:
        record()
