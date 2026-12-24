"""Pull-only site controls, with network work on a dedicated background worker."""
from __future__ import annotations

from datetime import datetime

from PyQt6.QtCore import QFileSystemWatcher, QObject, Qt, pyqtSignal
from PyQt6.QtWidgets import QApplication, QHBoxLayout, QMenu, QMessageBox, QPushButton, QWidget

from src.app.core.provider_discovery import provider_discovery_snapshot
from src.app.sites import transfer
from src.app.workspace import WorkspacePaths
from .local_backend import LocalBackend
from .widgets import label


class SiteSyncRecords(QObject):
    """Announces each sync recorded in ``.thetaide/site_sync.json``, by this window or any other process.

    ``transfer.sync`` writes that file once, when a pull finishes. Watching it lets a
    ``run_pipeline.py site sync`` from a terminal update an open desktop the way its own Sync
    controls do. The directory is watched because the file is replaced atomically. Changes
    arrive as filesystem notifications, never from a timer. Only the file's stamp is compared,
    because the state file can be large. ``recorded`` fires once per recorded sync, whichever
    of the notification and a control's own completion arrives first.
    """
    recorded = pyqtSignal()

    def __init__(self, paths, parent=None):
        super().__init__(parent)
        self.path = paths.root / '.thetaide' / 'site_sync.json'
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._seen = self.stamp()
        self._held = False
        self._watcher = QFileSystemWatcher([str(self.path.parent)], self)
        self._watcher.directoryChanged.connect(lambda _path: self.check())

    def hold(self):
        """A pull of this window's own is under way: what it records is not announced."""
        self._held = True

    def release(self, stamp):
        """That pull is over, and `stamp` is what it left behind."""
        self._held, self._seen = False, stamp
        self.check()

    def stamp(self):
        """Tells one recorded sync from the next."""
        try:
            stat = self.path.stat()
        except FileNotFoundError:
            return None
        return stat.st_ino, stat.st_mtime_ns, stat.st_size

    def check(self):
        """Emit ``recorded`` if a sync was recorded since the last check; return whether one was."""
        stamp = self.stamp()
        if self._held or stamp is None or stamp == self._seen:
            return False
        self._seen = stamp
        self.recorded.emit()
        return True


def clock(last_sync):
    """The local time of day of a recorded sync."""
    return datetime.fromisoformat(last_sync).astimezone().strftime('%H:%M:%S')


