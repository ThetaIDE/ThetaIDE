"""Cluster contracts tested with local files and fake scheduler/transfer commands only."""
import json
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from omegaconf import OmegaConf

from src.app.sites import profiles, scheduler
from src.app.sites import execution, transfer
from src.app.sites import bundle
from bundle_fixtures import fake_selection
from src.app.sites.storage import digest, read_json, safe_path, workspace_id, write_json
from src.app.workspace import LAYOUT_VERSION, WorkspacePaths
from src.app.workspace import workspace_layout
from workspace_helpers import workspace


@pytest.fixture(autouse=True)
def no_ssh(monkeypatch):
    original = subprocess.run
    def guarded(args, *a, **kw):
        assert args[0] not in ('ssh', 'rsync'), 'Test attempted a real remote command'
        return original(args, *a, **kw)
    monkeypatch.setattr(subprocess, 'run', guarded)


def test_one_batch_job_per_enabled_method(tmp_path, monkeypatch):
    from src.app.pipeline.config import parse_methods_dict, select_site_method
    from src.app.sites import scheduler_api

    cfg = OmegaConf.create({
        "one_job_per_method": True, "group": "demo", "experiment_id": "exp",
        "methods": {"params": {"gamma": .98}, "first method": {"model": "dnn"},
                    "disabled": {"enabled": False, "model": "dnn"}, "second": {"model": "dnn"}},
    })
    recipe = tmp_path / workspace_layout("experiments", "demo/exp.yaml")
    recipe.parent.mkdir(parents=True)
    recipe.write_text("methods: {}\n")
    submitted, launches = [], []

    def submit_child(root, experiment, args, child, *, launch):
        flag, name = args[-1].split("=", 1)
        assert flag == "++theta_site_method" and args[0] == "seed=73"
        name = json.loads(name)
        recomposed = cfg.copy()
        select_site_method(recomposed, name)
        assert list(parse_methods_dict(child)) == list(parse_methods_dict(recomposed)) == [name]
        assert child.methods.params.gamma == .98
        submitted.append(name)
        launches.append(launch)
        return {"job_id": str(len(submitted))}

    monkeypatch.setattr(scheduler_api, "get_scheduler", lambda **_: SimpleNamespace(submit=submit_child))
    assert execution.submit(tmp_path, "demo/exp", ["seed=73"], cfg) == [{"job_id": "1"}, {"job_id": "2"}]
    assert submitted == ["first method", "second"]
    assert list(cfg.methods) == ["params", "first method", "disabled", "second"]
    # One launch: every job names the same result folder and owns its own method folder there.
    launch_id = launches[0]["id"]
    assert [launch["id"] for launch in launches] == [launch_id, launch_id]
    assert [launch["method_dir"] for launch in launches] == ["first method", "second"]
    assert all(launch["methods"] == ["first method", "second"] for launch in launches)
    # The launch's recipe and full configuration are saved there once, at submission.
    folder = tmp_path / workspace_layout("results", "logs/demo/exp") / launch_id
    assert (folder / "experiment.yaml").read_text() == "methods: {}\n"
    saved = OmegaConf.load(folder / "config.yaml")
    assert saved.experiment_id == f"exp/{launch_id}" and list(saved.methods) == list(cfg.methods)


def test_single_job_launch_names_its_result_folder(tmp_path, monkeypatch):
    from src.app.sites import scheduler_api

    cfg = OmegaConf.create({"group": "demo", "experiment_id": "exp", "methods": {"only": {"model": "dnn"}}})
    received = []
    monkeypatch.setattr(scheduler_api, "get_scheduler", lambda **_: SimpleNamespace(
        submit=lambda root, experiment, args, child, *, launch: received.append(launch) or {"job_id": "1"}))
    assert execution.submit(tmp_path, "demo/exp", [], cfg) == {"job_id": "1"}
    assert list(received[0]) == ["id"] and len(received[0]["id"]) == 32
    assert not (tmp_path / workspace_layout("results")).exists()


