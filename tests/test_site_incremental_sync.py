"""A sync lists only what the Mac lacks, once, compressed, and frees the site's copy of finished work.

The site side runs in-process through the real site command line; no ssh or rsync runs.
"""
import hashlib
import io
import json
import shutil
import sys
import time
from pathlib import Path

import pytest

from src.app.sites import execution, transfer
from src.app.sites.__main__ import main
from src.app.sites.storage import read_json, results_root, workspace_id, write_json
from src.app.workspace import LAYOUT_VERSION, workspace_layout
from workspace_helpers import workspace


def project(root):
    (root / workspace_layout('config')).mkdir(parents=True)
    (root / workspace_layout('config', 'config.yaml')).write_text('defaults: [{site: local}]\n')
    workspace(root)
    from component_fixtures import install_fixture
    install_fixture(root, 'batch-scheduler', root.parent / (root.name + '-archives'))
    return root


def managed(root, execution_id, *, state='completed', experiment='demo/exp', sealed=True):
    """A managed execution whose publication holds one metrics file and one checkpoint."""
    work = root.parent / (root.name + '-work')
    result_id = 'exp__' + execution_id
    files = []
    for category, relative, data in (('metrics', f'logs/demo/{result_id}/metrics.csv', b'step\n1\n'),
                                     ('checkpoints', f'checkpoints/demo/{result_id}/model.ckpt', b'weights')):
        sha = hashlib.sha256(data + execution_id.encode()).hexdigest()
        source = f'{workspace_layout("results")}/sites/{execution_id}/objects/{sha}'
        (work / source).parent.mkdir(parents=True, exist_ok=True)
        (work / source).write_bytes(data + execution_id.encode())
        files.append({'path': workspace_layout('results') + '/' + relative, 'size': len(data) + 32, 'sha256': sha,
                      'chunks': [{'source': source, 'sha256': sha, 'size': len(data) + 32}], 'category': category})
    write_json(results_root(work) / 'sites' / execution_id / 'publication.json',
               {'schema': 'theta.publication/v1', 'execution_id': execution_id, 'sealed': sealed, 'files': files})
    record = {'schema_version': 1, 'scheduler_component': 'batch', 'tuner_execution': None,
              'execution_id': execution_id, 'project_id': workspace_id(root), 'site': 'cluster',
              'experiment': experiment, 'group': 'demo', 'result_experiment_id': result_id,
              'state': state, 'scheduler_state': state, 'job_id': '1', 'artifacts_finalized': False,
              'execution_policy': {'runtime': 'scratch', 'work_root': str(work)}}
    write_json(execution.receipt_path(root, execution_id), record)
    return work


@pytest.fixture
def site(tmp_path, monkeypatch):
    """A remote project reached through the real site command line, and a local workspace."""
    remote, local = project(tmp_path / 'remote'), tmp_path / 'local'
    local.mkdir()
    write_json(local / workspace_layout('identity'), {'id': workspace_id(remote), 'layout': LAYOUT_VERSION})
    transfer.configure(local, 'cluster', 'fake-cluster', '/unused')
    calls = []

    def ssh(config, argv, *, input=None, log_stdout=True, binary=False):
        command, arguments = argv[3], argv[6:]
        calls.append((command, arguments, input))
        stdin, stdout = sys.stdin, sys.stdout
        sys.stdin = io.StringIO(input.decode() if isinstance(input, bytes) else input or '')
        sys.stdout = io.TextIOWrapper(io.BytesIO(), write_through=True)
        try:
            code = main([command, '--root', str(remote), *arguments])
            output = sys.stdout.buffer.getvalue()
        finally:
            sys.stdin, sys.stdout = stdin, stdout
        if code: raise RuntimeError(f'{command} failed')
        return output if binary else output.decode()

    def pull(args, **kwargs):
        origin = Path(args[-2].split(':', 1)[1])
        names = Path(next(arg.split('=', 1)[1] for arg in args if arg.startswith('--files-from=')))
        for name in names.read_bytes().decode().strip('\0').split('\0'):
            target = Path(args[-1]) / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(origin / name, target)

    monkeypatch.setattr(transfer, 'ssh', ssh)
    monkeypatch.setattr(transfer, 'run_transfer', pull)
    return remote, local, calls