class SiteSyncControl(QWidget):
    watch_in_terminal = False
    synced = pyqtSignal(str)
    transfer_progress = pyqtSignal(object, object)
    console_output = pyqtSignal(str)

    def __init__(self, mode, parent=None, *, run_provider=None, workspace=None):
        super().__init__(parent)
        self.mode = mode
        self.run_provider = run_provider
        self.console_output.connect(self._console_log)
        self.paths = workspace or getattr(self.window(), "workspace_paths", None) or WorkspacePaths.for_process()
        self.backend = LocalBackend(self, workspace=self.paths)  # separate pool: a transfer must not block chart/config reads
        self.button = QPushButton('Sync Metrics' if mode == 'metrics' else 'Sync Results')
        self.button.setObjectName('siteSyncButton')
        self.button.setToolTip('Download metrics and status from the cluster. Choose diagnostics for monitor arrays.' if mode == 'metrics' else 'Download published results and monitor data from the cluster.')
        # Owned by the control: subclasses replace (and delete) the default button.
        self.menu = QMenu(self)
        self.button.setMenu(self.menu)
        self.menu.aboutToShow.connect(self.populate)
        if self.run_provider is not None:
            self.button.setMenu(None)
            self.button.setText('Sync')
            self.button.setToolTip('Download all published results for the displayed experiment run.')
            self.button.clicked.connect(self.sync_run)
        self.status = label('', 'muted')
        self.transfer_progress.connect(lambda done, total: self.status.setText(f'{done / 1048576:.1f}/{total / 1048576:.1f} MiB'))
        self.cancel_button = QPushButton('Cancel transfer')
        self.cancel_button.hide()
        self.cancel_button.clicked.connect(lambda: self.cancel_event.set())
        from src.app.sites.storage import read_json
        previous = read_json(self.paths.root / '.thetaide/site_sync.json')
        latest = max((value.get('last_sync', '') for value in previous.values()), default='')
        if latest:
            self.status.setText('Last synced ' + clock(latest))
            self.status.setToolTip(latest)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        if self.run_provider is not None:
            layout.addWidget(self.status)
            layout.addWidget(self.button)
        else:
            layout.addWidget(self.button)
            layout.addWidget(self.status)
        layout.addWidget(self.cancel_button)
        # Availability follows installed scheduler components and site profiles. Loading
        # every site profile costs ~100 ms, so it is checked on events, never polled:
        # when shown, when the app regains focus, before the menu opens, when the
        # experiment config changes, and when the host reports component changes.
        self._config = None
        app = QApplication.instance()
        if app is not None:
            app.applicationStateChanged.connect(self._on_application_state)

    def _replace_button(self, button):
        """Drive `button` (e.g. a tree header button) instead of the control's own push button."""
        previous = self.button
        self.layout().removeWidget(previous)
        previous.hide()
        previous.deleteLater()
        self.button = button

    def _ready_for(self, config):
        from src.app.core.contributions import ContributionRegistry
        from src.app.core.provider_catalog import get_catalog
        selector = (config.get('site') or {}).get('scheduler')
        selected = get_catalog(self.paths).resolve('scheduler', selector) if selector and selector != 'local' else None
        return bool(selected and any(item.package == selected[0] and item.capability == selected[1]
            for item in ContributionRegistry(self.paths).contributions('monitor.scheduler', config=config)))

    def showEvent(self, event):
        super().showEvent(event)
        self.refresh_availability()

    def _on_application_state(self, state):
        if state == Qt.ApplicationState.ApplicationActive and (self.isVisible() or self._config is not None):
            self.refresh_availability()

    def refresh_availability(self):
        """Show the sync button only while a ready scheduler serves the site(s)."""
        return self._refresh_availability()

    @provider_discovery_snapshot()
    def _refresh_availability(self):
        config = self._config
        if config is None and self.run_provider is not None:
            run = self.run_provider() or {}
            config = ((run.get('remote') or {}).get('config') or run.get('config'))
        if config is not None:
            ready = self._ready_for(config)
        else:
            from src.app.sites import profiles
            from src.app.sites.catalog import all_profiles, load
            available = all_profiles(self.paths)
            ready = any(self._ready_for({'site': load(self.paths, site, available=available)})
                        for site in profiles(self.paths, available=available))
        self.button.setVisible(ready)
        if not ready:
            self.menu.close()
            if getattr(self, '_transferring', False): self.cancel_event.set()
        return ready

    def closeEvent(self, event):
        if getattr(self, '_transferring', False): self.cancel_event.set()
        self.backend.shutdown()
        self.menu.close()
        super().closeEvent(event)

    def _console_log(self, message):
        log = getattr(self.window(), 'log', None)
        if callable(log):
            log(message)
        terminal = getattr(self, '_sync_terminal', None)
        if terminal is not None:
            terminal.append_output(message + '\r\n')

    def _open_terminal(self, site, mode):
        if not self.watch_in_terminal:
            return
        window = self.window()
        panel, tabs = getattr(window, 'terminal_panel', None), getattr(window, 'tabs', None)
        if panel is None or tabs is None:
            return
        self._return_view = tabs.currentWidget()
        terminal = panel.new_shell(output_only=True, title=f'Sync {mode} · {site}')
        self._sync_terminal = terminal
        def closed():
            if self._sync_terminal is terminal:
                if self._transferring:
                    self.cancel_event.set()
                self._sync_terminal = None
        terminal.closed.connect(closed)
        tabs.setCurrentWidget(panel)
        terminal.focus_terminal()

    def _finish_terminal(self, success):
        terminal = getattr(self, '_sync_terminal', None)
        if terminal is None:
            return
        terminal.finish_output(0 if success else 1)
        window = self.window()
        panel, tabs = window.terminal_panel, window.tabs
        # Do not interrupt navigation or another transfer the user selected.
        if (tabs.currentWidget() is panel and panel.terminal is terminal
                and self._return_view is not None and tabs.indexOf(self._return_view) >= 0):
            tabs.setCurrentWidget(self._return_view)
        self._sync_terminal = None
        selected = panel.terminal
        if terminal in panel.terminals:
            panel.close_shell(panel.terminals.index(terminal))
        if selected is not terminal and selected in panel.terminals:
            panel.set_current_shell(panel.terminals.index(selected))

    def refresh_target(self):
        if self.run_provider is not None:
            run = self.run_provider() or {}
            remote = run.get('remote') or {}
            target = (run.get('id'), remote.get('site'), remote.get('execution_id'))
            if target != getattr(self, '_availability_target', None):
                self._availability_target = target
                self._refresh_availability()
            self.button.setEnabled(bool(remote.get('site') and remote.get('execution_id'))
                                   and not getattr(self, '_transferring', False))

    def sync_run(self):
        remote = (self.run_provider() or {}).get('remote') or {}
        if remote.get('site') and remote.get('execution_id'):
            if remote.get('members'):  # a launch split one job per method: pull every job
                self.start(remote['site'], 'experiment', launch=remote['launch']['id'])
            else:
                self.start(remote['site'], 'experiment', execution_id=remote['execution_id'])

    @provider_discovery_snapshot()
    def populate(self):
        self.menu.clear()
        if self.run_provider is not None:
            return
        from src.app.sites import profiles
        from src.app.sites.catalog import all_profiles, load
        available = all_profiles(self.paths)
        for site in profiles(self.paths, available=available):
            loaded = load(self.paths, site, available=available)
            config = loaded.get('connection') or {}
            if not self._ready_for({"site": loaded}): continue
            if not config.get('host') or not config.get('remote_root'): continue
            self.menu.addAction(('Pull metrics from ' if self.mode == 'metrics' else 'Pull results from ') + site, lambda checked=False, site=site: self.start(site, 'sync'))
            if self.mode == 'metrics':
                self.menu.addAction('Pull diagnostics from ' + site, lambda checked=False, site=site: self.start(site, 'diagnostics'))
        self.menu.addSeparator()
        notice = self.menu.addAction('Edit site profiles in Components')
        notice.setEnabled(False)

    def start(self, site, action, *, execution_id=None, experiment=None, launch=None):
        if getattr(self, '_transferring', False):
            return
        if action not in ('sync', 'diagnostics', 'experiment'):
            raise ValueError('Sync controls only download results. Use Run to upload experiment code.')
        if action == 'experiment' and not (execution_id or experiment or launch):
            raise ValueError('Select a remote experiment run before syncing the experiment.')
        transfer_mode = 'results' if action == 'experiment' else self.mode
        options = {'execution_id': execution_id} if execution_id else {}
        if experiment: options['experiment'] = experiment
        if launch: options['launch'] = launch
        self._transferring = True
        import threading
        self.cancel_event = threading.Event()
        self._open_terminal(site, transfer_mode)
        self.cancel_button.show()
        self.button.setEnabled(False)
        self.status.setText(f'{site}: downloading…')
        # Syncs are queued; a sync that already covers this one answers it.
        options['waiting'] = lambda: self.console_output.emit(f'[site {site}] Queued behind other syncs…')
        if action == 'diagnostics': options['diagnostics'] = True
        from src.app.sites import sync_queue
        function = lambda: sync_queue.run(self.paths.root, site, transfer_mode, **options, cancel_event=self.cancel_event, progress=self.transfer_progress.emit)
        def done(result, error):
            self._transferring = False
            self.button.setEnabled(True)
            self.refresh_target()
            self.cancel_button.hide()
            if error:
                self.status.setText(f'{site}: download failed')
                self.status.setToolTip(error)
                self.console_output.emit(f'[site {site}] {action} failed: {error}')
                self._finish_terminal(False)
                QMessageBox.warning(self, 'Site Transfer', error)
                return
            self.status.setText(f'{site}: synced {clock(result["last_sync"])}')
            self.status.setToolTip(str(result.get('last_sync') or result))
            self._report(site, action, result)
            self._finish_terminal(True)
        def logged_transfer():
            from src.app.sites.transfer_output import output_to
            emit = lambda message: self.console_output.emit(f'[site {site}] {message}')
            with output_to(emit):
                emit(f'Starting download from {site} (mode={transfer_mode}, execution={execution_id or "all"}, workspace={self.paths.root})')
                return function()
        self.backend._submit(logged_transfer, callback=done)

    def _report(self, site, action, result):
        prefix = f'[site {site}] {action} complete'
        updated, unchanged = result.get('transferred', 0), result.get('skipped', 0)
        if updated:
            summary = f'{updated} files saved, {unchanged} unchanged'
        elif unchanged:
            summary = f'No new files; everything is up to date ({unchanged} unchanged)'
        else:
            summary = 'No published files available to download'
        if 'bytes' in result:
            summary += f'; {result["bytes"]:,} bytes downloaded'
        self.console_output.emit(f'{prefix}: {summary}.')
        self.console_output.emit(f'[site {site}] Local destination: {self.paths.results}')
        for error in result.get('diagnostic_report_errors', []):
            self.console_output.emit(f'[site {site}] Monitor report warning: {error}')
        self.synced.emit(site)