def test_a_launch_submits_every_job_from_the_bundle_it_started_with(tmp_path, monkeypatch):
    from src.app.sites import scheduler_api

    def activate(sha):
        write_json(tmp_path / bundle.MANIFEST, {"bundle_sha256": sha})

    cfg = OmegaConf.create({"one_job_per_method": True, "group": "demo", "experiment_id": "exp",
                            "methods": {"first": {"model": "dnn"}, "second": {"model": "dnn"}}})
    recipe = tmp_path / workspace_layout("experiments", "demo/exp.yaml")
    recipe.parent.mkdir(parents=True)
    recipe.write_text("methods: {}\n")
    submitted = []

    def submit_job(root, experiment, args, child, *, launch):
        submitted.append(launch["method"])
        return {"job_id": str(len(submitted))}

    def submit_then_push(*args, **kwargs):
        record = submit_job(*args, **kwargs)
        activate("pushed later")
        return record

    def push_then_submit(root, *args, **kwargs):
        activate("pushed later")  # After the host's own check, before the scheduler reads the bundle.
        execution.current_bundle(root)
        return submit_job(root, *args, **kwargs)

    scheduler = SimpleNamespace(submit=submit_then_push)
    monkeypatch.setattr(scheduler_api, "get_scheduler", lambda **_: scheduler)
    replaced = "Another push replaced the uploaded bundle during this launch"
    activate("launched")
    with pytest.raises(ValueError, match=f"'second'. Submitted jobs: 1. {replaced}"):
        execution.submit(tmp_path, "demo/exp", [], cfg)
    assert submitted == ["first"]
    # The bundle was replaced between the launch reading its digest and its first job.
    with pytest.raises(ValueError, match=f"'first'. Submitted jobs: none confirmed. {replaced}"):
        execution.submit(tmp_path, "demo/exp", [], cfg, bundle_sha256="launched")
    scheduler.submit = push_then_submit
    activate("launched")
    with pytest.raises(ValueError, match=f"'first'. Submitted jobs: none confirmed. {replaced}"):
        execution.submit(tmp_path, "demo/exp", [], cfg)
    assert submitted == ["first"]
    # The check ends with the launch.
    assert execution.current_bundle(tmp_path) == {"bundle_sha256": "pushed later"}


def test_scheduler_owns_method_split_validation(tmp_path):
    from src.app.pipeline.exceptions import ConfigurationError

    cfg = OmegaConf.create({"one_job_per_method": True, "site": {"interactive_allocation": {}},
                            "methods": {"first": {"model": "dnn"}, "second": {"model": "dnn"}}})
    paths = WorkspacePaths(tmp_path)
    assert execution.methods_for_split(cfg, paths=paths, scheduler=SimpleNamespace()) == ("first", "second")

    def reject_split(config):
        assert config is cfg
        raise ConfigurationError("fixture declines split")

    with pytest.raises(ConfigurationError, match="fixture declines split"):
        execution.methods_for_split(cfg, paths=paths, scheduler=SimpleNamespace(validate_method_split=reject_split))


def test_incremental_sync_includes_declared_submission_files(tmp_path):
    value, _, _ = record(tmp_path, state='running')
    receipt = execution.receipt_path(tmp_path, value['execution_id'])
    (receipt.parent / 'job.batch').write_text('submission script\n')
    (receipt.parent / 'unlisted.batch').write_text('other attachment\n')
    value['submission_files'] = ['job.batch']
    write_json(receipt, value)
    listing = transfer.index(tmp_path, 'metrics')
    names = {Path(item['path']).name for item in listing['files']}
    assert 'job.batch' in names
    assert 'unlisted.batch' not in names
    transfer.release(tmp_path, listing['generation'])


def test_managed_sync_previews_provider_named_logs(tmp_path):
    value, _, _ = record(tmp_path, state='running')
    receipt = execution.receipt_path(tmp_path, value['execution_id'])
    value['execution_policy'] = {'work_root': str(tmp_path / 'work')}
    write_json(receipt, value)
    payload = b'prefix' + b'a' * 65536
    (receipt.parent / 'queue-output.txt').write_bytes(payload)
    listing = transfer.index(tmp_path, 'metrics')
    preview, = listing['executions'][0]['scheduler_log_previews']
    assert preview['truncated_bytes'] == len(b'prefix')
    entry, = [item for item in listing['files'] if item['path'] == preview['path']]
    assert (tmp_path / entry['source']).read_bytes() == payload[-65536:]
    transfer.release(tmp_path, listing['generation'])


