"""Discussion figures as vector PDFs for LaTeX documents.

``FigureExporter.export(figures)`` brings the overlay export of each figure ``.yaml`` up to date
(see ``latex.export_path``). A figure whose export key (``view.figure_key`` with live values
baked in, plus the export size) is unchanged is skipped. Otherwise the plot component builds its
spec in a worker thread, a hidden QtWebEngine page draws it with the pinned Vega builds
(``export.html``) and Chromium prints it to a PDF the size of the drawing. Figures are exported
one at a time; ``finished`` reports each failure as ``(figure, message)``.
"""

from __future__ import annotations

import copy
import json
import os
import threading
from pathlib import Path

from PyQt6.QtCore import QMarginsF, QObject, QSizeF, Qt, QTimer, QUrl, pyqtSignal

from ..local_backend import LocalBackend
from . import latex

HTML_PATH = Path(__file__).with_name("export.html")
EXPORT_WIDTH, EXPORT_HEIGHT = 480, 270  # CSS pixels of a single view's plot area; axes and legends add to it
EXPORT_VERSION = 2
POINTS_PER_PIXEL = 0.75
EXPORT_TIMEOUT_MS = 60_000
LABEL_PX = 6  # rough width of one character of a Vega label, for print layout estimates
LEGEND_ENTRY_PX = 30  # symbol and spacing around one legend entry
LABEL_LIMIT_PX = 160  # Vega's default legend label limit


def export_spec(spec: dict) -> dict:
    """A figure spec laid out for print.

    A card fits a figure to its size and the app clips what does not fit. A page has no card:
    ``"container"`` sizes become a fixed plot area and the drawing grows around it (autosize
    ``pad``), so long axis titles and legends are never cut. Legends above or below the plot wrap
    into columns that fit its width, and category labels on an x axis that would overlap at that
    width are slanted.
    """
    spec = copy.deepcopy(spec)
    if spec.get("width") == "container" or spec.get("height") == "container":
        if spec.get("width") == "container":
            spec["width"] = EXPORT_WIDTH
        if spec.get("height") == "container":
            spec["height"] = EXPORT_HEIGHT
        spec["autosize"] = {"type": "pad"}
    width = spec["width"] if isinstance(spec.get("width"), (int, float)) else EXPORT_WIDTH
    data = (spec.get("data") or {}).get("values") or []
    _fit_for_print(spec, data, width)
    return spec


def _labels(channel: dict, data: list) -> list[str]:
    domain = (channel.get("scale") or {}).get("domain")
    if isinstance(domain, list):
        return [str(value) for value in domain]
    field = channel.get("field")
    return [str(value) for value in dict.fromkeys(row.get(field) for row in data if isinstance(row, dict))
            if value is not None] if isinstance(field, str) else []