class MonitorSiteSyncControl(SiteSyncControl):
    """Monitor's Sync: one pull of everything not yet downloaded from every site with in-progress jobs.

    Each site is pulled whole (all its executions, results mode), so every running
    experiment's new metrics, logs and outputs arrive in one click. The displayed
    run's site is included even after its job has finished.
    """

    def __init__(self, parent=None, *, runs_provider, run_provider):
        self.runs_provider = runs_provider
        super().__init__('results', parent, run_provider=run_provider)

    def show_update(self, text, detail):
        """What the automatic updates did last, unless a sync is saying something."""
        if not getattr(self, '_transferring', False):
            self.status.setText(text)
            self.status.setToolTip(detail)

    def sites(self):
        from .model import remote_run_is_active
        sites = {run['remote']['site'] for run in self.runs_provider() or []
                 if (run.get('remote') or {}).get('site') and remote_run_is_active(run)}
        displayed = ((self.run_provider() or {}).get('remote') or {}).get('site')
        return sorted(sites | ({displayed} if displayed else set()))

    def refresh_target(self):
        sites = self.sites()
        if not getattr(self, '_transferring', False) and tuple(sites) != getattr(self, '_availability_target', None):
            self._availability_target = tuple(sites)
            self._refresh_availability()
        self.button.setEnabled(bool(sites) and not getattr(self, '_transferring', False))
        self.button.setToolTip('Download everything not yet pulled from ' + ', '.join(sites) if sites
                               else 'No remote jobs to sync')

    def _refresh_availability(self):
        ready = bool(self.sites())
        self.button.setVisible(ready)
        return ready

    def sync_run(self):
        sites = self.sites()
        if sites and not getattr(self, '_transferring', False):
            self.start_sites(sites)

    def start_sites(self, sites):
        import threading
        from src.app.sites import sync_queue
        from src.app.sites.transfer_output import output_to
        self._transferring = True
        self.cancel_event = threading.Event()
        self.cancel_button.show()
        self.button.setEnabled(False)
        self.status.setText(f'{", ".join(sites)}: downloading…')
        root = self.paths.root
        def pull_all():
            outcomes = []
            for site in sites:
                if self.cancel_event.is_set():
                    break
                emit = lambda message, site=site: self.console_output.emit(f'[site {site}] {message}')
                try:
                    with output_to(emit):
                        emit(f'Starting download from {site} (mode=results, execution=all, workspace={root})')
                        outcomes.append((site, sync_queue.run(
                            root, site, 'results', cancel_event=self.cancel_event, progress=self.transfer_progress.emit,
                            waiting=lambda: emit('Queued behind other syncs…')), None))
                except Exception as exc:  # one unreachable site must not stop the others
                    outcomes.append((site, None, str(exc) or type(exc).__name__))
            return outcomes
        def done(outcomes, error):
            self._transferring = False
            self.cancel_button.hide()
            self.refresh_target()
            failures = [(', '.join(sites), error)] if error else []
            latest = ''
            for site, result, failure in outcomes or []:
                if failure:
                    failures.append((site, failure))
                    self.console_output.emit(f'[site {site}] sync failed: {failure}')
                else:
                    latest = max(latest, result.get('last_sync') or '')
                    self._report(site, 'sync', result)
            if failures:
                self.status.setText('Sync failed: ' + ', '.join(site for site, _ in failures))
                self.status.setToolTip('\n'.join(f'{site}: {text}' for site, text in failures))
                QMessageBox.warning(self, 'Site Transfer', '\n\n'.join(f'{site}: {text}' for site, text in failures))
            elif latest:
                self.status.setText(f'Synced {clock(latest)}')
                self.status.setToolTip(latest)
        self.backend._submit(pull_all, callback=done)