def test_listing_holds_each_manifest_once_and_a_metrics_sync_picks_from_it(site):
    remote, local, calls = site
    managed(remote, 'a' * 32)
    listing = transfer.index(remote, 'metrics')
    assert len(listing['executions'][0]['publication_manifest']['files']) == 2
    assert not any('category' in item for item in listing['files'])
    result = transfer.sync(local, 'cluster', 'metrics')
    assert result['transferred'] == 1 and not result['cleaned']
    assert (local / workspace_layout('results', 'logs/demo') / ('exp__' + 'a' * 32) / 'metrics.csv').is_file()
    assert not read_json(execution.receipt_path(local, 'a' * 32)).get('results_synced_at')
    status = read_json(local / '.thetaide/site_sync.json')['cluster']['executions'][0]
    assert status['publication_manifest']['sealed'] and 'files' not in status['publication_manifest']


def test_results_sync_frees_finished_work_and_lists_it_as_a_stub_after(site):
    remote, local, calls = site
    finished, running = 'a' * 32, 'b' * 32
    work = managed(remote, finished)
    managed(remote, running, state='running', sealed=False)
    result = transfer.sync(local, 'cluster', 'results')
    # A running execution does not hold back cleanup of another execution's own publication.
    assert [item['execution_id'] for item in result['cleaned']] == [finished]
    assert not (results_root(work) / 'sites' / finished).exists()
    assert (results_root(work) / 'sites' / running).exists()
    receipt = read_json(execution.receipt_path(local, finished))
    assert receipt['remote_cleaned_at'] and receipt['results_synced_at']
    assert len(read_json(execution.receipt_path(local, finished).parent / 'artifacts.json')['files']) == 2

    calls.clear()
    again = transfer.sync(local, 'cluster', 'results')
    command, arguments, sent = calls[0]
    assert command == '_index' and '--known' in arguments and json.loads(sent) == [finished]
    assert [record['execution_id'] for record in again['executions']] == [running]
    assert again['transferred'] == 0 and not again['cleaned']
    # The downloaded manifests of the cleaned execution stay intact.
    assert len(read_json(execution.receipt_path(local, finished).parent / 'artifacts.json')['files']) == 2
    assert read_json(execution.receipt_path(local, finished).parent / 'publication.json')['sealed']
    status = read_json(local / '.thetaide/site_sync.json')['cluster']['executions']
    assert [record['execution_id'] for record in status] == [finished, running]
    assert status[0]['remote_cleaned_at'] and status[0]['publication_manifest']['sealed']


def test_a_refused_cleanup_keeps_the_site_copy_and_retries_next_sync(site):
    remote, local, _ = site
    parent, child = 'a' * 32, 'c' * 32
    work = managed(remote, parent)
    managed(remote, child, experiment='demo/other')
    path = execution.receipt_path(remote, child)
    write_json(path, {**read_json(path), 'continuation': {'parent_execution_id': parent}})
    result = transfer.sync(local, 'cluster', 'results', experiment='demo/exp')
    assert [item['execution_id'] for item in result['clean_refused']] == [parent]
    assert 'Continuation' in result['clean_refused'][0]['error']
    assert (results_root(work) / 'sites' / parent).exists()
    assert read_json(execution.receipt_path(local, parent))['results_synced_at']
    write_json(path, {**read_json(path), 'remote_cleaned_at': 'earlier'})
    again = transfer.sync(local, 'cluster', 'results', experiment='demo/exp')
    assert again['executions'] == [] and [item['execution_id'] for item in again['cleaned']] == [parent]


def test_the_site_applies_the_scope_and_skips_known_executions(site):
    remote, _, _ = site
    managed(remote, 'a' * 32)
    managed(remote, 'b' * 32, experiment='demo/other')
    scoped = transfer.index(remote, 'results', experiment='demo/other')
    assert [record['execution_id'] for record in scoped['executions']] == ['b' * 32]
    held = transfer.index(remote, 'results', known=['a' * 32])
    assert held['known'] == [{'execution_id': 'a' * 32}]
    assert [record['execution_id'] for record in held['executions']] == ['b' * 32]


