"""Monitor full sync is pull-only and scoped to the displayed execution."""
import pytest
from PyQt6.QtWidgets import QApplication

from frontend.site_sync import SiteSyncControl
from src.app.sites import transfer
from src.app.sites.storage import read_json, write_json, workspace_id
from src.app.workspace import WorkspacePaths

app = QApplication.instance() or QApplication([])


def test_sync_experiment_downloads_all_outputs_for_displayed_run(monkeypatch, tmp_path):
    monkeypatch.setattr(WorkspacePaths, 'for_process', classmethod(lambda cls: cls(tmp_path)))
    monkeypatch.setattr(transfer, 'connections', lambda *_: {})
    monkeypatch.setattr(transfer, 'push', lambda *_a, **_k: pytest.fail('Experiment sync uploaded code'))
    run = {'remote': {'site': 'cluster', 'execution_id': 'selected-execution'}}
    calls = []
    def sync(root, site, mode, **kwargs):
        calls.append((site, mode, kwargs['execution_id']))
        return {'last_sync': '2026-11-10T12:00:00Z', 'transferred': 1}
    monkeypatch.setattr(transfer, 'sync', sync)
    control = SiteSyncControl('metrics', run_provider=lambda: run)
    control.backend._submit = lambda fn, *, callback: callback(fn(), None)
    completed = []
    control.synced.connect(completed.append)
    control.refresh_target()
    assert control.button.text() == 'Sync'
    assert control.button.menu() is None
    assert control.button.isEnabled()
    control.button.click()
    assert calls == [('cluster', 'results', 'selected-execution')]
    assert completed == ['cluster']
    assert control.mode == 'metrics'
    control.close()


@pytest.mark.parametrize('run', [None, {'simulated': True}, {'remote': {'site': 'cluster'}}])
def test_sync_experiment_disabled_without_remote_execution(run, monkeypatch, tmp_path):
    monkeypatch.setattr(WorkspacePaths, 'for_process', classmethod(lambda cls: cls(tmp_path)))
    monkeypatch.setattr(transfer, 'connections', lambda *_: {})
    control = SiteSyncControl('metrics', run_provider=lambda: run)
    control.refresh_target()
    assert control.button.menu() is None
    assert not control.button.isEnabled()
    control.close()


def test_scoped_transfer_filters_remote_and_keeps_other_experiment_status(monkeypatch, tmp_path):
    identity = workspace_id(tmp_path)
    old = {'execution_id': 'other-execution', 'state': 'running'}
    selected = {'execution_id': 'selected-execution', 'state': 'completed'}
    write_json(tmp_path / '.thetaide/logs/clusters/syncs.json', {'cluster': {'executions': [old]}})
    monkeypatch.setattr(transfer, 'connection', lambda *_: {'host': 'cluster', 'remote_root': '/project'})
    monkeypatch.setattr('src.app.sites.catalog.sync_settings', lambda *_: {'clean': True})
    calls = []
    def remote(root, site, command, *args, input=None):
        calls.append((command, args))
        return {'project_id': identity, 'files': [], 'executions': [selected]}
    monkeypatch.setattr(transfer, 'remote', remote)
    result = transfer.sync(tmp_path, 'cluster', 'results', execution_id='selected-execution')
    assert calls == [('_index', ('--mode', 'results', '--known', '--execution', 'selected-execution'))]
    assert result['executions'] == [selected]
    assert read_json(tmp_path / '.thetaide/logs/clusters/syncs.json')['cluster']['executions'] == [old, selected]


def test_sync_uses_the_pulled_snapshot_without_a_second_download(monkeypatch, tmp_path):
    monkeypatch.setattr(WorkspacePaths, 'for_process', classmethod(lambda cls: cls(tmp_path)))
    calls = []
    run = {'status': 'running', 'remote': {'site': 'cluster', 'execution_id': 'execution'}}
    def pull(root, site, mode, **options):
        calls.append((mode, options['execution_id']))
        return {'last_sync': '2026-11-10T12:00:00Z', 'transferred': 1, 'bytes': 10,
                'executions': [{'state': 'completed', 'scheduler_state': 'completed'}]}
    monkeypatch.setattr(transfer, 'sync', pull)
    control = SiteSyncControl('metrics', run_provider=lambda: run)
    control.backend._submit = lambda fn, *, callback: callback(fn(), None)
    messages = []
    control.console_output.connect(messages.append)
    control.button.click()
    assert calls == [('results', 'execution')]
    assert any('1 files saved' in message for message in messages)
    control.close()


