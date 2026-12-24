"""Queued site syncs: callers submit a request and wait; one process at a time drains the queue.

Without a queue, every caller (the Monitor, a CLI sync, an agent) raced for the transfer lock
and a loser either failed or blocked without knowing why. Here a caller adds its request to
`.thetaide/site-sync-queue.json` and waits. Whoever holds the drainer lock runs queued requests
oldest first until its own request is done, then hands the role to the next waiting caller.

When a sync finishes, every waiting request it covers is answered with that sync's result and
never runs. A sync covers a request when both read the same remote checkout, the sync started
after the request was submitted (so it lists everything the request could have seen), its mode
is at least the request's (results include metrics), it fetched diagnostics if the request
wants them, and its scope contains the request's (an unscoped sync contains every scope).
A request identical to one still waiting joins it instead of queueing again.
"""
from __future__ import annotations

import fcntl
import json
import os
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

from . import transfer_output
from .storage import read_json, write_json

QUEUE = '.thetaide/site-sync-queue.json'
QUEUE_LOCK = '.thetaide/site-sync-queue.lock'
DRAINER_LOCK = '.thetaide/site-sync-drainer.lock'
TERMINAL = ('done', 'satisfied', 'failed', 'cancelled', 'abandoned')
MODES = {'metrics': 0, 'results': 1}
SCOPE_KEYS = ('execution_id', 'experiment', 'launch')
KEEP_SECONDS = 3600  # answered requests stay visible for an hour


@contextmanager
def _queue(root):
    """The queue document, read and written under its own short-held lock."""
    lock = Path(root) / QUEUE_LOCK
    lock.parent.mkdir(parents=True, exist_ok=True)
    with lock.open('a') as stream:
        fcntl.flock(stream, fcntl.LOCK_EX)
        try:
            path = Path(root) / QUEUE
            state = read_json(path) or {}
            state.setdefault('requests', [])
            yield state
            write_json(path, state)
        finally:
            fcntl.flock(stream, fcntl.LOCK_UN)


@contextmanager
def _drainer(root):
    """Yield True to the one process allowed to run syncs, False to everyone else."""
    path = Path(root) / DRAINER_LOCK
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('a') as stream:
        try:
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
            return
        try:
            yield True
        finally:
            fcntl.flock(stream, fcntl.LOCK_UN)


def _alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def target(root, site):
    """The remote checkout a site reads: profiles sharing one checkout list the same executions."""
    from .transfer import connection
    config = connection(root, site)
    return f'{config["host"]}:{config["remote_root"]}'


def covers(sync, request):
    if sync['target'] != request['target'] or sync['started_at'] < request['submitted_at']:
        return False
    if MODES[sync['mode']] < MODES[request['mode']] or (request['diagnostics'] and not sync['diagnostics']):
        return False
    return not any(sync['scope'].values()) or sync['scope'] == request['scope']


def _tidy(state, now):
    """Requeue syncs whose drainer died; drop requests nobody waits for; forget old answers."""
    for request in state['requests']:
        if request['state'] == 'running' and not _alive(request['drainer']):
            request.update(state='queued', drainer=None, started_at=None)
        if request['state'] == 'queued':
            request['waiters'] = [pid for pid in request['waiters'] if _alive(pid)]
            if not request['waiters']:
                request.update(state='abandoned', finished_at=now)
    state['requests'] = [request for request in state['requests']
                         if request['state'] not in TERMINAL or now - (request.get('finished_at') or now) < KEEP_SECONDS]


def submit(root, site, mode='metrics', *, execution_id=None, experiment=None, launch=None, diagnostics=False):
    """Queue a sync (or join an identical waiting one); return its request id."""
    if mode not in MODES: raise ValueError('Unknown sync mode')
    scope = {'execution_id': execution_id, 'experiment': experiment, 'launch': launch}
    request = {'site': site, 'target': target(root, site), 'mode': mode, 'scope': scope, 'diagnostics': bool(diagnostics)}
    now = time.time()
    with _queue(root) as state:
        _tidy(state, now)
        for waiting in state['requests']:
            if waiting['state'] == 'queued' and all(waiting[key] == request[key] for key in request):
                waiting['waiters'].append(os.getpid())
                return waiting['id']
        request.update(id=uuid.uuid4().hex, state='queued', submitted_at=now, waiters=[os.getpid()],
                       drainer=None, started_at=None, finished_at=None, result=None, error=None, satisfied_by=None)
        state['requests'].append(request)
        return request['id']