def test_launch_jobs_own_only_their_method(tmp_path):
    """Two jobs of one launch share a result folder; each owns its method folder and seed manifests."""
    project(tmp_path)
    folder = 'exp/' + 'c' * 32
    results = tmp_path / workspace_layout('results')
    records = []
    for index, method in enumerate(('first method', 'second')):
        directory = method
        execution_id = str(index + 1) * 32
        records.append({'schema_version': 1, 'scheduler_component': 'batch', 'tuner_execution': None,
                        'execution_id': execution_id, 'project_id': workspace_id(tmp_path), 'group': 'demo',
                        'result_experiment_id': folder, 'state': 'running', 'scheduler_state': 'running',
                        'launch': {'id': 'c' * 32, 'method': method, 'method_dir': directory,
                                   'methods': ['first method', 'second']}})
        write_json(execution.receipt_path(tmp_path, execution_id), records[-1])
        (results / 'logs/demo' / folder / directory / 'version_0').mkdir(parents=True)
        (results / 'logs/demo' / folder / directory / 'version_0/metrics.csv').write_text('step\n1\n')
        write_json(results / 'executions/demo' / folder / ('e' + str(index)) / 'manifest.json',
                   {'runs': [{'method': method, 'status': 'running'}]})
    for name in ('config.yaml', 'experiment.yaml'):
        (results / 'logs/demo' / folder / name).write_text('launch\n')

    def owned(record):
        return sorted(path.relative_to(results).as_posix() for path in execution.owned_files(tmp_path, record)
                      if path.is_relative_to(results / 'logs') or path.is_relative_to(results / 'executions'))

    assert owned(records[0]) == [f'executions/demo/{folder}/e0/manifest.json',
                                 f'logs/demo/{folder}/first method/version_0/metrics.csv']
    assert owned(records[1]) == [f'executions/demo/{folder}/e1/manifest.json',
                                 f'logs/demo/{folder}/second/version_0/metrics.csv']
    assert [path.name for path in execution.launch_files(tmp_path, records[0])] == ['config.yaml', 'experiment.yaml']
    # The site index lists the launch's own files once, for the whole launch.
    listing = transfer.index(tmp_path, 'results')
    launch_paths = [item['path'] for item in listing['files'] if item['path'].endswith(('config.yaml', 'experiment.yaml'))]
    assert sorted(launch_paths) == [f'{workspace_layout("results")}/logs/demo/{folder}/config.yaml',
                                    f'{workspace_layout("results")}/logs/demo/{folder}/experiment.yaml']
    transfer.release(tmp_path, listing['generation'])


def project(root):
    (root / 'src/app').mkdir(parents=True)
    (root / 'src/app/worker.py').write_text('print("original")\n')
    (root / workspace_layout('profiles')).mkdir(parents=True)
    (root / 'run_pipeline.py').write_text('# runner\n')
    workspace(root)
    from component_fixtures import install_fixture
    # Cluster contracts run through an installed scheduler; the test one runs no commands.
    install_fixture(root, 'batch-scheduler', root.parent / (root.name + '-archives'))
    return root


def record(root, state='completed'):
    project(root)
    execution_id = 'a' * 32
    value = {'schema_version': 1, 'scheduler_component': 'batch', 'tuner_execution': None,
             'execution_id': execution_id, 'project_id': workspace_id(root),
             'site': 'cluster', 'group': 'demo', 'result_experiment_id': 'nested/test__' + execution_id,
             'state': state, 'scheduler_state': state, 'job_id': '123', 'artifacts_finalized': False}
    path = execution.receipt_path(root, execution_id)
    write_json(path, value)
    logs = root / workspace_layout('results', 'logs/demo') / value['result_experiment_id'] / 'agent/version_0'
    logs.mkdir(parents=True)
    (logs / 'metrics.csv').write_text('step,reward\n1,2\n')
    (logs / 'events.jsonl').write_text('{"type":"metrics"}\n')
    ckpt = root / workspace_layout('results', 'checkpoints/demo') / value['result_experiment_id'] / 'model.ckpt'
    ckpt.parent.mkdir(parents=True)
    ckpt.write_bytes(b'weights')
    if state in execution.TERMINAL: execution.finalize(root, execution_id)
    return value, logs, ckpt


def fake_pull(monkeypatch, remote_root, local_root):
    transfer.configure(local_root, 'cluster', 'fake-cluster', '/unused')
    monkeypatch.setattr(transfer, 'remote', lambda root, site, cmd, *a, **kw: transfer.release(remote_root, a[0]) if cmd == '_release' else transfer.index(remote_root, a[1] if a else 'metrics'))
    def rsync(args, **kw):
        assert args[0] == 'rsync'
        listing = Path(next(a.split('=', 1)[1] for a in args if a.startswith('--files-from=')))
        stage = Path(args[-1])
        for relative in listing.read_bytes().decode().strip('\0').split('\0'):
            if not relative: continue
            target = stage / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(remote_root / relative, target)
        return SimpleNamespace(returncode=0)
    monkeypatch.setattr(subprocess, 'run', rsync)


