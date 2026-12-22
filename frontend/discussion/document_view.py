"""A LaTeX document in the Discussion tab with an editor and a compiled PDF preview.

``DocumentPage`` shows one ``.tex`` file. The **Source** box edits it (autosaved like discussion
text); the **Preview** box shows the last compiled PDF with zoom tools and **Recompile**.
Build diagnostics open from the preview toolbar.
Nothing compiles until Recompile, ⌘S or ⌘↵ asks for it.

``LatexBuild`` runs a compile: it refreshes the build overlay, exports the figures the document
names (``FigureExporter``), then runs latexmk (or the engine) in a QProcess and parses the log.
"""

from __future__ import annotations

import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

from PyQt6.QtCore import QBuffer, QByteArray, QIODevice, QObject, QProcess, QProcessEnvironment, QRect, QSize, Qt, \
    QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QKeySequence, QPainter, QShortcut, QSyntaxHighlighter, QTextCharFormat, \
    QTextCursor, QTextFormat
from PyQt6.QtWidgets import (QDialog, QFileDialog, QLabel, QListWidget, QListWidgetItem, QMenu, QPlainTextEdit, QSplitter,
                             QStackedLayout, QTabWidget, QTextEdit, QVBoxLayout, QWidget)

from ..config_panel.controls import ConfigBox, _make_subtle_tool_button, _parameter_header
from ..local_backend import LocalBackend
from ..theme import theme_color
from ..widgets import label
from . import latex
from .params import RenamableTitle

SAVE_DELAY_MS = 500
ZOOM_STEP = 1.2
SHORTCUT_HINT = "⌘S or ⌘↵" if sys.platform == "darwin" else "Ctrl+S or Ctrl+Enter"


# ── Source editor ────────────────────────────────────────────────────────────


class LatexHighlighter(QSyntaxHighlighter):
    """Commands, environment names, math and comments, in the theme's code colors."""

    RULES = (
        (re.compile(r"\\(?:begin|end)\{[^}]*\}"), "accent"),
        (re.compile(r"\\[A-Za-z@]+\*?|\\."), "secondary"),
        (re.compile(r"\$\$?[^$]*\$\$?"), "number"),
        (re.compile(r"\{|\}|\[|\]"), "muted"),
    )
    COMMENT = re.compile(r"(?<!\\)%.*$")

    def highlightBlock(self, text):
        for pattern, role in self.RULES:
            fmt = QTextCharFormat()
            fmt.setForeground(QColor(theme_color(role)))
            for match in pattern.finditer(text):
                self.setFormat(match.start(), match.end() - match.start(), fmt)
        comment = self.COMMENT.search(text)
        if comment:
            fmt = QTextCharFormat()
            fmt.setForeground(QColor(theme_color("comment")))
            fmt.setFontItalic(True)
            self.setFormat(comment.start(), len(text) - comment.start(), fmt)


class _Gutter(QWidget):
    def __init__(self, editor):
        super().__init__(editor)
        self.editor = editor

    def sizeHint(self):
        return QSize(self.editor.gutter_width(), 0)

    def paintEvent(self, event):
        self.editor.paint_gutter(event)


