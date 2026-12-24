"""Training monitor panel: live training curves for the selected run.

The panel owns its widgets and drawing. Run state (the run list, the selected and active runs,
the queue) stays on the host window, which the rest of the app also reads.
"""
from __future__ import annotations

from ..method_labels import live_legend_labels, parent_trial_label

from typing import TYPE_CHECKING

from PyQt6.QtCore import QEvent, Qt, QTimer
from PyQt6.QtWidgets import (
    QFrame,
    QApplication,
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

from ..model import LIVE_STATUSES, METRIC_COLUMNS, available_metrics, remote_run_is_active
from ..results.metrics_catalog import describe, group_sort_key, metric_group
from ..queue_panel import QueuePanel
from ..breadcrumbs import BreadcrumbButton, BreadcrumbTitle, BreadcrumbChoice
from ..widgets import ElidedLabel, label
from .live_view import PALETTE, ChartsView, StatusStrip, SystemView, latest_problem
from .pipeline_strip import PipelineStrip, pipeline_segments
from ..run_legend import RunLegend
from .runs_sidebar import RunsSidebar

if TYPE_CHECKING:
    from ..app import Window

# Second-chart metrics with hand-written text: (card title, chart title, card subtitle, number format).
# Any other metric a run logged is offered too, described by the metrics catalog.
SECOND_METRICS = {
    "loss": ("TRAINING LOSS", "Total loss", "Combined training objective", ".4f"),
    "value_loss": ("VALUE LOSS", "Value loss", "value-function error · critic MSE loss", ".3f"),
    "policy_loss": ("POLICY LOSS", "Policy loss", "Policy optimization objective", ".4f"),
    "entropy": ("POLICY ENTROPY", "Policy entropy", "how random actions are · ln 2 ≈ 0.693 is uniform", ".3f"),
    "approx_kl": ("APPROX. KL", "Approximate KL per update", "size of each policy update", ".5f"),
}
SECTION_COLUMNS = {"losses": 4}  # losses are small multiples, four to a row; other sections have two
SIDEBAR_MIN_WIDTH = 250
LIVE_REFRESH_MS = 400  # the live views redraw at most this often while records stream in
# Shown in the reward chart, so not offered for the second one.
_REWARD_KEYS = {"reward", "reward_std"}


#: Run-record key for each metrics.csv column, so a declared monitor_metric can be
#: looked up in the points metric_points() builds (eval/reward is stored as "reward").
_RECORD_KEY = {column: key for key, column in METRIC_COLUMNS.items()}


def headline_metric(run, config):
    """The metric this run is judged by, as a run-record key, and its description.

    Taken from the environment's `monitor_metric`, which is already the number
    the backend selects `best_model.ckpt` on. The headline card used to be
    episode reward whatever the run was, so a supervised run - which has no
    environment, no episodes and no reward - showed a dash above an empty chart
    while the value it was actually scored by sat in the second slot.

    Falls back to reward, so a run whose environment declares nothing, or whose
    environment is no longer on disk, looks exactly as it did before.
    """
    declared = None
    env_name = (config or {}).get("env")
    if env_name:
        from ..config_panel.catalogs import config_tree

        tree = config_tree()
        env = tree.environments.get(env_name) if tree else None
        if env is not None:
            declared = env.raw.get("monitor_metric")
    if (declared in (None, "eval/reward") and run.get("metrics")
            and "eval/greedy_reward" in available_metrics(run)):
        return "reward", describe("eval/greedy_reward")
    if not declared:
        return "reward", describe("eval/reward")
    key = _RECORD_KEY.get(str(declared), str(declared))
    return key, describe(str(declared))


def measures_environment_steps(run):
    """Whether this run's progress is counted in steps through an environment.

    Asked of the paradigm rather than hardcoded. One that declares agents has a
    policy acting in an environment, so a step budget is its real extent.
    Supervised and unsupervised declare none and train by epochs: for them the
    budget is a number the run never approaches, and using it as the chart's
    x-extent squeezes the whole curve into the first few percent.

    Runs recorded before the paradigm was stored, and those found on disk, keep
    the previous behaviour.
    """
    paradigm = run.get("paradigm")
    if not paradigm:
        return True
    from ..config_panel.catalogs import config_tree

    tree = config_tree()
    if tree is None or paradigm not in tree.paradigms:
        return True
    p_obj = tree.paradigms.get(paradigm)
    if p_obj and hasattr(p_obj, "field_enabled") and p_obj.field_enabled("eval_episodes"):
        return True
    if paradigm in ("online_rl", "offline_rl", "rl"):
        return True
    return bool(tree.agents_for(paradigm))


def run_setup_label(run, config):
    """The "environment / methods" half of a run's caption.

    Derived from the run itself. Simulated runs have no environment or method.
    """
    if run.get("simulated"):
        return "Simulated run"
    env = (config or {}).get("env") or "?"
    methods = (run.get("backend") or {}).get("agents") or ["?"]
    return f"{env}  /  {' + '.join(methods).upper()}"


def second_metric_choices(run) -> list[str]:
    """Every metric this run logged except reward: the hand-described ones first, then the rest by group."""
    available = available_metrics(run) - _REWARD_KEYS
    known = [key for key in SECOND_METRICS if key in available]
    others = sorted(available - set(SECOND_METRICS), key=lambda n: (group_sort_key(metric_group(n)), n))
    return known + others or ["loss"]


def second_metric_text(key: str) -> tuple[str, str, str, str]:
    """(card title, chart title, card subtitle, number format) for any metric key."""
    if key in SECOND_METRICS:
        return SECOND_METRICS[key]
    info = describe(key)
    return info.label.upper(), info.label, info.description or key, info.fmt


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
    # The views besides the workspace, opened from the status row in its place.
    VIEW_NAMES = ()

    def __init__(self, host: Window):
        super().__init__()
        self.host = host
        self._closed = False
        self._status_inputs = ("", {}, None, False)
        self._next_discovery = 0.0
        self._history_key = None
        self._history_pending = False
        self._history = ([], {})
        self._display_lives = {}
        self._overview_inputs = ({}, {}, False)
        self._deferred_sweep_view = False
        # The runs list lives in the Plots tab (the window places it there): its ticks choose what the Plot
        # Viewer draws. This panel shows only the current or most recent run (host.selected).
        self.sidebar = RunsSidebar()
        self.sidebar.setParent(self)
        self.sidebar.hide()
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
        self.view_buttons: dict[str, QPushButton] = {}
        for name in self.VIEW_NAMES:
            button = QPushButton(name)
            button.setObjectName("monitorViewButton")
            button.setCheckable(True)
            button.setToolTip(f"Show {name} in place of the charts; click again to go back")
            button.clicked.connect(lambda checked, n=name: self.show_view(n if checked else "Overview"))
            view_row.addWidget(button)
            self.view_buttons[name] = button
        self.yaml_button = QPushButton("Config")
        self.yaml_button.setObjectName("monitorViewButton")
        self.yaml_button.setCheckable(True)
        self.yaml_button.setToolTip("Show the monitored process's resolved configuration and runtime policy")
        self.yaml_button.clicked.connect(self.show_run_yaml)
        view_row.addWidget(self.yaml_button)
        self._seen_site_tickets = set()
        self.queue_button = QPushButton("Queue")
        self.queue_button.setObjectName("monitorViewButton")
        self.queue_button.setCheckable(True)
        self.queue_button.clicked.connect(self._toggle_queue_overlay)
        view_row.addWidget(self.queue_button)
        self.status_strip.add_trailing(view_buttons)
        layout.addWidget(self.status_strip)

        # The run's methods in training order; clicking one shows only its curves.
        self.pipeline_strip = PipelineStrip(content)
        self.pipeline_strip.segment_clicked.connect(self.focus_agent)
        self.pipeline_strip.hide()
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
        self.yaml_viewer = QPlainTextEdit()
        self.yaml_viewer.setReadOnly(True)
        yaml_layout.addWidget(self.yaml_viewer)
        self.yaml_overlay.hide()
        QApplication.instance().installEventFilter(self)
        self.focused_agent: str | None = None
        self._focused_sweep: str | None = None
        self._focus_run_id: str | None = None  # the run whose method is focused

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
        self._views = {"Overview": self.overview_page}
        for view in self._views.values():
            self.views.addWidget(view)
        self.views.currentChanged.connect(lambda _: self.refresh_live())
        self.method_legend = RunLegend()
        self.method_legend.visibility_changed.connect(self._draw_overview)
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
        self._refresh_timer.setInterval(LIVE_REFRESH_MS)
        self._refresh_timer.timeout.connect(self._refresh_if_visible)
        self._clock = QTimer(self)
        self._clock.setInterval(1000)
        self._clock.timeout.connect(self._tick_status)
        self._clock.start()
        self._log_run_id = None
        root = QVBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 14)
        self.sidebar.setMinimumWidth(SIDEBAR_MIN_WIDTH)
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
            return self._display_lives if queue_id(self._current_run() or {}) == job_id else {}
        run = self.host.run_for_job(job_id)
        return self.host.live_for_run(run, load=False) if run else {}

    def _queue_phases_for_job(self, job_id):
        lives = (self._queue_lives_for_job(job_id) if job_id.startswith("remote:") else
                 getattr(self.host, 'live_runs_for_job', lambda _: {})(job_id))
        return {name: live.stage for name, live in lives.items() if not live.is_finished()}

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
            self.show_view('Overview')
        else:
            self.host.open_job(job_id, method)
        self.queue_button.setChecked(False)
        self.queue_overlay.hide()

    def show_run_yaml(self, checked=True):
        self.yaml_button.setChecked(checked)
        if not checked:
            self.yaml_overlay.hide()
            return
        self._refresh_run_yaml()
        self._place_yaml_overlay()
        self.yaml_overlay.show()
        self.yaml_overlay.raise_()

    def _refresh_run_yaml(self, lives=None):
        import yaml

        run = self._current_run()
        if lives is None:
            lookup = getattr(self.host, "live_for_run", None)
            lives = lookup(run, load=True) if run and callable(lookup) else {}
            lives = {name: live for name, live in lives.items()
                     if (live.start or live.rows) and not live.is_finished()}
        candidates = lives
        if self._focused_sweep and self.views.currentWidget() is self.sweep_view:
            method, study = self._focused_sweep.split(":", 1)
            prefix = f"{method} · {study} · trial "
            candidates = {name: live for name, live in lives.items() if name.startswith(prefix)}
        source = (self.focused_agent if self._focus_run_id == (run or {}).get("id")
                  and self.focused_agent in candidates else next(iter(candidates), None))
        if source is not None:
            live = candidates[source]
            identity = (live.start or {}).get("run") or {}
            header = [f"Process: {source}"]
            for key in ("host", "pid", "version"):
                if identity.get(key) is not None:
                    header.append(f"{key.capitalize()}: {identity[key]}")
            runtime = next((event.get("data") or {} for event in reversed(live.events)
                            if event.get("kind") == "model"), {})
            if runtime:
                for key in ("algorithm_class", "policy_class", "model_class", "model_components"):
                    if runtime.get(key):
                        header.append(f"Runtime {key}: {runtime[key]}")
            else:
                header.append("Runtime policy/model has not been reported by this process yet.")
            text = "\n".join("# " + line for item in header for line in item.splitlines()) + "\n\n"
            text += (yaml.safe_dump(live.config, sort_keys=False, allow_unicode=True) if live.config else
                     "Configuration has not been reported by this process yet.")
            self._set_run_yaml(text)
            return
        if lives:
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

    def show_view(self, name: str, *, refresh=True):
        """Show one of the views ("Overview" is the charts workspace) and mark its button."""
        if name == 'Sweep':
            if refresh:
                self.refresh_live()
            if name not in self._views:
                return False
        self.views.setCurrentWidget(self._views[name])
        for each, button in self.view_buttons.items():
            button.setChecked(each == name)

    # ── Run navigation ───────────────────────────────────────────────────────

    def set_runs(self, runs, selected=None):
        """Refill the runs list (its ticks are kept)."""
        self.sidebar.set_runs(runs)
        self._refresh_run_selectors()
        self.live_changed()
        if self.queue_overlay.isVisible():
            self._refresh_queue_overlay()

    @staticmethod
    def _belongs_in_monitor(run):
        return remote_run_is_active(run) if run.get('remote') else run.get('status') in (*LIVE_STATUSES, 'queued')

    def _monitor_runs(self):
        runs = [run for run in getattr(self.host, "runs", []) if self._belongs_in_monitor(run)]
        selected = self.host.selected
        if (selected and self._belongs_in_monitor(selected)
                and not any(run.get("id") == selected.get("id") for run in runs)):
            runs.append(selected)
        return runs

    def _current_run(self):
        selected = self.host.selected
        if selected and self._belongs_in_monitor(selected):
            return selected
        return next(iter(self._monitor_runs()), None)

    def _refresh_run_selectors(self):
        if hasattr(self, 'site_sync'):
            self.site_sync.refresh_target()
        selected = self._current_run()
        if not selected:
            self.run_title.setText("No live training")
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
        for run in self._monitor_runs():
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
        run = next((item for item in self._monitor_runs() if item["id"] == run_id), None)
        if run is not None:
            self._select_monitor_run(run)

    def _select_monitor_run(self, run):
        self.host.select_run(run)
        self.focus_agent("")
        self.show_view("Overview")
        self._refresh_run_selectors()

    def show_selected(self, run):
        """`run` is now the one shown here."""
        self._refresh_run_selectors()
        if run and run.get("id") != self._log_run_id:
            self._log_run_id = None  # its output may have grown while another run was shown: read it again
        if self.yaml_overlay.isVisible():
            self._refresh_run_yaml()

    def update_run_row(self, run):
        """A run's metrics or status changed: refresh its sidebar row."""
        self.sidebar.update_run(run)

    def show_hardware(self, hw):
        """Keep the System navigation label stable as hardware samples arrive."""
        self.live_changed()

    def _open_run_logs(self):
        run = self._current_run()
        backend = (run or {}).get("backend") or {}
        if backend.get("group") and backend.get("experiment_id"):
            self.host.results_view.open_run(backend["group"], backend["experiment_id"], failure=True,
                                            job_id=backend.get("job_id"))
            self.host.tabs.setCurrentWidget(self.host.results_view)

    def _switch_to(self, run_id):
        run = self.host.by_id(run_id)
        if run is not None and run is not self.host.selected:
            self.host.select_run(run)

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
        if run.get("remote"):
            remote = run["remote"]
            note = f"{remote['site']} · {remote.get('state', 'unknown')} · last synced {remote.get('last_sync') or 'never'}"
            details = [remote.get(key) for key in ('termination_reason', 'scheduler_state_raw', 'scheduler_time_limit') if remote.get(key)]
            if details:
                note += " · " + " · ".join(details)
            if remote_run_is_active(run):
                note += " · results not finalized"
            if remote.get('status_error'):
                note += " · scheduler status unavailable"
        self.status_note = note
        self.sidebar.update_run(run)
        self.live_changed()

    # ── Live views ───────────────────────────────────────────────────────────

    def live_changed(self):
        """New records (or another run selected): redraw the live views soon, once for many changes."""
        if self.isVisible() and not self._refresh_timer.isActive():
            self._refresh_timer.start()

    def showEvent(self, event):
        super().showEvent(event)
        self._closed = False
        self._clock.start()
        self.live_changed()

    def hideEvent(self, event):
        self._clock.stop()
        self._refresh_timer.stop()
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
        """Draw the status strip and the open live view for the selected run."""
        if self._closed:
            return
        run = self._current_run()
        if not run:
            self._history_key = None
            self._history = ([], {})
            self._display_lives = {}
            self._deferred_sweep_view = False
            self._refresh_run_selectors()
            self.run_title.setText("No live training")
            self._overview_inputs = ({}, {}, False)
            self.method_legend.set_runs(None, {}, live_legend_labels)
            self.method_legend.hide()
            for level in ("method", "trial", "seed"):
                self._set_title_level(level)
            self.problem_bar.hide()
            self.focused_agent = self.pipeline_strip.focused = None
            self.pipeline_strip.segments = []
            self._show_status("", {}, None, False)
            self.charts_view.show_lives({})
            self.visuals_view.show_lives({})
            self.system_view.show_lives({})
            self.diagnostics_section.hide()
            self.system_section.hide()
            self._tuning_monitors.close()
            self.tuning_notice.clear()
            self.tuning_notice.hide()
            self._log_run_id = None
            if self.yaml_overlay.isVisible():
                self._refresh_run_yaml({})
            return
        from src.app.pipeline.tuning_monitor import study_summaries
        from src.app.workspace import WorkspacePaths
        jobs = getattr(self.host, "jobs", None)
        paths = getattr(self.host, 'workspace_paths', None)
        if not isinstance(paths, WorkspacePaths):
            workspace = getattr(jobs, 'project_root', None)
            paths = WorkspacePaths(workspace) if workspace is not None else WorkspacePaths.for_process()
        project_root = paths.root
        lookup = getattr(jobs, "job", None)
        source = getattr(jobs, "_sweep_summaries", None)
        active_job = lookup((run.get("backend") or {}).get("job_id")) if callable(lookup) else None
        history = getattr(getattr(self.host, "backend", None), "monitor_history", None)
        if callable(history):
            if (run.get("status") not in (*LIVE_STATUSES, "queued") or run.get("remote")):
                active_job = None
            studies, disk_lives = self._request_history(history, run, active_job)
            followed = self.host.live_for_run(run, load=False) if not run.get("remote") else {}
            lives = followed if active_job is not None else (followed or disk_lives)
        else:
            studies = (source(active_job) if active_job is not None and callable(source) else
                       study_summaries(project_root, run, paths=paths))
            lives = self.host.live_for_run(run, load=True)
        from .tuning import monitoring_config
        folder = getattr(self.host, 'run_folder', None)
        config = monitoring_config(run, lives, folder(run) if callable(folder) else None)
        from src.app.pipeline.exceptions import ConfigurationError
        try:
            studies, reason = self._tuning_monitors.reconcile(paths, config, studies)
        except (ValueError, ConfigurationError) as exc:
            self._tuning_monitors.close()
            studies, reason = [], str(exc)
        self.tuning_notice.setText(reason)
        self.tuning_notice.setVisible(bool(reason))
        studies = [(method, study) for method, study in studies
                   if study.get("stop_reason", "running") == "running"]
        dashboard_studies = studies
        view = self.views.currentWidget()
        if run.get("simulated"):
            from ..live_run import LiveRun
            demo = LiveRun()
            demo.rows = [{("eval/reward" if k == "reward" else "eval/reward_std" if k == "reward_std" else k): v
                          for k, v in point.items() if v is not None} for point in run.get("metrics", [])]
            lives = {format_run_path(run_display_name(run)): demo}
        live = self._run_is_live(run)
        trial_states = {
            f"{method} · {study['study']} · trial {trial['id']}": trial.get("state")
            for method, study in studies for trial in study.get("trials", [])
        }
        lives = {name: item for name, item in lives.items()
                 if (item.start or item.rows) and not item.is_finished()
                 and trial_states.get(parent_trial_label(name), "running") == "running"}
        self._display_lives = lives
        lives_by_trial = {}
        for name in lives:
            lives_by_trial.setdefault(parent_trial_label(name), []).append(name)
        # A tuner may call a sampled, resource-waiting trial "running".
        # Only a worker start or its actual telemetry admits it to this monitor.
        studies = [(method, {**study, "trials": [
            trial for trial in study.get("trials", [])
            if trial.get("state") == "running" and (
                trial.get("execution_started")
                or f"{method} · {study['study']} · trial {trial['id']}" in lives_by_trial)]})
            for method, study in studies]
        studies = [(method, study) for method, study in studies if study["trials"]]
        if self._deferred_sweep_view:
            if self._focus_run_id != run["id"]:
                self._deferred_sweep_view = False
            elif self.sweep_view is not None:
                self._deferred_sweep_view = False
                blocked = self.views.blockSignals(True)
                self.show_view("Sweep", refresh=False)
                self.views.blockSignals(blocked)
                view = self.sweep_view
        if view is self.sweep_view:
            active_keys = {(method, study['study']) for method, study in studies}
            dashboard_studies = [(method, study) for method, study in dashboard_studies
                                 if (method, study['study']) in active_keys]
            self.sweep_view.set_studies(dashboard_studies)
            if self._focused_sweep:
                for index, (method, study) in enumerate(dashboard_studies):
                    if f"{method}:{study['study']}" == self._focused_sweep:
                        self.sweep_view.selector.setCurrentIndex(index)
                        break
            self.sweep_view.set_lives(lives)
        if self.focused_agent and (run["id"] != self._focus_run_id or
                                   self.focused_agent not in lives and not self._history_pending):
            self.focused_agent = self.pipeline_strip.focused = None
        self._show_status(run.get("status", ""), lives, None, live and not run.get("remote"))
        methods = list(lives)
        if not self.focused_agent:
            self.focused_agent = methods[0] if methods else None
            self._focus_run_id = run["id"]
        if self.yaml_overlay.isVisible():
            self._refresh_run_yaml(lives)
        menu = self.method_button.menu()
        trial_menu = self.trial_button.menu()
        sweep_methods = {}
        for method, study in studies:
            sweep_methods.setdefault(method, []).append(study)
        trial_methods = {
            f"{method} · {study['study']} · trial {trial['id']}": method
            for method, study in studies for trial in study.get("trials", [])
        }
        def method_for(source):
            parent = source.split(" · seed ", 1)[0]
            return trial_methods.get(parent, parent)

        method_sources = {}
        for source in methods:
            method_sources.setdefault(method_for(source), []).append(source)
        focused = self.focused_agent or ""
        selected_method = method_for(focused)
        selected_study = None
        if self._focused_sweep and view is self.sweep_view:
            for method, study in studies:
                if f"{method}:{study['study']}" == self._focused_sweep:
                    selected_method, selected_study = method, study
                    break
        method_names = list(dict.fromkeys([*method_sources, *sweep_methods]))
        if selected_method not in method_names:
            selected_method = method_names[0] if method_names else ""
        method_entries = []
        for name in method_names:
            if name in sweep_methods:
                study = sweep_methods[name][0]
                method_entries.append((name, name == selected_method, f"{name}:{study['study']}", True))
            else:
                sources = method_sources[name]
                source = focused if focused in sources else sources[0]
                method_entries.append((name, name == selected_method, source, False))
        self._update_selection_menu(menu, method_entries)
        method_studies = sweep_methods.get(selected_method, [])
        trial_entries = []
        focused_trial = parent_trial_label(focused)
        trial_label = "Sweep"
        seed_sources = method_sources.get(selected_method, []) if not method_studies else []
        for study in method_studies:
            key = f"{selected_method}:{study['study']}"
            sweep_label = "Sweep" if len(method_studies) == 1 else f"Sweep · {study['study']}"
            trial_entries.append((sweep_label, study is selected_study, key, True))
            if study is selected_study:
                trial_label = sweep_label
            for trial in study.get("trials", []):
                name = f"{selected_method} · {study['study']} · trial {trial['id']}"
                if not live or trial.get("state") != "running":
                    continue
                sources = [source for source in lives_by_trial.get(name, ()) if not lives[source].finish]
                if not sources:
                    continue
                label = f"Trial {trial['id']}"
                if len(method_studies) > 1:
                    label += f" · {study['study']}"
                selected_trial = name == focused_trial and selected_study is None
                trial_entries.append((label, selected_trial, focused if selected_trial else sources[0], False))
                if selected_trial:
                    trial_label = label
                    seed_sources = sources
        seed_entries = []
        seed_label = ""
        for source in seed_sources:
            _, _, seed = source.partition(" · seed ")
            if seed:
                label = f"Seed {seed}"
                seed_entries.append((label, source == focused, source, False))
                if source == focused:
                    seed_label = label
        self._update_selection_menu(trial_menu, trial_entries)
        self._update_selection_menu(self.seed_button.menu(), seed_entries)
        self._set_title_level("method", selected_method.rsplit("/", 1)[-1])
        self._set_title_level("trial", trial_label if method_studies else "")
        self._set_title_level("seed", seed_label)
        shown = self.shown_lives(lives)
        colors = {name: PALETTE[i % len(PALETTE)] for i, name in enumerate(methods)}
        self._overview_inputs = (shown, colors, live)
        self.method_legend.set_runs(run["id"], {name: color for name, color in colors.items() if name in shown},
                                    live_legend_labels)
        self.method_legend.setVisible(bool(shown) and view is self.overview_page)
        self.pipeline_strip.segments = pipeline_segments(list((run.get("backend") or {}).get("agents") or []), lives)
        # The bottom bar: the newest warning or error (with the log), else what the run is waiting for.
        problem = latest_problem(lives)
        if problem is not None:
            agent, event = problem
            mark = "✖" if event.get("level") == "error" else "⚠"
            self.problem_text.setText(f"{mark}  {agent}: {event.get('message', '')}")
        elif self.status_note:
            self.problem_text.setText(f"●  {self.status_note}")
        self.open_log.setVisible(problem is not None)
        self.problem_bar.setVisible(problem is not None or bool(self.status_note))
        if view is self.overview_page:
            self._draw_overview()

    def _draw_overview(self):
        lives, colors, live = self._overview_inputs
        shown = {name: each for name, each in lives.items() if self.method_legend.includes(name)}
        self.charts_view.show_lives(shown, colors, live, comparing=False)
        self.visuals_view.show_lives(shown)
        self.diagnostics_section.setVisible(bool(self.visuals_view.references))
        self.system_view.show_lives(shown, colors)
        self.system_section.setVisible(any(each.system for each in shown.values()))

    def shown_lives(self, lives):
        """The shown run's agents, with the focused one drawn last.

        Runs ticked in the runs list are not drawn here: they are compared in the Plots tab.
        """
        if self.focused_agent and " · trial " in self.focused_agent:
            return {self.focused_agent: lives[self.focused_agent]} if self.focused_agent in lives else {}
        return {name: lives[name] for name in lives if name != self.focused_agent} | (
            {self.focused_agent: lives[self.focused_agent]} if self.focused_agent in lives else {})

    def _update_selection_menu(self, menu, entries):
        if menu.isVisible() or entries == getattr(menu, "_monitor_entries", None):
            return
        menu.clear()
        menu._monitor_entries = entries
        for title, selected, key, sweep in entries:
            action = menu.addAction(str(title))
            action.setCheckable(True)
            action.setChecked(selected)
            select = self.focus_sweep if sweep else self._open_sweep_trial
            action.triggered.connect(lambda checked=False, select=select, key=key: select(key))

    def focus_agent(self, agent: str):
        """Draw the selected method over its siblings."""
        self.focused_agent = agent or None
        self._focused_sweep = None
        self._deferred_sweep_view = False
        self._focus_run_id = (self._current_run() or {}).get("id")
        self.refresh_live()

    def focus_sweep(self, key: str):
        """Open the dashboard for the selected sweep job."""
        self._focused_sweep = key
        self._focus_run_id = (self._current_run() or {}).get("id")
        if self.show_view("Sweep") is False:
            self._deferred_sweep_view = self._history_pending
            if not self._deferred_sweep_view:
                self._focused_sweep = None
            return
        self.refresh_live()

    def _open_sweep_trial(self, name):
        lives = self._display_lives
        if name not in lives:
            name = next((source for source in lives if parent_trial_label(source) == name), name)
        self.focus_agent(name)
        self.show_view("Overview")

    def _tick_status(self):
        if self.isVisible():
            self.status_strip.show_run(*self._status_inputs)
            self._discover_live_sources()

    def _show_status(self, *inputs):
        self._status_inputs = inputs
        self.status_strip.show_run(*inputs)

    def _discover_live_sources(self):
        # External jobs and study transitions can change without a desktop telemetry signal.
        from time import monotonic
        now = monotonic()
        if now >= self._next_discovery:
            self._next_discovery = now + 5
            if self._current_run() is not None:
                self.live_changed()

    def _request_history(self, load, run, job):
        from copy import deepcopy
        from time import monotonic

        backend = run.get("backend") or {}
        remote = run.get("remote") or {}
        key = (run.get("id"), run.get("status"), backend.get("group"), backend.get("experiment_id"),
               remote.get("last_sync"), job.get("job_id") if job is not None else None)
        if key != self._history_key:
            self._history_key = key
            self._history = ([], {})
            self._history_due = 0
        if self._history_pending or monotonic() < self._history_due or run.get("simulated"):
            return self._history
        self._history_pending = True
        self._history_due = monotonic() + 5

        def received(data, error):
            self._history_pending = False
            if self._closed:
                return
            if self._history_key != key:
                self.live_changed()
            elif data is not None and self._history != data:
                self._history = data
                self.live_changed()

        snapshot = deepcopy({"backend": backend, "remote": remote})
        load(self.host.jobs.logs_dir, snapshot, None if job is None else dict(job), received)
        return self._history
