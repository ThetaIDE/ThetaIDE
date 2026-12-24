"""Saved executions stay below experiments and coexist with runs written to the experiment folder."""
import json
import os
import zipfile
from datetime import datetime
from types import SimpleNamespace

import pytest
from omegaconf import OmegaConf

from src.app.pipeline.result_paths import format_run_path, iter_run_dirs, result_experiment_id, saved_run_id, saved_run_label
from src.app.services import catalog
from src.app.workspace import workspace_layout
from workspace_helpers import discard


@pytest.mark.parametrize('identity', ['run', 'nested/run'])
def test_saved_ids_nest_inside_the_experiment(identity):
    for suffix in ('_20261112-120000', '_20261112-120000-2', '_20261112-120000_abcdef12',
                   '_1111-1130', '_1111-1130-2', '_1111-1130_abcdef12', '__' + 'a' * 32):
        nested = saved_run_id(identity, suffix)
        assert nested == identity + '/' + suffix.lstrip('_')
        assert result_experiment_id(nested) == identity
        assert saved_run_id(nested, suffix) == nested
        if suffix.startswith('__'):
            # A cluster execution published beside its experiment belongs to that experiment.
            assert result_experiment_id(identity + suffix) == identity
            assert saved_run_label(identity + suffix) == 'a' * 32
        else:
            # A timestamped sibling folder is an experiment of its own, not a save of this one.
            assert result_experiment_id(identity + suffix) == identity + suffix


def test_compact_stamp_display_numbers_additional_launches():
    assert format_run_path('nested/run/1111-1130') == 'nested/run/11:11 Nov, 30'
    assert format_run_path('nested/run/1111-1130-2') == 'nested/run/11:11 Nov, 30 (1)'
    assert format_run_path('nested/run/1111-1130-3') == 'nested/run/11:11 Nov, 30 (2)'
    assert format_run_path('run/0005-0229_abcdef12/node') == 'run/00:05 Feb, 29_abcdef12/node'
    assert format_run_path('run/0005-0230') == 'run/0005-0230'
    assert format_run_path('run/20261112-120000') == 'run/20261112-120000'


