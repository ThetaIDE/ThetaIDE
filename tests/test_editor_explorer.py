"""Native filesystem exploration: hierarchy, ownership, live updates and selection."""

import os
import time
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PyQt6.QtCore import QFile, QPoint, Qt
from PyQt6.QtGui import QColor, QPalette
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QMenu, QMessageBox, QSplitter, QTreeView, QTreeWidget, QTreeWidgetItem, QWidget

from frontend.theme import BUILTINS, stylesheet
from src.plugins.app.bundled.text_editor.explorer import FileExplorer
from src.app.workspace import workspace_layout

_app = None


def wait_for(predicate):
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        QApplication.processEvents()
        if predicate():
            return
        QTest.qWait(10)
    assert predicate()


@pytest.fixture
def explorer():
    global _app
    if QApplication.instance() is None:
        QApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts, True)
    _app = QApplication.instance() or QApplication([])
    widget = FileExplorer()
    widget.resize(280, 620)
    widget.show()
    yield widget
    widget.close()
    widget.deleteLater()
    QApplication.processEvents()


def index_for(explorer, path, related=False):
    proxy = explorer.related_filter if related else explorer.source_filter
    return proxy.mapFromSource(explorer.file_model.index(str(path)))


def test_editor_tree_rows_use_the_shared_file_tree_theme(explorer, tmp_path):
    root = tmp_path / "source"
    root.mkdir()
    source = root / "source.py"
    related = tmp_path / "profile.yaml"
    for path in (source, related):
        path.touch()
    explorer.open_root(root, [related])
    wait_for(lambda: index_for(explorer, source).isValid() and index_for(explorer, related, True).isValid())

    reference = QTreeWidget()
    reference.setHeaderHidden(True)
    row = QTreeWidgetItem(reference, ["source.py"])
    row.setIcon(0, index_for(explorer, source).data(Qt.ItemDataRole.DecorationRole))
    reference.show()
    original = _app.styleSheet()
    try:
        for name in ("Gruvbox Dark", "Gruvbox Light"):
            theme = BUILTINS[name]
            _app.setStyleSheet(stylesheet(theme))
            QApplication.processEvents()
            for tree, index in ((explorer.source_tree, index_for(explorer, source)),
                                (explorer.related_tree, index_for(explorer, related, True))):
                assert tree.palette().color(QPalette.ColorRole.Base) == QColor(theme["colors"]["panel"])
                assert tree.visualRect(index).height() == reference.visualItemRect(row).height()
    finally:
        reference.close()
        _app.setStyleSheet(original)


def test_narrow_editor_sidebar_keeps_toolbar_buttons_separate(explorer):
    splitter = QSplitter()
    splitter.addWidget(explorer)
    splitter.addWidget(QWidget())
    splitter.resize(1050, 620)
    splitter.setSizes([260, 790])
    splitter.show()
    QApplication.processEvents()
    try:
        assert explorer.header_widget.width() >= explorer.header_layout.minimumSize().width()
    finally:
        explorer.setParent(None)
        splitter.close()


def test_native_hierarchy_and_lazy_live_filesystem_updates(explorer, tmp_path, monkeypatch):
    root = tmp_path / "component"
    folder = root / "agents"
    folder.mkdir(parents=True)
    file = folder / "model.py"
    file.write_text("value = 1\n")
    cache = root / "__pycache__"
    cache.mkdir()
    (cache / "model.pyc").write_bytes(b"cache")
    metadata = root / ".theta_component.json"
    metadata.write_text("{}")
    def forbid_scan(*args, **kwargs):
        pytest.fail("Explorer must leave directory traversal to QFileSystemModel")
    monkeypatch.setattr(Path, "rglob", forbid_scan)
    explorer.open_root(root)
    assert isinstance(explorer.source_tree, QTreeView)
    explorer.reveal(file)
    wait_for(lambda: index_for(explorer, file).isValid())
    assert index_for(explorer, file).parent() == index_for(explorer, folder)
    assert explorer.source_tree.isExpanded(index_for(explorer, folder))
    assert not index_for(explorer, cache).isValid()
    wait_for(lambda: index_for(explorer, metadata).isValid())
    assert explorer.source_tree.isColumnHidden(1)
    assert explorer.file_model.isReadOnly()
    added = folder / "added.py"
    added.write_text("added = True")
    wait_for(lambda: index_for(explorer, added).isValid())
    added.unlink()
    wait_for(lambda: not index_for(explorer, added).isValid())