class SourceEditor(QPlainTextEdit):
    """A plain-text LaTeX editor with line numbers and the build's problem lines marked."""

    compile_requested = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAccessibleName("LaTeX source")
        self.setLineWrapMode(QPlainTextEdit.LineWrapMode.WidgetWidth)
        self.setTabStopDistance(self.fontMetrics().horizontalAdvance(" ") * 4)
        self.highlighter = LatexHighlighter(self.document())
        self.gutter = _Gutter(self)
        self.problems: dict[int, str] = {}  # line -> "error" or "warning"
        self.blockCountChanged.connect(self._update_gutter_width)
        self.updateRequest.connect(self._update_gutter)
        self.cursorPositionChanged.connect(self._highlight)
        self._update_gutter_width()
        for keys in ("Ctrl+Return", "Ctrl+Enter"):
            shortcut = QShortcut(QKeySequence(keys), self)
            shortcut.setContext(Qt.ShortcutContext.WidgetShortcut)
            shortcut.activated.connect(self.compile_requested)
            if keys == "Ctrl+Return":  # the keypad key is the same shortcut to a reader
                shortcut.setObjectName("compile_document")
                shortcut.setWhatsThis("Compile")

    # Line numbers.

    def gutter_width(self) -> int:
        digits = max(3, len(str(max(1, self.blockCount()))))
        return 14 + self.fontMetrics().horizontalAdvance("9") * digits

    def _update_gutter_width(self, *_):
        self.setViewportMargins(self.gutter_width(), 0, 0, 0)

    def _update_gutter(self, rect, dy):
        if dy:
            self.gutter.scroll(0, dy)
        else:
            self.gutter.update(0, rect.y(), self.gutter.width(), rect.height())

    def resizeEvent(self, event):
        super().resizeEvent(event)
        contents = self.contentsRect()
        self.gutter.setGeometry(QRect(contents.left(), contents.top(), self.gutter_width(), contents.height()))

    def paint_gutter(self, event):
        painter = QPainter(self.gutter)
        painter.fillRect(event.rect(), QColor(theme_color("base")))
        block = self.firstVisibleBlock()
        top = round(self.blockBoundingGeometry(block).translated(self.contentOffset()).top())
        current = self.textCursor().blockNumber()
        while block.isValid() and top <= event.rect().bottom():
            bottom = top + round(self.blockBoundingRect(block).height())
            if block.isVisible() and bottom >= event.rect().top():
                number = block.blockNumber() + 1
                level = self.problems.get(number)
                role = {"error": "focus", "warning": "accent"}.get(level,
                                                                     "text" if number - 1 == current else "disabled")
                painter.setPen(QColor(theme_color(role)))
                painter.drawText(0, top, self.gutter.width() - 8, self.fontMetrics().height(),
                                 int(Qt.AlignmentFlag.AlignRight), str(number))
            block = block.next()
            top = bottom
        painter.end()

    # Problems and navigation.

    def mark_problems(self, entries, document: Path):
        self.problems = {}
        for entry in entries:
            if entry.line and entry.file == document and self.problems.get(entry.line) != "error":
                self.problems[entry.line] = entry.level
        self._highlight()
        self.gutter.update()

    def _highlight(self):
        selections = []
        for line, level in self.problems.items():
            block = self.document().findBlockByNumber(line - 1)
            if not block.isValid():
                continue
            selection = QTextEdit.ExtraSelection()
            color = QColor(theme_color("focus" if level == "error" else "accent"))
            color.setAlpha(46)
            selection.format.setBackground(color)
            selection.format.setProperty(QTextFormat.Property.FullWidthSelection, True)
            selection.cursor = QTextCursor(block)
            selections.append(selection)
        self.setExtraSelections(selections)
        self.gutter.update()

    def go_to_line(self, line: int):
        block = self.document().findBlockByNumber(max(0, line - 1))
        if block.isValid():
            cursor = QTextCursor(block)
            self.setTextCursor(cursor)
            self.centerCursor()
            self.setFocus()

    def insert_text(self, text: str):
        self.textCursor().insertText(text)
        self.setFocus()


# ── PDF preview ──────────────────────────────────────────────────────────────


