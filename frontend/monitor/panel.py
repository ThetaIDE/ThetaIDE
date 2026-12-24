"""Training monitor panel: live training curves for the selected run.

The panel owns its widgets and drawing. Run state (the run list, the selected and active runs,
the queue) stays on the host window, which the rest of the app also reads.
"""
from __future__ import annotations

from time import monotonic
from typing import TYPE_CHECKING

from PyQt6.QtCore import QEvent, QTimer
from PyQt6.QtWidgets import (
    QFrame,
    QApplication,
    QComboBox,
    QPlainTextEdit,
    QHBoxLayout,
    QLabel,
    QMenu,
    QPushButton,
    QSizePolicy,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from src.app.pipeline.result_paths import SAVED_RUN_NAME, format_run_path, result_experiment_id, saved_run_label

from ..averages import method_of
from ..breadcrumbs import BreadcrumbButton, BreadcrumbChoice, BreadcrumbTitle, populate_choice_menu
from ..charts.chart import Allowance
from ..live_run import LiveRun, format_ago
from ..method_labels import live_legend_labels, parent_trial_label
from ..model import LIVE_STATUSES, METRIC_COLUMNS, remote_run_is_active
from ..queue_panel import QueuePanel
from ..widgets import ElidedLabel, label
from .overview import RunsOverview, summarize
from .legend import MethodLegend
from .live_view import ChartsView, StatusStrip, SystemView, latest_problem
from .selection import Focus, MonitorView, by_method, monitor_view

if TYPE_CHECKING:
    from ..app import Window

SECTION_COLUMNS = {"losses": 4}  # losses are small multiples, four to a row; other sections have two
LIVE_REFRESH_MS = 400  # the live views redraw at most this often while records stream in
PINS_OFFERED = 12  # finished runs listed at once to compare with; the older ones are a menu further
DRAWING_SHARE = 4  # and wait this many times as long as the last redraw took, leaving the window time for the rest


def run_setup_label(run, config):
    """The "environment / methods" half of a run's caption.

    Derived from the run itself. Simulated runs have no environment or method.
    """
    if run.get("simulated"):
        return "Simulated run"
    env = (config or {}).get("env") or "?"
    methods = (run.get("backend") or {}).get("agents") or ["?"]
    return f"{env}  /  {' + '.join(methods).upper()}"


def run_display_name(run) -> str:
    backend = run.get("backend") or {}
    name = (run.get("display_name") or backend.get("experiment_id")
            or (run.get("config") or {}).get("name") or run.get("id", "Experiment"))
    group = backend.get("group")
    if group:
        name = name.removeprefix(group + "/")
        name = name.removeprefix(group + "_")
    return name


def short_run_name(name: str) -> str:
    """Format compact stamps and abbreviate longer legacy stamps for the title."""
    formatted = format_run_path(name)
    if formatted != name:
        return formatted
    head, _, stamp = name.rpartition("/")
    if not head or not SAVED_RUN_NAME.fullmatch(stamp):
        return name
    return f"{head}/{stamp[:3]}…"


class MonitorPanel(QWidget):
    """The Training monitor tab."""

    # Widgets the host window also exposes under the same names (existing code and tests use them).
    EXPOSED = (
        "run_title", "run_caption",
    )

    def __init__(self, host: Window):
        super().__init__()
        self.host = host
        self._closed = False
        self.focus = Focus()  # what the user picked
        self.view = MonitorView()  # what is shown for it
        self._refreshed_at = float("-inf")
        self._drawing_before = 0.0  # Allowance.spent at the last refresh
        self._drawn_run: str | None = None
        self._waiting = False  # nothing has been read of the run to show yet
        self._kept: str | None = None  # the run whose curves were last on screen
        self._listed: dict = {}  # name -> run, of everything the legend lists: processes, and averages of seeds
        self._demo = (None, LiveRun())  # (id, curves) of the simulated run being shown
        self._yaml_shown = None
        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setContentsMargins(16, 0, 0, 0)
        layout.setSpacing(12)

        self.content = content
        # Run title above a separate row for status information and view controls.
        self.status_strip = StatusStrip()
        from ..site_sync import MonitorSiteSyncControl
        self.site_sync = MonitorSiteSyncControl(self, runs_provider=lambda: getattr(host, 'runs', []),
                                                run_provider=self._current_run)
        self.site_sync.synced.connect(lambda _: host.site_synced())
        self.run_title = BreadcrumbTitle("Your next experiment")
        self.run_caption = ElidedLabel("Configure an experiment, then launch training.")
        self.run_caption.setObjectName("muted")
        self.run_caption.setProperty("typographyRole", "subtitle")
        title_block = QWidget()
        title_layout = QVBoxLayout(title_block)
        title_layout.setContentsMargins(0, 0, 0, 0)
        title_layout.setSpacing(2)
        title_row = QHBoxLayout()
        title_row.setContentsMargins(0, 0, 0, 0)
        title_row.setSpacing(6)
        title_row.addWidget(self.run_title)
        self.run_title.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Preferred)
        for level in ("method", "trial", "seed"):
            crumb = BreadcrumbTitle(leading_separator=True)
            crumb.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Preferred)
            button = BreadcrumbButton()
            crumb.set_path([""], buttons={0: button})
            # Method and trial menus are updated with the live metrics snapshot.
            button.setMenu(QMenu(button))
            setattr(self, f"{level}_title", crumb)
            setattr(self, f"{level}_button", button)
            crumb.hide()
            button.hide()
            title_row.addWidget(crumb)
        title_row.addStretch()
        title_layout.addLayout(title_row)
        title_layout.addWidget(self.run_caption)
        layout.addWidget(title_block)
        self.status_strip.badge.hide()
        self.run_caption.hide()
        view_buttons = QWidget()
        view_row = QHBoxLayout(view_buttons)
        view_row.setContentsMargins(8, 0, 0, 0)
        view_row.setSpacing(4)
        self.site_sync.button.setObjectName("monitorViewButton")
        self.site_sync.layout().setSpacing(4)
        view_row.addWidget(self.site_sync)
        self.yaml_button = QPushButton("Config")
        self.yaml_button.setObjectName("monitorViewButton")
        self.yaml_button.setCheckable(True)
        self.yaml_button.setToolTip("Show the monitored process's resolved configuration and runtime policy")
        self.yaml_button.clicked.connect(self.show_run_yaml)
        view_row.addWidget(self.yaml_button)
        self.runs_button = QPushButton("All runs")
        self.runs_button.setObjectName("monitorViewButton")
        self.runs_button.setProperty("steady", True)
        self.runs_button.setCheckable(True)
        self.runs_button.setToolTip("Show everything running, one row for each run. Click a row to open it.")
        self.runs_button.toggled.connect(self._show_everything)
        self.runs_button.hide()
        self.average_button = QPushButton("Average seeds")
        self.average_button.setObjectName("monitorViewButton")
        self.average_button.setProperty("steady", True)  # as wide on as off
        self.average_button.setCheckable(True)
        self.average_button.setChecked(True)
        self.average_button.setToolTip("One curve for each method: the mean of its seeds, with a band of ±1 standard "
                                       "deviation, as far as half of them got. Off: one curve for every run.")
        self.average_button.toggled.connect(lambda _: self.refresh_live())
        self.average_button.hide()
        view_row.insertWidget(0, self.average_button)
        self._pinned: dict[str, str] = {}  # group -> the finished run its active ones are compared with
        self.pin_button = QPushButton("Compare")
        self.pin_button.setObjectName("monitorViewButton")
        self.pin_button.setMenu(QMenu(self.pin_button))
        self.pin_button.menu().aboutToShow.connect(
            lambda: populate_choice_menu(self.pin_button.menu(), self._pin_choices))
        view_row.insertWidget(1, self.pin_button)
        view_row.insertWidget(0, self.runs_button)
        self._seen_site_tickets = set()
        self.queue_button = QPushButton("Queue")
        self.queue_button.setObjectName("monitorViewButton")
        self.queue_button.setCheckable(True)
        self.queue_button.clicked.connect(self._toggle_queue_overlay)
        view_row.addWidget(self.queue_button)
        self.status_strip.add_trailing(view_buttons)
        layout.addWidget(self.status_strip)

        self.queue_overlay = QFrame(content)
        self.queue_overlay.setObjectName("card")
        self.queue_overlay.setFrameShape(QFrame.Shape.StyledPanel)
        self.queue_layout = QVBoxLayout(self.queue_overlay)
        self.queue_layout.setContentsMargins(0, 0, 0, 0)
        self.queue_preview = QueuePanel(self._open_queue_job, split_methods=True,
                                        lives_for_job=self._queue_lives_for_job,
                                        phases_for_job=self._queue_phases_for_job,
                                        on_cancel=self._cancel_queue_job)
        self.queue_preview.structure_changed.connect(self._place_queue_overlay)
        self.queue_layout.addWidget(self.queue_preview)
        self.queue_overlay.hide()
        if hasattr(host, "jobs"):
            host.jobs.queue_changed.connect(self._queue_changed)
        self.yaml_overlay = QFrame(content)
        self.yaml_overlay.setObjectName("card")
        yaml_layout = QVBoxLayout(self.yaml_overlay)
        yaml_layout.setContentsMargins(14, 12, 14, 12)
        self.yaml_source = QComboBox()
        self.yaml_source.setToolTip("The training process whose configuration is shown")
        self.yaml_source.activated.connect(lambda _: self.focus_agent(self.yaml_source.currentData()))
        yaml_layout.addWidget(self.yaml_source)
        self.yaml_viewer = QPlainTextEdit()
        self.yaml_viewer.setReadOnly(True)
        yaml_layout.addWidget(self.yaml_viewer)
        self.yaml_overlay.hide()
        QApplication.instance().installEventFilter(self)

        # One grouped chart for each logged metric.
        self.charts_view = ChartsView(
                                      group_columns=SECTION_COLUMNS, show_caption=False)
        self.system_view = SystemView()
        from .visual_view import VisualsView
        self.visuals_view = VisualsView()
        from .workspace import MonitorWorkspace, embed_grid
        embed_grid(self.charts_view)
        embed_grid(self.system_view)
        self.overview_page = MonitorWorkspace(self.charts_view)
        self.charts_view.use_scroll_viewport(self.overview_page)
        self.visuals_view.setMinimumHeight(460)
        self.diagnostics_section = self.overview_page.add_section("Diagnostics", self.visuals_view)
        self.system_section = self.overview_page.add_section("System", self.system_view)
        self.overview_scroll = self.overview_page
        self.sweep_view = None
        self.views = QStackedWidget()
        self.views.addWidget(self.overview_page)
        self.runs_overview = RunsOverview()
        self.runs_overview.opened.connect(self._open_from_overview)
        self.views.addWidget(self.runs_overview)
        self.method_legend = MethodLegend()
        self.method_legend.visibility_changed.connect(self._draw_curves)
        self.method_legend.hide()
        layout.addWidget(self.method_legend)
        layout.addWidget(self.views, 1)
        from .tuning import TuningMonitorSlot
        self._tuning_monitors = TuningMonitorSlot(self)
        self.tuning_notice = QLabel()
        self.tuning_notice.setWordWrap(True)
        self.tuning_notice.setObjectName('muted')
        self.tuning_notice.hide()
        layout.addWidget(self.tuning_notice)

        # Bottom row: the newest warning (with the log), or what the run is waiting for; plugin buttons.
        bottom = QHBoxLayout()
        self.problem_bar = QFrame()
        self.problem_bar.setObjectName("monitorProblemBar")
        problem_row = QHBoxLayout(self.problem_bar)
        problem_row.setContentsMargins(10, 4, 4, 4)
        self.problem_text = label("", "muted")
        self.problem_text.setWordWrap(True)
        problem_row.addWidget(self.problem_text, 1)
        self.open_log = QPushButton("Open log")
        self.open_log.setToolTip("Show the pipeline's output")
        self.open_log.clicked.connect(self._open_run_logs)
        problem_row.addWidget(self.open_log)
        self.problem_bar.hide()
        bottom.addWidget(self.problem_bar, 1)
        if hasattr(host, "extension_slots") and host.extension_slots is not None:
            from ..plugins.slots import ExtensionSlotWidget
            slot = host.extension_slots.get_slot("monitor.footer")
            if slot:
                self.footer_slot_widget = ExtensionSlotWidget(slot)
                bottom.addWidget(self.footer_slot_widget)
        layout.addLayout(bottom)
        self.status_note: str | None = None  # what the run is waiting for, when that is worth saying

        # Records can arrive many times a second: redraw the live views at most a few times a second,
        # and tick the status strip ("updated 3 s ago") once a second.
        self._refresh_timer = QTimer(self)
        self._refresh_timer.setSingleShot(True)
        self._refresh_timer.timeout.connect(self._refresh_if_visible)
        self._clock = QTimer(self)
        self._clock.setInterval(1000)
        self._clock.timeout.connect(self._tick_status)
        self._clock.start()
        root = QVBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 14)
        root.addWidget(content)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._place_queue_overlay()
        self._place_yaml_overlay()

    def _place_yaml_overlay(self):
        if not hasattr(self, "yaml_overlay"):
            return
        width = min(560, max(1, self.content.width() - 20))
        anchor = self.yaml_button.mapTo(self.content, self.yaml_button.rect().bottomLeft())
        top = anchor.y() + 8
        self.yaml_overlay.setGeometry(max(0, self.content.width() - width), top, width,
                                      max(1, self.content.height() - top - 10))

    def _place_queue_overlay(self):
        if not hasattr(self, "queue_overlay"):
            return
        width = max(1, min(self.content.width() - 20, self.content.width() * 2 // 3))
        anchor = self.queue_button.mapTo(self.content, self.queue_button.rect().bottomLeft())
        top = anchor.y() + 8
        available_height = max(1, self.content.height() - top - 10)
        height = min(available_height, self.queue_preview.content_height(width))
        self.queue_overlay.setGeometry(max(0, self.content.width() - width), top, width, height)

    def _toggle_queue_overlay(self, checked):
        if checked:
            self._refresh_queue_overlay()
            self._place_queue_overlay()
            self.queue_overlay.show()
            self.queue_overlay.raise_()
        else:
            self.queue_overlay.hide()

    def eventFilter(self, watched, event):
        # Native clicks reach the QWindow before Qt dispatches them to a widget.
        # Dismissing at that stage hides the card before it can receive the click.
        if event.type() == QEvent.Type.MouseButtonPress and isinstance(watched, QWidget):
            widget = watched
            ancestor = widget
            while ancestor is not None and ancestor not in (self.queue_button, self.yaml_button):
                ancestor = ancestor.parentWidget()
            if ancestor is not None and (self.queue_overlay.isVisible() or self.yaml_overlay.isVisible()):
                self.queue_button.setChecked(False)
                self.yaml_button.setChecked(False)
                self.queue_overlay.hide()
                self.yaml_overlay.hide()
                return True
            for overlay, button in ((self.queue_overlay, self.queue_button), (self.yaml_overlay, self.yaml_button)):
                if not overlay.isVisible():
                    continue
                target = widget
                while target is not None and target not in (overlay, button):
                    target = target.parentWidget()
                if target is None:
                    button.setChecked(False)
                    overlay.hide()
        return super().eventFilter(watched, event)

    def _refresh_queue_overlay(self):
        data = self.host.jobs.queue_state()
        jobs = []
        for job in [*data.get("active", []), *[dict(item, queue_root=True) for item in data.get("queued", [])]]:
            job = dict(job)
            run = self.host.run_for_job(job.get("job_id"))
            if not (job.get("sweep_parent") or job.get("sweep_trial")):
                job["description"] = run.get("description", "") if run else ""
            jobs.append(job)
        unread = self.unread_site_tickets()
        recent = {job['job_id']: job for job in data.get('finished', []) if job.get('request', {}).get('site_ticket')}
        jobs.extend(dict(job) for job in {**recent, **unread}.values())
        for job in jobs:
            if job.get('request', {}).get('site_ticket'):
                job.pop('queue_root', None)
                job['remote'] = job['status'] != 'queued'
        from .remote_queue import queue_jobs
        remote_jobs = queue_jobs(getattr(self.host, 'runs', []))
        changed = self.queue_preview.set_data(dict(data, active=[*jobs, *remote_jobs]))
        for ticket in unread:
            path = self.host.jobs.jobs_dir / 'site-launch' / ticket / 'seen'
            path.touch()
            self._seen_site_tickets.add(ticket)
        self.queue_button.setText("Queue")
        self.queue_preview.empty.setText("No running or queued jobs")
        if changed and self.queue_overlay.isVisible():
            self._place_queue_overlay()

    def _remote_queue_run(self, job_id):
        from .remote_queue import find_run
        return find_run(getattr(self.host, 'runs', []), job_id)

    def _cancel_queue_job(self, job_id, target=''):
        if job_id.startswith('remote:'):
            return
        submit = getattr(self.host, "cancel_queue_job", None)
        if callable(submit):
            submit(job_id, target)
            return
        cancel = getattr(self.host.jobs, 'cancel', None)
        if callable(cancel): cancel(job_id, target)

    def _queue_lives_for_job(self, job_id):
        if job_id.startswith("remote:"):
            from .remote_queue import queue_id
            return self.view.lives if queue_id(self._current_run() or {}) == job_id else {}
        return self.host.job_lives(job_id)

    def _queue_phases_for_job(self, job_id):
        return {name: live.stage for name, live in self._queue_lives_for_job(job_id).items()}

    def unread_site_tickets(self):
        manager = self.host.jobs
        unread = {}
        for ticket, job in getattr(manager, 'jobs', {}).items():
            if (ticket in self._seen_site_tickets or not job.get('request', {}).get('site_ticket')
                    or job['status'] not in ('completed', 'failed')):
                continue
            directory = manager.jobs_dir / 'site-launch' / ticket
            if not directory.is_dir() or (directory / 'seen').exists():  # a cleared record was old, not new
                self._seen_site_tickets.add(ticket)
            else:
                unread[ticket] = job
        return unread

    def _queue_changed(self, _data):
        count = len(self.unread_site_tickets())
        self.queue_button.setText(f"Queue ({count} new)" if count else "Queue")
        if self.queue_overlay.isVisible():
            self._refresh_queue_overlay()

    def _open_queue_job(self, job_id, method):
        job = getattr(self.host.jobs, 'job', lambda _: None)(job_id) or {}
        if job.get('request', {}).get('site_ticket'):
            from PyQt6.QtCore import QUrl
            from PyQt6.QtGui import QDesktopServices
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.host.jobs.jobs_dir / (job_id + '.log'))))
            return
        run = self._remote_queue_run(job_id)
        if run is not None:
            self.host.select_run(run)
            self.focus_agent(method or '')
        else:
            self.host.open_job(job_id, method)
        self.queue_button.setChecked(False)
        self.queue_overlay.hide()

    def show_run_yaml(self, checked=True):
        self.yaml_button.setChecked(checked)
        if not checked:
            self.yaml_overlay.hide()
            return
        self.refresh_live()
        self._refresh_run_yaml()
        self._place_yaml_overlay()
        self.yaml_overlay.show()
        self.yaml_overlay.raise_()

    def _refresh_run_yaml(self):
        """The resolved configuration of the process in focus, or the saved one before any has reported."""
        import yaml

        run, view = self._current_run(), self.view
        candidates = view.lives
        if view.dashboard is not None:
            method, study = view.dashboard.split(":", 1)
            candidates = {name: live for name, live in view.lives.items()
                          if name.startswith(f"{method} · {study} · trial ")}
        source = view.focus.source if view.focus.source in candidates else next(iter(candidates), None)
        if [self.yaml_source.itemData(i) for i in range(self.yaml_source.count())] != list(candidates):
            self.yaml_source.clear()
            for name in candidates:
                self.yaml_source.addItem(name, name)
        self.yaml_source.setCurrentIndex(self.yaml_source.findData(source))
        self.yaml_source.setVisible(len(candidates) > 1)
        if source is not None:
            live = candidates[source]
            state = source, live.start, live.runtime, live.config
            if state == self._yaml_shown:
                return
            self._yaml_shown = state
            identity = (live.start or {}).get("run") or {}
            header = [f"Process: {source}"]
            header += [f"{key.capitalize()}: {identity[key]}" for key in ("host", "pid", "version")
                       if identity.get(key) is not None]
            if live.runtime:
                header += [f"Runtime {key}: {live.runtime[key]}" for key in (
                    "algorithm_class", "policy_class", "model_class", "model_components") if live.runtime.get(key)]
            else:
                header.append("Runtime policy/model has not been reported by this process yet.")
            text = "\n".join("# " + line for item in header for line in item.splitlines()) + "\n\n"
            text += (yaml.safe_dump(live.config, sort_keys=False, allow_unicode=True) if live.config else
                     "Configuration has not been reported by this process yet.")
            self._set_run_yaml(text)
            return
        self._yaml_shown = None
        if view.lives:
            self._set_run_yaml("Configuration is not available yet for the monitored sweep's process.")
            return
        folder = self.host.run_folder(run) if run else None
        path = folder / "config.yaml" if folder else None
        try:
            text = path.read_text(encoding="utf-8") if path else ""
        except OSError:
            text = ""
        self._set_run_yaml(("# Saved experiment configuration; no streaming process configuration is available yet.\n\n" + text)
                           if text else "Configuration is not available yet for the monitored process.")

    def _set_run_yaml(self, text):
        # Clock ticks should not reset selection or scrolling in the open preview.
        if self.yaml_viewer.toPlainText() != text:
            self.yaml_viewer.setPlainText(text)

    # ── Run navigation ───────────────────────────────────────────────────────

    def runs_changed(self):
        """A run started, ended or was renamed: the run menus list the current ones."""
        self._refresh_run_selectors()
        self.live_changed()
        if self.queue_overlay.isVisible():
            self._refresh_queue_overlay()

    @staticmethod
    def _belongs_in_monitor(run):
        return remote_run_is_active(run) if run.get('remote') else run.get('status') in (*LIVE_STATUSES, 'queued')

    def active_runs(self):
        runs = [run for run in getattr(self.host, "runs", []) if self._belongs_in_monitor(run)]
        selected = self.host.selected
        if (selected and self._belongs_in_monitor(selected)
                and not any(run.get("id") == selected.get("id") for run in runs)):
            runs.append(selected)
        return runs

    @staticmethod
    def _group(run):
        return ((run or {}).get("backend") or {}).get("group")

    def _finished_runs(self, group):
        """The finished runs of a group that have results to compare with, the newest first."""
        return [run for run in self.host.runs if group and self._group(run) == group and not run["simulated"]
                and run["id"] != self._kept and run["backend"].get("experiment_id") and not self._belongs_in_monitor(run)]

    def pinned_run(self, run):
        """The finished run whose curves are drawn behind those of `run`, if any."""
        group = self._group(run)
        return next((each for each in self._finished_runs(group) if each["id"] == self._pinned[group]), None) \
            if group in self._pinned else None

    def _pin_choices(self):
        run = self._current_run()
        group, pinned = self._group(run), self.pinned_run(run)
        if pinned is not None:
            yield BreadcrumbChoice("Compare with nothing", lambda: self._pin(group, None))

        def choice(each):
            return BreadcrumbChoice(short_run_name(run_display_name(each)), lambda: self._pin(group, each["id"]),
                                    current=each is pinned)

        runs = self._finished_runs(group)
        yield from map(choice, runs[:PINS_OFFERED])
        if len(runs) > PINS_OFFERED:
            yield BreadcrumbChoice("Older", children=lambda: map(choice, runs[PINS_OFFERED:]))

    def _pin(self, group, run_id):
        self._pinned.pop(group, None)
        if run_id is not None:
            self._pinned[group] = run_id
        self.refresh_live()

    def _current_run(self):
        """The active run selected, else the one last on screen, though it has ended, else any active one."""
        selected = self.host.selected
        if selected and self._belongs_in_monitor(selected):
            return selected
        kept = next((run for run in [selected, *self.host.runs] if run and run["id"] == self._kept), None)
        return kept or next(iter(self.active_runs()), None)

    def ended_run(self):
        """The run on screen if it has ended: it stays until another is picked or launched here."""
        run = self._current_run()
        return run if run is not None and not self._belongs_in_monitor(run) else None

    def _refresh_run_selectors(self):
        if hasattr(self, 'site_sync'):
            self.site_sync.refresh_target()
        selected = self._current_run()
        if not selected:
            self.run_title.setText("No live training")
            return
        if self.runs_button.isChecked():
            self.run_title.setText("All runs")
            return
        path = self._run_path(selected)
        self.run_title.set_path(self._run_path_labels(path), lambda depth: self._run_choices(path[:depth], selected["id"]))

    @staticmethod
    def _run_path(run):
        group = (run.get("backend") or {}).get("group") or "Ungrouped"
        run_name = run_display_name(run)
        experiment = result_experiment_id(run_name)
        path = (run_name if experiment == run_name else f"{experiment}/{saved_run_label(run_name)}")
        return (group, *path.split("/"))

    @staticmethod
    def _run_path_labels(path):
        return [path[0], *short_run_name("/".join(path[1:])).split("/")] if len(path) > 1 else list(path)

    def _run_choices(self, parent, selected_id):
        children = {}
        for run in self.active_runs():
            path = self._run_path(run)
            if path[:len(parent)] == parent and len(path) > len(parent):
                children.setdefault(path[len(parent)], []).append((path, run))
        for name, runs in children.items():
            prefix = (*parent, name)
            label = self._run_path_labels(prefix)[-1]
            exact = [(path, run) for path, run in runs if path == prefix]
            if len(runs) == 1 and exact:
                run = exact[0][1]
                yield self._run_choice(label, run, selected_id)
                continue

            def descendants(prefix=prefix, exact=exact, label=label):
                for _, run in exact:
                    yield self._run_choice(label, run, selected_id)
                yield from self._run_choices(prefix, selected_id)

            yield BreadcrumbChoice(label, children=descendants, current=any(run["id"] == selected_id for _, run in runs))

    def _run_choice(self, label, run, selected_id):
        run_id = run["id"]
        if status := run.get("status"):
            label = f"{label} · {status}"
        return BreadcrumbChoice(label, lambda: self._select_monitor_id(run_id), current=run_id == selected_id)

    def _set_title_level(self, level, text=""):
        button = getattr(self, f"{level}_button")
        button.setText(text)
        button.setToolTip(text)
        button.setVisible(bool(text))
        getattr(self, f"{level}_title").setVisible(bool(text))

    def _select_monitor_id(self, run_id):
        run = next((item for item in self.active_runs() if item["id"] == run_id), None)
        if run is not None:
            self._select_monitor_run(run)

    def _select_monitor_run(self, run):
        self.focus = Focus(run["id"])
        self.host.select_run(run)

    def telemetry_changed(self, owner):
        """New telemetry of `owner`, a job or a run: redraw soon if it is on screen."""
        run = self._current_run()
        if self.runs_button.isChecked():
            self.live_changed()
        elif run is not None and owner in (run["id"], (run.get("backend") or {}).get("job_id"),
                                         (self.pinned_run(run) or {}).get("id")):
            self.live_changed()

    def _open_run_logs(self):
        run = self._current_run()
        backend = (run or {}).get("backend") or {}
        if backend.get("group") and backend.get("experiment_id"):
            self.host.results_view.open_run(backend["group"], backend["experiment_id"], failure=True,
                                            job_id=backend.get("job_id"))
            self.host.tabs.setCurrentWidget(self.host.results_view)

    def render(self):
        host = self.host
        run = self._current_run()
        if not run:
            self.refresh_live()
            return
        self._refresh_run_selectors()
        config = run["config"]
        live = not run["simulated"]
        if live:
            from src.app.workspace import WorkspacePaths
            results = WorkspacePaths.for_process().results_relative
            where = f"{results}/logs/{run['backend']['group']}/{run['backend']['experiment_id']}/"
            stored = f"{where}  ·  {host.jobs.store_path}"
        else:
            where, stored = "", f"Simulated demo run (in-memory)  ·  {host.jobs.store_path}"
        about = f"{run_setup_label(run, config)}\n{stored}"
        self.run_title.setToolTip(about)
        self.run_title.buttons[-1].setToolTip(about)
        self.run_caption.setToolTip(about)

        note = None  # only what the run is waiting for: where its files are is on the title's tooltip
        if live:
            if run["status"] == "queued":
                position = run.get("queue_position")
                ahead = f"position {position + 1}" if position is not None else "waiting"
                note = (f"In the job queue ({ahead}). Queued experiments wait for an available slot; "
                        "this view follows it when it starts.")
                if not host.queue_running:
                    note += " The queue is paused: use Start or pause queue (Ctrl+Shift+R)."
            elif run["status"] == "running" and run.get("phase") == "plotting":
                from src.app.workspace import WorkspacePaths
                plots = WorkspacePaths.for_process().results_relative + "/plots"
                note = f"Training finished — the pipeline is generating plots in {plots}/{run['backend']['group']}/…"
            elif run["status"] == "incomplete":
                note = (f"Metrics from {where} · this run was started outside the app and has no recorded end "
                        "time: it may still be training, or it stopped early.")
        self.status_note = note
        if run["id"] == self._drawn_run:
            self.live_changed()
        elif self.isVisible():
            self.refresh_live()  # another run: show it now

    def _note(self, run) -> str | None:
        """What to say of the run at the bottom: where it is and when it was synced, or what it waits for."""
        remote = (run or {}).get("remote")
        if not remote:
            return self.status_note if run is not None else None
        parts = [remote["site"], remote.get("state", "unknown"), f"synced {format_ago(remote.get('last_sync'))}"]
        parts += [remote[key] for key in ("termination_reason", "scheduler_state_raw", "scheduler_time_limit")
                  if remote.get(key)]
        if remote.get("status_error"):
            parts.append("scheduler status unavailable")
        return " · ".join(parts)

    # ── Live views ───────────────────────────────────────────────────────────

    def live_changed(self):
        """New records (or another run selected): redraw the live views soon, once for many changes."""
        if self.isVisible() and not self._refresh_timer.isActive():
            waited = (monotonic() - self._refreshed_at) * 1000
            drawing = (Allowance.spent - self._drawing_before) * 1000  # since the last refresh
            self._refresh_timer.start(int(max(0, LIVE_REFRESH_MS - waited, DRAWING_SHARE * drawing - waited)))

    def showEvent(self, event):
        super().showEvent(event)
        self._closed = False
        self._clock.start()
        self.live_changed()

    def hideEvent(self, event):
        self._clock.stop()
        self._refresh_timer.stop()
        self.charts_view.release()
        if self.sweep_view is not None:
            self.sweep_view.set_lives({})
        super().hideEvent(event)

    def closeEvent(self, event):
        self._closed = True
        self._clock.stop()
        self._refresh_timer.stop()
        self._tuning_monitors.close()
        super().closeEvent(event)

    def _refresh_if_visible(self):
        # A pending update can outlive a switch to another pane.
        if self.isVisible():
            self.refresh_live()

    def _run_is_live(self, run) -> bool:
        return bool(run) and not run.get("simulated") and run.get("status") in LIVE_STATUSES

    def refresh_live(self):
        """Work out what to show from the newest data, and draw it."""
        if self._closed:
            return
        self._refreshed_at = monotonic()
        run = self._current_run()
        self._drawn_run = run["id"] if run is not None else None
        self._drawing_before = Allowance.spent
        ended = self.ended_run() is not None
        studies, lives, pending = self.host.monitored(run)
        loading = pending or any(not live.read for live in lives.values())
        if ended and loading and self.view.focus.run_id == run["id"] and self.view.shown:
            self._draw_row(run)  # its curves stay as they were until its files have been read again
            return
        if run is None:
            self._tuning_monitors.close()
            self._refresh_run_selectors()
            self.view, reason = MonitorView(), ""
        else:
            studies, reason = self._supported_studies(run, studies, lives)
            if run.get("simulated"):
                lives = self._demo_lives(run)
            self.view = monitor_view(self.focus, run["id"], studies, lives, pending=pending,
                                     averaged=self.average_button.isChecked(), ended=ended)
            if ended and not self.view.shown:  # nothing of it is left to show, as after tuning
                self._kept = None
                self.refresh_live()
                return
            if self.view.shown:
                self._kept = run["id"]
            elif self._kept != run["id"]:
                self._kept = None
        self._waiting = run is not None and not self.view.lives and loading
        # The user's pick is kept until its run ends or it does: only then does the default replace it.
        self.focus = self.view.focus
        self._draw(run, reason)

    def _supported_studies(self, run, studies, lives):
        """(the studies whose tuner has a dashboard, why others do not)."""
        from src.app.pipeline.exceptions import ConfigurationError
        from src.app.workspace import WorkspacePaths
        from .tuning import monitoring_config

        paths = getattr(self.host, "workspace_paths", None) or WorkspacePaths.for_process()
        config = monitoring_config(run, lives, self.host.run_folder(run))
        try:
            return self._tuning_monitors.reconcile(paths, config, studies)
        except (ValueError, ConfigurationError) as exc:
            self._tuning_monitors.close()
            return [], str(exc)

    def _demo_lives(self, run):
        """The simulated run's points as the run they would have been, had it trained."""
        shown, live = self._demo
        points = run["metrics"]
        if shown is None or shown[0] != run["id"] or shown[1] > len(points):
            shown, live = (run["id"], 0), LiveRun()
        live.add([{"type": "metrics", "step": point["step"],
                   "data": {METRIC_COLUMNS.get(key, key) if key.startswith("reward") else key: value
                            for key, value in point.items() if key != "step"}} for point in points[shown[1]:]])
        self._demo = (run["id"], len(points)), live
        return {format_run_path(run_display_name(run)): live}

    def _show_everything(self, shown):
        if shown and self.yaml_button.isChecked():
            self.yaml_button.click()  # it is about one run
        self._refresh_run_selectors()
        self.refresh_live()

    def _draw_overview(self):
        """Put every run on screen, one row each."""
        self.runs_overview.show_runs([
            (run["id"], " / ".join(self._run_path_labels(self._run_path(run))),
             (run.get("remote") or {}).get("site") or "This computer", summarize(*self._processes(run), run["status"], bool(run.get("remote"))))
            for run in self.active_runs()])

    def _processes(self, run):
        studies, processes, waiting = self.host.run_processes(run)
        return processes, waiting, studies

    def _open_from_overview(self, run_id):
        self.runs_button.setChecked(False)
        self._select_monitor_id(run_id)

    def _draw(self, run, tuning_reason=""):
        """Put `self.view` on screen, or every run while "All runs" is on."""
        view = self.view
        count = len(self.active_runs())
        if count < 2 and self.runs_button.isChecked():
            self.runs_button.setChecked(False)  # draws again
            return
        self.runs_button.setText(f"All runs ({count})")
        self.runs_button.setVisible(count > 1)
        everything = self.runs_button.isChecked()
        self.yaml_button.setVisible(not everything)
        self.tuning_notice.setText(tuning_reason)
        self.tuning_notice.setVisible(bool(tuning_reason))
        for level, text, choices in (("method", view.method, view.methods), ("trial", view.trial, view.trials),
                                     ("seed", view.seed, view.seeds)):
            self._update_selection_menu(getattr(self, f"{level}_button").menu(), choices)
            # The legend lists the methods and seeds. A tuning study is not in it, nor the other seeds of a trial.
            self._set_title_level(level, text if view.studies and not everything else "")
        self._draw_row(run)
        if self.yaml_overlay.isVisible():
            self._refresh_run_yaml()
        averages = self.host.averages(run, view.averages) if view.averages else {}
        listed = {**averages, **view.shown}
        self._listed = {name: listed[name] for name in view.colors if name in listed}
        self.pin_button.setVisible(not everything)
        self.average_button.setVisible(not everything and any(name.count(" · seed ") for name in view.shown) and view.trial == "")
        self.method_legend.set_runs(run["id"] if run is not None else None,
                                    {name: view.colors[name] for name in self._listed}, live_legend_labels)
        dashboard = view.dashboard is not None and self.sweep_view is not None
        self.method_legend.setVisible(bool(view.shown) and not dashboard and not everything)
        self.views.setCurrentWidget(self.runs_overview if everything else
                                    self.sweep_view if dashboard else self.overview_page)
        if everything:
            self._draw_overview()
            self.charts_view.release()
            if self.sweep_view is not None:
                self.sweep_view.set_lives({})
        elif dashboard:
            self.sweep_view.set_studies(view.studies)
            self.sweep_view.select_study(view.dashboard)
            self.sweep_view.set_lives(view.lives)
            self.charts_view.release()
        else:
            if self.sweep_view is not None:
                self.sweep_view.set_lives({})
            if self._waiting:
                self.charts_view.show_waiting("Reading what this run has logged…")
            else:
                self._draw_curves()

    def _behind(self, view):
        """name -> (run, color) of each method of the pinned run, in the color it has among the active ones."""
        pinned = self.pinned_run(self._current_run())
        self.pin_button.setText("Compare" if pinned is None else f"Compared with {short_run_name(run_display_name(pinned))}")
        if pinned is None:
            return {}
        methods = by_method(self.host.finished_processes(pinned))
        averages = self.host.averages(pinned, {name: seeds for name, seeds in methods.items() if len(seeds) > 1})
        colors = {method_of(name): color for name, color in view.colors.items()}
        return {name: (averages.get(name) or next(iter(seeds.values())), colors.get(name, "comment"))
                for name, seeds in methods.items()}

    def _draw_curves(self):
        """The shown processes, less those switched off in the legend."""
        view, listed = self.view, self._listed
        hidden = {name for name in listed if not self.method_legend.includes(name)}
        off = {method_of(name) for name in hidden} - {method_of(name) for name in listed.keys() - hidden}
        self.charts_view.compare_with({name: each for name, each in self._behind(view).items() if name not in off})
        self.charts_view.show_lives(listed, view.colors, self._run_is_live(self._current_run()), comparing=False,
                                    hidden=hidden, on_top=view.on_top)
        # What a process measures of itself has no average: a seed that still trains stands in for its method.
        chosen = [next((seed for seed in view.averages[name] if seed in view.lives), None) if name in view.averages
                  else name for name in listed if name not in hidden]
        shown = {name: view.lives[name] for name in chosen if name in view.lives}
        self.visuals_view.show_lives(shown)
        self.diagnostics_section.setVisible(bool(self.visuals_view.references))
        self.system_view.show_lives(shown, view.colors)
        self.system_section.setVisible(any(each.system for each in shown.values()))

    def _draw_row(self, run):
        """The status row and the bottom bar. They also change with time alone."""
        everything, remote = self.runs_button.isChecked(), (run or {}).get("remote")
        ended = run is not None and not self._belongs_in_monitor(run)
        self.status_strip.badge.setVisible(ended and not everything)
        if everything or remote and not ended:  # each row has its own; the bottom bar says when it was synced
            self._show_status("", {}, None, True)
        else:
            self._show_status("finished" if ended and run["status"] == "completed" else (run or {}).get("status", ""),
                              self.view.lives, None, self._run_is_live(run) and not ended)
        self._draw_problem(*((None, None) if everything else (latest_problem(self.view.lives), self._note(run))))

    def _draw_problem(self, problem, note):
        """The bottom bar: the newest warning or error (with the log), else what the run is waiting for."""
        if problem is not None:
            agent, event = problem
            mark = "✖" if event.get("level") == "error" else "⚠"
            self.problem_text.setText(f"{mark}  {agent}: {event.get('message', '')}")
        elif note:
            self.problem_text.setText(f"●  {note}")
        self.open_log.setVisible(problem is not None)
        self.problem_bar.setVisible(problem is not None or bool(note))

    # ── Selection ────────────────────────────────────────────────────────────

    def _update_selection_menu(self, menu, choices):
        if menu.isVisible() or choices == getattr(menu, "_monitor_choices", None):
            return
        menu.clear()
        menu._monitor_choices = choices
        for choice in choices:
            action = menu.addAction(choice.text)
            action.setCheckable(True)
            action.setChecked(choice.selected)
            action.triggered.connect(lambda checked=False, focus=choice.focus: self._pick(focus))

    def _pick(self, focus: Focus):
        self.focus = focus
        self.refresh_live()

    def focus_agent(self, agent: str):
        """Draw this process (a method, trial or seed) over its siblings; "" for the first."""
        lives = self.view.lives
        if agent and agent not in lives:  # a trial named without the seed that runs it
            agent = next((name for name in lives if parent_trial_label(name) == agent), agent)
        self._pick(Focus((self._current_run() or {}).get("id"), agent or None))

    def focus_sweep(self, key: str):
        """Open the dashboard of this tuning study."""
        self._pick(Focus((self._current_run() or {}).get("id"), self.focus.source, key))

    # ── The status row's clock ───────────────────────────────────────────────

    def _tick_status(self):
        if self.isVisible():
            self._draw_row(self._current_run())

    def _show_status(self, *inputs):
        self.status_strip.show_run(*inputs)
