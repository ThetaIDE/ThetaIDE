import json
from pathlib import Path
import os
import shutil
import subprocess
import sys
import uuid

from src.app.sites import detached, transfer
from src.app.sites.catalog import defaults_path
from src.app.sites.storage import read_json
from src.app.workspace import WorkspacePaths
from conftest import build_fixture_workspace
from component_fixtures import install_fixture
from src.app.workspace import workspace_layout


def test_snapshot_batch_receipts_and_incremental_upload(tmp_path, monkeypatch):
    root = build_fixture_workspace(tmp_path / 'local')
    remote = tmp_path / 'remote'
    remote.mkdir()
    monkeypatch.setenv('THETA_WORKSPACE', str(root))
    install_fixture(root, 'batch-scheduler', tmp_path / 'archives')
    transfer.configure(root, 'cluster', 'fake', str(remote), python=sys.executable, scheduler='batch')
    with defaults_path(root, 'cluster').open('a') as profile:
        profile.write('auto_submit: true\nsubmission_shell: [sbatch, --wait]\n')
    paths = WorkspacePaths(root)
    recipe = paths.experiments / 'thetaide/detached.yaml'
    base = '# @package _global_\ndefaults:\n- /experiment/thetaide/cartpole_ppo_reference\n- override /site: cluster/default\n- _self_\n'
    # The second recipe submits with its own interpreter instead of the site profile's.
    used = tmp_path / 'recipe-python-used'
    recipe_python = tmp_path / 'recipe-python'
    recipe_python.write_text(f'#!/bin/sh\necho used >> "{used}"\nexec "{sys.executable}" "$@"\n')
    recipe_python.chmod(0o700)
    choices = {'first': '', 'second': f'site:\n  connection:\n    python: {recipe_python}\n'}
    directories = []
    for value, choice in choices.items():
        recipe.write_text(base + choice + 'experiment_id: ' + value + '\n')
        directory = paths.jobs / 'site-launch' / uuid.uuid4().hex
        detached.freeze(root, directory, 'cluster/default', 'thetaide/detached')
        detached.status(directory, 'queued', site='cluster/default')
        directories.append(directory)
    recipe.write_text('broken: [')
    sbatch = tmp_path / 'sbatch'
    sbatch.write_text('#!/bin/sh\necho "42;test"\n')
    sbatch.chmod(0o700)
    monkeypatch.setenv('PATH', str(tmp_path) + os.pathsep + os.environ['PATH'])
    submissions = []
    uploads = []
    def ssh(config, args, **kwargs):
        if '--enqueue' in args:
            submissions.append(args[args.index('--enqueue') + 1:])

        return subprocess.run(args, cwd=remote, check=True, capture_output=True, text=True).stdout

    def rsync(args):
        source = Path(args[-2])
        target = Path(args[-1].split(':', 1)[1])
        uploads.append(len(list((source / 'objects').iterdir())))
        # Simulate a warm remote object store with one previously uploaded blob.
        prior = next((source / 'objects').iterdir())
        cached = target / 'objects' / prior.name
        cached.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(prior, cached)
        command = [args[0], *args[1:args.index('-e') - 1], '--itemize-changes', str(source) + '/', str(target) + '/']
        copied = subprocess.run(command, check=True, capture_output=True, text=True).stdout
        assert prior.name not in copied and 'batch.json' in copied

    monkeypatch.setattr(transfer, 'ssh', ssh)
    monkeypatch.setattr(transfer, 'run_transfer', rsync)
    monkeypatch.setattr(transfer, 'require_local_rsync', lambda _: True)
    detached.stage_batch(root, directories)
    records = [read_json(d / 'status.json') for d in directories]
    assert all(r['state'] == 'accepted' for r in records), records
    assert len(submissions) == len(uploads) == 1
    assert '--parsable' in submissions[0] and '--wait' not in submissions[0]
    batch = remote / records[0]['remote_batch']
    items = read_json(batch / 'batch.json')
    assert uploads[0] < sum(len(item['manifest']['files']) for item in items)
    for item, value in zip(items, ('first', 'second')):
        sha = item['manifest']['files'][recipe.relative_to(root).as_posix()]
        assert (batch.parent / 'objects' / sha).read_text().endswith(value + '\n')

    from src.app.sites import submission_batch
    real_run = subprocess.run
    def run(args, **kwargs):
        env = dict(kwargs.pop('env', os.environ))
        for key in ('THETA_WORKSPACE', 'THETA_DATA_DIR'):
            env.pop(key, None)
        if env.get('THETA_SUBMISSION_TICKET') == directories[0].name:
            raise RuntimeError('test rejection')
        return real_run(args, env=env, **kwargs)
    monkeypatch.chdir(remote)
    monkeypatch.setattr(subprocess, 'run', run)
    submission_batch.submit(batch, sys.executable)
    monkeypatch.setattr(subprocess, 'run', real_run)
    detached.reconcile(root, 'cluster/default')
    assert read_json(directories[0] / 'status.json')['error'] == 'test rejection'
    assert read_json(directories[1] / 'status.json')['job_ids'] == ['1']
    assert used.read_text().splitlines() == ['used'] * 2  # activation and submission, for the second recipe only
    before = (paths.jobs / (directories[1].name + '.log')).read_bytes()
    detached.reconcile(root, 'cluster/default')
    assert (paths.jobs / (directories[1].name + '.log')).read_bytes() == before


