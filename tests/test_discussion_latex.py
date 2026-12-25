"""LaTeX documents in the Discussion tab: files, figure references, the build overlay, engines,
logs, figure export bookkeeping, and the document page (offscreen Qt).

No TeX installation or WebEngine is used: builds run a stand-in command through the real
QProcess path, and the figure exporter is replaced where a test reaches it.
"""

import sys
import time
from pathlib import Path

import pytest
from PyQt6.QtCore import QObject, Qt, QTimer, pyqtSignal
from PyQt6.QtWidgets import QApplication, QWidget

from discussion_fixtures import build_discussion_workspace
from frontend.discussion import latex, model
from frontend.discussion.latex import DocumentError, LogEntry
from src.app.workspace import WorkspacePaths
from workspace_helpers import discard


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def paths(tmp_path, monkeypatch):
    root = build_discussion_workspace(tmp_path / "workspace")
    monkeypatch.setenv("THETA_WORKSPACE", str(root))
    return WorkspacePaths(root)


def wait_until(predicate, timeout=10.0):
    end = time.time() + timeout
    while time.time() < end:
        QApplication.processEvents()
        if predicate():
            return True
        time.sleep(0.01)
    return predicate()


FIGURE = "figs/online/fixture_curve.yaml"


# ── Documents ────────────────────────────────────────────────────────────────


def test_create_document_starts_with_the_nodes_figures(paths):
    report = latex.create_document(paths, "figs/online", "report")
    assert report == paths.discussion / "figs/online/report.tex"
    text = report.read_text()
    assert "\\documentclass[11pt]{article}" in text
    assert "\\includegraphics[width=\\linewidth]{fixture_curve}" in text
    assert "\\title{Online}" in text

    slides = latex.create_document(paths, "figs/online", "presentation")
    assert "{beamer}" in slides.read_text() and "{fixture_curve}" in slides.read_text()
    assert latex.create_document(paths, "figs/online", "report").name == "report_2.tex"

    top = latex.create_document(paths, "", "report")
    assert top == paths.discussion / "report.tex" and "\\begin{figure}" not in top.read_text()
    group = latex.create_document(paths, "figs", "presentation")
    assert group.parent == paths.discussion / "figs"
    assert [p.name for p in latex.documents(paths, "figs/online")] == ["presentation.tex", "report.tex",
                                                                         "report_2.tex"]
    assert latex.document_folder(paths, group) == "figs" and latex.document_folder(paths, top) == ""
    with pytest.raises(DocumentError, match="Unknown document template"):
        latex.create_document(paths, "figs", "poster")
    with pytest.raises(ValueError):
        latex.create_document(paths, "../escape", "report")


def test_rename_duplicate_and_delete_documents(paths):
    path = latex.create_document(paths, "figs/online", "report")
    build = latex.output_pdf(paths, path)
    build.parent.mkdir(parents=True, exist_ok=True)
    build.write_bytes(b"%PDF")
    with pytest.raises(DocumentError, match="already exists"):
        latex.rename_document(paths, path, "fixture_curve")  # a figure's name
    with pytest.raises(ValueError):
        latex.rename_document(paths, path, "../x")
    renamed = latex.rename_document(paths, path, "paper")
    assert renamed.name == "paper.tex" and not path.exists() and not build.exists()

    copy = latex.duplicate_document(renamed)
    assert copy.name == "paper_copy.tex" and copy.read_text() == renamed.read_text()
    latex.delete_document(paths, copy, discard)
    assert not copy.exists()
    assert latex.write_document(renamed, "x") and not latex.write_document(renamed, "x")


# ── Figure references ────────────────────────────────────────────────────────


def test_figure_references_resolve_like_latex(paths):
    run_figure = model.create_figure(paths, "figs/online/20261116-120000", "fixture_curve")
    other = model.create_figure(paths, "other/solo", "fixture_curve")
    (paths.discussion / "figs/online/sections").mkdir(parents=True)
    (paths.discussion / "figs/online/sections/results.tex").write_text(
        "\\includegraphics{../../other/solo/fixture_curve}\n")
    document = paths.discussion / "figs/online/report.tex"
    document.write_text(
        "\\includegraphics[width=\\linewidth]{fixture_curve}\n"
        "\\includegraphics*[scale=0.5]{fixture_curve.pdf}\n"   # the same figure once
        "% \\includegraphics{20261116-120000/fixture_curve}\n"  # commented out
        "50\\% \\includegraphics[height=2cm]{20261116-120000/fixture_curve}\n"
        "\\includegraphics{missing}\n"
        "\\includegraphics{../../../outside}\n"
        "\\input{sections/results}\n")
    assert latex.figure_references(paths, document) == [paths.discussion / FIGURE, run_figure, other]
    assert latex.relative_reference(document, other) == "../../other/solo/fixture_curve"