class PdfPreview(QWidget):
    """The compiled PDF (QtPdf), or a message. Reloading keeps the zoom and scroll position."""

    def __init__(self, parent=None):
        super().__init__(parent)
        from PyQt6.QtPdf import QPdfDocument
        from PyQt6.QtPdfWidgets import QPdfView
        self.setMinimumHeight(160)
        self._stack = QStackedLayout(self)
        self.message_label = QLabel("")
        self.message_label.setObjectName("muted")
        self.message_label.setWordWrap(True)
        self.message_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._stack.addWidget(self.message_label)
        self.document = QPdfDocument(self)
        self.view = QPdfView(self)
        self.view.setAccessibleName("PDF preview")
        self.view.setDocument(self.document)
        self.view.setPageMode(QPdfView.PageMode.MultiPage)
        self.view.setZoomMode(QPdfView.ZoomMode.FitToWidth)
        self.view.setPageSpacing(12)
        self._stack.addWidget(self.view)
        self._buffer = None
        self._restore = None
        self.path = None
        self.document.statusChanged.connect(self._status_changed)
        self.apply_theme()

    def show_message(self, text: str):
        self.message_label.setText(text)
        self._stack.setCurrentWidget(self.message_label)

    def show_pdf(self, path: Path):
        """Load a PDF from memory, so the next compile can rewrite the file."""
        from PyQt6.QtPdf import QPdfDocument
        keep = self.path is not None and self._stack.currentWidget() is self.view
        self._restore = (self.view.verticalScrollBar().value(), self.view.horizontalScrollBar().value()) \
            if keep else None
        try:
            data = Path(path).read_bytes()
        except OSError as exc:
            self.show_message(str(exc))
            return
        buffer = QBuffer(self)
        buffer.setData(QByteArray(data))
        buffer.open(QIODevice.OpenModeFlag.ReadOnly)
        self.document.load(buffer)
        if self._buffer is not None:
            self._buffer.deleteLater()
        self._buffer = buffer
        self.path = Path(path)
        if self.document.status() == QPdfDocument.Status.Error:
            self.show_message(f"Cannot display {Path(path).name}.")
            return
        self._stack.setCurrentWidget(self.view)
        self._status_changed(self.document.status())

    def _status_changed(self, status):
        from PyQt6.QtPdf import QPdfDocument
        if status == QPdfDocument.Status.Ready and self._restore is not None:
            vertical, horizontal = self._restore
            self._restore = None
            QTimer.singleShot(0, lambda: (self.view.verticalScrollBar().setValue(vertical),
                                          self.view.horizontalScrollBar().setValue(horizontal)))

    def clear(self):
        self.document.close()
        self.path = None
        self.show_message("")

    def has_pdf(self) -> bool:
        return self.path is not None and self._stack.currentWidget() is self.view

    def page_count(self) -> int:
        return self.document.pageCount()

    # Zoom.

    def zoom(self, factor: float):
        from PyQt6.QtPdfWidgets import QPdfView
        current = self.view.zoomFactor()
        if self.view.zoomMode() != QPdfView.ZoomMode.Custom:
            # Fit-to-width zoom is computed by the view; start from what is drawn.
            page = self.document.pagePointSize(0)
            if page.width() > 0:
                current = (self.view.viewport().width() - 2 * 6) / (page.width() * self.logicalDpiX() / 72)
        self.view.setZoomMode(QPdfView.ZoomMode.Custom)
        self.view.setZoomFactor(max(0.1, min(8.0, current * factor)))

    def fit_width(self):
        from PyQt6.QtPdfWidgets import QPdfView
        self.view.setZoomMode(QPdfView.ZoomMode.FitToWidth)

    def apply_theme(self):
        self.view.setStyleSheet(f"QPdfView {{ background: {theme_color('base')}; border: 0; }}")


# ── Builds ───────────────────────────────────────────────────────────────────


@dataclass
class BuildResult:
    """A finished compile: ``pdf`` is the fresh output, or None when the build made none."""

    document: Path
    pdf: Path | None
    entries: list = field(default_factory=list)
    log: str = ""
    engine: str = ""
    exit_code: int | None = None

    @property
    def errors(self) -> int:
        return sum(entry.level == "error" for entry in self.entries)

    @property
    def warnings(self) -> int:
        return sum(entry.level == "warning" for entry in self.entries)


def _reference_line(source: str, reference: str) -> int | None:
    pattern = re.compile(r"\\includegraphics[^{}]*\{\s*" + re.escape(reference) + r"(?:\.pdf)?\s*\}")
    for number, line in enumerate(source.splitlines(), 1):
        if pattern.search(latex.strip_comments(line)):
            return number
    return None


