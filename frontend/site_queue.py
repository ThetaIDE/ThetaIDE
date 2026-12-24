"""Site-submission jobs managed by the same detached owner as local training."""
from pathlib import Path
import shutil
import sys
import time
import uuid

from PyQt6.QtCore import QFileSystemWatcher, QProcess
from src.app.sites import detached
from src.app.sites.storage import read_json
from src.app.workspace import PROJECT_ROOT


def watch_receipts(manager):
    watcher = QFileSystemWatcher(manager)

    def changed(directory):
        job = manager.jobs.get(Path(directory).name)
        if job is not None:
            refresh(manager, job)

    watcher.directoryChanged.connect(changed)
    return watcher


def recover(manager):
    from src.app.services.terminal_runs import process_alive
    for job in manager.jobs.values():
        if not job.get('request', {}).get('site_ticket') or job['status'] in ('completed', 'cancelled'):
            continue
        directory = manager.jobs_dir / 'site-launch' / job['job_id']
        if not directory.is_dir():
            continue
        receipt = read_json(directory / 'status.json')
        if receipt.get('state') in ('queued', 'staging', 'submitting') and job['status'] != 'queued':
            if process_alive(job.get('pid'), None) is False:
                state = 'unconfirmed' if receipt['state'] == 'submitting' else 'failed'
                detached.status(directory, state, error='Submission worker stopped before acknowledgment')
            else:
                job.update(status='running', finished=None, error=None)
                manager._save(job)
        manager._site_watcher.addPath(str(directory))
        refresh(manager, job)


def enqueue(manager, site, experiment, overrides=(), *, start=True, _request_id=None):
    request_id = uuid.UUID(_request_id) if _request_id else uuid.uuid4()
    if isinstance(experiment, list):
        return [enqueue(manager, site, name, overrides, start=start,
                        _request_id=uuid.uuid5(request_id, str(index)).hex)
                for index, name in enumerate(experiment)]
    ticket = request_id.hex
    directory = manager.jobs_dir / 'site-launch' / ticket
    log = manager.jobs_dir / (ticket + '.log')
    if ticket not in manager.jobs:
        manager.trash_old_logs()
        try:
            request = detached.freeze(manager.project_root, directory, site, experiment, overrides)
            detached.status(directory, 'queued', site=request['site'], experiment=experiment, log=str(log))
            job = dict(job_id=ticket, status='queued', created=time.time(), group='site-launch',
                       experiment=experiment, experiment_id=ticket, agents=[],
                       request=dict(request, local=False, site_ticket=True))
            manager._save(job, queue_order=[*manager.queue_order, ticket])
        except BaseException:
            shutil.rmtree(directory, ignore_errors=True)
            raise
        manager._site_watcher.addPath(str(directory))
        if start:
            manager.queue_running = True
        manager._emit_queue()
    return dict(ticket=ticket, log=str(log), status=str(directory / 'status.json'))


def refresh(manager, job):
    directory = manager.jobs_dir / 'site-launch' / job['job_id']
    record = read_json(directory / 'status.json')
    if not record:
        return
    state = record['state']
    if state in ('submitted', 'failed', 'cancelled') and str(directory) in manager._site_watcher.directories():
        manager._site_watcher.removePath(str(directory))
    if job['request'].get('receipt') == record:
        return
    if state in ('submitted', 'failed'):
        job.update(status='completed' if state == 'submitted' else 'failed',
                   finished=time.time(), error=record.get('error'))
    elif state in ('accepted', 'unconfirmed'):
        job.update(status='submitted')  # The runner can exit while the cluster owns the submission.
    job['request']['receipt'] = record
    manager._save(job)
    manager._emit_queue()


def start(manager):
    if manager._site_process is not None or any(j['request'].get('site_ticket') for j in manager.active_jobs()):
        return
    first = manager.jobs[manager.queue_order[0]]['request']
    batch = []
    for key in manager.queue_order:
        job = manager.jobs[key]
        if any(job['request'].get(k) != first.get(k) for k in ('site_ticket', 'site', 'command', 'connection')):
            break
        batch.append(job)
    directories = []
    for job in batch:
        job.update(status='running', started=time.time())
        manager._save(job, queue_order=manager.queue_order[1:])
        directories.append(manager.jobs_dir / 'site-launch' / job['job_id'])
    process = QProcess(manager)
    manager._site_process = process
    process.setWorkingDirectory(str(PROJECT_ROOT))
    process.setStandardOutputFile(str(directories[0] / 'worker.log'))
    process.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)

    def finished(*_):
        if manager._site_process is not process:
            return
        manager._site_process = None
        for directory, job in zip(directories, batch):
            state = read_json(directory / 'status.json').get('state')
            if state in ('queued', 'staging'):
                detached.status(directory, 'failed', error='Staging worker stopped. See ' + str(directories[0] / 'worker.log'))
            elif state == 'submitting':
                detached.status(directory, 'unconfirmed', error='Lost connection during submission')
            refresh(manager, job)
        process.deleteLater()
        manager._start_next_queued()
        manager._emit_queue()

    def started():
        for job in batch:
            job['pid'] = int(process.processId())
            manager._save(job)

    process.finished.connect(finished)
    process.errorOccurred.connect(lambda error: finished() if error == QProcess.ProcessError.FailedToStart else None)
    process.started.connect(started)
    process.start(sys.executable, ['-m', 'src.app.sites.detached', str(manager.project_root), *map(str, directories)])
    manager._emit_queue()