# ── The build overlay ────────────────────────────────────────────────────────


def test_overlay_mirrors_sources_and_drops_what_is_gone(paths):
    document = latex.create_document(paths, "figs/online", "report")
    (paths.discussion / "figs/online/fixture_curve.pdf").write_bytes(b"user pdf")  # the export takes this name
    image = paths.discussion / "figs/online/photo.png"
    image.write_bytes(b"png")
    root = latex.prepare_overlay(paths)
    assert root == paths.data_dir / "cache/discussion"
    mirrored = latex.overlay_path(paths, document)
    assert mirrored.is_symlink() and mirrored.read_text() == document.read_text()
    assert latex.overlay_path(paths, image).is_symlink()
    assert not latex.export_path(paths, paths.discussion / FIGURE).exists()

    export = latex.export_path(paths, paths.discussion / FIGURE)
    export.write_bytes(b"%PDF export")
    latex.export_key_path(paths, paths.discussion / FIGURE).write_text("key")
    image.unlink()
    (paths.discussion / FIGURE).unlink()
    latex.prepare_overlay(paths)
    assert not latex.overlay_path(paths, image).exists() and not latex.overlay_path(paths, image).is_symlink()
    assert not latex.export_key_path(paths, paths.discussion / FIGURE).exists()
    # Without the figure, the user's own PDF of that name appears again.
    assert export.is_symlink() and export.read_bytes() == b"user pdf"
    assert mirrored.is_symlink()


# ── Engines ──────────────────────────────────────────────────────────────────


def test_tex_program_reads_the_magic_comment():
    assert latex.tex_program("\\documentclass{article}") == "pdflatex"
    assert latex.tex_program("% !TEX program = xelatex\n\\documentclass{article}") == "xelatex"
    assert latex.tex_program("%!TeX TS-program = LuaLaTeX\n") == "lualatex"
    with pytest.raises(DocumentError, match="Unsupported TeX program 'context'"):
        latex.tex_program("% !TEX program = context\n")


def test_build_plan_prefers_latexmk_and_falls_back_to_the_engine(paths, monkeypatch):
    document = paths.discussion / "figs/online/report.tex"
    installed = {"latexmk": "/tex/bin/latexmk", "pdflatex": "/tex/bin/pdflatex", "xelatex": "/tex/bin/xelatex"}
    monkeypatch.setattr(latex, "find_program", lambda name: installed.get(name))
    plan = latex.build_plan(paths, document, "% !TEX program = xelatex\n")
    assert plan.engine == "xelatex" and plan.cwd == latex.overlay_path(paths, document).parent
    assert plan.commands == (("/tex/bin/latexmk", "-xelatex", "-g", "-f", "-interaction=nonstopmode", "-file-line-error",
                              "-synctex=1", "report.tex"),)
    assert plan.env_path.startswith("/tex/bin")

    del installed["latexmk"]
    plan = latex.build_plan(paths, document, "")
    assert plan.commands == (("/tex/bin/pdflatex", "-interaction=nonstopmode", "-file-line-error", "-synctex=1",
                              "report.tex"),) * 2
    with pytest.raises(DocumentError, match="lualatex is not installed"):
        latex.build_plan(paths, document, "% !TEX program = lualatex\n")
    installed.clear()
    with pytest.raises(DocumentError, match="No LaTeX installation found"):
        latex.build_plan(paths, document, "")


# ── Logs ─────────────────────────────────────────────────────────────────────