class LatexBuild(QObject):
    """One compile at a time: overlay, figure exports, then the TeX commands."""

    status = pyqtSignal(str)
    finished = pyqtSignal(object)  # BuildResult

    def __init__(self, paths, parent=None, *, exporter=None, worker=None):
        super().__init__(parent)
        self.paths = paths
        self.worker = worker if worker is not None else LocalBackend(self, workspace=paths)
        if exporter is None:
            from .figure_export import FigureExporter
            exporter = FigureExporter(paths, self)
        self.exporter = exporter
        self.exporter.progress.connect(self._export_progress)
        self.exporter.finished.connect(self._exported)
        self.process = None
        self._state = None  # the build in progress

    @property
    def running(self) -> bool:
        return self._state is not None

    def start(self, document: Path, source: str):
        self.cancel()
        document = Path(document)
        state = self._state = {"document": document, "source": source, "entries": [], "log": [], "commands": []}
        self.status.emit("Preparing report…")

        def prepare():
            plan = latex.build_plan(self.paths, document, source)
            latex.prepare_overlay(self.paths)
            figures = latex.figure_references(self.paths, document)
            pdf = latex.output_pdf(self.paths, document)
            return plan, figures, pdf, pdf.stat().st_mtime_ns if pdf.is_file() else None

        def prepared(data, error):
            if error:
                self._finish(entries=[latex.LogEntry("error", error)])
                return
            plan, figures, pdf, before = data
            state.update(plan=plan, figures=figures, pdf=pdf, before=before)
            if figures:
                self.status.emit("Exporting figures…")
            self.exporter.export(figures)

        self.worker.prepare_view(prepare, prepared, current=lambda: self._state is state)

    def cancel(self):
        if self._state is None:
            return
        self._state = None
        self.exporter.cancel()
        if self.process is not None:
            process, self.process = self.process, None
            process.finished.disconnect()
            process.errorOccurred.disconnect()
            if process.state() == QProcess.ProcessState.NotRunning:
                process.deleteLater()
            else:
                process.finished.connect(process.deleteLater)
                process.errorOccurred.connect(
                    lambda error: process.deleteLater() if error == QProcess.ProcessError.FailedToStart else None)
                process.kill()

    def _export_progress(self, done, total):
        if self._state is not None and total:
            self.status.emit(f"Exporting figures {done}/{total}…")

    def _exported(self, errors):
        state = self._state
        if state is None:
            return
        for figure, message in errors:
            reference = latex.relative_reference(state["document"], figure)
            state["entries"].append(latex.LogEntry("error", f"Figure {reference}: {message}", state["document"],
                                                   _reference_line(state["source"], reference)))
        state["commands"] = list(state["plan"].commands)
        self.status.emit(f"Compiling with {state['plan'].engine}…")
        self._run_next()

    def _run_next(self):
        state = self._state
        if not state["commands"]:
            self._finish(exit_code=state.get("exit_code"))
            return
        program, *arguments = state["commands"].pop(0)
        process = QProcess(self)
        process.setWorkingDirectory(str(state["plan"].cwd))
        environment = QProcessEnvironment.systemEnvironment()
        environment.insert("PATH", state["plan"].env_path)
        process.setProcessEnvironment(environment)
        process.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
        process.readyReadStandardOutput.connect(
            lambda: state["log"].append(bytes(process.readAllStandardOutput()).decode("utf-8", "replace")))
        process.finished.connect(self._process_finished)
        process.errorOccurred.connect(self._process_error)
        self.process = process
        process.start(program, arguments)

    def _process_error(self, error):
        if error == QProcess.ProcessError.FailedToStart and self.process is not None:
            message = self.process.errorString()
            self.process.deleteLater()
            self.process = None
            self._finish(entries=[latex.LogEntry("error", f"Could not start TeX: {message}")])

    def _process_finished(self, exit_code, _status):
        state, process = self._state, self.process
        if state is None or process is None:
            return
        state["log"].append(bytes(process.readAllStandardOutput()).decode("utf-8", "replace"))
        process.deleteLater()
        self.process = None
        state["exit_code"] = exit_code
        self._run_next()

    def _finish(self, *, entries=(), exit_code=None):
        state = self._state
        if state is None:
            return
        document = state["document"]

        def collect():
            result = BuildResult(document, None, [*state["entries"], *entries], "".join(state["log"]),
                                 getattr(state.get("plan"), "engine", ""), exit_code)
            pdf = state.get("pdf")
            # latexmk may leave an up-to-date PDF untouched.
            if pdf is not None and pdf.is_file() and (exit_code == 0 or pdf.stat().st_mtime_ns != state.get("before")):
                result.pdf = pdf
            if "plan" in state and exit_code is not None:
                try:
                    text = latex.log_path(self.paths, document).read_text(encoding="utf-8", errors="replace")
                except OSError:
                    text = ""
                result.entries.extend(latex.parse_log(self.paths, document, text))
                if exit_code and not result.errors and result.pdf is None:
                    result.entries.append(latex.LogEntry(
                        "error", f"TeX stopped with exit code {exit_code}; see the raw log."))
            return result

        def collected(result, error):
            self._state = None
            if error:
                result = BuildResult(document, None, [latex.LogEntry("error", error)])
            self.finished.emit(result)

        self.worker.prepare_view(collect, collected, current=lambda: self._state is state)


