"""Exercise project pushes with real local rsync, replacing only the SSH transport."""
import json
import os
import shlex
import subprocess
from pathlib import Path

import pytest

from src.app.sites import transfer
from src.app.sites.bundle import extract
from bundle_fixtures import fake_bundles
from src.app.workspace import workspace_layout
from workspace_helpers import workspace


def remote_project(tmp_path, monkeypatch):
    """A local project, a remote directory, and push transport that uses real rsync without SSH."""
    local, remote = workspace(tmp_path / 'local'), tmp_path / 'remote'
    remote.mkdir()
    (local / 'src/app').mkdir(parents=True)
    component = local / 'src/app/component.py'
    component.write_text('version = 1\n')
    yaml = local / workspace_layout('profiles', 'group/run.yaml')
    yaml.parent.mkdir(parents=True)
    yaml.write_text('seed: 1\n')
    (local / 'run_pipeline.py').write_text('# launcher\n')
    config = {'host': 'fake', 'remote_root': str(remote), 'python': 'python3'}
    monkeypatch.setattr(transfer, 'connection', lambda *_: config)
    try:
        executable = transfer.require_local_rsync(config)
    except ValueError as exc:
        pytest.skip(str(exc))
    batches = []

    def ssh(_config, arguments, **kwargs):
        if '_activate' in arguments:
            source = Path(arguments[arguments.index('--source') + 1])
            return json.dumps(transfer.activate(remote, source, keep_upload='--keep-upload' in arguments))
        if arguments[:2] == ['bash', '-c']:
            return subprocess.run(arguments, cwd=remote, capture_output=True, text=True, check=True).stdout
        assert arguments[:2] == ['mkdir', '-p']
        Path(arguments[2]).mkdir(parents=True)
        return ''

    def rsync(arguments, **kwargs):
        # Keep the real checksums/files list/link-dest behavior; replace SSH with
        # a local destination so the test never needs credentials or a server.
        assert '--checksum' in arguments
        listing = Path(next(arg.split('=', 1)[1] for arg in arguments if arg.startswith('--files-from=')))
        assert b'.thetaide/source.zip\0' not in listing.read_bytes()
        command = [executable, '--itemize-changes']
        i = 1
        while i < len(arguments) - 2:
            arg = arguments[i]
            if arg == '-e':
                i += 2
                continue
            if not arg.startswith('--rsync-path='):
                command.append(arg)
            i += 1
        command.extend([arguments[-2], arguments[-1].removeprefix('fake:')])
        result = subprocess.run(command, capture_output=True, text=True, check=True)
        batches.append([line.split(' ', 1)[1] for line in result.stdout.splitlines() if line.startswith('>f')])

    monkeypatch.setattr(transfer, 'ssh', ssh)
    monkeypatch.setattr(transfer, 'run_transfer', rsync)
    return local, remote, batches


