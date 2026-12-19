"""Entry points select a workspace once; reusable services never fall back to the launch directory."""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from omegaconf import OmegaConf
from workspace_helpers import workspace_paths

from src.app.workspace import NotAWorkspace, WorkspacePaths, workspace_layout

REPO = Path(__file__).resolve().parents[1]


def decoy(tmp_path, monkeypatch):
    """A launch directory that is a workspace, plus the explicitly selected one."""
    launch = workspace_paths(tmp_path / 'launch').root
    selected = workspace_paths(tmp_path / 'selected', data_dir=tmp_path / 'selected-state')
    monkeypatch.chdir(launch)
    monkeypatch.setenv('THETA_WORKSPACE', str(selected.root))
    monkeypatch.setenv('THETA_DATA_DIR', str(selected.data_dir))
    return launch, selected


def test_omitted_runner_context_uses_the_process_selection(tmp_path, monkeypatch):
    from src.app.pipeline import local_runner
    launch, selected = decoy(tmp_path, monkeypatch)
    calls = []
    monkeypatch.setattr(local_runner, 'resolve_engine', lambda *args, paths: ('src/app/train.py', None))
    monkeypatch.setattr(local_runner, 'paradigm_uses_static_dataset', lambda *args, paths: False)
    monkeypatch.setattr(local_runner, 'build_method_overrides', lambda **kw: calls.append(kw['workspace'].root) or [])
    monkeypatch.setattr(local_runner, 'run_experiment', lambda *args, **kw: calls.append(kw['paths'].root))
    cfg = OmegaConf.create({'group': 'g', 'experiment_id': 'run', 'no_plot': True,
                            'methods': {'m': {'model': 'example'}}, 'paradigm': 'online_rl'})
    local_runner.run_local_training(cfg, {'methods': {'m': {'model': 'example'}},
                                          'sanitized_extra_args': [], 'storage_url': None})
    assert calls == [selected.root, selected.root]
    assert (selected.results / 'logs/g/run/config.yaml').is_file()
    assert not (launch / workspace_layout('results')).exists()


def test_omitted_execution_context_uses_the_process_selection(tmp_path, monkeypatch):
    from src.app.services import executions
    launch, selected = decoy(tmp_path, monkeypatch)
    for root in (launch, selected.root):
        target = root / workspace_layout('results', 'executions/g/run/id/manifest.json')
        target.parent.mkdir(parents=True)
        target.write_text(json.dumps({'schema_version': 1, 'runs': [], 'owner': str(root)}))
    listed = executions.list_executions()
    assert listed == [str(selected.root / workspace_layout('results', 'executions/g/run/id/manifest.json'))]


def test_configure_workspace_selects_the_process_workspace(tmp_path, monkeypatch):
    from src.app import services
    from src.app.pipeline import compose
    from src.app.services import catalog, config_service
    for name in ('THETA_WORKSPACE', 'THETA_DATA_DIR'):
        monkeypatch.setenv(name, str(tmp_path / 'previous'))  # restored after the test
    selected = workspace_paths(tmp_path / 'selected', data_dir=tmp_path / 'state')
    services.configure_workspace(selected)
    assert not hasattr(compose, "CONFIG_DIR") and not hasattr(catalog, "CONFIG_DIR")
    assert WorkspacePaths.for_process() == selected
    assert catalog.results_dir() == selected.results


def test_desktop_job_managers_default_to_the_selected_workspace(tmp_path, monkeypatch):
    from frontend.runner_manager import JobManager as RunnerManager
    launch, selected = decoy(tmp_path, monkeypatch)
    manager = RunnerManager()
    try:
        assert manager.project_root == selected.root
        assert manager.logs_dir == selected.results / 'logs'
        assert manager.jobs_dir == selected.data_dir / 'runs' / 'jobs'
    finally:
        manager.deleteLater()
    assert not (launch / workspace_layout('results')).exists()


def test_plugin_context_reports_the_hosts_workspace_and_state(tmp_path):
    from types import SimpleNamespace

    from frontend.plugins.context import PluginContext
    selected = workspace_paths(tmp_path / 'workspace', data_dir=tmp_path / 'external-state')
    window = SimpleNamespace(workspace_paths=selected, store=SimpleNamespace(root=tmp_path / 'elsewhere/.thetaide/runs'))
    context = PluginContext.__new__(PluginContext)
    context._window = window
    assert context.workspace_paths() is selected
    assert context.get_workspace_dir() == selected.root
    assert context.get_data_dir() == selected.data_dir


def test_cli_help_needs_no_optional_scheduler(tmp_path):
    env = {key: value for key, value in os.environ.items() if not key.startswith('THETA_')}
    env['THETA_WORKSPACE'] = str(tmp_path)
    result = subprocess.run([sys.executable, str(REPO / 'run_pipeline.py'), '--help'], cwd=tmp_path, env=env,
                            capture_output=True, text=True, timeout=120)
    assert result.returncode == 0, result.stderr
    assert 'site=<profile>' in result.stdout
    for name in ('Slurm', 'Optuna'):
        assert name not in result.stdout


def test_workspace_walks_up_and_explicit_selection_takes_precedence(tmp_path, monkeypatch):
    outer = workspace_paths(tmp_path / 'outer')
    inner = workspace_paths(outer.root / 'nested')
    child = inner.root / 'docs' / 'notes'
    child.mkdir(parents=True)
    monkeypatch.chdir(child)
    monkeypatch.delenv('THETA_WORKSPACE')
    assert WorkspacePaths.for_process().root == inner.root
    monkeypatch.setenv('THETA_WORKSPACE', str(outer.root))
    assert WorkspacePaths.for_process().root == outer.root
    monkeypatch.setenv('THETA_WORKSPACE', str(child))
    with pytest.raises(NotAWorkspace):
        WorkspacePaths.for_process()


def test_agent_commands_read_workspace_results_and_use_the_same_python(tmp_path):
    workspace = workspace_paths(tmp_path / 'project')
    nested = workspace.root / 'nested'
    nested.mkdir()
    metrics = workspace.results / 'logs/group/demo/method/seed_42/metrics.csv'
    metrics.parent.mkdir(parents=True)
    metrics.write_text('step,reward\n1,2.0\n2,3.0\n')
    env = {name: value for name, value in os.environ.items() if name not in ('THETA_WORKSPACE', 'THETA_DATA_DIR')}

    def command(*args):
        process = subprocess.run([sys.executable, str(REPO / 'run_pipeline.py'), *args], cwd=nested, env=env,
                                 capture_output=True, text=True, timeout=60)
        assert process.returncode == 0, process.stderr
        return process.stdout

    assert [(row['group'], row['experiment_id']) for row in json.loads(command('runs', 'list'))] == [('group', 'demo')]
    assert json.loads(command('runs', 'show', 'group/demo'))['agents'] == {'method': ['seed_42']}
    report = json.loads(command('runs', 'metrics', 'group/demo', 'method', '--since', '1'))
    assert report['metrics'] == [{'step': '2', 'reward': '3.0'}]
    assert report['version'] == 'seed_42'
    result = command('python', '-c', 'import os,sys; print(sys.executable); print(os.environ["THETA_WORKSPACE"])')
    assert result.splitlines() == [sys.executable, str(workspace.root)]