def test_delete_targets_the_active_section_and_preserves_managed_items(explorer, tmp_path, monkeypatch):
    root = tmp_path / "source"
    root.mkdir()
    normal = root / "normal.py"
    normal.touch()
    managed = root / "packages"
    managed.mkdir()
    related = tmp_path / "profiles" / "related.yaml"
    related.parent.mkdir()
    related.touch()
    explorer.open_root(root, [related])
    trashed, warnings = [], []

    def move_to_trash(name):
        trashed.append(Path(name))
        return True, ""

    monkeypatch.setattr(explorer, "is_managed", lambda path, *, include_descendants: path == managed and include_descendants)
    monkeypatch.setattr(QFile, "moveToTrash", move_to_trash)
    monkeypatch.setattr(QMessageBox, "question", lambda *args: QMessageBox.StandardButton.Yes)
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: warnings.append(args[-1]))

    explorer.reveal(normal)
    wait_for(explorer.btn_delete.isEnabled)
    explorer.btn_delete.click()
    explorer.reveal(managed)
    wait_for(lambda: explorer.source_tree.currentIndex() == index_for(explorer, managed))
    QTest.keyClick(explorer.source_tree, Qt.Key.Key_Delete)
    assert warnings and trashed == [normal]

    explorer.reveal(related)
    wait_for(lambda: explorer.related_tree.currentIndex().isValid())
    monkeypatch.setattr(QMenu, "exec", lambda menu, _pos: menu.actions()[-1].trigger())
    tree = explorer.related_tree
    tree.customContextMenuRequested.emit(tree.visualRect(tree.currentIndex()).center())
    assert trashed == [normal, related]


def test_related_paths_are_scoped_and_activate_actual_files(explorer, tmp_path):
    root = tmp_path / workspace_layout("components", "fork")
    root.mkdir(parents=True)
    source = root / "model.py"
    source.write_text("value = 1")
    config = tmp_path / workspace_layout("profiles", "model/fork.yaml")
    config.parent.mkdir(parents=True)
    config.write_text("architecture: fork")
    unrelated = config.with_name("unrelated.yaml")
    unrelated.write_text("architecture: other")
    asset = tmp_path / "plot/fork/routing.py"
    asset.parent.mkdir(parents=True)
    asset.write_text("# owned plot")
    explorer.open_root(root, [config, asset])
    assert explorer.root_label.text() == "fork"
    assert explorer.root_label.toolTip() == str(root)
    assert not explorer.related_section.isHidden()
    explorer.reveal(config)
    wait_for(lambda: index_for(explorer, config, True).isValid())
    assert not index_for(explorer, unrelated, True).isValid()
    selected = []
    explorer.fileActivated.connect(selected.append)
    explorer.related_tree.activated.emit(index_for(explorer, config, True))
    assert selected == [config]
    explorer.reveal(source)
    wait_for(lambda: explorer.source_tree.currentIndex() == index_for(explorer, source))
    assert not explorer.related_tree.selectionModel().hasSelection()
    explorer.open_root(root)
    assert explorer.related_section.isHidden()


def test_collapse_and_root_switch_do_not_open_files(explorer, tmp_path):
    first, second = tmp_path / "first", tmp_path / "second"
    (first / "nested").mkdir(parents=True)
    second.mkdir()
    path = first / "nested/file.txt"
    path.write_text("text")
    opened = []
    explorer.fileActivated.connect(opened.append)
    explorer.open_root(first)
    explorer.reveal(path)
    wait_for(lambda: explorer.source_tree.currentIndex() == index_for(explorer, path))
    explorer.collapse_button.click()
    assert not explorer.source_tree.isExpanded(index_for(explorer, path.parent))
    explorer.open_root(second)
    assert explorer.file_model.filePath(explorer.source_filter.mapToSource(explorer.source_tree.rootIndex())) == str(second)
    assert opened == []
    assert explorer.source_tree.editTriggers() == QTreeView.EditTrigger.NoEditTriggers