def test_explicit_scheduler_and_packaged_profiles(tmp_path):
    assert scheduler({'site': {'name': 'custom', 'scheduler': 'local'}}) == 'local'
    assert scheduler({'site': {'name': 'local'}}) == 'local'
    with pytest.raises(ValueError, match="does not declare site.scheduler"):
        scheduler({'site': {'name': 'cluster'}})
    # Any nonempty selector is a capability name; installation is checked when it is resolved.
    assert scheduler({'site': {'scheduler': 'lattice-batch'}}) == 'lattice-batch'
    with pytest.raises(ValueError): scheduler({'site': {'scheduler': ' '}})
    paths = WorkspacePaths(tmp_path)
    assert 'local/default' in profiles(paths)


@pytest.mark.parametrize('control_python', [None, '.thetaide/control/bin/python3', '/opt/python311/bin/python3'])
def test_remote_site_helpers_use_the_control_interpreter(tmp_path, monkeypatch, control_python):
    from src.app.sites import catalog

    site_config = {'execution': {'runtime': 'scratch'}, 'connection': {
        'host': 'fake-cluster', 'remote_root': '/home/test/workspace',
        'python': 'venv/bin/python3', 'control_python': control_python,
    }}
    monkeypatch.setattr(catalog, 'load', lambda *_: site_config)
    config = transfer.connection(tmp_path, 'cluster')
    assert config['python'] == '/home/test/workspace/venv/bin/python3'
    expected = str(Path('/home/test/workspace') / control_python) if control_python else config['python']

    def ssh(_, args, **kwargs):
        assert args[:3] == [expected, '-m', 'src.app.sites']
        return __import__('gzip').compress(b'{}') if kwargs.get('binary') else '{}'

    monkeypatch.setattr(transfer, 'ssh', ssh)
    transfer.remote(tmp_path, 'cluster', '_index', '--mode', 'results')
    transfer.remote(tmp_path, 'cluster', '_renew', 'generation')
    transfer.remote(tmp_path, 'cluster', '_release', 'generation')


CLUSTER = OmegaConf.create({'group': 'demo', 'experiment_id': 'test', 'site': {'name': 'cluster', 'scheduler': 'batch',
                            'python_executable': sys.executable}, 'resources': {}})


def test_bundle_is_frozen_and_keeps_portable_identity(tmp_path):
    root = project(tmp_path / 'project')
    (root / '.thetaide/site_connections.json').write_text('{"private": true}')
    (root / workspace_layout('results', 'logs')).mkdir(parents=True)
    (root / workspace_layout('results', 'logs/old.csv')).write_text('step\n')
    manifest = bundle.build(fake_selection(root, 'demo/test', CLUSTER), tmp_path / 'snapshot')
    assert '.thetaide/site_connections.json' not in manifest['files']
    assert not any(name.startswith(workspace_layout('results')) for name in manifest['files'])
    (root / 'src/app/worker.py').write_text('changed')
    assert (tmp_path / 'snapshot/src/app/worker.py').read_text() == 'print("original")\n'
    assert manifest['project_id'] == workspace_id(tmp_path / 'snapshot')
    assert bundle.verify(tmp_path / 'snapshot')['bundle_sha256'] == manifest['bundle_sha256']


@pytest.mark.parametrize('relative', ['../x', '/x', 'a/../x', 'a\nb', 'a\\b', 'a//b'])
def test_path_traversal_rejected(tmp_path, relative):
    with pytest.raises(ValueError): safe_path(tmp_path, relative)


def test_destination_symlink_rejected(tmp_path):
    results = tmp_path / workspace_layout('results')
    results.parent.mkdir(parents=True)
    results.symlink_to(tmp_path.parent)
    with pytest.raises(ValueError): safe_path(tmp_path, workspace_layout('results', 'file'))


