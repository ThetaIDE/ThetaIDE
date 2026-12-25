"""A cluster package is shareable: one person's settings stay in their own copy of `_user.yaml`."""
import json
import os
import subprocess
import zipfile

import pytest
import yaml

from component_fixtures import install_fixture
from src.app.services.component_exporter import ComponentExporter, ComponentExportOptions
from src.app.sites import transfer
from src.app.sites.catalog import create, load, sync_settings
from src.app.sites.transport import ssh_arguments
from src.app.workspace import WorkspacePaths, workspace_layout

MINE = {'user': 'jdoe7', 'identity_file': '~/.ssh/lab_key'}


@pytest.fixture
def cluster(tmp_path):
    paths = WorkspacePaths(tmp_path)
    create(tmp_path, 'cluster', {'scheduler': 'batch', 'resources': {'cores': 4}}, {'gpu': {'resources': {'gpus': 1}}})
    transfer.configure(tmp_path, 'cluster', 'login.example.edu', '/home/jdoe7/theta', **MINE)
    return paths


def export(paths, output, package='cluster-site'):
    return ComponentExporter(paths).export(package, ComponentExportOptions(output_path=output))


def test_configure_keeps_personal_values_out_of_the_package(cluster):
    package = cluster.components / 'cluster'
    text = ''.join(path.read_text() for path in package.rglob('*') if path.is_file())
    assert 'jdoe7' not in text and 'lab_key' not in text
    assert 'login.example.edu' in (package / 'configs/site/cluster/_defaults.yaml').read_text()
    mine = cluster.profiles / 'site/cluster/_user.yaml'
    assert yaml.safe_load(mine.read_text())['connection']['user'] == 'jdoe7'
    assert mine.stat().st_mode & 0o077 == 0
    for site in ('cluster', 'cluster/gpu'):  # every profile of the cluster reads both layers
        connection = transfer.connection(cluster.root, site)
        assert (connection['host'], connection['remote_root'], connection['user']) == (
            'login.example.edu', '/home/jdoe7/theta', 'jdoe7')


def test_your_settings_win_over_the_clusters(cluster):
    mine = cluster.profiles / 'site/cluster/_user.yaml'
    mine.write_text(mine.read_text() + 'resources:\n  account: lab42\n  cores: 8\n')
    assert load(cluster, 'cluster')['resources'] == {'cores': 8, 'account': 'lab42'}


def test_ssh_uses_your_identity_and_the_packages_config(cluster):
    arguments = ssh_arguments(cluster.root, transfer.connection(cluster.root, 'cluster'))
    assert arguments[1:3] == ['-F', str(cluster.components / 'cluster/ssh_config')]
    (cluster.components / 'cluster/ssh_config').write_text('Host *\n  ServerAliveInterval 7\n')
    resolved = subprocess.run([*arguments, '-G', 'login.example.edu'], capture_output=True, text=True).stdout.splitlines()
    assert {'user jdoe7', 'identityfile ~/.ssh/lab_key', 'serveraliveinterval 7'} <= set(resolved)


def test_an_exported_cluster_installs_for_someone_else(cluster, tmp_path):
    script = cluster.components / 'cluster/helper.sh'
    script.write_text('#!/bin/sh\n')
    script.chmod(0o755)
    manifest = cluster.components / 'cluster/.theta_component.json'
    data = json.loads(manifest.read_text())
    data['payload']['resources'].append('helper.sh')
    manifest.write_text(json.dumps(data))
    result = export(cluster, tmp_path / 'cluster.zip')
    assert result.success, result.error
    with zipfile.ZipFile(result.export_path) as archive:
        assert not any(b'jdoe7' in archive.read(name) or b'lab_key' in archive.read(name) for name in archive.namelist())

    from src.app.components.__main__ import main
    other = tmp_path / 'other'
    from src.app.workspace import create_identity
    create_identity(other)
    assert main(['--root', str(other), 'install', str(result.export_path), '--no-dependencies']) == 0
    with pytest.raises(ValueError, match='theta site configure cluster with --remote-root'):
        transfer.connection(other, 'cluster')
    transfer.configure(other, 'cluster', remote_root='/home/asmith/theta', user='asmith')
    connection = transfer.connection(other, 'cluster/gpu')
    assert (connection['host'], connection['user']) == ('login.example.edu', 'asmith')
    config = ssh_arguments(other, connection)[2]
    assert os.path.isfile(config) and os.access(os.path.join(os.path.dirname(config), 'helper.sh'), os.X_OK)