def test_parse_log_maps_problems_to_discussion_files(paths):
    document = paths.discussion / "figs/online/report.tex"
    overlay = latex.overlay_path(paths, document).parent
    log = "\n".join([
        "This is pdfTeX, Version 3.141592653",
        "./report.tex:12: Undefined control sequence.",
        "l.12 \\foo",
        f"{overlay}/sections/intro.tex:3: Missing $ inserted.",
        "/usr/local/texlive/texmf-dist/tex/latex/graphics/graphicx.sty:99: Something broke.",
        "! Emergency stop.",
        "<*> report.tex",
        "l.40 \\end{document}",
        "LaTeX Warning: Reference `fig:x' on page 1 undefined on input line 21.",
        "Package hyperref Warning: Token not allowed in a PDF string (Unicode):",
        "(hyperref)                removing `math shift' on input line 8.",
        "./report.tex:12: Undefined control sequence.",  # a later pass repeats it
        "Overfull \\hbox (1.0pt too wide) in paragraph at lines 3--4",
    ])
    entries = latex.parse_log(paths, document, log)
    assert entries == [
        LogEntry("error", "Undefined control sequence.", document, 12),
        LogEntry("error", "Missing $ inserted.", paths.discussion / "figs/online/sections/intro.tex", 3),
        LogEntry("error", "Something broke.", None, 99),
        LogEntry("error", "Emergency stop.", document, 40),
        LogEntry("warning", "LaTeX Warning: Reference `fig:x' on page 1 undefined on input line 21.", document, 21),
        LogEntry("warning", "Package hyperref Warning: Token not allowed in a PDF string (Unicode): "
                            "removing `math shift' on input line 8.", document, 8),
    ]


# ── Figure export bookkeeping ────────────────────────────────────────────────


def test_export_spec_gives_container_figures_a_plot_area_and_room_to_grow():
    from frontend.discussion.figure_export import EXPORT_HEIGHT, EXPORT_WIDTH, export_spec
    spec = {"width": "container", "height": "container", "autosize": {"type": "fit"}, "mark": "line"}
    assert export_spec(spec) == {"width": EXPORT_WIDTH, "height": EXPORT_HEIGHT, "autosize": {"type": "pad"},
                                 "mark": "line"}
    assert spec["width"] == "container"  # the built spec is not modified
    assert export_spec({"width": 200, "facet": {}}) == {"width": 200, "facet": {}}


def test_export_spec_wraps_wide_legends_and_slants_crowded_categories():
    from frontend.discussion.figure_export import export_spec
    methods = [f"ProductDeferenceMethod{k}" for k in range(7)]
    spec = {"width": "container", "height": "container",
            "data": {"values": [{"method": m} for m in methods]},
            "layer": [{"encoding": {
                "x": {"field": "method", "type": "nominal", "axis": {"labelAngle": 0}},
                "color": {"field": "method", "scale": {"domain": methods}, "legend": {"orient": "bottom"}},
                "y": {"field": "v", "type": "quantitative", "axis": {"labelAngle": 0}}}}]}
    encoding = export_spec(spec)["layer"][0]["encoding"]
    assert 1 < encoding["color"]["legend"]["columns"] < len(methods)
    assert encoding["x"]["axis"]["labelAngle"] == -30
    assert encoding["y"]["axis"]["labelAngle"] == 0  # only category labels on x are slanted

    short = {"data": {"values": [{"method": "A"}, {"method": "B"}]}, "encoding": {
        "x": {"field": "method", "type": "nominal", "axis": {"labelAngle": 0}},
        "color": {"field": "method", "legend": {"orient": "right"}}}}
    encoding = export_spec(short)["encoding"]
    assert encoding["x"]["axis"]["labelAngle"] == 0 and "columns" not in encoding["color"]["legend"]


def test_exporter_skips_current_exports_and_reports_unreadable_figures(app, paths):
    from frontend.discussion.figure_export import FigureExporter, export_key
    from frontend.discussion.model import FigureDoc
    figure = paths.discussion / FIGURE
    broken = paths.discussion / "figs/online/broken.yaml"
    broken.write_text("plotter: nowhere\nparams: {}\n")
    exporter = FigureExporter(paths)
    latex.prepare_overlay(paths)
    jobs, errors = exporter.stale([figure, broken])
    assert [job[0] for job in jobs] == [figure]
    assert errors[0][0] == broken and "No installed plot component" in errors[0][1]

    latex.export_path(paths, figure).write_bytes(b"%PDF")
    latex.export_key_path(paths, figure).write_text(export_key(paths, FigureDoc.load(figure, paths=paths)))
    assert exporter.stale([figure]) == ([], [])
    doc = FigureDoc.load(figure, paths=paths)
    doc.set_param("color", "#000000")  # a live value is baked into the export
    doc.save()
    assert [job[0] for job in exporter.stale([figure])[0]] == [figure]

    finished = []
    exporter.finished.connect(finished.append)
    exporter.export([broken])  # only failures: no page is created
    assert wait_until(lambda: finished)
    assert finished[0][0][0] == broken and exporter.page is None


