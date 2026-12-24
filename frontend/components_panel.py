"""Dedicated Components panel for managing modular configurations (agent, env, model, paradigms, site, hydra, etc.)."""
from pathlib import Path

from PyQt6.QtCore import Qt, QTimer, pyqtSignal
from PyQt6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QMessageBox,
    QPlainTextEdit,
    QSplitter,
    QStackedWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from src.app.core.provider_discovery import provider_discovery_snapshot
from src.app.workspace import WorkspacePaths

from .config_tree import ConfigTreeWidget
from .config_viewer import ConfigViewer
from .document_tabs import DocumentTabs
from .trash import move_to_trash
from .widgets import YamlHighlighter, label


class ComponentsPanel(QWidget):
    """Panel in Theta-IDE dedicated to modular configuration components outside experiments:
    agent profiles, environment definitions, model architectures, paradigms, site profiles,
    and global configs.
    """
    component_saved = pyqtSignal(str)  # rel_path

    def __init__(self, hub_client=None, log_fn=None, parent=None, *, lazy=False):
        super().__init__(parent)
        self.hub_client = hub_client
        self.log_fn = log_fn or (lambda msg: None)
        self.active_path = None
        self.active_rel_path = None
        self._init_ui()
        self._default_pending = lazy
        self._activation_timer = QTimer(self)
        self._activation_timer.setSingleShot(True)
        self._activation_timer.timeout.connect(self._activate_if_visible)
        if not lazy:
            self.init_default_component()

    def activate(self):
        if self._default_pending:
            self._default_pending = False
            if self.active_path is None:
                self.init_default_component()

    def showEvent(self, event):
        super().showEvent(event)
        # Finish showing the stacked page and its descendants before building
        # and explicitly showing editor cards. Keep native widget creation out
        # of the macOS visibility transition.
        if self._default_pending:
            self._activation_timer.start(0)

    def _activate_if_visible(self):
        if self.isVisible():
            self.activate()

    def _init_ui(self):
        root_layout = QVBoxLayout(self)
        root_layout.setContentsMargins(18, 14, 18, 14)
        root_layout.setSpacing(0)

        # ── Horizontal Splitter ───────────────────────────────────────────────
        self.splitter = QSplitter(Qt.Orientation.Horizontal)

        # 1. Components Tree (extends to top on the left)
        self.components_tree = ConfigTreeWidget(mode="components")
        self.components_tree.document_opener = self._open_from_tree
        self.components_tree.file_selected.connect(self.on_component_selected)
        self.components_tree.file_open_requested.connect(
            lambda path, rel, _target: self.on_component_selected(path, rel, new_tab=True))
        self.components_tree.file_renamed.connect(self._rename_file_tab)
        self.components_tree.dir_renamed.connect(self._rename_folder_tabs)
        self.components_tree.file_deleted.connect(self._remove_missing_tabs)
        self.components_tree.dir_deleted.connect(self._remove_missing_tabs)
        self.splitter.addWidget(self.components_tree)

        # Square buttons located at the top of the filetree
        self.btn_save = self.components_tree.btn_save
        self.btn_plus = getattr(self.components_tree, "btn_plus", getattr(self.components_tree, "btn_new", None))
        self.btn_new = self.btn_plus
        self.btn_hub = self.components_tree.btn_hub
        self.btn_toggle_raw = self.components_tree.btn_toggle_raw
        if self.btn_save is not None:
            self.btn_save.clicked.connect(self.save_current)
        if self.btn_toggle_raw is not None:
            self.btn_toggle_raw.clicked.connect(lambda: self.toggle_raw_preview())

        # 2. Configuration editor and raw YAML preview
        self.content_splitter = QSplitter(Qt.Orientation.Horizontal)

        self.viewer = ConfigViewer(workspace=WorkspacePaths.from_config_root(self.components_tree.root_dir))
        self.viewer.navigation_tree = self.components_tree
        self.viewer.is_component_mode = True
        self.viewer.auto_save = True
        self.viewer.btn_save = self.btn_save
        self.viewer.config_changed.connect(self._on_viewer_changed)
        self.viewer.save_requested.connect(self._on_viewer_saved)
        self.viewer.dirty_state_changed.connect(self.components_tree.set_file_dirty)
        self.viewer.file_renamed.connect(self._on_component_file_renamed)
        self.viewer.edit_code_requested.connect(self.open_active_component_in_editor)
        self.viewer.export_component_requested.connect(self.prompt_export_active_component)
        self.viewer.delete_component_requested.connect(self.prompt_delete_active_component)
        self.viewer.override_requested.connect(self.edit_override)
        self.components_tree.refresh_requested.connect(self._reload_active_config)
        if self.btn_save is not None:
            self.viewer.dirty_changed.connect(self.btn_save.setEnabled)
        self.editor_stack = QStackedWidget()
        empty = label("Select a component", "muted")
        empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.editor_stack.addWidget(empty)
        self.editor_stack.addWidget(self.viewer)
        self.editor_stack.setCurrentWidget(self.viewer)
        self.content_splitter.addWidget(self.editor_stack)

        # 3. Raw YAML Preview Panel (hidden by default)
        raw_panel = QWidget()
        raw_layout = QVBoxLayout(raw_panel)
        raw_layout.setContentsMargins(0, 0, 0, 0)
        raw_layout.setSpacing(6)

        raw_header = QHBoxLayout()
        raw_header.setSpacing(8)
        raw_header.addWidget(label("RAW YAML CONFIG", "eyebrow"))
        raw_header.addStretch()

        btn_close_raw = QToolButton()
        btn_close_raw.setText("✕")
        btn_close_raw.setToolTip("Close raw YAML preview")
        btn_close_raw.clicked.connect(lambda: self.toggle_raw_preview(False))
        raw_header.addWidget(btn_close_raw)
        raw_layout.addLayout(raw_header)

        self.raw_status = label("Source file view", "muted")
        raw_layout.addWidget(self.raw_status)

        self.raw_edit = QPlainTextEdit()
        self.raw_edit.setReadOnly(True)
        self.raw_highlighter = YamlHighlighter(self.raw_edit.document())
        raw_layout.addWidget(self.raw_edit, 1)

        self.raw_panel = raw_panel
        self.raw_panel.hide()
        self.content_splitter.addWidget(raw_panel)

        self.content_splitter.setSizes([1000, 0])
        editor = QWidget()
        editor_layout = QVBoxLayout(editor)
        editor_layout.setContentsMargins(0, 0, 0, 0)
        editor_layout.setSpacing(0)
        self.document_tabs = DocumentTabs(
            self._activate_tab, lambda: self.components_tree.breadcrumb_choices(None, 0, new_tab=True))
        editor_layout.addWidget(self.document_tabs)
        editor_layout.addWidget(self.content_splitter, 1)
        self.splitter.addWidget(editor)
        self.splitter.setSizes([320, 1000])
        root_layout.addWidget(self.splitter, 1)

    def _reload_active_config(self):
        """Apply an explicit tree refresh to the component's open editor."""
        previous_path = self.active_path
        self._remove_missing_tabs()
        if self.active_path is None or self.active_path != previous_path:
            return
        self._activate_tab(self.active_rel_path)
        if self.active_path == previous_path:
            with provider_discovery_snapshot():
                self.viewer.reload_data(force_tree_refresh=False)
                self._update_component_action_buttons()
            self._update_raw_yaml_view()

    def init_default_component(self):
        """Select a default component config if available."""
        for path in sorted(self.components_tree.root_dir.rglob("*.yaml")):
            if path.name.startswith("_"):
                continue
            rel = path.relative_to(self.components_tree.root_dir).as_posix()
            if self.components_tree.select_file(rel):
                return

    def on_component_selected(self, file_path, rel_path, *, new_tab=False):
        """Open a component, or focus its existing tab."""
        return self._activate_tab(Path(rel_path).as_posix(), Path(file_path), new_tab=new_tab)

    def _open_from_tree(self, file_path, rel_path, new_tab):
        return self.document_tabs.open_from_tree(
            lambda separate: self.on_component_selected(file_path, rel_path, new_tab=separate), new_tab)

    def _activate_tab(self, rel_path, file_path=None, *, new_tab=False):
        if rel_path is not None:
            file_path = file_path or self.components_tree._config_file(rel_path)
            if not file_path.is_file():
                return False
            if rel_path == self.document_tabs.current_key and file_path == self.active_path:
                self.components_tree.select_file(rel_path, emit_signal=False)
                return True
        self.viewer.flush_pending_save()
        if self.viewer.is_dirty and not self.viewer.save_to_disk(show_error=True):
            if self.active_rel_path:
                self.components_tree.select_file(self.active_rel_path, emit_signal=False)
            return False
        self.active_path = file_path
        self.active_rel_path = rel_path
        if rel_path is None:
            self.components_tree.current_rel_path = None
            self.components_tree.tree.setCurrentItem(None)
            self.viewer.current_path = self.viewer.current_rel_path = None
            self.editor_stack.setCurrentIndex(0)
        else:
            with provider_discovery_snapshot():
                self.components_tree.select_file(rel_path, emit_signal=False)
                self.viewer.load_file(file_path, rel_path)
                self._update_component_action_buttons()
            self.editor_stack.setCurrentWidget(self.viewer)
            self.document_tabs.show_document(rel_path, file_path.stem, rel_path, new_tab=new_tab)
        self._update_raw_yaml_view()
        return True

    def edit_override(self, rel_path):
        """Open the user's version of an installed component's config file, copying it first if there is none."""
        from src.app.components.configuration import ConfigurationFiles
        paths = WorkspacePaths.from_config_root(self.components_tree.root_dir)
        try:
            target = ConfigurationFiles(paths).create_override(rel_path)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "Could not copy the settings", str(exc))
            return
        self.components_tree.populate(ensure_expanded=Path(rel_path).parent.as_posix())
        self._activate_tab(rel_path, target)

    def close_current_tab(self):
        return self.document_tabs.close_current_tab()

    def _remove_missing_tabs(self, _path=None):
        self.document_tabs.remove_matching(lambda key: not self.components_tree._config_file(key).is_file())

    def _rename_file_tab(self, old_rel, new_rel):
        self.document_tabs.rename(old_rel, new_rel, Path(new_rel).stem, new_rel)
        if old_rel == self.active_rel_path:
            self.active_path = self.viewer.current_path = self.components_tree.root_dir / new_rel
            self.active_rel_path = self.viewer.current_rel_path = new_rel
            self.components_tree.current_rel_path = new_rel
            self.viewer.reload_data(force_tree_refresh=False)
            self._update_component_action_buttons()
            self._update_raw_yaml_view()

    def _rename_folder_tabs(self, old_rel, new_rel):
        for key in self.document_tabs.keys():
            path = Path(key)
            if path.is_relative_to(old_rel):
                self._rename_file_tab(key, (Path(new_rel) / path.relative_to(old_rel)).as_posix())

    def _update_component_action_buttons(self):
        """Update tooltips and state for pencil, export, and trash buttons."""
        if not self.active_path or not self.active_path.exists():
            return
        self.viewer.btn_delete_component.hide()
        try:
            from src.app.services.component_exporter import find_component_assets
            assets = find_component_assets(self.active_path, self.active_rel_path, workspace_dir=WorkspacePaths.from_config_root(self.components_tree.root_dir))
            comp_name = assets["comp_name"]
            target_code = assets["primary_code_file"]

            if hasattr(self.viewer, "btn_edit_code"):
                if target_code and target_code.is_file():
                    self.viewer.btn_edit_code.setToolTip(f"Open {target_code.name} in editor")
                else:
                    self.viewer.btn_edit_code.setToolTip(f"Open {comp_name} source code in editor")

            if hasattr(self.viewer, "btn_export_component"):
                self.viewer.btn_export_component.setToolTip(f"Export '{comp_name}' for Theta Hub or GitHub")

            action = assets["action_type"]
            if action == "uninstall":
                self.viewer.btn_delete_component.setToolTip(f"Uninstall {comp_name}")
            elif action == "delete_config":
                self.viewer.btn_delete_component.setToolTip(f"Delete configuration {self.active_path.name}")
            self.viewer.btn_delete_component.setVisible(action is not None)
        except Exception:
            pass

    def get_settings_manager(self):
        """Resolve a SettingsManager instance from window, parent, or default instance."""
        w = self.window()
        if hasattr(w, "settings_manager") and w.settings_manager is not None:
            return w.settings_manager
        parent = self.parent()
        if parent is not None and hasattr(parent, "settings_manager") and parent.settings_manager is not None:
            return parent.settings_manager
        try:
            from .settings import SettingsManager
            return SettingsManager()
        except Exception:
            return None

    def open_active_component_in_editor(self, file_path=None, rel_path=None):
        """Open the active component's primary source code in an editor."""
        target_cfg = Path(file_path) if file_path else self.active_path
        if not target_cfg or not target_cfg.exists():
            return

        from .component_actions import ComponentDevelopmentActions
        ComponentDevelopmentActions(WorkspacePaths.from_config_root(self.components_tree.root_dir).root, self, self.hub_client).edit(target_cfg)

    def prompt_export_active_component(self, file_path=None, rel_path=None):
        """Export the active component as a Theta Hub package (.zip) or standalone directory."""
        target_cfg = Path(file_path) if file_path else self.active_path
        target_rel = rel_path or self.active_rel_path
        if not target_cfg or not target_cfg.exists():
            return

        if hasattr(self, "viewer") and self.viewer and self.viewer.is_dirty:
            self.save_current()

        from .export_dialog import ExportComponentDialog
        workspace_root = WorkspacePaths.from_config_root(self.components_tree.root_dir).root
        dlg = ExportComponentDialog(
            config_path=target_cfg,
            rel_path=target_rel,
            workspace_root=workspace_root,
            parent=self,
        )
        if dlg.exec() and dlg.export_result and dlg.export_result.success:
            res = dlg.export_result
            self.log_fn(f"Exported component '{dlg.comp_name}' to {res.export_path} ({len(res.files_included)} files).")
            QMessageBox.information(
                self,
                "Component Exported",
                f"Successfully exported component '{dlg.comp_name}'!\n\nDestination:\n{res.export_path}\n\nBundled {len(res.files_included)} files.",
            )

    def prompt_delete_active_component(self, file_path=None, rel_path=None):
        """Uninstall a managed package or delete a standalone configuration."""
        target_cfg = Path(file_path) if file_path else self.active_path
        target_rel = rel_path or self.active_rel_path
        if not target_cfg or not target_cfg.exists():
            return

        from src.app.services.component_exporter import find_component_assets

        from .component_actions import DeleteComponentDialog
        assets = find_component_assets(target_cfg, target_rel, workspace_dir=WorkspacePaths.from_config_root(self.components_tree.root_dir))
        comp_name = assets["comp_name"]
        action = assets["action_type"]
        if action is None:
            return
        is_hub = action == "uninstall"

        # Check settings for confirm_delete
        settings = self.get_settings_manager()
        should_confirm = True
        if settings is not None:
            should_confirm = bool(settings.get("components", "confirm_delete", default=True))

        if should_confirm:
            dlg = DeleteComponentDialog(
                comp_name, assets["owned_paths"], is_hub_installed=is_hub, parent=self
            )
            if dlg.exec() != QDialog.DialogCode.Accepted:
                return
            if dlg.dont_ask_again and settings is not None:
                settings.set("components", "confirm_delete", False)

        try:
            if is_hub:
                installer = self.hub_client.installer if self.hub_client else self.components_tree._get_installer()
                installer.uninstall_by_metadata(assets["meta"])
            else:
                move_to_trash(target_cfg)
        except Exception as exc:
            QMessageBox.warning(self, "Uninstall failed" if is_hub else "Delete failed", str(exc))
            return

        if is_hub:
            self.log_fn(f"Uninstalled component '{comp_name}'.")
        else:
            self.log_fn(f"Deleted configuration '{comp_name}'.")

        from .config_panel.catalogs import invalidate_config_tree
        invalidate_config_tree()
        main_window = self.window()
        config_tabs = getattr(main_window, "config_workspace", None)
        if config_tabs is not None:
            config_tabs.refresh_component_choices()

        # Reload components tree and auto-select fallback
        self.reload_components()

    def hideEvent(self, event):
        super().hideEvent(event)
        if hasattr(self, "viewer") and self.viewer and self.viewer.is_dirty:
            self.save_current()

    def _on_component_file_renamed(self, old_rel, new_rel):
        self.active_path = self.viewer.current_path
        self.active_rel_path = new_rel
        self.document_tabs.rename(old_rel, new_rel, Path(new_rel).stem, new_rel)
        self.components_tree.current_rel_path = new_rel
        self.components_tree.populate()
        self._update_component_action_buttons()
        self._update_raw_yaml_view()

    def _update_raw_yaml_view(self):
        """Refresh raw YAML editor content."""
        if self.raw_panel.isHidden():
            return
        if not self.active_path or not self.active_path.exists():
            self.raw_edit.setPlainText("")
            self.raw_status.setText("No component loaded")
            return
        try:
            content = self.active_path.read_text(encoding="utf-8")
            self.raw_edit.setPlainText(content)
            self.raw_status.setText(f"{self.active_rel_path} • {len(content.splitlines())} lines")
        except Exception as exc:
            self.raw_edit.setPlainText(f"# Error reading file:\n# {exc}")
            self.raw_status.setText(f"Error: {exc}")

    def _on_viewer_changed(self):
        """When viewer data changes, update the raw view if visible."""
        if self.raw_panel.isVisible():
            try:
                yaml_str = self.viewer.config_text()
                self.raw_edit.setPlainText(yaml_str)
                self.raw_status.setText(f"{self.active_rel_path} • modified (unsaved)")
            except Exception:
                pass

    def _on_viewer_saved(self):
        """Fired when viewer saves to disk."""
        if self.viewer.current_path:
            self.components_tree.file_saved(self.viewer.current_path)
        self._update_raw_yaml_view()
        if self.active_rel_path:
            self.log_fn(f"Saved component configuration: {self.active_rel_path}")
            self.component_saved.emit(self.active_rel_path)

    def save_current(self):
        """Save changes to the currently loaded component config."""
        success = self.viewer.save_to_disk()
        if success:
            self._update_raw_yaml_view()
            if self.active_rel_path:
                self.log_fn(f"Saved component configuration: {self.active_rel_path}")
                self.component_saved.emit(self.active_rel_path)

    def new_component(self):
        """Delegate to tree's new component creation dialog."""
        self.components_tree.prompt_new_component()

    def duplicate_component(self):
        """Copy only the selected YAML configuration, sharing its implementation."""
        self.components_tree.prompt_duplicate_component_yaml()

    def deep_copy_component(self):
        """Copy the selected YAML configuration and its implementation."""
        self.components_tree.prompt_deep_copy_component()

    def reload_components(self, target_rel_path: str | None = None, ensure_expanded: str | None = None):
        """Reload the tree and active file from disk without collapsing folders."""
        curr = target_rel_path or self.active_rel_path
        if not ensure_expanded and curr:
            p = Path(curr).parent
            if str(p) and str(p) != ".":
                ensure_expanded = str(p).replace("\\", "/")

        self.components_tree.populate(ensure_expanded=ensure_expanded)
        self._remove_missing_tabs()
        if curr and self.components_tree._config_file(curr).is_file():
            previous_path = self.active_path
            self.components_tree.select_file(curr)
            if self.active_path == previous_path:
                self._reload_active_config()
        elif self.active_path is None:
            # If the current active file no longer exists (e.g. was uninstalled),
            # try to select a sibling file in the same folder first so we don't jump away.
            selected_alt = False
            if curr:
                parent_dir = self.components_tree.root_dir / Path(curr).parent
                if parent_dir.exists() and parent_dir.is_dir():
                    siblings = sorted([p for p in parent_dir.iterdir() if p.is_file() and p.suffix in (".yaml", ".yml")])
                    if siblings:
                        sibling_rel = str(siblings[0].relative_to(self.components_tree.root_dir)).replace("\\", "/")
                        selected_alt = self.components_tree.select_file(sibling_rel)
            if not selected_alt:
                self.init_default_component()

        self.log_fn("Reloaded component files from disk.")

    def toggle_raw_preview(self, checked=None):
        """Show or hide the raw YAML preview panel."""
        if checked is None:
            checked = self.btn_toggle_raw.isChecked()
        else:
            self.btn_toggle_raw.setChecked(checked)
        self.raw_panel.setVisible(checked)
        if hasattr(self, "content_splitter"):
            if checked:
                self.content_splitter.setSizes([600, 420])
                self._update_raw_yaml_view()
            else:
                self.content_splitter.setSizes([1000, 0])