@pytest.mark.parametrize('file, text, where', [
    ('configs/site/cluster/_defaults.yaml', '# jdoe7 set this up\n', 'connection.user on line'),
    ('ssh_config', 'IdentityFile ~/.ssh/lab_key\n', 'connection.identity_file on line'),
    ('configs/site/cluster/_user.yaml', 'mail_user: someone@example.edu\n', 'mail_user is set in'),
])
def test_export_refuses_personal_information(cluster, tmp_path, file, text, where):
    path = cluster.components / 'cluster' / file
    path.write_text(path.read_text().replace('mail_user: null\n', '') + text)
    result = export(cluster, tmp_path / 'cluster.zip')
    assert not result.success and where in result.error
    assert not (tmp_path / 'cluster.zip').exists()


def test_a_copied_package_starts_without_your_settings(cluster):
    from src.app.components.forking import fork_package
    fork_package(cluster, 'cluster-site', 'second')
    copied = ''.join(p.read_text() for p in (cluster.components / 'second').rglob('*') if p.is_file())
    assert 'jdoe7' not in copied and 'package://second/ssh_config' in copied


def test_an_installed_site_takes_settings_without_copying_the_clusters(tmp_path):
    paths = WorkspacePaths(tmp_path)
    install_fixture(paths, 'template-site', tmp_path / 'archives')
    transfer.configure(tmp_path, 'lattice', 'login', '/home/jdoe7/theta', user='jdoe7')
    assert [p.name for p in (paths.profiles / 'site/lattice').iterdir()] == ['_user.yaml']


def test_a_new_site_needs_an_address_and_a_folder(tmp_path):
    with pytest.raises(ValueError, match='--host and --remote-root'):
        transfer.configure(tmp_path, 'cluster', user='jdoe7')
    assert not (tmp_path / workspace_layout('components', 'cluster')).exists()


def test_sync_settings(cluster, monkeypatch):
    assert sync_settings(cluster.root, 'cluster') == {'mode': 'metrics', 'diagnostics': False, 'clean': True}
    mine = cluster.profiles / 'site/cluster/_user.yaml'
    original = yaml.safe_load(mine.read_text())
    def choose(**sync):
        mine.write_text(yaml.safe_dump({**original, 'sync': sync}))
    choose(mode='results', clean=False)
    calls = []
    monkeypatch.setattr(transfer, '_sync', lambda root, site, config, mode, **options: calls.append((mode, options)) or {'last_sync': 'now'})
    monkeypatch.setattr('src.app.sites.detached.reconcile', lambda *a: {})
    from src.app.sites.__main__ import main
    assert main(['sync', 'cluster', '--root', str(cluster.root)]) == 0
    assert main(['sync', 'cluster', '--root', str(cluster.root), '--mode', 'metrics', '--diagnostics']) == 0
    assert [(mode, options['clean'], options['diagnostics']) for mode, options in calls] == [
        ('results', False, False), ('metrics', False, True)]
    for wrong, message in (({'clean': 'no'}, 'sync.clean'), ({'mode': 'all'}, 'sync.mode'), ({'delete': True}, 'Unknown sync')):
        choose(**wrong)
        with pytest.raises(ValueError, match=message):
            sync_settings(cluster.root, 'cluster')


def test_a_new_workspace_keeps_your_settings_out_of_git(tmp_path):
    from src.app.workspace_setup import init
    root = init(tmp_path / 'workspace')
    subprocess.run(['git', 'init', '-q', str(root)], check=True)
    ignored = subprocess.run(['git', '-C', str(root), 'check-ignore', workspace_layout('profiles', 'site/arc/_user.yaml')],
                             capture_output=True, text=True)
    assert ignored.returncode == 0