class TitlePage:
    """Stands in for the export page: like QWebEnginePage, it reports a title only when it changes."""

    def __init__(self, exporter):
        self.exporter, self.title = exporter, ""

    def runJavaScript(self, script):
        import re
        token = re.match(r'exportFigure\("([^"]+)"', script).group(1)
        title = f"done:{token}:480x300"  # every figure draws at the same size
        if title != self.title:
            self.title = title
            QTimer.singleShot(0, lambda: self.exporter._title_changed(title))

    def printToPdf(self, path, _layout):
        Path(path).write_bytes(b"%PDF")
        QTimer.singleShot(0, lambda: self.exporter._printed(path, True))


def test_exporter_draws_several_same_size_figures_in_one_export(app, paths):
    from frontend.discussion.figure_export import FigureExporter
    first = paths.discussion / FIGURE
    second = first.with_name("second_curve.yaml")
    second.write_text(first.read_text())
    latex.prepare_overlay(paths)
    exporter = FigureExporter(paths, build=lambda *_args: {"mark": "point"})
    exporter.page, exporter._page_loaded = TitlePage(exporter), True
    finished = []
    exporter.finished.connect(finished.append)
    exporter.export([first, second])
    assert wait_until(lambda: finished)
    assert finished[0] == []
    assert all(latex.export_path(paths, figure).is_file() for figure in (first, second))


# ── Builds through QProcess ──────────────────────────────────────────────────


class InstantExporter(QObject):
    """Stands in for FigureExporter: records requests and finishes at once."""

    progress = pyqtSignal(int, int)
    finished = pyqtSignal(list)

    def __init__(self, errors=()):
        super().__init__()
        self.requests, self.errors = [], list(errors)

    def export(self, figures):
        self.requests.append(list(figures))
        QTimer.singleShot(0, lambda: self.finished.emit(self.errors))

    def cancel(self):
        pass


FAKE_TEX = """
import pathlib, shutil, sys
name = pathlib.Path(sys.argv[-1]).stem
shutil.copy(sys.argv[1], name + ".pdf")
pathlib.Path(name + ".log").write_text("./" + name + ".tex:3: Undefined control sequence.\\n")
print("fake tex ran")
sys.exit(int(sys.argv[2]))
"""


def blank_pdf(path):
    from PyQt6.QtGui import QPageSize, QPainter, QPdfWriter
    writer = QPdfWriter(str(path))
    writer.setPageSize(QPageSize(QPageSize.PageSizeId.A6))
    painter = QPainter(writer)
    painter.drawText(100, 100, "Hello")
    painter.end()
    return path


def fake_plan(monkeypatch, tmp_path, exit_code=0):
    script = tmp_path / "fake_tex.py"
    script.write_text(FAKE_TEX)
    pdf = blank_pdf(tmp_path / "blank.pdf")

    def plan(paths, document, source):
        return latex.BuildPlan("pdflatex", ((sys.executable, str(script), str(pdf), str(exit_code),
                                             Path(document).name),),
                               latex.overlay_path(paths, document).parent, "")
    monkeypatch.setattr(latex, "build_plan", plan)


def test_latex_build_exports_references_runs_tex_and_parses_the_log(app, paths, tmp_path, monkeypatch):
    from frontend.discussion.document_view import LatexBuild
    fake_plan(monkeypatch, tmp_path, exit_code=1)
    document = latex.create_document(paths, "figs/online", "report")
    exporter = InstantExporter(errors=[(paths.discussion / FIGURE, "component failed")])
    build = LatexBuild(paths, exporter=exporter)
    results, statuses = [], []
    build.finished.connect(results.append)
    build.status.connect(statuses.append)
    build.start(document, document.read_text())
    assert build.running
    assert wait_until(lambda: results, timeout=30)
    result = results[0]
    assert exporter.requests == [[paths.discussion / FIGURE]]
    assert statuses[-1] == "Compiling with pdflatex…"
    assert result.pdf == latex.output_pdf(paths, document) and result.exit_code == 1
    assert "fake tex ran" in result.log
    figure_line = document.read_text().splitlines().index("  \\includegraphics[width=\\linewidth]{fixture_curve}") + 1
    assert result.entries == [
        LogEntry("error", "Figure fixture_curve: component failed", document, figure_line),
        LogEntry("error", "Undefined control sequence.", document, 3),
    ]
    assert result.errors == 2 and not build.running


