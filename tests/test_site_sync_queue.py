"""Queued site syncs: one drainer, merged duplicates, requests answered by a covering sync."""
import os
import threading
import time

import pytest

from src.app.sites import sync_queue, transfer


@pytest.fixture
def fake(monkeypatch, tmp_path):
    """transfer.sync stand-in: records each call and blocks while `gate` is closed."""
    calls, gate = [], threading.Event()
    gate.set()

    def sync(root, site, mode, **kwargs):
        scope = {key: kwargs.get(key) for key in sync_queue.SCOPE_KEYS}
        calls.append((site, mode, scope))
        gate.wait(10)
        if site == 'broken':
            raise RuntimeError('site unreachable')
        return {'site': site, 'mode': mode, 'scope': scope, 'call': len(calls)}

    monkeypatch.setattr(transfer, 'sync', sync)
    monkeypatch.setattr(sync_queue, 'target', lambda root, site: 'arc:/control')
    return tmp_path, calls, gate


def background(results, *args, **kwargs):
    def call():
        try:
            results.append(sync_queue.run(*args, poll_seconds=0.02, **kwargs))
        except Exception as exc:
            results.append(exc)
    thread = threading.Thread(target=call)
    thread.start()
    return thread


def wait_for(condition):
    deadline = time.monotonic() + 10
    while not condition():
        assert time.monotonic() < deadline
        time.sleep(0.01)


def test_one_request_runs_once(fake):
    root, calls, _ = fake
    result = sync_queue.run(root, 'arc', 'results', experiment='g/e', poll_seconds=0.02)
    assert result['call'] == 1 and calls == [('arc', 'results', {'execution_id': None, 'experiment': 'g/e', 'launch': None})]
    assert [request['state'] for request in sync_queue.queued(root)] == ['done']


def test_identical_waiting_requests_share_one_sync(fake):
    root, calls, gate = fake
    gate.clear()
    first, waiting = [], []
    threads = [background(first, root, 'arc', 'metrics', experiment='g/running')]
    wait_for(lambda: len(calls) == 1)
    threads += [background(waiting, root, 'arc', 'results', experiment='g/e') for _ in range(2)]
    wait_for(lambda: sum(request['state'] == 'queued' for request in sync_queue.queued(root)) == 1
             and len(sync_queue.queued(root)) == 2)
    gate.set()
    for thread in threads: thread.join(10)
    assert len(calls) == 2  # the running sync, then one sync for both identical requests
    assert waiting[0] == waiting[1] and waiting[0]['scope']['experiment'] == 'g/e'


def test_a_later_full_sync_answers_waiting_scoped_requests(fake):
    root, calls, gate = fake
    gate.clear()
    first, full, scoped = [], [], []
    threads = [background(first, root, 'arc', 'metrics', experiment='g/running')]
    wait_for(lambda: len(calls) == 1)
    # Queued in this order while the first sync runs: a full results sync, then a narrower request.
    threads.append(background(full, root, 'arc', 'results'))
    wait_for(lambda: len(sync_queue.queued(root)) == 2)
    threads.append(background(scoped, root, 'arc', 'metrics', experiment='g/e'))
    wait_for(lambda: len(sync_queue.queued(root)) == 3)
    gate.set()
    for thread in threads: thread.join(10)
    # The full sync started after the scoped request was queued, so it covers it: two syncs, not three.
    assert [call[2]['experiment'] for call in calls] == ['g/running', None]
    assert scoped[0] == full[0]
    states = {request['scope']['experiment']: request for request in sync_queue.queued(root)}
    assert states['g/e']['state'] == 'satisfied'


def test_a_sync_that_started_before_a_request_does_not_answer_it(fake):
    root, calls, gate = fake
    gate.clear()
    full, scoped = [], []
    threads = [background(full, root, 'arc', 'results')]
    wait_for(lambda: len(calls) == 1)
    threads.append(background(scoped, root, 'arc', 'metrics', experiment='g/e'))
    wait_for(lambda: len(sync_queue.queued(root)) == 2)
    gate.set()
    for thread in threads: thread.join(10)
    assert len(calls) == 2 and scoped[0]['scope']['experiment'] == 'g/e'


def test_metrics_do_not_answer_results_and_other_checkouts_are_separate(fake):
    request = {'target': 'arc:/control', 'submitted_at': 1.0, 'mode': 'results', 'diagnostics': False,
               'scope': {'execution_id': None, 'experiment': None, 'launch': None}}
    sync = {**request, 'started_at': 2.0}
    assert sync_queue.covers(sync, request)
    assert not sync_queue.covers({**sync, 'mode': 'metrics'}, request)
    assert not sync_queue.covers({**sync, 'target': 'other:/control'}, request)
    assert not sync_queue.covers({**sync, 'scope': {**request['scope'], 'experiment': 'g/e'}}, request)
    assert not sync_queue.covers(sync, {**request, 'diagnostics': True})


def test_a_failed_sync_fails_only_its_own_request(fake):
    root, calls, gate = fake
    gate.clear()
    first, broken, healthy = [], [], []
    threads = [background(first, root, 'arc', 'metrics', experiment='g/running')]
    wait_for(lambda: len(calls) == 1)
    threads.append(background(broken, root, 'broken', 'metrics'))
    wait_for(lambda: len(sync_queue.queued(root)) == 2)
    threads.append(background(healthy, root, 'arc', 'metrics', experiment='g/e'))
    wait_for(lambda: len(sync_queue.queued(root)) == 3)
    gate.set()
    for thread in threads: thread.join(10)
    assert isinstance(broken[0], RuntimeError) and 'site unreachable' in str(broken[0])
    assert healthy[0]['scope']['experiment'] == 'g/e'


def test_a_sync_left_running_by_a_dead_drainer_runs_again(fake):
    root, calls, _ = fake
    request_id = sync_queue.submit(root, 'arc', 'metrics')
    with sync_queue._queue(root) as state:
        request = sync_queue._find(state, request_id)
        request.update(state='running', drainer=2 ** 22 + 12345, started_at=time.time())  # no such process
    result = sync_queue.run(root, 'arc', 'metrics', poll_seconds=0.02)
    assert result['call'] == 1 and len(calls) == 1


def test_requests_whose_callers_died_are_dropped(fake):
    root, calls, _ = fake
    request_id = sync_queue.submit(root, 'arc', 'metrics', experiment='g/orphan')
    with sync_queue._queue(root) as state:
        sync_queue._find(state, request_id)['waiters'] = [2 ** 22 + 12345]
    sync_queue.run(root, 'arc', 'metrics', poll_seconds=0.02)
    states = {request['scope']['experiment']: request['state'] for request in sync_queue.queued(root)}
    assert states == {'g/orphan': 'abandoned', None: 'done'} and len(calls) == 1
