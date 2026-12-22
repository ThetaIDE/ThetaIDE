"""Per-experiment figures, shared parameters, autosaved discussion text and LaTeX documents."""

from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path

from PyQt6 import sip
from PyQt6.QtCore import QSignalBlocker, Qt, QTimer
from PyQt6.QtWidgets import (QApplication, QHBoxLayout, QLabel, QMessageBox, QPlainTextEdit, QScrollArea, QSplitter,
                             QStackedWidget, QVBoxLayout, QWidget)

from src.app.pipeline.result_paths import format_run_path

from ..config_panel.controls import PAGE_MARGINS, PAGE_SPACING, ConfigBox, _make_subtle_tool_button, _parameter_header
from ..local_backend import LocalBackend
from ..breadcrumbs import BreadcrumbTitle, tree_choices
from ..document_tabs import DocumentTabs
from ..reference_box import ReferenceBox
from ..widgets import SmoothScrollArea, label
from . import latex, model
from .document_view import DocumentPage
from .params import ParametersBox
from .picker import FigurePicker
from .tree import DiscussionTree
from .view import DISPLAY_CACHE_SIZE, FigureBuilder, FigureView, figure_key


@dataclass
class FigureDisplay:
    doc: model.FigureDoc
    parameters: ParametersBox
    holder: QWidget
    text: str
    parameter_scroll: int
    discussion_scroll: int
    cursor: int
    key: tuple


def _empty():
    label = QLabel("Select a figure")
    label.setObjectName("muted")
    label.setAlignment(Qt.AlignmentFlag.AlignCenter)
    return label


def _padded(widget, *, stretch=True):
    """``widget`` in a holder with the configuration panel's box margins."""
    holder = QWidget()
    layout = QVBoxLayout(holder)
    layout.setContentsMargins(*PAGE_MARGINS)
    layout.setSpacing(PAGE_SPACING)
    layout.addWidget(widget)
    if stretch:
        layout.addStretch()
    return holder


def _scroll():
    scroll = SmoothScrollArea()
    scroll.setWidgetResizable(True)
    scroll.setFrameShape(QScrollArea.Shape.NoFrame)
    scroll.verticalScrollBar().setSingleStep(16)
    return scroll


NO_EXPERIMENT = "No experiment selected"