def test_latex_build_reports_setup_errors_without_running(app, paths, monkeypatch):
    from frontend.discussion.document_view import LatexBuild

    def missing(*_args):
        raise DocumentError(latex.NO_TEX)
    monkeypatch.setattr(latex, "build_plan", missing)
    document = latex.create_document(paths, "", "report")
    exporter = InstantExporter()
    build = LatexBuild(paths, exporter=exporter)
    results = []
    build.finished.connect(results.append)
    build.start(document, "")
    assert wait_until(lambda: results)
    assert results[0].pdf is None and results[0].entries == [LogEntry("error", latex.NO_TEX)]
    assert exporter.requests == []


# ── Tree and panel ───────────────────────────────────────────────────────────


def item_texts(tree, parent=None):
    parent = parent or tree.tree.invisibleRootItem()
    return [parent.child(i).text(0) for i in range(parent.childCount())]


def test_tree_lists_documents_at_every_level_and_creates_them(app, paths):
    from frontend.discussion.tree import DiscussionTree
    latex.create_document(paths, "", "report")
    latex.create_document(paths, "other", "presentation")  # a group without figures
    tree = DiscussionTree(paths)
    assert item_texts(tree) == ["figs", "other", "report"]
    assert item_texts(tree, tree._find("other")) == ["presentation"]
    tree.tree.setCurrentItem(tree._find("figs/online"))
    assert tree.selected_node() == "figs/online"
    selected = []
    tree.document_selected.connect(selected.append)
    path = tree.add_document(tree.selected_node(), "report")
    assert tree.selected_document() == path and selected[-1] == path
    assert tree.selected_figure() is None and tree.selected_node() == "figs/online"
    menu = tree.build_context_menu(tree.tree.currentItem())
    assert [a.text() for a in menu.actions()] == ["Rename…", "Duplicate", "Copy Theta Link", "", "Delete…"]
    copy = tree.duplicate_figure(path)
    assert copy.name == "report_copy.tex" and tree.selected_document() == copy
    tree.delete_figure(copy)
    assert not copy.exists() and path.exists()


class RecordingBuild(QObject):
    status = pyqtSignal(str)
    finished = pyqtSignal(object)

    def __init__(self):
        super().__init__()
        self.started, self.running = [], False

    def start(self, document, source):
        self.started.append((document, source))
        self.running = True

    def cancel(self):
        self.running = False


class QuietView(QWidget):
    """The figure pane, which these tests do not exercise."""

    image_ready = pyqtSignal(object)

    def __getattr__(self, name):
        return lambda *args, **kwargs: None


@pytest.fixture
def panel(app, paths, monkeypatch):
    from frontend.discussion import panel as panel_module
    monkeypatch.setattr(panel_module, "FigureView", QuietView)
    panel = panel_module.DiscussionPanel(paths, document_build=RecordingBuild())
    yield panel
    panel.shutdown()
    panel.deleteLater()
    app.processEvents()