def _find(state, request_id):
    return next((request for request in state['requests'] if request['id'] == request_id), None)


def _drain(root, own_id, *, cancel_event=None, progress=None):
    """Run queued syncs oldest first until `own_id` is answered."""
    from . import transfer
    while True:
        with _queue(root) as state:
            _tidy(state, time.time())
            own = _find(state, own_id)
            if own is None or own['state'] in TERMINAL:
                return
            request = next(request for request in state['requests'] if request['state'] == 'queued')
            request.update(state='running', drainer=os.getpid(), started_at=time.time())
            request = dict(request)
        mine = request['id'] == own_id
        if not mine:
            transfer_output.emit(f'Running an earlier queued sync first: {request["site"]} '
                                 f'({request["mode"]}, {_describe(request["scope"])})')
        try:
            result = transfer.sync(root, request['site'], request['mode'], diagnostics=request['diagnostics'],
                                   **{key: value for key, value in request['scope'].items() if value},
                                   cancel_event=cancel_event if mine else None, progress=progress if mine else None,
                                   waiting=lambda: transfer_output.emit('Waiting for another transfer to finish…'))
        except Exception as exc:
            with _queue(root) as state:
                _find(state, request['id']).update(state='failed', error=str(exc) or type(exc).__name__,
                                                   finished_at=time.time())
            if mine or (cancel_event and cancel_event.is_set()):
                return
            continue
        with _queue(root) as state:
            now = time.time()
            result = json.loads(json.dumps(result, default=str))  # stored in the queue document
            _find(state, request['id']).update(state='done', result=result, finished_at=now)
            for other in state['requests']:
                if other['state'] == 'queued' and covers(request, other):
                    other.update(state='satisfied', result=result, satisfied_by=request['id'], finished_at=now)


def _describe(scope):
    named = [f'{key} {value}' for key, value in scope.items() if value]
    return ', '.join(named) or 'everything'


def run(root, site, mode='metrics', *, execution_id=None, experiment=None, launch=None, diagnostics=False,
        cancel_event=None, progress=None, waiting=None, poll_seconds=0.5):
    """Queue a sync and return its result, from the sync that ran for it or a later one covering it.

    `waiting` is called once if the request has to wait behind other syncs.
    """
    root = Path(root).resolve()
    request_id = submit(root, site, mode, execution_id=execution_id, experiment=experiment, launch=launch,
                        diagnostics=diagnostics)
    told = None
    while True:
        with _queue(root) as state:
            request = _find(state, request_id)
            if request is None:
                raise RuntimeError('The queued sync request disappeared')
            ahead = [other for other in state['requests'] if other['state'] in ('queued', 'running')
                     and other['submitted_at'] < request['submitted_at']]
            if request['state'] == 'queued' and cancel_event is not None and cancel_event.is_set():
                if request['waiters'] == [os.getpid()]:
                    request.update(state='cancelled', finished_at=time.time())
                else:
                    request['waiters'].remove(os.getpid())
                raise RuntimeError('Transfer cancelled')
        if request['state'] in ('done', 'satisfied'):
            if request['state'] == 'satisfied':
                transfer_output.emit(f'Answered by a sync that started after this request: {request["satisfied_by"]}')
            return request['result']
        if request['state'] in ('failed', 'cancelled', 'abandoned'):
            raise RuntimeError(request['error'] or f'Sync {request["state"]}')
        with _drainer(root) as draining:
            if draining:
                _drain(root, request_id, cancel_event=cancel_event, progress=progress)
                continue
        position = len(ahead)
        if told is None and waiting is not None:
            waiting()
        if position != told:
            transfer_output.emit(f'Queued behind {position} sync{"s" if position != 1 else ""}…' if position
                                 else 'Waiting for the running sync to finish…')
            told = position
        time.sleep(poll_seconds)


def queued(root):
    """The waiting, running and recent requests, oldest first."""
    with _queue(root) as state:
        _tidy(state, time.time())
        return [{key: request[key] for key in ('id', 'site', 'mode', 'scope', 'state', 'submitted_at', 'started_at',
                                               'finished_at', 'satisfied_by', 'error')}
                for request in state['requests']]
