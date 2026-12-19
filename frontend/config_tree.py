"""Tree widget for the workspace config root and package profiles."""
import json
import shutil
from pathlib import Path

import yaml
from PyQt6.QtCore import Qt, pyqtProperty, pyqtSignal
from PyQt6.QtGui import QIcon
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QStyle,
    QToolButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from src.app.components.yaml_edit import edit_yaml
from src.app.core.provider_discovery import provider_discovery_snapshot
from src.app.services.file_activity import NO_ACTIVITY, directory_activity, invalidate_activity, latest, path_activity
from src.app.services.knowledge_archive import ArchiveMove, copy_entry, move_entry

from .config_model import (
    ConfigTree,
    default_method_model,
    deletion_blocked_reason,
    experiment_yaml,
    group_base_yaml,
    is_group_defaults_path,
    rename_experiment_text,
    unique_method_name,
)
from .sidetabs import svg_icon
from .tree_tools import (
    TOOL_ICON_COLORS,
    DraggableToolButton,
    FileTreeItem,
    FileTreeWidget,
    GroupItemDelegate,
    TreeHeaderWidget,
    folder_icon,
    group_heading_font,
    refresh_tool_icons,
    style_tool_button,
)
from .widgets import label
from src.app.workspace import workspace_layout

TREE_GEAR_COLORS = {
    (QIcon.Mode.Normal, QIcon.State.Off): "secondary",
    (QIcon.Mode.Active, QIcon.State.Off): "accent",
    (QIcon.Mode.Selected, QIcon.State.Off): "text",
    (QIcon.Mode.Disabled, QIcon.State.Off): "disabled",
    (QIcon.Mode.Normal, QIcon.State.On): "accent",
    (QIcon.Mode.Active, QIcon.State.On): "accent",
    (QIcon.Mode.Selected, QIcon.State.On): "accent",
}

CATEGORY_ICONS = {
    "agent": "backend",
    "model": "components",
    "env": "monitor",
    "data": "storage",
    "eval": "results",
    "plot": "plots",
    "plots": "plots",
    "datamodule": "storage",
    "evaluator": "results",
    "plotter": "plots",
    "paradigms": "hotkeys",
    "site": "storage",
    "hydra": "gear",
    "sweeper": "gear",
    "hydra/sweeper": "gear",
    "methods": "components",
    "workflow": "workflow",
}


class InlineGroupEditor(QLineEdit):
    escape_pressed = pyqtSignal()
    lost_focus_empty = pyqtSignal()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self.escape_pressed.emit()
            return
        super().keyPressEvent(event)

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        if not self.text().strip():
            self.lost_focus_empty.emit()


class ComponentConfigTree(QTreeWidget):
    """Tree that moves component YAMLs on disk when users drag them to folders."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.move_handler = None
        self.move_many_handler = None
        self.last_click_button = Qt.MouseButton.LeftButton
        self._compact_typography = False

    @pyqtProperty(bool)
    def compactTypography(self):
        return self._compact_typography

    @compactTypography.setter
    def compactTypography(self, enabled):
        if enabled != self._compact_typography:
            self._compact_typography = enabled
            self.scheduleDelayedItemsLayout()
            self.viewport().update()

    def mouseReleaseEvent(self, event):
        # itemClicked does not say which button clicked; middle-click opens a new tab.
        self.last_click_button = event.button()
        super().mouseReleaseEvent(event)

    def _dragged_yamls(self):
        items = self.selectedItems()
        data = [item.data(0, Qt.ItemDataRole.UserRole) for item in items]
        return data if data and all(entry and entry.get("type") == "file"
            and Path(entry.get("rel_path", "")).suffix.lower() in (".yaml", ".yml")
            for entry in data) else []

    def _dragged_yaml(self):
        sources = self._dragged_yamls()
        return sources[0] if sources else None

    def _valid_drop_target(self, event):
        source = self._dragged_yaml()
        target_item = self.itemAt(event.position().toPoint())
        target = target_item.data(0, Qt.ItemDataRole.UserRole) if target_item else None
        if not source or not target or target.get("type") != "dir":
            return None
        src_category = Path(source["rel_path"]).parts[0]
        dst_category = Path(target.get("rel_path", "")).parts[0] if target.get("rel_path") else ""
        return target if all(Path(entry["rel_path"]).parts[0] == dst_category
                             for entry in self._dragged_yamls()) else None

    def dragEnterEvent(self, event):
        if event.source() is self and self._dragged_yaml():
            event.setDropAction(Qt.DropAction.MoveAction)
            event.accept()
            return
        event.ignore()

    def dragMoveEvent(self, event):
        if event.source() is self and self._valid_drop_target(event):
            event.setDropAction(Qt.DropAction.MoveAction)
            event.accept()
            return
        event.ignore()

    def dropEvent(self, event):
        target = self._valid_drop_target(event) if event.source() is self else None
        source = self._dragged_yaml()
        if not target or not source or not (self.move_handler or self.move_many_handler):
            event.ignore()
            return
        if self.move_many_handler:
            new_rel, error = self.move_many_handler(
                [entry["rel_path"] for entry in self._dragged_yamls()], target["rel_path"])
        else:
            new_rel, error = self.move_handler(source["rel_path"], target["rel_path"] )
        if error:
            event.ignore()
            return
        event.setDropAction(Qt.DropAction.MoveAction)
        event.accept()


class NewExperimentDialog(QDialog):
    """Group, name, and - only for a group that does not exist yet - the paradigm
    and environment its _base.yaml will bind.

    One form rather than a chain of prompts, so the paradigm and environment
    rows can appear and re-filter as the group name is typed.
    """

    def __init__(self, tree, groups, group=None, parent=None):
        super().__init__(parent)
        self.tree = tree
        self.setWindowTitle("New Experiment")
        self.setMinimumWidth(420)

        form = QFormLayout()
        form.setVerticalSpacing(10)

        self.group = QComboBox()
        self.group.setEditable(True)
        self.group.addItems(groups)
        if group:
            self.group.setCurrentText(group)
            self.group.setEnabled(False)
        form.addRow("Group", self.group)

        self.name = QLineEdit("new_experiment")
        form.addRow("Experiment name", self.name)

        self.paradigm = QComboBox()
        self.paradigm.addItems(sorted(tree.paradigms) if tree else [])
        form.addRow("Paradigm", self.paradigm)

        self.env = QComboBox()
        form.addRow("Environment", self.env)

        self.hint = label("", "muted")
        self.hint.setWordWrap(True)
        form.addRow("", self.hint)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(buttons)

        self.group.currentTextChanged.connect(self._group_changed)
        self.paradigm.currentTextChanged.connect(self._paradigm_changed)
        self._group_changed(self.group.currentText())

    def _group_changed(self, name):
        """A known group already fixes paradigm and env; a new one must choose."""
        known = bool(self.tree) and self.tree.group(name.strip()).has_base
        self.paradigm.setEnabled(not known)
        self.env.setEnabled(not known)
        if known:
            group = self.tree.group(name.strip())
            self.hint.setText(f"Inherits {group.paradigm or 'defaults'} / {group.env or 'env'} from {name}/_base.yaml")
            if group.paradigm:
                self.paradigm.setCurrentText(group.paradigm)
            self._paradigm_changed(self.paradigm.currentText())
            if group.env:
                self.env.setCurrentText(group.env)
        else:
            self.hint.setText(f"'{name}' is new — a _base.yaml will be written binding these.")
            self._paradigm_changed(self.paradigm.currentText())

    def _paradigm_changed(self, paradigm):
        if not self.tree or paradigm not in self.tree.paradigms:
            return
        current = self.env.currentText()
        self.env.clear()
        self.env.addItems([
            e.name for e in self.tree.environments_for(paradigm)
            if isinstance(e.name, str) and e.name.strip() and not e.name.strip().endswith(("/", "\\"))
        ])
        if current:
            self.env.setCurrentText(current)

    def values(self):
        return (self.group.currentText().strip(), self.name.text().strip(),
                self.paradigm.currentText(), self.env.currentText())


class ComponentDeleteDialog(QDialog):
    """Dialog displayed when a user deletes a folder or file belonging to a Hub component."""

    def __init__(self, rel_path: str, comp_name: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Uninstall Component?")
        self.setFixedWidth(460)
        self.choice = "cancel"

        layout = QVBoxLayout(self)
        layout.setSpacing(14)
        layout.setContentsMargins(20, 20, 20, 20)

        title = QLabel(f"Managed Hub Component: {comp_name}")
        title.setStyleSheet("font-size: 15px; font-weight: bold; color: #ebdbb2;")
        layout.addWidget(title)

        desc = QLabel(
            f"<b>'{rel_path}'</b> is managed by Theta Hub (<b>{comp_name}</b>).<br><br>"
            f"Uninstalling removes the package and its default profiles. Your own config files, "
            f"including overrides of its profiles, are kept. You can also delete only this folder."
        )
        desc.setWordWrap(True)
        desc.setStyleSheet("color: #a89984; font-size: 12px; line-height: 1.4;")
        layout.addWidget(desc)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(8)

        btn_cancel = QPushButton("Cancel")
        btn_cancel.clicked.connect(self._on_cancel)
        btn_row.addWidget(btn_cancel)

        btn_row.addStretch()

        btn_delete_only = QPushButton("Delete Folder Only")
        btn_delete_only.setToolTip("Deletes only this folder from disk without uninstalling the component source code")
        btn_delete_only.clicked.connect(self._on_delete_only)
        btn_row.addWidget(btn_delete_only)

        btn_uninstall = QPushButton("Uninstall Completely")
        btn_uninstall.setStyleSheet("background-color: #cc241d; color: #ebdbb2; font-weight: bold;")
        btn_uninstall.setToolTip("Uninstalls the component and hides its configurations until reinstall")
        btn_uninstall.clicked.connect(self._on_uninstall)
        btn_row.addWidget(btn_uninstall)

        layout.addLayout(btn_row)

    def _on_cancel(self):
        self.choice = "cancel"
        self.reject()

    def _on_delete_only(self):
        self.choice = "delete_only"
        self.accept()

    def _on_uninstall(self):
        self.choice = "uninstall"
        self.accept()


def find_config_root():
    """Return the selected workspace's active configuration directory."""
    from src.app.workspace import WorkspacePaths
    return WorkspacePaths.for_process().config