def test_cli_detaches_from_runner_during_upload_and_reports_failure(tmp_path, monkeypatch):
    import time

    root = build_fixture_workspace(tmp_path / 'cli')
    install_fixture(root, 'batch-scheduler', tmp_path / 'archives')
    transfer.configure(root, 'cluster', 'fake', '/tmp/unused', scheduler='batch')
    script = tmp_path / 'reject-rsync'
    marker = tmp_path / 'upload-attempted'
    release = tmp_path / 'finish-upload'
    script.write_text(f'#!/bin/sh\ntouch "{marker}"\nwhile [ ! -f "{release}" ]; do sleep .1; done\nexit 1\n')
    script.chmod(0o700)
    from src.app.sites.catalog import configure
    configure(root, 'cluster', {'rsync_executable': str(script)})
    with defaults_path(root, 'cluster').open('a') as profile:
        profile.write('auto_submit: true\nsubmission_shell: [sbatch, --wait]\n')
    monkeypatch.setenv('THETA_WORKSPACE', str(root))
    args = [sys.executable, '-m', 'src.app.sites', 'launch', 'cluster/default', '--root', str(root),
            '--experiment', 'thetaide/missing', '--experiment', 'thetaide/cartpole_ppo_reference', '--override', 'site=cluster/default', '--detach']
    result = subprocess.run(args, check=True, capture_output=True, text=True, timeout=35)
    invalid, ticket = json.loads(result.stdout)
    record = Path(ticket['status'])
    deadline = time.monotonic() + 35
    while not marker.exists() and time.monotonic() < deadline:
        assert read_json(record)['state'] != 'failed', read_json(record)
        time.sleep(.1)
    assert marker.exists()
    assert read_json(invalid['status'])['state'] == 'failed'
    assert Path(ticket['log']).is_file()
    release.touch()
    while read_json(record)['state'] != 'failed' and time.monotonic() < deadline:
        time.sleep(.1)
    status = subprocess.run([sys.executable, '-m', 'src.app.sites', 'status', '--root', str(root),
                             'cluster/default', '--ticket', ticket['ticket']], check=True, capture_output=True, text=True)
    assert 'requires rsync' in json.loads(status.stdout)['error']


def test_explicit_status_recovers_partial_ids_after_outer_timeout(tmp_path, monkeypatch):
    from src.app.sites.submission_batch import receipts
    from src.app.sites.storage import write_json
    batch = tmp_path / 'batch'
    ticket = uuid.uuid4().hex
    write_json(batch / 'admission.json', dict(state='accepted', submission_job_id='81'))
    write_json(batch / 'layout.json', {'site_records': workspace_layout('results', 'sites')})
    write_json(tmp_path / workspace_layout('results', 'sites/child/submission.json'),
               dict(launch={'id': ticket}, job_id='83'))
    monkeypatch.chdir(tmp_path)
    calls = []

    def accounting(args, **kwargs):
        calls.append(args)
        return subprocess.CompletedProcess(args, 0, '81|TIMEOUT\n', '')

    monkeypatch.setattr(subprocess, 'run', accounting)
    record = receipts(batch, [ticket])[ticket]
    assert len(calls) == 1
    assert record['state'] == 'failed' and record['job_ids'] == ['83']


def test_panel_reports_terminal_receipt_once_across_restart(tmp_path):
    from types import SimpleNamespace
    from unittest.mock import Mock
    from frontend.monitor.panel import MonitorPanel
    ticket = uuid.uuid4().hex
    directory = tmp_path / 'site-launch' / ticket
    directory.mkdir(parents=True)
    job = dict(job_id=ticket, status='completed', experiment='study/run', request=dict(site_ticket=True))
    manager = SimpleNamespace(jobs={ticket: job}, jobs_dir=tmp_path, queue_state=lambda: {'finished': [job]})
    host = SimpleNamespace(jobs=manager, runs=[])
    panel = SimpleNamespace(host=host, _seen_site_tickets=set(), queue_button=Mock(),
                            queue_preview=Mock(), queue_overlay=Mock())
    panel.queue_overlay.isVisible.return_value = False
    panel.unread_site_tickets = lambda: MonitorPanel.unread_site_tickets(panel)
    MonitorPanel._queue_changed(panel, {})
    panel.queue_button.setText.assert_called_with('Queue (1 new)')
    MonitorPanel._refresh_queue_overlay(panel)
    panel._seen_site_tickets.clear()
    MonitorPanel._queue_changed(panel, {})
    panel.queue_button.setText.assert_called_with('Queue')
    assert (directory / 'seen').exists()


def test_gui_run_and_queue_use_the_runner(tmp_path):
    from types import SimpleNamespace
    from unittest.mock import Mock
    from frontend.site_launch import launch

    install_fixture(tmp_path, 'batch-scheduler', tmp_path.parent / (tmp_path.name + '-archives'))
    transfer.configure(tmp_path, 'cluster', 'fake', '/cluster/project', scheduler='batch')
    config = dict(name='cluster', scheduler='batch', connection=dict(host='fake', remote_root='/cluster/project'),
                  auto_submit=True, submission_shell=['timeout', '15m', 'sbatch', '--wait'])
    window = SimpleNamespace(workspace_paths=WorkspacePaths(tmp_path), jobs=Mock(), compose_valid=True,
                             composed_config={'site': config}, current_experiment='group/run')
    launch(window)
    launch(window, queue_only=True, overrides=['seed=2'])
    run, queued = window.jobs.submit_command.call_args_list
    assert run.args == ('site_launch', 'cluster', 'group/run', [])
    assert run.kwargs['start'] is True
    assert queued.args == ('site_launch', 'cluster', 'group/run', ['seed=2'])
    assert queued.kwargs['start'] is False