def test_sync_metrics_then_results_is_idempotent(tmp_path, monkeypatch):
    remote_root, local_root = tmp_path / 'cluster', tmp_path / 'local'
    value, logs, ckpt = record(remote_root)
    local_root.mkdir()
    write_json(local_root / workspace_layout('identity'), {'id': value['project_id'], 'layout': LAYOUT_VERSION})
    fake_pull(monkeypatch, remote_root, local_root)
    messages = []
    monkeypatch.setattr(transfer.transfer_output, 'emit', messages.append)
    first = transfer.sync(local_root, 'cluster', 'metrics')
    assert first['transferred'] > 0
    assert any(message.startswith('Saved ') and 'metrics.csv' in message for message in messages)
    messages.clear()
    assert not (local_root / ckpt.relative_to(remote_root)).exists()
    again = transfer.sync(local_root, 'cluster', 'metrics')
    assert again['transferred'] == 0
    assert not any(message.startswith('Saved ') for message in messages)
    full = transfer.sync(local_root, 'cluster', 'results')
    assert full['transferred'] == 1
    assert (local_root / ckpt.relative_to(remote_root)).read_bytes() == b'weights'
    assert ckpt.exists()
    assert transfer.sync(local_root, 'cluster', 'results')['transferred'] == 0


def test_changed_during_transfer_never_published(tmp_path, monkeypatch):
    remote_root, local_root = tmp_path / 'cluster', tmp_path / 'local'
    value, logs, _ = record(remote_root, 'running')
    local_root.mkdir()
    write_json(local_root / workspace_layout('identity'), {'id': value['project_id'], 'layout': LAYOUT_VERSION})
    monkeypatch.setattr(transfer, 'refresh_status', lambda root, value: value)
    fake_pull(monkeypatch, remote_root, local_root)
    listing = transfer.index(remote_root, 'metrics')
    item = next(item for item in listing['files'] if item['path'].endswith('events.jsonl'))
    (remote_root / item['source']).write_text('changed during sync')
    monkeypatch.setattr(transfer, 'remote', lambda *a, **kw: listing)
    with pytest.raises(ValueError, match='changed during transfer'):
        transfer.sync(local_root, 'cluster')
    assert not (local_root / (logs / 'events.jsonl').relative_to(remote_root)).exists()
    assert read_json(local_root / '.thetaide/logs/clusters/syncs.json')['cluster']['error']


def test_remote_identity_and_local_collision_protection(tmp_path, monkeypatch):
    remote_root, local_root = tmp_path / 'cluster', tmp_path / 'local'
    value, logs, _ = record(remote_root)
    local_root.mkdir()
    workspace(local_root)
    fake_pull(monkeypatch, remote_root, local_root)
    with pytest.raises(ValueError, match='identity'): transfer.sync(local_root, 'cluster')
    write_json(local_root / workspace_layout('identity'), {'id': value['project_id'], 'layout': LAYOUT_VERSION})
    collision = local_root / (logs / 'metrics.csv').relative_to(remote_root)
    collision.parent.mkdir(parents=True)
    collision.write_text('my local output')
    with pytest.raises(ValueError, match='collision'): transfer.sync(local_root, 'cluster')
    assert collision.read_text() == 'my local output'


def test_cleanup_requires_all_verified_artifacts(tmp_path, monkeypatch):
    remote_root, local_root = tmp_path / 'cluster', tmp_path / 'local'
    value, _, checkpoint = record(remote_root)
    local_root.mkdir()
    write_json(local_root / workspace_layout('identity'), {'id': value['project_id'], 'layout': LAYOUT_VERSION})
    fake_pull(monkeypatch, remote_root, local_root)
    transfer.sync(local_root, 'cluster', 'metrics')
    with pytest.raises(FileNotFoundError): transfer.clean(local_root, 'cluster', value['execution_id'])
    transfer.sync(local_root, 'cluster', 'results')
    monkeypatch.setattr(transfer, 'remote', lambda root, site, cmd, input: transfer.clean_remote(remote_root, json.loads(input)))
    result = transfer.clean(local_root, 'cluster', value['execution_id'])
    assert result['removed'] > 0
    assert not checkpoint.exists()
    assert execution.receipt_path(remote_root, value['execution_id']).exists()
    assert transfer.index(remote_root, 'results')['executions'][0]['remote_cleaned_at']


def test_source_activation_removes_only_previously_managed_files(tmp_path):
    source = project(tmp_path / 'source')
    remote_root = tmp_path / 'remote'
    remote_root.mkdir()
    snapshot = tmp_path / 'upload1'
    bundle.build(fake_selection(source, 'demo/test', CLUSTER), snapshot)
    transfer.activate(remote_root, snapshot)
    unrelated = remote_root / 'src/unmanaged.txt'
    unrelated.write_text('keep')
    (source / 'src/app/worker.py').unlink()
    bundle.build(fake_selection(source, 'demo/test', CLUSTER), tmp_path / 'upload2')
    transfer.activate(remote_root, tmp_path / 'upload2')
    assert not (remote_root / 'src/app/worker.py').exists()
    assert unrelated.read_text() == 'keep'