class ConfigTreeWidget(FileTreeWidget):
    """File tree over the workspace config tree and package profiles that allows selecting, duplicating,

    and creating experiments in groups.
    """
    file_selected = pyqtSignal(object, str)         # (Path, rel_path) - open in the active tab
    file_open_requested = pyqtSignal(object, str, str)  # (Path, rel_path, "tab" | "split")
    file_deleted = pyqtSignal(str)           # (rel_path)
    dir_deleted = pyqtSignal(str)            # (rel_path)
    dir_renamed = pyqtSignal(str, str)       # (old_rel, new_rel)
    duplicate_requested = pyqtSignal(str)     # (rel_path)
    new_in_group_requested = pyqtSignal()
    save_requested = pyqtSignal()
    refresh_requested = pyqtSignal()
    delete_toolbar_group = "row2_right"
    archive_toolbar_group = "row2_right"

    def __init__(self, root_dir=None, parent=None, mode="all", settings_manager=None, *, workspace_open=True):
        super().__init__(parent)
        self.root_dir = (Path(root_dir) if root_dir else find_config_root()) if workspace_open else None
        self.mode = mode  # "all", "experiments", "components"
        self.settings_manager = settings_manager
        self.current_rel_path = None
        self._dirty_paths = set()
        self.last_focused_group = None
        self._active_inline_item = None
        self._committing_group = False
        self._expanded_dirs = set()
        self._search_index = None
        self._unsorted_directories = False
        self._activity_cache = {}
        self._profile_activity = None
        self._populated = False
        self._init_ui()
        if workspace_open:
            self.populate()
        else:
            self.setEnabled(False)

    def _toolbar_groups(self) -> dict[str, list[DraggableToolButton]]:
        if self.mode == "components":
            return {
                "row1_left": [self.btn_refresh, self.btn_collapse, self.btn_expand, self.btn_search],
                "row1_right": [self.btn_plus, self.btn_hub, self.btn_toggle_raw],
                "row2_left": [self.btn_duplicate, self.btn_deep_copy],
                "row2_right": [],
            }
        elif self.mode in ("experiments", "experiment"):
            return {
                "row1_left": [self.btn_refresh, self.btn_collapse, self.btn_expand, self.btn_search],
                "row1_right": [self.btn_launch, self.btn_export, self.btn_toggle_yaml],
                "row2_left": [self.btn_new_group, self.btn_new_subfolder, self.btn_new_experiment, self.btn_duplicate],
                "row2_right": [self.btn_sync],
            }
        else:
            return {
                "row1_left": [self.btn_refresh, self.btn_collapse, self.btn_expand, self.btn_search],
                "row1_right": [],
                "row2_left": [self.btn_new_group, self.btn_new_subfolder, self.btn_new_experiment, self.btn_duplicate],
                "row2_right": [],
            }

    def _init_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)

        self.btn_refresh = self._tool_button("reload", button_id="reload")
        self.btn_refresh.setToolTip("Reload configuration files from disk")
        self.btn_refresh.clicked.connect(self.refresh)

        self.btn_collapse = self._tool_button("collapse_all", button_id="collapse_all")
        self.btn_collapse.setToolTip("Collapse all folders in the tree")
        self.btn_collapse.clicked.connect(self.collapse_all)
        self.btn_collapse_all = self.btn_collapse  # alias

        self.btn_expand = self._tool_button("expand_all", button_id="expand_all")
        self.btn_expand.setToolTip("Expand all folders in the tree")
        self.btn_expand.clicked.connect(self.expand_all)
        self.btn_expand_all = self.btn_expand  # alias

        self.btn_search = self._tool_button("search", button_id="search")
        self.btn_search.setToolTip("Filter configurations")

        if self.mode == "components":
            self.btn_plus = self._tool_button("plus", "+", button_id="plus")
            self.btn_plus.setToolTip("Scaffold a new component plugin (+)")
            self.btn_plus.clicked.connect(self.prompt_scaffold_component)
            self.btn_new = self.btn_plus
            self.btn_new_subfolder = None
            self.btn_new_experiment = self.btn_new

            self.btn_duplicate = self._tool_button("copy", "Copy", button_id="copy")
            self.btn_duplicate.setText("Copy YAML")
            self.btn_duplicate.setToolTip("Copy the selected YAML configuration; it will keep using the same component code")
            self.btn_duplicate.clicked.connect(lambda: self.prompt_duplicate_component_yaml())
            self.btn_deep_copy = self._tool_button("copy", "Deep Copy", button_id="deep_copy")
            self.btn_deep_copy.setToolTip("Create an independent component and name it in the tree")
            self.btn_deep_copy.clicked.connect(lambda: self.prompt_deep_copy_component())

            self.btn_hub = self._tool_button("hub", "Component Hub", button_id="hub")
            self.btn_hub.setCheckable(True)
            self.btn_hub.setChecked(False)
            self.btn_hub.setToolTip("Browse and install new RL methods, models, and environments from the Community Hub")

            self.btn_toggle_raw = self._tool_button("raw_yaml", "View Raw YAML", button_id="raw_yaml")
            self.btn_toggle_raw.setCheckable(True)
            self.btn_toggle_raw.setChecked(False)
            self.btn_toggle_raw.setToolTip("Toggle side-by-side view of the raw YAML file content")

            self.btn_launch = None
            self.btn_start = None
            self.start_button = None
            self.btn_export = None
            self.btn_toggle_yaml = None
        else:
            self.btn_new_group = self._tool_button("new_folder", "New Group", button_id="new_folder")
            self.btn_new_group.setToolTip("Create a new experiment group")
            self.btn_new_group.clicked.connect(self.create_new_group_inline)

            self.btn_new_subfolder = self._tool_button("new_subfolder", "New Subfolder", button_id="new_subfolder")
            self.btn_new_subfolder.setToolTip("Create a new subfolder in the active group")
            self.btn_new_subfolder.clicked.connect(self.prompt_new_subfolder_in_active_group)

            self.btn_new_experiment = self._tool_button("new_file", "New Experiment", button_id="new_file")
            self.btn_new_experiment.setToolTip("Create a new default experiment in a group")
            self.btn_new_experiment.clicked.connect(self.prompt_new_experiment_in_active_group)

            self.btn_new = self.btn_new_experiment

            self.btn_duplicate = self._tool_button("copy", "Copy", button_id="copy")
            if self.mode in ("experiments", "experiment"):
                self.btn_duplicate.setToolTip("Duplicate currently selected experiment")
            elif self.mode == "components":
                self.btn_duplicate.setToolTip("Duplicate currently selected component")
            else:
                self.btn_duplicate.setToolTip("Duplicate currently selected configuration")
            self.btn_duplicate.clicked.connect(self.prompt_duplicate)

            self.btn_hub = None
            self.btn_toggle_raw = None
            self.btn_deep_copy = None

            if self.mode in ("experiments", "experiment"):
                self.btn_launch = self._tool_button("launch", "Launch training", button_id="launch")
                self.btn_launch.setToolTip("Train the loaded experiment config through the backend (F5)")
                self.btn_launch.setEnabled(False)
                self.btn_launch.setAttribute(Qt.WidgetAttribute.WA_AlwaysShowToolTips, True)
                self.btn_start = self.btn_launch
                self.start_button = self.btn_launch

                self.btn_sync = self._tool_button("sync", "Sync site data", button_id="sync")
                self.btn_sync.hide()

                self.btn_export = self._tool_button("export", "Export recipe YAML…", button_id="export")
                self.btn_export.setToolTip("Export recipe YAML…")

                self.btn_toggle_yaml = self._tool_button("raw_yaml", "View Hydra YAML", button_id="raw_yaml")
                self.btn_toggle_yaml.setCheckable(True)
                self.btn_toggle_yaml.setChecked(False)
                self.btn_toggle_yaml.setToolTip("Toggle preview of the resolved Hydra YAML configuration")
            else:
                self.btn_launch = None
                self.btn_start = None
                self.start_button = None
                self.btn_export = None
                self.btn_toggle_yaml = None

        self.btn_save = None

        # Two-row header widget with draggable, reorderable button groups
        self._init_tree_toolbar(layout)

        # Search filter (hidden by default, toggled via magnifying glass button)
        self.search = QLineEdit()
        if self.mode in ("experiments", "experiment"):
            placeholder = "Filter experiments…"
        elif self.mode == "components":
            placeholder = "Filter components…"
        else:
            placeholder = "Filter configs…"
        self.search.setPlaceholderText(placeholder)
        self.search.textChanged.connect(self.filter_tree)
        self.watch_search()
        layout.addWidget(self.search)

        # Tree widget
        self.tree = ComponentConfigTree()
        self.tree.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.tree.setItemDelegate(GroupItemDelegate(self.tree))
        self.tree.setStyleSheet(
            "QTreeWidget::item:selected { background: #665c54; color: #fabd2f; }"
        )
        self.tree.setHeaderHidden(True)
        self.tree.setIndentation(14)
        self.tree.itemClicked.connect(self._on_item_clicked)
        self.tree.itemDoubleClicked.connect(self._on_item_double_clicked)
        self.tree.currentItemChanged.connect(self._on_tree_current_changed)
        self.tree.itemExpanded.connect(self._expand_directory)
        self.tree.itemCollapsed.connect(self._collapse_directory)
        self._connect_file_tree(self.tree)
        self.tree.itemExpanded.connect(self._sort_expanded_directory)
        if self.mode in ("components", "experiments", "experiment"):
            if self.mode == "components":
                self.tree.move_handler = self._handle_component_tree_drop
            else:
                self.tree.move_many_handler = self._handle_experiment_tree_drop
            self.tree.setDragEnabled(True)
            self.tree.setAcceptDrops(True)
            self.tree.setDropIndicatorShown(True)
            self.tree.setDragDropMode(QAbstractItemView.DragDropMode.DragDrop)
            self.tree.setDefaultDropAction(Qt.DropAction.MoveAction)
            self.tree.setToolTip("Drag selected experiments onto a folder in the same group to move them."
                                 if self.mode != "components" else
                                 "Drag a YAML file onto a folder in the same category to move it.")
        layout.addWidget(self.tree, 1)

        self.footer = None

    def _set_group_expansion(self, expanded):
        selected = self.tree.selectedItems()
        groups = [item for item in selected
                  if (item.data(0, Qt.ItemDataRole.UserRole) or {}).get("is_group")]
        if not groups:
            groups = [self.tree.topLevelItem(i) for i in range(self.tree.topLevelItemCount())]

        def visit(item):
            item.setExpanded(expanded)
            for index in range(item.childCount()):
                visit(item.child(index))

        with self._without_folder_following():
            for group in groups:
                visit(group)
        if self._unsorted_directories:
            self._sort_file_items(self.tree)

    def expand_all(self):
        self._set_group_expansion(True)

    def collapse_all(self):
        self._set_group_expansion(False)

    def deletion_targets(self, items):
        entries = [item.data(0, Qt.ItemDataRole.UserRole) for item in items]
        # A group being named inline has no path yet, so there is nothing to delete.
        if not entries or any(not entry or not entry.get("rel_path") for entry in entries):
            return []
        if all(entry.get("type") == "file" for entry in entries):
            return [("file", entry["rel_path"]) for entry in entries]
        if len(entries) == 1 and entries[0].get("type") == "dir":
            entry = entries[0]
            if self.mode == "components" and entry.get("is_group"):
                return []
            if entry["rel_path"] != "system" or self.mode in ("experiments", "experiment"):
                return [("dir", entry["rel_path"])]
        return []

    def _prompt_delete_targets(self, targets):
        kind, path = targets[0]
        if kind == "dir":
            self.prompt_delete_dir(path)
        elif len(targets) == 1:
            self.prompt_delete(path)
        else:
            self.prompt_delete_files([path for _, path in targets])

    def archive_entries(self, items):
        paths = []
        for item in items:
            data = item.data(0, Qt.ItemDataRole.UserRole) or {}
            relative = data.get("rel_path")
            if not relative:
                continue
            path = self._config_file(relative) if data["type"] == "file" else self.root_dir / relative
            if path.exists():
                paths.append(path)
        selected = set(paths)
        entries = []
        for path in dict.fromkeys(paths):
            if not selected.isdisjoint(path.parents):
                continue
            workspace_file = path.resolve().is_relative_to(self.root_dir.resolve())
            if workspace_file and self.mode == "components":
                installer = self._get_installer()
                workspace_file = not path.is_dir() and installer is not None and not installer.is_installed_file(path)
            if workspace_file and not deletion_blocked_reason(path):
                entries.append(move_entry(path))
            else:
                entries.append(copy_entry(path))
        return entries

    def _prepare_archive(self, entries):
        from .config_viewer import ConfigViewer

        sources = tuple(path.resolve() for entry in entries if isinstance(entry, ArchiveMove) for path in entry.sources)
        for editor in self.window().findChildren(ConfigViewer):
            if editor.current_path is not None and any(editor.current_path.resolve().is_relative_to(path) for path in sources):
                editor.flush_pending_save()
                if editor.is_dirty and not editor.save_to_disk(show_error=True):
                    return []
        return entries

    def _archive_sources_removed(self, sources):
        from .config_panel.catalogs import invalidate_config_tree

        invalidate_config_tree()
        root = self.root_dir.resolve()
        for path in sources:
            relative = self._config_relative_path(self.root_dir / path.relative_to(root))
            if self.current_rel_path and Path(self.current_rel_path).is_relative_to(relative):
                self.current_rel_path = None
            signal = self.file_deleted if path.suffix.lower() in (".yaml", ".yml") else self.dir_deleted
            signal.emit(relative)
        self.populate()

    def get_expanded_paths(self) -> set[str]:
        """Return the set of relative directory paths that are currently expanded."""
        expanded = set()

        def _collect(parent):
            count = parent.topLevelItemCount() if isinstance(parent, QTreeWidget) else parent.childCount()
            for i in range(count):
                child = parent.topLevelItem(i) if isinstance(parent, QTreeWidget) else parent.child(i)
                data = child.data(0, Qt.ItemDataRole.UserRole)
                if data and data.get("type") == "dir":
                    if child.isExpanded():
                        rel = str(data.get("rel_path", "")).replace("\\", "/").strip("/")
                        if rel:
                            expanded.add(rel)
                _collect(child)

        _collect(self.tree)
        return expanded

    @provider_discovery_snapshot()
    def populate(self, ensure_expanded: str | None = None):
        """Populate the configuration tree, restoring the previously opened folders."""
        with self._without_folder_following():
            self._populate(ensure_expanded)

    def _populate(self, ensure_expanded):
        if self.mode == "components":
            from src.app.services.local_components import LocalComponents
            self._hidden_component_paths = LocalComponents(self._workspace_paths()).hidden_config_paths()
        self._package_profiles = self._collect_package_profiles()
        self._profile_selectors = {path: selector for selector, path in self._package_profiles.items()}
        self._search_index = None
        self._activity_cache.clear()
        self._profile_activity = None
        expanded_paths = self._expanded_dirs | self.get_expanded_paths()
        if ensure_expanded:
            clean_exp = str(Path(ensure_expanded)).replace("\\", "/").strip("/")
            if clean_exp and clean_exp != ".":
                expanded_paths.add(clean_exp)
                if self.mode in ("experiments", "experiment") and not clean_exp.startswith("experiment/"):
                    expanded_paths.add(f"experiment/{clean_exp}")
                parts = clean_exp.split("/")
                for i in range(1, len(parts)):
                    expanded_paths.add("/".join(parts[:i]))

        has_previous_state = self._populated or bool(expanded_paths)
        self._populated = True

        if self._active_inline_item is not None:
            self._cancel_inline_group(self._active_inline_item)
        self.tree.clear()
        if not self.root_dir.exists():
            item = QTreeWidgetItem(self.tree, [f"{workspace_layout('config')} (not found)"])
            item.setToolTip(0, f"Directory not found: {self.root_dir}")
            return

        existing_dirs = {p.name: p for p in self.root_dir.iterdir() if p.is_dir() and not p.name.startswith(".")}
        top_files = sorted([p for p in self.root_dir.iterdir() if p.is_file() and p.suffix in (".yaml", ".yml")])

        if self.mode in ("experiments", "experiment"):
            # The tree directory is the experiment group - show groups and files directly
            if self.root_dir.name in ("experiment", "experiments"):
                exp_dir = self.root_dir
            else:
                exp_dir = existing_dirs.get("experiment") or existing_dirs.get("experiments") or (self.root_dir / "experiment")
            if exp_dir.exists() or self._has_package_profiles(exp_dir):
                subdirs, files = self._dir_entries(exp_dir)
                base_files = [p for p in files if p.stem == "_base"]
                other_files = [p for p in files if p.stem != "_base"]
                for f in base_files:
                    self._add_file_node(self.tree, f)
                for sub in subdirs:
                    self._add_dir_node(self.tree, sub, expand=True, expanded_set=expanded_paths, has_previous_state=has_previous_state)
                for f in other_files:
                    self._add_file_node(self.tree, f)
        elif self.mode == "components":
            # Display all modular configuration directories and files OUTSIDE experiment
            # 1. Component Headers (styled identically to experiment groups: is_group=True, bold large font, underline, no icon)
            # agent -> Algorithms
            # env -> Environments
            # model -> Models
            # data -> Data Loaders
            # eval -> Evaluators
            # plot -> Figures
            component_headers = [
                ("agent", "Algorithms"),
                ("env", "Environments"),
                ("model", "Models"),
                ("data", "Data Loaders"),
                ("eval", "Evaluators"),
                ("plot", "Figures"),
            ]
            standard_create = {"agent", "env", "model", "data", "eval", "plot"}

            for cat, header_title in component_headers:
                cat_dir = self.root_dir / cat
                if cat == "plot" and not cat_dir.is_dir() and (self.root_dir / "plots").is_dir():
                    cat_dir = self.root_dir / "plots"

                if not cat_dir.is_dir() and cat in standard_create:
                    try:
                        cat_dir.mkdir(parents=True, exist_ok=True)
                    except OSError:
                        pass
                if cat_dir.is_dir():
                    self._add_dir_node(
                        self.tree,
                        cat_dir,
                        expand=True,
                        expanded_set=expanded_paths,
                        has_previous_state=has_previous_state,
                        is_group=True,
                        custom_display_name=header_title,
                    )

            # 2. System Header at the end
            # "Put a System header at the end, and have the paradigm, site, hydra, and workflow config "groups" stay as they are under this system header."
            system_node = FileTreeItem(self.tree, ["System"], folder=True)
            f = group_heading_font(self.tree.font())
            system_node.setFont(0, f)
            system_node.setData(0, Qt.ItemDataRole.FontRole, f)
            system_node.setData(0, Qt.ItemDataRole.UserRole, {
                "type": "dir",
                "path": str(self.root_dir / "system"),
                "rel_path": "system",
                "is_group": True,
            })
            system_node.setToolTip(0, "System configurations (paradigms, site, hydra, workflow, and global defaults)")

            # Under System:
            # - Global Pipeline Defaults (config.yaml) pinned at top
            global_config = self.root_dir / "config.yaml"
            if global_config.is_file():
                self._add_file_node(system_node, global_config, custom_display_name="Global Defaults (config)", is_global_config=True)

            # - System config groups (normal folder/category items with icons)
            system_groups = ["paradigms", "site", "hydra", "workflow"]
            for grp in system_groups:
                grp_dir = self.root_dir / grp
                if not grp_dir.is_dir() and grp in ("paradigms", "site", "hydra", "workflow"):
                    try:
                        grp_dir.mkdir(parents=True, exist_ok=True)
                    except OSError:
                        pass
                if grp == 'site':
                    self._add_site_components(system_node, expanded_paths)
                    continue
                if grp_dir.is_dir():
                    self._add_dir_node(
                        system_node,
                        grp_dir,
                        expand=False,
                        expanded_set=expanded_paths,
                        has_previous_state=has_previous_state,
                        is_group=False,
                    )

            # Any other custom directories outside components, system groups, and experiment
            all_known = set(c[0] for c in component_headers) | {"plots", "experiment", "experiments"} | set(system_groups)
            for name, dir_path in sorted(existing_dirs.items()):
                if name not in all_known:
                    self._add_dir_node(
                        system_node,
                        dir_path,
                        expand=False,
                        expanded_set=expanded_paths,
                        has_previous_state=has_previous_state,
                        is_group=False,
                    )

            for f in top_files:
                if f.name != "config.yaml":
                    self._add_file_node(system_node, f)

            if has_previous_state:
                if "system" in expanded_paths:
                    system_node.setExpanded(True)
            else:
                system_node.setExpanded(True)
        else:
            # "all": Top-level directory ordering with experiment first
            preferred_order = ["experiment", "agent", "env", "model", "data", "eval", "plot", "paradigms", "site", "hydra"]
            standard_create = {"experiment", "agent", "env", "model", "data", "eval", "plot", "paradigms", "site", "hydra"}
            for cat in preferred_order:
                cat_dir = self.root_dir / cat
                if not cat_dir.is_dir() and cat in standard_create:
                    try:
                        cat_dir.mkdir(parents=True, exist_ok=True)
                    except OSError:
                        pass
                if cat_dir.is_dir():
                    self._add_dir_node(self.tree, cat_dir, expand=(cat == "experiment"), expanded_set=expanded_paths, has_previous_state=has_previous_state)
            for name, dir_path in sorted(existing_dirs.items()):
                if name not in preferred_order:
                    self._add_dir_node(self.tree, dir_path, expand=False, expanded_set=expanded_paths, has_previous_state=has_previous_state)
            for f in top_files:
                self._add_file_node(self.tree, f)

        self._sort_file_items(self.tree)

        # Re-apply current selection if possible without triggering external selection signals
        if self.current_rel_path:
            self.select_file(self.current_rel_path, emit_signal=False)
        if self.search.text().strip():
            self.filter_tree(self.search.text())

    def _apply_file_sort(self):
        if self.sort_mode in ("created", "updated"):
            self._activity_cache.clear()
            self._profile_activity = None
        super()._apply_file_sort()

    def _sort_file_items(self, tree, *, restore_default=False):
        self._unsorted_directories = False
        super()._sort_file_items(tree, restore_default=restore_default)

    @staticmethod
    def _activity_entry(path, folder):
        return not path.name.startswith(".") if folder else path.suffix in (".yaml", ".yml")

    def _item_activity(self, item):
        path = item.sort_path
        if path is None:
            return NO_ACTIVITY
        if not item.sort_folder:
            if path not in self._activity_cache:
                self._activity_cache[path] = path_activity(path)
            return self._activity_cache[path]
        if self._profile_activity is None:
            self._profile_activity = {}
            for selector, profile in self._package_profiles.items():
                dates = path_activity(profile)
                self._activity_cache[profile] = dates
                for parent in Path(selector).parents:
                    key = parent.as_posix()
                    self._profile_activity[key] = latest(self._profile_activity.get(key, NO_ACTIVITY), dates)
        dates = directory_activity(path, self._activity_entry, self._activity_cache)
        return latest(dates, self._profile_activity.get(self._config_dir_selector(path), NO_ACTIVITY))

    def file_saved(self, path):
        if self.sort_mode in ("created", "updated"):
            path = Path(path)
            invalidate_activity(self._activity_cache, (path,), descendants=False)
            if path in self._profile_selectors:
                self._profile_activity = None
            self._sort_file_items(self.tree)

    def _tool_button(self, icon_name, text=None, button_id=None):
        """Square header button with a themed SVG icon; text, if any, becomes its accessible name."""
        button = style_tool_button(DraggableToolButton(button_id or icon_name), icon_name)
        if text:
            button.setAccessibleName(text)
        return button

    def refresh_icons(self):
        """Re-render the header and tree icons in the current theme's colors."""
        refresh_tool_icons(self)
        if hasattr(self, "header_widget"):
            self.header_widget.update()

        def _update_tree(parent):
            count = parent.topLevelItemCount() if isinstance(parent, QTreeWidget) else parent.childCount()
            for i in range(count):
                child = parent.topLevelItem(i) if isinstance(parent, QTreeWidget) else parent.child(i)
                data = child.data(0, Qt.ItemDataRole.UserRole)
                if data:
                    if data.get("is_base"):
                        child.setIcon(0, svg_icon("gear", TREE_GEAR_COLORS))
                    elif data.get("is_global_config"):
                        child.setIcon(0, svg_icon("config", TOOL_ICON_COLORS))
                    elif data.get("type") == "dir":
                        if data.get("is_group"):
                            child.setIcon(0, QIcon())
                        else:
                            rel = data.get("rel_path", "")
                            dname = Path(data.get("path", "")).name
                            c_icon = CATEGORY_ICONS.get(dname) or CATEGORY_ICONS.get(rel)
                            if c_icon:
                                child.setIcon(0, svg_icon(c_icon, TOOL_ICON_COLORS))
                            elif dname == "methods":
                                child.setIcon(0, svg_icon("components", TOOL_ICON_COLORS))
                            else:
                                child.setIcon(0, folder_icon())
                _update_tree(child)

        _update_tree(self.tree)

    def _add_dir_node(
        self,
        parent_widget,
        dir_path: Path,
        expand=False,
        expanded_set=None,
        has_previous_state=False,
        is_group: bool | None = None,
        custom_display_name: str | None = None,
    ):
        if not dir_path.exists() and not self._has_package_profiles(dir_path):
            return
        name = dir_path.name
        rel_path = str(dir_path.relative_to(self.root_dir)).replace("\\", "/").strip("/")

        display_name = custom_display_name or name
        if rel_path == "hydra/sweeper" or (name == "sweeper" and "hydra" in rel_path):
            display_name = "Hyperparameter Sweepers"

        node = FileTreeItem(parent_widget, [display_name], folder=True, path=dir_path)

        if is_group is None:
            config_parts = Path(self._config_relative_path(dir_path)).parts
            is_group = bool(self.mode in ("experiments", "experiment")
                            and len(config_parts) == 2
                            and config_parts[0] in ("experiment", "experiments"))

        # Semantic icon based on directory category / purpose
        icon_name = CATEGORY_ICONS.get(name) or CATEGORY_ICONS.get(rel_path)
        if is_group:
            # Top-level group / component header (e.g. cartpole, Algorithms, Figures): no icon, larger text, subtle line
            f = group_heading_font(self.tree.font())
            node.setFont(0, f)
            node.setData(0, Qt.ItemDataRole.FontRole, f)
        elif icon_name:
            node.setIcon(0, svg_icon(icon_name, TOOL_ICON_COLORS))
        elif name == "methods":
            node.setIcon(0, svg_icon("components", TOOL_ICON_COLORS))
        else:
            node.setIcon(0, folder_icon())

        node.setData(0, Qt.ItemDataRole.UserRole, {
            "type": "dir",
            "path": str(dir_path),
            "rel_path": rel_path,
            "is_group": is_group,
        })
        node.setToolTip(0, rel_path)

        should_expand = rel_path in (expanded_set or ())
        entries = None
        if expand and not has_previous_state and not should_expand:
            entries = self._dir_entries(dir_path)
            # Large folders remain available on demand without creating hundreds
            # of rows just to open or refresh the pane.
            should_expand = sum(map(len, entries)) <= 250
        if should_expand:
            self._load_directory(node, expanded_set or set(), has_previous_state, entries=entries)
            node.setExpanded(True)
        else:
            node.setChildIndicatorPolicy(QTreeWidgetItem.ChildIndicatorPolicy.ShowIndicator)
        return node

    def _expand_directory(self, node):
        data = node.data(0, Qt.ItemDataRole.UserRole) or {}
        if data.get("type") == "dir":
            self._expanded_dirs.add(data["rel_path"])
            self._load_directory(node, self._expanded_dirs, True)

    def _sort_expanded_directory(self, _node):
        if self._unsorted_directories and not self._following_folders:
            self._sort_file_items(self.tree)

    def _collapse_directory(self, node):
        data = node.data(0, Qt.ItemDataRole.UserRole) or {}
        self._expanded_dirs.discard(data.get("rel_path"))

    def _load_directory(self, node, expanded_set, has_previous_state, *, entries=None):
        data = node.data(0, Qt.ItemDataRole.UserRole) or {}
        if data.get("dir_loaded") or data.get("rel_path") == "system" and data.get("is_group"):
            return
        data["dir_loaded"] = True
        node.setData(0, Qt.ItemDataRole.UserRole, data)
        dir_path = Path(data["path"])
        node.setChildIndicatorPolicy(QTreeWidgetItem.ChildIndicatorPolicy.DontShowIndicatorWhenChildless)
        self._sync_directory(node, dir_path, expanded_set, has_previous_state, entries=entries)
        self._unsorted_directories = self.sort_mode != "default"

    def _sync_directory(self, node, dir_path, expanded_set, has_previous_state, *, entries=None):
        # Only the group's own defaults are pinned above its folders and files.
        subdirs, files = self._dir_entries(dir_path) if entries is None else entries
        base_files = [p for p in files if is_group_defaults_path(self._config_relative_path(p))]
        base_set = set(base_files)
        wanted = [("file", path) for path in base_files]
        wanted.extend(("dir", path) for path in subdirs)
        wanted.extend(("file", path) for path in files if path not in base_set)
        keys = {(kind, str(path)) for kind, path in wanted}
        existing = {}
        for i in range(node.childCount() - 1, -1, -1):
            child = node.child(i)
            data = child.data(0, Qt.ItemDataRole.UserRole) or {}
            key = (data.get("type"), data.get("path"))
            if key in keys:
                existing[key] = child
            elif data:
                node.takeChild(i)
        index = 0
        for kind, path in wanted:
            child = existing.get((kind, str(path)))
            if child is None:
                if kind == "dir":
                    child = self._add_dir_node(node, path, expand=dir_path.name == "experiment",
                                               expanded_set=expanded_set, has_previous_state=has_previous_state)
                else:
                    child = self._add_file_node(node, path)
                if child is not None and index != node.childCount() - 1:
                    node.insertChild(index, node.takeChild(node.childCount() - 1))
            if child is not None:
                child.default_order = index
                index += 1

    def _refresh_changed_dirs(self, *directories, ensure_expanded=None, changed_files=()):
        """Refresh the affected branches of an in-app file operation."""
        self._search_index = None
        if changed_files:
            invalidate_activity(self._activity_cache, changed_files, descendants=False)
        else:
            invalidate_activity(self._activity_cache, directories)
        if self.mode == "components":
            self._profile_activity = None
            self._package_profiles = self._collect_package_profiles()
            self._profile_selectors = {path: selector for selector, path in self._package_profiles.items()}
        for directory in dict.fromkeys(directories):
            try:
                rel_path = directory.relative_to(self.root_dir).as_posix()
            except ValueError:
                self.populate(ensure_expanded=ensure_expanded)
                return
            node = self._directory_item(rel_path, load=not changed_files)
            # Top-level entries have pane-specific grouping and ordering.
            if node is None:
                self.populate(ensure_expanded=ensure_expanded)
                return
            data = node.data(0, Qt.ItemDataRole.UserRole)
            if data.get("dir_loaded") and data["rel_path"] == rel_path:
                self._sync_directory(node, directory, self._expanded_dirs, True)
        self._sort_file_items(self.tree)
        if ensure_expanded:
            node = self._directory_item(ensure_expanded)
            while node is not None:
                node.setExpanded(True)
                node = node.parent()
        if self.search.text().strip():
            self.filter_tree(self.search.text())

    @staticmethod
    def _file_slot(folder, name, base):
        """Find a YAML row or its insertion point in a directory's ordered children."""
        key = (0 if base else 2, name)
        lo, hi = 0, folder.childCount()
        while lo < hi:
            mid = (lo + hi) // 2
            data = folder.child(mid).data(0, Qt.ItemDataRole.UserRole) or {}
            order = {"dir": 1, "file": 2}.get(data.get("type"), 3)
            if data.get("is_base"):
                order = 0
            child_key = (order, Path(data.get("rel_path", "")).name)
            if child_key < key:
                lo = mid + 1
            else:
                hi = mid
        return lo

    def _refresh_changed_files(self, *, removed=(), added=()):
        paths = [*removed, *added]
        parents = {}
        if self.sort_mode == "default" and self.mode in ("experiments", "experiment") and not self.search.text().strip():
            for path in paths:
                try:
                    relative = path.parent.relative_to(self.root_dir).as_posix()
                except ValueError:
                    break
                parent = self._directory_item(relative)
                if parent is None:
                    break
                parents[path.parent] = parent
            else:
                self._search_index = None
                for path in paths:
                    folder = parents[path.parent]
                    if not folder.data(0, Qt.ItemDataRole.UserRole).get("dir_loaded"):
                        continue
                    relative = self._config_relative_path(path)
                    index = self._file_slot(folder, path.name, is_group_defaults_path(relative))
                    child = folder.child(index)
                    data = child.data(0, Qt.ItemDataRole.UserRole) if child is not None else None
                    if path in removed and data and data.get("path") == str(path):
                        folder.takeChild(index)
                    if path in added:
                        if data and data.get("path") == str(path) and path not in removed:
                            continue
                        self._add_file_node(folder, path)
                        folder.insertChild(index, folder.takeChild(folder.childCount() - 1))
                return
        self._refresh_changed_dirs(*(path.parent for path in paths), changed_files=paths)

    def _add_site_components(self, parent, expanded=()):
        from src.app.sites.catalog import all_profiles, normalize
        from src.app.workspace import WorkspacePaths
        paths = self._workspace_paths()
        available = all_profiles(paths)
        heading = FileTreeItem(parent, ["Sites"], folder=True)
        heading.setData(0, Qt.ItemDataRole.UserRole, {'type': 'dir', 'path': str(self.root_dir / 'site'), 'rel_path': 'site', 'is_group': True, 'dir_loaded': True})
        heading.setExpanded('site' in expanded)
        groups = {}
        for selector, path in available.items():
            if normalize(selector, available) != selector: continue
            component = selector.split('/')[0]
            if component not in groups:
                node = FileTreeItem(heading, [component], folder=True)
                node.setData(0, Qt.ItemDataRole.UserRole, {'type': 'dir', 'path': str(paths.user('site') / component), 'rel_path': 'site/' + component, 'is_group': True, 'dir_loaded': True})
                node.setExpanded('site/' + component in expanded)
                groups[component] = node
            self._add_file_node(groups[component], path, custom_display_name='Defaults' if Path(selector).name == '_defaults' else Path(selector).name)

    def _workspace_paths(self):
        from src.app.workspace import WorkspacePaths
        config_root = self.root_dir.parent if self.root_dir.name in ("experiment", "experiments") else self.root_dir
        return WorkspacePaths.from_config_root(config_root)

    def _config_file(self, rel_path) -> Path:
        """The file a tree path stands for: a user file, else the package profile it lists."""
        path = self.root_dir / rel_path
        if path.exists() or Path(rel_path).suffix not in (".yaml", ".yml"):
            return path
        from src.app.core.provider_catalog import DuplicateProvider
        try:
            resolved = self._workspace_paths().config_resolver().resolve(self._config_dir_selector(path))
        except (DuplicateProvider, ValueError):
            return path
        return resolved.file if resolved is not None else path

    def _collect_package_profiles(self) -> dict:
        """Package-owned profiles without a user file, keyed by config selector.

        Package defaults stay inside their package; the tree lists them next to
        user files so they can be opened (read-only when managed) or overridden.
        """
        from src.app.core.provider_catalog import DuplicateProvider
        try:
            resolver = self._workspace_paths().config_resolver()
            hidden = {p.resolve() for p in getattr(self, "_hidden_component_paths", set())}
            result = {}
            for selector in resolver.profiles:
                if selector.startswith("site/"):
                    continue
                try:
                    resolved = resolver.resolve(selector)
                except DuplicateProvider:
                    continue
                if resolved is None or resolved.origin in ("workspace", "framework"):
                    continue
                if self.mode == "components" and resolved.file.resolve() in hidden:
                    continue
                result[selector] = resolved.file
            return result
        except (OSError, ValueError):
            return {}

    def _config_dir_selector(self, dir_path: Path) -> str:
        rel = dir_path.relative_to(self.root_dir).as_posix().strip("/")
        if self.root_dir.name in ("experiment", "experiments"):
            rel = f"{self.root_dir.name}/{rel}".rstrip("/").removesuffix("/.")
        return "" if rel == "." else rel

    def _all_package_profiles_under(self, dir_path: Path):
        prefix = self._config_dir_selector(dir_path)
        return [file for selector, file in getattr(self, "_package_profiles", {}).items()
                if not prefix or selector.startswith(prefix + "/")]

    def _has_package_profiles(self, dir_path: Path) -> bool:
        return bool(self._all_package_profiles_under(dir_path))

    def _dir_entries(self, dir_path: Path):
        """Subdirectories and YAML files of a config folder, including package profiles."""
        subdirs, files = {}, {}
        if dir_path.is_dir():
            for path in dir_path.iterdir():
                if path.suffix in (".yaml", ".yml") and path.is_file():
                    files[path.name] = path
                elif not path.name.startswith(".") and path.is_dir():
                    subdirs[path.name] = path
        prefix = self._config_dir_selector(dir_path)
        for selector, file in getattr(self, "_package_profiles", {}).items():
            if prefix and not selector.startswith(prefix + "/"):
                continue
            parts = Path(selector).relative_to(prefix).parts if prefix else Path(selector).parts
            if len(parts) > 1:
                subdirs.setdefault(parts[0], dir_path / parts[0])
            else:
                files.setdefault(parts[0], file)
        return [subdirs[k] for k in sorted(subdirs)], [files[k] for k in sorted(files)]

    def _config_relative_path(self, path: Path) -> str:
        try:
            rel_path = path.relative_to(self.root_dir).as_posix()
        except ValueError:
            selector = getattr(self, "_profile_selectors", {}).get(path)
            if selector is not None:
                return selector
            from src.app.sites.catalog import all_profiles
            from src.app.workspace import WorkspacePaths
            for selector, candidate in all_profiles(self._workspace_paths()).items():
                if candidate == path: return 'site/' + selector + '.yaml'
            raise
        if self.root_dir.name in ("experiment", "experiments"):
            return f"{self.root_dir.name}/{rel_path}"
        return rel_path

    def _add_file_node(self, parent_node, file_path: Path, custom_display_name: str | None = None, is_global_config: bool = False):
        if self.mode == "components":
            if file_path.resolve() in getattr(self, "_hidden_component_paths", set()):
                return
        name = file_path.name
        rel_path = self._config_relative_path(file_path)
        is_exp = rel_path.startswith("experiment/") and not name.startswith("_")
        is_base = is_group_defaults_path(rel_path)

        display_name = custom_display_name or name
        if not custom_display_name:
            if display_name.endswith(".yaml"):
                display_name = display_name[:-5]
            elif display_name.endswith(".yml"):
                display_name = display_name[:-4]

            if is_base:
                display_name = "group defaults"

        node = FileTreeItem(parent_node, [display_name], path=file_path)
        if is_base:
            node.setIcon(0, svg_icon("gear", TREE_GEAR_COLORS))
        elif is_global_config:
            node.setIcon(0, svg_icon("config", TOOL_ICON_COLORS))
        elif file_path.suffix not in (".yaml", ".yml"):
            node.setIcon(0, self.style().standardIcon(QStyle.StandardPixmap.SP_FileIcon))
        node.setData(0, Qt.ItemDataRole.UserRole, {
            "type": "file",
            "path": str(file_path),
            "rel_path": rel_path,
            "is_experiment": is_exp,
            "is_base": is_base,
            "is_global_config": is_global_config,
            "base_name": display_name,
        })
        node.setData(0, Qt.ItemDataRole.ForegroundRole, None)
        node.setToolTip(0, rel_path)
        return node

    def _on_item_clicked(self, item, column):
        data = item.data(0, Qt.ItemDataRole.UserRole)
        if not data:
            return
        if data.get("is_group"):
            self.last_focused_group = Path(data.get("path", "")).name
        elif data.get("rel_path"):
            grp, _ = self._split_group_and_subpath(data["rel_path"])
            if grp:
                self.last_focused_group = grp
        if data.get("type") == "file":
            modifiers = QApplication.keyboardModifiers()
            alt = bool(modifiers & Qt.KeyboardModifier.AltModifier)
            if alt or self.tree.last_click_button == Qt.MouseButton.MiddleButton:
                # Option-click or middle-click: a new tab; Option-Shift-click: a new pane to the right.
                self.tree.last_click_button = Qt.MouseButton.LeftButton
                self.tree.setCurrentItem(item)  # Shift extended the selection; this click is not a range
                split = alt and bool(modifiers & Qt.KeyboardModifier.ShiftModifier)
                self.open_item(item, "split" if split else "tab")
                return
            # Cmd/Ctrl- and Shift-clicks belong to the selection model. Opening a tab here
            # synchronizes it back to the tree and collapses the selection.
            if (modifiers & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier)
                    or len(self.tree.selectedItems()) > 1 or not item.isSelected()):
                return
            self.current_rel_path = data["rel_path"]
            self.file_selected.emit(Path(data["path"]), data["rel_path"])

    def open_item(self, item, target):
        """Open a file item in a new tab ("tab") or in a new pane to the right ("split")."""
        data = item.data(0, Qt.ItemDataRole.UserRole)
        if data and data.get("type") == "file":
            self.current_rel_path = data["rel_path"]
            self.file_open_requested.emit(Path(data["path"]), data["rel_path"], target)

    def _on_tree_current_changed(self, current, previous):
        if not current:
            return
        data = current.data(0, Qt.ItemDataRole.UserRole)
        if data:
            if data.get("is_group"):
                self.last_focused_group = Path(data.get("path", "")).name
            elif data.get("rel_path"):
                grp, _ = self._split_group_and_subpath(data["rel_path"])
                if grp:
                    self.last_focused_group = grp

    def _on_item_double_clicked(self, item, column):
        # The first click already opened the file; a double-click does nothing more.
        data = item.data(0, Qt.ItemDataRole.UserRole)
        if not data:
            return
        if data.get("is_group"):
            self.last_focused_group = Path(data.get("path", "")).name
        elif data.get("rel_path"):
            grp, _ = self._split_group_and_subpath(data["rel_path"])
            if grp:
                self.last_focused_group = grp

    def filter_tree(self, text):
        query = text.strip().lower()
        if query:
            for rel_path, (entries, _) in self._indexed_directories().items():
                if any(query in entry for entry in entries):
                    folder = self._directory_item(rel_path)
                    if folder is not None:
                        self._load_directory(folder, self._expanded_dirs, True)
        if self._unsorted_directories:
            self._sort_file_items(self.tree)

        def match_and_filter(item):
            data = item.data(0, Qt.ItemDataRole.UserRole)
            item_text = item.text(0).lower()
            rel_path = (data.get("rel_path") or "").lower() if data else ""
            self_match = (query in item_text) or (query in rel_path)

            child_matched = False
            for i in range(item.childCount()):
                if match_and_filter(item.child(i)):
                    child_matched = True

            visible = self_match or child_matched or (not query)
            item.setHidden(not visible)
            if query and (self_match or child_matched):
                item.setExpanded(True)
            return visible

        for i in range(self.tree.topLevelItemCount()):
            match_and_filter(self.tree.topLevelItem(i))
        self._update_delete_action()

    def _directory_item(self, rel_path, *, load=True):
        """Find a directory, optionally stopping at an unloaded ancestor."""
        parent = self.tree.invisibleRootItem()
        while True:
            for i in range(parent.childCount()):
                child = parent.child(i)
                data = child.data(0, Qt.ItemDataRole.UserRole) or {}
                if data.get("type") != "dir":
                    continue
                path = data.get("rel_path")
                if path == rel_path:
                    return child
                if path == "system" and data.get("is_group"):
                    parent = child
                    break
                if path and rel_path.startswith(path + "/"):
                    if load:
                        self._load_directory(child, self._expanded_dirs, True)
                    elif not data.get("dir_loaded"):
                        return child
                    parent = child
                    break
            else:
                return None

    def _indexed_directories(self):
        """Index names and paths without creating Qt items for unopened folders."""
        if self._search_index is not None:
            return self._search_index
        index = {}
        stack = [self.tree.topLevelItem(i) for i in range(self.tree.topLevelItemCount())]
        while stack:
            node = stack.pop()
            data = node.data(0, Qt.ItemDataRole.UserRole) or {}
            if data.get("type") != "dir":
                continue
            if data["rel_path"] == "system" and data.get("is_group"):
                stack.extend(node.child(i) for i in range(node.childCount()))
                continue
            if self.mode == "components" and data["rel_path"] == "site":
                continue  # Site profiles are supplied by the site catalog and already materialized.
            self._index_directory(Path(data["path"]), index, set())
        self._search_index = index
        return index

    def _index_directory(self, directory, index, ancestors):
        identity = directory.resolve()
        if identity in ancestors:
            return
        folders, files = self._dir_entries(directory)
        entries = [path.relative_to(self.root_dir).as_posix().lower() for path in folders]
        if directory.name == "hydra" and any(path.name == "sweeper" for path in folders):
            entries.append("hyperparameter sweepers")
        file_paths = [self._config_relative_path(path) for path in files]
        for relative in file_paths:
            entries.append(relative.lower())
            if is_group_defaults_path(relative):
                entries.append("group defaults")
        index[directory.relative_to(self.root_dir).as_posix()] = (entries, file_paths)
        for folder in folders:
            self._index_directory(folder, index, ancestors | {identity})

    def find_file_item(self, target_rel_path: str):
        """Find the QTreeWidgetItem corresponding to a relative path."""
        item = self._find_file_item(target_rel_path)
        if self._unsorted_directories:
            self._sort_file_items(self.tree)
        return item

    def _find_file_item(self, target_rel_path):
        target_norm = str(Path(target_rel_path)).replace("\\", "/")
        relative = target_norm
        if self.root_dir.name in ("experiment", "experiments"):
            relative = relative.removeprefix(self.root_dir.name + "/")
        parent_rel = Path(relative).parent.as_posix()
        folder = self._directory_item(parent_rel)
        if folder is not None:
            self._load_directory(folder, self._expanded_dirs, True)
            if Path(relative).suffix in (".yaml", ".yml"):
                canonical = self._config_relative_path(self.root_dir / relative)
                if self.sort_mode == "default":
                    indices = (self._file_slot(folder, Path(relative).name, is_group_defaults_path(canonical)),)
                else:
                    indices = range(folder.childCount())
                for index in indices:
                    child = folder.child(index)
                    if child is not None:
                        data = child.data(0, Qt.ItemDataRole.UserRole) or {}
                        if data.get("type") == "file" and data.get("rel_path") == canonical:
                            return child

        def matches(item_rel):
            return item_rel.endswith(target_norm) or item_rel.removesuffix(".yaml").endswith(target_norm)

        def find_item(parent):
            count = parent.topLevelItemCount() if isinstance(parent, QTreeWidget) else parent.childCount()
            for i in range(count):
                item = parent.topLevelItem(i) if isinstance(parent, QTreeWidget) else parent.child(i)
                data = item.data(0, Qt.ItemDataRole.UserRole)
                if data and data.get("type") == "file":
                    item_rel = str(Path(data.get("rel_path", ""))).replace("\\", "/")
                    if matches(item_rel):
                        return item
                found = find_item(item)
                if found:
                    return found
            return None

        found = (find_item(folder) if folder is not None else None) or find_item(self.tree)
        if found is not None:
            return found
        for rel_path, (_, files) in self._indexed_directories().items():
            if any(map(matches, files)):
                folder = self._directory_item(rel_path)
                if folder is not None:
                    self._load_directory(folder, self._expanded_dirs, True)
                    found = find_item(folder)
                    if found is not None:
                        return found
        return None

    def set_file_dirty(self, rel_path: str, is_dirty: bool = False):
        """Keep file names clean; state is auto-saved directly to disk."""
        if not rel_path:
            return
        target_norm = str(Path(rel_path)).replace("\\", "/")
        item = self.find_file_item(target_norm)
        if not item:
            return

        data = item.data(0, Qt.ItemDataRole.UserRole) or {}
        base_name = data.get("base_name") or item.text(0).rstrip(" ●")
        item.setText(0, base_name)
        item.setData(0, Qt.ItemDataRole.ForegroundRole, None)
        item.setToolTip(0, data.get("rel_path", rel_path))

    def select_file(self, target_rel_path: str, emit_signal: bool = True):
        """Find and select an item by its relative path."""
        found = self.find_file_item(target_rel_path)
        if found:
            # Tab synchronization often echoes the row that is already current.
            # setCurrentItem would clear an extended selection even in that case.
            if self.tree.currentItem() is not found:
                self.tree.setCurrentItem(found)
            # Ensure all parent items are expanded
            curr = found.parent()
            while curr:
                curr.setExpanded(True)
                curr = curr.parent()
            data = found.data(0, Qt.ItemDataRole.UserRole)
            self.current_rel_path = data["rel_path"]
            if emit_signal:
                self.file_selected.emit(Path(data["path"]), data["rel_path"])
            return True
        return False

    def _model(self):
        """The parsed config tree, or None when it cannot be read."""
        try:
            return ConfigTree(self.root_dir)
        except (OSError, ValueError):
            return None

    def _ensure_group_base(self, tree, group_name, paradigm, env):
        """Write the group's _base.yaml if it has none.

        An experiment inherits its environment and paradigm from the group base,
        so creating one in a group without a base produces a config Hydra cannot
        even load ("Could not load 'experiment/<group>/_base'").
        """
        group = tree.group(group_name)
        if group.has_base:
            return group.paradigm
        base_dir = self.root_dir / "experiment" / group_name
        base_dir.mkdir(parents=True, exist_ok=True)
        base_yaml = group_base_yaml(env, paradigm, tree.paradigms.get(paradigm))
        (base_dir / "_base.yaml").write_text(base_yaml, encoding="utf-8")
        tree.refresh_groups()  # the caller reads tree.group() again and must see this base
        return paradigm

    def _split_group_and_subpath(self, rel_path: str) -> tuple[str, str]:
        """Split a relative path under experiment into (group_name, subpath)."""
        clean = rel_path
        if clean.startswith("experiment/"):
            clean = clean[len("experiment/"):]
        parts = clean.strip("/").split("/")
        group = parts[0]
        subpath = "/".join(parts[1:]) if len(parts) > 1 else ""
        return group, subpath

    def _write_experiment(self, group_name, filename, exp_id, paradigm=None, env=None, subpath=""):
        """Create an experiment valid for its group's paradigm. Returns rel path or None."""
        tree = self._model()
        paradigm_obj, agent, model = None, None, None
        if tree is not None:
            paradigm_name = self._ensure_group_base(tree, group_name, paradigm, env)
            paradigm_obj = tree.paradigms.get(paradigm_name) if paradigm_name else None
            permitted = [a.name for a in tree.agents_for(paradigm_name)] if paradigm_name else []
            agent = permitted[0] if permitted else None
            if paradigm_name and not permitted:
                # A paradigm with no agents still requires methods to be
                # non-empty, and supervised satisfies that with model-only
                # methods, so seed one instead of writing an invalid file.
                model = default_method_model(
                    tree.group(group_name), tree.models, paradigm=tree.paradigms.get(paradigm_name)
                )

        if subpath:
            target_dir = (self.root_dir / "experiment" / group_name / subpath) if self.root_dir.name not in ("experiment", "experiments") else (self.root_dir / group_name / subpath)
        else:
            target_dir = (self.root_dir / "experiment" / group_name) if self.root_dir.name not in ("experiment", "experiments") else (self.root_dir / group_name)
        target_dir.mkdir(parents=True, exist_ok=True)
        target_file = target_dir / filename
        if target_file.exists():
            QMessageBox.warning(self, "File Exists", f"Experiment file already exists:\n{target_file}")
            return None
        try:
            target_file.write_text(
                experiment_yaml(group_name, exp_id, paradigm_obj, agent, model), encoding="utf-8"
            )
        except OSError as exc:
            QMessageBox.critical(self, "Error Creating Experiment", f"Could not create file:\n{exc}")
            return None
        if subpath:
            return f"experiment/{group_name}/{subpath}/{filename}"
        return f"experiment/{group_name}/{filename}"

    def get_available_groups(self):
        """Return sorted list of experiment groups."""
        exp_dir = self.root_dir if self.root_dir.name in ("experiment", "experiments") else (self.root_dir / "experiment")
        if not exp_dir.exists():
            return []
        groups = [p.name for p in exp_dir.iterdir() if p.is_dir() and not p.name.startswith(".")]
        return sorted(groups)

    def get_active_group(self) -> str | None:
        """Return the last focused or currently selected experiment group name."""
        exp_dir = self.root_dir if self.root_dir.name in ("experiment", "experiments") else (self.root_dir / "experiment")
        if self.last_focused_group and (exp_dir / self.last_focused_group).is_dir():
            return self.last_focused_group

        curr = self.tree.currentItem()
        if curr:
            data = curr.data(0, Qt.ItemDataRole.UserRole)
            if data:
                if data.get("is_group"):
                    grp = Path(data.get("path", "")).name
                    if (exp_dir / grp).is_dir():
                        self.last_focused_group = grp
                        return grp
                elif data.get("rel_path"):
                    grp, _ = self._split_group_and_subpath(data["rel_path"])
                    if grp and (exp_dir / grp).is_dir():
                        self.last_focused_group = grp
                        return grp

        available = self.get_available_groups()
        if available:
            self.last_focused_group = available[0]
            return available[0]
        return None

    def create_new_group_inline(self):
        """Immediately place user cursor on a new group label in the tree with an empty name."""
        if getattr(self, "_active_inline_item", None):
            self._cancel_inline_group(self._active_inline_item)

        item = FileTreeItem([""], folder=True)
        item.setData(0, Qt.ItemDataRole.UserRole, {"type": "dir", "is_group": True})

        f = group_heading_font(self.tree.font())
        item.setFont(0, f)
        item.setData(0, Qt.ItemDataRole.FontRole, f)

        self.tree.insertTopLevelItem(0, item)
        self.tree.setCurrentItem(item)
        self.tree.scrollToItem(item)

        editor = InlineGroupEditor()
        editor.setPlaceholderText("Group name...")
        editor.setFont(f)
        editor.setStyleSheet("padding: 2px 4px; font-weight: bold;")
        self.tree.setItemWidget(item, 0, editor)
        self._active_inline_item = item
        self._committing_group = False

        def _do_commit():
            if getattr(self, "_committing_group", False):
                return
            self._committing_group = True
            raw_name = editor.text().strip()
            if not raw_name:
                self._cancel_inline_group(item)
                self._committing_group = False
                return

            # Validation: slashes and invalid filesystem chars
            if "/" in raw_name or "\\" in raw_name or any(c in raw_name for c in '<>:"|?*'):
                QMessageBox.warning(self, "Invalid Group Name", f"Group name cannot contain slashes or special characters: '{raw_name}'")
                self._committing_group = False
                editor.setFocus()
                return

            exp_dir = self.root_dir if self.root_dir.name in ("experiment", "experiments") else (self.root_dir / "experiment")
            target_group_dir = exp_dir / raw_name
            if target_group_dir.exists():
                QMessageBox.warning(self, "Group Already Exists", f"A group named '{raw_name}' already exists.")
                self._committing_group = False
                editor.setFocus()
                return

            try:
                target_group_dir.mkdir(parents=True, exist_ok=True)
                base_file = target_group_dir / "_base.yaml"
                base_content = (
                    "# @package _global_\n"
                    "defaults:\n"
                    "  - override /env: null\n\n"
                    "paradigm: null\n\n"
                    "seed: 1\n"
                    "save_dataset: false\n"
                    "recover: false\n"
                )
                base_file.write_text(base_content, encoding="utf-8")
            except OSError as exc:
                QMessageBox.critical(self, "Error Creating Group", f"Could not create group directory:\n{exc}")
                self._cancel_inline_group(item)
                self._committing_group = False
                return

            self._active_inline_item = None
            self._committing_group = False
            self.last_focused_group = raw_name
            self.populate(ensure_expanded=f"experiment/{raw_name}")
            rel_path = f"experiment/{raw_name}/_base.yaml" if self.root_dir.name not in ("experiment", "experiments") else f"{raw_name}/_base.yaml"
            self.select_file(rel_path, emit_signal=True)

        editor.returnPressed.connect(_do_commit)
        editor.escape_pressed.connect(lambda: self._cancel_inline_group(item))
        editor.lost_focus_empty.connect(lambda: self._cancel_inline_group(item))

        editor.setFocus()

    def _cancel_inline_group(self, item):
        """Cancel inline group creation and clean up the placeholder item."""
        if getattr(self, "_active_inline_item", None) is item:
            self._active_inline_item = None
        widget = self.tree.itemWidget(item, 0)
        if widget is not None:
            editors = [widget] if isinstance(widget, QLineEdit) else widget.findChildren(QLineEdit)
            for editor in editors:
                editor.blockSignals(True)
        self.tree.removeItemWidget(item, 0)
        parent = item.parent()
        if parent:
            parent.removeChild(item)
        else:
            idx = self.tree.indexOfTopLevelItem(item)
            if idx >= 0:
                self.tree.takeTopLevelItem(idx)

    def _create_inline_child(self, parent_rel, kind, commit):
        """Edit a new child name directly in its destination folder."""
        if self._active_inline_item:
            self._cancel_inline_group(self._active_inline_item)

        parent = self._directory_item(parent_rel)
        if parent is None:
            return
        parent.setExpanded(True)
        item = FileTreeItem(parent, [""], folder=kind == "folder")
        item.setIcon(0, folder_icon() if kind == "folder" else svg_icon("new_file", TOOL_ICON_COLORS))
        self.tree.setCurrentItem(item)
        self.tree.scrollToItem(item)
        editor = InlineGroupEditor()
        editor.setPlaceholderText("Component name…" if kind == "component" else "Folder name..." if kind == "folder" else "Experiment name...")
        error_label = None
        if kind == "component":
            editor.setObjectName("componentCopyName")
            row = QWidget()
            layout = QVBoxLayout(row)
            layout.setContentsMargins(0, 0, 0, 0)
            layout.setSpacing(2)
            layout.addWidget(editor)
            error_label = QLabel()
            error_label.setObjectName("componentCopyError")
            error_label.setWordWrap(True)
            error_label.hide()
            layout.addWidget(error_label)
            self.tree.setItemWidget(item, 0, row)
            item.setSizeHint(0, row.sizeHint())
        else:
            self.tree.setItemWidget(item, 0, editor)
        self._active_inline_item = item
        committing = False
        cancelled = False

        def cancel():
            nonlocal cancelled
            if cancelled or committing:
                return
            cancelled = True
            self._cancel_inline_group(item)

        def finish():
            nonlocal committing
            if committing or cancelled:
                return
            name = editor.text().strip()
            if not name:
                cancel()
                return
            if kind != "component" and (name in (".", "..", ".yaml") or any(c in name for c in '/\\<>:"|?*')):
                QMessageBox.warning(self, "Invalid Name", "Enter a valid name without slashes or special characters.")
                editor.setFocus()
                return
            committing = True
            self._active_inline_item = None
            try:
                accepted = commit(name)
            except Exception as exc:
                if error_label is None:
                    raise
                error_label.setText(str(exc))
                error_label.show()
                item.setSizeHint(0, row.sizeHint())
                accepted = False
            if accepted:
                from PyQt6 import sip
                if not sip.isdeleted(item):
                    self._cancel_inline_group(item)
            else:
                self._active_inline_item = item
                committing = False
                editor.setFocus()

        editor.returnPressed.connect(finish)
        if kind == "component":
            editor.editingFinished.connect(finish)
        editor.escape_pressed.connect(cancel)
        editor.lost_focus_empty.connect(cancel)
        editor.setFocus()


    def prompt_new_subfolder_in_active_group(self):
        """Create a new subfolder in the active/last focused group."""
        group_name = self.get_active_group()
        if not group_name:
            QMessageBox.information(self, "No Group Available", "Please create an experiment group first.")
            return

        target_rel = f"experiment/{group_name}" if self.root_dir.name not in ("experiment", "experiments") else group_name
        curr = self.tree.currentItem()
        if curr:
            data = curr.data(0, Qt.ItemDataRole.UserRole)
            if data and data.get("type") == "dir" and not data.get("is_group"):
                rel = data.get("rel_path", "")
                grp, _ = self._split_group_and_subpath(rel)
                if grp == group_name:
                    target_rel = rel

        self.prompt_new_folder(target_rel)

    def prompt_new_experiment_in_active_group(self, group=None, subpath=None):
        """Create a new experiment in the active or specified group, generated from group defaults."""
        group_name = group or self.get_active_group()
        if not group_name:
            QMessageBox.information(self, "No Group Available", "Please create an experiment group first.")
            return

        if subpath is None:
            subpath = ""
            curr = self.tree.currentItem()
            if curr:
                data = curr.data(0, Qt.ItemDataRole.UserRole)
                if data and data.get("rel_path"):
                    grp, sub = self._split_group_and_subpath(data["rel_path"])
                    if grp == group_name and data.get("type") == "dir" and not data.get("is_group"):
                        subpath = sub

        parent_rel = (f"experiment/{group_name}" if self.root_dir.name not in ("experiment", "experiments") else group_name)
        if subpath:
            parent_rel += f"/{subpath}"

        def create(name):
            filename = name if name.endswith(".yaml") else f"{name}.yaml"
            rel_path = self._write_experiment_from_defaults(group_name, filename, filename[:-5], subpath=subpath)
            if not rel_path:
                return False
            self._refresh_changed_files(added=[self.root_dir / parent_rel / filename])
            self.select_file(rel_path)
            return True

        self._create_inline_child(parent_rel, "experiment", create)

    def _write_experiment_from_defaults(self, group_name: str, filename: str, exp_id: str, subpath: str = "") -> str | None:
        """Create a new experiment generated directly from group defaults.
        Anything required not in group defaults is included with empty value (null).
        """
        tree = self._model()
        group_obj = tree.group(group_name) if tree else None
        group_paradigm = group_obj.paradigm if group_obj else None
        group_env = group_obj.env if group_obj else None

        if subpath:
            target_dir = (self.root_dir / "experiment" / group_name / subpath) if self.root_dir.name not in ("experiment", "experiments") else (self.root_dir / group_name / subpath)
        else:
            target_dir = (self.root_dir / "experiment" / group_name) if self.root_dir.name not in ("experiment", "experiments") else (self.root_dir / group_name)
        target_dir.mkdir(parents=True, exist_ok=True)
        target_file = target_dir / filename
        if target_file.exists():
            QMessageBox.warning(self, "File Exists", f"Experiment file already exists:\n{target_file}")
            return None

        lines = [
            "# @package _global_",
            "defaults:",
            f"  - {group_name}/_base",
            "",
            f"experiment_id: {exp_id}",
        ]

        # If group defaults do not specify paradigm, prompt it with empty value:
        if not group_paradigm:
            lines.append("paradigm: null")

        # If group defaults do not specify environment, prompt it with empty value:
        if not group_env:
            lines.append("env: null")

        # Methods block (only if group base does not already specify methods)
        if not (group_obj and group_obj.base_methods) and tree and group_paradigm:
            permitted = [a.name for a in tree.agents_for(group_paradigm)]
            agent = permitted[0] if permitted else None
            model = default_method_model(group_obj, tree.models, paradigm=tree.paradigms.get(group_paradigm))
            if agent or model:
                m_name = unique_method_name((), agent, model)
                lines += ["", "methods:", f"  {m_name}:"]
                if agent:
                    lines.append(f"    agent: {agent}")
                if model:
                    lines.append(f"    model: {model}")

        content = "\n".join(lines) + "\n"
        try:
            target_file.write_text(content, encoding="utf-8")
        except OSError as exc:
            QMessageBox.critical(self, "Error Creating Experiment", f"Could not create file:\n{exc}")
            return None

        if subpath:
            return f"experiment/{group_name}/{subpath}/{filename}" if self.root_dir.name not in ("experiment", "experiments") else f"{group_name}/{subpath}/{filename}"
        return f"experiment/{group_name}/{filename}" if self.root_dir.name not in ("experiment", "experiments") else f"{group_name}/{filename}"

    def prompt_new_in_folder(self, folder_rel_path: str):
        """Create a new experiment inside a specific subfolder."""
        group_name, subpath = self._split_group_and_subpath(folder_rel_path)
        self.last_focused_group = group_name
        self.prompt_new_experiment_in_active_group(group=group_name, subpath=subpath)

    def prompt_new_in_group(self, group=None):
        """Create a new experiment, in an existing group or a brand new one."""
        if group:
            self.last_focused_group = group
        self.prompt_new_experiment_in_active_group(group=group)

    def prompt_duplicate(self):
        """Prompt to duplicate the currently selected experiment."""
        if not self.current_rel_path:
            QMessageBox.information(self, "No File Selected", "Please select an experiment YAML file first.")
            return

        source_file = self._config_file(self.current_rel_path)
        if not source_file.exists() or not source_file.is_file():
            QMessageBox.warning(self, "Invalid Selection", "Selected item is not a valid file.")
            return

        stem = source_file.stem
        parent_dir = source_file.parent
        new_name, ok = QInputDialog.getText(
            self, "Duplicate Experiment", f"Duplicate '{stem}' as:",
            QLineEdit.EchoMode.Normal, f"{stem}_copy"
        )
        if not ok or not new_name.strip():
            return

        new_name = new_name.strip()
        new_filename = f"{new_name}.yaml" if not new_name.endswith(".yaml") else new_name
        target_file = parent_dir / new_filename

        if target_file.exists():
            QMessageBox.warning(self, "File Exists", f"Target file already exists:\n{target_file}")
            return

        try:
            raw_text = source_file.read_text(encoding="utf-8")
            # If experiment_id is declared, update it
            try:
                parsed = yaml.safe_load(raw_text)
                if isinstance(parsed, dict) and "experiment_id" in parsed:
                    parsed["experiment_id"] = new_name.replace(".yaml", "")
                    new_text = edit_yaml(raw_text, parsed)
                else:
                    new_text = raw_text
            except Exception:
                new_text = raw_text

            target_file.write_text(new_text, encoding="utf-8")
            self._refresh_changed_files(added=[target_file])
            new_rel = target_file.relative_to(self.root_dir).as_posix()
            self.select_file(new_rel)
        except OSError as exc:
            QMessageBox.critical(self, "Duplicate Error", f"Could not duplicate file:\n{exc}")

    def prompt_duplicate_component_yaml(self, rel_path: str | None = None):
        """Copy a component YAML file while preserving its references to shared code."""
        source_rel = rel_path or self.current_rel_path
        if not source_rel:
            QMessageBox.information(self, "No File Selected", "Please select a component YAML file first.")
            return
        source_file = self._config_file(source_rel)
        if not source_file.is_file():
            QMessageBox.warning(self, "Invalid Selection", "Selected item is not a valid component YAML file.")
            return
        stem = source_file.stem
        new_name, ok = QInputDialog.getText(
            self, "Copy YAML", f"Copy '{stem}' as:", QLineEdit.EchoMode.Normal, f"{stem}_copy"
        )
        if not ok or not new_name.strip():
            return
        new_name = new_name.strip()
        if Path(new_name).name != new_name:
            QMessageBox.warning(self, "Invalid Name", "Enter a file name without a folder path.")
            return
        if new_name.endswith((".yaml", ".yml")):
            new_name = Path(new_name).stem
        target_file = source_file.with_name(f"{new_name}.yaml")
        if target_file.exists():
            QMessageBox.warning(self, "File Exists", f"Target file already exists:\n{target_file}")
            return
        try:
            from src.app.components.configuration import ConfigurationFiles
            from src.app.workspace import WorkspacePaths
            ConfigurationFiles(WorkspacePaths.from_config_root(self.root_dir)).copy(source_file, target_file)
            self._select_created_component_file(target_file)
        except OSError as exc:
            QMessageBox.critical(self, "Copy Error", f"Could not copy YAML file:\n{exc}")

    def prompt_deep_copy_component(self, rel_path: str | None = None):
        """Copy a component YAML file and its associated source directory."""
        source_rel = rel_path or self.current_rel_path
        if not source_rel:
            QMessageBox.information(self, "No File Selected", "Please select a component YAML file first.")
            return
        source_file = self._config_file(source_rel)
        if not source_file.is_file():
            QMessageBox.warning(self, "Invalid Selection", "Selected item is not a valid component YAML file.")
            return
        self.begin_deep_copy_component(source_file)

    def begin_deep_copy_component(self, source_file):
        """Add a blank pending component row; install only when its name is committed."""
        from .component_actions import ComponentDevelopmentActions
        from src.app.services.component_exporter import find_workspace_root
        source_file = Path(source_file)
        try:
            parent_rel = Path(self._config_relative_path(source_file)).parent.as_posix()
        except ValueError:
            parent_rel = "model"
        actions = ComponentDevelopmentActions(find_workspace_root(source_file), self)
        def commit(name):
            copied = actions.deep_copy(source_file, name)
            if copied is None:
                return False
            self._select_created_component_file(copied)
            return True
        self._create_inline_child(parent_rel, "component", commit)

    def _select_created_component_file(self, target_file: Path):
        self._refresh_changed_dirs(Path(target_file).parent)
        self.select_file(self._config_relative_path(Path(target_file)))

    def delete_config(self, rel_path):
        """Delete a config file. Returns (removed, error).

        Opens no dialogs: a modal message box blocks forever when nobody is
        there to dismiss it, so the caller reports the error instead.
        """
        path = self._config_file(rel_path)
        if self._get_installer().is_installed_file(path):
            return False, "Hub component files are read-only. Make a component copy to edit them."
        blocked = deletion_blocked_reason(path)
        if blocked:
            return False, blocked
        try:
            path.unlink()
        except OSError as exc:
            return False, str(exc)
        if self.current_rel_path == rel_path:
            self.current_rel_path = None
        from .config_panel.catalogs import invalidate_config_tree
        invalidate_config_tree()
        self.file_deleted.emit(rel_path)
        self._refresh_changed_files(removed=[path])
        return True, None

    def rename_config(self, rel_path, new_name):
        """Rename a config, keeping experiment_id in step. Returns (new_rel, error)."""
        path = self._config_file(rel_path)
        if self._get_installer().is_installed_file(path):
            return None, "Hub component files are read-only. Make a component copy to edit them."
        new_name = (new_name or "").strip()
        if not new_name:
            return None, "Give the file a name."
        if not new_name.endswith(".yaml"):
            new_name += ".yaml"
        target = path.parent / new_name
        if target == path:
            return rel_path, None
        if target.exists():
            return None, f"{new_name} already exists in this folder."
        try:
            text = path.read_text(encoding="utf-8")
            path.rename(target)
            target.write_text(rename_experiment_text(text, target.stem), encoding="utf-8")
        except OSError as exc:
            return None, str(exc)
        from .config_panel.catalogs import invalidate_config_tree
        invalidate_config_tree()
        new_rel = str(Path(rel_path).parent / new_name)
        self._refresh_changed_files(removed=[path], added=[target])
        self.select_file(new_rel)
        return new_rel, None

    def create_dir(self, parent_rel: str, dir_name: str) -> tuple[str | None, str | None]:
        """Create a new subdirectory inside parent_rel. Returns (new_rel, error)."""
        dir_name = (dir_name or "").strip()
        if not dir_name:
            return None, "Folder name cannot be empty."
        if "/" in dir_name or "\\" in dir_name:
            return None, "Folder name cannot contain slashes."
        parent_dir = self.root_dir / parent_rel
        target_dir = parent_dir / dir_name
        if target_dir.exists():
            return None, f"A folder named '{dir_name}' already exists."
        try:
            target_dir.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            return None, str(exc)
        new_rel = str(target_dir.relative_to(self.root_dir)).replace("\\", "/")
        self._refresh_changed_dirs(target_dir.parent, ensure_expanded=new_rel)
        return new_rel, None

    def rename_dir(self, rel_path: str, new_name: str) -> tuple[str | None, str | None]:
        """Rename a directory. Returns (new_rel, error)."""
        new_name = (new_name or "").strip()
        if not new_name:
            return None, "Folder name cannot be empty."
        if "/" in new_name or "\\" in new_name:
            return None, "Folder name cannot contain slashes."
        old_dir = self.root_dir / rel_path
        if not old_dir.exists() or not old_dir.is_dir():
            return None, f"Folder '{rel_path}' does not exist."
        if self._get_installer().is_installed_file(old_dir):
            return None, "This folder contains Hub component files and cannot be renamed."
        if old_dir.name == new_name:
            return rel_path, None
        new_dir = old_dir.with_name(new_name)
        if new_dir.exists():
            return None, f"A folder named '{new_name}' already exists."
        try:
            old_dir.rename(new_dir)
        except OSError as exc:
            return None, str(exc)
        new_rel = str(new_dir.relative_to(self.root_dir)).replace("\\", "/")
        self.dir_renamed.emit(rel_path, new_rel)
        self._refresh_changed_dirs(new_dir.parent, ensure_expanded=new_rel)
        return new_rel, None

    def move_experiment_yamls(self, rel_paths, target_dir_rel):
        """Preflight a batch before moving experiments within their group."""
        if self.mode not in ("experiment", "experiments"):
            return None, "Experiment moves are only available in the Experiments tree."
        root = self.root_dir.resolve()
        destination = root / target_dir_rel
        moves = []
        try:
            destination.resolve().relative_to(root)
            if not destination.is_dir():
                raise ValueError("The destination folder does not exist.")
            for rel in dict.fromkeys(rel_paths):
                source = root / rel
                source_rel = source.resolve().relative_to(root)
                dest_rel = destination.resolve().relative_to(root)
                group_index = 1 if source_rel.parts[0] in ("experiment", "experiments") else 0
                if source_rel.parts[:group_index + 1] != dest_rel.parts[:group_index + 1]:
                    raise ValueError("Move experiments into a folder in the same group.")
                if source.is_symlink() or not source.is_file() or source.suffix not in (".yaml", ".yml"):
                    raise ValueError("Select experiment YAML files to move.")
                if source.stem == "_base":
                    raise ValueError("Group defaults cannot be moved with experiments.")
                target = destination / source.name
                if target == source:
                    continue
                if target.exists() or any(other == target for _, other in moves):
                    raise ValueError(f"A file named '{source.name}' already exists in that folder.")
                moves.append((source, target))
        except (ValueError, OSError) as exc:
            return None, str(exc)
        moved = []
        try:
            for source, target in moves:
                source.rename(target)
                moved.append((source, target))
        except OSError as exc:
            for source, target in reversed(moved):
                target.rename(source)
            return None, str(exc)
        from .config_panel.catalogs import invalidate_config_tree
        invalidate_config_tree()
        self._refresh_changed_files(removed=[source for source, _ in moves],
                                    added=[target for _, target in moves])
        paths = [target.relative_to(root).as_posix() for _, target in moves]
        if paths:
            self.select_file(paths[0])
        return paths, None

    def _handle_experiment_tree_drop(self, sources, destination):
        result = self.move_experiment_yamls(sources, destination)
        if result[1]:
            QMessageBox.warning(self, "Move Failed", result[1])
        return result

    def move_component_yaml(self, rel_path: str, target_dir_rel: str) -> tuple[str | None, str | None]:
        """Move a YAML within its component category and update install tracking."""
        source = self._config_file(rel_path)
        target_dir = self.root_dir / target_dir_rel
        if self._get_installer().is_installed_file(source):
            return None, "Hub component files are read-only. Make a component copy to edit them."
        if self.mode != "components":
            return None, "YAML moves are only available in the Components tree."
        if not source.is_file() or source.suffix.lower() not in (".yaml", ".yml"):
            return None, "Select a component YAML file to move."
        category = Path(rel_path).parts[0] if Path(rel_path).parts else ""
        try:
            target_dir.resolve().relative_to((self.root_dir / category).resolve())
        except (ValueError, OSError):
            return None, "Move the YAML into a folder under the same component category."
        if not target_dir.is_dir():
            return None, "The destination folder does not exist."
        target = target_dir / source.name
        if target == source:
            return rel_path, None
        if target.exists():
            return None, f"A file named '{source.name}' already exists in that folder."
        try:
            source.rename(target)
        except OSError as exc:
            return None, str(exc)

        new_rel = target.relative_to(self.root_dir).as_posix()
        from .config_panel.catalogs import invalidate_config_tree
        invalidate_config_tree()
        self._refresh_changed_dirs(source.parent, target.parent, ensure_expanded=target_dir_rel)
        self.select_file(new_rel)
        return new_rel, None

    def _handle_component_tree_drop(self, source_rel: str, destination_rel: str):
        """Apply a drag-and-drop move and report any filesystem conflict."""
        result = self.move_component_yaml(source_rel, destination_rel)
        if result[1]:
            QMessageBox.warning(self, "Move Failed", result[1])
        return result

    def delete_dir(self, rel_path: str) -> tuple[bool, str | None]:
        """Delete a directory and all contents. Returns (removed, error)."""
        target = self.root_dir / rel_path
        if not target.exists() or not target.is_dir():
            return False, f"Folder '{rel_path}' does not exist."
        blocked = deletion_blocked_reason(target)
        if blocked:
            return False, blocked
        try:
            shutil.rmtree(target)
        except OSError as exc:
            return False, str(exc)
        if self.current_rel_path and (self.current_rel_path == rel_path or self.current_rel_path.startswith(rel_path + "/")):
            self.current_rel_path = None
        self.dir_deleted.emit(rel_path)
        self._refresh_changed_dirs(target.parent)
        return True, None

    def prompt_new_folder(self, parent_rel_path: str):
        """Prompt to create a new subfolder inside parent_rel_path."""
        def create(name):
            _, err = self.create_dir(parent_rel_path, name)
            if err:
                QMessageBox.warning(self, "Error Creating Folder", err)
                return False
            return True

        self._create_inline_child(parent_rel_path, "folder", create)

    def prompt_rename_dir(self, rel_path: str):
        """Prompt to rename a directory."""
        old_dir = self.root_dir / rel_path
        current_name = old_dir.name
        new_name, ok = QInputDialog.getText(
            self, "Rename Folder", f"New name for folder '{current_name}':",
            QLineEdit.EchoMode.Normal, current_name
        )
        if ok and new_name.strip():
            _, err = self.rename_dir(rel_path, new_name.strip())
            if err:
                QMessageBox.warning(self, "Rename Failed", err)

    def prompt_delete(self, rel_path):
        blocked = deletion_blocked_reason(self._config_file(rel_path))
        if blocked:
            QMessageBox.warning(self, "Cannot delete", blocked)
            return
        answer = QMessageBox.question(
            self, "Delete config",
            f"Delete {rel_path}?\n\nThis file is tracked in git; deleting it here "
            f"removes it from your working tree.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        removed, error = self.delete_config(rel_path)
        if not removed:
            QMessageBox.critical(self, "Delete failed", error or "Unknown error")

    def prompt_delete_files(self, rel_paths):
        """Confirm and delete selected files, reporting any failures together."""
        blocked = [(rel, deletion_blocked_reason(self._config_file(rel))) for rel in rel_paths]
        blocked = [(rel, reason) for rel, reason in blocked if reason]
        if blocked:
            QMessageBox.warning(self, "Cannot delete", "\n".join(f"{rel}: {reason}" for rel, reason in blocked))
            return
        answer = QMessageBox.question(
            self, "Delete configs",
            f"Delete these {len(rel_paths)} files?\n\n" + "\n".join(rel_paths),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        errors = []
        for rel in rel_paths:
            removed, error = self.delete_config(rel)
            if not removed:
                errors.append(f"{rel}: {error or 'Unknown error'}")
        if errors:
            QMessageBox.critical(self, "Delete failed", "\n".join(errors))

    def _get_installer(self):
        try:
            from src.app.components.installer import HubInstaller
            paths = self._workspace_paths()
            return HubInstaller(workspace_dir=paths.root, data_dir=paths.data_dir)
        except Exception:
            return None

    def prompt_delete_dir(self, rel_path):
        full_path = self.root_dir / rel_path
        if not full_path.exists():
            QMessageBox.warning(self, "Cannot delete", f"Folder '{rel_path}' does not exist.")
            return

        installer = self._get_installer()
        comp_meta = installer.find_component_for_path(full_path) if installer else None

        if comp_meta and comp_meta.get("kind") == "model":
            from .component_actions import ComponentDevelopmentActions
            from src.app.components.models import HubComponent
            actions = ComponentDevelopmentActions(installer.workspace_dir, self)
            component = HubComponent.from_dict(comp_meta)
            record = actions.service.state()["records"].get(component.id, {})
            if record.get("source") == "local":
                if actions.delete_local(component, installer):
                    self.dir_deleted.emit(rel_path)
                    self.populate()
                return
        if comp_meta:
            comp_name = comp_meta.get("name") or comp_meta.get("id")
            dlg = ComponentDeleteDialog(rel_path, comp_name, parent=self)
            if dlg.exec() != QDialog.DialogCode.Accepted or dlg.choice == "cancel":
                return
            if dlg.choice == "uninstall":
                if comp_meta.get("kind") == "model":
                    from src.app.components.models import HubComponent
                    try:
                        installer.uninstall(HubComponent.from_dict(comp_meta))
                    except Exception as exc:
                        QMessageBox.warning(self, "Uninstall failed", str(exc))
                        return
                    from .component_actions import ComponentDevelopmentActions
                    ComponentDevelopmentActions(installer.workspace_dir, self).changed(comp_meta["id"], "uninstall")
                else:
                    installer.uninstall_by_metadata(comp_meta)
                self.dir_deleted.emit(rel_path)
                self.populate()
                return
            elif dlg.choice == "delete_only":
                removed, err = self.delete_dir(rel_path)
                if not removed:
                    QMessageBox.critical(self, "Delete failed", err)
                return

        blocked = deletion_blocked_reason(full_path)
        if blocked:
            QMessageBox.warning(self, "Cannot delete", blocked)
            return

        files_count = len(list(full_path.rglob("*")))
        answer = QMessageBox.question(
            self,
            "Delete folder",
            f"Delete folder '{rel_path}' and all contents ({files_count} items)?\n\n"
            f"This removes the folder from your working tree.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        removed, err = self.delete_dir(rel_path)
        if not removed:
            QMessageBox.critical(self, "Delete failed", err)

    def prompt_rename(self, rel_path):
        current = Path(rel_path).stem
        name, ok = QInputDialog.getText(
            self, "Rename", f"New name for '{current}':", QLineEdit.EchoMode.Normal, current
        )
        if ok:
            _, error = self.rename_config(rel_path, name)
            if error:
                QMessageBox.warning(self, "Rename failed", error)

    def _add_context_actions(self, menu, item, items):
        data = item.data(0, Qt.ItemDataRole.UserRole)
        if not data:
            return

        if data["type"] == "file" and self.mode in ("experiments", "experiment"):
            experiment_path = Path(data["rel_path"]).with_suffix("")
            if experiment_path.parts[0] in ("experiment", "experiments"):
                experiment_path = Path(*experiment_path.parts[1:])
            action_copy_name = menu.addAction("Copy Full Experiment Name")
            action_copy_name.triggered.connect(
                lambda: QApplication.clipboard().setText(experiment_path.as_posix())
            )
        selected_data = [selected_item.data(0, Qt.ItemDataRole.UserRole) for selected_item in items]
        if len(selected_data) > 1 and all(
            entry and entry.get("type") == "file" for entry in selected_data
        ):
            return
        if data["type"] == "file":
            action_select = menu.addAction("Open")
            action_select.triggered.connect(lambda: self._on_item_clicked(item, 0))
            action_new_tab = menu.addAction("Open in New Tab")
            action_new_tab.triggered.connect(lambda: self.open_item(item, "tab"))
            action_split = menu.addAction("Open to the Right")
            action_split.triggered.connect(lambda: self.open_item(item, "split"))
            label_dup = (
                "Copy YAML…" if self.mode == "components"
                else "Duplicate Experiment…" if self.mode in ("experiments", "experiment")
                else "Duplicate Config…"
            )
            action_dup = menu.addAction(label_dup)
            action_dup.triggered.connect(
                (lambda: self.prompt_duplicate_component_yaml(data["rel_path"])) if self.mode == "components" else self.prompt_duplicate
            )
            if self.mode == "components":
                from src.app.services.local_components import LocalComponents

                from src.app.services.component_exporter import find_component_assets
                config = Path(data.get("path") or self.root_dir / data["rel_path"])
                from src.app.workspace import WorkspacePaths
                paths = WorkspacePaths.from_config_root(self.root_dir)
                assets = find_component_assets(config, data["rel_path"], workspace_dir=paths)
                if assets.get("meta"):
                    def hide_component():
                        LocalComponents(paths.root).set_hidden(assets["comp_id"])
                        from .config_panel.catalogs import invalidate_config_tree
                        invalidate_config_tree()
                        client = getattr(self.window(), "hub_client", None)
                        if client:
                            client.componentChanged.emit(assets["comp_id"], "visibility")
                            client.indexLoaded.emit(client.components)
                        self.populate()
                    menu.addAction("Hide component", hide_component)
                action_deep = menu.addAction("Create editable copy")
                action_deep.triggered.connect(lambda: self.prompt_deep_copy_component(data["rel_path"]))
            rel = data["rel_path"]
            action_rename = menu.addAction("Rename…")
            action_rename.triggered.connect(lambda: self.prompt_rename(rel))
        elif data["type"] == "dir":
            rel = data["rel_path"]
            dir_path = Path(data["path"])
            is_exp = self.mode in ("experiments", "experiment") or rel.startswith("experiment")
            is_top_group = is_exp and (dir_path.parent == self.root_dir or dir_path.parent.name in ("experiment", "experiments"))
            if is_top_group:
                group_name = dir_path.name
                action_new = menu.addAction("New Experiment in this group…")
                action_new.triggered.connect(lambda: self._create_in_specific_group(group_name))
                action_new_folder = menu.addAction("New Subfolder…")
                action_new_folder.triggered.connect(lambda: self.prompt_new_folder(rel))
                action_refresh = menu.addAction("Refresh Group")
                action_refresh.triggered.connect(self.populate)
            elif is_exp:
                action_new = menu.addAction("New Experiment…")
                action_new.triggered.connect(lambda: self.prompt_new_in_folder(rel))
                action_new_folder = menu.addAction("New Subfolder…")
                action_new_folder.triggered.connect(lambda: self.prompt_new_folder(rel))
                action_rename_dir = menu.addAction("Rename Folder…")
                action_rename_dir.triggered.connect(lambda: self.prompt_rename_dir(rel))
            else:
                if rel == "system":
                    action_new_folder = menu.addAction("New Subfolder…")
                    action_new_folder.triggered.connect(lambda: self.prompt_new_folder(rel))
                else:
                    action_new = menu.addAction("New Component in this category…")
                    cat_name = Path(data["rel_path"]).name
                    action_new.triggered.connect(lambda: self._create_in_specific_component_category(cat_name))
                    action_new_folder = menu.addAction("New Subfolder…")
                    action_new_folder.triggered.connect(lambda: self.prompt_new_folder(rel))
                    if not data.get("is_group"):
                        action_rename_dir = menu.addAction("Rename Folder…")
                        action_rename_dir.triggered.connect(lambda: self.prompt_rename_dir(rel))

        menu.addSeparator()
        action_collapse = menu.addAction("Collapse All")
        action_collapse.triggered.connect(self.collapse_all)
        action_expand = menu.addAction("Expand All")
        action_expand.triggered.connect(self.expand_all)

    def _create_in_specific_group(self, group_name):
        self.prompt_new_in_group(group=group_name)

    def prompt_new_component(self):
        """Prompt to create a new component configuration (agent, env, model, etc.)."""
        categories = ["agent", "env", "model", "data", "eval", "plot", "paradigms", "site", "hydra", "workflow"]
        existing = [p.name for p in self.root_dir.iterdir() if p.is_dir() and not p.name.startswith(".") and p.name not in ("experiment", "experiments")]
        for e in sorted(existing):
            if e not in categories:
                categories.append(e)

        cat, ok = QInputDialog.getItem(
            self, "New Component", "Select or type component category:",
            categories, 0, True
        )
        if not ok or not cat.strip():
            return
        cat = cat.strip()

        name, ok2 = QInputDialog.getText(
            self, "New Component Name", f"Component name in '{cat}':",
            QLineEdit.EchoMode.Normal, "custom"
        )
        if not ok2 or not name.strip():
            return

        name = name.strip()
        filename = f"{name}.yaml" if not name.endswith(".yaml") else name
        target_dir = self.root_dir / cat
        target_dir.mkdir(parents=True, exist_ok=True)
        target_file = target_dir / filename

        if target_file.exists():
            QMessageBox.warning(self, "File Exists", f"Component file already exists:\n{target_file}")
            return

        content = (
            f"# @package {cat}\n"
            f"# Modular component configuration: {cat}/{filename}\n\n"
            f"name: {name.replace('.yaml', '')}\n"
        )
        try:
            target_file.write_text(content, encoding="utf-8")
            self.populate()
            self.select_file(f"{cat}/{filename}")
        except OSError as exc:
            QMessageBox.critical(self, "Error Creating Component", f"Could not create file:\n{exc}")

    def _create_in_specific_component_category(self, cat_name):
        name, ok = QInputDialog.getText(
            self, "New Component", f"New component name in '{cat_name}':",
            QLineEdit.EchoMode.Normal, "custom"
        )
        if not ok or not name.strip():
            return
        name = name.strip()
        filename = f"{name}.yaml" if not name.endswith(".yaml") else name
        target_dir = self.root_dir / cat_name
        target_dir.mkdir(parents=True, exist_ok=True)
        target_file = target_dir / filename
        if target_file.exists():
            QMessageBox.warning(self, "File Exists", f"Component file already exists:\n{target_file}")
            return

        content = (
            f"# @package {cat_name}\n"
            f"# Modular component configuration: {cat_name}/{filename}\n\n"
            f"name: {name.replace('.yaml', '')}\n"
        )
        try:
            target_file.write_text(content, encoding="utf-8")
            self.populate()
            self.select_file(f"{cat_name}/{filename}")
        except OSError as exc:
            QMessageBox.critical(self, "Error", str(exc))

    def prompt_scaffold_component(self):
        """Open the component scaffolding wizard dialog to create a new component plugin."""
        window = self.window()
        if hasattr(window, "scaffold_plugin"):
            window.scaffold_plugin()
        else:
            from .scaffold_dialog import ScaffoldPluginDialog
            from src.app.workspace import WorkspacePaths
            workspace_root = WorkspacePaths.from_config_root(self.root_dir).root
            dialog = ScaffoldPluginDialog(workspace_root=workspace_root, parent=self)
            if dialog.exec() and dialog.scaffold_result and dialog.scaffold_result.success:
                from .config_panel.catalogs import invalidate_config_tree
                invalidate_config_tree()
                self.populate()

    def refresh(self):
        """Refresh disk-backed choices and notify the open editors as well."""
        from .config_panel.catalogs import invalidate_config_tree
        invalidate_config_tree()
        self.populate()
        self.refresh_requested.emit()