def test_selecting_a_document_shows_source_and_preview_in_place_of_the_figure(panel, paths):
    path = panel.tree.add_document("figs/online", "report")
    page = panel.document_page
    assert panel.document_stack.currentWidget() is page and page.path == path
    assert panel.title.text() == "figs / online / report"
    assert page.editor.toPlainText() == path.read_text()
    assert page.source_box.title_label.text() == "report"
    assert "Recompile to render" in page.preview.message_label.text()
    assert page.status_label.text() == "Not compiled yet"
    assert not page.tools["save_pdf"].isEnabled() and page.tools["compile"].isEnabled()

    from PyQt6.QtTest import QTest

    panel.resize(1000, 700)
    panel.show()
    tree = panel.tree.tree
    tabs = panel.document_tabs
    assert tabs.isHidden()
    figure = paths.discussion / FIGURE
    pos = tree.visualItemRect(panel.tree._find(figure)).center()
    QTest.mouseClick(tree.viewport(), Qt.MouseButton.LeftButton, pos=pos)
    assert tabs.keys() == [figure] and tabs.isHidden()
    QTest.mouseDClick(tree.viewport(), Qt.MouseButton.LeftButton, pos=pos)
    assert panel.body_stack.currentIndex() == panel.FIGURE_BODY
    assert tabs.keys() == [path, figure] and not tabs.isHidden()
    tabs.bar.setCurrentIndex(0)
    assert panel.document_page is page
    assert panel.tree.selected_document() == path
    panel.tree.tree.setCurrentItem(panel.tree._find("figs"))
    assert panel.body_stack.currentIndex() == panel.FIGURE_BODY
    assert tabs.current_key is None
    tabs.bar.tabBarClicked.emit(0)
    assert tabs.current_key == path and panel.document_page is page
    assert panel.close_current_tab()
    assert tabs.keys() == [figure] and tabs.isHidden()
    assert panel.body_stack.currentIndex() == panel.FIGURE_BODY


def test_source_autosaves_and_save_compiles(panel, paths):
    path = panel.tree.add_document("", "report")
    page = panel.document_page
    assert panel.title.text() == "report"
    page.editor.setPlainText("\\documentclass{article}\n")
    assert path.read_text() != "\\documentclass{article}\n"
    assert wait_until(lambda: path.read_text() == "\\documentclass{article}\n", timeout=3)
    page.editor.moveCursor(page.editor.textCursor().MoveOperation.End)
    page.editor.insertPlainText("% more")
    assert panel.save_and_compile()
    assert path.read_text().endswith("% more") and page.build.started == [(path, path.read_text())]
    assert page.tools["compile"].toolTip() == "Stop compiling"
    page.compile()  # a second press stops the build
    assert not page.build.running and page.status_label.text() == "Stopped"

    panel.tree.select_figure(paths.discussion / FIGURE)
    assert not panel.save_and_compile()


def test_document_split_switches_layout_without_reloading_source(panel, app):
    panel.resize(1200, 800)
    panel.show()
    panel.tree.add_document("", "report")
    page = panel.document_page
    app.processEvents()
    page.editor.insertPlainText("% unsaved edit\n")
    button = page.tools["split"]
    assert page.splitter.count() == 2
    assert page.splitter.orientation() == Qt.Orientation.Horizontal
    page.splitter.setSizes([300, 500])
    writing_sizes = page.splitter.sizes()

    button.click()
    assert page.splitter.orientation() == Qt.Orientation.Vertical
    assert page.splitter.widget(0) is page.preview_pane
    preview, source = page.splitter.sizes()
    assert preview > source > 0
    assert button.accessibleName() == "Writing layout (side by side)"
    assert not button.icon().isNull()

    button.click()
    assert page.splitter.orientation() == Qt.Orientation.Horizontal
    assert page.splitter.widget(1) is page.preview_pane
    assert page.splitter.sizes() == writing_sizes
    assert page.editor.toPlainText().startswith("% unsaved edit\n")
    assert page.build.started == []


def test_pdf_fullscreen_moves_the_live_preview_and_restores_it(panel, paths, app):
    from PyQt6.QtTest import QTest

    panel.resize(1200, 800)
    panel.show()
    path = panel.tree.add_document("", "report")
    page = panel.document_page
    fullscreen = page.tools["fullscreen"]
    assert not fullscreen.isEnabled()

    pdf = latex.output_pdf(paths, path)
    pdf.parent.mkdir(parents=True, exist_ok=True)
    blank_pdf(pdf)
    page.open(path)
    app.processEvents()
    page.tools["split"].click()
    sizes = page.splitter.sizes()
    assert fullscreen.isEnabled()

    fullscreen.click()
    app.processEvents()
    dialog = page.preview_box.window()
    assert dialog.isVisible() and dialog.isFullScreen()
    assert page.preview.has_pdf()
    assert fullscreen.accessibleName() == "Exit fullscreen (Esc)"
    page.tools["zoom_in"].click()
    zoom = page.preview.view.zoomFactor()

    QTest.keyClick(dialog, Qt.Key.Key_Escape)
    app.processEvents()
    assert page.splitter.widget(0) is page.preview_pane
    assert page.splitter.orientation() == Qt.Orientation.Vertical
    assert page.splitter.sizes() == sizes
    assert page.preview.view.zoomFactor() == zoom
    assert page.preview.isVisible()

    fullscreen.click()
    fullscreen.click()
    assert page.splitter.widget(0) is page.preview_pane