def _fit_for_print(node, data: list, width: float):
    if isinstance(node, list):
        for item in node:
            _fit_for_print(item, data, width)
        return
    if not isinstance(node, dict):
        return
    encoding = node.get("encoding")
    if isinstance(encoding, dict):
        for name, channel in encoding.items():
            if not isinstance(channel, dict):
                continue
            legend = channel.get("legend")
            if isinstance(legend, dict) and legend.get("orient") in ("top", "bottom") and "columns" not in legend:
                labels = _labels(channel, data)
                if labels:
                    entry = min(LABEL_LIMIT_PX, LABEL_PX * max(map(len, labels))) + LEGEND_ENTRY_PX
                    legend["columns"] = max(1, min(len(labels), int(width // entry)))
            axis = channel.get("axis")
            if (name == "x" and channel.get("type") in ("nominal", "ordinal") and isinstance(axis, dict)
                    and axis.get("labelAngle") == 0):
                labels = _labels(channel, data)
                if sum(LABEL_PX * len(label) + 8 for label in labels) > width:
                    axis["labelAngle"] = -30
    for value in node.values():
        _fit_for_print(value, data, width)


def export_key(paths, doc) -> str:
    from .view import figure_key
    return json.dumps([EXPORT_VERSION, EXPORT_WIDTH, EXPORT_HEIGHT, *figure_key(paths, doc, live=True)],
                      default=str)


class FigureExporter(QObject):
    """Exports figures to the build overlay, one at a time."""

    progress = pyqtSignal(int, int)  # figures done, figures to export
    finished = pyqtSignal(list)  # [(figure path, error message)]
    _spec_ready = pyqtSignal(int, object, str)

    def __init__(self, paths, parent=None, *, build=None):
        super().__init__(parent)
        self.paths = paths
        self._reader = LocalBackend(self, workspace=paths)
        self._build = build or self._build_spec
        self.page = None
        self._page_loaded = False
        self._generation = 0
        self._serial = 0  # one per drawn figure: the page's title must change for every report
        self._jobs: list = []
        self._job = None
        self._total = 0
        self._errors: list = []
        self._pending_spec = None
        self._printing = None
        self.busy = False
        self._spec_ready.connect(self._draw, Qt.ConnectionType.QueuedConnection)
        self._watchdog = QTimer(self)
        self._watchdog.setSingleShot(True)
        self._watchdog.setInterval(EXPORT_TIMEOUT_MS)
        self._watchdog.timeout.connect(lambda: self._fail("Timed out drawing the figure."))

    # ── Requests ─────────────────────────────────────────────────────────────

    def stale(self, figures) -> tuple[list, list]:
        """``(jobs, errors)``: the figures whose export is missing or out of date, and unreadable ones."""
        from .model import FigureDoc
        jobs, errors = [], []
        for figure in figures:
            figure = Path(figure)
            try:
                doc = FigureDoc.load(figure, paths=self.paths)
                key = export_key(self.paths, doc)
            except (ValueError, OSError) as exc:
                errors.append((figure, str(exc)))
                continue
            target, key_file = latex.export_path(self.paths, figure), latex.export_key_path(self.paths, figure)
            try:
                if target.is_file() and key_file.read_text(encoding="utf-8") == key:
                    continue
            except OSError:
                pass
            jobs.append((figure, doc, key))
        return jobs, errors

    def export(self, figures):
        """Bring each figure's export up to date; ``finished`` follows, also when nothing was stale."""
        self.cancel()
        self._generation += 1
        self.busy = True
        generation = self._generation
        figures = tuple(figures)

        def checked(data, error):
            jobs, errors = data if not error else ([], [(figure, error) for figure in figures])
            for figure, _message in errors:
                self._discard(figure)
            self._jobs, self._errors, self._total = jobs, errors, len(jobs)
            if jobs:
                self.progress.emit(0, self._total)
            self._next(generation)

        self._reader.prepare_view(lambda: self.stale(figures), checked,
                                  current=lambda: generation == self._generation)

    def cancel(self):
        self._generation += 1
        self._jobs, self._job = [], None
        self._watchdog.stop()
        self.busy = False

    # ── One figure at a time ─────────────────────────────────────────────────

    def _next(self, generation):
        if generation != self._generation:
            return
        if not self._jobs:
            self._job = None
            self.busy = False
            self.finished.emit(list(self._errors))
            return
        self._job = self._jobs.pop(0)
        self._serial += 1
        figure, doc, _key = self._job
        self._watchdog.start()
        args = (self._generation, doc.plotter, doc.experiment, doc.values(), doc.live_params())
        threading.Thread(target=self._run, args=args, name="figure-export", daemon=True).start()

    def _run(self, generation, plotter, experiment, values, live):
        try:
            result = (generation, self._build(plotter, experiment, values, live), "")
        except Exception as exc:  # the component's own errors are reported against the figure
            result = (generation, None, str(exc) or type(exc).__name__)
        try:
            self._spec_ready.emit(*result)
        except RuntimeError:
            pass

    def _build_spec(self, plotter, experiment, values, live):
        from src.app.core.plotting.figures import build_figure_spec
        from .model import resolve_plotter
        package, capability = resolve_plotter(plotter, paths=self.paths)
        return build_figure_spec(package, capability, experiment, values, live, paths=self.paths)

    def _draw(self, generation, spec, error):
        if generation != self._generation or self._job is None:
            return
        if error:
            self._fail(error)
            return
        self._pending_spec = export_spec(spec)
        if self.page is None:
            self._create_page()
        elif self._page_loaded:
            self._run_script()

    def _create_page(self):
        from PyQt6.QtWebEngineCore import QWebEnginePage, QWebEngineSettings
        self.page = QWebEnginePage(self)
        settings = self.page.settings()
        settings.setAttribute(QWebEngineSettings.WebAttribute.LocalContentCanAccessFileUrls, True)
        settings.setAttribute(QWebEngineSettings.WebAttribute.LocalContentCanAccessRemoteUrls, False)
        self.page.loadFinished.connect(self._loaded)
        self.page.titleChanged.connect(self._title_changed)
        self.page.pdfPrintingFinished.connect(self._printed)
        self.page.load(QUrl.fromLocalFile(str(HTML_PATH)))

    def _loaded(self, ok):
        if not ok:
            self._fail("The figure export page did not load.")
            return
        self._page_loaded = True
        if self._job is not None:
            self._run_script()

    def _token(self) -> str:
        # Unique per figure: Qt emits titleChanged only when the title differs, so two figures of
        # the same size in one export would otherwise report an identical "done" title.
        return f"{self._generation}.{self._serial}"

    def _run_script(self):
        self.page.runJavaScript(
            f"exportFigure({json.dumps(self._token())}, {json.dumps(self._pending_spec, allow_nan=False)})")

    def _title_changed(self, title):
        if self._job is None:
            return
        kind, _, rest = title.partition(":")
        token, _, payload = rest.partition(":")
        if token != self._token():
            return
        if kind == "error":
            self._fail(payload or "Vega could not draw the figure.")
        elif kind == "done":
            from PyQt6.QtGui import QPageLayout, QPageSize
            try:
                width, height = (float(value) for value in payload.split("x"))
            except ValueError:
                self._fail("The drawn figure has no size.")
                return
            size = QSizeF(width * POINTS_PER_PIXEL, height * POINTS_PER_PIXEL)
            layout = QPageLayout(QPageSize(size, QPageSize.Unit.Point, "figure",
                                           QPageSize.SizeMatchPolicy.ExactMatch),
                                 QPageLayout.Orientation.Portrait, QMarginsF(0, 0, 0, 0))
            target = latex.export_path(self.paths, self._job[0])
            target.parent.mkdir(parents=True, exist_ok=True)
            self._printing = target.with_name(f".{target.name}.tmp")
            self.page.printToPdf(str(self._printing), layout)

    def _printed(self, file_path, success):
        if self._job is None or Path(file_path) != self._printing:
            return
        figure, _doc, key = self._job
        if not success:
            self._fail("Printing the figure to PDF failed.")
            return
        target = latex.export_path(self.paths, figure)
        if target.is_symlink():  # never write through a link to the user's own file
            target.unlink()
        os.replace(file_path, target)
        latex.export_key_path(self.paths, figure).write_text(key, encoding="utf-8")
        self._complete()

    def _fail(self, message):
        if self._job is None:
            return
        figure = self._job[0]
        self._discard(figure)
        self._errors.append((figure, message))
        self._complete()

    def _complete(self):
        self._watchdog.stop()
        self._job = None
        self.progress.emit(self._total - len(self._jobs), self._total)
        generation = self._generation
        QTimer.singleShot(0, lambda: self._next(generation))

    def _discard(self, figure):
        """An export that failed is removed, so LaTeX cannot silently use an outdated figure."""
        for path in (latex.export_path(self.paths, figure), latex.export_key_path(self.paths, figure)):
            if path.is_file() and not path.is_symlink():
                path.unlink()
