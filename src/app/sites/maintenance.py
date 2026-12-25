"""Ownership/reference based maintenance; unclassified files are inventory-only."""
import re
import shutil
import time
from pathlib import Path

from .bundle import MANIFEST
from .storage import read_json, results_relative, results_root, safe_path, transfer_lock, workspace_id


def inventory(root):
    root = Path(root)
    return {'unmanaged': [str(path.relative_to(root)) for pattern in (results_relative(root, 'sites/*/workspace'), results_relative(root, 'sites/.sync/*'), '.thetaide/uploads/*')
                          for path in root.glob(pattern) if not (path / '.theta-managed.json').is_file()],
            'note': 'Paths without a Theta lease are preserved. Export live studies on their owning compute node; do not open NFS WAL from login.'}


def ended(record):
    """Whether the scheduler confirmed that a job ended. It then reads neither its bundle archive nor its inputs again."""
    from .execution import TERMINAL
    return record.get('state') in TERMINAL and record.get('scheduler_state') in TERMINAL


def collect(root, *, apply=False, locked=False):
    """Only expired owned leases and unreferenced managed archives are candidates.

    `locked` says the caller already holds the project's transfer lock.
    """
    root = Path(root)
    if not locked:
        with transfer_lock(root):
            return collect(root, apply=apply, locked=True)
    project = workspace_id(root)
    records = [read_json(path) for path in (results_root(root) / 'sites').glob('*/submission.json')]
    pinned = {record.get('bundle_sha256') for record in records
              if not record.get('remote_cleaned_at') and record.get('state') != 'submission_failed' and not ended(record)}
    pinned.add(read_json(root / MANIFEST).get('bundle_sha256'))
    candidates = []
    for directory in (list((results_root(root) / 'sites/.sync').glob('*')) + list((root / '.thetaide/uploads').glob('*')))[:100]:
        try: safe_path(root, directory.relative_to(root).as_posix())
        except ValueError: continue
        lease = read_json(directory / '.theta-managed.json')
        if lease.get('project_id') == project and lease.get('expires_at', float('inf')) < time.time():
            candidates.append(directory)
    store_owned = read_json(root / '.thetaide/bundles/ownership.json').get('project_id') == project
    for archive in ([] if not store_owned else (root / '.thetaide/bundles').glob('*.zip')):
        if not archive.is_symlink() and re.fullmatch(r'[a-f0-9]{64}', archive.stem) and archive.stem not in pinned:
            # Only the archive store is managed; no generic source-tree collection.
            candidates.append(archive)
    result = []
    for path in candidates:
        size = path.stat().st_size if path.is_file() else sum(p.stat().st_size for p in path.rglob('*') if p.is_file() and not p.is_symlink())
        result.append({'path': str(path.relative_to(root)), 'bytes': size})
        if apply:
            if path.is_file(): path.unlink()
            elif not path.is_symlink(): shutil.rmtree(path)
    return {'apply': apply, 'candidates': result, **inventory(root)}


# A transfer lease lasts this long unless its sync renews it (every 5 minutes while it downloads).
# A sync that dies mid-way (a dropped VPN) cannot release its lease; it blocks cleanup and
# object collection of the publications it pins only until it expires.
LEASE_SECONDS = 900

# Objects one collection pass removes at most, so a listing stays inside the SSH timeout.
COLLECT_BATCH_FILES = 5000

OBJECT_NAME = re.compile(r'[a-f0-9]{64}')


def active_leases(root, execution_id=None):
    """Live transfer leases that pin `execution_id`'s publication, or any publication when None.

    A lease names the executions whose published files its listing offered; a lease that names
    none pins every publication.
    """
    leases = []
    for path in (results_root(root) / 'sites/.sync').glob('*/.theta-managed.json'):
        lease = read_json(path)
        if lease.get('expires_at', 0) < time.time():
            continue
        pinned = lease.get('executions')
        if execution_id is None or pinned is None or execution_id in pinned:
            leases.append(path)
    return leases


def leased_objects(root, execution_id):
    """Object names that live transfer leases pin in `execution_id`'s publication.

    None when a lease pins the publication without naming its objects: then nothing may go.
    """
    pinned = set()
    for path in active_leases(root, execution_id):
        objects = read_json(path).get('objects')
        if objects is None:
            return None
        pinned.update(objects.get(execution_id, ()))
    return pinned


def drop_unreferenced(directory, keep, limit=COLLECT_BATCH_FILES):
    """Delete up to `limit` objects in `directory` whose names are not in `keep`; return (files, bytes)."""
    removed = freed = 0
    if not directory.is_dir():
        return removed, freed
    for path in directory.iterdir():
        if removed >= limit:
            break
        if OBJECT_NAME.fullmatch(path.name) and path.name not in keep and path.is_file() and not path.is_symlink():
            freed += path.stat().st_size
            path.unlink()
            removed += 1
    return removed, freed


def collect_terminated(root, records, limit=COLLECT_BATCH_FILES):
    """Free objects that terminated executions' publications no longer reference.

    A running publisher collects its own stale objects; one that died (a failed job, a full quota)
    never will. A terminated publication never changes again, so what its manifest does not
    reference, and no live lease pins, is garbage. The caller holds the project's transfer lock.
    """
    removed = freed = 0
    for record in records:
        if removed >= limit:
            break
        policy = record.get('execution_policy')
        if not policy or record.get('remote_cleaned_at') or not ended(record):
            continue
        directory = results_root(policy['work_root']) / 'sites' / record['execution_id']
        publication = read_json(directory / 'publication.json')
        if not publication.get('files'):
            continue
        pinned = leased_objects(root, record['execution_id'])
        if pinned is None:
            continue
        referenced = {Path(chunk['source']).name for item in publication['files'] for chunk in item['chunks']}
        files, size = drop_unreferenced(directory / 'objects', referenced | pinned, limit - removed)
        removed += files
        freed += size
    return {'files': removed, 'bytes': freed}


def collect_inputs(root):
    """Free the staged inputs of every ended job, and the stored datasets no job links any more.

    A job copies its inputs to its node when it starts. One cancelled in the queue publishes no
    results whose cleanup would free them. The caller holds the project's transfer lock.
    """
    from .policy import INPUT_OBJECTS, collect_input_objects
    removed, stores = 0, set()
    for path in (results_root(root) / 'sites').glob('*/submission.json'):
        record = read_json(path)
        if not record.get('execution_policy'):
            continue
        work = Path(record['execution_policy']['work_root'])
        stores.add(work / INPUT_OBJECTS)
        inputs = work / 'inputs' / path.parent.name
        if ended(record) and inputs.is_dir() and not inputs.is_symlink():
            shutil.rmtree(inputs)
            removed += 1
    return {'executions': removed, 'objects': sum(collect_input_objects(store) for store in stores)}