def test_build_results_show_the_pdf_and_link_problems_to_lines(panel, paths):
    from PyQt6.QtWidgets import QDialog, QListWidget, QPlainTextEdit, QTabWidget

    from frontend.discussion.document_view import BuildResult
    path = panel.tree.add_document("figs/online", "report")
    page = panel.document_page
    pdf = latex.output_pdf(paths, path)
    pdf.parent.mkdir(parents=True, exist_ok=True)
    blank_pdf(pdf)
    other = paths.discussion / "figs/online/notes.tex"
    other.write_text("a\nb\nc\nd\n")
    panel.tree.populate()  # lists notes.tex
    page.build.finished.emit(BuildResult(path, pdf, [
        LogEntry("error", "Undefined control sequence.", path, 5),
        LogEntry("warning", "Citation undefined", path, 7),
        LogEntry("error", "Missing $ inserted.", other, 4)], "raw log text", "pdflatex", 1))
    assert page.preview.has_pdf() and page.preview.page_count() == 1
    assert page.status_label.text() == "Compiled with 2 errors"
    assert page.editor.problems == {5: "error", 7: "warning"}
    assert page.tools["save_pdf"].isEnabled()
    assert page.findChild(QDialog) is None

    diagnostics = page.tools["diagnostics"]
    diagnostics.click()
    dialog = page.findChild(QDialog)
    problems = dialog.findChild(QListWidget)
    assert [problems.item(i).text() for i in range(problems.count())] == [
        "Error · line 5 — Undefined control sequence.", "Warning · line 7 — Citation undefined",
        "Error · notes.tex:4 — Missing $ inserted."]
    tabs = dialog.findChild(QTabWidget)
    tabs.setCurrentIndex(1)
    assert isinstance(tabs.currentWidget(), QPlainTextEdit)
    assert tabs.currentWidget().toPlainText() == "raw log text"
    tabs.setCurrentIndex(0)
    problems.itemClicked.emit(problems.item(0))
    assert page.editor.textCursor().blockNumber() == 4

    # A document's problem in another file opens that file at the line.
    diagnostics.click()
    dialog = next(dialog for dialog in page.findChildren(QDialog) if dialog.isVisible())
    problems = dialog.findChild(QListWidget)
    problems.itemActivated.emit(problems.item(2))
    assert panel.document_page.path == other and panel.document_page.editor.textCursor().blockNumber() == 3

    # Reopening shows the last PDF without compiling.
    panel.tree.select_document(path)
    assert page.preview.has_pdf() and page.status_label.text().startswith("Compiled ")
    assert page.build.started == []


def test_document_title_renames_and_insert_offers_figures(panel, paths):
    path = panel.tree.add_document("figs/online", "report")
    page = panel.document_page
    model.create_figure(paths, "other/solo", "fixture_curve")
    assert page.figure_choices() == ["fixture_curve", "../../other/solo/fixture_curve"]
    page.editor.moveCursor(page.editor.textCursor().MoveOperation.End)
    page.insert_figure("../../other/solo/fixture_curve")
    assert page.editor.toPlainText().endswith("\\includegraphics[width=\\linewidth]{../../other/solo/fixture_curve}")

    page.source_box.start_rename()
    editor = page.source_box.name_editor
    editor.setText("fixture_curve")
    editor.editingFinished.emit()
    assert page.source_box.name_editor is editor and "already exists" in editor.toolTip()
    editor.setText("paper")
    editor.editingFinished.emit()
    renamed = path.with_name("paper.tex")
    assert renamed.is_file() and not path.exists()
    assert page.path == renamed and panel.tree.selected_document() == renamed
    assert panel.document_tabs.keys() == [renamed]
    assert renamed.read_text().endswith("{../../other/solo/fixture_curve}")  # pending text was saved first
    panel.start_rename(renamed)  # F2 and the context menu reuse the title editor
    assert page.source_box.name_editor is not None
