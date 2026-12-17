"""Completion evidence shared by remote Monitor and Results views."""


def results_complete(record: dict) -> bool:
    """Only a committed final artifact manifest marks a remote result complete.

    Scratch executions seal their publication after every producer has closed and
    stage-out drains. Shared-workspace executions finalize an artifact manifest receipt.
    Scheduler status describes the allocation, not the downloaded result snapshot.
    """
    publication = record.get('publication_manifest') or {}
    if record.get('execution_policy') or publication or record.get('publication_state'):
        return publication.get('sealed') is True or record.get('publication_state') == 'sealed'
    return record.get('artifacts_finalized') is True


def execution_terminal(record: dict) -> bool:
    """Scheduler termination is independent of publication completeness."""
    from .execution import TERMINAL
    if record.get('state') == 'submission_failed':
        return True
    state = record.get('scheduler_state')
    # A worker can finish before its allocation; prefer scheduler evidence.
    return state in TERMINAL or (not state and record.get('state') in TERMINAL)


def results_available(record: dict) -> bool:
    """Results may be inspected after termination even when stage-out failed.

    This grants read access to the downloaded snapshot, never cleanup eligibility
    or permission to synthesize a sealed publication.
    """
    return results_complete(record) or execution_terminal(record)


# A launch shows its furthest-along active job's state: running while any of its jobs runs.
_ACTIVE_ORDER = ('running', 'completing', 'configuring', 'suspended', 'requeued', 'requeue_hold',
                 'pending', 'queued', 'submitting', 'prepared')


def launch_view(records: list[dict]) -> dict:
    """One remote run for the executions sharing a result folder: the jobs of one launch.

    A launch split one job per method has a receipt per job. The view is the first job's record
    with the launch's combined state: active while any job is, complete once every job's results
    are, and the first failure otherwise. ``members`` lists every job's own record.
    """
    if len(records) == 1:
        return dict(records[0])
    view = {**records[0], 'members': [dict(record) for record in records]}
    active = [record for record in records if not execution_terminal(record)]
    if active:
        def rank(record):
            state = record.get('scheduler_state') or record.get('state')
            return _ACTIVE_ORDER.index(state) if state in _ACTIVE_ORDER else len(_ACTIVE_ORDER)
        source = min(active, key=rank)
    else:
        source = next((record for record in records
                       if (record.get('scheduler_state') or record.get('state')) not in ('completed', None)), records[0])
    for key in ('state', 'scheduler_state', 'scheduler_state_raw', 'scheduler_reason', 'scheduler_exit_code',
                'termination_reason'):
        view.pop(key, None)
        if key in source:
            view[key] = source[key]
    errors = [record['status_error'] for record in records if record.get('status_error')]
    view.pop('status_error', None)
    if errors:
        view['status_error'] = errors[0]
    complete = all(results_complete(record) for record in records)
    view['publication_manifest'] = {'sealed': complete}
    view['publication_state'] = 'sealed' if complete else ('incomplete' if not active else 'publishing')
    view['artifacts_finalized'] = all(record.get('artifacts_finalized') for record in records)
    # The launch's configuration holds every job's method.
    configs = [record.get('config') or {} for record in records]
    if configs[0]:
        methods = {}
        for config in configs:
            methods.update(config.get('methods') or {})
        view['config'] = {**configs[0], 'methods': methods}
    view['job_id'] = ', '.join(str(record['job_id']) for record in records if record.get('job_id')) or None
    return view
