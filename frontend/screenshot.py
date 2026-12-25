"""`theta screenshot`: save a picture of one panel without opening the app.

The window is the real one, showing the current workspace, with three differences that keep a picture from
changing anything: its settings, history and cluster records are temporary copies, it never starts the job runner (which would
sync and submit cluster work), and nothing appears on screen. A script that needs a state the command cannot
reach uses ``preview()`` and ``settle()`` directly.
"""
from __future__ import annotations

import argparse
import contextlib
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path


def _application():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PyQt6.QtCore import Qt
    from PyQt6.QtGui import QFont
    from PyQt6.QtWidgets import QApplication

    if (app := QApplication.instance()) is not None:
        return app
    QApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts, True)
    app = QApplication(["ThetaIDE"])
    app.setStyle("Fusion")
    app.setFont(QFont(".AppleSystemUIFont" if sys.platform == "darwin" else "Segoe UI", 10))
    app.setCursorFlashTime(0)  # a blinking cursor never settles
    return app


def settle(widget, quiet=0.6, timeout=20.0) -> bool:
    """Run the event loop until ``widget`` has loaded its data and looked the same for ``quiet`` seconds.

    Returns False if that never happened.
    """
    from PyQt6.QtCore import QEventLoop, QThreadPool

    from .telemetry_store import TelemetryStore
    app = _application()
    started = changed = time.monotonic()
    last = None
    while time.monotonic() - started < timeout:
        app.processEvents(QEventLoop.ProcessEventsFlag.AllEvents, 50)
        time.sleep(0.05)
        image = widget.grab().toImage()
        loading = any(pool.activeThreadCount() for pool in (QThreadPool.globalInstance(), *widget.findChildren(QThreadPool)))
        loading = loading or any(store.loading for store in widget.findChildren(TelemetryStore))
        if image != last or loading:
            last, changed = image, time.monotonic()
        elif time.monotonic() - changed >= quiet:
            return True
    return False


@contextlib.contextmanager
def preview(size=(1480, 940), theme=None, zoom=None):
    """The main window on the current workspace, hidden, isolated and closed afterwards."""
    from src.app.user_settings import user_config_dir
    from src.app.workspace import WorkspacePaths
    paths = WorkspacePaths.for_process()
    app = _application()
    from .app import Window
    from .job_manager import JobManager

    class NoRunner(JobManager):
        def _ensure_runner(self):
            self.readiness_error = "Jobs are off in a screenshot"

    class PreviewWindow(Window):
        job_manager_class = NoRunner

    before = dict(os.environ)
    with tempfile.TemporaryDirectory(prefix="theta-screenshot-", ignore_cleanup_errors=True) as temporary:
        config = Path(temporary) / "config"
        if user_config_dir().is_dir():
            shutil.copytree(user_config_dir(), config / "thetaide")
        (config / "thetaide").mkdir(parents=True, exist_ok=True)
        # Past runs and cluster records decide what the panels show; job files belong to the running app.
        state = Path(temporary) / "state"
        for name in ("history", "clusters"):
            source = paths.state(name)
            if source.is_dir():
                shutil.copytree(source, state / source.relative_to(paths.data_dir), symlinks=True,
                                ignore=lambda folder, _: ["jobs"] if Path(folder) == paths.history else [])
        os.environ["XDG_CONFIG_HOME"] = str(config)
        try:
            window = PreviewWindow(state, workspace=paths.root)
            try:
                window.settings_manager.set("appearance", "ascii_animation", False)
                if theme is not None:
                    themes = {name.casefold(): value for name, value in window.theme_manager.themes().items()}
                    if theme.casefold() not in themes:
                        raise ValueError(f"No theme {theme!r}. Themes: {', '.join(window.theme_manager.themes())}")
                    window.select_theme(themes[theme.casefold()])
                if zoom is not None:
                    window.set_zoom(zoom)
                window.resize(*size)
                window.show()
                app.processEvents()
                yield window
            finally:
                window.close()
                app.processEvents()
        finally:
            os.environ.clear()
            os.environ.update(before)


def open_panel(window, panel, item=None):
    """Show ``panel``, with a recipe open in ``config`` or a run open in ``results``."""
    from src.app.workspace import EXPERIMENT_GROUP
    if panel == "settings":
        window.show_settings(item)
        return
    if panel not in window.tabs.tabs:
        raise ValueError(f"No panel {panel!r}. Panels: {', '.join([*window.tabs.tabs, 'settings'])}")
    window.tabs.setCurrentWidget(window.tabs.tabs[panel]["widget"])
    if item is None:
        return
    if panel == "config":
        relative = f"{EXPERIMENT_GROUP}/{item}.yaml"
        window.on_config_file_selected(window.workspace_paths.config_resolver().resolve(relative, required=True).file, relative)
    elif panel == "results":
        group, _, run = item.partition("/")
        if not run or not (window.workspace_paths.results / "logs" / group / run).is_dir():
            raise ValueError(f"No run {item!r}. `theta runs list` prints each GROUP/RUN.")
        window.results_view.open_run(group, run)
    else:
        raise ValueError(f"--open works with config, results and settings, not {panel}")


def show_tab(window, title):
    """Select the visible tab called ``title``."""
    from PyQt6.QtWidgets import QTabBar
    titles = []
    for bar in window.findChildren(QTabBar):
        if bar.isVisible():
            for index in range(bar.count()):
                titles.append(bar.tabText(index))
                if titles[-1].replace("&", "").casefold() == title.casefold():
                    bar.setCurrentIndex(index)
                    return
    raise ValueError(f"No tab {title!r} is showing. Tabs: {', '.join(filter(None, titles)) or 'none'}")


def main(argv=None):
    def size(text):
        width, height = map(int, text.lower().split("x"))
        return width, height

    parser = argparse.ArgumentParser(
        prog="theta screenshot", description="Save a picture of a panel without opening the app. Your settings, "
        "session and jobs are left alone. For a state these options cannot reach, use preview() and settle() "
        "from frontend.screenshot in a script run with `theta python`.")
    parser.add_argument("panel", help="Panel ID, such as config, results, monitor, components or settings")
    parser.add_argument("--open", dest="item", metavar="ITEM", help="A recipe for config, GROUP/RUN for results, or a settings page")
    parser.add_argument("--tab", action="append", default=[], help="Then select the tab with this title; repeat for nested tabs")
    parser.add_argument("--size", type=size, default=(1480, 940), metavar="WIDTHxHEIGHT", help="Window size (default: 1480x940)")
    parser.add_argument("--theme", help="Theme name (default: yours)")
    parser.add_argument("--zoom", type=float, help="Zoom factor (default: yours)")
    parser.add_argument("-o", "--output", type=Path, help="PNG to write (default: PANEL.png)")
    args = parser.parse_args(argv)
    output = (args.output or Path(f"{args.panel}.png")).expanduser().resolve()
    try:
        with preview(args.size, args.theme, args.zoom) as window:
            open_panel(window, args.panel, args.item)
            settled = settle(window)
            for title in args.tab:
                show_tab(window, title)
                settled = settle(window)
            if not window.grab().save(str(output)):
                raise OSError(f"Could not write {output}")
    except (OSError, ValueError, KeyError) as exc:
        print(f"theta screenshot: {exc.args[0] if isinstance(exc, KeyError) else exc}", file=sys.stderr)
        return 1
    print(output)
    if not settled:
        print("theta screenshot: the panel was still changing after 20 s", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