# ── The page ─────────────────────────────────────────────────────────────────


class SourceBox(RenamableTitle, ConfigBox):
    """The Source card, titled with the document's name; clicking the title renames it."""

    rename_requested = pyqtSignal(str)
    RENAME_TIP = "Click to rename the document"
    RENAME_ACCESSIBLE = "Document name"

    def __init__(self, parent=None):
        super().__init__(parent=parent, section="latexSource")
        self.name = ""
        self.name_editor = None
        self.insert_button = _make_subtle_tool_button("plus", "Insert a Discussion figure", size=22, icon_size=13)
        self.insert_button.setObjectName("documentInsertFigure")
        self.header = self.set_header("", add=self.insert_button)
        self.make_title_renamable()

    def rename_value(self) -> str:
        return self.name

    def set_name(self, name: str):
        self.cancel_rename()
        self.name = name
        self.title_label.setText(name)


def _box_header(box, caption):
    header = _parameter_header("", heading=False)
    header.replaceWidget(header.caption, caption)
    header.caption.deleteLater()
    box.add_layout(header)
    return header


class DocumentPage(QWidget):
    """Resizable source and preview panes for writing or reading."""

    rename_requested = pyqtSignal(str)
    open_requested = pyqtSignal(object, int)  # another document's problem: (path, line)

    def __init__(self, paths, parent=None, *, build=None, padded=None, worker=None):
        super().__init__(parent)
        self.paths = paths
        self.path: Path | None = None
        self.result: BuildResult | None = None
        self._fullscreen_dialog: QDialog | None = None
        self._dirty = False
        self._save_timer = QTimer(self)
        self._save_timer.setSingleShot(True)
        self._save_timer.setInterval(SAVE_DELAY_MS)
        self._save_timer.timeout.connect(self.flush_pending_save)
        padded = padded or (lambda widget, stretch=False: widget)

        self.editor = SourceEditor()
        self.editor.textChanged.connect(self._text_changed)
        self.editor.compile_requested.connect(self.compile)
        self.source_box = SourceBox()
        self.source_box.add_widget(self.editor)
        self.source_box.rename_requested.connect(self.rename_requested)
        self.source_box.insert_button.clicked.connect(self._insert_menu)

        self.preview = PdfPreview()
        self.preview.setProperty("configBoxBody", True)
        self.preview_box = ConfigBox(section="latexPreview")
        self.status_label = label("", "muted")
        self.status_label.setObjectName("documentStatus")
        header = _box_header(self.preview_box, self.status_label)
        self.tools = {}
        for name, icon, tip, slot in (
                ("compile", "play", f"Recompile ({SHORTCUT_HINT})", self.compile),
                ("diagnostics", "warning", "Show build diagnostics", self._show_diagnostics),
                ("split", "split_stacked", "Reading layout (stacked)", self.toggle_split),
                ("zoom_out", "zoom_out", "Zoom out", lambda: self.preview.zoom(1 / ZOOM_STEP)),
                ("zoom_in", "zoom_in", "Zoom in", lambda: self.preview.zoom(ZOOM_STEP)),
                ("fit", "fit_width", "Fit the page width", self.preview.fit_width),
                ("fullscreen", "zoom_fit", "Open PDF fullscreen", self.toggle_fullscreen),
                ("save_pdf", "export", "Save the PDF as…", self.save_pdf)):
            button = _make_subtle_tool_button(icon, tip, size=26, icon_size=15)
            button.setObjectName(f"documentTool_{name}")
            button.clicked.connect(slot)
            header.addWidget(button)
            self.tools[name] = button
        self.tools["compile"].setProperty("keyHint", "compile_document")
        self.preview_box.add_widget(self.preview)

        self.splitter = QSplitter(Qt.Orientation.Horizontal)
        self.splitter.setChildrenCollapsible(False)
        self.splitter.addWidget(padded(self.source_box, stretch=False))
        self.preview_pane = padded(self.preview_box, stretch=False)
        self.splitter.addWidget(self.preview_pane)
        self.splitter.setSizes([580, 580])
        self._split_sizes = {Qt.Orientation.Vertical: [400, 200]}
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.splitter)

        self.build = build or LatexBuild(paths, self, worker=worker)
        self.build.status.connect(self._set_status)
        self.build.finished.connect(self._built)
        self._update_tools()

    # ── Opening and saving ───────────────────────────────────────────────────

    def open(self, path: Path):
        """Show a document and its last compiled PDF; nothing is compiled."""
        path = Path(path)
        revision = self._revision(path)
        if self.path == path and self._open_revision == revision:
            return
        self.close_document()
        text = latex.read_document(path)  # OSError propagates to the panel
        self.path = path
        self._open_revision = revision
        self.editor.blockSignals(True)
        self.editor.setPlainText(text)
        self.editor.blockSignals(False)
        self.editor.mark_problems([], path)
        self.source_box.set_name(path.stem)
        pdf = latex.output_pdf(self.paths, path)
        if pdf.is_file():
            self.preview.show_pdf(pdf)
            self._set_status(self._compiled_caption(pdf))
        else:
            self.preview.show_message(f"Recompile to render this document ({SHORTCUT_HINT}).")
            self._set_status("Not compiled yet")
        self._update_tools()

    def _revision(self, path):
        def stamp(file):
            try:
                info = file.stat()
                return info.st_ino, info.st_mtime_ns, info.st_ctime_ns, info.st_size
            except FileNotFoundError:
                return None
        return stamp(path), stamp(latex.output_pdf(self.paths, path))

    def close_document(self):
        if self._fullscreen_dialog is not None:
            self._fullscreen_dialog.reject()
        self.flush_pending_save()
        self.build.cancel()
        self.path = None
        self.result = None
        self.editor.blockSignals(True)
        self.editor.clear()
        self.editor.blockSignals(False)
        self.preview.clear()
        self._set_status("")
        self._update_tools()

    def _text_changed(self):
        if self.path is not None:
            self._dirty = True
            self._save_timer.start()

    def flush_pending_save(self):
        self._save_timer.stop()
        if self.path is not None and self._dirty:
            latex.write_document(self.path, self.editor.toPlainText())
            self._dirty = False
            self._open_revision = (self._revision(self.path)[0], self._open_revision[1])

    # ── Compiling ────────────────────────────────────────────────────────────

    def compile(self):
        """Save, then compile; while a compile runs, the button stops it."""
        if self.path is None:
            return
        if self.build.running:
            self.build.cancel()
            self._set_status("Stopped")
            self._update_tools()
            return
        self.flush_pending_save()
        self.build.start(self.path, self.editor.toPlainText())
        if self.build.running:
            self._update_tools()

    def _built(self, result):
        if self.path is None or result.document != self.path:
            return
        self.result = result
        if result.pdf is not None:
            self.preview.show_pdf(result.pdf)
            self._open_revision = (self._open_revision[0], self._revision(self.path)[1])
        elif not self.preview.has_pdf():
            first = next((e.message for e in result.entries if e.level == "error"), "The build made no PDF.")
            self.preview.show_message(first)
        self.editor.mark_problems(result.entries, self.path)
        if result.pdf is not None and not result.errors:
            self._set_status(self._compiled_caption(result.pdf, result.engine))
        elif result.pdf is not None:
            self._set_status(f"Compiled with {self._count(result.errors, 'error')}")
        else:
            self._set_status(f"Failed · {self._count(result.errors, 'error')}")
        self._update_tools()

    @staticmethod
    def _count(number, noun):
        return f"{number} {noun}{'' if number == 1 else 's'}"

    def _compiled_caption(self, pdf: Path, engine: str = "") -> str:
        from datetime import datetime
        stamp = datetime.fromtimestamp(pdf.stat().st_mtime).strftime("%H:%M")
        pages = self.preview.page_count()
        parts = [f"Compiled {stamp}", self._count(pages, "page") if pages else "", engine]
        return " · ".join(part for part in parts if part)

    def _set_status(self, text):
        self.status_label.setText(text)

    def toggle_split(self):
        current = self.splitter.orientation()
        self._split_sizes[current] = self.splitter.sizes()
        target = Qt.Orientation.Vertical if current == Qt.Orientation.Horizontal else Qt.Orientation.Horizontal
        self.splitter.setOrientation(target)
        self.splitter.insertWidget(0 if target == Qt.Orientation.Vertical else 1, self.preview_pane)
        self.splitter.setSizes(self._split_sizes[target])
        self._update_tools()

    def toggle_fullscreen(self):
        if self._fullscreen_dialog is not None:
            self._fullscreen_dialog.reject()
            return
        if not self.preview.has_pdf():
            return

        sizes = self.splitter.sizes()
        preview_index = self.splitter.indexOf(self.preview_pane)
        dialog = QDialog(self)
        dialog.setWindowTitle(self.path.name)
        dialog.setWindowModality(Qt.WindowModality.WindowModal)
        layout = QVBoxLayout(dialog)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.preview_pane)

        def restore_preview():
            self.splitter.insertWidget(preview_index, self.preview_pane)
            self.preview_pane.show()
            self.splitter.setSizes(sizes)
            self._fullscreen_dialog = None
            self._update_tools()
            dialog.deleteLater()

        dialog.finished.connect(restore_preview)
        self._fullscreen_dialog = dialog
        self._update_tools()
        dialog.showFullScreen()

    def _update_tools(self):
        running = self.build.running
        compile_button = self.tools["compile"]
        compile_button.setEnabled(self.path is not None)
        compile_button.setIcon(self._icon("close" if running else "play"))
        compile_button.setToolTip("Stop compiling" if running else f"Recompile ({SHORTCUT_HINT})")
        has_pdf = self.path is not None and self.preview.has_pdf()
        for name in ("zoom_out", "zoom_in", "fit", "save_pdf"):
            self.tools[name].setEnabled(has_pdf)
        fullscreen = self.tools["fullscreen"]
        active = self._fullscreen_dialog is not None
        tip = "Exit fullscreen (Esc)" if active else "Open PDF fullscreen"
        fullscreen.setEnabled(has_pdf or active)
        fullscreen.setIcon(self._icon("close" if active else "zoom_fit"))
        fullscreen.setToolTip(tip)
        fullscreen.setAccessibleName(tip)
        split = self.tools["split"]
        stacked = self.splitter.orientation() == Qt.Orientation.Vertical
        tip = "Writing layout (side by side)" if stacked else "Reading layout (stacked)"
        split.setEnabled(self.path is not None and not active)
        split.setIcon(self._icon("split_side_by_side" if stacked else "split_stacked"))
        split.setToolTip(tip)
        split.setAccessibleName(tip)
        self.tools["diagnostics"].setEnabled(self.result is not None and not running and not active)
        self.source_box.insert_button.setEnabled(self.path is not None)

    @staticmethod
    def _icon(name):
        from ..config_panel.controls import SUBTLE_ICON_COLORS
        from ..sidetabs import svg_icon
        return svg_icon(name, SUBTLE_ICON_COLORS)

    # ── Build diagnostics ────────────────────────────────────────────────────

    def _show_diagnostics(self):
        result = self.result
        if result is None:
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("LaTeX build diagnostics")
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dialog.resize(660, 360)
        tabs = QTabWidget()
        layout = QVBoxLayout(dialog)
        layout.addWidget(tabs)

        problems = QListWidget()
        problems.setAccessibleName("Build problems")
        for entry in result.entries:
            where = ""
            if entry.file is not None and entry.file != self.path:
                where = f"{entry.file.name}:{entry.line}" if entry.line else entry.file.name
            elif entry.line:
                where = f"line {entry.line}"
            text = f"{'Error' if entry.level == 'error' else 'Warning'}{' · ' + where if where else ''} — {entry.message}"
            item = QListWidgetItem(text, problems)
            item.setToolTip(entry.message)
            item.setForeground(QColor(theme_color("focus" if entry.level == "error" else "accent")))
        if not result.entries:
            problems.addItem("No build problems")
        tabs.addTab(problems, "Problems")

        raw_log = QPlainTextEdit()
        raw_log.setReadOnly(True)
        raw_log.setAccessibleName("Raw build log")
        raw_log.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        raw_log.setPlainText(result.log)
        tabs.addTab(raw_log, "Raw log")

        def open_problem(item):
            if not result.entries:
                return
            entry = result.entries[problems.row(item)]
            if not entry.line or entry.file is None:
                return
            if entry.file == self.path:
                dialog.accept()
                self.editor.go_to_line(entry.line)
            elif entry.file.suffix == latex.SUFFIX:
                dialog.accept()
                self.open_requested.emit(entry.file, entry.line)

        problems.itemActivated.connect(open_problem)
        problems.itemClicked.connect(open_problem)
        dialog.open()

    # ── Figures and the PDF ──────────────────────────────────────────────────

    def figure_choices(self) -> list[str]:
        """Every Discussion figure as this document names it: its own folder's first."""
        if self.path is None or not self.paths.discussion.is_dir():
            return []
        figures = sorted(self.paths.discussion.rglob("*.yaml"),
                         key=lambda p: (p.parent != self.path.parent, p.relative_to(self.paths.discussion).as_posix()))
        return [latex.relative_reference(self.path, figure) for figure in figures
                if not any(part.startswith(".") for part in figure.relative_to(self.paths.discussion).parts)]

    def _insert_menu(self):
        menu = QMenu(self)
        choices = self.figure_choices()
        if not choices:
            action = menu.addAction("No Discussion figures yet")
            action.setEnabled(False)
        for reference in choices:
            menu.addAction(reference, lambda r=reference: self.insert_figure(r))
        button = self.source_box.insert_button
        menu.exec(button.mapToGlobal(button.rect().bottomLeft()))
        menu.deleteLater()

    def insert_figure(self, reference: str):
        self.editor.insert_text(f"\\includegraphics[width={latex.FIGURE_WIDTH}]{{{reference}}}")

    def save_pdf(self):
        if self.path is None or not self.preview.has_pdf():
            return
        target, _ = QFileDialog.getSaveFileName(self, "Save PDF", str(Path.home() / f"{self.path.stem}.pdf"),
                                                "PDF (*.pdf)")
        if target:
            Path(target).write_bytes(self.preview.path.read_bytes())

    def shutdown(self):
        if self._fullscreen_dialog is not None:
            self._fullscreen_dialog.reject()
        self.flush_pending_save()
        if self.build.running:
            self.build.cancel()
            self._set_status("Stopped")
            self._update_tools()

    def apply_theme(self):
        self.editor.highlighter.rehighlight()
        self.editor.mark_problems(self.result.entries if self.result else [], self.path)
        self.preview.apply_theme()
        self._update_tools()