def test_experiment_filter_runs_on_the_site_and_preserves_other_experiments(monkeypatch, tmp_path):
    identity = workspace_id(tmp_path)
    old = {'execution_id': 'other', 'experiment': 'group/other'}
    selected = {'execution_id': 'selected', 'experiment': 'group/selected', 'state': 'completed'}
    write_json(tmp_path / '.thetaide/logs/clusters/syncs.json', {'cluster': {'executions': [old]}})
    monkeypatch.setattr(transfer, 'connection', lambda *_: {'host': 'cluster', 'remote_root': '/project'})
    monkeypatch.setattr('src.app.sites.catalog.sync_settings', lambda *_: {'clean': True})
    calls = []
    def remote(root, site, command, *args, input=None):
        calls.append((command, args))
        return {'project_id': identity, 'executions': [selected], 'files': []}
    monkeypatch.setattr(transfer, 'remote', remote)
    result = transfer.sync(tmp_path, 'cluster', 'results', experiment='group/selected')
    assert calls[0] == ('_index', ('--mode', 'results', '--known', '--experiment', 'group/selected'))
    assert result['transferred'] == 0
    assert result['executions'] == [selected]
    assert read_json(tmp_path / '.thetaide/logs/clusters/syncs.json')['cluster']['executions'] == [old, selected]


def remote_run(site, state, execution):
    return {'status': 'running', 'remote': {'site': site, 'execution_id': execution, 'state': state, 'scheduler_state': state}}


def test_monitor_sync_pulls_everything_from_each_site_with_jobs_in_progress(monkeypatch, tmp_path):
    from frontend.site_sync import MonitorSiteSyncControl
    monkeypatch.setattr(WorkspacePaths, 'for_process', classmethod(lambda cls: cls(tmp_path)))
    monkeypatch.setattr(transfer, 'push', lambda *_a, **_k: pytest.fail('Monitor sync uploaded code'))
    runs = [remote_run('arc', 'running', 'a'), remote_run('arc', 'pending', 'b'),
            remote_run('down', 'running', 'c'), remote_run('old', 'completed', 'd')]
    displayed = [runs[0]]
    calls = []
    def sync(root, site, mode, **kwargs):
        calls.append((site, mode, kwargs.get('execution_id'), kwargs.get('experiment')))
        if site == 'down': raise OSError('no route to host')
        return {'last_sync': '2026-11-22T12:00:00Z', 'transferred': 2, 'skipped': 1, 'bytes': 10}
    monkeypatch.setattr(transfer, 'sync', sync)
    monkeypatch.setattr('frontend.site_sync.QMessageBox.warning', lambda _parent, _title, text: warnings.append(text))
    warnings, completed, messages = [], [], []
    control = MonitorSiteSyncControl(runs_provider=lambda: runs, run_provider=lambda: displayed[0])
    control.backend._submit = lambda fn, *, callback: callback(fn(), None)
    control.synced.connect(completed.append)
    control.console_output.connect(messages.append)
    control.refresh_target()
    assert control.button.isEnabled() and control.sites() == ['arc', 'down']
    control.button.click()
    # One pull per site, of every execution: no execution or experiment filter.
    assert calls == [('arc', 'results', None, None), ('down', 'results', None, None)]
    assert completed == ['arc']
    assert warnings == ['down: no route to host']
    assert any('[site arc] sync complete: 2 files saved' in message for message in messages)
    # A finished run still displayed keeps its own site syncable; nothing in progress and nothing displayed disables it.
    displayed[0] = runs[3]
    assert control.sites() == ['arc', 'down', 'old']
    runs[:] = []
    displayed[0] = None
    control.refresh_target()
    assert not control.button.isEnabled()
    control.close()


def _wait_for(condition, seconds=5.0):
    import time
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        app.processEvents()
        if condition():
            return True
        time.sleep(0.02)
    app.processEvents()
    return condition()