class ExperimentSiteSyncControl(SiteSyncControl):
    """Pull the selected experiment's site, including monitor diagnostics."""

    watch_in_terminal = True

    def __init__(self, parent=None, *, button=None):
        super().__init__('results', parent)
        from .tree_tools import square_tool_button
        self._toolbar_button = button is not None
        self._replace_button(button if button is not None else square_tool_button('sync', 'Sync site data'))
        if not self._toolbar_button:
            self.layout().insertWidget(0, self.button)
        self.button.setToolTip('Pull published results, metrics and monitor data from this experiment’s site.')
        self.button.hide()
        self.button.clicked.connect(self.sync_experiment)
        self.site = None
        self.experiment = None
        self.status.clear()
        self.hide()

    def set_config(self, config, experiment=None):
        self._config = config or {}
        from src.app.sites import site_name
        site = site_name(config or {})
        local = site in ('local', 'local/default') or ((config or {}).get('site') or {}).get('scheduler') == 'local'
        site = None if local else site
        if site != self.site or experiment != self.experiment:
            self.status.clear()
        self.site = site
        self.experiment = experiment
        title = f'Sync {experiment or "experiment"} from {site}' if site else 'Sync'
        self.button.setAccessibleName(title)
        self.button.setToolTip(title + ': pull published results, metrics and monitor data.')
        self.button.setVisible(site is not None and self._refresh_availability())
        self.setVisible(site is not None and not self._toolbar_button)

    def sync_experiment(self):
        if self.site and self.experiment:
            self.start(self.site, 'experiment', experiment=self.experiment)

    def start(self, site, action, **options):
        if not self._toolbar_button:
            self.show()
        super().start(site, action, **options)


class RunSiteSyncControl(SiteSyncControl):
    """Pull the selected Results run's execution from its site, from the run tree's header button.

    The button shows only while the selected run ran on a site other than local.
    """

    watch_in_terminal = True

    def __init__(self, button, parent=None):
        self.remote = {}
        super().__init__('results', parent, run_provider=lambda: {'remote': self.remote})
        self._replace_button(button)
        self.button.clicked.connect(self.sync_run)
        self.status.clear()
        self.hide()
        self.set_remote(None)

    def set_remote(self, remote):
        """The selected run's site execution record (catalog list_runs `remote`), or None."""
        self.remote = dict(remote or {})
        self.refresh_target()

    def _refresh_availability(self):
        site = str(self.remote.get('site') or '')
        ready = bool(site and self.remote.get('execution_id')) and site != 'local' and not site.startswith('local/')
        if ready:
            title = f'Sync {self.remote.get("result_experiment_id") or "run"} from {site}'
            self.button.setAccessibleName(title)
            self.button.setToolTip(title + ': pull published results, metrics and monitor data.')
        self.button.setVisible(ready)
        return ready
