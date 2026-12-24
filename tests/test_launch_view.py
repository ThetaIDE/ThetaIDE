"""A launch split one job per method is one run: one result folder, one remote view, one stamp."""
import json

from frontend.model import disk_run, remote_run_is_active
from src.app.services import catalog
from src.app.sites.result_state import launch_view, results_available, results_complete
from src.app.workspace import workspace_layout

STAMP = 'c' * 32


def job(execution_id, method, state, sealed=False):
    return {'execution_id': execution_id, 'group': 'group', 'result_experiment_id': 'exp/' + STAMP,
            'experiment': 'group/exp', 'state': state, 'scheduler_state': state, 'job_id': execution_id[:3],
            'publication_manifest': {'sealed': sealed}, 'execution_policy': {'runtime': 'scratch'},
            'launch': {'id': STAMP, 'method': method, 'method_dir': method, 'methods': ['first', 'second']},
            'config': {'group': 'group', 'methods': {method: {'model': 'dnn'}}}}


def test_a_launch_is_active_until_every_job_ends_and_complete_once_all_are():
    running = launch_view([job('1' * 32, 'first', 'completed', sealed=True), job('2' * 32, 'second', 'running')])
    assert running['scheduler_state'] == 'running' and remote_run_is_active({'remote': running})
    assert not results_complete(running) and not results_available(running)
    assert list(running['config']['methods']) == ['first', 'second']
    assert [member['execution_id'] for member in running['members']] == ['1' * 32, '2' * 32]
    assert running['job_id'] == '111, 222'
    failed = launch_view([job('1' * 32, 'first', 'completed', sealed=True), job('2' * 32, 'second', 'failed')])
    assert failed['scheduler_state'] == 'failed' and results_available(failed) and not results_complete(failed)
    done = launch_view([job('1' * 32, 'first', 'completed', sealed=True), job('2' * 32, 'second', 'completed', sealed=True)])
    assert results_complete(done)


def test_the_jobs_of_a_launch_list_as_one_run(tmp_path, monkeypatch):
    monkeypatch.setenv('THETA_WORKSPACE', str(tmp_path))
    folder = tmp_path / workspace_layout('results', 'logs/group/exp') / STAMP
    for method in ('first', 'second'):
        (folder / method / 'version_0').mkdir(parents=True)
        (folder / method / 'version_0/metrics.csv').write_text('step,reward\n1,2\n')
    (folder / 'config.yaml').write_text('methods: {first: {model: dnn}, second: {model: dnn}}\n')
    for execution_id in ('1' * 32, '2' * 32):
        (tmp_path / workspace_layout('results', 'sites') / execution_id).mkdir(parents=True)
    state = tmp_path / '.thetaide/logs/clusters/syncs.json'
    state.parent.mkdir(parents=True, exist_ok=True)
    state.write_text(json.dumps({'cluster': {'last_sync': 'now', 'executions': [
        job('1' * 32, 'first', 'running'), job('2' * 32, 'second', 'running')]}}))
    entries = [entry for entry in catalog.list_runs() if entry['group'] == 'group']
    assert len(entries) == 1 and entries[0]['experiment_id'] == 'exp/' + STAMP
    remote = entries[0]['remote']
    assert remote['site'] == 'cluster' and len(remote['members']) == 2
    assert {agent['name'] for agent in entries[0]['agents']} == {'first', 'second'}
    assert disk_run(entries[0])['status'] == 'running'
    roots = {item['root'] for item in catalog.run_manifest('group', 'exp/' + STAMP)['artifacts']}
    assert 'logs' in roots


def test_the_monitor_title_shows_three_characters_of_a_stamp():
    from frontend.monitor.panel import short_run_name
    assert short_run_name('LunarLander/Ruleset/Demo Sweep/' + '415f3895' * 4) == 'LunarLander/Ruleset/Demo Sweep/415…'
    assert short_run_name('exp/20261120-082337_1a2b3c4d') == 'exp/202…'
    assert short_run_name('Demo Sweep') == 'Demo Sweep'
    assert short_run_name('stamp') == 'stamp'


def test_monitor_sources_cover_every_job_of_a_launch(tmp_path):
    from src.app.pipeline.execution_data import synced_execution_sources
    executions = tmp_path / workspace_layout('results', 'executions/group/exp') / STAMP
    for index, method in enumerate(('first', 'second')):
        (executions / f'e{index}').mkdir(parents=True)
        (executions / f'e{index}/manifest.json').write_text(json.dumps({'runs': [
            {'method': method, 'agent': method, 'status': 'running', 'training_seed': index, 'version': 'version_0'}]}))
    found, sources, _ = synced_execution_sources(tmp_path, 'group', 'exp/' + STAMP)
    assert found and [label for label, *_ in sources] == ['first · seed 0', 'second · seed 1']
