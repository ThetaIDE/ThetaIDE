"""The terminal page running Ghostty's engine (libghostty-vt) in Qt WebEngine.

Replays a recorded tmux client stream and checks every pane cell against the column tmux put it
in, then checks the engine's key encoding, replies, focus reports and OSC 52 clipboard writes.
"""
import base64
import json
import os
import sys
import time
import unittest
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"
if sys.platform == "darwin" and "QTWEBENGINE_CHROMIUM_FLAGS" not in os.environ:
    os.environ["QTWEBENGINE_CHROMIUM_FLAGS"] = "--disable-gpu"

try:
    from PyQt6.QtCore import Qt
    from PyQt6.QtGui import QColor, QImage
    from PyQt6.QtWidgets import QApplication
    QApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts, True)
    app = QApplication.instance() or QApplication(sys.argv[:1])
    from frontend.terminal.terminal_widget import TerminalWidget
    HAS_PYQT6 = True
except ImportError:
    HAS_PYQT6 = False

FIXTURES = Path(__file__).parent / "fixtures" / "terminal"
JOINERS = {0x200D, *range(0xFE00, 0xFE10), *range(0x300, 0x370)}


def wait_until(predicate, timeout=20.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        app.processEvents()
        if predicate():
            return True
        time.sleep(0.01)
    return False


@unittest.skipIf(not HAS_PYQT6, "PyQt6 not installed in current environment")
class TestGhosttyTerminalPage(unittest.TestCase):
    def setUp(self):
        # Output-only: the page runs without a shell, so input stays in the page for the test to read.
        # conftest deletes top-level widgets after every test, so each test loads its own page.
        self.widget = TerminalWidget(output_only=True)
        self.widget.resize(900, 600)
        self.assertTrue(wait_until(lambda: self.widget._is_ready, timeout=30), "terminal page never reported ready")
        # Record what the page sends to the host (keys, replies, focus reports) instead of the PTY.
        self.js("window.__sent = []; window.bridge.send_input = (d) => window.__sent.push(d); true;")
        # The widget is never shown offscreen, so the page has no size to fit; give it a grid.
        self.js("term.resize(80, 24); true;")

    def tearDown(self):
        self.widget.close()

    def js(self, script):
        box = []
        self.widget.web_view.page().runJavaScript(script, lambda value: box.append(value))
        if not wait_until(lambda: bool(box)):
            raise AssertionError(f"no result from: {script[:80]}")
        return box[0]

    def write(self, data: bytes):
        encoded = base64.b64encode(data).decode()
        self.js(f"term.write(Uint8Array.from(atob('{encoded}'), (c) => c.charCodeAt(0))); true;")

    def sent(self) -> str:
        return "".join(json.loads(self.js("JSON.stringify(window.__sent.splice(0))")))

    def press(self, key: str, code: str, **mods) -> str:
        self.sent()
        options = json.dumps({"key": key, "code": code, "bubbles": True, "cancelable": True, **mods})
        self.js(f"term.textarea.dispatchEvent(new KeyboardEvent('keydown', {options})); true;")
        return self.sent()

    def test_tmux_panes_land_in_the_columns_tmux_chose(self):
        truth = json.loads((FIXTURES / "tmux_busy_panes.json").read_text(encoding="utf-8"))
        self.js(f"term.resize({truth['cols']}, {truth['rows']}); true;")
        self.write((FIXTURES / "tmux_busy_panes.bin").read_bytes())
        screen = json.loads(self.js(f"""JSON.stringify(Array.from({{length: {truth['rows']}}}, (_, y) => {{
            const line = term.buffer.active.getLine(term.buffer.active.viewportY + y);
            return Array.from({{length: {truth['cols']}}}, (_, x) => line?.getCell(x)?.getChars() ?? '');
        }}))"""))
        wrong = []
        for pane in truth["panes"]:
            for y, row in enumerate(pane["rows"]):
                want = {int(col): ch for col, ch in row["cells"].items()}
                got = {}
                for x in range(pane["width"]):
                    chars = screen[pane["top"] + y][pane["left"] + x]
                    if chars and chars != " ":
                        got[x] = chars[0]
                if got != want:
                    wrong.append(f"pane {pane['index']} row {y}: {row['text']!r}")
        self.assertEqual(wrong, [])

    def test_device_attribute_and_mode_replies_come_from_the_engine(self):
        self.write(b"\x1b[c\x1b[?2026$p")
        self.assertEqual(self.sent(), "\x1b[?62;22c\x1b[?2026;2$y")

    def test_legacy_keys(self):
        self.assertEqual(self.press("Backspace", "Backspace"), "\x7f")
        self.assertEqual(self.press("Escape", "Escape"), "\x1b")
        self.assertEqual(self.press("Enter", "Enter", shiftKey=True), "\r")
        self.assertEqual(self.press("b", "KeyB", ctrlKey=True), "\x02")
        self.assertEqual(self.press("Home", "Home"), "\x1b[H")

    @unittest.skipIf(sys.platform != "darwin", "macOS text-editing keys")
    def test_macos_text_editing_keys_move_by_line_and_word(self):
        self.assertEqual(self.press("ArrowLeft", "ArrowLeft", metaKey=True), "\x01")
        self.assertEqual(self.press("ArrowRight", "ArrowRight", metaKey=True), "\x05")
        self.assertEqual(self.press("Backspace", "Backspace", metaKey=True), "\x15")
        self.assertEqual(self.press("ArrowLeft", "ArrowLeft", altKey=True), "\x1bb")
        self.assertEqual(self.press("ArrowRight", "ArrowRight", altKey=True), "\x1bf")
        # Shift keeps its own encoding, for selection in editors.
        self.assertEqual(self.press("ArrowLeft", "ArrowLeft", metaKey=True, shiftKey=True), "\x1b[1;10D")

    def test_option_punctuation_reaches_terminal_programs(self):
        # The macOS US layout produces these characters with Option held.
        self.assertEqual(self.press("≥", "Period", altKey=True), "\x1b.")
        self.assertEqual(self.press("≤", "Comma", altKey=True), "\x1b,")
        self.write(b"\x1b[>1u")
        self.assertEqual(self.press("≥", "Period", altKey=True), "\x1b[46;3u")
        self.assertEqual(self.press("≤", "Comma", altKey=True), "\x1b[44;3u")

    def test_cell_height_comes_from_the_bundled_font(self):
        # JetBrains Mono's line box is 1.32em, whatever fonts the machine has installed.
        self.assertTrue(self.js("document.fonts.check(\"13px 'JetBrains Mono'\")"))
        self.assertGreaterEqual(self.js("term.renderer.charHeight"), 17)

    def test_grid_fills_the_panel(self):
        # No padding and no width held back for the overlay scrollbar: only the fraction of a cell is left over.
        self.widget.show()
        wait_until(lambda: False, timeout=0.3)
        spare = json.loads(self.js(
            "fitTerminal(); const c = document.querySelector('#terminal-container canvas');"
            "JSON.stringify([c.offsetLeft, c.offsetTop, container.clientWidth - term.cols * term.renderer.charWidth,"
            " container.clientHeight - term.rows * term.renderer.charHeight, term.renderer.charWidth, term.renderer.charHeight])"))
        left, top, spare_w, spare_h, cell_w, cell_h = spare
        # The last row rests on the bottom edge; what is left of a row goes above the grid.
        self.assertEqual(left, 0)
        self.assertAlmostEqual(top, spare_h, delta=1)
        self.assertLess(spare_w, cell_w)
        self.assertLess(spare_h, cell_h)

    def test_scrolling_back_draws_no_scrollbar(self):
        self.widget.show()
        self.js("term.resize(20, 6); true;")
        self.write(b"\r\n" * 40)
        self.js("term.scrollLines(-10); true;")
        wait_until(lambda: False, timeout=0.5)
        url = self.js("document.querySelector('#terminal-container canvas').toDataURL('image/png')")
        image = QImage.fromData(base64.b64decode(url.split(",", 1)[1]))
        background = image.pixel(image.width() // 2, image.height() // 2)
        edge = {image.pixel(x, y) for x in range(image.width() - 16, image.width()) for y in range(image.height())}
        self.assertEqual(edge, {background})

    def test_powerline_caps_fill_the_cell_height(self):
        # A status-line cap drawn from the font stops short of a 1.32em row; drawn from geometry it meets both edges.
        self.widget.show()
        self.js("term.resize(10, 2); true;")
        self.write("\x1b[?25l\x1b[38;2;255;0;0m\x1b[0m".encode())
        wait_until(lambda: False, timeout=0.5)
        url = self.js("document.querySelector('#terminal-container canvas').toDataURL('image/png')")
        image = QImage.fromData(base64.b64decode(url.split(",", 1)[1]))
        width, height, scale = json.loads(
            self.js("JSON.stringify([term.renderer.charWidth, term.renderer.charHeight, window.devicePixelRatio])"))
        bottom = int(height * scale) - 1
        # The half ellipse's flat side spans the cell top to bottom; the triangle's tip reaches the far edge.
        for x, y in [(0, 0), (0, bottom), (int(2 * width * scale) - 1, int(height * scale / 2))]:
            self.assertGreater(QColor(image.pixel(x, y)).red(), 200, f"cap pixel ({x}, {y}) is not filled")

    def test_application_cursor_mode_reaches_home_and_end(self):
        self.write(b"\x1b[?1h")
        self.assertEqual(self.press("Home", "Home"), "\x1bOH")
        self.assertEqual(self.press("End", "End"), "\x1bOF")

    def test_kitty_keyboard_protocol_once_a_program_enables_it(self):
        self.write(b"\x1b[>1u")
        self.assertEqual(self.press("Escape", "Escape"), "\x1b[27u")
        self.assertEqual(self.press("Enter", "Enter", shiftKey=True), "\x1b[13;2u")
        self.assertEqual(self.press("b", "KeyB", ctrlKey=True), "\x1b[98;5u")
        self.assertEqual(self.press("Backspace", "Backspace"), "\x7f")
        self.write(b"\x1b[<u")
        self.assertEqual(self.press("Escape", "Escape"), "\x1b")

    def test_focus_reports_only_when_requested(self):
        self.js("reportedFocus = null; reportFocus(false); true;")
        self.assertEqual(self.sent(), "")
        self.write(b"\x1b[?1004h")
        self.js("reportedFocus = null; reportFocus(true); reportFocus(false); true;")
        self.assertEqual(self.sent(), "\x1b[I\x1b[O")

    def test_hiding_the_panel_reports_focus_lost(self):
        self.write(b"\x1b[?1004h")
        self.js("term.textarea.focus(); reportedFocus = true; true;")
        self.widget.blur_terminal()
        self.assertTrue(wait_until(lambda: "\x1b[O" in self.sent()))

    def test_osc52_clipboard_write_reaches_the_system_clipboard(self):
        QApplication.clipboard().setText("")
        payload = base64.b64encode(b"copied from tmux").decode().encode()
        self.write(b"\x1b]52;c;" + payload + b"\x07")
        self.assertTrue(wait_until(lambda: QApplication.clipboard().text() == "copied from tmux", timeout=5))

    # Mouse: tmux with `mouse on` asks for button-motion reports in SGR form (1002 + 1006).

    def mouse(self, kind: str, col: int, row: int, *, on: str = "term.element", buttons: int = 0,
              outside: bool = False):
        """Dispatch a DOM mouse event at a cell (1-based), or far outside the terminal."""
        self.js(f"""(() => {{
            const rect = term.renderer.getCanvas().getBoundingClientRect();
            const x = {'-500' if outside else f'rect.left + ({col} - 0.5) * term.renderer.charWidth'};
            const y = {'-500' if outside else f'rect.top + ({row} - 0.5) * term.renderer.charHeight'};
            {on}.dispatchEvent(new MouseEvent('{kind}', {{clientX: x, clientY: y, button: 0, buttons: {buttons},
                                                          bubbles: true, cancelable: true}}));
            return true;
        }})()""")

    def track_mouse(self):
        self.write(b"\x1b[?1002h\x1b[?1006h")
        self.sent()

    def test_drag_released_outside_the_terminal_ends_the_drag(self):
        # Dragging a tmux pane border off the terminal and letting go there used to leave the
        # button "held": every later move kept resizing the pane until Escape.
        self.track_mouse()
        self.mouse("mousedown", 10, 5, buttons=1)
        self.mouse("mousemove", 12, 5, on="document", buttons=1, outside=True)
        self.mouse("mouseup", 12, 5, on="document.body", outside=True)
        self.assertEqual(self.sent(), "\x1b[<0;10;5M\x1b[<32;1;1M\x1b[<0;1;1m")
        self.mouse("mousemove", 20, 8, buttons=0)
        self.assertEqual(self.sent(), "")

    def test_a_missed_release_is_recovered_from_the_button_state(self):
        self.track_mouse()
        self.mouse("mousedown", 10, 5, buttons=1)
        self.sent()
        # The release never arrived, but the next move says no button is down.
        self.mouse("mousemove", 14, 6, on="document", buttons=0)
        self.assertEqual(self.sent(), "\x1b[<0;14;6m")
        self.mouse("mousemove", 16, 6, buttons=0)
        self.assertEqual(self.sent(), "")

    def test_losing_window_focus_mid_drag_releases_the_button(self):
        self.track_mouse()
        self.mouse("mousedown", 10, 5, buttons=1)
        self.mouse("mousemove", 11, 5, on="document", buttons=1)
        self.sent()
        self.js("window.dispatchEvent(new Event('blur')); true;")
        self.assertEqual(self.sent(), "\x1b[<0;11;5m")

    def test_trackpad_scrolling_reports_whole_lines(self):
        self.track_mouse()
        height = self.js("term.renderer.charHeight")
        wheel = ("term.element.dispatchEvent(new WheelEvent('wheel', {{deltaY: {dy}, deltaMode: 0, "
                 "clientX: 20, clientY: 20, bubbles: true, cancelable: true}})); true;")
        for _ in range(30):  # a small trackpad swipe: many 4px events
            self.js(wheel.format(dy=4))
        reports = self.sent().count("\x1b[<65;")
        self.assertEqual(reports, int(30 * 4 // height))
        self.js(wheel.format(dy=300))  # one big mouse-wheel step: one report, as xterm.js sends
        self.assertEqual(self.sent().count("\x1b[<65;"), 1)


if __name__ == "__main__":
    unittest.main()
