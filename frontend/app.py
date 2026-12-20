"""Spyder-inspired workspace for configuring and analyzing machine-learning experiments."""
import argparse
import base64
import os
import sys
import time
from datetime import datetime
from pathlib import Path

import yaml

from .startup import mark as startup_mark

startup_mark("app_import_start")

if sys.platform == "darwin" and "QTWEBENGINE_CHROMIUM_FLAGS" not in os.environ:
    os.environ["QTWEBENGINE_CHROMIUM_FLAGS"] = "--disable-gpu"

from PyQt6.QtCore import QByteArray, QEventLoop, QSize, Qt, QTimer, QUrl, pyqtSignal
from PyQt6.QtGui import QAction, QDesktopServices, QFont, QIcon, QKeySequence
from PyQt6.QtWidgets import (
    QApplication,
    QDialog,
    QDockWidget,
    QGridLayout,
    QHBoxLayout,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSplitter,
    QStyle,
    QToolButton,
    QLabel,
    QVBoxLayout,
    QWidget,
)

from src.app.pipeline.result_paths import EXPERIMENT_STAMP_FORMAT, format_run_path, saved_run_id
from src.app.services.config_service import LaunchError
from src.app.user_settings import user_themes_path

from . import wheel_guard
from .about import AboutDialog
from .app_icon import (
    DESKTOP_FILE_NAME,
    ICON_PATH,
    install_desktop_entry,
    macos_icon_png,
    register_windows_app_identity,
    set_windows_app_id,
    window_icon,
)
from .components_panel import ComponentsPanel
from .config_model import config_fingerprint
from .config_panes import ConfigWorkspace
from .config_tree import ConfigTreeWidget
from .config_viewer import ConfigViewer
from .editor_service import EditorService
from .hub import HubClient, HubDialog
from .hub.panel import ComponentHubPanel
from .job_manager import JobManager
from .live_run import LiveRun, LiveRunCache
from .local_backend import LocalBackend
from .model import (
    FINAL_STATUSES,
    LIVE_STATUSES,
    Config,
    Store,
    disk_run,
    remote_run_is_active,
    metric_points,
    metric_points_from_api,
    reads_static_dataset,
    new_run,
    sample,
)
from .monitor import MonitorPanel
from .plugins import CommandRegistry, ExtensionSlotRegistry, PluginManager
from .results.panel import ResultsPanel
from .run_notifier import RunNotifier
from .settings import SettingsManager
from .sidetabs import SideTabs, svg_icon
from .terminal import TerminalPanel
from .theme import STYLE, TYPOGRAPHY_THEMES, ThemeManager, theme_color
from .theme_builder import ThemeBuilder
from .titlebar import apply_title_bar
from .widgets import ToggleSlider, YamlHighlighter, label
from .workflows import WorkflowsPanel

startup_mark("imports_complete")

REPO_ROOT = Path(__file__).resolve().parent.parent  # holds venv/
PERSIST_SECONDS = 5.0  # how often a training run's growing record is saved to the run store

# Metrics the monitor's second chart can show: key -> (card title, chart title, subtitle, value format)


# Panes the default and restored sidebar leave hidden. Workflows run locally only, node by node.
HIDDEN_BY_DEFAULT = {"workflows", "monitor"}

# Tab labels and icons shared by both states of the frontend.
PANELS = {
    "components": ("Components", "components", "Components"),
    "component_hub": ("Component Hub", "hub", "Component Hub"),
    "config": ("Experiment", "config", "Experiment"),
    "workflows": ("Workflows", "workflow", "Workflows"),
    "monitor": ("Training monitor", "monitor", "Monitor"),
    "results": ("Results browser", "results", "Results"),
    "discussion": ("Discussion", "discussion", "Discussion"),
    "knowledge": ("Knowledge Base", "knowledge", "Knowledge"),
    "terminal": ("Terminal", "terminal", "Terminal"),
    "console": ("Console", "console", "Console"),
}



def normalize_menu_shortcut(shortcut_str: str) -> str:
    """Normalize user-entered shortcut string for Qt QKeySequence.

    Replaces 'cmd' and 'command' with 'Ctrl' so that macOS command shortcuts
    are properly parsed by QKeySequence on all platforms.
    """
    if not shortcut_str:
        return ""
    import re
    return re.sub(r"(?i)\b(cmd|command)\b", "Ctrl", str(shortcut_str).strip())


def launch_buttons(window):
    """Buttons that launch the open experiment now."""
    return [window.start_button] if window.start_button is not None else []


def configure_macos_application():
    """Give an unbundled Python process a normal macOS app policy and Dock icon."""
    if sys.platform != "darwin" or QApplication.platformName() != "cocoa":
        return  # other Qt platforms (offscreen) create no NSApplication
    try:
        from AppKit import NSApp, NSApplicationActivationPolicyRegular, NSImage
        from Foundation import NSData
    except ImportError as exc:
        print(f"[ThetaIDE] macOS Dock integration unavailable: {exc}", file=sys.stderr)
        return

    initial_policy = NSApp.activationPolicy()
    accepted = NSApp.setActivationPolicy_(NSApplicationActivationPolicyRegular)
    final_policy = NSApp.activationPolicy()
    print(
        f"[ThetaIDE] macOS activation policy: {initial_policy} -> {final_policy} "
        f"(regular-policy request accepted: {bool(accepted)})",
        file=sys.stderr,
        flush=True,
    )
    if final_policy != NSApplicationActivationPolicyRegular:
        print("[ThetaIDE] macOS refused regular app activation policy; Dock and Mission Control may not work.",
              file=sys.stderr, flush=True)
        return
    if not accepted and initial_policy == final_policy:
        print("[ThetaIDE] macOS app was already using regular activation policy.", file=sys.stderr, flush=True)
    png = macos_icon_png()
    icon = NSImage.alloc().initWithData_(NSData.dataWithBytes_length_(png, len(png)))
    if icon is not None:
        NSApp.setApplicationIconImage_(icon)


def activate_macos_window(window):
    """Activate the configured app and bring its main window forward."""
    if sys.platform != "darwin":
        return
    try:
        from AppKit import (
            NSApp,
            NSApplicationActivateIgnoringOtherApps,
            NSRunningApplication,
        )
    except ImportError:
        return
    running_app = NSRunningApplication.currentApplication()
    activated = running_app.activateWithOptions_(
        NSApplicationActivateIgnoringOtherApps
    )
    window.raise_()
    window.activateWindow()
    print(
        f"[ThetaIDE] macOS activation request accepted={bool(activated)}, active={NSApp.isActive()}, "
        f"policy={NSApp.activationPolicy()}, window_visible={window.isVisible()}, "
        f"bundle_id={running_app.bundleIdentifier()}, app_name={running_app.localizedName()}",
        file=sys.stderr,
        flush=True,
    )

    def report_activation_state():
        print(
            f"[ThetaIDE] macOS activation after 500ms: active={NSApp.isActive()}, "
            f"window_active={window.isActiveWindow()}, window_visible={window.isVisible()}",
            file=sys.stderr,
            flush=True,
        )

    QTimer.singleShot(500, report_activation_state)



def _profile_exists(tree, selector):
    """Whether the tree's workspace resolves ``selector`` to a profile (user file or package)."""
    workspace = getattr(tree, "workspace", None)
    if workspace is None:
        return False
    try:
        return workspace.config_resolver().resolve(selector) is not None
    except ValueError:
        return False