def test_folder_rows_and_arrows_toggle_once_and_files_open(explorer, tmp_path):
    folder = tmp_path / "nested"
    folder.mkdir()
    file = folder / "model.py"
    file.write_text("value = 1")
    opened = []
    explorer.fileActivated.connect(opened.append)
    explorer.open_root(tmp_path)
    tree = explorer.source_tree
    wait_for(lambda: index_for(explorer, folder).isValid())
    QTest.mouseClick(tree.viewport(), Qt.MouseButton.LeftButton,
                     pos=tree.visualRect(index_for(explorer, folder)).center())
    wait_for(lambda: tree.isExpanded(index_for(explorer, folder)) and index_for(explorer, file).isValid())
    assert opened == []
    # The native disclosure arrow must not also run the row click toggle.
    rect = tree.visualRect(index_for(explorer, folder))
    arrow = QPoint(rect.left() - tree.indentation() // 2, rect.center().y())
    QTest.mouseClick(tree.viewport(), Qt.MouseButton.LeftButton, pos=arrow)
    assert not tree.isExpanded(index_for(explorer, folder))
    QTest.mouseClick(tree.viewport(), Qt.MouseButton.LeftButton, pos=arrow)
    assert tree.isExpanded(index_for(explorer, folder))
    QTest.mouseClick(tree.viewport(), Qt.MouseButton.LeftButton, pos=tree.visualRect(index_for(explorer, file)).center())
    assert opened == [file]
    tree.setCurrentIndex(index_for(explorer, folder))
    QTest.keyClick(tree, Qt.Key.Key_Left)
    assert not tree.isExpanded(index_for(explorer, folder))
    QTest.keyClick(tree, Qt.Key.Key_Right)
    assert tree.isExpanded(index_for(explorer, folder))


def test_folders_sort_first_and_all_entries_have_icons(explorer, tmp_path):
    root = tmp_path / "tree"
    root.mkdir()
    for name in ("z_folder", "B_folder"):
        (root / name).mkdir()
    for name in ("a.py", "Z.py", "B.py"):
        (root / name).write_text("# file")
    explorer.open_root(root)
    model = explorer.source_filter
    wait_for(lambda: model.rowCount(explorer.source_tree.rootIndex()) == 5)
    root = explorer.source_tree.rootIndex()
    entries = [model.index(row, 0, root) for row in range(5)]
    assert [index.data() for index in entries] == ["B_folder", "z_folder", "a.py", "B.py", "Z.py"]
    assert all(not index.data(Qt.ItemDataRole.DecorationRole).isNull() for index in entries)


def test_double_click_folder_and_parent_navigation(explorer, tmp_path):
    folder = tmp_path / "nested"
    folder.mkdir()
    (folder / "file.py").write_text("pass")
    related = tmp_path.parent / (tmp_path.name + "-related.txt")
    explorer.open_root(tmp_path, [related])
    wait_for(lambda: index_for(explorer, folder).isValid())
    index = index_for(explorer, folder)
    QTest.mouseClick(explorer.source_tree.viewport(), Qt.MouseButton.LeftButton,
                     pos=explorer.source_tree.visualRect(index).center())
    QTest.mouseDClick(explorer.source_tree.viewport(), Qt.MouseButton.LeftButton,
                      pos=explorer.source_tree.visualRect(index).center())
    wait_for(lambda: explorer.root == folder)
    assert explorer._related_paths == (related,)
    explorer.up_button.click()
    assert explorer.root == tmp_path
    assert explorer._related_paths == (related,)
    explorer.up_button.click()
    assert explorer.root == tmp_path.parent
    assert explorer.related_section.isHidden()

def test_date_sort_uses_unopened_descendants_and_updates_after_save(explorer, tmp_path):
    root = tmp_path / "tree"
    root.mkdir()
    first, second = root / "alpha", root / "zeta"
    deep = second / "one" / "two"
    first.mkdir()
    deep.mkdir(parents=True)
    old = first / "old.txt"
    newer = deep / "newer.txt"
    top_file = root / "top.txt"
    for path in (old, newer, top_file):
        path.touch()
    stamp = time.time() + 60
    for path in (first, second, deep.parent, deep, old):
        os.utime(path, (stamp, stamp))
    os.utime(newer, (stamp + 10, stamp + 10))
    explorer.open_root(root)
    tree = explorer.source_tree
    wait_for(lambda: index_for(explorer, first).isValid())
    menu = explorer.btn_sort.findChild(QMenu)
    actions = {action.text(): action for action in menu.actions()}
    actions["Last updated"].trigger()
    wait_for(lambda: tree.model().index(0, 0, tree.rootIndex()).data() == "zeta")
    assert not tree.isExpanded(index_for(explorer, second))
    assert tree.model().index(2, 0, tree.rootIndex()).data() == "top.txt"

    old.write_text("saved")
    os.utime(old, (stamp + 20, stamp + 20))
    explorer.path_changed(old)
    wait_for(lambda: tree.model().index(0, 0, tree.rootIndex()).data() == "alpha")
    actions["Default"].trigger()
    assert tree.model().index(0, 0, tree.rootIndex()).data() == "alpha"

def test_expansion_follows_lazy_single_folders_and_stops_at_a_fork(explorer, tmp_path):
    first = tmp_path / "top"
    second = first / "only"
    fork = second / "fork"
    for name in ("left", "right"):
        leaf = fork / name
        leaf.mkdir(parents=True)
        (leaf / "file.txt").touch()
    (first / "sibling.txt").touch()
    explorer.open_root(tmp_path)
    tree = explorer.source_tree
    wait_for(lambda: index_for(explorer, first).isValid())
    QTest.mouseClick(tree.viewport(), Qt.MouseButton.LeftButton,
                     pos=tree.visualRect(index_for(explorer, first)).center())
    wait_for(lambda: tree.isExpanded(index_for(explorer, fork)) and index_for(explorer, fork / "left").isValid())
    assert tree.isExpanded(index_for(explorer, second))
    assert not tree.isExpanded(index_for(explorer, fork / "left"))
    assert not tree.isExpanded(index_for(explorer, fork / "right"))
