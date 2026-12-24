"""Results panel: tick runs on the left; see every metric, value and file they produced on the right."""

from __future__ import annotations

from pathlib import PurePosixPath

from PyQt6.QtCore import Qt, QTimer, pyqtSignal
from PyQt6.QtWidgets import (
    QFileDialog,
    QHBoxLayout,
    QInputDialog,
    QMessageBox,
    QSizePolicy,
    QSplitter,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from ..tree_tools import refresh_tool_icons
from ..breadcrumbs import BreadcrumbTitle
from ..method_labels import RunLegendLabel
from ..run_legend import RunLegend
from ..widgets import label
from .artifacts import ArtifactBrowser
from .config_diff import run_config_path
from .data import Source, summary_rows
from .explorer import RunExplorer
from .inspector import PointInspector, format_value
from .loader import ResultsLoader
from .metrics_catalog import AXIS_COLUMNS
from .plot_grid import PlotGrid, chart_title
from .summary import SummaryView
from src.app.pipeline.result_paths import SEED_NAME, TRIAL_NAME, format_run_path

PALETTE = (
    "#b8bb26",
    "#83a598",
    "#fabd2f",
    "#d3869b",
    "#8ec07c",
    "#fe8019",
    "#fb4934",
    "#689d6a",
    "#458588",
    "#d79921",
    "#b16286",
    "#98971a",
)
# Artifact tabs: the kinds each lists, and what it says when the ticked runs have none.
ARTIFACT_TABS = {
    "Files": (None, "Select runs to list every file they produced."),
    "Config": (("config",), "The selected runs have no saved experiment YAML or resolved config."),
}
TIME_COLUMNS = ("training_time_seconds", "time/total")  # a run's training time, for the Overview cards


def duration(seconds: float) -> str:
    if seconds >= 3600:
        return f"{int(seconds // 3600)}h {int(seconds % 3600 // 60):02d}m"
    if seconds >= 60:
        return f"{int(seconds // 60)}m {int(seconds % 60):02d}s"
    return f"{seconds:.1f}s"


def _saved_legend_labels(sources):
    labels = {}
    for source in sources:
        experiment = format_run_path(source.experiment_id).split("/")
        version = source.version.split("/") if source.version else []
        seed = None
        for index, part in enumerate(version):
            if match := SEED_NAME.fullmatch(part):
                seed = int(match[1])
                version[index] = f"Seed {match[1]}"
            elif match := TRIAL_NAME.fullmatch(part):
                version[index] = f"Trial {match[1]}"
        tooltip = "/".join(part for part in (source.run_key, source.agent, source.version) if part)
        labels[source] = RunLegendLabel((source.group, *experiment, source.agent, *version), tooltip, seed)
    return labels


class ResultsPanel(QWidget):
    """Everything the ticked runs produced.

    Monitors: one chart per metric, against the first step column the runs logged; running experiments
    expose generated files while live monitoring stays in Monitor.
    Diagnostics: saved rich monitor snapshots, shown only for runs that produced them.
    Config and Files: artifacts in the runs' manifests, previewed by kind. The run tree's sync button
    pulls a run that ran on a site other than local.

    `backend` needs get(path, callback); `settings` (optional) is the app's settings manager, which
    keeps the tab order and run tree's header layout.
    `load_config(run_key)` (optional) puts a run's saved builder config into the experiment builder and
    returns None, or returns why it could not.
    """

    external_listing = pyqtSignal(object, object)
    artifact_link_failed = pyqtSignal(str)

    def __init__(self, backend, settings=None, load_config=None, parent=None):
        super().__init__(parent)
        self.settings = settings
        self.load_config = load_config
        self.curves: dict[str, list] = {}  # metric -> [(label, chart points, color)], as drawn
        self.loader = ResultsLoader(backend, self)
        self.sources: list[Source] = []
        self.axis: str | None = None  # the step column every chart is drawn against
        self._draw_key = None
        self._draw_generation = 0
        self._pending_draw = None

        self.explorer = RunExplorer(settings_manager=settings)
        self.explorer.selection_changed.connect(self._selection_changed)
        self.explorer.manifest_wanted.connect(self.loader.load_manifest)
        self.explorer.refresh_requested.connect(self.refresh)
        self.explorer.archive_requested.connect(self._archive_run)
        self.explorer.delete_requested.connect(self._delete_run)
        self.explorer.delete_selection_requested.connect(self._delete_selection)
        self.explorer.archive_group_requested.connect(self._archive_group)
        self.explorer.delete_group_requested.connect(self._delete_group)
        self.explorer.rename_requested.connect(self._rename_results)
        from ..site_sync import RunSiteSyncControl
        self.site_sync = RunSiteSyncControl(self.explorer.btn_sync, self)
        self.site_sync.synced.connect(lambda _: self.refresh())
        self.remotes: dict[str, dict] = {}  # run key -> its site execution record
        self.tabs = QTabWidget()
        # Hidden pages participate in QTabWidget's minimumSizeHint: a wide page could otherwise
        # consume the entire splitter width and leave the explorer handle with no legal travel.
        self.tabs.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Expanding)
        self.tabs.setMinimumWidth(360)
        self.tabs.setDocumentMode(True)
        self.tabs.setMovable(True)
        self.tab_corner = QWidget()  # buttons a layout puts beside the tabs (the Control rail's Export)
        QHBoxLayout(self.tab_corner).setContentsMargins(0, 0, 4, 0)
        self.tabs.setCornerWidget(self.tab_corner)
        self.curves_page = QWidget()
        QVBoxLayout(self.curves_page).setContentsMargins(8, 6, 0, 0)
        self.curves_body: QWidget | None = None
        self.legend = RunLegend()
        self.legend.visibility_changed.connect(self.redraw)
        self.legend.hide()
        self.grid = PlotGrid(show_actions=False)
        self.grid.configure(collapsible=True)
        self.grid.point_hovered.connect(self._point_hovered)
        self._parking = QWidget(self)  # holds the widgets the current layout leaves out; never shown
        self._parking.hide()
        self.inspector = PointInspector(self._parking)
        self.diagnostics_page = QWidget()
        QVBoxLayout(self.diagnostics_page).setContentsMargins(0, 0, 0, 0)
        self.diagnostics_view = None
        self.summary = SummaryView()
        self.summary.changed.connect(self.update_summary)
        self.summary.setParent(self._parking)
        self.sweeps_page = QWidget()
        QVBoxLayout(self.sweeps_page).setContentsMargins(0, 0, 0, 0)
        self.sweeps_view = None
        # Artifact tabs start empty and build their browser when first opened: each one is hundreds of
        # widgets, and the app restyles every widget when its theme is applied.
        self.browsers: dict[str, ArtifactBrowser] = {}
        self._pages: dict[str, QWidget] = {}
        for name in ARTIFACT_TABS:
            page = QWidget()
            QVBoxLayout(page).setContentsMargins(0, 0, 0, 0)
            self._pages[name] = page
        self._build_tabs()
        self._select_first_tab()
        self._keep_tab_on_show = False
        self.tabs.currentChanged.connect(self._tab_opened)
        self.tabs.tabBar().tabMoved.connect(self._save_tab_order)
        self.run_title = BreadcrumbTitle()
        self.run_title.hide()

        self.root = QVBoxLayout(self)
        self.root.setContentsMargins(18, 14, 18, 12)
        self.root.setSpacing(10)
        self.frame: QWidget | None = None
        self.status = label("", "muted")
        self.status.setProperty("typographyRole", "subtitle")
        self.status.setParent(self._parking)
        self._compose()

        self.loader.runs_listed.connect(self._runs_listed)
        self.loader.manifest_loaded.connect(self.explorer.add_manifest)
        self.loader.manifest_loaded.connect(lambda _manifest: self.update_artifacts())
        self.loader.manifest_loaded.connect(lambda manifest: self._finish_artifact_link(manifest.run_key))
        self.loader.manifest_failed.connect(self._fail_artifact_link)
        self.loader.file_deleted.connect(self._artifact_deleted)
        self.loader.table_loaded.connect(lambda _source: self.redraw())
        self.loader.failed.connect(lambda message: self.status.setText(f"Could not load: {message}"))

        self.unfinished: set[str] = set()
        self.run_count = 0
        self._listing: tuple = ()
        self._run_revisions = {}
        self._poll_count = 0
        self._watch_targets = set()
        self._watch_branches = set()
        self._watch_refreshing = False
        self._result_watch = None
        from ..local_backend import LocalBackend
        if isinstance(backend, LocalBackend):
            from .watch import ResultWatch
            self._result_watch = ResultWatch(backend, self)
            self._result_watch.changed.connect(self._watch_changed)
        self._pending_open_run = None
        self._pending_log = None
        self._pending_artifact = None
        self._linked_run = None
        self._tab_opened(self.tabs.currentIndex())
        self.redraw()
        self.refresh_timer = QTimer(self)
        self.refresh_timer.setInterval(4000)
        self.refresh_timer.timeout.connect(self._poll_generated_results)
        self.refresh_timer.start()

    # ── Layouts ──────────────────────────────────────────────────────────────

    def _build_tabs(self):
        pages = {
            "files": ("Files", self._pages["Files"]),
            "monitors": ("Monitors", self.curves_page),
            "diagnostics": ("Diagnostics", self.diagnostics_page),
            "sweeps": ("Sweeps", self.sweeps_page),
            "config": ("Config", self._pages["Config"]),
        }
        saved = self.settings.get("results", "tab_order") if self.settings is not None else None
        preferred = []
        if isinstance(saved, list):
            preferred = [key for key in saved if isinstance(key, str) and key in pages]
        for key in dict.fromkeys((*preferred, *pages)):
            title, page = pages[key]
            index = self.tabs.addTab(page, title)
            self.tabs.tabBar().setTabData(index, key)
            if key in {"diagnostics", "sweeps"}:
                self.tabs.setTabVisible(index, False)

    def _save_tab_order(self, _from, _to):
        if self.settings is not None:
            bar = self.tabs.tabBar()
            self.settings.persist_key("results", "tab_order", [bar.tabData(index) for index in range(bar.count())])

    def _select_first_tab(self):
        for index in range(self.tabs.count()):
            if self.tabs.isTabVisible(index):
                self.tabs.setCurrentIndex(index)
                break

    def _compose(self):
        """Arrange the run explorer and grouped metric charts."""
        self.frame = QWidget()
        frame = QVBoxLayout(self.frame)
        frame.setContentsMargins(0, 0, 0, 0)
        self.curves_body = QWidget()
        body = QVBoxLayout(self.curves_body)
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(8)
        self.curves_page.layout().addWidget(self.curves_body)
        self.root.insertWidget(0, self.frame, 1)
        split = QSplitter(Qt.Orientation.Horizontal)
        split.setHandleWidth(8)
        split.setChildrenCollapsible(False)
        split.addWidget(self.explorer)
        results = QWidget()
        results.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Expanding)
        results_layout = QVBoxLayout(results)
        results_layout.setContentsMargins(0, 0, 0, 0)
        results_layout.setSpacing(6)
        results_layout.addWidget(self.run_title)
        results_layout.addWidget(self.tabs, 1)
        split.addWidget(results)
        split.setStretchFactor(0, 0)
        split.setStretchFactor(1, 1)
        split.setSizes([260, 900])
        frame.addWidget(split, 1)
        body.addWidget(self.legend)
        body.addWidget(self.grid, 1)

    # ── Data flow ────────────────────────────────────────────────────────────

    def refresh(self):
        """Re-list runs and drop cached data, so new and still-training runs are re-read."""
        if self.diagnostics_view is not None:
            self.diagnostics_view.reset()
        self.loader.clear()
        self.status.setText("Listing runs…")
        self.loader.list_runs()
        # The tree keeps its ticks when the run list is unchanged, so nothing else re-reads what is
        # ticked: without this the next redraw (e.g. changing Versions) would find no data at all.
        for source in self.sources:
            if source.agent and source.run_key not in self.unfinished:
                self.loader.load_table(source)
            self.loader.load_manifest(source.group, source.experiment_id)

    def _poll_generated_results(self):
        if not self.isVisible():
            return
        self._poll_count += 1
        refresh_runs = getattr(self.loader.backend, "refresh_run_listing", None)
        full_interval = 30 if self._result_watch is not None and not self._result_watch.degraded else 4
        if not callable(refresh_runs) or self._poll_count % full_interval == 0:
            self.loader.list_runs()
        elif (selected := self.unfinished.intersection(self.run_keys())):
            refresh_runs([tuple(key.split("/", 1)) for key in selected], self.receive_run_listing)
        for key in self.run_keys():
            if key in self.unfinished:
                self.loader.manifests.pop(key, None)
                self.loader.load_manifest(*key.split("/", 1))

    def _rename_results(self, kind, group, experiment):
        old_name = group if kind == "group" else PurePosixPath(experiment).name
        new_name, accepted = QInputDialog.getText(self, f"Rename {kind}", "New name:", text=old_name)
        if not accepted or new_name == old_name:
            return
        selected = self.run_keys()

        def finished(data, error):
            if error:
                QMessageBox.warning(self, "Rename failed", str(error))
                return
            renamed = data["runs"]
            target = next((renamed[key] for key in selected if key in renamed), None)
            if target:
                self._pending_open_run = tuple(target.split("/", 1))
            self.sources = []
            self.refresh()

        self.loader.backend.rename_results(kind, group, experiment, new_name, finished)

    def _archive_run(self, group, experiment):
        path, _ = QFileDialog.getSaveFileName(self, "Archive run", f"{group}-{experiment}.zip", "ZIP archives (*.zip)")
        if not path:
            return
        if not path.lower().endswith(".zip"):
            path += ".zip"
        self.status.setText(f"Archiving {group}/{format_run_path(experiment)}…")
        self.loader.backend.archive_run(group, experiment, path,
                                        lambda _, error: self._run_action_done("Archive", error, path))

    def _delete_selection(self, targets):
        if not targets:
            return
        names = [f"{group}/{format_run_path(run)}" if run else f"{group} (all runs)" for group, run in targets]
        live = any((f"{group}/{run}" in self.unfinished if run else
                    any(key.startswith(f"{group}/") for key in self.unfinished))
                   for group, run in targets)
        warning = "\nSome selected runs may still be training." if live else ""
        answer = QMessageBox.question(
            self, "Delete selected folders",
            "Move these results and their files across results folders to the system Trash?\n\n"
            + "\n".join(names) + warning,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        self.status.setText("Deleting selected results…")
        pending = len(targets)
        errors = []

        def done(_, error):
            nonlocal pending
            if error:
                errors.append(str(error))
            pending -= 1
            if pending == 0:
                self._run_action_done("Delete", "\n".join(errors) or None)

        for group, run in targets:
            if run is None:
                self.loader.backend.delete_group(group, done)
            else:
                self.loader.backend.delete_run(group, run, done)

    def _delete_run(self, group, experiment):
        live = f"{group}/{experiment}" in self.unfinished
        warning = " This run may still be training." if live else ""
        answer = QMessageBox.question(
            self, "Delete run",
            f"Move {group}/{format_run_path(experiment)} and its files across results folders to the system Trash?{warning}",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        self.status.setText(f"Deleting {group}/{format_run_path(experiment)}…")
        self.loader.backend.delete_run(group, experiment,
                                       lambda _, error: self._run_action_done("Delete", error))

    def _archive_group(self, group):
        path, _ = QFileDialog.getSaveFileName(self, "Archive group", f"{group}.zip", "ZIP archives (*.zip)")
        if not path:
            return
        if not path.lower().endswith(".zip"):
            path += ".zip"
        self.status.setText(f"Archiving group {group}…")
        self.loader.backend.archive_group(group, path,
                                          lambda _, error: self._run_action_done("Archive", error, path))

    def _delete_group(self, group):
        live = any(key.startswith(f"{group}/") for key in self.unfinished)
        warning = " Some runs in this group may still be training." if live else ""
        answer = QMessageBox.question(
            self, "Delete group",
            f"Move group {group} and all its runs and files across results folders to the system Trash?{warning}",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        self.status.setText(f"Deleting group {group}…")
        self.loader.backend.delete_group(group, lambda _, error: self._run_action_done("Delete", error))

    def _run_action_done(self, action, error, path=None):
        if error:
            QMessageBox.warning(self, f"{action} failed", str(error))
            self.refresh()
        elif action == "Delete":
            self.loader.clear()
            self.loader.list_runs()
        else:
            self.status.setText(f"Archived to {path}")

    def set_offline(self):
        self.status.setText(
            "Training pipeline unavailable: results can't be read. Run ThetaIDE from the project venv "
            '(pip install -e ".[gui]" then python -m frontend).'
        )

    def open_run(self, group, experiment, failure=False, job_id=None):
        """Open a run's Monitors or failure logs once its catalog listing arrives."""
        self._pending_open_run = (group, experiment)
        self._pending_log = (f"{group}/{experiment}", job_id) if failure else None
        self._open_target_tab(self._pages["Files"] if failure else self.curves_page)
        self.loader.list_runs()

    def open_artifact(self, run_key, path):
        """Open a specific manifest entry, including runs whose listing is still loading."""
        group, experiment = run_key.split("/", 1)
        self._pending_open_run = None
        self._pending_log = None
        self._pending_artifact = (run_key, path)
        self._open_target_tab(self._pages["Files"])
        self.explorer.select_run(group, experiment)
        if run_key in self.loader.manifests:
            self._finish_artifact_link(run_key)
        else:
            self.loader.load_manifest(group, experiment)

    def _finish_artifact_link(self, run_key):
        if not self._pending_artifact or self._pending_artifact[0] != run_key:
            return
        _, path = self._pending_artifact
        self._pending_artifact = None
        self._linked_run = run_key
        self.update_artifacts()
        if not self.browser("Files").select(run_key, path):
            self.artifact_link_failed.emit("The linked artifact is unavailable in this run.")

    def _fail_artifact_link(self, run_key, error):
        if self._pending_artifact and self._pending_artifact[0] == run_key:
            self._pending_artifact = None
            self.artifact_link_failed.emit(f"Could not open the linked artifact: {error}")

    def receive_run_listing(self, data, error):
        if error:
            self.loader.failed.emit(error)
        else:
            self._runs_listed(data["runs"])

    def _watch_changed(self, targets, branches):
        self._watch_targets.update(targets)
        self._watch_branches.update(branches)
        self._refresh_watched_runs()

    def _refresh_watched_runs(self):
        if self._watch_refreshing or not (self._watch_targets or self._watch_branches):
            return
        self._watch_refreshing = True
        targets, self._watch_targets = self._watch_targets, set()
        branches, self._watch_branches = self._watch_branches, set()

        def received(data, error):
            self._watch_refreshing = False
            if error:
                self.loader.failed.emit(error)
            else:
                self._runs_listed(data["runs"], invalidated={"/".join(key) for key in targets})
                self.external_listing.emit(data, None)
            self._refresh_watched_runs()

        self.loader.backend.refresh_run_listing(targets, received, branches=branches)

    def _configure_watches(self):
        if self._result_watch is None:
            return
        known = [tuple(key.split("/", 1)) for key in self._run_revisions]
        cached = [source.run_key for source in reversed(self.loader.tables)]
        detail = [tuple(key.split("/", 1)) for key in [*self.run_keys(), *cached] if key not in self.unfinished]
        self._result_watch.configure(known, detail)

    def _runs_listed(self, entries, *, invalidated=()):
        listing = tuple(
            sorted(
                (e["group"], e["experiment_id"], tuple(a.get("name") for a in e.get("agents") or []),
                 bool(e.get("has_run_logs")), bool(e.get("incomplete_results")),
                 tuple((name, tuple(versions)) for name, versions in sorted(e.get("completed_versions", {}).items())))
                + (bool(e.get("finished")),)
                for e in entries
            )
        )
        revisions = {f"{entry['group']}/{entry['experiment_id']}": (
            entry.get("finished"), entry.get("completed_versions"), entry.get("incomplete_results"),
            (entry.get("remote") or {}).get("last_sync"),
            entry.get("result_revision") if entry.get("finished") else None,
        ) for entry in entries}
        changed = {key for key, revision in self._run_revisions.items() if revisions.get(key) != revision}
        changed.update(invalidated)
        self._run_revisions = revisions
        self.unfinished = {f"{e['group']}/{e['experiment_id']}" for e in entries if not e.get("finished")}
        for key in changed:
            self.loader.invalidate_run(key)
        for source in self.sources:
            if source.run_key in changed and source.run_key in revisions:
                if source.agent and source.run_key not in self.unfinished:
                    self.loader.load_table(source)
                self.loader.load_manifest(source.group, source.experiment_id)
        self.remotes = {f"{e['group']}/{e['experiment_id']}": e["remote"] for e in entries if e.get("remote")}
        self._update_site_sync()
        rebuild_tree = listing != self._listing
        self._listing = listing
        self.explorer.set_runs(entries, self.loader.manifests, rebuild_tree=rebuild_tree)
        if self._pending_open_run and self.explorer.select_run(*self._pending_open_run):
            self._pending_open_run = None
        self.run_count = sum(1 for e in entries if e.get("agents"))
        self._configure_watches()

    def _selection_changed(self, sources):
        self.sources = sources
        if self._linked_run and sources and self._linked_run not in self.run_keys():
            self._linked_run = None
        self._configure_watches()
        self._update_title()
        self._update_site_sync()
        for source in sources:
            if source.agent and source.run_key not in self.unfinished:
                self.loader.load_table(source)
            self.loader.load_manifest(source.group, source.experiment_id)
        if workflow := self.explorer.workflow_run():
            self.loader.load_manifest(*workflow)  # the run's combined results, such as its plot nodes' figures
        self.redraw()
        self.update_artifacts()

    def _update_title(self):
        keys = self.run_keys()
        if not keys:
            self.run_title.hide()
            return
        tree = self.explorer.tree
        self.run_title.set_tree_path(tree, tree.currentItem(), self.explorer.open_breadcrumb_item,
                                     openable=self.explorer.breadcrumb_openable)
        from .explorer import _results_label
        self.run_title.setToolTip("\n".join(f"{_results_label()}/logs/{key}" for key in keys))
        self.run_title.show()

    def _update_site_sync(self):
        """Offer the tree's sync button for one selected run that ran on a site other than local."""
        keys = self.run_keys()
        self.site_sync.set_remote(self.remotes.get(keys[0]) if len(keys) == 1 else None)

    def run_keys(self) -> list[str]:
        """Selected runs, each once (several agents or versions can share a run)."""
        return list(dict.fromkeys(source.run_key for source in self.sources))

    # ── Artifacts ────────────────────────────────────────────────────────────

    def browser(self, name: str) -> ArtifactBrowser:
        """The artifact browser of one tab, built on first use."""
        if name not in self.browsers:
            kinds, empty = ARTIFACT_TABS[name]
            browser = self.browsers[name] = ArtifactBrowser(self.loader, kinds, empty, settings_manager=self.settings)
            if name == "Config":
                browser.file_pane.hide()
                browser.tree.hide()
                browser.title.hide()
                browser.detail.hide()
                browser.save_button.hide()
            layout = self._pages[name].layout()
            layout.addWidget(browser)
            self.update_artifacts()
        return self.browsers[name]

    def refresh_icons(self):
        self.explorer.refresh_icons()
        self.legend.refresh_colors()
        for browser in self.browsers.values():
            refresh_tool_icons(browser)

    def _artifact_deleted(self):
        self.refresh()
        self.redraw()
        self.update_artifacts()

    def _open_target_tab(self, page):
        self._keep_tab_on_show = not self.isVisible()
        self.tabs.setCurrentWidget(page)

    def _tab_opened(self, index):
        name = self.tabs.tabText(index)
        if self.tabs.widget(index) is self.curves_page:
            QTimer.singleShot(0, self._show_prepared_curves)
        if name == "Diagnostics" and self.diagnostics_view is None:
            from .diagnostics import SavedDiagnostics
            self.diagnostics_view = SavedDiagnostics(self.loader)
            self.diagnostics_page.layout().addWidget(self.diagnostics_view)
        if self.diagnostics_view is not None:
            self.diagnostics_view.set_sources(self.sources, self.diagnostic_manifests(), active=name == "Diagnostics")
        if name == "Sweeps":
            if self.sweeps_view is None:
                from .sweeps import SweepResultsView
                self.sweeps_view = SweepResultsView(self.loader, self._open_sweep_metrics)
                self.sweeps_page.layout().addWidget(self.sweeps_view)
            self.sweeps_view.set_manifests(self.manifests())
        if name in ARTIFACT_TABS:
            self.browser(name)

    def manifests(self):
        """Loaded manifests of the ticked runs, and of a selected workflow run's own top-level files."""
        manifests = [self.loader.manifests[k] for k in self.run_keys() if k in self.loader.manifests]
        workflow = self.explorer.workflow_run()
        run = workflow and self.loader.manifests.get("/".join(workflow))
        if run is not None:
            from .data import Manifest
            manifests.append(Manifest(run.group, run.experiment_id, {}, [a for a in run.artifacts if not a.get("agent")]))
        return manifests

    def diagnostic_manifests(self):
        """Loaded manifests of the ticked, finished runs that saved rich monitor snapshots."""
        return [m for m in self.manifests() if m.run_key not in self.unfinished
                and any(a.get("kind") == "monitor_snapshot" or "/monitors/" in a.get("path", "")
                        for a in m.artifacts)]

    def update_artifacts(self):
        manifests = self.manifests()
        diagnostic_runs = self.diagnostic_manifests()
        self.tabs.setTabVisible(self.tabs.indexOf(self.diagnostics_page), bool(diagnostic_runs))
        has_sweeps = any(a.get("path", "").endswith("/tuning_summary.json") for m in manifests for a in m.artifacts)
        self.tabs.setTabVisible(self.tabs.indexOf(self.sweeps_page), has_sweeps)
        if self.diagnostics_view is not None:
            self.diagnostics_view.set_sources(self.sources, diagnostic_runs,
                active=self.tabs.currentWidget() is self.diagnostics_page)
        if self.sweeps_view is not None:
            self.sweeps_view.set_manifests(manifests)
        for name, browser in self.browsers.items():
            if name == "Config":
                from .data import Manifest
                configs = []
                for m in manifests:
                    prefix = f"logs/{m.run_key}/experiment"
                    recipes = [a for a in m.artifacts if a["path"] == f"{prefix}.yaml" or
                               (a["path"].startswith(f"{prefix}_") and a["path"].endswith(".yaml"))]
                    # Older runs only have the resolved config saved by training.
                    files = recipes or [a for a in m.artifacts if a["path"] == run_config_path(m.run_key)]
                    configs.append(Manifest(m.group, m.experiment_id, m.agents, files))
                browser.set_manifests(configs)
                if browser.current is None and (files := browser.artifacts()):
                    browser.select(files[0][0], files[0][1]["path"])
            else:
                linked = self.loader.manifests.get(self._linked_run)
                shown = manifests
                if linked is not None:
                    shown = [m for m in manifests if m.run_key != linked.run_key] + [linked]
                browser.set_manifests(shown)
                if name == "Files" and self._pending_log:
                    key, job_id = self._pending_log
                    def log_priority(artifact):
                        path = artifact['path']
                        name = PurePosixPath(path).name
                        if name == 'pipeline.err': priority = 0
                        elif job_id and name == f'{job_id}.stderr.log': priority = 1
                        elif name == 'scheduler.err.preview.log' or path.endswith('.err'): priority = 2
                        elif name == 'pipeline.log': priority = 3
                        elif job_id and name == f'{job_id}.stdout.log': priority = 4
                        elif name == 'scheduler.out.preview.log': priority = 5
                        else: return None
                        return (not bool(artifact.get('size')), priority, path)
                    candidates = [a for run, a in browser.artifacts()
                                  if run == key and log_priority(a) is not None]
                    candidates.sort(key=log_priority)
                    if candidates and browser.select(key, candidates[0]["path"]):
                        self._pending_log = None

    def _open_sweep_metrics(self, run_key, path):
        from pathlib import PurePosixPath
        parts = PurePosixPath(path.removeprefix(f"logs/{run_key}/")).parts
        manifest = self.loader.manifests.get(run_key)
        if manifest and len(parts) >= 3:
            agent, version = parts[0], "/".join(parts[1:-1])
            details = manifest.version_details.get(agent, {})
            if any(info.get("trial_version") == version for info in details.values()):
                if self.explorer.select_version(run_key, agent, version):
                    self.tabs.setCurrentWidget(self.curves_page)
                    return
        browser = self.browser("Files")
        if browser.select(run_key, path):
            self.tabs.setCurrentWidget(self._pages["Files"])
        else:
            self.status.setText("The selected trial's metrics file is not available in this run.")

    # ── Point inspector ──────────────────────────────────────────────────────

    def _point_hovered(self, x):
        if self.axis:
            tables = [(source, table) for source, table in self.loaded_tables() if self.legend.includes(source)]
            self.inspector.show_point(self.axis, x, tables, None)

    # ── Drawing ──────────────────────────────────────────────────────────────

    def loaded_tables(self):
        return [(s, self.loader.tables[s]) for s in self.sources if s in self.loader.tables and s.run_key not in self.unfinished]

    def all_metrics(self) -> list[str]:
        """Every metric any ticked run logged."""
        seen: dict[str, None] = {}
        for _, table in self.loaded_tables():
            for metric in table.metrics():
                seen.setdefault(metric)
        return list(seen)

    def redraw(self):
        tables = self.loaded_tables()
        axis = next((axis for axis in AXIS_COLUMNS if any(axis in t.columns for _, t in tables)), None)
        known_tables = dict(tables)
        colors = {
            source: PALETTE[index % len(PALETTE)] for index, source in enumerate(self.sources)
            if source.agent and source.run_key not in self.unfinished
            and (source not in known_tables or known_tables[source].metrics())
        }
        self.legend.set_runs(frozenset(self.run_keys()), colors, _saved_legend_labels)
        self.legend.setVisible(bool(colors))
        visible = [(source, table, colors[source]) for source, table in tables
                   if source in colors and self.legend.includes(source)]
        key = self.loader._generation, tuple(self.sources), tuple((s, id(t)) for s, t in tables), frozenset(
            s.run_key for s in self.sources if s.run_key in self.unfinished), tuple(source for source, _, _ in visible)
        if key == self._draw_key:
            return
        self._draw_key = key
        self._draw_generation += 1
        self._pending_draw = None
        generation = self._draw_generation
        metrics = self.all_metrics()
        if not self.sources:
            empty = "Tick one or more runs on the left to plot every metric they logged."
        elif all(s.run_key in self.unfinished for s in self.sources):
            empty = "In progress — see Monitor for live monitoring. Generated files are available in Files."
        elif not tables:
            empty = "Loading metrics…"
        else:
            empty = "The ticked runs have no numeric metrics."
        def prepare():
            if axis:
                for _, table, _ in visible:
                    table.axis_index(axis)
            return {
                metric: [(source.label, points, color)
                         for source, table, color in visible
                         if (points := table.drawn_series(metric, axis))]
                for metric in metrics
            }

        worker = getattr(self.loader.backend, "prepare_view", None)

        def ready(curves, error):
            if error:
                self._draw_key = None
                self.status.setText(f"Could not prepare charts: {error}")
                return
            if callable(worker):
                self._pending_draw = axis, metrics, empty, curves
                self._show_prepared_curves()
            else:
                self.axis = axis
                self._draw_curves(metrics, empty, curves)

        if tables and callable(worker):
            self.axis = None  # the inspector resumes once this revision's index is ready
            worker(prepare, ready, current=lambda: generation == self._draw_generation)
        else:
            ready(prepare(), None)

    def showEvent(self, event):
        super().showEvent(event)
        if not self._keep_tab_on_show:
            self._select_first_tab()
        self._keep_tab_on_show = False
        if self._pending_draw is not None:
            QTimer.singleShot(0, self._show_prepared_curves)

    def _show_prepared_curves(self):
        if self._pending_draw is None or not self.isVisible() or self.tabs.currentWidget() is not self.curves_page:
            return
        self.axis, metrics, empty, curves = self._pending_draw
        self._pending_draw = None
        self._draw_curves(metrics, empty, curves)

    def _draw_curves(self, metrics, empty, curves):
        self.grid.show_metrics(metrics, empty)
        self.curves = curves
        for metric, chart in self.grid.charts().items():
            chart.set_metric(metric, chart_title(metric))
            chart.set_series(self.curves.get(metric, []))
        for metric, card in self.grid.cards.items():
            card.set_value(*self.latest(metric))
        if self.summary.isVisible() or not callable(getattr(self.loader.backend, "prepare_view", None)):
            self.update_summary()

    def latest(self, metric: str) -> tuple[str, str | None]:
        """(value, color) of the last drawn point of the first series."""
        series = self.curves.get(metric, [])
        if not series or not series[0][1]:
            return "", None
        _name, points, color = series[0]
        return format_value(metric, points[-1][metric]), color

    # ── Summary ──────────────────────────────────────────────────────────────

    def summary_entries(self) -> list[tuple[str, str, list]]:
        """(source label, metric, raw points) as plotted."""
        tables = dict(self.loaded_tables())
        chosen = self.summary.selected_metric()
        return [(s.label, metric, points) for s in self.sources if s in tables
                for metric in ([chosen] if chosen else self.all_metrics())
                if (points := tables[s].series(metric, self.axis))]

    def update_summary(self):
        self.summary.set_metrics(self.all_metrics())
        entries = self.summary_entries()
        rows = summary_rows(entries, self.summary.threshold_value())
        chosen = self.summary.selected_metric()
        absent = sorted(set([chosen] if chosen else self.all_metrics()) - {metric for _, metric, _ in entries})
        # e.g. a value logged once on a row without a step count: say so rather than drop it silently
        note = f"no points on this x-axis for {', '.join(absent)} (see Files)" if absent and self.sources else ""
        self.summary.show_rows(rows, self.axis, note)