class Window(QMainWindow):
    workspace_requested = pyqtSignal(object)
    closed_without_workspace = pyqtSignal()

    def __init__(self, data_dir, progress=None, workspace=None):
        """`progress(message, fraction)` reports startup steps (the splash screen shows them)."""
        def step(message, fraction):
            startup_mark("phase", message=message)
            if progress is not None:
                progress(message, fraction)
        startup_mark("window_construct_start")
        super().__init__()
        self._initializing = True
        self.resize(1480, 940)
        self.setMinimumSize(1080, 720)
        self.setDockNestingEnabled(True)
        self.has_workspace = data_dir is not None
        if not self.has_workspace:
            self.make_empty_frontend()
            return
        self._startup_validation_pending = True
        self.store = Store(data_dir)

        # --- Unified settings (must be first; everything else reads from it) ---
        step("Loading settings…", 0.02)
        self.settings_manager = SettingsManager(Path(data_dir))
        self.editor_service = EditorService(self.settings_manager, self)
        self.settings_manager.changed.connect(self._on_settings_changed)
        self.zoom_factor = self.settings_manager.zoom
        self.zoom_percent_label = None

        self.theme_manager = ThemeManager(
            user_themes_path(),
            self,
            initial_theme=self.settings_manager.theme,
            initial_zoom=self.zoom_factor,
            typography=self.settings_manager.typography_theme,
            typography_choices=self.settings_manager.typography,
        )
        self.pane_sliders = {}
        self.plugin_sliders = {}
        from src.app.workspace import WorkspacePaths
        data_p = Path(data_dir).resolve()
        ide_data_dir = data_p.parent if data_p.name == "runs" and data_p.parent.name == ".thetaide" else data_p
        paths = WorkspacePaths(workspace or WorkspacePaths.for_process().root, ide_data_dir)
        self.workspace_paths = paths
        workspace_dir = paths.root
        self.setWindowTitle(f"{workspace_dir.name or workspace_dir} · ThetaIDE")
        os.environ.update(paths.process_environment())
        from src.app.services import configure_workspace
        configure_workspace(paths)
        self.extension_slots = ExtensionSlotRegistry(parent=self)
        self.command_registry = CommandRegistry(parent=self)

        step("Discovering plugins…", 0.04)
        self.plugin_manager = PluginManager(
            self, list(paths.app_roots), paths=paths,
            settings_manager=self.settings_manager,
        )
        self.plugin_manager.discover()
        self.hub_client = HubClient(
            workspace_dir=workspace_dir,
            data_dir=ide_data_dir,
            on_change_callback=self._on_hub_component_changed,
            settings_manager=self.settings_manager,
        )
        step("Loading run history…", 0.06)
        from .run_history import RunHistoryLoader
        self.history_loader = RunHistoryLoader(self.store, self)
        self.history_loader.loaded.connect(self._history_loaded)
        errors = []
        self.runs = []
        # catalog.list_runs() entries by (group, experiment_id): every results/logs folder, however it was launched.
        self.disk_entries = {}
        self.backend_connected = False  # True once the training pipeline imports and composes in-process
        self.active_runs: list[dict] = []  # runs training now (several when the queue runs N at once)
        self.selected = None
        self.timer = QTimer(self)
        self.timer.setInterval(350)
        self.timer.timeout.connect(self.tick)
        # Configs compose in-process and training runs as a QProcess: no server to start.
        self.backend = LocalBackend(self, isolate_validation=True, workspace=paths)
        self.jobs = JobManager(
            project_root=workspace_dir,
            logs_dir=WorkspacePaths(workspace_dir, ide_data_dir).results / "logs",
            store_path=paths.jobs / "jobs.db",
            settings_path=self.settings_manager.settings_path,
            enabled_plugins_provider=lambda: list(self.plugin_manager.instances),
            defer_telemetry=True,
            async_snapshots=True,
            parent=self,
        )
        if hasattr(self.jobs, "readiness_changed"):
            self.jobs.readiness_changed.connect(self._on_runner_readiness)
        self.jobs.job_changed.connect(self.on_job_changed)
        self.jobs.job_output.connect(self.on_job_output)
        self.jobs.job_metrics.connect(self.on_job_metrics)
        self.jobs.job_records.connect(self.on_job_records)
        if hasattr(self.jobs, "job_tail_drained"):
            self.jobs.job_tail_drained.connect(self.on_job_tail_drained)
        # (job_id, agent) -> LiveRun: every record a training run reported, with its speed, ETA and events
        self.live_runs: dict[tuple[str, str], LiveRun] = {}
        self._persisted_at: dict[str, float] = {}  # job_id -> when its run was last saved while training
        self.disk_lives = LiveRunCache()  # LiveRuns of runs not followed in this session, read from results/logs
        self.jobs.job_hardware.connect(self.on_job_hardware)
        self.jobs.queue_changed.connect(self.on_queue_changed)
        self.tray = None  # TrayController, set up by main(): closing while training hides to the tray
        self.run_notifier = RunNotifier(self)  # toast or system notification and a chime when a run ends
        self._quitting = False  # an explicit Quit (menu, tray, reload) closes for real
        self._shutting_down = False  # set once closeEvent commits to closing
        self._reload_geometry = None  # fullscreen geometry a reload saves after leaving fullscreen
        self.schema = None
        self.schema_pending = False
        self.compose_serial = 0
        self.compose_timer = QTimer(self)
        self.compose_timer.setSingleShot(True)
        self.compose_timer.setInterval(250)
        self.compose_timer.timeout.connect(self.request_compose)
        self.compose_valid = False
        self.compose_error = None
        self._launch_missing = []
        self.issued_ids = set()
        self.queue_running = False
        self._queue_has_active_jobs = None
        self.active_config_path = None
        self.active_config_rel_path = None
        self.current_experiment = None
        # Created before anything that talks to the backend: its replies arrive on the event loop, which
        # the splash progress steps below spin, so a reply can land before the rest of the window exists.
        self.state_label = label("Idle", "muted")
        self.backend_label = label("", "muted")
        for status in (self.state_label, self.backend_label):
            status.setContentsMargins(12, 0, 12, 0)
        self.pipeline_state = "loading"  # "loading", "ready" or "unavailable"
        self.show_pipeline_state()
        self.fixed_fields = {}
        self.fields = {}
        step("Building the workspace…", 0.08)
        self.make_center()
        step("Starting plugins…", 0.56)
        self.plugin_manager.initialize_plugins()
        # The Settings plugin lists were built before any plugin started, when none could offer a settings
        # page; rebuild them so running plugins get their settings button.
        self.refresh_plugins_ui()
        self.tabs.tabOrderChanged.connect(lambda _: self.save_layout())
        step("Restoring layout…", 0.66)
        self.load_layout()
        self.restore_session()
        if not self.config_workspace.count():
            step("Loading the default experiment…", 0.66)
            self.init_default_experiment()
        self._queue_has_active_jobs = None
        self.on_queue_changed(self.jobs.queue_state())
        if hasattr(self, "settings_manager"):
            self.tabs.set_auto_hide(bool(self.settings_manager.get("sidebar", "auto_hide", default=False)))
        self.tabs.autoHideChanged.connect(self.on_sidebar_auto_hide_changed)
        self.make_menus()
        self.statusBar().setSizeGripEnabled(False)
        self.theme_manager.changed.connect(self.theme_changed)
        self.theme_manager.committed.connect(self.persist_theme_choice)
        step("Applying theme…", 0.68)
        self.theme_changed()
        self.statusBar().addPermanentWidget(self.state_label)
        self.statusBar().addPermanentWidget(self.backend_label)
        self.reload_button = self._make_reload_button()
        self.statusBar().addPermanentWidget(self.reload_button)
        step("Loading runs…", 0.79)
        self.refresh_runs()
        self.update_config()
        if self.runs:
            self.select_run(self.runs[0])
        self.log("ThetaIDE ready. Launch trains on this machine with run_pipeline.py; "
                 "Queue → Start simulated demo needs no training environment.")
        self.reconnect_live_run()
        for error in errors:
            self.log(error)
        if self.theme_manager.error:
            self.log(self.theme_manager.error)
        step("Finishing up…", 0.8)
        self.set_zoom(self.zoom_factor, persist=False)
        self.default_layout = self.saveState()

        # --- Hotkey and Action-key Navigation Manager ---
        from .hotkeys import HotkeyManager
        self.hotkey_manager = HotkeyManager(self, self.settings_manager)
        # The form already reflects this generation. Do not reload it merely
        # because the Experiment pane is selected for the first time.
        fingerprint = config_fingerprint(self.config_tree.root_dir, workspace=self.workspace_paths,
                                         include_recipes=False)
        self._config_fingerprint = fingerprint
        self._config_scan_pending = False
        self._config_scan_timer = QTimer(self)
        self._config_scan_timer.setInterval(2500)
        self._config_scan_timer.timeout.connect(self._check_config_revision)
        if callable(getattr(self.backend, "config_revision", None)):
            self._config_scan_timer.start()
            self.components_panel.component_saved.connect(lambda _path: self._check_config_revision())
        self._pane_save_timer = QTimer(self)
        self._pane_save_timer.setSingleShot(True)
        self._pane_save_timer.setInterval(600)
        self._pane_save_timer.timeout.connect(self._persist_active_pane)
        self._initializing = False
        self._history_complete = False
        startup_mark("window_constructed")

    def button(self, text, callback, primary=False):
        button = QPushButton(text)
        if primary:
            button.setObjectName("primary")
        button.clicked.connect(callback)
        return button

    def _create_sidebar(self):
        self.tabs = SideTabs()
        self.setCentralWidget(self.tabs)

    def _add_panel(self, name, widget):
        self.tabs.addTab(widget, *PANELS[name], tab_id=name)

    def _create_experiment_panel(self, *, workspace_open=True):
        self.config_panel = QWidget()
        layout = QVBoxLayout(self.config_panel)
        layout.setContentsMargins(18, 14, 18, 14)
        layout.setSpacing(0)
        self.config_splitter = QSplitter(Qt.Orientation.Horizontal)
        layout.addWidget(self.config_splitter, 1)
        self.config_tree = ConfigTreeWidget(
            mode="experiments", settings_manager=getattr(self, "settings_manager", None),
            workspace_open=workspace_open,
        )
        self.config_splitter.addWidget(self.config_tree)

    def _set_experiment_editor(self, widget):
        self.config_splitter.addWidget(widget)
        self.config_splitter.setStretchFactor(0, 0)
        self.config_splitter.setStretchFactor(1, 1)
        self.config_splitter.setSizes([270, 1000])

    def make_empty_frontend(self):
        self.setWindowTitle("ThetaIDE")
        self.settings_manager = SettingsManager(None)
        self.theme_manager = ThemeManager(
            user_themes_path(), self, initial_theme=self.settings_manager.theme,
            initial_zoom=self.settings_manager.zoom,
            typography=self.settings_manager.typography_theme,
            typography_choices=self.settings_manager.typography,
        )
        self.settings_manager.changed.connect(self._sync_theme_settings)
        self._create_sidebar()
        self._create_experiment_panel(workspace_open=False)
        open_action = self.make_menus()

        editor = QWidget()
        layout = QGridLayout(editor)
        layout.setContentsMargins(0, 0, 0, 0)
        self.config_workspace = ConfigWorkspace(parent=self, workspace_open=False)
        layout.addWidget(self.config_workspace, 0, 0)
        shortcut = open_action.shortcut().toString(QKeySequence.SequenceFormat.NativeText)
        hint = label(f"{shortcut} to open or create workspace", "muted")
        layout.addWidget(hint, 0, 0, Qt.AlignmentFlag.AlignCenter)
        self._set_experiment_editor(editor)

        for name, (title, _, _) in PANELS.items():
            self._add_panel(name, self.config_panel if name == "config" else QWidget())
            button = self.tabs.tabs[name]["button"]
            if name != "config":
                button.setEnabled(False)
                button.setToolTip(f"Open a workspace to use {title}")
            if name in HIDDEN_BY_DEFAULT:
                self.tabs.set_tab_visible(name, False)
        self.tabs.settings_button.setEnabled(False)
        self.tabs.setCurrentWidget(self.config_panel)
        self.statusBar().setSizeGripEnabled(False)
        self.statusBar().addPermanentWidget(label("No workspace open", "muted"))

    def make_center(self):
        self._create_sidebar()

        # 1. Components Panel
        self.components_panel = ComponentsPanel(hub_client=self.hub_client, log_fn=self.log, parent=self, lazy=True)
        self._add_panel("components", self.components_panel)
        self.component_hub_panel = ComponentHubPanel(
            self.hub_client, self._begin_hub_component_copy, parent=self
        )
        self._add_panel("component_hub", self.component_hub_panel)
        self.components_panel.btn_hub.clicked.connect(self.open_component_hub)

        # 2. Experiment (Config) Panel
        self._create_experiment_panel()
        self.config_tree.file_selected.connect(self.on_config_file_selected)
        self.config_tree.file_open_requested.connect(self.on_config_file_open_requested)
        self.config_tree.file_deleted.connect(self.on_config_file_deleted)
        self.config_tree.dir_deleted.connect(self.on_config_dir_deleted)
        from .site_sync import ExperimentSiteSyncControl, SiteSyncRecords
        # Syncs from any Sync control or a terminal `site sync` reload the runs once each.
        self.site_sync_records = SiteSyncRecords(self.workspace_paths, self)
        self.site_sync_records.recorded.connect(self.request_disk_runs)
        self.experiment_site_sync = ExperimentSiteSyncControl(self.config_tree, button=self.config_tree.btn_sync)
        self.experiment_site_sync.synced.connect(self.site_synced)

        # Square buttons located at the top of the filetree next to 'New' and 'Copy'
        self.btn_save = self.config_tree.btn_save
        self.start_button = self.config_tree.btn_launch
        self.btn_launch = self.config_tree.btn_launch
        self.btn_export = self.config_tree.btn_export
        self.btn_toggle_yaml = self.config_tree.btn_toggle_yaml
        if self.start_button is not None:
            self.start_button.clicked.connect(self.launch_training)
        if self.btn_save is not None:
            self.btn_save.clicked.connect(self.save_current_config)
        if self.btn_export is not None:
            self.btn_export.clicked.connect(self.export_config)
        if self.btn_toggle_yaml is not None:
            self.btn_toggle_yaml.clicked.connect(lambda: self.toggle_yaml_preview())

        # 2. Right Side Section (contains viewer / preview)
        right_panel = QWidget()
        right_layout = QVBoxLayout(right_panel)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.setSpacing(0)

        preview_splitter = QSplitter(Qt.Orientation.Horizontal)
        self.preview_splitter = preview_splitter

        # Config tabs, in panes that split side by side
        self.config_workspace = ConfigWorkspace(
            self.settings_manager, self, workspace=self.workspace_paths,
            navigation_tree=self.config_tree,
        )
        self.config_workspace.auto_save = True
        self.config_workspace.btn_save = self.btn_save
        self.config_workspace.config_changed.connect(self.update_config)
        self.config_workspace.save_requested.connect(self.on_config_saved)
        self.config_workspace.dirty_state_changed.connect(self.config_tree.set_file_dirty)
        self.config_workspace.file_renamed.connect(self.on_config_file_renamed)
        self.config_workspace.current_tab_changed.connect(self.on_config_tab_switched)
        self.config_tree.dir_renamed.connect(self.config_workspace.on_dir_renamed)
        self.config_tree.refresh_requested.connect(self.config_workspace.reload_open_files)
        preview_splitter.addWidget(self.config_workspace)

        # Preview Panel (Hydra YAML - hidden by default!)
        preview_panel = QWidget()
        preview_layout = QVBoxLayout(preview_panel)
        preview_layout.setContentsMargins(0, 0, 0, 0)
        preview_layout.setSpacing(6)

        prev_header = QHBoxLayout()
        prev_header.setSpacing(8)
        prev_header.addWidget(label("RESOLVED HYDRA YAML", "eyebrow"))
        prev_header.addStretch()
        btn_close_prev = QToolButton()
        btn_close_prev.setText("✕")
        btn_close_prev.setToolTip("Close preview and expand config viewer")
        btn_close_prev.clicked.connect(lambda: self.toggle_yaml_preview(False))
        prev_header.addWidget(btn_close_prev)
        preview_layout.addLayout(prev_header)

        self.preview_status = label("Resolved config • waiting for backend", "muted")
        preview_layout.addWidget(self.preview_status)
        self.preview_errors = label("", "configError")
        self.preview_errors.setWordWrap(True)
        self.preview_errors.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.preview_errors.hide()
        preview_layout.addWidget(self.preview_errors)
        self.preview = QPlainTextEdit()
        self.preview.setReadOnly(True)
        self.highlighter = YamlHighlighter(self.preview.document())
        preview_layout.addWidget(self.preview, 1)

        self.builder_status = label("", "muted")
        self.builder_status.setWordWrap(True)
        preview_layout.addWidget(self.builder_status)

        self.preview_panel = preview_panel
        self.preview_panel.hide()  # Hidden by default!
        preview_splitter.addWidget(preview_panel)

        preview_splitter.setSizes([1000, 0])
        right_layout.addWidget(preview_splitter, 1)

        self._set_experiment_editor(right_panel)
        self._add_panel("config", self.config_panel)

        # 3. Workflows Panel (String Diagrams)
        self.workflows_panel = WorkflowsPanel(log_fn=self.log, parent=self, paths=self.workspace_paths,
                                              settings_manager=self.settings_manager)
        self.workflows_panel.run_requested.connect(self.run_workflow)
        self._add_panel("workflows", self.workflows_panel)

        # 4. Training Monitor Panel
        self.monitor = MonitorPanel(self)
        for name in MonitorPanel.EXPOSED:  # existing code and tests reach these through the window
            setattr(self, name, getattr(self.monitor, name))
        self.monitor_panel = self.monitor
        self._add_panel("monitor", self.monitor_panel)

        # 4. Results Browser Panel: every metric of the ticked runs
        self.results_view = ResultsPanel(self.backend, self.settings_manager, load_config=self.load_results_config)
        self.results_view.external_listing.connect(self._results_files_changed)
        self.results_view.artifact_link_failed.connect(lambda message: self.statusBar().showMessage(message, 10000))
        self.results_panel = self.results_view
        self._add_panel("results", self.results_panel)

        from .discussion.panel import DiscussionPanel
        self.discussion_panel = DiscussionPanel(self.workspace_paths, self.settings_manager, backend=self.backend)
        self._add_panel("discussion", self.discussion_panel)

        from .knowledge_panel import KnowledgePanel
        self.knowledge_panel = KnowledgePanel(self.tabs, docs_dir=self.workspace_paths.root / "docs",
                                              settings_manager=self.settings_manager,
                                              archive_dir=self.workspace_paths.knowledge_archive)
        self.knowledge_panel.paths_restored.connect(self._refresh_restored_archive_paths)
        self._add_panel("knowledge", self.knowledge_panel)
        self.results_view.explorer.add_figure_requested.connect(self.open_discussion_figure_picker)

        # 8. Terminal Panel
        command, cwd, env = self.terminal_config()
        self.terminal_panel = TerminalPanel(
            cwd=cwd, parent=self, command=command, env=env, lazy=True,
            startup_command=self.settings_manager.terminal_startup_command,
            show_shell_sidebar=self.settings_manager.terminal_show_shell_sidebar,
        )
        self._add_panel("terminal", self.terminal_panel)

        # 9. Console Panel
        self.console_panel = self.make_console()
        self._add_panel("console", self.console_panel)

        self.settings_panel = self.make_settings()
        self.tabs.set_settings_widget(self.settings_panel)
        self.tabs.currentChanged.connect(self.tab_changed)

    def dock(self, title, name, widget, area):
        dock = QDockWidget(title, self)
        dock.setObjectName(name)
        dock.setWidget(widget)
        self.addDockWidget(area, dock)
        return dock

    def init_default_experiment(self):
        default_exp = None
        exp_dir = self.config_tree.root_dir / "experiment"
        candidates = sorted(
            p for p in exp_dir.rglob("*.yaml")
            if not p.name.startswith("_") and p.is_file() and "/methods/" not in p.as_posix()
        ) if exp_dir.is_dir() else []
        if candidates:
            default_exp = str(candidates[0].relative_to(self.config_tree.root_dir))
        if default_exp:
            self.config_tree.select_file(default_exp)

    def toggle_yaml_preview(self, checked=None):
        if checked is None:
            checked = self.btn_toggle_yaml.isChecked()
        else:
            self.btn_toggle_yaml.setChecked(checked)
        self.preview_panel.setVisible(checked)
        if hasattr(self, "preview_splitter"):
            if checked:
                self.preview_splitter.setSizes([600, 420])
                self.request_compose()
            else:
                self.preview_splitter.setSizes([1000, 0])

    @property
    def config_viewer(self) -> ConfigViewer:
        """The active ConfigViewer."""
        if hasattr(self, "config_workspace") and self.config_workspace is not None:
            return self.config_workspace.current_viewer()
        return None

    def on_config_file_selected(self, file_path, rel_path):
        if hasattr(self, "config_workspace"):
            self.config_workspace.open_file(file_path, rel_path)

    def on_config_file_open_requested(self, file_path, rel_path, target):
        if hasattr(self, "config_workspace"):
            self.config_workspace.open_file(file_path, rel_path, target)

    def on_config_file_deleted(self, rel_path):
        norm = Path(rel_path).as_posix()
        if hasattr(self, "config_workspace"):
            self.config_workspace.close_tabs_matching(lambda p: Path(p).as_posix() == norm)

    def on_config_dir_deleted(self, rel_path):
        norm = Path(rel_path).as_posix()
        if hasattr(self, "config_workspace"):
            self.config_workspace.close_tabs_matching(
                lambda p: Path(p).as_posix() == norm or Path(p).as_posix().startswith(norm + "/")
            )

    def _refresh_restored_archive_paths(self, paths):
        config = self.workspace_paths.config
        if any(path.is_relative_to(config) for path in paths):
            self.config_tree.populate()
            self.components_panel.components_tree.populate()
            self._check_config_revision()
        if any(path.is_relative_to(self.workflows_panel.workflow_dir) for path in paths):
            self.workflows_panel.tree.populate()
        if any(path.is_relative_to(self.workspace_paths.discussion) for path in paths):
            self.discussion_panel.tree.populate()

    def close_active_tab(self):
        panel = self.tabs.currentWidget()
        if panel is self.config_panel:
            panel = self.config_workspace
        close = getattr(panel, "close_current_tab", None)
        if callable(close):
            close()

    def on_config_tab_switched(self, rel_path, viewer):
        if not viewer or not rel_path:
            self.active_config_path = None
            self.active_config_rel_path = None
            self.current_experiment = None
            self._invalidate_compose()
            self.compose_timer.stop()
            for button in launch_buttons(self):
                button.setEnabled(False)
            return

        self.active_config_path = viewer.current_path
        self.active_config_rel_path = rel_path
        if self.btn_save is not None:
            self.btn_save.setEnabled(viewer.is_dirty)

        norm_rel = Path(rel_path).as_posix()
        if norm_rel.startswith("experiment/") and not Path(rel_path).name.startswith("_"):
            exp_name = Path(norm_rel).relative_to("experiment").with_suffix("").as_posix()
            self.current_experiment = exp_name
        else:
            self.current_experiment = None
        if hasattr(self, "config_tree") and self.config_tree is not None:
            self.config_tree.select_file(rel_path, emit_signal=False)

        if Path(rel_path).name.startswith("_") or not norm_rel.startswith("experiment/"):
            is_group_base = viewer._is_base_config()
            self._invalidate_compose()
            self.compose_timer.stop()
            self.update_launch_state()
            if getattr(self, "preview_status", None) is not None:
                self.preview_status.setText("Template configuration • not directly executable")
            if getattr(self, "preview_errors", None) is not None:
                self.preview_errors.hide()
            if getattr(self, "builder_status", None) is not None:
                self.builder_status.setObjectName("muted")
                self.builder_status.setText(
                    "Group defaults: inherited by every experiment in this folder and its subfolders."
                    if is_group_base else "Not an experiment: files starting with _ are not read."
                )
                self.builder_status.setStyle(self.builder_status.style())
            if getattr(self, "preview", None) is not None:
                if getattr(viewer, "current_path", None) and viewer.current_path.is_file():
                    description = ("Every experiment in this folder and its subfolders inherits these settings."
                                   if is_group_base else "Files starting with _ are not read.")
                    self.preview.setPlainText(f"# {viewer.current_path.name} (Template)\n# {description}\n\n" + viewer.current_path.read_text(encoding="utf-8"))
                else:
                    self.preview.setPlainText("# Group Defaults" if is_group_base else "# Template Configuration")
            if hasattr(self, "plugin_manager"):
                self.plugin_manager.notify_experiment_changed(self.current_experiment, self.active_config_path)
            return

        self.update_config()
        if hasattr(self, "plugin_manager"):
            self.plugin_manager.notify_experiment_changed(self.current_experiment, self.active_config_path)

    def duplicate_experiment(self):
        self.config_tree.prompt_duplicate()

    def save_current_config(self):
        viewer = self.config_viewer
        if viewer:
            ok = viewer.save_to_disk()
            if ok and viewer.current_rel_path:
                self.statusBar().showMessage(f"Saved {viewer.current_rel_path}", 4000)

    def on_config_saved(self, saved=None):
        viewer = self.config_viewer
        saved_viewer = saved if saved is not None else viewer
        if saved_viewer is not None and saved_viewer.current_path:
            self.config_tree.file_saved(saved_viewer.current_path)
        if viewer and viewer.current_rel_path:
            self.statusBar().showMessage(f"Saved {viewer.current_rel_path}", 4000)
        if saved is not None and saved is viewer and Window._last_check_covers(self, viewer):
            return  # the check already requested for this exact content stays valid
        self.compose_timer.start()  # debounced: an edit's config_changed has usually queued one already

    def _last_check_covers(self, viewer):
        """Whether the latest validation request checked `viewer`'s content as it now is on disk.

        Saving can drop blocks an edit emptied, so the saved text is compared with the draft that was checked; any
        edit since that request has advanced compose_serial."""
        request = getattr(self, "_compose_request", None)
        if request is None or request[0] != self.compose_serial or request[1] is None:
            return False
        return request[1] == viewer.config_text()

    def on_config_file_renamed(self, old_rel, new_rel):
        viewer = self.config_viewer
        if viewer:
            self.active_config_path = viewer.current_path
        self.active_config_rel_path = new_rel

        norm_rel = Path(new_rel).as_posix()
        if norm_rel.startswith("experiment/") and not Path(new_rel).name.startswith("_"):
            exp_name = Path(norm_rel).relative_to("experiment").with_suffix("").as_posix()
            self.current_experiment = exp_name
            if self.start_button is not None:
                self.start_button.setToolTip(f"Train {exp_name} through the backend (F5)")
        else:
            self.current_experiment = None

        self.config_tree.current_rel_path = new_rel
        self.config_tree.populate()
        self.statusBar().showMessage(f"Renamed to {new_rel}", 4000)
        self.request_compose()
        if hasattr(self, "plugin_manager"):
            self.plugin_manager.notify_experiment_changed(self.current_experiment, self.active_config_path)

    def make_console(self):
        panel = QWidget()
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(18, 16, 18, 14)
        layout.setSpacing(10)

        header = QHBoxLayout()
        header.setSpacing(8)
        header.addWidget(label("CONSOLE / SYSTEM OUTPUT", "eyebrow"))
        header.addStretch()
        for cmd_name, desc in (
            ("status", "Show active training and run summary"),
            ("config", "Show pipeline config command"),
            ("help", "List available console commands"),
        ):
            btn = QPushButton(f"› {cmd_name}")
            btn.setToolTip(desc)
            btn.clicked.connect(lambda _, c=cmd_name: self.run_quick_command(c))
            header.addWidget(btn)
        header.addWidget(self.button("Clear output", self.console_clear))
        layout.addLayout(header)

        self.console = QPlainTextEdit()
        self.console.setReadOnly(True)
        self.console.setMaximumBlockCount(3000)
        layout.addWidget(self.console, 1)

        self.command = QLineEdit()
        self.command.setPlaceholderText("Console › help, status, config, clear (see Terminal tab for system shell)")
        self.command.returnPressed.connect(self.console_command)
        layout.addWidget(self.command)
        return panel

    def console_clear(self):
        if hasattr(self, "console"):
            self.console.clear()

    def make_settings(self):
        from .settings_view import SettingsView
        self.settings_view = SettingsView(self, lazy=True)
        return self.settings_view


    def settings_theme_selected(self, theme_name):
        if theme_name and theme_name != self.theme_manager.active["name"]:
            theme = self.theme_manager.themes().get(theme_name)
            if theme:
                self.select_theme(theme)

    def terminal_config(self):
        """(argv or None for auto-detect, start folder, extra env) from the [terminal] settings."""
        from .terminal.pty_session import parse_shell_command, venv_environment

        sm = getattr(self, "settings_manager", None)
        workspace = self.workspace_paths
        if sm is None:
            return None, str(workspace.root), {}
        command = parse_shell_command(sm.terminal_shell)
        if sm.terminal_shell and command is None:
            self.log(f"[terminal] Shell '{sm.terminal_shell}' not found; using the default shell.")
        cwd = workspace.root / Path(sm.terminal_cwd).expanduser()
        if not cwd.is_dir():
            cwd = workspace.root
        env = venv_environment(Path(sys.prefix)) if sm.terminal_activate_venv and sys.prefix != sys.base_prefix else {}
        return command, str(cwd), env

    def _sync_theme_settings(self):
        settings = self.settings_manager
        new_theme = settings.theme
        if new_theme != self.theme_manager.active.get("name") and not self.theme_manager.select_by_name(new_theme):
            self.log(f"[settings] Unknown theme '{new_theme}' in settings.toml; keeping current theme.")
        if settings.typography_theme not in TYPOGRAPHY_THEMES:
            self.log(f"[settings] Unknown typography theme '{settings.typography_theme}' in settings.toml; using Theta.")
        self.theme_manager.set_typography(settings.typography_theme, settings.typography)

    def _on_settings_changed(self):
        """Called when settings.toml changes on disk (or when the app mutates it).

        Applies any differences to the live UI — theme, sidebar visibility, etc.
        Designed to be idempotent so redundant calls are harmless.
        """
        if not hasattr(self, "settings_manager"):
            return

        if hasattr(self, "reload_button"):
            self.reload_button.setVisible(self.settings_manager.show_reload_button)

        if hasattr(self, "tabs"):
            self.tabs.set_settings_button_logo(self.settings_manager.settings_button_logo)

        # --- Terminal: appearance applies immediately, shell settings on launch ---
        if hasattr(self, "terminal_panel"):
            command, cwd, env = self.terminal_config()
            self.terminal_panel.configure(
                command=command, cwd=cwd, env=env,
                startup_command=self.settings_manager.terminal_startup_command,
                show_shell_sidebar=self.settings_manager.terminal_show_shell_sidebar,
            )

        self._sync_theme_settings()

        # --- Sidebar visibility hot-reload ---
        known_set = set(self.settings_manager.sidebar_order)
        visible_set = set(self.settings_manager.sidebar_visible)
        if known_set and hasattr(self, "tabs"):
            for pid in self.tabs.tab_order:
                if pid not in known_set:
                    continue  # plugin tab not in settings — leave it alone
                should_be = pid in visible_set or (pid == "monitor" and bool(self._queue_has_active_jobs))
                if self.tabs.is_tab_visible(pid) != should_be:
                    self.tabs.set_tab_visible(pid, should_be)
                    if hasattr(self, "pane_sliders") and pid in self.pane_sliders:
                        slider = self.pane_sliders[pid]
                        slider.blockSignals(True)
                        slider.setChecked(should_be)
                        slider.blockSignals(False)
            if hasattr(self, "pane_sliders"):
                self.update_pane_sliders_state()

        # --- Hotkeys hot-reload ---
        if hasattr(self, "settings_action_key_combo"):
            cur = self.settings_manager.action_key.lower()
            idx = self.settings_action_key_combo.findData(cur)
            if idx >= 0:
                if self.settings_action_key_combo.currentIndex() != idx:
                    self.settings_action_key_combo.blockSignals(True)
                    self.settings_action_key_combo.setCurrentIndex(idx)
                    self.settings_action_key_combo.blockSignals(False)
            else:
                self.settings_action_key_combo.blockSignals(True)
                self.settings_action_key_combo.addItem(cur.replace("_", "+").upper(), cur)
                self.settings_action_key_combo.setCurrentIndex(self.settings_action_key_combo.count() - 1)
                self.settings_action_key_combo.blockSignals(False)

        # --- Zoom factor hot-reload ---
        new_zoom = self.settings_manager.zoom
        zoom_timer = getattr(self, "_zoom_persist_timer", None)
        if (zoom_timer is None or not zoom_timer.isActive()) and abs(new_zoom - self.zoom_factor) > 1e-4:
            self.set_zoom(new_zoom, persist=False)

        # --- Menu Shortcuts hot-reload ---
        if hasattr(self, "menu_actions"):
            for aid, action in self.menu_actions.items():
                default_sc = action.property("_default_sc") or ""
                sc = self.settings_manager.get("shortcuts", aid, default=default_sc)
                if sc is None:
                    sc = default_sc
                norm = normalize_menu_shortcut(sc)
                if norm:
                    seq = QKeySequence(norm)
                    if seq in QKeySequence.keyBindings(QKeySequence.StandardKey.Open):
                        action.setShortcut(QKeySequence(default_sc))
                    elif aid == "zoom_in":
                        shortcuts = [seq]
                        if norm.endswith("+"):
                            shortcuts.append(QKeySequence(norm[:-1] + "="))
                        elif norm.endswith("="):
                            shortcuts.append(QKeySequence(norm[:-1] + "+"))
                        action.setShortcuts(shortcuts)
                    else:
                        action.setShortcut(seq)
                else:
                    action.setShortcut(QKeySequence())

        # SettingsView subscribes directly to SettingsManager.changed.

    def _on_action_key_changed(self, index):
        if not hasattr(self, "settings_action_key_combo"):
            return
        val = self.settings_action_key_combo.itemData(index)
        if val:
            self.settings_manager.set("hotkeys", "action_key", val)
            self.statusBar().showMessage(f"Action Key set to {val.replace('_', ' ').title()}", 3000)

    def switch_to_pane(self, target: str | int) -> bool:
        """Switch to a pane by name or numeric index [0, 1, 2, ...]."""
        if hasattr(self, "hotkey_manager"):
            if isinstance(target, int):
                return self.hotkey_manager.switch_to_pane_by_index(target)
            return self.hotkey_manager.switch_to_pane(str(target))
        return False

    def on_sidebar_auto_hide_changed(self, enabled):
        """Keep the menu item and the Settings switch in step, and remember the choice."""
        for control in (getattr(self, "auto_hide_action", None), getattr(self, "auto_hide_slider", None)):
            if control is not None and control.isChecked() != enabled:
                control.blockSignals(True)
                control.setChecked(enabled)
                control.blockSignals(False)
        if hasattr(self, "settings_manager"):
            self.settings_manager.set("sidebar", "auto_hide", enabled)
        self.statusBar().showMessage(
            "Sidebar auto-hide on: hover the left edge to show it." if enabled else "Sidebar docked.", 4000)

    def on_pane_slider_toggled(self, pane_id, checked):
        # Count the other panes, so the guard holds whether or not this slider has already flipped
        others_visible = sum(1 for pid, s in self.pane_sliders.items() if pid != pane_id and s.isChecked())
        if not checked and others_visible == 0:
            slider = self.pane_sliders.get(pane_id)
            if slider:
                slider.blockSignals(True)
                slider.setChecked(True)
                slider.blockSignals(False)
            self.statusBar().showMessage("At least one panel must remain visible in the sidebar.", 3000)
            return

        self.tabs.set_tab_visible(pane_id, checked)
        self.update_pane_sliders_state()
        self.save_layout()

    def on_plugin_slider_toggled(self, plugin_id, checked):
        if not hasattr(self, "plugin_manager"):
            return
        if checked:
            success = self.plugin_manager.enable_plugin(plugin_id)
            if success:
                name = self.plugin_manager.manifests[plugin_id].name
                self.statusBar().showMessage(f"Activated plugin: {name}", 4000)
            else:
                slider = self.plugin_sliders.get(plugin_id)
                if slider:
                    slider.blockSignals(True)
                    slider.setChecked(False)
                    slider.blockSignals(False)
                self.statusBar().showMessage(f"Failed to activate plugin: {plugin_id}", 4000)
        else:
            if not self.plugin_manager.disable_plugin(plugin_id):
                slider = self.plugin_sliders.get(plugin_id)
                if slider:
                    slider.blockSignals(True)
                    slider.setChecked(True)
                    slider.blockSignals(False)
                return
            manifest = self.plugin_manager.manifests.get(plugin_id)
            name = manifest.name if manifest else plugin_id
            self.statusBar().showMessage(f"Deactivated plugin: {name}", 4000)

        # Extension slots update live, but rebuild the open config editor too
        # so plugin contributions are immediately reflected in its method rows.
        viewer = getattr(self, "config_viewer", None)
        if viewer is not None and hasattr(viewer, "_render_boxes"):
            viewer._render_boxes()
        self.save_layout()

    def _create_plugin_card(self, pid: str, manifest):
        from .config_panel.controls import ConfigBox
        from .settings_controls import settings_row

        actions = []
        is_enabled = self.plugin_manager.is_plugin_enabled(pid)
        slider = ToggleSlider(checked=is_enabled)
        slider.setToolTip(f"Enable or disable {manifest.name}")
        slider.setAccessibleName(f"Toggle {manifest.name} plugin")
        slider.toggled.connect(lambda chk, p=pid: self.on_plugin_slider_toggled(p, chk))
        self.plugin_sliders[pid] = slider

        instance = self.plugin_manager.instances.get(pid)
        has_settings = False
        if instance and hasattr(instance, "get_settings_widget"):
            has_settings = True
        elif hasattr(manifest, "extra") and isinstance(manifest.extra, dict) and manifest.extra.get("has_settings", False):
            has_settings = True

        if has_settings:
            btn_settings = QToolButton()
            btn_settings.setIcon(svg_icon("settings", {(QIcon.Mode.Normal, QIcon.State.Off): "text"}))
            btn_settings.setToolTip(f"{manifest.name} Settings")
            btn_settings.setFixedSize(28, 28)
            btn_settings.setIconSize(QSize(16, 16))
            # The app style pads buttons 7px 12px, which leaves a 28px button ~4px for its icon.
            btn_settings.setStyleSheet("QToolButton { padding: 0; }")
            btn_settings.setCursor(Qt.CursorShape.PointingHandCursor)
            btn_settings.clicked.connect(lambda _, p=pid: self.open_plugin_settings(p))
            actions.append(btn_settings)

        if not manifest.is_core:
            btn_trash = QToolButton()
            # Themed like the settings button: loaded plainly, its currentColor strokes draw black on dark themes.
            trash = svg_icon("trash", {(QIcon.Mode.Normal, QIcon.State.Off): "text"})
            btn_trash.setIcon(trash if not trash.isNull() else self.style().standardIcon(QStyle.StandardPixmap.SP_TrashIcon))
            btn_trash.setToolTip(f"Uninstall {manifest.name}")
            btn_trash.setFixedSize(28, 28)
            btn_trash.setIconSize(QSize(16, 16))
            btn_trash.setCursor(Qt.CursorShape.PointingHandCursor)
            btn_trash.setStyleSheet("QToolButton { padding: 0; }")
            btn_trash.clicked.connect(lambda _, p=pid: self.uninstall_plugin_from_settings(p))
            actions.append(btn_trash)

        card = ConfigBox(section=pid)
        card.add_layout(settings_row(manifest.name, slider, actions=actions,
                                     help_text=manifest.description or "",
                                     tooltip=f"{manifest.name} · v{manifest.version}"))
        return card

    def refresh_plugins_ui(self):
        self.plugin_sliders = {}

        cards = getattr(self, "plugin_cards", None)
        if cards is None:
            return

        while cards.count():
            widget = cards.takeAt(0).widget()
            widget.hide()
            widget.deleteLater()

        plugins = sorted(self.plugin_manager.manifests.values(), key=lambda manifest: not manifest.is_core)
        for manifest in plugins:
            cards.addWidget(self._create_plugin_card(manifest.id, manifest))
        if not plugins:
            cards.addWidget(label("No plugins installed.", "muted"))

    def uninstall_plugin_from_settings(self, plugin_id: str):
        if not hasattr(self, "plugin_manager"):
            return
        manifest = self.plugin_manager.manifests.get(plugin_id)
        name = manifest.name if manifest else plugin_id
        reply = QMessageBox.question(
            self,
            "Uninstall Plugin",
            f"Are you sure you want to uninstall '{name}'?\nThis will remove its files and disable the plugin.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return

        self.plugin_manager.uninstall_plugin(plugin_id)

        # Let the Hub refresh its installed-status badge if it's open.
        if hasattr(self, "hub_client"):
            self.hub_client.refresh_installed_status()

        self.refresh_plugins_ui()
        self.save_layout()
        self.statusBar().showMessage(f"Uninstalled plugin: {name}", 4000)

    def open_plugin_settings(self, plugin_id: str):
        from PyQt6.QtWidgets import QDialogButtonBox, QMessageBox, QVBoxLayout
        
        instance = self.plugin_manager.instances.get(plugin_id)
        if not instance:
            QMessageBox.information(self, "Plugin Disabled", "Please enable the plugin first to configure its settings.")
            return
            
        context = self.plugin_manager.contexts.get(plugin_id)
        settings_widget = None
        if hasattr(instance, "get_settings_widget"):
            settings_widget = instance.get_settings_widget(context)
            
        if not settings_widget:
            QMessageBox.information(self, "No Settings", f"The plugin '{plugin_id}' has no configurable settings.")
            return
            
        dialog = QDialog(self)
        manifest = self.plugin_manager.manifests.get(plugin_id)
        name = manifest.name if manifest else plugin_id
        dialog.setWindowTitle(f"{name} Settings")
        dialog.setMinimumWidth(400)
        
        layout = QVBoxLayout(dialog)
        layout.addWidget(settings_widget)
        
        btn_box = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok)
        btn_box.accepted.connect(dialog.accept)
        layout.addWidget(btn_box)
        
        dialog.exec()

    def _on_hub_component_changed(self, component_id: str, action: str):
        from .config_panel.catalogs import invalidate_config_tree
        invalidate_config_tree()

        # The last compose result describes the providers before this change.
        # Invalidate it now and debounce a fresh check, including suite installs
        # that emit several dependency events in the same transaction.
        if action in ("install", "uninstall", "copy", "delete") and getattr(self, "current_experiment", None):
            self.update_config()

        comp = self.hub_client.get_component(component_id) if hasattr(self, "hub_client") else None

        # Determine the config group to reveal (e.g. "agent", "model", "env", "experiment")
        target_folder = None
        target_config_rel = None
        if comp:
            folder_map = {
                "method": "agent",
                "model": "model",
                "env": "env",
                "experiment": "experiment",
            }
            target_folder = folder_map.get(comp.kind)
            if target_folder:
                target_config_rel = f"{target_folder}/{comp.id}.yaml"

        if comp and action in ("install", "copy"):
            from src.app.core.provider_catalog import get_catalog
            package = get_catalog(self.workspace_paths).package(comp.id)
            selectors = list((package.manifest if package else comp.extra).get("payload", {}).get("configs", {}))
            if selectors:
                target_config_rel = selectors[0]

        # Refresh components panel and config tree so added or removed YAMLs update immediately without collapsing folders
        if hasattr(self, "components_panel") and self.components_panel is not None:
            self.components_panel.reload_components(
                target_rel_path=target_config_rel if action in ("install", "copy") else None,
                ensure_expanded=target_folder,
            )
        if hasattr(self, "config_tree") and self.config_tree is not None:
            self.config_tree.populate(ensure_expanded=target_folder)
        if hasattr(self, "config_workspace") and self.config_workspace is not None:
            self.config_workspace.refresh_component_choices()
        # Site sync controls follow installed scheduler components; they never poll.
        from .site_sync import SiteSyncControl
        for control in self.findChildren(SiteSyncControl):
            control.refresh_availability()

        # Panels belong to the package's plugin capabilities, whatever kind the package is.
        from src.app.core.provider_catalog import get_catalog
        manager = getattr(self, "plugin_manager", None)
        installed = get_catalog(self.workspace_paths).package(component_id)
        panels = [c.id for c in installed.capabilities if c.kind == "plugin"] if installed is not None else []
        if manager is not None:
            panels += [pid for pid, m in manager.manifests.items()
                       if isinstance(m.extra, dict) and m.extra.get("package_id") == component_id and pid not in panels]
        if manager is None or not panels:
            self.statusBar().showMessage(f"Hub {action} finished: {component_id}", 4000)
            return

        if action == "uninstall":
            # Deactivate any running instance before discover() prunes its manifest.
            for pid in panels:
                if pid in manager.instances:
                    manager.disable_plugin(pid)
                manager.manifests.pop(pid, None)
                manager.enabled_states.pop(pid, None)
            manager.save_states()

        # Sync manifests with the current filesystem state.
        manager.discover()

        if action == "install":
            # Auto-enable if the user had it enabled before (e.g. re-installing).
            for pid in panels:
                if pid in manager.manifests and manager.is_plugin_enabled(pid) and pid not in manager.instances:
                    manager.enable_plugin(pid)

        self.refresh_plugins_ui()
        self.save_layout()
        self.statusBar().showMessage(f"Hub {action} finished: {component_id}", 4000)

    def open_component_hub(self):
        if self.has_workspace:
            self.tabs.setCurrentWidget(self.component_hub_panel)

    def _begin_hub_component_copy(self, config_path: Path):
        self.tabs.setCurrentWidget(self.components_panel)
        self.components_panel.components_tree.begin_deep_copy_component(config_path)

    def open_plugin_hub(self):
        """App plugins from the Hub; experiment components live in the Component Hub panel."""
        if hasattr(self, "hub_client"):
            dialog = HubDialog(self.hub_client, parent=self)
            dialog.exec()
            dialog.deleteLater()  # its view stays connected to the shared client until deleted

    def update_pane_sliders_state(self):
        visible_sliders = [s for s in self.pane_sliders.values() if s.isChecked()]
        if len(visible_sliders) == 1:
            visible_sliders[0].setEnabled(False)
            visible_sliders[0].setToolTip("At least one panel must remain visible in the sidebar")
        else:
            for s in self.pane_sliders.values():
                s.setEnabled(True)
                s.setToolTip("Show or hide this panel in the sidebar")

    def reset_sidebar_layout(self):
        default_order = [
            "components",
            "component_hub",
            "config",
            "workflows",
            "monitor",
            "results",
            "discussion",
            "knowledge",
            "terminal",
            "console",
        ]
        self.tabs.clear_bins(emit=False)
        self.tabs.apply_tab_order(default_order)
        # Every tab, not only those with a switch: a plugin's tab must come back too.
        def shown(pid):
            entry = self.tabs.tabs.get(pid) or {}
            return ((pid not in HIDDEN_BY_DEFAULT and entry.get("shown_by_default", True))
                    or (pid == "monitor" and bool(self._queue_has_active_jobs)))

        for pid in list(self.tabs.tabs):
            self.tabs.set_tab_visible(pid, shown(pid))
        for pid, slider in self.pane_sliders.items():
            slider.blockSignals(True)
            slider.setChecked(shown(pid))
            slider.setEnabled(True)
            slider.blockSignals(False)
        self.save_layout()
        self.statusBar().showMessage("Restored default sidebar panels and order.", 4000)

    def save_layout(self):
        if not hasattr(self, "settings_manager") or self._shutting_down:
            # Shutdown removes each plugin's tab. That isn't the user's layout, and each save
            # rebuilt the open experiment three times, flashing its boxes as windows.
            return
        try:
            order = list(self.tabs.tab_order)
            visible = [pid for pid in order if self.tabs.is_tab_visible(pid)]
            self.settings_manager.persist_many("sidebar", {
                "order": order,
                "visible": visible,
                "bins": self.tabs.bins_state(),
            })
        except Exception as exc:
            self.log(f"Failed to save sidebar layout: {exc}")

    def load_layout(self):
        if not hasattr(self, "settings_manager"):
            return
        try:
            order = self.settings_manager.sidebar_order
            visible_set = set(self.settings_manager.sidebar_visible)
            known_set = set(order)  # tabs settings.toml explicitly knows about
            bins = self.settings_manager.get("sidebar", "bins", default=[])
            self.tabs.set_bins(bins if isinstance(bins, list) else [])
            if order:
                self.tabs.apply_tab_order(order)
            for pid in self.tabs.tab_order:
                if pid not in known_set:
                    # Plugin-added tab not yet in settings: it keeps the visibility its plugin
                    # asked for (the user hasn't chosen yet; save_layout will persist it the
                    # next time the layout changes)
                    continue
                is_visible = pid in visible_set or (pid == "monitor" and bool(self._queue_has_active_jobs))
                self.tabs.set_tab_visible(pid, is_visible)
                if hasattr(self, "pane_sliders") and pid in self.pane_sliders:
                    slider = self.pane_sliders[pid]
                    slider.blockSignals(True)
                    slider.setChecked(is_visible)
                    slider.blockSignals(False)
            if hasattr(self, "pane_sliders"):
                self.update_pane_sliders_state()
        except Exception as exc:
            self.log(f"Failed to load sidebar layout: {exc}")

    def save_session(self):
        """Persist the user's current workspace view for the next launch."""
        if not hasattr(self, "settings_manager") or getattr(self, "_restoring_session", False):
            return
        try:
            pane_id = next(
                (pid for pid, entry in self.tabs.tabs.items()
                 if entry.get("widget") is self.tabs.currentWidget()),
                "config",
            )
            manager = getattr(self, "config_workspace", None)
            session = {
                "active_pane": pane_id,
                "config_layout": manager.layout_state() if manager else {},
                "config_splitter": self.config_splitter.sizes(),
                "preview_splitter": self.preview_splitter.sizes(),
                "preview_visible": not self.preview_panel.isHidden(),
                # A reload leaves fullscreen before closing; keep the fullscreen geometry.
                "window_geometry": bytes((self._reload_geometry or self.saveGeometry()).toBase64()).decode("ascii"),
            }
            self.settings_manager.persist_many("session", session)
        except Exception as exc:
            self.log(f"Failed to save workspace session: {exc}")

    def restore_session(self):
        """Restore the last open pane, config tabs, and editor split positions."""
        sm = getattr(self, "settings_manager", None)
        if sm is None:
            return
        self._restoring_session = True
        try:
            saved_geometry = sm.get("session", "window_geometry", default="")
            if isinstance(saved_geometry, str) and saved_geometry:
                self.restoreGeometry(QByteArray.fromBase64(saved_geometry.encode("ascii")))
            self.config_workspace.restore_layout(
                self.config_tree.root_dir, sm.get("session", "config_layout", default={}))

            config_sizes = sm.get("session", "config_splitter", default=[])
            if isinstance(config_sizes, list) and len(config_sizes) == 2:
                self.config_splitter.setSizes([max(0, int(v)) for v in config_sizes])
            preview_sizes = sm.get("session", "preview_splitter", default=[])
            if isinstance(preview_sizes, list) and len(preview_sizes) == 2:
                self.preview_splitter.setSizes([max(0, int(v)) for v in preview_sizes])
            preview_visible = bool(sm.get("session", "preview_visible", default=False))
            self.preview_panel.setVisible(preview_visible)
            self.btn_toggle_yaml.setChecked(preview_visible)

            pane_id = sm.get("session", "active_pane", default="config")
            if pane_id in self.tabs.tabs:
                self.tabs.setCurrentWidget(self.tabs.tabs[pane_id]["widget"])
        except Exception as exc:
            self.log(f"Failed to restore workspace session: {exc}")
        finally:
            self._restoring_session = False

    def test_backend_connection(self):
        """Settings → Training pipeline: check the pipeline composes in this Python environment."""
        if hasattr(self, "settings_backend_status"):
            self.settings_backend_status.setText("Status: Checking the training pipeline…")
            self.settings_backend_status.setStyleSheet("")
            self.backend.config_schema(self.backend_health_callback)

    def backend_health_callback(self, data, error):
        if not hasattr(self, "settings_backend_status"):
            return
        self._backend_ok = not error
        if error:
            self.settings_backend_status.setText(f"Status: Unavailable ({error})")
        else:
            self.settings_backend_status.setText(f"Status: Ready · composes {data['base_experiment']} in-process")
        self.color_backend_status()

    def color_backend_status(self):
        """Colour the pipeline status by the last check's result, in the current theme."""
        ok = getattr(self, "_backend_ok", None)
        if ok is not None and hasattr(self, "settings_backend_status"):
            self.settings_backend_status.setStyleSheet(f"color: {theme_color('primary' if ok else 'number')};")

    def run_quick_command(self, command):
        self.tabs.setCurrentWidget(self.console_panel)
        if hasattr(self, "command"):
            self.command.setText(command)
        self.console_command(command)

    def make_menus(self):
        from .deep_links import prompt_for_link
        from .workspaces import add_workspace_actions, open_in_new_process

        self.menu_actions = {}
        if os.name != "nt":
            theta_menu = self.menuBar().addMenu("Theta")
            theta_menu.addAction("Install 'theta' Command…", self.install_theta_command)
        file_menu = self.menuBar().addMenu("File")

        if not self.has_workspace:
            action = add_workspace_actions(self, file_menu, self.workspace_requested.emit)
            file_menu.addSeparator()
            file_menu.addAction("Quit", QKeySequence.StandardKey.Quit, self.quit_app)
            view = self.menuBar().addMenu("View")
            for name, (title, _, _) in PANELS.items():
                pane = view.addAction(title)
                pane.setEnabled(name == "config")
                if name == "config":
                    pane.triggered.connect(lambda: self.tabs.setCurrentWidget(self.config_panel))
            return action
        add_workspace_actions(self, file_menu, lambda root: open_in_new_process(self, root),
                              current=self.workspace_paths.root)
        file_menu.addSeparator()
        for aid, title, default_sc, callback in (
            ("new_experiment", "New", "Ctrl+N", lambda: self._editor_action("new", self.new_experiment)),
            ("open_text_file", "Open text file…", "Ctrl+Shift+O", self.open_text_file),
            ("open_theta_link", "Open Theta Link…", "", lambda: prompt_for_link(self)),
            ("scaffold_plugin", "Scaffold New Component Plugin…", "Ctrl+Shift+P", self.scaffold_plugin),
            ("install_archive", "Install Package from Archive…", "", self.install_package_archive),
            ("reload_components", "Reload Component Code", "Ctrl+Alt+R", self.reload_components),  # Ctrl+Shift+R is the queue's
            ("export_config", "Save As YAML…", "Ctrl+Shift+S", lambda: self._editor_action("save_as", self.export_config)),
            ("save_config", "Save", "Ctrl+S", lambda: self._editor_action("save", self.save_current_config)),
            ("close_tab", "Close tab", "Ctrl+W", lambda: self._editor_action("close", self.close_active_tab)),
            ("split_tab_right", "Split tab right", "Ctrl+\\", lambda: self.config_workspace.split_current()),
            ("restart_app", "Restart ThetaIDE", "", self.reload_frontend),
            ("quit", "Quit", "Ctrl+Q", self.quit_app),
        ):
            action = QAction(title, self)
            action.setProperty("_default_sc", default_sc)
            sc = self.settings_manager.get("shortcuts", aid, default=default_sc) if hasattr(self, "settings_manager") else default_sc
            sc_norm = normalize_menu_shortcut(sc)
            if sc_norm:
                seq = QKeySequence(sc_norm)
                if seq in QKeySequence.keyBindings(QKeySequence.StandardKey.Open):
                    seq = QKeySequence(default_sc)
                action.setShortcut(seq)
            action.setShortcutContext(Qt.ShortcutContext.ApplicationShortcut)
            action.triggered.connect(callback)
            file_menu.addAction(action)
            self.addAction(action)
            self.menu_actions[aid] = action

        # Training actions stay available as app-wide shortcuts and Run menu commands.
        for aid, title, default_sc, callback in (
            ("launch_training", "Launch training", "F5", self.launch_training),
            ("stop_run", "Stop", "Shift+F5", self.stop_run),
            ("add_to_queue", "Add to queue", "Ctrl+Shift+Q", self.add_to_queue),
            ("toggle_queue", "Start or pause queue", "Ctrl+Shift+R",
             lambda: self.set_queue_running(not self.queue_running)),
            ("start_demo", "Start simulated demo", "Ctrl+F5", self.start_demo),
        ):
            action = QAction(title, self)
            action.setProperty("_default_sc", default_sc)
            sc = self.settings_manager.get("shortcuts", aid, default=default_sc) if hasattr(self, "settings_manager") else default_sc
            sc_norm = normalize_menu_shortcut(sc)
            if sc_norm:
                action.setShortcut(QKeySequence(sc_norm))
            action.setShortcutContext(Qt.ShortcutContext.ApplicationShortcut)
            action.triggered.connect(callback)
            self.addAction(action)
            self.menu_actions[aid] = action
        view_menu = self.menuBar().addMenu("View")
        view_menu.addAction("Themes…", lambda: self.show_settings("appearance"))
        view_menu.addAction("Theme builder…", self.show_theme_builder)
        view_menu.addSeparator()

        for aid, title, default_sc, callback in (
            ("zoom_in", "Zoom In", "Ctrl++", self.zoom_in),
            ("zoom_out", "Zoom Out", "Ctrl+-", self.zoom_out),
            ("reset_zoom", "Reset Zoom", "Ctrl+0", self.reset_zoom),
            ("open_launcher", "Open launcher…", "Ctrl+Space", self.toggle_launcher),
        ):
            action = QAction(title, self)
            action.setProperty("_default_sc", default_sc)
            sc = self.settings_manager.get("shortcuts", aid, default=default_sc) if hasattr(self, "settings_manager") else default_sc
            sc_norm = normalize_menu_shortcut(sc)
            if sc_norm:
                seq = QKeySequence(sc_norm)
                if aid == "zoom_in":
                    shortcuts = [seq]
                    if sc_norm.endswith("+"):
                        shortcuts.append(QKeySequence(sc_norm[:-1] + "="))
                    elif sc_norm.endswith("="):
                        shortcuts.append(QKeySequence(sc_norm[:-1] + "+"))
                    action.setShortcuts(shortcuts)
                else:
                    action.setShortcut(seq)
            action.setShortcutContext(Qt.ShortcutContext.ApplicationShortcut)
            action.triggered.connect(callback)
            view_menu.addAction(action)
            self.addAction(action)
            self.menu_actions[aid] = action

        view_menu.addSeparator()
        view_menu.addAction("Components", lambda: self.tabs.setCurrentWidget(self.components_panel))
        hub_action = view_menu.addAction("Component Hub", self.open_component_hub)
        hub_action.setEnabled(self.has_workspace)
        view_menu.addAction("Experiment config", lambda: self.tabs.setCurrentWidget(self.config_panel))
        view_menu.addAction("Workflows", lambda: self.tabs.setCurrentWidget(self.workflows_panel))
        view_menu.addAction("Training monitor", lambda: self.tabs.setCurrentWidget(self.monitor_panel))
        view_menu.addAction("Results browser", lambda: self.tabs.setCurrentWidget(self.results_panel))
        view_menu.addAction("Discussion", lambda: self.tabs.setCurrentWidget(self.discussion_panel))
        view_menu.addAction("Knowledge Base", lambda: self.tabs.setCurrentWidget(self.knowledge_panel))
        self._plugin_view_anchor = view_menu.addAction("Terminal", lambda: self.tabs.setCurrentWidget(self.terminal_panel))
        self._plugin_view_actions = []
        view_menu.aboutToShow.connect(lambda menu=view_menu: self._refresh_plugin_view_actions(menu))
        view_menu.addAction("Console", lambda: self.tabs.setCurrentWidget(self.console_panel))
        view_menu.addAction("Settings", self.show_settings)
        view_menu.addAction("Restore default layout", lambda: self.restoreState(self.default_layout))
        self.auto_hide_action = QAction("Auto-hide sidebar", self, checkable=True)
        self.auto_hide_action.setChecked(self.tabs.auto_hide)
        self.auto_hide_action.toggled.connect(lambda on: self.tabs.set_auto_hide(on))
        view_menu.addAction(self.auto_hide_action)
        view_menu.addSeparator()
        view_menu.addAction("Preferences: Open Settings File", self.open_settings_file)
        help_menu = self.menuBar().addMenu("Help")
        action = QAction("Documentation", self)
        action.setProperty("_default_sc", "F1")
        sc = self.settings_manager.get("shortcuts", "open_docs", default="F1") if hasattr(self, "settings_manager") else "F1"
        sc_norm = normalize_menu_shortcut(sc)
        if sc_norm:
            action.setShortcut(QKeySequence(sc_norm))
        action.setShortcutContext(Qt.ShortcutContext.ApplicationShortcut)
        action.triggered.connect(self.show_docs)
        help_menu.addAction(action)
        self.addAction(action)
        self.menu_actions["open_docs"] = action

    def install_theta_command(self):
        from src.app.cli import install_command
        import shutil

        try:
            path = install_command(Path.home() / ".local" / "bin")
        except OSError as exc:
            QMessageBox.warning(self, "Install 'theta' Command", str(exc))
            return
        message = f"Installed the command at {path}."
        selected = shutil.which("theta")
        if selected is None or Path(selected).resolve() != path.resolve():
            message += f"\nPut {path.parent} on your shell's PATH to use `theta` from any folder."
        QMessageBox.information(self, "Install 'theta' Command", message)

    def open_settings_file(self):
        """Open the shared settings.toml through Theta's default editor provider."""
        path = self.settings_manager.settings_path
        if self.editor_service.open_file(path):
            self.statusBar().showMessage(f"Opened {path.name} — changes apply automatically on save.", 6000)

    def _editor_action(self, action, fallback):
        instance = self.plugin_manager.instances.get("text_editor")
        panel = getattr(instance, "panel", None)
        if panel is not None and self.tabs.currentWidget() is panel:
            return panel.perform_action(action)
        discussion = getattr(self, "discussion_panel", None)
        if action == "save" and discussion is not None and self.tabs.currentWidget() is discussion \
                and discussion.save_and_compile():
            return None  # a LaTeX document: save and recompile, as Overleaf does
        return fallback()

    def open_text_file(self):
        from PyQt6.QtWidgets import QFileDialog

        path, _ = QFileDialog.getOpenFileName(self, "Open text file", str(Path.cwd()), "All files (*)")
        if path:
            self.editor_service.open_file(path)

    def toggle_launcher(self):
        """Open or close the launcher (frontend/launcher.py): jump to any panel, plugin, setting or command."""
        if getattr(self, "launcher", None) is None:
            from .launcher import Launcher

            self.launcher = Launcher(self)
        self.launcher.toggle()

    def zoom_in(self):
        """Zoom in (increase interface and text size by 10%)."""
        self.set_zoom(self.zoom_factor + 0.1)

    def zoom_out(self):
        """Zoom out (decrease interface and text size by 10%)."""
        self.set_zoom(self.zoom_factor - 0.1)

    def reset_zoom(self):
        """Reset interface and text zoom to 100% (default size)."""
        self.set_zoom(1.0)

    def set_zoom(self, factor: float, persist: bool = True):
        """Set zoom scale factor between 0.6 (60%) and 2.4 (240%)."""
        factor = round(max(0.6, min(2.4, float(factor))), 2)
        if abs(getattr(self, "zoom_factor", 1.0) - factor) < 1e-4 and hasattr(self, "_zoom_initialized"):
            return
        self._zoom_initialized = True
        self.zoom_factor = factor

        # 1. Update in-memory setting immediately so getter returns current zoom
        if hasattr(self, "settings_manager"):
            self.settings_manager._data.setdefault("appearance", {})["zoom"] = factor
            if persist:
                if not hasattr(self, "_zoom_persist_timer"):
                    self._zoom_persist_timer = QTimer(self)
                    self._zoom_persist_timer.setSingleShot(True)
                    self._zoom_persist_timer.setInterval(250)
                    self._zoom_persist_timer.timeout.connect(self._persist_zoom)
                self._zoom_persist_timer.start()

        # 2. Update stylesheet via theme manager (instant CSS update without theme reload cascade)
        if hasattr(self, "theme_manager"):
            self.theme_manager.set_zoom(factor, target_widget=self)

        # 3. Update global application font (with base size caching)
        app = QApplication.instance()
        if app:
            font = app.font()
            base_pt = getattr(app, "_base_font_point_size", None)
            if base_pt is None:
                base_pt = font.pointSizeF() if font.pointSizeF() > 0 else 10.0
                app._base_font_point_size = base_pt
            new_pt = max(6.0, base_pt * factor)
            if abs(font.pointSizeF() - new_pt) > 0.05:
                font.setPointSizeF(new_pt)
                app.setFont(font)

        # 4. Update terminal font size (default 13px)
        if hasattr(self, "terminal_panel"):
            term_size = max(8, round(13 * factor))
            self.terminal_panel.set_font_size(term_size)
        editor = getattr(self, "plugin_manager", None)
        instance = editor.instances.get("text_editor") if editor else None
        if instance is not None and instance.panel is not None:
            instance.panel.apply_theme()

        # 5. Refresh Settings view styles if present and visible
        if hasattr(self, "settings_view") and hasattr(self.settings_view, "refresh_styles"):
            if self.settings_view.isVisible():
                self.settings_view.refresh_styles()
            else:
                self._settings_styles_stale = True  # restyled when the Settings tab is next shown

        # 6. Update appearance UI zoom controls if built
        if hasattr(self, "zoom_percent_label") and self.zoom_percent_label:
            self.zoom_percent_label.setText(f"{int(round(factor * 100))}%")

        # 7. Status bar confirmation, for zooms the user makes. Not while starting up: a message shown
        # before the window is visible doesn't hide the status bar's normal widgets (QStatusBar only
        # hides visible ones), so for its 1.5 s it was drawn on top of the theme label.
        if self.isVisible() and hasattr(self, "statusBar") and self.statusBar():
            self.statusBar().showMessage(f"Zoom: {int(round(factor * 100))}%", 1500)

    def _persist_zoom(self):
        """Save debounced zoom factor to settings.toml without triggering redundant reload cascade."""
        if hasattr(self, "settings_manager") and hasattr(self.settings_manager, "persist_key"):
            self.settings_manager.persist_key("appearance", "zoom", self.zoom_factor)

    def _refresh_plugin_view_actions(self, menu):
        """List every panel the enabled plugins contribute, before Terminal, each time the menu opens."""
        for action in self._plugin_view_actions:
            menu.removeAction(action)
        self._plugin_view_actions = []
        manager = getattr(self, "plugin_manager", None)
        contexts = manager.contexts.values() if manager is not None else ()
        for tab_id in (tab for context in contexts for tab in context._registered_tabs):
            entry = self.tabs.tabs.get(tab_id)
            if entry:
                action = QAction(entry["text"].replace("&", "&&"), self)  # a title's "&" is not a mnemonic
                action.triggered.connect(lambda _, widget=entry["widget"]: self.tabs.setCurrentWidget(widget))
                menu.insertAction(self._plugin_view_anchor, action)
                self._plugin_view_actions.append(action)

    def tab_changed(self, index):
        if getattr(self, "_initializing", False):
            return
        if not getattr(self, "_restoring_session", False) and index >= 0 and hasattr(self, "_pane_save_timer"):
            self._pane_save_timer.start()

        w = self.tabs.widget(index)
        if hasattr(w, "activate") and callable(w.activate):
            w.activate()
        if hasattr(self, "_config_scan_timer"):
            QTimer.singleShot(0, self._refresh_visible_config)

        if hasattr(self, "terminal_panel") and self.tabs.widget(index) is self.terminal_panel:
            term = self.terminal_panel.terminal
            if term is not None:
                term.focus_terminal()
                term.fit_terminal()
        if hasattr(self, "console_panel") and self.tabs.widget(index) is self.console_panel:
            self.command.setFocus()
        if hasattr(self, "settings_panel") and self.tabs.widget(index) is self.settings_panel:
            if hasattr(self, "settings_view"):
                # Theme changes restyle it immediately; only a zoom made while it was hidden is pending.
                if getattr(self, "_settings_styles_stale", False):
                    self._settings_styles_stale = False
                    self.settings_view.refresh_styles()

    def _persist_active_pane(self):
        current = self.tabs.currentWidget()
        pane_id = next((key for key, entry in self.tabs.tabs.items() if entry["widget"] is current), None)
        if pane_id:
            self.settings_manager.persist_key("session", "active_pane", pane_id)

    def _check_config_revision(self):
        if self._config_scan_pending or self._shutting_down:
            return
        self._config_scan_pending = True
        self.backend.config_revision(self.config_tree.root_dir, self._config_revision_received)

    def _config_revision_received(self, fingerprint, error):
        self._config_scan_pending = False
        if error or self._config_fingerprint == fingerprint:
            return
        self._config_fingerprint = fingerprint
        from .config_panel.catalogs import invalidate_config_tree
        invalidate_config_tree()
        self.config_workspace.invalidate_component_choices()
        if self.components_panel.viewer is not None:
            self.components_panel.viewer._choices_stale = True
        self._refresh_visible_config()

    def _refresh_visible_config(self):
        if self._shutting_down:
            return
        pane = self.tabs.currentWidget()
        if pane is self.config_panel:
            if self.config_workspace.refresh_visible_choices():
                self.update_config()
        elif pane is self.components_panel:
            viewer = pane.viewer
            if viewer is not None and getattr(viewer, "_choices_stale", False):
                viewer._choices_stale = False
                viewer.reload_data(force_tree_refresh=False)

    def show_settings(self, tab_id=None):
        """Open Settings, on `tab_id` (e.g. "hotkeys") if given."""
        if hasattr(self, "settings_panel"):
            self.tabs.setCurrentWidget(self.settings_panel)
            if tab_id and hasattr(self, "settings_view"):
                self.settings_view.show_tab(tab_id)

    def show_docs(self):
        """Open the Documentation tab (F1), showing it if hidden and switching its plugin on if it is off."""
        if "documentation" in self.tabs.tabs:
            self.hotkey_manager.switch_to_pane("documentation")
        elif "documentation" in getattr(getattr(self, "plugin_manager", None), "manifests", {}):
            from .launcher import _enable_plugin
            _enable_plugin(self, "documentation")
        else:
            self.statusBar().showMessage("The Documentation plugin isn't installed.", 4000)

    def theme_changed(self):
        self.show_pipeline_state()
        self.highlighter.rehighlight()
        self.tabs.set_settings_button_logo(self.settings_manager.settings_button_logo)
        self.tabs.refresh_icons()
        for tree in (getattr(self, "config_tree", None),
                     getattr(getattr(self, "components_panel", None), "components_tree", None)):
            if tree is not None:
                tree.refresh_icons()
        if hasattr(self, "config_workspace"):
            self.config_workspace.refresh_icons()
        if hasattr(self, "results_view"):
            self.results_view.refresh_icons()
        if hasattr(self, "discussion_panel"):
            self.discussion_panel.apply_theme()
        if hasattr(self, "knowledge_panel"):
            self.knowledge_panel.refresh_icons()
        if hasattr(self, "monitor") and self.selected:
            self.monitor.refresh_live()
        if hasattr(self, "settings_backend_status"):
            # Recolour only: re-running the check would recompose the whole pipeline config.
            self.color_backend_status()
        if hasattr(self, "terminal_panel"):
            self.terminal_panel.apply_theme(self.theme_manager.active)
        if hasattr(self, "settings_view"):
            self.settings_view.refresh_styles()
        if self.isVisible():  # before the first show, showEvent colours the title bar
            apply_title_bar(self, self.theme_manager.active["colors"])

    def showEvent(self, event):
        super().showEvent(event)
        if getattr(self, "has_workspace", True):
            apply_title_bar(self, self.theme_manager.active["colors"])  # the native window exists once shown
        startup_mark("window_shown")
        if getattr(self, "_startup_validation_pending", False):
            QTimer.singleShot(0, self._start_initial_validation)

    def paintEvent(self, event):
        super().paintEvent(event)
        if not getattr(self, "_first_paint_recorded", False):
            self._first_paint_recorded = True
            startup_mark("first_paint")
            if self.config_panel.isVisible():
                startup_mark("active_editor_first_paint")

    def _mark_services_ready(self):
        if self._history_complete and getattr(self.jobs, "ready", True) and not getattr(self, "_services_ready_recorded", False):
            self._services_ready_recorded = True
            startup_mark("deferred_services_ready")

    def _start_initial_validation(self):
        if not self._startup_validation_pending or self._shutting_down:
            return
        self._startup_validation_pending = False
        self.history_loader.start()
        start_streaming = getattr(self.jobs, "start_streaming", None)
        if callable(start_streaming):
            start_streaming()
        self.reconnect_live_run()
        self.update_config()

    def _history_loaded(self, runs, errors):
        if self._shutting_down:
            return
        self._history_complete = True
        startup_mark("history_ready", records=len(runs), errors=len(errors))
        self._mark_services_ready()
        known = {run["id"] for run in self.runs}
        restored = [run for run in runs if run["id"] not in known]
        linked = {((run.get("backend") or {}).get("group"), (run.get("backend") or {}).get("experiment_id"))
                  for run in restored if not run.get("simulated")}
        removed = [run for run in self.runs if run.get("transient") and
                   ((run.get("backend") or {}).get("group"), (run.get("backend") or {}).get("experiment_id")) in linked]
        self.runs = [run for run in self.runs if not any(run is item for item in removed)]
        if any(self.selected is item for item in removed):
            self.selected = None
        self.runs.extend(restored)
        self.runs.sort(key=lambda run: run.get("created", ""), reverse=True)
        replay = getattr(self.jobs, "replay_history", None)
        if callable(replay):
            replay((run.get("backend") or {}).get("job_id") for run in restored)
        for error in errors:
            self.log(error)
        self.refresh_runs()
        self.reconnect_live_run()
        if self.selected is None and self.runs:
            self.selected = self.runs[0]
            if self.monitor.isVisible():
                self.select_run(self.selected)

    def _on_runner_readiness(self, ready, error):
        if self._initializing or self._shutting_down:
            return
        if ready:
            self.reconnect_live_run()
            self._mark_services_ready()
        else:
            self.log(error)
        self.update_launch_state()

    def persist_theme_choice(self, theme_name):
        """Record a theme chosen in the gallery or saved in the builder in settings.toml."""
        if hasattr(self, "settings_manager") and self.settings_manager.theme != theme_name:
            self.settings_manager.set("appearance", "theme", theme_name)

    def select_theme(self, theme):
        try:
            self.theme_manager.commit(theme)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "Could not save theme", str(exc))

    def show_theme_builder(self):
        dialog = ThemeBuilder(self.theme_manager, self)
        dialog.exec()
        dialog.deleteLater()

    def config(self):
        if hasattr(self, "config_viewer") and getattr(self.config_viewer, "raw_data", None):
            d = self.config_viewer.raw_data
            exp_id = d.get("experiment_id") or (self.config_viewer.current_path.stem if getattr(self.config_viewer, "current_path", None) else "default_experiment")
            seed = int(d.get("seed") if d.get("seed") is not None else 42)
            steps = int(d.get("total_timesteps") or 10000)
            methods = d.get("methods", {})
            method_name, method = next(iter(methods.items()), ("method", {})) if isinstance(methods, dict) else ("method", {})
            method = method if isinstance(method, dict) else {}
            return Config(name=str(exp_id), method_name=str(method_name), agent=str(method.get("agent") or ""),
                          model=str(method.get("model") or ""), seed=seed, total_timesteps=steps)
        return Config()

    def _invalidate_compose(self):
        # The previous validation describes the old YAML. Do not allow Run or
        # Queue during the debounce window before the new preview is requested.
        self.compose_serial += 1
        backend = getattr(self, "backend", None)
        cancel = getattr(backend, "cancel_compose", None)
        if callable(cancel):
            cancel()
        self.compose_valid = False
        self.compose_error = None
        self.composed_config = None
        self._launch_missing = []

    def update_config(self, *_):
        Window._invalidate_compose(self)
        self.update_launch_state()
        if getattr(self, "_initializing", False) or getattr(self, "_startup_validation_pending", False):
            return
        self.compose_timer.start()

    def request_compose(self):
        if getattr(self, "_initializing", False) or getattr(self, "_startup_validation_pending", False):
            return
        self.compose_timer.stop()
        self.compose_serial += 1
        serial, config = self.compose_serial, self.config()
        exp_target = getattr(self, "current_experiment", None)
        if not exp_target:
            self.preview.setPlainText("# No experiment currently selected.\n# Select an experiment from the tree or click 'New Experiment' to create one.")
            self.preview_status.setText("No experiment selected")
            self.compose_valid = False
            self.compose_error = None
            self.update_launch_state()
            return
        viewer = getattr(self, "config_viewer", None)
        overrides = [] if viewer else config.overrides()
        draft = viewer.config_text() if viewer and viewer.is_dirty else None
        # A tab switch or edit starts a new validation request. Keep the launch
        # controls disabled until that exact config has been composed; otherwise
        # the previous experiment's valid state can leave Run active while an
        # invalid recipe is still being checked.
        self.compose_valid = False
        self.compose_error = None
        self.composed_config = None
        self._launch_missing = []
        self.update_launch_state()
        self._compose_request = (serial, draft)
        startup_mark("validation_requested", experiment=exp_target)
        self.backend.compose(exp_target, overrides,
                             lambda data, error: self.compose_finished(serial, config, data, error), draft_yaml=draft)

    def compose_finished(self, serial, config, data, error):
        if serial != self.compose_serial:
            return  # superseded by a newer edit
        startup_mark("validation_ready", valid=bool(isinstance(data, dict) and data.get("valid") and not error))
        if error or not isinstance(data, dict):
            self.compose_error = str(error or "Invalid pipeline response")
            self.compose_valid = False
            # Do not let the launch guard inspect a previous experiment's
            # resolved configuration after a failed refresh.
            self.composed_config = None
            self._launch_missing = []
            self.update_launch_state()
            self.set_backend_state(False, error or "Invalid pipeline response")
            self.preview_status.setText("Pipeline unavailable • local recipe draft, not validated")
            self.preview_errors.hide()
            self.builder_status.setObjectName("muted")
            self.builder_status.setText("Training pipeline unavailable: this config has not been validated.")
            self.builder_status.setStyle(self.builder_status.style())
            self.preview.setPlainText(config.recipe_yaml())
            return
        self.set_backend_state(True)
        header = ["# Resolved exactly as the command line would:",
                  "#   " + " ".join(data.get("argv", []))]
        header += [f"# Notice: {notice}" for notice in data.get("notices", [])]
        sections = ["\n".join(header)]
        if data.get("methods"):
            sections.append("# Methods — the settings each method actually trains with\nmethods:\n"
                            + "".join(f"  {line}\n" for line in data["methods_yaml"].splitlines()).rstrip())
        sections.append("# Full composed config — agent.* holds defaults that the method settings above override\n"
                        + data["config_yaml"])
        self.preview.setPlainText("\n\n".join(sections))
        self.compose_valid = bool(data.get("valid", False))
        # The launched run is described by the experiment, not by the builder. Without
        # this the run record keeps generic placeholder values instead of the
        # environment and method declared by the composed experiment.
        self.composed_config = data.get("config") if isinstance(data.get("config"), dict) else None
        if self.composed_config is not None:
            composed = self.composed_config
            env = composed.get("env")
            self.composed_facts = {
                "env": env.get("name") if isinstance(env, dict) else env,
                "seed": composed.get("seed"),
                "total_timesteps": composed.get("total_timesteps"),
                "paradigm": composed.get("paradigm"),
            }
        if getattr(self, "config_viewer", None) is not None:
            self.config_viewer.set_problems(data["errors"])
        if data["valid"]:
            self.compose_error = None
            self._launch_missing = []
            self.preview_status.setText("Resolved config • ✓ valid for the training pipeline")
            self.preview_errors.hide()
            self.builder_status.setObjectName("configOk")
            self.builder_status.setText("✓ Config validated by the training pipeline")
        else:
            messages = [f"[{e['stage']}] {e['message']}" for e in data["errors"]]
            self.compose_error = data["errors"][0]["message"].splitlines()[0] if messages else "Configuration validation failed"
            if len(messages) > 1:
                self.compose_error += f" (and {len(messages) - 1} more)"
            self.preview_status.setText(f"Resolved config • ✗ {len(messages)} error(s)")
            self.preview_errors.setText("\n".join(messages))
            self.preview_errors.show()
            self.builder_status.setObjectName("configError")
            missing = self.check_missing_components()
            self._launch_missing = missing
            if missing:
                self.builder_status.setText(f"✗ Missing component: {', '.join(missing)}")
            else:
                self.builder_status.setText("✗ " + self.compose_error)
        self.update_launch_state()
        self.builder_status.setStyle(self.builder_status.style())

    def set_backend_state(self, connected, error=None):
        was_connected, self.backend_connected = self.backend_connected, connected
        if connected and not was_connected:
            self.request_disk_runs()  # list runs on disk, including ones started outside the app
        if not connected and hasattr(self, "results_view"):
            self.results_view.set_offline()
        self.pipeline_state = "ready" if connected else "unavailable"
        self.show_pipeline_state()
        if connected:
            self.backend_label.setToolTip(f"Configs compose in-process and training runs with {sys.executable}.")
        else:
            self.backend_label.setToolTip(f"{error}\nRun ThetaIDE from the project venv: "
                                          'pip install -e ".[gui]" then python -m frontend')

    def show_pipeline_state(self):
        """The status bar's pipeline indicator: a dot in the theme's colour for the state, then its name."""
        text, color = {"ready": ("Pipeline ready", "primary"), "unavailable": ("Pipeline unavailable", "number"),
                       "loading": ("Loading pipeline…", "muted")}[self.pipeline_state]
        self.backend_label.setText(f'<span style="color: {theme_color(color)}">●</span>&nbsp; {text}')

    def request_schema(self, apply_defaults):
        self.schema_pending = True
        self.backend.config_schema(lambda data, error: self.schema_loaded(data, error, apply_defaults))

    def schema_loaded(self, data, error, apply_defaults):
        self.schema_pending = False
        if error:
            self.set_backend_state(False, error)
            self.log(f"Training pipeline unavailable ({error}). Run ThetaIDE from the project venv: "
                     'pip install -e ".[gui]" then python -m frontend')
            return
        self.schema = data
        self.update_config()

    def set_config(self, config):
        if hasattr(self, "config_viewer"):
            d = self.config_viewer.raw_data
            if isinstance(config, dict):
                d.clear()
                d.update(config)
            else:
                d["experiment_id"] = getattr(config, "name", "experiment")
                d["seed"] = getattr(config, "seed", 42)
                d["total_timesteps"] = getattr(config, "total_timesteps", 10000)
                methods = d.setdefault("methods", {})
                if isinstance(methods, dict):
                    method_name = getattr(config, "method_name", "method")
                    method = next(iter(methods.values()), None)
                    if not methods:
                        method = methods.setdefault(method_name, {})
                    if isinstance(method, dict):
                        for field in ("agent", "model"):
                            value = getattr(config, field, None)
                            if value not in (None, ""):
                                method[field] = value
            self.config_viewer._render_boxes()
        self.update_config()

    def new_experiment(self):
        if hasattr(self, "config_tree"):
            self.config_tree.prompt_new_in_group()
        else:
            self.set_config(Config())
            self.tabs.setCurrentWidget(self.config_panel)

    def persist(self, run):
        # A run found in results/logs is only listed until something of the user's (such as notes)
        # is attached; saving it adopts it into the run store like a run launched from the app.
        transient = run.pop("transient", False)
        try:
            self.store.save(run)
            return True
        except OSError as exc:
            if transient:
                run["transient"] = True
            self.log(f"SAVE FAILED: {exc}")
            self.statusBar().showMessage(f"Could not save run: {exc}", 12000)
            return False

    def _persist_history_later(self, run):
        if not hasattr(self, "history_loader") or run.get("transient") or run.get("simulated"):
            return self.persist(run)

        def saved(error):
            if error:
                self.log(f"SAVE FAILED: {error}")
                self.statusBar().showMessage(f"Could not save run: {error}", 12000)

        self.history_loader.save_run(run, saved)

    def check_missing_components(self) -> list[str]:
        """Check if current experiment references any missing agent, model, or environment."""
        if not getattr(self, "current_experiment", None):
            return []

        missing = []

        # 1. Check from compose errors if any
        compose_err = getattr(self, "compose_error", "") or ""
        import re
        find_matches = re.findall(r"Could not find '(agent|model|env|paradigms)/([^']+)'", compose_err)
        for cat, name in find_matches:
            missing.append(f"{cat}: {name}")
        err_matches = re.findall(r"missing component[s]?: ([^.]+)", compose_err, re.IGNORECASE)
        for m in err_matches:
            for item in m.split(","):
                item_clean = item.strip()
                if item_clean:
                    missing.append(item_clean)

        ct = getattr(self, "config_tree", None)
        tree = getattr(ct, "tree_model", None) if ct is not None else None

        # 2. Check from current viewer or experiment file
        data = None
        viewer = getattr(self, "config_viewer", None)
        if viewer and getattr(viewer, "raw_data", None) and isinstance(viewer.raw_data, dict):
            data = viewer.raw_data
            if tree is not None:
                env_val = getattr(viewer, "_get_explicit_env", lambda: None)() or getattr(viewer, "_get_base_env", lambda: None)()
                if env_val and hasattr(tree, "environments"):
                    env_exists = (
                        env_val in tree.environments
                        or any(getattr(e, "name", None) == env_val for e in tree.environments.values())
                        or _profile_exists(tree, f"env/{env_val}.yaml")
                    )
                    if not env_exists:
                        missing.append(f"environment: {env_val}")

                methods = data.get("methods", {})
                if isinstance(methods, dict):
                    for m_name, m_spec in methods.items():
                        if not isinstance(m_spec, dict):
                            continue
                        ag = m_spec.get("agent")
                        if isinstance(ag, dict):
                            ag = ag.get("algorithm") or ag.get("name")
                        if ag and hasattr(tree, "agents"):
                            ag_str = str(ag)
                            ag_exists = (
                                ag_str in tree.agents
                                or any(getattr(a, "name", None) == ag_str or getattr(a, "algorithm", None) == ag_str for a in tree.agents.values())
                                or _profile_exists(tree, f"agent/{ag_str}.yaml")
                            )
                            if not ag_exists:
                                missing.append(f"agent: {ag_str}")

                        mo = m_spec.get("model")
                        if isinstance(mo, dict):
                            mo = (mo.get("name") or mo.get("architecture") or mo.get("type")
                                  or mo.get("base") or (next(iter(mo)) if len(mo) == 1 else None))
                        if mo and hasattr(tree, "models"):
                            mo_str = str(mo)
                            mo_stem = mo_str.split("/")[-1]
                            mo_exists = (
                                mo_str in tree.models
                                or mo_stem in tree.models
                                or _profile_exists(tree, f"model/{mo_str}.yaml")
                                or _profile_exists(tree, f"model/basics/{mo_stem}.yaml")
                            )
                            if not mo_exists:
                                missing.append(f"model: {mo_str}")

        if not data and hasattr(self, "active_config_path") and self.active_config_path:
            try:
                import yaml
                data = yaml.safe_load(Path(self.active_config_path).read_text(encoding="utf-8"))
            except Exception:
                data = None
        if not data:
            exp_target = getattr(self, "current_experiment", None)
            workspace = getattr(self, "workspace_paths", None)
            if exp_target and workspace is not None:
                p = workspace.resolve_config(f"experiment/{exp_target}.yaml")
                if p.is_file():
                    try:
                        import yaml
                        data = yaml.safe_load(p.read_text(encoding="utf-8"))
                    except Exception:
                        data = None

        # A child experiment often inherits `env` from its group's _base.yaml.
        # Raw editor data therefore is not itself launchable.  Prefer the
        # exact config that the backend just composed and validated, falling
        # back to raw data only while composition is pending.
        composed_config = getattr(self, "composed_config", None)
        component_config = composed_config if isinstance(composed_config, dict) else data
        if component_config:
            try:
                from src.app.pipeline.validation import find_unavailable_components
                from src.app.workspace import WorkspacePaths
                paths = getattr(self, "workspace_paths", None)
                missing.extend(find_unavailable_components(
                    component_config, paths=paths if isinstance(paths, WorkspacePaths) else None))
            except Exception:
                pass

        return list(dict.fromkeys(missing))

    @property
    def active(self):
        """The active run you are looking at: the shown run if it is training, else the newest active one."""
        if self.selected is not None and any(run is self.selected for run in self.active_runs):
            return self.selected
        return self.active_runs[-1] if self.active_runs else None

    @active.setter
    def active(self, run):
        """`None` clears every active run; a run is added to them (tests and old callers set it directly)."""
        if run is None:
            self.active_runs = []
        elif not any(r is run for r in self.active_runs):
            self.active_runs = [*self.active_runs, run]

    def run_workflow(self, workflow_id):
        """Queue a saved workflow (the Workflows panel's Run) as one job.

        The launch check, off the GUI thread, preflights every node. The job runs
        ``run_pipeline.py workflow <group>/<name> --stamp <stamp>``, so its results folder,
        ``<group>/<name>/<stamp>``, is known when it is queued."""
        from src.app.pipeline.workflow.executor import load_workflow, workflow_stamp
        try:
            graph = load_workflow(workflow_id, self.workspace_paths)
        except (OSError, ValueError) as exc:
            self.queued(None, None, f"workflow {workflow_id}: {exc}")
            return
        arguments = [workflow_id, *(["--stamp", workflow_stamp()] if graph.timestamp else [])]
        overwrite = not graph.timestamp  # an unstamped workflow reuses its node folders, as an unstamped experiment does

        def submitted(job, error):
            if error is not None:
                self.queued(None, None, error)
            else:
                Window._record_workflow_job(self, workflow_id, job)

        def prepared(plan, error):
            if error is not None:
                submitted(None, error)
                return
            Window._submit_queue_command(self, "launch", "workflow", arguments, done=submitted,
                                         queue=True, overwrite=overwrite, plan=plan)

        self.statusBar().showMessage(f"Checking workflow {workflow_id} before queueing…")
        self.backend.prepare_launch("workflow", arguments, overwrite, self.jobs.launch_claims(), prepared)

    def _record_workflow_job(self, workflow_id, job):
        """The run record of a queued workflow job; the queue and monitor follow it like a desktop launch."""
        run = new_run(Config(name=str(job["experiment_id"]), total_timesteps=1), simulated=False)
        run.update(origin="workflow", workflow=workflow_id, status="queued", log_since=0, metrics_since=0,
                   metrics_byte=0, queue_position=job.get("position"), backend={
                       key: job.get(key) for key in ("job_id", "experiment", "group", "experiment_id", "agents",
                                                     "total_timesteps", "effective_timesteps")})
        if not self.persist(run):
            return None
        self.runs.insert(0, run)
        self.refresh_runs()
        self.queue_running = bool(job.get("queue_running"))
        hint = ("it runs after the jobs ahead of it" if self.queue_running
                else "the queue is paused; use Start or pause queue (Ctrl+Shift+R) to begin")
        self.log(f"Queued workflow {workflow_id} as {job['group']}/{job['experiment_id']}: {hint}.")
        self.statusBar().showMessage(f"Added workflow {workflow_id} to the queue; {hint}.", 8000)
        self.update_launch_state()
        return run

    def update_launch_state(self):
        training = len(self.active_runs)
        has_experiment = bool(getattr(self, "current_experiment", None))
        missing_components = getattr(self, "_launch_missing", None) if has_experiment else []
        if missing_components is None:
            missing_components = Window.check_missing_components(self)
        if not isinstance(missing_components, list):
            missing_components = []
        from src.app.sites.detached import batch_shell
        profile = (getattr(self, "composed_config", None) or {}).get("site") or {}
        remote_site = profile.get("scheduler", "local") != "local"
        terminal_launch = remote_site and not batch_shell(profile)
        if hasattr(self, "experiment_site_sync"):
            self.experiment_site_sync.set_config(
                getattr(self, "composed_config", None) if has_experiment else None,
                experiment=getattr(self, "current_experiment", None))
        runner_ready = getattr(getattr(self, "jobs", None), "ready", True)
        ready = self.compose_valid and has_experiment and not missing_components and (runner_ready or terminal_launch)
        for button in launch_buttons(self):
            button.setEnabled(ready)
        if not has_experiment:
            rel = getattr(self, "active_config_rel_path", "") or ""
            if rel and Path(rel).name.startswith("_"):
                tip = "Cannot run: group defaults (_base.yaml) are not an experiment. Select an experiment."
            else:
                tip = "Cannot run: Select an experiment configuration from the experiment tree."
            btn_text = "No experiment"
        elif missing_components:
            missing_str = ", ".join(missing_components)
            tip = f"Cannot run: Missing component ({missing_str}). Install it via Component Hub."
            btn_text = f"Missing component: {missing_components[0]}"
            if getattr(self, "builder_status", None) is not None:
                self.builder_status.setObjectName("configError")
                self.builder_status.setText(f"✗ Missing component: {missing_str}")
                self.builder_status.setStyle(self.builder_status.style())
        elif terminal_launch and self.compose_valid:
            tip = "Open a cluster terminal to follow the upload and launch."
            btn_text = "Open cluster terminal"
        elif not runner_ready and not terminal_launch:
            tip = getattr(self.jobs, "readiness_error", "Training runner is connecting")
            btn_text = "Connecting runner…"
        elif remote_site and self.compose_valid:
            tip = "Queue the experiment for detached cluster submission."
            btn_text = "Queue and submit"
        elif not self.compose_valid:
            err = getattr(self, "compose_error", None)
            tip = f"Cannot run: {err}" if err else "Waiting for configuration validation."
            btn_text = "Validation failed" if err else "Checking configuration…"
        else:
            exp_name = getattr(self, "current_experiment", "experiment")
            tip = f"Add {exp_name} to the queue and run when a slot is available (F5)"
            btn_text = "Queue and run"
        for button in launch_buttons(self):
            button.setToolTip(tip)
        # The experiment tree's button shows the reason in its text and tooltip.
        if self.start_button is not None and hasattr(self.start_button, "setText"):
            self.start_button.setText(btn_text)
        if getattr(self, "state_label", None) is not None:
            run = self.active
            if run is None:
                self.state_label.setText("Idle")
            elif training > 1:
                self.state_label.setText(f"TRAINING   •   {training} runs  ")
            elif run.get("simulated"):
                self.state_label.setText(f"Demo · {run['status']}")
            else:
                experiment_id = run.get("backend", {}).get("experiment_id", "")
                self.state_label.setText(f"{run['status'].capitalize()} · {format_run_path(experiment_id)}" if experiment_id
                                         else run["status"].capitalize())

    def activate(self, run):
        self.active = run  # added to the active runs
        if run not in self.runs:
            self.runs.insert(0, run)
        self.select_run(run)
        self.refresh_runs()
        self._set_monitor_active(True)
        self.tabs.setCurrentWidget(self.monitor_panel)
        self.update_launch_state()

    # ── Live training (run_pipeline.py as a QProcess, reported through signals) ──

    def launch_training(self):
        """Submit through the queue; available slots decide when training starts."""
        if ((getattr(self, "composed_config", None) or {}).get("site") or {}).get("scheduler", "local") != "local":
            from .site_launch import launch
            launch(self)
            return
        self.add_to_queue(start=True)

    def config_for_run(self, config):
        """`config` with whatever the composed experiment actually declares.

        self.config() is the experiment builder's record. An experiment launched
        from the tree may not have populated it, so use facts from composition.
        """
        from dataclasses import replace

        facts = getattr(self, "composed_facts", None) or {}
        known = {key: value for key, value in facts.items()
                 if key != "paradigm" and value is not None}
        return replace(config, **known) if known else config

    def launch_finished(self, config, job, error):
        if error:
            self.log(f"Launch failed: {error}")
            self.statusBar().showMessage("Launch failed; see the console.", 8000)
            self.update_launch_state()
            return
        run = new_run(self.config_for_run(config), simulated=False)
        run["description"] = self.experiment_description()
        run["paradigm"] = (getattr(self, "composed_facts", None) or {}).get("paradigm")
        run.update(status="starting", log_since=0, metrics_since=0, metrics_byte=0, backend={
            key: job.get(key) for key in ("job_id", "experiment", "group", "experiment_id", "agents", "total_timesteps",
                                          "effective_timesteps")})
        if not self.persist(run):
            return
        self.activate(run)
        self.log(f"Job {job['job_id']} started. Metrics: {self.jobs.logs_dir / job['group'] / job['experiment_id']}/")
        self.on_job_changed(job)  # it may have started (or failed to start) before the run existed
        self.on_queue_changed(self.jobs.queue_state())

    def adopt_terminal_job(self, job):
        """A run record for a pipeline started from a terminal, so the monitor follows it like a desktop launch.

        Returns None for jobs that are not terminal runs (desktop launches create their record when submitted)."""
        from src.app.services.terminal_runs import is_terminal
        if not is_terminal(job):
            return None
        experiment_id = job.get("experiment_id") or job.get("experiment") or "terminal run"
        try:
            steps = int(job.get("effective_timesteps") or job.get("total_timesteps") or Config.total_timesteps)
        except (TypeError, ValueError):
            steps = Config.total_timesteps
        run = new_run(Config(name=str(experiment_id), total_timesteps=steps), simulated=False)
        started = job.get("started") or job.get("created")
        if isinstance(started, (int, float)):
            run["created"] = datetime.fromtimestamp(started).astimezone().isoformat()
        status = {"pending": "starting"}.get(job.get("status"), job.get("status"))
        run.update(origin="cli", status=status, log_since=0, metrics_since=0, metrics_byte=0, backend={
            key: job.get(key) for key in ("job_id", "experiment", "group", "experiment_id", "agents", "total_timesteps",
                                          "effective_timesteps")})
        if not self.persist(run):
            return None
        self.runs.insert(0, run)
        if status in LIVE_STATUSES:
            self.active_runs.append(run)
            self.log(f"Following terminal run {job.get('experiment') or experiment_id} ({job['job_id']}).")
        self.refresh_runs()
        self.update_launch_state()
        return run

    def run_for_job(self, job_id):
        return next((r for r in self.runs if not r["simulated"] and r["backend"].get("job_id") == job_id), None)

    def experiment_description(self):
        viewer = getattr(self, "config_viewer", None)
        raw_data = getattr(viewer, "raw_data", None) or {}
        return str(raw_data.get("description") or "").strip()

    def reconnect_live_run(self):
        """Restore desktop run records from the independent runner."""
        if not getattr(self.jobs, "ready", True):
            return
        changed = False
        for run in self.runs:
            if run["simulated"] or run["status"] not in (*LIVE_STATUSES, "queued"):
                continue
            job_id = run["backend"].get("job_id")
            if not job_id or run.get("remote"):
                continue  # This runner only reconciles jobs it owns.
            job = self.jobs.job(job_id)
            status = job["status"] if job else "interrupted"
            if status in ("pending", "running"):
                status = "starting" if status == "pending" else status
                if not any(r is run for r in self.active_runs):
                    self.active_runs.append(run)
            if run["status"] != status:
                run["status"] = status
                self.persist(run)
                changed = True
        if changed:
            self.log("Reconnected training jobs; "
                     "their metrics on disk are kept.")
            self.refresh_runs()
        self.on_queue_changed(self.jobs.queue_state())
        self.update_launch_state()
        if self.active_runs:
            self.select_run(self.active_runs[-1])

    def on_job_output(self, job_id, lines):
        run = self.run_for_job(job_id)
        if run is None or not any(r is run for r in self.active_runs):
            return
        prefix = f"{format_run_path(run['backend'].get('experiment_id') or '')} " if len(self.active_runs) > 1 else ""
        if lines:
            self.log("\n".join(f"│ {prefix}{line}" for line in lines))
        if any("Auto-Generating" in line for line in lines):
            run["phase"] = "plotting"

    def on_job_metrics(self, job_id, agent, rows, reset):
        run = self.run_for_job(job_id)
        if run is None:
            return
        if " · seed " in str(agent) or " · trial " in str(agent):
            return  # replicate and trial processes are drawn from their LiveRuns (on_job_records)
        if reset:
            run.pop("_metrics_deferred", None)
            run.pop("_metric_summary", None)
            run["metrics"] = []
        elif run.get("_metrics_deferred"):
            from .model import load_run_metrics
            load_run_metrics(run)
        if rows:
            run["metrics"].extend(metric_points(rows, by_updates=reads_static_dataset(run.get("paradigm"))))
        if self.selected is run:
            self.render_run()
        elif hasattr(self, "monitor"):
            self.monitor.update_run_row(run)  # its sidebar sparkline
        # Rows now arrive as they are logged (the telemetry stream), not in CSV batches: save a training
        # run every few seconds rather than on every row. finish() saves it once more at the end.
        now = time.monotonic()
        if rows and run["status"] == "running" and now - self._persisted_at.get(job_id, 0) >= PERSIST_SECONDS:
            self._persisted_at[job_id] = now
            Window._persist_history_later(self, run)

    def on_job_records(self, job_id, agent, records, reset):
        """Keep each agent's LiveRun current, and echo the active run's events to the console."""
        live = self.live_runs.get((job_id, agent))
        if live is None:
            job = self.jobs.job(job_id) or {}
            budget = job.get("effective_timesteps") or job.get("total_timesteps")
            live = self.live_runs[(job_id, agent)] = LiveRun(budget=budget)
        events = live.add(records, reset)
        run = self.run_for_job(job_id)
        selected_job = (self.selected or {}).get("backend", {}).get("job_id")
        if run is not None and (run is self.selected or selected_job == job_id) and hasattr(self, "monitor"):
            self.monitor.live_changed()
        if run is not None and any(r is run for r in self.active_runs):
            marks = {"warning": "⚠", "error": "✖"}
            for event in events:
                self.log(f"{marks.get(event.get('level'), '◆')} {agent}: {event.get('message', '')}")

    def on_job_tail_drained(self, job_id):
        run = self.run_for_job(job_id)
        if run is not None and run["status"] in FINAL_STATUSES:
            self._persist_history_later(run)

    def live_runs_for_job(self, job_id) -> dict[str, LiveRun]:
        """agent -> LiveRun for one job."""
        return {agent: live for (job, agent), live in self.live_runs.items() if job == job_id}

    def live_for_run(self, run, load=True) -> dict[str, LiveRun]:
        """agent -> LiveRun for a run: followed in this session, or read from results/logs (when `load`)."""
        if not run or run.get("simulated"):
            return {}
        backend = run.get("backend") or {}
        followed = self.live_runs_for_job(backend.get("job_id"))
        job = self.jobs.job(backend.get("job_id"))
        if job is not None and run.get("status") in (*LIVE_STATUSES, "queued"):
            # The runner owns source identity. Never fill gaps with older disk versions.
            labels = getattr(self.jobs, "active_source_labels", None)
            active = labels(backend.get("job_id")) if callable(labels) else {
                label for label, *_path, status in self.jobs._run_sources(job) if status == "running"}
            return {label: live for label, live in followed.items()
                    if label in active and (live.start or live.rows) and not live.is_finished()}
        if load and run.get('remote') and backend.get('group') and backend.get('experiment_id'):
            from src.app.pipeline.execution_data import synced_execution_sources
            found, sources = synced_execution_sources(self.jobs.project_root, backend['group'], backend['experiment_id'])
            if found:
                active = {}
                for label, directory, version in sources:
                    live = self.disk_lives.load_version(directory, version)
                    if live and (live.start or live.rows) and not live.is_finished():
                        active[label] = live
                return active
        if load and backend.get("group") and backend.get("experiment_id"):
            from src.app.pipeline.tuning_monitor import study_summaries
            for method, study in study_summaries(self.jobs.project_root, run):
                for trial in study.get("trials", []):
                    version = trial.get("log_version")
                    label = f"{method} · {study['study']} · trial {trial['id']}"
                    if version and label not in followed:
                        directory = self.jobs.logs_dir / backend["group"] / backend["experiment_id"] / (study.get("log_method") or method)
                        live = self.disk_lives.load_version(directory, version)
                        if live:
                            followed[label] = live
        if followed or not (backend.get("group") and backend.get("experiment_id")):
            return followed
        agents = backend.get("agents") or []
        if not load:
            return self.disk_lives.cached(self.jobs.logs_dir, backend["group"], backend["experiment_id"], agents)
        return self.disk_lives.load(self.jobs.logs_dir, backend["group"], backend["experiment_id"], agents)

    def log_lines_for_run(self, run) -> tuple[list[str], str]:
        """(the pipeline output of a run, what to say when there is none)."""
        if not run or run.get("simulated"):
            return [], "Simulated demo runs have no pipeline output."
        job_id = (run.get("backend") or {}).get("job_id")
        if not job_id:
            return [], "This run was started outside ThetaIDE (command line or Slurm): its output was not captured."
        lines = self.jobs.log_lines(job_id)
        if lines:
            return lines, ""
        path = self.jobs.jobs_dir / f"{job_id}.log"
        try:
            return path.read_text(encoding="utf-8", errors="replace").splitlines(), ""
        except OSError:
            return [], f"No output was saved for this run ({path.name} is missing)."

    def run_folder(self, run):
        backend = (run or {}).get("backend") or {}
        if not (backend.get("group") and backend.get("experiment_id")):
            return None
        return self.jobs.logs_dir / backend["group"] / backend["experiment_id"]

    def on_job_hardware(self, job_id, hardware):
        run = self.run_for_job(job_id)
        if run is not None and run is self.selected and hardware.get("cpu_percent") is not None:
            self.monitor.show_hardware(hardware)

    def on_job_changed(self, job):
        if job.get('request', {}).get('site_ticket'):
            return
        run = self.run_for_job(job["job_id"])
        if run is None:
            if job.get("status") in ("pending", *LIVE_STATUSES):
                self.adopt_terminal_job(job)
            return
        status = {"pending": "starting"}.get(job.get("status"), job.get("status"))
        if run["status"] == "queued" and status in ("starting", "running"):
            self.log(f"Queue: {format_run_path(run['backend']['experiment_id'])} started.")
            run["status"] = status
            self.persist(run)
            self.activate(run)
            return
        if any(r is run for r in self.active_runs):
            if status in FINAL_STATUSES:
                code = job.get("returncode")
                detail = f" (exit code {code})" if code not in (None, 0) else ""
                if job.get("error"):
                    self.log(f"Job error: {job['error']}")
                self.finish(status, detail, run=run)
            elif run["status"] != status:
                run["status"] = status
                self.update_launch_state()
                self.refresh_runs()
        elif run["status"] != status and status in (*FINAL_STATUSES, "queued"):
            previous_status = run["status"]
            run["status"] = status  # e.g. removed from the queue, or finished while another run was followed
            Window._persist_history_later(self, run)
            if status in FINAL_STATUSES and not (previous_status == "queued" and status == "cancelled"):
                self.run_notifier.run_finished(run, status)
            self.refresh_runs()
            self.render_run()

    # ── Job queue ────────────────────────────────────────────────────────────

    def unique_experiment_id(self, name, is_recover=False):
        """<name>/<stamp>, with a counter for launches that share a stamp.
        When recovering a checkpoint (is_recover=True), preserves the exact experiment name."""
        if is_recover:
            return name
        logs = self.workspace_paths.results / "logs"
        config = getattr(self, "composed_config", None) or {}
        group = config.get("group") or (getattr(self, "current_experiment", None) or "").split("/")[0]
        stamp_format = config.get("experiment_stamp_format", EXPERIMENT_STAMP_FORMAT)
        base = saved_run_id(name, datetime.now().strftime(stamp_format))
        experiment_id, n = base, 2
        while experiment_id in self.issued_ids or (group and (logs / group / experiment_id).exists()):
            experiment_id, n = f"{base}-{n}", n + 1
        self.issued_ids.add(experiment_id)
        return experiment_id

    def add_to_queue(self, *, start=False):
        Window.queue_current(self, start=start)

    def queue_current(self, *, start=False, extra_overrides=(), label="", strict=False, done=None):
        """Queue the selected experiment.

        The Queue and Run buttons call this with no options. Agents comparing variants pass
        `extra_overrides`, appended to the command line and recorded on the run, and a `label`, which gives
        the variant its own results folder (<experiment id>-<label>), so variants never overwrite each other
        or earlier results. A refusal before the launch check is shown in the status bar, or with `strict`
        raised as LaunchError. The launch check itself runs in the validation process, off the GUI thread;
        `done(run, error)` receives its outcome (run is None when the launch was refused)."""

        def refuse(message, timeout=5000):
            if strict:
                raise LaunchError(message)
            self.statusBar().showMessage(message, timeout)

        if ((getattr(self, "composed_config", None) or {}).get("site") or {}).get("scheduler", "local") != "local":
            from src.app.sites.detached import batch_shell
            if not batch_shell(self.composed_config['site']):
                return refuse('This site requires an interactive launch from Run.')
            from .site_launch import launch
            return launch(self, queue_only=not start, overrides=extra_overrides, done=done)
        missing = self.check_missing_components()
        if missing:
            return refuse(f"Cannot queue: Missing component ({', '.join(missing)})", 6000)
        if not self.compose_valid:
            return refuse(f"Fix config errors before queueing{': ' + self.compose_error if self.compose_error else '.'}")
        if hasattr(self, "config_viewer") and self.config_viewer.is_dirty:
            if not self.config_viewer.save_to_disk(show_error=True):
                return refuse("The experiment has unsaved changes that could not be saved.")

        config = self.config()
        exp_target = getattr(self, "current_experiment", None)
        if not exp_target:
            return refuse("Please select or create an experiment to queue.")
        is_recover = False
        if hasattr(self, "config_viewer") and getattr(self.config_viewer, "raw_data", None):
            is_recover = bool(self.config_viewer.raw_data.get("recover", False))
        timestamp_toggle = getattr(getattr(self, "config_viewer", None), "chk_timestamp_experiment", None)
        timestamp = timestamp_toggle.isChecked() if timestamp_toggle is not None else True
        tuning = (getattr(self, "composed_config", None) or {}).get("tuning") or {}
        tuner_options = (tuning.get("options") or {}).get(tuning.get("component")) or {}
        if tuner_options.get("study_mode") == "resume":
            timestamp = False
        from src.app.pipeline.result_paths import result_identity
        _, result_id = result_identity(exp_target, experiment_id=config.name)
        label = str(label or "").strip()
        if label:
            slug = "".join(c if c.isalnum() or c in "-_." else "-" for c in label).strip("-.") or "variant"
            experiment_id = self.unique_experiment_id(f"{result_id}-{slug}")
        else:
            experiment_id = self.unique_experiment_id(result_id, is_recover=is_recover) if timestamp else result_id
        extra = [str(o) for o in extra_overrides or ()]
        overrides = [] if hasattr(self, "config_viewer") else config.overrides()
        overrides = [o for o in [*overrides, *extra] if not o.startswith("++experiment_id=")] + [f"++experiment_id='{experiment_id}'"]
        self.log(f"Queuing {format_run_path(experiment_id)}:\n  python run_pipeline.py {exp_target} {' '.join(overrides)}")
        overwrite = not (timestamp or label)

        def submitted(job, error):
            run = None
            if error is None:
                run = Window._record_queued(self, config, job, extra, label, start)
            if error is not None:
                self.queued(config, None, error)
            if done is not None:
                done(run, error)

        def prepared(plan, error):
            if error is not None:
                submitted(None, error)
                return
            Window._submit_queue_command(self, "launch", exp_target, overrides, done=submitted,
                                         queue=True, overwrite=overwrite, plan=plan)

        self.statusBar().showMessage(f"Checking {format_run_path(experiment_id)} before queueing…")
        self.backend.prepare_launch(exp_target, overrides, overwrite, self.jobs.launch_claims(), prepared)

    def _record_queued(self, config, job, extra, label, start):
        run = self.queued(config, job, None)
        if run is not None and (extra or label):
            run["overrides"] = extra
            run["label"] = label or None
            self.persist(run)
        if start and run is not None:
            self.open_job(job["job_id"])
            try:
                self.set_queue_running(True)
            except LaunchError as exc:
                self.queue_toggled("start", None, str(exc))
        return run

    def queued(self, config, job, error):
        if error:
            self.log(f"Could not add to queue: {error}")
            self.statusBar().showMessage("Could not add to queue; see the console.", 8000)
            return
        run = new_run(self.config_for_run(config), simulated=False)
        run["description"] = self.experiment_description()
        run["paradigm"] = (getattr(self, "composed_facts", None) or {}).get("paradigm")
        run.update(status="queued", log_since=0, metrics_since=0, metrics_byte=0, queue_position=job.get("position"), backend={
            key: job.get(key) for key in ("job_id", "experiment", "group", "experiment_id", "agents", "total_timesteps",
                                          "effective_timesteps")})
        if not self.persist(run):
            return
        self.runs.insert(0, run)
        self.refresh_runs()
        self.queue_running = bool(job.get("queue_running"))
        position = job.get("position")
        place = f"position {position + 1}" if position is not None else "confirmed by runner"
        hint = ("it runs after the jobs ahead of it" if self.queue_running
                else "the queue is paused; use Start or pause queue (Ctrl+Shift+R) to begin")
        run_label = format_run_path(job["experiment_id"])
        self.log(f"Queued {run_label} ({place}): {hint}.")
        self.statusBar().showMessage(f"Added {run_label} to the queue ({place}); {hint}.", 8000)
        self.update_launch_state()
        return run

    def on_queue_changed(self, data):
        unread = getattr(getattr(self, 'monitor', None), 'unread_site_tickets', lambda: {})()
        self._set_monitor_active(bool(data.get("active") or data.get("queued") or unread) or bool(self.active_runs))
        if self.queue_running != data["running"]:
            self.queue_running = data["running"]
            self.render_run()
        positions = {job["job_id"]: job["position"] for job in data.get("queued", [])}
        changed = False
        for run in [r for r in self.runs if r["status"] == "queued"]:
            position = positions.get(run["backend"].get("job_id"))
            if position is not None and run.get("queue_position") != position:
                run["queue_position"] = position
                changed = True
        if changed:
            self.refresh_runs()
            self.render_run()

    def _set_monitor_active(self, active):
        active = active or any(remote_run_is_active(run) for run in getattr(self, "runs", []))
        # Reconcile visibility even when the queue was already idle: layout
        # restoration and manually opened views can have made the tab visible.
        self._queue_has_active_jobs = active
        entry = self.tabs.tabs.get("monitor")
        visible = active or (entry is not None and self.tabs.currentWidget() is entry["widget"])
        self.tabs.set_tab_visible("monitor", visible)
        slider = self.pane_sliders.get("monitor")
        if slider:
            slider.blockSignals(True)
            slider.setChecked(visible)
            slider.blockSignals(False)
            self.update_pane_sliders_state()

    def _open_last_run_results(self, run):
        # JobManager starts the next queued job after emitting job_changed.
        if (self.active_runs or self.jobs.is_busy() or self._quitting
                or any(remote_run_is_active(item) for item in self.runs)):
            return
        self._set_monitor_active(False)
        backend = run.get("backend") or {}
        if run.get("remote") and backend.get("group") and backend.get("experiment_id"):
            self.results_view.open_run(backend["group"], backend["experiment_id"],
                                       failure=run.get("status") in ("failed", "error"),
                                       job_id=backend.get("job_id"))
            self.tabs.setCurrentWidget(self.results_panel)

    def _submit_queue_command(self, method, *args, done, **kwargs):
        submit = getattr(self.jobs, "submit_command", None)
        if callable(submit):
            status = self.statusBar()
            status.showMessage("Waiting for the training runner…")

            def acknowledged(result, error):
                status.clearMessage()
                done(result, error)

            submit(method, *args, done=acknowledged, delayed=status.showMessage, **kwargs)
            return
        try:
            result = getattr(self.jobs, method)(*args, **kwargs)
        except (LaunchError, KeyError) as exc:
            done(None, str(exc))
        else:
            done(result, None)

    def set_queue_running(self, running):
        action = "start" if running else "pause"
        Window._submit_queue_command(self, f"{action}_queue",
                                     done=lambda data, error: self.queue_toggled(action, data, error))

    def queue_toggled(self, action, data, error):
        if error:
            self.log(f"Could not {action} the queue: {error}")
            self.statusBar().showMessage(error, 8000)
            return
        self.queue_running = data["running"]
        if action == "start" and not data["running"]:
            self.statusBar().showMessage("The queue is empty; add experiments first.", 5000)
        else:
            self.log("Queue started: jobs will train as slots become available." if data["running"] else
                     "Queue paused: no new job will start; one already training keeps running.")
            if data["running"]:
                self.statusBar().showMessage("Queue running: jobs start as training slots become available.", 5000)

    def move_queued(self, job_id, position):
        Window._submit_queue_command(self, "move", job_id, position,
                                     done=lambda _result, error: self._queue_action_result("Move", error))

    def remove_queued(self, job_id):
        self.cancel_queue_job(job_id)

    def _queue_action_result(self, action, error):
        if error:
            self.log(f"{action} failed: {error}")
            self.statusBar().showMessage(f"{action} failed: {error}", 8000)

    def cancel_queue_job(self, job_id, target=""):
        Window._submit_queue_command(self, "cancel", job_id, target,
                                     done=lambda _result, error: self._queue_action_result("Cancel", error))

    def open_job(self, job_id, method_name=None):
        """Open the selected process in the Training Monitor."""
        run = self.run_for_job(job_id) or self.adopt_terminal_job(self.jobs.job(job_id) or {})
        if run is None:
            self.statusBar().showMessage("That job has no run record in this workspace.", 5000)
            return
        self.select_run(run)
        if method_name and method_name.startswith("sweep:"):
            self.monitor.focus_sweep(method_name.removeprefix("sweep:"))
        else:
            self.monitor.focus_agent(method_name or "")
            self.monitor.show_view("Overview")
        self._set_monitor_active(True)
        self.tabs.setCurrentWidget(self.monitor_panel)

    def view_run(self, run):
        """Open the run's generated output in Results."""
        backend = run.get("backend") or {}
        if backend.get("group") and backend.get("experiment_id"):
            self.results_view.open_run(backend["group"], backend["experiment_id"])
        self.tabs.setCurrentWidget(self.results_view)

    def latest_run(self):
        """The run the Training monitor shows: the one training now, else the most recent one."""
        return self.active or (self.runs[0] if self.runs else None)

    # ── Simulated demo (no training environment needed) ──────────────────────

    def demo_run(self):
        return next((run for run in self.active_runs if run["simulated"]), None)

    def start_demo(self):
        if self.demo_run() is not None:
            self.statusBar().showMessage("A run is already active. Stop it before starting another.", 4000)
            return
        run = new_run(self.config())
        if not self.persist(run):
            return
        self.activate(run)
        self.log(f"[demo] Started {run['config']['name']} · seed {run['config']['seed']} · {run['id']}")
        self.timer.start()

    def tick(self):
        run = self.demo_run()
        if run is None:
            return
        metric = sample(Config(**run["config"]), len(run["metrics"]) + 1)
        run["metrics"].append(metric)
        if self.selected is run:
            self.render_run()
        if len(run["metrics"]) % 10 == 0:
            self.log(f"[demo] step={metric['step']:>6}  reward={metric['reward']:.2f}  loss={metric['loss']:.4f}")
            self.persist(run)
        if len(run["metrics"]) >= 60:
            self.finish("completed", run=run)

    # ── Shared lifecycle ─────────────────────────────────────────────────────

    def stop_run(self):
        if (getattr(self, "selected", None) or {}).get("remote"):
            return
        run = self.active
        if not run:
            return
        if run["simulated"]:
            self.finish("stopped", run=run)
            return
        self.log(f"Stopping {format_run_path(run['backend']['experiment_id'])}: terminating the pipeline and its training processes…")
        self.cancel_queue_job(run["backend"]["job_id"])

    def finish(self, status, detail="", run=None):
        """`run` (by default the active run you are looking at) ended with `status`."""
        run = run if run is not None else self.active
        if run is None:
            return
        if run["simulated"]:
            self.timer.stop()
        run["status"] = status
        Window._persist_history_later(self, run)
        prefix = "[demo] " if run["simulated"] else ""
        self.log(f"{prefix}{status.capitalize()}{detail} · {run['id']}")
        if status == "failed":
            self.statusBar().showMessage("Training failed; output and error logs are in Results → Files.", 10000)
        self.active_runs = [r for r in self.active_runs if r is not run]
        self.run_notifier.run_finished(run, status)
        self.update_launch_state()
        self.refresh_runs()
        if not run["simulated"] and self.backend_connected:
            backend = run.get("backend") or {}
            group, experiment = backend.get("group"), backend.get("experiment_id")
            self.request_disk_runs([(group, experiment)] if group and experiment else None)
        self.render_run()
        QTimer.singleShot(0, lambda: self._open_last_run_results(run))

    def select_run(self, run):
        self.selected = run
        if hasattr(self, "monitor"):
            self.monitor.show_selected(run)
        self.render_run()
        path = run.get("_metrics_deferred")
        if path and hasattr(self, "history_loader"):
            def received(points, error):
                if error:
                    self.log(f"Could not load run metrics: {error}")
                elif run.get("_metrics_deferred") == path:
                    run["metrics"] = points
                    run.pop("_metrics_deferred", None)
                    run.pop("_metric_summary", None)
                    if self.selected is run:
                        self.render_run()

            self.history_loader.load_metrics(run, received)
        elif path:
            from .model import load_run_metrics
            try:
                load_run_metrics(run)
            except (OSError, ValueError) as exc:
                self.log(f"Could not load run metrics: {exc}")
        self.backfill_metrics(run)
        self.load_disk_metrics(run)

    # ── Training monitor (widgets and drawing live in MonitorPanel) ──────────

    def render_run(self):
        if hasattr(self, "monitor"):
            self.monitor.render()

    def backfill_metrics(self, run):
        """Fetch the full metrics of a finished trained run recorded before all metrics were kept."""
        if run["simulated"] or run["status"] not in FINAL_STATUSES or run.get("metrics_backfilled"):
            return
        # A job may have finished while the desktop was closed. Fetch its
        # complete archival metrics only when selected, on the backend worker.
        backend = run["backend"]
        agents = backend.get("agents") or []
        if not agents:
            return
        agent = agents[0]
        self.backend.run_metrics(backend["group"], backend["experiment_id"], agent,
                                 lambda data, error: self.backfill_received(run, data, error))

    def backfill_received(self, run, data, error):
        run["metrics_backfilled"] = True  # try once; the results folder may have been deleted
        if error:
            return
        points = metric_points_from_api(data["metrics"], by_updates=reads_static_dataset(run.get("paradigm")))
        if points:
            run.pop("_metrics_deferred", None)
            run.pop("_metric_summary", None)
            run["metrics"] = points
            self.persist(run)
            if self.selected is run:
                self.render_run()

    def refresh_runs(self, *_):
        if hasattr(self, "settings_runs_count_label"):
            self.settings_runs_count_label.setText(str(len(self.runs)))
        # Sync the Monitor's run selector
        if hasattr(self, "monitor"):
            self.monitor.set_runs(self.runs)

    def site_synced(self, *_):
        """A Sync control finished; reload runs unless the recorded sync was already handled."""
        self.site_sync_records.check()

    def request_disk_runs(self, targets=None):
        """Refresh the shared inventory after a run change or site sync."""
        targeted = getattr(self.backend, "refresh_run_listing", None)
        if targets and callable(targeted):
            def received(data, error):
                if data is not None and "updated_runs" in data:
                    for key in targets:
                        self.disk_entries.pop(key, None)
                    self.disk_entries.update(((entry["group"], entry["experiment_id"]), entry)
                                             for entry in data["updated_runs"])
                else:
                    self.disk_runs_received(data, error)
                if hasattr(self, "results_view"):
                    self.results_view.receive_run_listing(data, error)

            targeted(targets, received)
            return
        self.backend.list_runs(self.disk_runs_received)
        if hasattr(self, "results_view"):
            self.results_view.loader.list_runs()

    def _results_files_changed(self, data, error):
        if error or "updated_runs" not in data or data.get("removed_runs") or any(
            self.disk_entries.get((entry["group"], entry["experiment_id"])) != entry
            for entry in data["updated_runs"]
        ):
            self.disk_runs_received(data, error)

    def disk_runs_received(self, data, error):
        if error:
            self.log(f"Could not list runs in results/logs: {error}")
            return
        remote_active = {run["id"] for run in self.runs if remote_run_is_active(run)}
        self.disk_entries = {(entry["group"], entry["experiment_id"]): entry for entry in data.get("runs", [])}
        linked = {}
        for run in self.runs:
            if not run["simulated"] and not run.get("transient"):
                key = run["backend"]["group"], run["backend"]["experiment_id"]
                linked.setdefault(key, []).append(run)
        previous = {run["id"]: run for run in self.runs if run.get("transient")}
        self.runs = [run for run in self.runs if not run.get("transient")]
        for key, entry in self.disk_entries.items():
            if key in linked:
                for run in linked[key]:
                    if run.get('remote'):
                        run['remote'] = entry.get('remote') or run['remote']
                        run['status'] = disk_run(entry)['status']
                continue  # the app already has a record for this run
            fresh = disk_run(entry)
            run = previous.get(fresh["id"])
            if run is None:
                run = fresh
            else:  # keep the same record (and any metrics already loaded) so selections stay valid
                previous_remote = run.get("remote") or {}
                run.update({k: v for k, v in fresh.items() if k not in ("metrics", "notes")})
                if run.get("remote") and (entry.get("remote") or {}) != previous_remote:
                    run["metrics"] = []
                    run.pop("metrics_requested", None)
            self.runs.append(run)
        self.runs.sort(key=lambda r: r.get("created") or "", reverse=True)
        if self.selected is not None and not any(run is self.selected for run in self.runs):
            self.selected = None  # its folder was deleted
        self.refresh_runs()
        self._set_monitor_active(bool(self.active_runs) or self.jobs.is_busy())
        if self.selected is None and self.latest_run() is not None:
            self.select_run(self.latest_run())
        elif self.selected is not None and self.selected.get("remote"):
            self.select_run(self.selected)
        ended = [run for run in self.runs if run['id'] in remote_active
                 and not remote_run_is_active(run)]
        if ended:
            last = self.selected if any(run is self.selected for run in ended) else ended[0]
            QTimer.singleShot(0, lambda: self._open_last_run_results(last))

    def load_disk_metrics(self, run):
        """Fetch the metrics of a run found in results/logs (the app has none recorded for it)."""
        if run.get("origin") != "cli" or run["backend"].get("job_id") or run["metrics"] or run.get("metrics_requested"):
            return
        agents = run["backend"].get("agents") or []
        if not agents:
            return
        run["metrics_requested"] = True
        self.backend.run_metrics(run["backend"]["group"], run["backend"]["experiment_id"], agents[0],
                                 lambda data, error: self.disk_metrics_received(run, data, error))

    def disk_metrics_received(self, run, data, error):
        if error:
            run["metrics_requested"] = False  # allow a retry on the next selection
            self.log(f"Could not load metrics for {format_run_path(run['backend']['experiment_id'])}: {error}")
            return
        run.pop("_metrics_deferred", None)
        run.pop("_metric_summary", None)
        run["metrics"] = metric_points_from_api(data["metrics"],
                                                by_updates=reads_static_dataset(run.get("paradigm")))
        if not run.get("transient"):
            self.persist(run)
        if self.selected is run:
            self.render_run()
        self.refresh_runs()

    def by_id(self, run_id):
        return next((run for run in self.runs if run["id"] == run_id), None)

    def tree_selected(self, item, _):
        pass

    def load_run_config(self, run):
        """Put a run record's builder config into the experiment builder; return why not, or None."""
        cfg_dict = None
        group = run.get("backend", {}).get("group")
        exp_id = run.get("backend", {}).get("experiment_id")
        if group and exp_id:
            saved_cfg = self.workspace_paths.results / "logs" / group / exp_id / "config.yaml"
            if saved_cfg.is_file():
                try:
                    cfg_dict = yaml.safe_load(saved_cfg.read_text(encoding="utf-8"))
                except Exception:
                    cfg_dict = None
        if cfg_dict is None and hasattr(self, "store"):
            store_cfg = self.store.root / run.get("id", "") / "config.yaml"
            if store_cfg.is_file():
                try:
                    cfg_dict = yaml.safe_load(store_cfg.read_text(encoding="utf-8"))
                except Exception:
                    cfg_dict = None

        if isinstance(cfg_dict, dict):
            self.set_config(cfg_dict)
            self.tabs.setCurrentWidget(self.config_panel)
            self.log(f"Loaded exact configuration from {run['id']}. Launch to create a new run.")
            return None

        if "config" in run and isinstance(run["config"], dict):
            self.set_config(Config(**run["config"]))
            self.tabs.setCurrentWidget(self.config_panel)
            self.log(f"Loaded configuration from {run['id']}. Launch to create a new run.")
            return None

        return "Could not load saved configuration for this run."

    def open_discussion_figure_picker(self, target):
        # Results already has the run catalog, even before Discussion's first refresh returns.
        self.tabs.setCurrentWidget(self.discussion_panel)
        self.discussion_panel.open_picker(target, runs=self.results_view.explorer.runs)

    def load_results_config(self, run_key):
        """The Results panel's Load in experiment builder: find the run record for a results/logs folder."""
        group, experiment_id = run_key.split("/", 1)
        run = next((r for r in self.runs if not r["simulated"] and r["backend"].get("group") == group
                    and r["backend"].get("experiment_id") == experiment_id), None)
        if run is None:
            return ("No builder config is saved for this run (only runs Theta-IDE launched or listed have one). "
                    "Its full saved config is in the Config tab.")
        return self.load_run_config(run)

    def export_config(self):
        config = self.config()
        exp_target = getattr(self, "current_experiment", None)
        if not exp_target and hasattr(self, "config_viewer") and getattr(self.config_viewer, "current_path", None):
            cur = self.config_viewer.current_path
            try:
                exp_target = str(cur.relative_to(self.workspace_paths.config / "experiment"))
            except Exception:
                exp_target = cur.stem
        if not exp_target:
            exp_target = getattr(config, "name", "experiment")

        raw_yaml = None
        if hasattr(self, "config_viewer") and getattr(self.config_viewer, "raw_data", None):
            raw_yaml = self.config_viewer.config_text()
        elif hasattr(config, "recipe_yaml"):
            raw_yaml = config.recipe_yaml()

        if not raw_yaml:
            source = self.workspace_paths.resolve_config(f"experiment/{exp_target}.yaml")
            raw_yaml = source.read_text(encoding="utf-8") if source.is_file() else ""
        from PyQt6.QtWidgets import QFileDialog
        default = self.workspace_paths.results / "exports" / f"{Path(str(exp_target)).name}.yaml"
        path, _ = QFileDialog.getSaveFileName(self, "Save recipe YAML", str(default), "YAML (*.yaml *.yml)")
        if not path:
            return
        try:
            Path(path).parent.mkdir(parents=True, exist_ok=True)
            Path(path).write_text(raw_yaml, encoding="utf-8")
        except OSError as exc:
            QMessageBox.warning(self, "Save Failed", f"Could not write YAML: {exc}")
            return
        self.log(f"Saved recipe YAML to {path}.")

    def install_package_archive(self):
        """Install a package archive (``theta component export``) the way the Hub installs a release."""
        from PyQt6.QtWidgets import QFileDialog

        from src.app.components.archive import component_from_archive
        if not getattr(self, "has_workspace", False) or not hasattr(self, "hub_client"):
            QMessageBox.information(self, "Install from archive", "Open a workspace to install packages.")
            return
        path, _ = QFileDialog.getOpenFileName(self, "Install package from archive", str(Path.home()),
                                              "Theta package archives (*.zip)")
        if not path:
            return
        try:
            component = component_from_archive(path)
        except Exception as exc:
            QMessageBox.warning(self, "Install from archive", f"{Path(path).name} is not a Theta package archive: {exc}")
            return

        def finished(component_id, success, message):
            if component_id != component.id:
                return
            self.hub_client.installFinished.disconnect(finished)
            if success:
                self.log(f"Installed {component.id} {component.version} from {path}.")
            else:
                QMessageBox.warning(self, "Install from archive", f"Could not install {component.id}: {message}")

        self.hub_client.installFinished.connect(finished)
        self.log(f"Installing {component.id} {component.version} from {path}…")
        self.hub_client.install_async(component)

    def scaffold_plugin(self):
        from .scaffold_dialog import ScaffoldPluginDialog
        dialog = ScaffoldPluginDialog(workspace_root=self.workspace_paths.root, parent=self)
        if dialog.exec() and dialog.scaffold_result and dialog.scaffold_result.success:
            from .config_panel.catalogs import invalidate_config_tree
            invalidate_config_tree()
            res = dialog.scaffold_result
            self.log(f"Scaffolded {res.component_id} component plugin at {res.target_dir} ({len(res.created_files)} files).")
            try:
                if hasattr(self, "components_panel") and hasattr(self.components_panel, "components_tree"):
                    self.components_panel.components_tree.populate()
            except Exception as exc:
                self.log(f"Warning during tree refresh: {exc}")
            QMessageBox.information(
                self,
                "Scaffolding Successful",
                f"Successfully scaffolded {res.component_id} component plugin!\n\nTarget directory: {res.target_dir}\nCreated {len(res.created_files)} files.",
            )

    def reload_components(self):
        from src.app.core.hot_reload import reload_component_modules
        reloaded = reload_component_modules()
        msg = f"Hot-reloaded {len(reloaded)} component modules live."
        self.log(msg)
        if hasattr(self, "components_panel") and hasattr(self.components_panel, "components_tree"):
            self.components_panel.components_tree.refresh()
        QMessageBox.information(
            self,
            "Hot-Reload Complete",
            f"{msg}\n\nRefreshed model, agent, and environment registries.",
        )

    def log(self, message):
        if hasattr(self, "console"):
            self.console.appendPlainText(message)

    def console_command(self, cmd_override=None):
        if cmd_override is not None:
            command = cmd_override.strip()
        elif hasattr(self, "command"):
            command = self.command.text().strip()
            self.command.clear()
        else:
            command = ""
        self.log(f"theta › {command}")
        if command == "clear":
            self.console.clear()
        elif command == "help":
            self.log("help    Show commands\nstatus  Show the active run\nconfig  Show the equivalent run_pipeline command\nclear   Clear output\n(Use the Terminal tab for an interactive shell with tmux support.)")
        elif command == "status":
            states = [f"simulated demo {run['status']}" if run["simulated"] else
                      f"{run['status']} · {format_run_path(run['backend']['experiment_id'])} · job {run['backend']['job_id']}"
                      for run in self.active_runs]
            self.log(f"Training: {' | '.join(states) or 'idle'} · {len(self.runs)} records")
        elif command == "config":
            self.log(self.config().command())
        elif command:
            self.log(f"Unknown command '{command}'. Type help or switch to the Terminal tab.")

    def quit_app(self):
        """Quit the desktop; training continues in the independent runner."""
        self._quitting = True
        if not self.close():
            if not getattr(self, "_draining_run_saves", False):
                self._quitting = False  # the user cancelled closing unsaved work
            return
        QApplication.quit()

    def closeEvent(self, event):
        if not getattr(self, "has_workspace", True):
            event.accept()
            self.closed_without_workspace.emit()
            return
        if self._shutting_down:
            event.accept()
            return
        if (not getattr(self, "_draining_run_saves", False) and hasattr(self, "plugin_manager")
                and not self.plugin_manager.can_shutdown()):
            event.ignore()
            return
        history = getattr(self, "history_loader", None)
        if history is not None and hasattr(history, "saves_finished"):
            if not getattr(self, "_draining_run_saves", False):
                self._draining_run_saves = True
                if getattr(self.jobs, "timer", None) is not None:
                    self.jobs.timer.stop()
                for run in self.active_runs:
                    if not run["simulated"]:
                        self._persist_history_later(run)
                if history.saving:
                    history.saves_finished.connect(self._close_after_run_saves)
            if history.saving:
                self.statusBar().showMessage("Saving run history…")
                event.ignore()
                return
        self._shutting_down = True
        if hasattr(self, "discussion_panel"):
            self.discussion_panel.shutdown()
        if history is not None:
            history.shutdown()
        shutdown_backend = getattr(getattr(self, "backend", None), "shutdown", None)
        if callable(shutdown_backend):
            shutdown_backend()
        self.save_session()
        for viewer in self.findChildren(ConfigViewer):
            viewer.flush_pending_save()  # edits typed in the last moment before closing
        for run in list(self.active_runs):
            if run["simulated"]:
                self.finish("stopped", run=run)
            elif not getattr(self, "_draining_run_saves", False):
                self.persist(run)
        self.jobs.shutdown()
        if hasattr(self, "plugin_manager") and self.plugin_manager is not None:
            self.plugin_manager.shutdown(check=False)
        if hasattr(self, "reloader") and self.reloader is not None:
            self.reloader.stop()
        if hasattr(self, "terminal_panel"):
            for term in self.terminal_panel.terminals:
                term.close()
        if hasattr(self, "hotkey_manager"):
            self.hotkey_manager.cleanup()
        if hasattr(self, "_zoom_persist_timer") and self._zoom_persist_timer.isActive():
            self._zoom_persist_timer.stop()
            self._persist_zoom()
        event.accept()
        if self.tray is not None:
            self.tray.remove()
        # main() enables quitOnLastWindowClosed. Calling quit() here re-enters
        # native macOS termination before this close event returns, leaving
        # deferred WebEngine widget deletion to run during native exit cleanup.

    def _close_after_run_saves(self):
        resume_reload = getattr(self, "_resume_frontend_reload", None)
        if resume_reload is not None:
            self._resume_frontend_reload = None
            resume_reload()
            return
        if self.close() and self._quitting:
            QApplication.quit()

    def _make_reload_button(self):
        button = QToolButton()
        button.setObjectName("footerReload")
        button.setText("Reload")
        button.setAccessibleName("Reload ThetaIDE")
        button.setToolTip("Restart ThetaIDE to load code changes. Background training continues.")
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        button.clicked.connect(self.reload_frontend)
        button.setVisible(self.settings_manager.show_reload_button)
        return button

    def reload_frontend(self):
        """Reload the frontend process cleanly."""
        from .terminal_reloader import reload_frontend
        reload_frontend(window=self, app=QApplication.instance(), reloader=getattr(self, "reloader", None))