def test_active_metrics_snapshot_has_complete_records(tmp_path, monkeypatch):
    value, logs, _ = record(tmp_path, 'running')
    monkeypatch.setattr(transfer, 'refresh_status', lambda root, value: value)
    (logs / 'events.jsonl').write_bytes(b'{"step":1}\n{"step":')
    listing = transfer.index(tmp_path, 'metrics')
    item = next(item for item in listing['files'] if item['path'].endswith('events.jsonl'))
    (logs / 'events.jsonl').write_bytes(b'{"step":2}\n')
    assert (tmp_path / item['source']).read_bytes() == b'{"step":1}\n'
    transfer.release(tmp_path, listing['generation'])
    assert not (tmp_path / item['source']).exists()


def test_site_component_scaffold_is_installable(tmp_path):
    from src.app.services.plugin_scaffolder import PluginScaffolder, ScaffoldOptions
    from src.app.components.archive import validate_native_package
    result = PluginScaffolder(tmp_path).scaffold(ScaffoldOptions(name='cluster', kind='site'))
    assert result.success, result.error
    manifest = read_json(result.target_dir / '.theta_component.json')
    validate_native_package(manifest, result.target_dir)
    assert 'cluster/default' in profiles(WorkspacePaths(tmp_path))


def test_status_and_cancellation_dispatch_to_the_receipts_scheduler(tmp_path):
    value, _, _ = record(tmp_path, 'running')
    (execution.receipt_path(tmp_path, value['execution_id']).parent / 'batch-state').write_text('timeout')
    assert execution.refresh_status(tmp_path, value)['state'] == 'timeout'
    value, _, _ = record(tmp_path / 'other', 'running')
    assert execution.cancel(tmp_path / 'other', value)['scheduler_state'] == 'cancelled'
    assert read_json(execution.receipt_path(tmp_path / 'other', value['execution_id']))['state'] == 'cancelled'


def test_hydra_inherits_and_overrides_site_group(tmp_path, monkeypatch):
    monkeypatch.setenv("THETA_WORKSPACE", str(tmp_path))
    from src.app.pipeline.compose import compose_experiment
    config = tmp_path / workspace_layout('profiles')
    experiments = tmp_path / workspace_layout('experiments')
    (experiments / 'g').mkdir(parents=True)
    (config / 'site').mkdir(parents=True)
    (experiments / '_base.yaml').write_text('# @package _global_\ndefaults:\n  - override /site: local\n')
    (config / 'site/local.yaml').write_text('scheduler: local\n')
    (config / 'site/cluster.yaml').write_text('scheduler: batch\n')
    (experiments / 'g/_base.yaml').write_text('# @package _global_\ndefaults:\n  - override /site: cluster\n  - _self_\n')
    (experiments / 'g/test.yaml').write_text('# @package _global_\ndefaults:\n  - _self_\n')
    composed = compose_experiment('g/test', workspace=WorkspacePaths(tmp_path))
    assert composed.cfg.site.scheduler == 'batch'
    assert compose_experiment('g/test', ['site=local'], workspace=WorkspacePaths(tmp_path)).cfg.site.scheduler == 'local'


def test_repeat_results_sync_discovers_new_post_run_plot(tmp_path, monkeypatch):
    remote_root, local_root = tmp_path / 'cluster', tmp_path / 'local'
    value, logs, _ = record(remote_root)
    local_root.mkdir()
    write_json(local_root / workspace_layout('identity'), {'id': value['project_id'], 'layout': LAYOUT_VERSION})
    fake_pull(monkeypatch, remote_root, local_root)
    transfer.sync(local_root, 'cluster', 'results')
    plot = remote_root / workspace_layout('results', 'plots') / value['group'] / value['result_experiment_id'] / 'late.png'
    plot.parent.mkdir(parents=True)
    plot.write_bytes(b'new plot after completion')
    result = transfer.sync(local_root, 'cluster', 'results')
    assert result['transferred'] == 1
    assert (local_root / plot.relative_to(remote_root)).read_bytes() == plot.read_bytes()