def test_a_cleaned_record_never_overwrites_downloaded_manifests(site):
    remote, local, _ = site
    execution_id = 'a' * 32
    managed(remote, execution_id)
    transfer.sync(local, 'cluster', 'metrics')
    local_receipt = execution.receipt_path(local, execution_id)
    manifests = {name: read_json(local_receipt.parent / name) for name in ('artifacts.json', 'publication.json')}
    path = execution.receipt_path(remote, execution_id)
    write_json(path, {**read_json(path), 'remote_cleaned_at': 'elsewhere'})
    transfer.sync(local, 'cluster', 'metrics')
    assert read_json(local_receipt)['remote_cleaned_at'] == 'elsewhere'
    assert {name: read_json(local_receipt.parent / name) for name in manifests} == manifests


def test_an_outdated_site_asks_for_a_push(tmp_path, monkeypatch):
    write_json(tmp_path / workspace_layout('identity'), {'id': 'x', 'layout': LAYOUT_VERSION})
    monkeypatch.setattr(transfer, 'connection', lambda *_: {'host': 'cluster', 'remote_root': '/project'})
    def remote(*_args, **_kwargs):
        raise RuntimeError('usage: __main__.py _index\n__main__.py: error: unrecognized arguments: --known')
    monkeypatch.setattr(transfer, 'remote', remote)
    with pytest.raises(ValueError, match='predates this sync'):
        transfer.sync(tmp_path, 'cluster', 'results')


def test_the_ledger_keeps_little_and_forgets_executions_held_in_full(site):
    remote, local, _ = site
    finished, running = 'a' * 32, 'b' * 32
    managed(remote, finished)
    managed(remote, running, state='running', sealed=False)
    ledger_path = local / '.thetaide/site_transfers.json'
    transfer.sync(local, 'cluster', 'metrics')
    entries = read_json(ledger_path)
    metrics = next(value for key, value in entries.items() if key.endswith('metrics.csv'))
    # A checksum, a stamp and the execution; an append-only file also keeps its chunk checksums.
    assert set(metrics) == {'sha256', 'execution_id', 'local_stamp', 'chunks'}
    assert set(metrics['chunks'][0]) == {'sha256'}
    transfer.sync(local, 'cluster', 'results')
    entries = read_json(ledger_path)
    assert entries and {value['execution_id'] for value in entries.values()} == {running}
    checkpoint = next(key for key in entries if key.endswith('model.ckpt'))
    assert set(entries[checkpoint]) == {'sha256', 'execution_id', 'local_stamp'}


def test_a_relisted_file_without_a_ledger_entry_is_adopted_when_it_matches(site):
    remote, local, _ = site
    execution_id = 'a' * 32
    managed(remote, execution_id, state='running', sealed=False)
    transfer.sync(local, 'cluster', 'results')
    ledger_path = local / '.thetaide/site_transfers.json'
    write_json(ledger_path, {})
    again = transfer.sync(local, 'cluster', 'results')
    assert again['transferred'] == 0
    assert any(key.endswith('model.ckpt') for key in read_json(ledger_path))


def test_a_sync_drops_file_lists_from_every_profiles_status(site):
    remote, local, _ = site
    managed(remote, 'a' * 32)
    stale = {'execution_id': 'b' * 32, 'publication_manifest': {'sealed': True, 'files': [{'path': 'x'}]}}
    write_json(local / '.thetaide/site_sync.json', {'cluster/other': {'executions': [stale]}})
    transfer.sync(local, 'cluster', 'metrics')
    state = read_json(local / '.thetaide/site_sync.json')
    assert state['cluster/other']['executions'] == [{'execution_id': 'b' * 32, 'publication_manifest': {'sealed': True}}]