def test_push_transfers_only_changed_files_and_retains_pinned_archives(tmp_path, monkeypatch):
    local, remote, batches = remote_project(tmp_path, monkeypatch)
    component, yaml = local / 'src/app/component.py', local / workspace_layout('profiles', 'group/run.yaml')
    from omegaconf import OmegaConf
    fake_bundles(monkeypatch, OmegaConf.create({'site': {'name': 'cluster', 'scheduler': 'batch'}}))
    push = lambda: transfer.push(local, 'cluster', 'group/run')
    first = push()
    original_inode = (remote / 'src/app/component.py').stat().st_ino
    # Even same-size edits with an unchanged mtime must upload.
    stamp = yaml.stat()
    yaml.write_text('seed: 2\n')
    os.utime(yaml, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
    second = push()
    payloads = lambda batch: [name for name in batch if not name.startswith('.theta')]
    assert payloads(batches[1]) == [workspace_layout('profiles', 'group/run.yaml')]
    assert (remote / 'src/app/component.py').stat().st_ino == original_inode
    assert (remote / workspace_layout('profiles', 'group/run.yaml')).read_text() == 'seed: 2\n'
    push()
    assert payloads(batches[2]) == []
    component.write_text('version = 2\n')
    push()
    assert payloads(batches[3]) == ['src/app/component.py']
    component.unlink()
    push()
    assert not (remote / 'src/app/component.py').exists()
    # Bundle archives still reproduce old and new experiments independently.
    for result, seed in [(first, 'seed: 1\n'), (second, 'seed: 2\n')]:
        destination = tmp_path / result['bundle_sha256']
        extract(remote / '.thetaide/bundles' / (result['bundle_sha256'] + '.zip'), destination)
        assert (destination / workspace_layout('profiles', 'group/run.yaml')).read_text() == seed
        assert (destination / 'src/app/component.py').read_text() == 'version = 1\n'

    yaml.write_text('seed: 3\n')
    staged = transfer.push(local, 'cluster', 'group/run', defer_activation=True)
    assert (remote / workspace_layout('profiles', 'group/run.yaml')).read_text() == 'seed: 2\n'
    assert payloads(batches[-1]) == [workspace_layout('profiles', 'group/run.yaml')]
    staged = transfer.push(local, 'cluster', 'group/run', defer_activation=True)
    assert (remote / workspace_layout('profiles', 'group/run.yaml')).read_text() == 'seed: 2\n'
    assert payloads(batches[-1]) == []
    activation, experiment = staged['compute_command'].split(' && exec ')
    executable, launcher, namespace, action, _, root, _, source, _, digest = shlex.split(activation)
    assert (executable, namespace, action) == ('python3', 'site', '_activate')
    assert Path(launcher) == Path(source) / 'run_pipeline.py'
    assert shlex.split(experiment) == ['python3', 'run_pipeline.py', 'group/run']
    assert digest == staged['bundle_sha256']
    with pytest.raises(ValueError, match='Staged bundle changed'):
        transfer.activate(root, source, bundle_sha256=first['bundle_sha256'])
    assert (remote / workspace_layout('profiles', 'group/run.yaml')).read_text() == 'seed: 2\n'
    transfer.activate(root, source, bundle_sha256=digest)
    assert (remote / workspace_layout('profiles', 'group/run.yaml')).read_text() == 'seed: 3\n'


def test_push_uploads_the_inputs_the_site_declares_and_no_other_dataset(tmp_path, monkeypatch):
    local, remote, _ = remote_project(tmp_path, monkeypatch)
    pool = local / workspace_layout('datasets', 'pool')
    (pool / 'chunks').mkdir(parents=True)
    (pool / 'manifest.json').write_text('{}')
    (pool / 'chunks/chunk_0.npz').write_bytes(b'rows')
    (local / workspace_layout('datasets', 'other.npz')).write_bytes(b'unrelated')
    from omegaconf import OmegaConf
    inputs = [{'source': workspace_layout('datasets', 'pool'), 'target': workspace_layout('datasets', 'pool')}]
    fake_bundles(monkeypatch, OmegaConf.create({'site': {'name': 'cluster', 'scheduler': 'batch',
                                                         'execution': {'inputs': inputs}}}))
    transfer.push(local, 'cluster', 'group/run')
    assert (remote / workspace_layout('datasets', 'pool/chunks/chunk_0.npz')).read_bytes() == b'rows'
    assert (remote / workspace_layout('datasets', 'pool/manifest.json')).is_file()
    assert not (remote / workspace_layout('datasets', 'other.npz')).exists()
    inputs[0]['source'] = workspace_layout('datasets', 'missing')
    fake_bundles(monkeypatch, OmegaConf.create({'site': {'name': 'cluster', 'scheduler': 'batch',
                                                         'execution': {'inputs': inputs}}}))
    with pytest.raises(ValueError, match=f"Declared site input {workspace_layout('datasets', 'missing')} does not exist"):
        transfer.push(local, 'cluster', 'group/run')


@pytest.mark.parametrize('chosen, expected', [
    (None, 'python3'),
    ('envs/recipe/bin/python3', '{remote}/envs/recipe/bin/python3'),
    ('/opt/recipe/bin/python3', '/opt/recipe/bin/python3'),
])
def test_a_recipe_chooses_the_interpreter_that_submits_it(tmp_path, monkeypatch, chosen, expected):
    local, remote, _ = remote_project(tmp_path, monkeypatch)
    from omegaconf import OmegaConf
    fake_bundles(monkeypatch, OmegaConf.create({'site': {
        'name': 'cluster', 'scheduler': 'batch', 'connection': {'python': chosen}}}))
    uploaded = transfer.push(local, 'cluster', 'group/run', defer_activation=True)
    activate, submit = uploaded['compute_command'].split(' && exec ')
    assert [shlex.split(command)[0] for command in (activate, submit)] == [expected.format(remote=remote)] * 2
