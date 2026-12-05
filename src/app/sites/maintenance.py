"""Ownership/reference based maintenance; unclassified files are inventory-only."""
import re
import shutil
import time
from pathlib import Path

from .bundle import MANIFEST
from .storage import read_json, results_relative, results_root, transfer_lock, workspace_id, safe_path


def inventory(root):
    root = Path(root)
    return {'unmanaged': [str(path.relative_to(root)) for pattern in (results_relative(root, 'sites/*/workspace'), results_relative(root, 'sites/.sync/*'), '.thetaide/uploads/*')
                          for path in root.glob(pattern) if not (path / '.theta-managed.json').is_file()],
            'note': 'Paths without a Theta lease are preserved. Export live studies on their owning compute node; do not open NFS WAL from login.'}


def collect(root, *, apply=False, temporary_only=False):
    """Only expired owned leases and unreferenced managed archives are candidates."""
    root = Path(root)
    with transfer_lock(root):
        project = workspace_id(root)
        records = [read_json(path) for path in (results_root(root) / 'sites').glob('*/submission.json')]
        pinned = {record.get('bundle_sha256') for record in records if not record.get('remote_cleaned_at') and record.get('state') != 'submission_failed'}
        pinned.add(read_json(root / MANIFEST).get('bundle_sha256'))
        candidates = []
        for directory in (list((results_root(root) / 'sites/.sync').glob('*')) + list((root / '.thetaide/uploads').glob('*')))[:100]:
            try: safe_path(root, directory.relative_to(root).as_posix())
            except ValueError: continue
            lease = read_json(directory / '.theta-managed.json')
            if lease.get('project_id') == project and lease.get('expires_at', float('inf')) < time.time():
                candidates.append(directory)
        store_owned = read_json(root / '.thetaide/bundles/ownership.json').get('project_id') == project
        for archive in ([] if temporary_only or not store_owned else (root / '.thetaide/bundles').glob('*.zip')):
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