@pytest.fixture
def mixed_results(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv('THETA_WORKSPACE', str(tmp_path))
    for root in catalog.RESULT_ROOTS:
        for identity in ('run', 'run/20261112-120000'):
            folder = tmp_path / workspace_layout('results') / root / 'g' / identity
            folder.mkdir(parents=True)
            (folder / 'config.yaml').write_text('seed: 1\n')
    for identity in ('run', 'run/20261112-120000'):
        agent = (tmp_path / workspace_layout('results', 'logs')) / 'g' / identity / 'agent/version_0'
        agent.mkdir(parents=True)
        (agent / 'metrics.csv').write_text('step,eval/reward\n1,42\n')
    return tmp_path


def test_direct_and_nested_runs_are_discovered_without_mixing_artifacts(mixed_results):
    assert {p.relative_to((mixed_results / workspace_layout('results', 'logs'))).as_posix() for p in iter_run_dirs((mixed_results / workspace_layout('results', 'logs')))} == {
        'g/run', 'g/run/20261112-120000'}
    manifest = catalog.run_manifest('g', 'run')
    assert manifest['agents'] == {'agent': ['version_0']}
    assert all('/20261112-120000/' not in f['path'] for f in manifest['artifacts'])
    destination = mixed_results / 'old.zip'
    catalog.archive_run('g', 'run', str(destination))
    with zipfile.ZipFile(destination) as archive:
        assert all('/20261112-120000/' not in name for name in archive.namelist())
    catalog.delete_run('g', 'run', discard)
    for root in catalog.RESULT_ROOTS:
        assert (mixed_results / workspace_layout('results') / root / 'g/run/20261112-120000/config.yaml').exists()
        assert not (mixed_results / workspace_layout('results') / root / 'g/run/config.yaml').exists()


def test_result_inventory_refreshes_named_runs_without_scanning_siblings(mixed_results, monkeypatch):
    before = next(entry for entry in catalog.list_runs() if entry["experiment_id"] == "run")
    monkeypatch.setattr(catalog, "iter_run_dirs",
                        lambda _root: pytest.fail("Targeted refresh scanned the full archive"))
    metrics = mixed_results / workspace_layout("results", "logs/g/run/agent/version_0/metrics.csv")
    metrics.write_text("step,eval/reward\n1,24\n")
    [updated] = catalog.list_runs(targets={("g", "run")})
    assert updated["experiment_id"] == "run"
    assert updated["result_revision"] != before["result_revision"]


def test_results_inventory_can_discover_only_a_new_branch(mixed_results):
    [nested] = catalog.list_runs(targets=(), branches=("g/run/20261112-120000",))
    assert (nested["group"], nested["experiment_id"]) == ("g", "run/20261112-120000")
    assert catalog.list_runs(targets=(), branches=("g/missing",)) == []


def test_overwriting_direct_run_preserves_saved_runs(mixed_results):
    from src.app.pipeline.local_runner import _setup_output_dirs
    _setup_output_dirs(OmegaConf.create({'group': 'g', 'experiment_id': 'run', 'no_plot': False, 'plots': ['losses']}))
    for root in ('logs', 'checkpoints', 'plots'):
        assert (mixed_results / workspace_layout('results') / root / 'g/run/20261112-120000/config.yaml').exists()
        assert not (mixed_results / workspace_layout('results') / root / 'g/run/config.yaml').exists()


def test_timestamp_queue_ids_always_nest_and_handle_collisions(tmp_path, monkeypatch):
    pytest.importorskip('PyQt6')
    from frontend import app
    from src.app.workspace import WorkspacePaths

    monkeypatch.setattr(app, 'datetime', SimpleNamespace(now=lambda: datetime(2026, 11, 30, 11, 11, 50)))
    paths = WorkspacePaths(tmp_path)
    window = SimpleNamespace(current_experiment='g/nested/run', issued_ids=set(), workspace_paths=paths)
    first = app.Window.unique_experiment_id(window, 'nested/run')
    assert first == 'nested/run/1111-1130'
    (paths.results / 'logs/g' / first).mkdir(parents=True)
    window.issued_ids.clear()
    second = app.Window.unique_experiment_id(window, 'nested/run')
    assert second == first + '-2'
    assert app.Window.unique_experiment_id(window, 'nested/run') == first + '-3'
    assert app.Window.unique_experiment_id(window, first, is_recover=True) == first


def test_results_tree_groups_nested_saves_and_keeps_siblings_apart():
    pytest.importorskip('PyQt6')
    from PyQt6.QtCore import Qt
    from PyQt6.QtWidgets import QApplication
    from frontend.results.explorer import RunExplorer
    application = QApplication.instance() or QApplication([])
    explorer = RunExplorer()
    names = ['nested/run/20261112-120000', 'nested/run/' + 'a' * 32,
             'nested/run/20261112-120000_abcdef12', 'nested/run/1111-1130', 'nested/run/1111-1130-2']
    sibling = 'nested/run_20261111-120000'
    explorer.set_runs([{'group': 'g', 'experiment_id': name, 'agents': [{'name': 'agent'}]} for name in names + [sibling]])
    group = explorer.tree.topLevelItem(0)
    assert group.childCount() == 1
    folder = group.child(0)  # the experiments' subdirectory below the group is its own row
    assert (folder.text(0), folder.data(0, Qt.ItemDataRole.UserRole)) == ('nested', 'folder')
    experiments = {folder.child(i).text(0): folder.child(i) for i in range(folder.childCount())}
    assert set(experiments) == {'run', 'run_20261111-120000'}
    assert experiments['run'].childCount() == len(names)
    assert explorer.select_run('g', names[-2])
    assert explorer.tree.currentItem().text(0) == '11:11 Nov, 30'
    assert explorer.select_run('g', names[-1])
    assert explorer.tree.currentItem().text(0) == '11:11 Nov, 30 (1)'
    assert {source.experiment_id for source in explorer.checked_sources()} == {names[-1]}
    assert explorer.select_run('g', names[1])
    assert folder.isExpanded() and experiments['run'].isExpanded()
    assert {source.experiment_id for source in explorer.checked_sources()} == {names[1]}
    explorer.search.setText('run_2026')
    assert not folder.isHidden() and experiments['run'].isHidden()
    explorer.search.setText('nested')
    assert not experiments['run'].isHidden() and not experiments['run_20261111-120000'].isHidden()
    explorer.tree.setCurrentItem(folder)
    assert len(explorer.deletion_targets()) == len(names) + 1
    explorer.deleteLater()


def test_results_selects_latest_compact_stamp_by_date_for_log_only_runs(tmp_path):
    pytest.importorskip('PyQt6')
    from PyQt6.QtWidgets import QApplication
    from frontend.results.explorer import RunExplorer
    from src.app.workspace import WorkspacePaths

    application = QApplication.instance() or QApplication([])
    paths = WorkspacePaths(tmp_path)
    for run, date in [('2359-1129', datetime(2026, 11, 29, 23, 59)),
                      ('1111-1130', datetime(2026, 11, 30, 11, 11))]:
        folder = paths.results / 'logs/g/exp' / run
        folder.mkdir(parents=True)
        (folder / 'agent.stderr.log').write_text('Launch failed')
        os.utime(folder, (date.timestamp(), date.timestamp()))
    explorer = RunExplorer()
    explorer.set_runs(catalog.list_runs(workspace=paths))
    explorer.tree.setCurrentItem(explorer.tree.topLevelItem(0).child(0))
    assert [source.experiment_id for source in explorer.checked_sources()] == ['exp/1111-1130']
    explorer.deleteLater()


def test_results_tree_shows_the_trial_and_seed_even_for_one_seed():
    pytest.importorskip('PyQt6')
    from PyQt6.QtWidgets import QApplication
    from frontend.results.data import Manifest
    from frontend.results.explorer import RunExplorer

    application = QApplication.instance() or QApplication([])
    explorer = RunExplorer()
    identity = 'path/g_run/20261112-120000'
    version = 'trial_4/seed_73'
    explorer.set_runs([{'group': 'g', 'experiment_id': identity, 'agents': [{'name': 'ppo'}], 'finished': True}])
    explorer.add_manifest(Manifest('g', identity, {'ppo': [version]}, []))
    group = explorer.tree.topLevelItem(0)
    folder = group.child(0)
    experiment = folder.child(0)
    stamp = experiment.child(0)
    method = stamp.child(0)
    trial = method.child(0)
    seed = trial.child(0)
    assert [item.text(0) for item in (group, folder, experiment, stamp, method, trial, seed)] == [
        'g', 'path', 'g_run', '20261112-120000', 'ppo', 'trial_4', 'seed_73']
    icons = [item.icon(0) for item in (folder, experiment, method)]
    assert all(not icon.isNull() for icon in icons)
    assert len({icon.cacheKey() for icon in icons}) == 3
    assert explorer.select_version(f'g/{identity}', 'ppo', version)
    assert [source.version for source in explorer.checked_sources()] == [version]
    explorer.deleteLater()


@pytest.mark.parametrize("identity", ["nested/run", "nested/run/" + "a" * 32])
def test_variability_results_are_nested(tmp_path, monkeypatch, identity):
    from src.app.pipeline.variability import run_execution
    monkeypatch.setenv('THETA_WORKSPACE', str(tmp_path))
    monkeypatch.setattr('src.app.pipeline.local_runner._run_methods_sequential', lambda *args: None)
    cfg = OmegaConf.create({'group': 'g', 'experiment_id': identity, 'plotting': {'enabled': False}})
    context = {'methods': {'agent': {'name': 'agent'}}, 'sanitized_extra_args': []}
    plan = {'training_seeds': [1], 'parallel_runs': 1, 'evaluation_seed': None}
    run_execution(cfg, context, plan)
    manifest_path, = tmp_path.glob(workspace_layout('results', 'executions/g') + '/' + identity + '/*/manifest.json')
    manifest = json.loads(manifest_path.read_text())
    assert manifest['result_experiment_id'].startswith('nested/run/')
    assert result_experiment_id(manifest['result_experiment_id']) == 'nested/run'
    if identity != 'nested/run':
        assert manifest['result_experiment_id'] == identity
    assert (tmp_path / manifest['runs'][0]['logs']).is_dir()


def test_renaming_nested_run_keeps_experiment_group(mixed_results):
    from src.app.services.result_rename import rename_results
    pytest.importorskip('PyQt6')
    from PyQt6.QtWidgets import QApplication
    from frontend.results.explorer import RunExplorer
    application = QApplication.instance() or QApplication([])
    snapshot = (mixed_results / workspace_layout('results', 'logs')) / 'g/run/20261112-120000/config.yaml'
    snapshot.write_text('experiment_id: run/20261112-120000\n')
    rename_results('run', 'g', 'run/20261112-120000', 'best')
    summary = catalog.run_config_summary((mixed_results / workspace_layout('results', 'logs')) / 'g/run/best')
    explorer = RunExplorer()
    explorer.set_runs([{'group': 'g', 'experiment_id': 'run/best', 'config': summary,
                        'agents': [{'name': 'agent'}]}])
    assert explorer.tree.topLevelItem(0).child(0).text(0) == 'run'
    explorer.deleteLater()


def test_renaming_experiment_moves_nested_runs_and_execution_references(mixed_results):
    from src.app.services.result_rename import rename_results
    manifest = mixed_results / workspace_layout('results', 'executions/g/run/execution/manifest.json')
    manifest.parent.mkdir(parents=True)
    manifest.write_text(json.dumps({'group': 'g', 'experiment_id': 'run',
                                   'result_experiment_id': 'run/20261112-120000',
                                   'runs': [{'experiment_id': 'run/20261112-120000', 'status': 'completed'}]}))
    renamed = rename_results('experiment', 'g', 'run', 'renamed')
    assert renamed['runs']['g/run/20261112-120000'] == 'g/renamed/20261112-120000'
    document = json.loads((mixed_results / workspace_layout('results', 'executions/g/renamed/execution/manifest.json')).read_text())
    assert document['result_experiment_id'] == document['runs'][0]['experiment_id'] == 'renamed/20261112-120000'
    for root in catalog.RESULT_ROOTS:
        assert (mixed_results / workspace_layout('results') / root / 'g/renamed/20261112-120000/config.yaml').exists()


def test_failed_launch_nested_in_an_experiment_is_listed(tmp_path):
    logs = tmp_path / 'logs'
    (logs / 'g' / 'exp').mkdir(parents=True)
    (logs / 'g' / 'exp' / 'a.stderr.log').write_text('')
    (logs / 'g' / 'exp' / '20261104-090046').mkdir()
    (logs / 'g' / 'exp' / '20261104-090046' / 'b.stderr.log').write_text('boom')
    assert [path.relative_to(logs).as_posix() for path in iter_run_dirs(logs)] == [
        'g/exp', 'g/exp/20261104-090046']


def test_an_experiment_that_also_holds_experiments_is_one_row():
    pytest.importorskip('PyQt6')
    from PyQt6.QtCore import Qt
    from PyQt6.QtWidgets import QApplication
    from frontend.results.explorer import RunExplorer
    application = QApplication.instance() or QApplication([])
    explorer = RunExplorer()
    explorer.set_runs([{'group': 'g', 'experiment_id': name, 'agents': [{'name': 'agent'}], 'finished': True}
                       for name in ('Cartpole', 'Cartpole/smoke', 'Final Sweep__' + 'b' * 32)])
    group = explorer.tree.topLevelItem(0)
    rows = {group.child(i).text(0): group.child(i) for i in range(group.childCount())}
    assert set(rows) == {'Cartpole', 'Final Sweep'}
    cartpole = rows['Cartpole']
    assert cartpole.data(0, Qt.ItemDataRole.UserRole) == 'experiment'
    assert [cartpole.child(i).text(0) for i in range(cartpole.childCount())] == ['agent', 'smoke']
    assert rows['Final Sweep'].child(0).text(0) == 'b' * 32
    explorer.deleteLater()


def test_untuned_seeds_save_below_the_method_and_trials_keep_their_folder():
    from src.app.pipeline.result_paths import is_seed_version, result_version, result_version_order, training_result_version
    saved = {'experiment_id': 'run/20261112-120000', 'seed': 7}
    assert training_result_version(OmegaConf.create(saved)) == 'seed_7'
    tuned = {**saved, 'theta_tuning': {'study_name': 's', 'trial_number': 3}}
    assert training_result_version(OmegaConf.create(tuned)) == 'trial_3/seed_7'
    assert training_result_version(OmegaConf.create({'experiment_id': 'run', 'seed': 7})) is None
    assert result_version(['seed_7', 'metrics.csv']) == 'seed_7'
    assert all(is_seed_version(v) for v in ('seed_7', 'trial_3/seed_7'))
    assert not any(is_seed_version(v) for v in ('trial_3', 'version_0', 'seed_x', None))
    assert sorted(['trial_0/seed_1', 'seed_9', 'seed_2'], key=result_version_order) == ['seed_2', 'seed_9', 'trial_0/seed_1']


def test_untuned_saved_execution_writes_seed_folders(tmp_path, monkeypatch):
    from src.app.pipeline.variability import run_execution
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv('THETA_WORKSPACE', str(tmp_path))
    cfg = OmegaConf.create({'group': 'g', 'experiment_id': 'run/20261112-120000', 'agent': {'name': 'm'}})
    path = run_execution(cfg, {'methods': {'m': {}}}, {'training_seeds': [5, 6], 'evaluation_seed': None, 'parallel_runs': 1},
                         dispatch=lambda child, run, on_start, on_wait: on_start(1),
                         parent={'kind': 'method', 'method': 'm', 'study': None, 'trial_number': None,
                                 'log_version': 'version_execution_x', 'result_version': None})
    runs = json.loads(path.read_text())['runs']
    assert [run['version'] for run in runs] == ['seed_5', 'seed_6']
    assert all(run['output_log'].endswith(f"/m/{run['version']}/worker.log") for run in runs)
    assert (tmp_path / workspace_layout('results', 'logs/g/run/20261112-120000/m/execution.json')).is_file()


def test_catalog_and_results_tree_show_untuned_seeds_directly_below_the_method(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv('THETA_WORKSPACE', str(tmp_path))
    identity = 'run/20261112-120000'
    run = tmp_path / workspace_layout('results', 'logs/g') / identity
    for seed in (11, 12):
        (run / f'ppo/seed_{seed}').mkdir(parents=True)
        (run / f'ppo/seed_{seed}/metrics.csv').write_text('step,eval/reward\n1,42\n')
    (run / 'config.yaml').write_text('seed: 1\n')
    assert [p.relative_to(tmp_path / workspace_layout('results', 'logs')).as_posix() for p in iter_run_dirs(tmp_path / workspace_layout('results', 'logs'))] == [
        'g/' + identity]
    manifest = catalog.run_manifest('g', identity)
    assert manifest['agents'] == {'ppo': ['seed_11', 'seed_12']}
    assert catalog.run_metrics('g', identity, 'ppo', version='seed_12') is not None

    pytest.importorskip('PyQt6')
    from PyQt6.QtWidgets import QApplication
    from frontend.results.data import Manifest
    from frontend.results.explorer import RunExplorer
    application = QApplication.instance() or QApplication([])
    explorer = RunExplorer()
    explorer.set_runs([{'group': 'g', 'experiment_id': identity, 'agents': [{'name': 'ppo'}], 'finished': True}])
    explorer.add_manifest(Manifest('g', identity, {'ppo': ['seed_11', 'seed_12']}, []))
    method = explorer.tree.topLevelItem(0).child(0).child(0).child(0)
    assert method.text(0) == 'ppo'
    assert [method.child(i).text(0) for i in range(method.childCount())] == ['seed_11', 'seed_12']
    assert all(method.child(i).childCount() == 0 for i in range(method.childCount()))
    explorer.deleteLater()


@pytest.mark.parametrize("explicit_objective", [True, False])
def test_untuned_objective_scores_the_method_with_seed_folders_below_it(tmp_path, monkeypatch, explicit_objective):
    from src.app.pipeline.repeated_task import run_objective
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv('THETA_WORKSPACE', str(tmp_path))
    monkeypatch.setenv('THETA_CANCEL_DIR', str(tmp_path / 'cancel'))
    identity = 'run/20261112-120000'

    def execute(child, directory):
        (directory / 'metrics.csv').write_text(f'step,val/loss\n1,{child.seed}\n')

    cfg = OmegaConf.create({
        'group': 'g', 'experiment_id': identity, 'seed': 1, 'model': {'name': 'm'},
        'objective': {'component': 'final_metric', 'params': {'metric': 'val/loss'}} if explicit_objective else None,
        'variability': {'training_seeds': [3, 4], 'parallel_runs': 1}})
    assert run_objective(cfg, execute=execute) == 3.5
    method = tmp_path / workspace_layout('results', 'logs/g') / identity / 'm'
    assert sorted(p.name for p in method.iterdir() if p.is_dir()) == ['seed_3', 'seed_4']
    assert (method / 'objective.json').is_file()
    record = __import__('json').loads((method / 'objective.json').read_text())
    assert record['params'] == {'metric': 'val/loss'}
    assert record['objective'] == (OmegaConf.to_container(cfg.objective) if explicit_objective else None)
    assert record['runs'] and all('events' not in run and 'artifacts' in run for run in record['runs'])
    assert not list(method.glob('trial_*'))