def test_a_lease_pins_only_the_publications_its_listing_offered(site):
    remote, local, _ = site
    from src.app.sites.maintenance import active_leases
    finished, running = 'a' * 32, 'b' * 32
    managed(remote, finished)
    managed(remote, running, state='running', sealed=False)
    # A transfer still downloading the running execution, from another machine.
    listing = transfer.index(remote, 'results', known=[finished])
    lease = read_json(results_root(remote) / 'sites/.sync' / listing['generation'] / '.theta-managed.json')
    assert lease['executions'] == [running]
    assert active_leases(remote, running) and not active_leases(remote, finished)
    # A lease from before leases named executions pins every publication.
    write_json(results_root(remote) / 'sites/.sync' / ('c' * 32) / '.theta-managed.json',
               {'project_id': workspace_id(remote), 'expires_at': 4e9})
    assert active_leases(remote, finished)
    (results_root(remote) / 'sites/.sync' / ('c' * 32) / '.theta-managed.json').unlink()
    result = transfer.sync(local, 'cluster', 'results')
    assert [item['execution_id'] for item in result['cleaned']] == [finished]


def test_a_lease_expires_in_minutes_and_names_the_objects_it_offered(site):
    remote, local, _ = site
    from src.app.sites.maintenance import LEASE_SECONDS, leased_objects
    running = 'b' * 32
    work = managed(remote, running, state='running', sealed=False)
    listing = transfer.index(remote, 'results')
    lease = read_json(results_root(remote) / 'sites/.sync' / listing['generation'] / '.theta-managed.json')
    assert lease['expires_at'] - time.time() <= LEASE_SECONDS == 900
    published = {item.name for item in (results_root(work) / 'sites' / running / 'objects').iterdir()}
    assert set(lease['objects'][running]) == published == leased_objects(remote, running)
    transfer.renew(remote, listing['generation'])
    assert read_json(results_root(remote) / 'sites/.sync' / listing['generation'] / '.theta-managed.json')['expires_at'] - time.time() <= 900
    # The next listing removes a lease its sync never released, once it expires.
    write_json(results_root(remote) / 'sites/.sync' / listing['generation'] / '.theta-managed.json', {**lease, 'expires_at': 0})
    transfer.index(remote, 'results')
    assert not (results_root(remote) / 'sites/.sync' / listing['generation']).exists()


def test_a_listing_frees_objects_that_a_dead_publisher_left(site):
    remote, local, _ = site
    failed, running = 'a' * 32, 'b' * 32
    work = managed(remote, failed, state='failed', sealed=False)
    managed(remote, running, state='running', sealed=False)
    garbage = {name: results_root(work) / 'sites' / execution_id / 'objects' / name
               for execution_id, name in ((failed, 'f' * 64), (failed, 'e' * 64), (running, 'd' * 64))}
    for path in garbage.values(): path.write_bytes(b'stale tail')
    # Another machine's transfer offered one stale object of the failed run.
    other = results_root(remote) / 'sites/.sync' / ('c' * 32) / '.theta-managed.json'
    write_json(other, {'project_id': workspace_id(remote), 'expires_at': time.time() + 600,
                       'executions': [failed], 'objects': {failed: ['e' * 64]}})
    transfer.index(remote, 'metrics')
    assert not garbage['f' * 64].exists() and garbage['e' * 64].exists()
    assert garbage['d' * 64].exists(), 'a running publisher collects its own objects'
    files = read_json(results_root(work) / 'sites' / failed / 'publication.json')['files']
    assert all((work / chunk['source']).is_file() for item in files for chunk in item['chunks'])


def test_a_failed_run_is_freed_once_its_partial_results_are_here(site):
    remote, local, _ = site
    failed, study = 'a' * 32, 'b' * 32
    work = managed(remote, failed, state='failed', sealed=False)
    managed(remote, study, state='failed', sealed=False, experiment='demo/study')
    path = execution.receipt_path(remote, study)
    write_json(path, {**read_json(path), 'tuner_execution': {'component': 'search-tuner'}})
    metrics = transfer.sync(local, 'cluster', 'metrics')
    assert not metrics['cleaned'], 'the checkpoint is not downloaded yet'
    result = transfer.sync(local, 'cluster', 'results')
    # A failed study keeps its publication: a continuation reads it.
    assert [item['execution_id'] for item in result['cleaned']] == [failed]
    assert not (results_root(work) / 'sites' / failed).exists() and (results_root(work) / 'sites' / study).exists()
    assert (local / workspace_layout('results', 'checkpoints/demo') / ('exp__' + failed) / 'model.ckpt').is_file()
    assert read_json(execution.receipt_path(local, failed))['remote_cleaned_at']
