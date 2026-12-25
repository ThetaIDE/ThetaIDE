"""Pushes and launches that share one remote project never change what another one submits.

The remote is a local directory: real bundles, activation, locking and submission; no SSH.
"""
import fcntl
import json
import os
import subprocess
import sys

import pytest

from src.app.sites import bundle, transfer
from src.app.sites.maintenance import collect
from src.app.sites.storage import read_json, write_json
from src.app.workspace import WorkspacePaths, workspace_layout
from launch_lock import provide_flock

RECIPE = ('# @package _global_\ndefaults:\n- /experiment/thetaide/cartpole_ppo_reference\n'
          '- override /site: cluster/default\n- _self_\ntotal_timesteps: {steps}\n')


def on_cluster(remote, *command):
    """Run a command the way a login shell in the remote project would, without this process's workspace."""
    environment = {key: value for key, value in os.environ.items() if not key.startswith('THETA_')}
    return subprocess.run(command, cwd=remote, env=environment, capture_output=True, text=True)


@pytest.fixture
def cluster(tmp_path, monkeypatch):
    """A workspace with a cluster site, and its empty remote project."""
    from component_fixtures import install_fixture
    from conftest import build_fixture_workspace
    root, remote = build_fixture_workspace(tmp_path / 'local'), tmp_path / 'remote'
    remote.mkdir()
    monkeypatch.setenv('THETA_WORKSPACE', str(root))
    provide_flock(tmp_path, monkeypatch)
    install_fixture(root, 'batch-scheduler', tmp_path / 'archives')
    transfer.configure(root, 'cluster', 'fake', str(remote), python=sys.executable, scheduler='batch')

    def ssh(config, arguments, **options):
        result = on_cluster(remote, *arguments)
        if result.returncode: raise RuntimeError(result.stderr.strip())
        return result.stdout

    def rsync(arguments, **options):
        kept = [value for value in arguments[1:-2] if not value.startswith('--rsync-path=')]
        shell = kept.index('-e')
        del kept[shell:shell + 2]
        subprocess.run([arguments[0], *kept, arguments[-2], arguments[-1].removeprefix('fake:')], check=True, capture_output=True)

    try:
        transfer.require_local_rsync(transfer.connection(root, 'cluster/default'))
    except ValueError as exc:
        pytest.skip(str(exc))
    monkeypatch.setattr(transfer, 'ssh', ssh)
    monkeypatch.setattr(transfer, 'run_transfer', rsync)
    return root, remote


def push(root, steps):
    (WorkspacePaths(root).experiments / 'thetaide/collide.yaml').write_text(RECIPE.format(steps=steps))
    return transfer.push(root, 'cluster/default', 'thetaide/collide')


def submitted(remote):
    """The bundle digest of every submitted job, oldest first."""
    receipts = sorted((remote / workspace_layout('results', 'sites')).glob('*/submission.json'),
                      key=lambda path: path.stat().st_mtime_ns)
    return [json.loads(path.read_text())['bundle_sha256'] for path in receipts]


def test_each_pushs_command_submits_that_push(cluster):
    root, remote = cluster
    first, second = push(root, 111), push(root, 999)
    assert first['bundle_sha256'] != second['bundle_sha256']
    assert bundle.current(remote)['bundle_sha256'] == second['bundle_sha256']
    # A sync may drop the replaced push's archive; its command builds the archive again from the upload.
    collect(remote, apply=True)
    assert not (remote / transfer.ARCHIVES / (first['bundle_sha256'] + '.zip')).exists()
    for uploaded in (first, second):
        result = on_cluster(remote, 'bash', '-c', uploaded['command'])
        assert result.returncode == 0, result.stderr
    assert submitted(remote) == [first['bundle_sha256'], second['bundle_sha256']]


def test_a_push_waits_for_a_launch_and_its_upload_outlives_activation(cluster, monkeypatch):
    root, remote = cluster
    first = push(root, 111)
    monkeypatch.setattr(transfer, 'LAUNCH_LOCK_SECONDS', 0.2)
    with (remote / transfer.LAUNCH_LOCK).open('a') as launch:
        fcntl.flock(launch, fcntl.LOCK_EX)
        with pytest.raises(RuntimeError, match='Another launch is still submitting. Push again when it has finished.'):
            push(root, 999)
        assert bundle.current(remote)['bundle_sha256'] == first['bundle_sha256']
    monkeypatch.setattr(transfer, 'LAUNCH_LOCK_SECONDS', 60)
    second = push(root, 999)
    assert bundle.current(remote)['bundle_sha256'] == second['bundle_sha256']

    # A sync's cleanup keeps the uploads while their leases last, and the command explains a missing one.
    uploads = lambda: list((remote / transfer.UPLOADS).iterdir())
    collect(remote, apply=True)
    assert len(uploads()) == 3
    for lease in (remote / transfer.UPLOADS).glob('*/.theta-managed.json'):
        write_json(lease, {**read_json(lease), 'expires_at': 0})
    collect(remote, apply=True)
    assert uploads() == []
    result = on_cluster(remote, 'bash', '-c', second['command'])
    assert result.returncode == 1 and result.stderr.strip() == 'This upload has expired. Push again.'
    assert submitted(remote) == []


def test_the_command_reads_the_active_bundle_before_it_freezes_the_config(fixture_workspace, monkeypatch):
    import contextlib

    import run_pipeline
    from src.app.pipeline import launch_config

    paths = WorkspacePaths(fixture_workspace)
    for name, value in paths.process_environment().items(): monkeypatch.setenv(name, value)
    write_json(paths.root / bundle.MANIFEST, {'bundle_sha256': 'launched'})

    @contextlib.contextmanager
    def frozen_config(_paths):
        write_json(paths.root / bundle.MANIFEST, {'bundle_sha256': 'pushed later'})
        yield

    received = []
    monkeypatch.setattr(launch_config, 'frozen_config', frozen_config)
    monkeypatch.setattr(run_pipeline, 'main', lambda paths, argv, *, bundle_sha256: received.append(bundle_sha256))
    monkeypatch.setattr(sys, 'argv', ['theta', 'thetaide/cartpole_ppo_reference'])
    assert run_pipeline.cli() == 0
    assert received == ['launched']