class DiscussionPanel(QWidget):
    """Laid out like the Experiment tab: the tree, then a titled page of ConfigBox cards.

    The page title names the selected experiment or run. Its left column holds the figure's
    parameters box (titled with the figure's name) or the figure picker; its right column holds
    the Figure and Discussion cards. A selected LaTeX document replaces both columns with its
    source and its compiled PDF (``DocumentPage``).
    """

    PARAMETERS_PAGE, PICKER_PAGE = 1, 2
    FIGURE_BODY, DOCUMENT_BODY = 0, 1

    def __init__(self, paths, settings_manager=None, parent=None, *, backend=None, candidates=None,
                 document_build=None):
        super().__init__(parent)
        self.paths = paths
        # experiment rel -> FigureCandidate list; composes the experiment by default.
        self.candidates = candidates or (lambda rel: model.figure_candidates(paths, rel))
        self.doc = None
        self.parameters = None
        self.picker = None
        self.settings_manager = settings_manager
        self._target_runs = {}
        self._collapsed = {}
        self._dirty = False
        self._displays = OrderedDict()
        self._display_key = None
        self._selection_generation = 0
        self._reader = LocalBackend(self, workspace=paths)
        self._display_check = QTimer(self)
        self._display_check.setSingleShot(True)
        self._display_check.setInterval(150)
        self._display_check.timeout.connect(self._verify_display)
        self._runs_requested = False
        self.run_loader = None
        self._save_timer = QTimer(self)
        self._save_timer.setSingleShot(True)
        self._save_timer.setInterval(500)
        self._save_timer.timeout.connect(self.flush_pending_save)

        self.tree = DiscussionTree(paths, settings_manager=settings_manager)
        if backend is not None:
            from ..results.loader import ResultsLoader
            self.run_loader = ResultsLoader(backend, self)
            self.run_loader.runs_listed.connect(self.tree.set_runs)
            self.tree.refresh_requested.connect(self.refresh_runs)

        # Left column: parameters box or figure picker.
        self.parameter_stack = QStackedWidget()
        self.parameter_stack.addWidget(_empty())
        self.parameter_scroll = _scroll()
        self.parameter_stack.addWidget(self.parameter_scroll)
        self.picker_scroll = _scroll()
        self.parameter_stack.addWidget(self.picker_scroll)

        # Right column: the Figure and Discussion cards.
        self.figure_stack = QStackedWidget()
        self.figure_stack.addWidget(_empty())
        self.figure_view = FigureView()
        self.figure_stack.addWidget(self.figure_view)
        self.figure_stack.setProperty("configBoxBody", True)  # the card's surface shows through
        self.figure_box = ConfigBox(section="figureView")
        self.figure_caption = label("", "muted")
        figure_header = _parameter_header("", heading=False)
        figure_header.replaceWidget(figure_header.caption, self.figure_caption)
        figure_header.caption.deleteLater()
        self.figure_tools = {}
        for name, icon, tip, slot in (
                ("regenerate", "regenerate", "Regenerate the figure (picks up new runs)", self.regenerate),
                ("reset", "zoom_fit", "Reset zoom, pan and legend selection", self.figure_view.reset_view),
                ("copy", "copy", "Copy the figure as an image", self.copy_image)):
            button = _make_subtle_tool_button(icon, tip, size=26, icon_size=15)
            button.setObjectName(f"figureTool_{name}")
            button.setAccessibleName(tip)
            button.clicked.connect(slot)
            figure_header.addWidget(button)
            self.figure_tools[name] = button
        self.figure_box.add_layout(figure_header)
        self.figure_box.add_widget(self.figure_stack)
        self.figure_view.image_ready.connect(self._image_ready)
        self._update_figure_tools()

        self.discussion = QPlainTextEdit()
        self.discussion.setAccessibleName("Discussion")
        self.discussion.setPlaceholderText("Write about this figure…")
        self.discussion.setEnabled(False)
        self.discussion_box = ConfigBox(section="discussion")
        self.discussion_box.set_header("Discussion")
        self.discussion_box.add_widget(self.discussion)

        self.figure_splitter = QSplitter(Qt.Orientation.Vertical)
        self.figure_splitter.setHandleWidth(14)
        self.figure_splitter.addWidget(self.figure_box)
        self.figure_splitter.addWidget(self.discussion_box)
        self.figure_splitter.setSizes([560, 260])
        self.figure_splitter.setChildrenCollapsible(False)

        self.body_splitter = QSplitter()
        self.body_splitter.addWidget(self.parameter_stack)
        self.body_splitter.addWidget(_padded(self.figure_splitter, stretch=False))
        self.body_splitter.setSizes([520, 640])  # ordinary label + editor + × without wrapping
        self.body_splitter.setStretchFactor(1, 1)

        self._documents = OrderedDict()
        self._document_build = document_build
        self.body_stack = QStackedWidget()
        self.body_stack.addWidget(self.body_splitter)
        self.document_stack = QStackedWidget()
        self.body_stack.addWidget(self.document_stack)
        self.document_page = self._create_document_page()

        # The page header, as the configuration viewer's.
        self.header_bar = QWidget()
        header = QHBoxLayout(self.header_bar)
        header.setContentsMargins(12, 6, 12, 6)
        header.setSpacing(10)
        self.title = BreadcrumbTitle(NO_EXPERIMENT)
        header.addWidget(self.title)
        header.addStretch()
        page = QWidget()
        page_layout = QVBoxLayout(page)
        page_layout.setContentsMargins(0, 0, 0, 0)
        page_layout.setSpacing(8)
        self.document_tabs = DocumentTabs(self._activate_tab, self._tab_choices)
        page_layout.addWidget(self.document_tabs)
        page_layout.addWidget(self.header_bar)
        page_layout.addWidget(self.body_stack, 1)

        self.splitter = QSplitter()
        self.splitter.addWidget(self.tree)
        self.splitter.addWidget(page)
        self.splitter.setSizes([260, 1160])
        self.splitter.setStretchFactor(1, 1)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 14, 18, 14)  # the Experiment tab's margins
        layout.addWidget(self.splitter)

        self.builder = FigureBuilder(paths, self)
        self.builder.started.connect(lambda: self.figure_view.set_busy(True))
        self.builder.finished.connect(lambda: self.figure_view.set_busy(False))
        self.builder.built.connect(self._built)
        self.builder.failed.connect(self._figure_error)
        self.tree.rename_requested.connect(self.start_rename)
        self.tree.about_to_modify.connect(self._release)
        self.tree.experiment_selected.connect(self._on_tree_selection)
        self.tree.tree.set_document_clicks(lambda item: self.tree._figure_at(item) is not None,
                                           self._open_clicked_document)
        self.tree.populated.connect(self._remove_missing_tabs)
        self.discussion.textChanged.connect(self._text_changed)
        QApplication.instance().aboutToQuit.connect(self.shutdown)

    def _tab_choices(self):
        return tree_choices(
            self.tree.tree, None, 0, lambda item: self._open_clicked_document(item, True),
            openable=lambda item: self.tree._figure_at(item) is not None,
        )

    def _open_clicked_document(self, item, new_tab):
        path = self.tree._figure_at(item)
        return self.document_tabs.open_from_tree(
            lambda separate: self._activate_tab(path, new_tab=separate), new_tab)

    def _show_tab(self, path, *, new_tab=False):
        self.document_tabs.show_document(path, path.stem, str(path.relative_to(self.paths.discussion))
                                         if path.is_relative_to(self.paths.discussion) else str(path), new_tab=new_tab)

    def _rename_tab(self, old, new):
        self.document_tabs.rename(old, new, new.stem, new.relative_to(self.paths.discussion).as_posix())

    def _remove_missing_tabs(self):
        self.document_tabs.remove_matching(lambda path: not path.is_file())

    def _save_before_switch(self):
        try:
            self.flush_pending_save()
        except OSError as exc:
            QMessageBox.warning(self, "Save failed", str(exc))
            return False
        return True

    def _on_tree_selection(self, experiment):
        if self.tree.tree.document_mouse_selection:
            return
        path = self.tree.selected_document() or self.tree.selected_figure()
        if self._show_selection(path) is False:
            with QSignalBlocker(self.tree.tree):
                if self.document_tabs.current_key is not None:
                    self.tree.select_figure(self.document_tabs.current_key)
            return
        if path is None:
            self._experiment_selected(experiment)

    def _show_selection(self, path, *, new_tab=False):
        if path is not None and path.suffix == latex.SUFFIX:
            return self.select_document(path, new_tab=new_tab)
        return self.select_figure(path, new_tab=new_tab)

    def _activate_tab(self, path, *, new_tab=False):
        if path is not None and not path.is_file():
            return False
        if self._show_selection(path, new_tab=new_tab) is False:
            with QSignalBlocker(self.tree.tree):
                if self.document_tabs.current_key is not None:
                    self.tree.select_figure(self.document_tabs.current_key)
            return False
        with QSignalBlocker(self.tree.tree):
            if path is None:
                self.tree.tree.setCurrentItem(None)
                self._update_title(None)
            else:
                self.tree.select_figure(path)
        return True

    def close_current_tab(self):
        return self.document_tabs.close_current_tab()

    def select_figure(self, path, *, reload=False, new_tab=False, clear_tab=True):
        path = Path(path) if path is not None else None
        if not self._save_before_switch():
            return False
        if path is None and clear_tab:
            self.document_tabs.park()
        elif path is not None:
            self._show_tab(path, new_tab=new_tab)
            self._update_title(self.tree._find(path))
        self._selection_generation += 1
        self._display_check.stop()
        if (not reload and self.doc is not None and path == self.doc.path
                and self.body_stack.currentIndex() == self.FIGURE_BODY):
            self._display_check.start()
            return
        self._park_document()
        self.body_stack.setCurrentIndex(self.FIGURE_BODY)
        self.builder.cancel()
        self._discard_picker()
        entry = self._displays.pop(path, None) if not reload else None
        parameter_scroll = self.parameter_scroll.verticalScrollBar().value()
        previous = self.parameter_scroll.takeWidget()
        if self.doc is not None and previous is not None and self._display_key is not None and not reload:
            key = self.doc.path
            previous.hide()
            previous.setParent(self)
            self._displays[key] = FigureDisplay(
                self.doc, self.parameters, previous, self.discussion.toPlainText(),
                parameter_scroll,
                self.discussion.verticalScrollBar().value(), self.discussion.textCursor().position(), self._display_key)
            while len(self._displays) >= DISPLAY_CACHE_SIZE:
                oldest = next(iter(self._displays))
                self._discard_display(oldest)
        elif previous is not None:
            previous.deleteLater()
        self.doc = None
        self._display_key = None
        self._dirty = False
        self.parameters = None
        self.figure_view.select_figure(str(path) if path is not None else "")
        self.discussion.blockSignals(True)
        try:
            if path is None:
                self.parameter_stack.setCurrentIndex(0)
                self.figure_stack.setCurrentIndex(0)
                self.discussion.clear()
                self.discussion.setEnabled(False)
                return
            if entry is not None:
                self.doc, self.parameters, self._display_key = entry.doc, entry.parameters, entry.key
                self.parameter_scroll.setWidget(entry.holder)
                entry.holder.show()
                self._show_figure(entry.text)
                cursor = self.discussion.textCursor()
                cursor.setPosition(entry.cursor)
                self.discussion.setTextCursor(cursor)
                self.discussion.verticalScrollBar().setValue(entry.discussion_scroll)
                self.parameter_scroll.verticalScrollBar().setValue(entry.parameter_scroll)
                self._display_check.start()
                return
            doc = model.FigureDoc.load(path, paths=self.paths)
            text = model.read_discussion(path)
            runs = self.target_runs(doc.experiment)
            self.parameters = ParametersBox(doc, metric_choices=runs.metrics, method_choices=runs.methods,
                                            collapsed=self._collapsed_groups(doc.plotter))
            self.parameters.live_changed.connect(self.figure_view.setParam)
            self.parameters.regenerate_needed.connect(self.regenerate_later)
            self.parameters.rename_requested.connect(self.rename_figure)
            self.parameters.collapsed_changed.connect(lambda groups, p=doc.plotter: self._save_collapsed(p, groups))
            holder = _padded(self.parameters)
            self.parameter_scroll.setWidget(holder)
            self.doc = doc
            self._load_references(doc, holder)
            self._show_figure(text)
            self.builder.request(doc, immediate=True)  # cached when nothing changed
        except (ValueError, OSError) as exc:
            self.parameter_stack.setCurrentIndex(0)
            self.discussion.clear()
            self.discussion.setEnabled(False)
            self.figure_stack.setCurrentIndex(1)
            self.figure_view.error(str(exc))
        finally:
            self.discussion.blockSignals(False)
            self._update_figure_tools()

    def _load_references(self, doc, holder):
        """Add the figure's papers above its parameters, read in the background."""
        def loaded(references, error):
            # A target that cannot be composed has no known components, so no papers to show.
            if references and not error and not sip.isdeleted(holder):
                holder.layout().insertWidget(0, ReferenceBox(references))

        self._reader.prepare_view(lambda: model.figure_references(self.paths, doc.experiment, doc.plotter), loaded)

    def _show_figure(self, text):
        self.parameter_stack.setCurrentIndex(self.PARAMETERS_PAGE)
        self.discussion.setPlainText(text)
        self.discussion.setEnabled(True)
        self.figure_stack.setCurrentIndex(1)
        package, capability = self.doc.capability()
        self.figure_caption.setText(f"{capability.metadata.get('label') or capability.id} · "
                                    f"{package.id} {package.version}")

    def _discard_display(self, path):
        entry = self._displays.pop(path, None)
        if entry is not None:
            entry.holder.deleteLater()
        self.figure_view.discard_figure(str(path))

    def _verify_display(self):
        if self.doc is None or self.builder.busy:
            return
        path, key = self.doc.path, self._display_key
        if key is None:
            return
        generation = self._selection_generation
        selected_doc, selected_params = self.doc, self.doc.params

        def read():
            doc = model.FigureDoc.load(path, paths=self.paths)
            revision = figure_key(self.paths, doc)
            choices = model.target_runs(self.paths, doc.experiment) if revision[-1] != key[-1] else None
            return doc, model.read_discussion(path), revision, choices

        def checked(data, error):
            if self.doc is not selected_doc or self.doc.params is not selected_params or self.builder.busy:
                return
            if error:
                self.select_figure(path, reload=True)
                return
            document, text, revision, choices = data
            if (document.plotter != self.doc.plotter or document.params != self.doc.params
                    or revision[:4] != key[:4]
                    or (not self._dirty and text != self.discussion.toPlainText())):
                self.select_figure(path, reload=True)
            elif self._display_key == key and revision != key:
                if choices is not None:
                    methods, metrics = list(choices.methods), list(choices.metrics)
                    if self.parameters.method_choices != methods or self.parameters.metric_choices != metrics:
                        self.parameters.method_choices = methods
                        self.parameters.metric_choices = metrics
                        self.parameters.render()
                self.builder.request(self.doc, immediate=True, key=revision)

        self._reader.prepare_view(read, checked, current=lambda: generation == self._selection_generation)

    # ── LaTeX documents ──────────────────────────────────────────────────────

    def _create_document_page(self):
        page = DocumentPage(self.paths, build=self._document_build, padded=_padded, worker=self._reader)
        page.rename_requested.connect(self.rename_document)
        page.open_requested.connect(self._open_document_line)
        self.document_stack.addWidget(page)
        return page

    def _park_document(self):
        page = self.document_page
        if page.path is not None and self.body_stack.currentIndex() == self.DOCUMENT_BODY:
            page.shutdown()
            self._documents[page.path] = page

    def select_document(self, path, *, new_tab=False):
        """Show a document's source and last PDF in place of the figure columns."""
        if path is None:
            return self.select_figure(None)
        path = Path(path)
        if self.body_stack.currentIndex() == self.FIGURE_BODY:
            if self.select_figure(None, clear_tab=False) is False:
                return False
        else:
            if not self._save_before_switch():
                return False
            if self.document_page.path == path:
                self._show_tab(path)
                return
            self._park_document()
        self._show_tab(path, new_tab=new_tab)
        page = self._documents.pop(path, None)
        if page is None:
            page = self.document_page if self.document_page.path is None else self._create_document_page()
        self.document_page = page
        self.document_stack.setCurrentWidget(page)
        if len(self._documents) >= 3:
            _, evicted = self._documents.popitem(last=False)
            self.document_stack.removeWidget(evicted)
            evicted.deleteLater()
        self._discard_picker()
        self._update_title(self.tree._find(path))
        self.body_stack.setCurrentIndex(self.DOCUMENT_BODY)
        try:
            page.open(path)
        except (OSError, UnicodeError) as exc:
            self.document_page.close_document()
            self.document_page.preview.show_message(str(exc))

    def save_and_compile(self) -> bool:
        """⌘S on Discussion: save and recompile the open document. False when none is open."""
        if self.document_page.path is None or self.body_stack.currentIndex() != self.DOCUMENT_BODY:
            return False
        self.document_page.compile()
        return True

    def rename_document(self, name):
        path = self.document_page.path
        if path is None:
            return
        self.document_page.flush_pending_save()
        try:
            target = latex.rename_document(self.paths, path, name)
        except (ValueError, OSError) as exc:
            self.document_page.source_box.rename_failed(str(exc))
            return
        self.document_page.close_document()
        self._documents.pop(path, None)
        self._rename_tab(path, target)
        self.tree.populate(select=target)

    def _open_document_line(self, path, line):
        self.tree.select_document(path)
        if self.document_page.path == path:
            self.document_page.editor.go_to_line(line)

    def _update_figure_tools(self):
        if not self.doc:
            self.figure_caption.setText("")
        for button in self.figure_tools.values():
            button.setEnabled(self.doc is not None)

    # ── A target's runs and per-plotter preferences ──────────────────────────

    def target_runs(self, target):
        """Logged methods and metrics, reread only when the target's files change."""
        stamp = model.target_stamp(self.paths, target)
        cached = self._target_runs.get(target)
        if cached is None or cached[0] != stamp:
            cached = self._target_runs[target] = (stamp, model.target_runs(self.paths, target))
        return cached[1]

    def _collapsed_groups(self, plotter):
        if self.settings_manager is not None:
            saved = self.settings_manager.get("discussion", "collapsed_groups", default={}) or {}
            if isinstance(saved, dict):
                return set(saved.get(plotter) or [])
        return set(self._collapsed.get(plotter, ()))

    def _save_collapsed(self, plotter, groups):
        self._collapsed[plotter] = sorted(groups)
        if self.settings_manager is not None:
            saved = dict(self.settings_manager.get("discussion", "collapsed_groups", default={}) or {})
            saved[plotter] = sorted(groups)
            self.settings_manager.persist_key("discussion", "collapsed_groups", saved)

    # ── Renaming, duplicating and deleting ───────────────────────────────────

    def _release(self, path):
        """Save pending text before a figure's files change; let go of a figure being removed."""
        self.flush_pending_save()
        self._discard_display(Path(path))
        page = self._documents.pop(Path(path), None)
        if page is None and self.document_page.path == path:
            page = self.document_page
        if page is not None:
            page.close_document()
            if page is not self.document_page:
                self.document_stack.removeWidget(page)
                page.deleteLater()

    def start_rename(self, path):
        if path.suffix == latex.SUFFIX:
            if self.document_page.path != path or self.body_stack.currentIndex() != self.DOCUMENT_BODY:
                self.tree.select_document(path)
            if self.document_page.path == path:
                self.document_page.source_box.start_rename()
            return
        if self.doc is None or self.doc.path != path:
            self.tree.select_figure(path)
        if self.parameters is not None and self.doc is not None and self.doc.path == path:
            self.close_picker()
            self.parameters.start_rename()

    def rename_figure(self, name):
        if self.doc is None:
            return
        self.flush_pending_save()
        try:
            original = self.doc.path
            path = model.rename_figure(original, name)
        except (ValueError, OSError) as exc:
            self.parameters.rename_failed(str(exc))
            return
        self._discard_display(original)
        self.doc = None  # the old path is gone; nothing more is written there
        self._rename_tab(original, path)
        self.tree.populate(select=path)

    # ── Figure toolbar ───────────────────────────────────────────────────────

    def copy_image(self):
        if self.doc is not None:
            self.figure_view.request_image()

    def _image_ready(self, image):
        if not image.isNull():
            QApplication.clipboard().setImage(image)

    def _experiment_selected(self, experiment):
        item = self.tree.tree.currentItem()
        if item is None and experiment:
            item = self.tree._find(experiment)
        if item is None and experiment:
            tree = self.tree.tree
            self.title.set_path(format_run_path(experiment).split("/"),
                                lambda depth: tree_choices(tree, None, depth, self.tree.open_breadcrumb_item,
                                                           openable=self.tree.breadcrumb_openable))
        else:
            self._update_title(item)

    def _update_title(self, item, fallback=NO_EXPERIMENT):
        self.title.set_tree_path(self.tree.tree, item, self.tree.open_breadcrumb_item,
                                 openable=self.tree.breadcrumb_openable, fallback=fallback)

    # ── Adding figures ───────────────────────────────────────────────────────

    def open_picker(self, experiment, *, runs=None):
        """Show the Results selection's compatible plot components, even for its first figure."""
        if not experiment:
            return
        self.tree.tree.setCurrentItem(None)
        if runs is not None:
            self.tree.set_runs(runs)
        self._experiment_selected(experiment)
        self._discard_picker()
        self.picker = FigurePicker(experiment, self.candidates)
        self.picker.chosen.connect(self.add_figure)
        self.picker.cancelled.connect(self.close_picker)
        self.picker_scroll.setWidget(_padded(self.picker))
        self.parameter_stack.setCurrentIndex(self.PICKER_PAGE)
        if self.picker.cards:
            self.picker.cards[0].setFocus()

    def close_picker(self):
        self._discard_picker()
        self._experiment_selected(self.tree.selected_experiment())
        self.parameter_stack.setCurrentIndex(self.PARAMETERS_PAGE if self.parameters is not None else 0)

    def _discard_picker(self):
        self.picker = None
        previous = self.picker_scroll.takeWidget()
        if previous is not None:
            previous.deleteLater()

    def add_figure(self, experiment, selector):
        """Create the figure and open it; its Parameters box replaces the picker."""
        try:
            self.tree.add_figure(experiment, selector)
        except (ValueError, OSError) as exc:
            self.close_picker()
            self.figure_stack.setCurrentIndex(1)
            self.figure_view.error(str(exc))

    def regenerate(self):
        """Rebuild the figure now, bypassing the cache (for example to pick up new runs)."""
        if self.doc is not None:
            self.builder.request(self.doc, immediate=True, force=True)

    def showEvent(self, event):
        super().showEvent(event)
        if not self._runs_requested:
            self.refresh_runs()

    def refresh_runs(self):
        if self.run_loader is not None:
            self._runs_requested = True
            self.run_loader.clear()
            self.run_loader.list_runs()

    def regenerate_later(self):
        if self.doc is not None:
            self.builder.request(self.doc)

    def _built(self, spec):
        self._display_key = self.builder.request_key
        self.figure_view.render(spec)
        # Live edits made during a build must survive its older parameter snapshot.
        if self.doc is not None:
            values = self.doc.values()
            for name in self.doc.live_params():
                if name in values:
                    self.figure_view.setParam(name, values[name])

    def _figure_error(self, error):
        self._display_key = None
        self.figure_view.error(error)

    def _text_changed(self):
        if self.doc is not None:
            self._dirty = True
            self._save_timer.start()

    def flush_pending_save(self):
        self._save_timer.stop()
        if self.doc is not None and self._dirty:
            model.write_discussion(self.doc.path, self.discussion.toPlainText())
            self._dirty = False
        self.document_page.flush_pending_save()

    def shutdown(self):
        self.flush_pending_save()
        self._display_check.stop()
        self._reader.shutdown()
        self.builder.cancel()
        self.document_page.shutdown()

    def closeEvent(self, event):
        self.shutdown()
        super().closeEvent(event)

    def apply_theme(self):
        self.tree.refresh_icons()
        self.figure_view.apply_theme()
        for page in {*self._documents.values(), self.document_page}:
            page.apply_theme()