def test_a_sync_recorded_by_another_process_reloads_runs_once(tmp_path):
    from frontend.site_sync import SiteSyncRecords
    write_json(tmp_path / '.thetaide/logs/clusters/syncs.json', {'cluster': {'last_sync': '2026-11-22T19:00:00Z'}})
    records = SiteSyncRecords(WorkspacePaths(tmp_path))
    recorded = []
    records.recorded.connect(lambda: recorded.append(True))
    # Other files in the state directory are not syncs.
    (tmp_path / '.thetaide/settings.toml').write_text('x = 1\n')
    assert not _wait_for(lambda: recorded, 0.5)
    # A terminal `site sync` records its pull by replacing the state file.
    write_json(tmp_path / '.thetaide/logs/clusters/syncs.json', {'cluster': {'last_sync': '2026-11-22T19:40:00Z'}})
    assert _wait_for(lambda: recorded)
    assert not _wait_for(lambda: len(recorded) > 1, 0.5)
    assert records.check() is False  # a control finishing for the same record reloads nothing more


def test_a_sync_control_and_the_file_notification_reload_once(monkeypatch, tmp_path):
    from frontend.site_sync import SiteSyncRecords
    monkeypatch.setattr(WorkspacePaths, 'for_process', classmethod(lambda cls: cls(tmp_path)))
    monkeypatch.setattr(transfer, 'connections', lambda *_: {})
    records = SiteSyncRecords(WorkspacePaths(tmp_path))
    reloads = []
    records.recorded.connect(lambda: reloads.append(True))
    def sync(root, site, mode, **kwargs):
        write_json(tmp_path / '.thetaide/logs/clusters/syncs.json', {site: {'last_sync': '2026-11-22T19:40:00Z'}})
        return {'last_sync': '2026-11-22T19:40:00Z', 'transferred': 1}
    monkeypatch.setattr(transfer, 'sync', sync)
    control = SiteSyncControl('metrics', run_provider=lambda: {'remote': {'site': 'cluster', 'execution_id': 'e'}})
    control.backend._submit = lambda fn, *, callback: callback(fn(), None)
    control.synced.connect(lambda _: records.check())
    control.refresh_target()
    control.button.click()
    assert reloads == [True]
    assert not _wait_for(lambda: len(reloads) > 1, 0.5)
    control.close()


def test_sync_of_a_split_launch_pulls_every_job(monkeypatch, tmp_path):
    monkeypatch.setattr(WorkspacePaths, 'for_process', classmethod(lambda cls: cls(tmp_path)))
    monkeypatch.setattr(transfer, 'connections', lambda *_: {})
    launch = {'id': 'c' * 32, 'method': 'first', 'method_dir': 'first', 'methods': ['first', 'second']}
    run = {'remote': {'site': 'cluster', 'execution_id': 'first-job', 'launch': launch,
                      'members': [{'execution_id': 'first-job'}, {'execution_id': 'second-job'}]}}
    calls = []
    monkeypatch.setattr(transfer, 'sync', lambda root, site, mode, **kwargs: calls.append(
        (site, mode, kwargs.get('launch'), kwargs.get('execution_id'))) or {'last_sync': 'now'})
    control = SiteSyncControl('metrics', run_provider=lambda: run)
    control.backend._submit = lambda fn, *, callback: callback(fn(), None)
    control.refresh_target()
    control.button.click()
    assert calls == [('cluster', 'results', 'c' * 32, None)]
    control.close()


def test_launch_scoped_transfer_keeps_other_launches(monkeypatch, tmp_path):
    identity = workspace_id(tmp_path)
    other = {'execution_id': 'other', 'state': 'running', 'launch': {'id': 'b' * 32}}
    stale = {'execution_id': 'first', 'state': 'running', 'launch': {'id': 'c' * 32}}
    first = {'execution_id': 'first', 'state': 'completed', 'launch': {'id': 'c' * 32}}
    second = {'execution_id': 'second', 'state': 'running', 'launch': {'id': 'c' * 32}}
    write_json(tmp_path / '.thetaide/logs/clusters/syncs.json', {'cluster': {'executions': [other, stale]}})
    monkeypatch.setattr(transfer, 'connection', lambda *_: {'host': 'cluster', 'remote_root': '/project'})
    monkeypatch.setattr('src.app.sites.catalog.sync_settings', lambda *_: {'clean': True})
    calls = []
    def remote(root, site, command, *args, input=None):
        calls.append((command, args))
        return {'project_id': identity, 'files': [], 'executions': [first, second]}
    monkeypatch.setattr(transfer, 'remote', remote)
    result = transfer.sync(tmp_path, 'cluster', 'results', launch='c' * 32)
    assert calls[0] == ('_index', ('--mode', 'results', '--known', '--launch', 'c' * 32))
    assert result['executions'] == [first, second]
    assert read_json(tmp_path / '.thetaide/logs/clusters/syncs.json')['cluster']['executions'] == [other, first, second]