def main():
    parser = argparse.ArgumentParser(description="ThetaIDE PyQt frontend proof of concept")
    from src.app.workspace import NotAWorkspace, WorkspacePaths, read_identity
    parser.add_argument("--workspace", type=Path, help="The workspace folder to open (defaults to the last opened workspace)")
    parser.add_argument("--data-dir", type=Path)
    parser.add_argument("--open-link", help="Open a Theta viewer link on launch")
    parser.add_argument("--startup-diagnostics", type=Path, help="Write startup profiles and UI latency diagnostics")
    parser.add_argument("--startup-latency-only", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--diagnostics-exit-after", type=float, default=0, help=argparse.SUPPRESS)
    parser.add_argument("--install-desktop-entry", action="store_true",
                        help="Linux: add ThetaIDE (with its icon) to the application menu and exit")
    args = parser.parse_args()
    if args.install_desktop_entry:
        entry, icon = install_desktop_entry()
        print(f"Installed {entry}\nInstalled {icon}")
        return 0
    from .workspaces import desktop_lock, last_workspace, remember_workspace

    explicit_workspace = args.workspace is not None or bool(os.environ.get("THETA_WORKSPACE"))
    try:
        if args.workspace is not None:
            args.workspace = args.workspace.expanduser().resolve()
            read_identity(args.workspace)
        elif explicit_workspace:
            args.workspace = WorkspacePaths.for_process().root
        else:
            args.workspace = last_workspace()
    except NotAWorkspace as exc:
        print(f"theta-ide: {exc}", file=sys.stderr)
        return 2
    set_windows_app_id()  # before any window: the taskbar then shows ThetaIDE's icon, not python.exe's
    if sys.platform == "darwin":
        try:
            import ctypes
            libc = ctypes.CDLL(None)
            if hasattr(libc, "setprogname"):
                libc.setprogname(b"ThetaIDE")
        except Exception:
            pass

    QApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts, True)
    QApplication.setApplicationName("ThetaIDE")
    QApplication.setApplicationDisplayName("ThetaIDE")
    QApplication.setDesktopFileName(DESKTOP_FILE_NAME)
    QApplication.setOrganizationName("ThetaIDE")
    QApplication.setOrganizationDomain("thetaide.org")

    app = QApplication(["ThetaIDE"] + sys.argv[1:])
    from .deep_links import LinkEvents, open_link
    link_events = LinkEvents(app)
    app.setApplicationName("ThetaIDE")
    app.setApplicationDisplayName("ThetaIDE")
    configure_macos_application()
    app.setStyle("Fusion")
    if sys.platform == "darwin":
        app.setFont(QFont(".AppleSystemUIFont", 10))
    else:
        app.setFont(QFont("Segoe UI", 10))
    app.setStyleSheet(STYLE)
    app.wheel_guard = wheel_guard.install(app)

    if ICON_PATH.is_file():
        app.setWindowIcon(window_icon())  # default icon inherited by top-level windows

    empty = None
    lock = desktop_lock(args.workspace) if args.workspace is not None else None
    if lock is not None and not lock.tryLock():
        if explicit_workspace:
            print(f"theta-ide: Workspace is already open or unavailable: {args.workspace}", file=sys.stderr)
            return 2
        lock = None

    if lock is None:
        args.workspace = None
        app.setQuitOnLastWindowClosed(False)
        empty = Window(None)
        wait_for_workspace = QEventLoop()
        empty.closed_without_workspace.connect(wait_for_workspace.quit)

        def select_workspace(root):
            nonlocal lock
            candidate = desktop_lock(root)
            if not candidate.tryLock():
                empty.statusBar().showMessage(f"Workspace is already open or unavailable: {root}", 5000)
                return
            lock = candidate
            args.workspace = root
            empty.setEnabled(False)
            wait_for_workspace.quit()

        empty.workspace_requested.connect(select_workspace)
        empty.show()
        if sys.platform == "darwin" and QApplication.platformName() == "cocoa":
            QTimer.singleShot(0, lambda: activate_macos_window(empty))
        wait_for_workspace.exec()
        if args.workspace is None:
            return 0

    paths = WorkspacePaths(args.workspace)
    app.aboutToQuit.connect(lock.unlock)
    from src.app.workspace_guidance import refresh_guidance
    refresh_guidance(paths)
    if args.data_dir is None:
        args.data_dir = paths.data_dir / "runs" if paths.data_dir.name == ".thetaide" else paths.data_dir
    from . import error_log
    error_log.install(paths.data_dir)

    try:
        window = Window(args.data_dir, workspace=args.workspace)
    except OSError as exc:
        QMessageBox.critical(empty, "Workspace unavailable", f"Could not open local run storage:\n{exc}")
        return 1
    window.release_workspace = lock.unlock
    if QApplication.platformName() != "offscreen":
        remember_workspace(paths.root)

    def report_error(message, path):
        window.log(f"Unexpected error: {message}. Details: {path}")
        window.statusBar().showMessage(f"Unexpected error: {message} (logged to {path.name})", 10000)

    error_log.set_reporter(report_error)
    app.aboutToQuit.connect(lambda: error_log.set_reporter(None))
    window.setWindowIcon(window_icon())
    window.show()
    if empty is not None:
        empty.close()
    if args.startup_diagnostics:
        from .startup_diagnostics import attach
        attach(app, window, args.diagnostics_exit_after)
    if sys.platform == "darwin" and QApplication.platformName() == "cocoa":
        # QApplication.setWindowIcon alone does not reliably supply the Dock icon
        # for a Python-launched Qt app; set it on the native top-level window too.
        native_window = window.windowHandle()
        if native_window is not None:
            native_window.setIcon(window_icon())
        # Let the event loop start before asking macOS to expose the app in the Dock
        # and bring the window forward.
        QTimer.singleShot(0, lambda: activate_macos_window(window))

    from .tray import TrayController

    window.tray = TrayController(window)

    def open_startup_links():
        link_events.connect(lambda value: open_link(window, value))
        if args.open_link:
            open_link(window, args.open_link)

    QTimer.singleShot(0, open_startup_links)
    app.setQuitOnLastWindowClosed(True)  # jobs live in the independent runner
    app.aboutToQuit.connect(window.jobs.shutdown)  # disconnect; background training continues
    app.aboutToQuit.connect(window.backend.shutdown)
    app.aboutToQuit.connect(window.history_loader.shutdown)

    from .terminal_reloader import TerminalReloader

    reloader = TerminalReloader(window=window, app=app)
    window.reloader = reloader
    app.aboutToQuit.connect(reloader.stop)

    # Clean POSIX signal handling: allow Ctrl+C (SIGINT) and SIGTERM to quit QApplication cleanly
    import signal

    def _sig_handler(*_):
        reloader.stop()
        app.quit()

    signal.signal(signal.SIGINT, _sig_handler)
    signal.signal(signal.SIGTERM, _sig_handler)
    sigint_timer = QTimer()
    sigint_timer.start(250)
    sigint_timer.timeout.connect(lambda: None)

    if sys.stdin.isatty():
        sys.stdout.write(
            "\033[90m[Theta-IDE] Ready · Press \033[1;36mCtrl+R\033[0m\033[90m in this terminal to reload frontend\033[0m\r\n"
        )
        sys.stdout.flush()

    reloader.start()

    try:
        return app.exec()
    finally:
        reloader.stop()
