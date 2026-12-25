"""Explicit SSH/rsync operations. No networking happens during discovery or imports."""
from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import subprocess
import tempfile
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

from src.app.workspace import LAYOUT_VERSION, workspace_layout

from . import bundle, transfer_output
from .execution import TERMINAL, finalize, launch_files, owned_files, receipt_path, refresh_many, refresh_status
from .storage import (
    clusters,
    digest,
    ledger_path,
    read_json,
    results_relative,
    results_root,
    safe_path,
    syncs_path,
    transfer_lock,
    workspace_id,
    write_json,
)
from .transport import rsync_shell


def configure(root, site, host=None, remote_root=None, python=None, *, user=None, identity_file=None, scheduler=None):
    if host is not None and (not re.fullmatch(r'[A-Za-z0-9_.@-]+', host) or host.startswith('-')):
        raise ValueError('Use an SSH config alias or user@hostname')
    if remote_root is not None and (remote_root == '/' or not remote_root.startswith('/')
                                    or any(part in ('.', '..') for part in remote_root.split('/'))):
        raise ValueError('Remote project directory must be an absolute path without traversal')
    if any(c in (remote_root or '') + (python or '') for c in '\x00\n\r') or python is not None and (not python or python.startswith('-')):
        raise ValueError('Invalid remote path or Python command')
    if user is not None and (not re.fullmatch(r'[A-Za-z0-9_.@-]+', user) or user.startswith('-')):
        raise ValueError('Invalid cluster username')
    if identity_file is not None and (not identity_file or any(c in identity_file for c in '\x00\n\r')):
        raise ValueError('Invalid private key path')
    from .catalog import configure as configure_component
    values = {'host': host, 'remote_root': remote_root and remote_root.rstrip('/'), 'python': python,
              'user': user, 'identity_file': identity_file}
    return configure_component(root, site, {key: value for key, value in values.items() if value is not None},
                               scheduler=scheduler)


def connections(root):
    from src.app.workspace import WorkspacePaths

    from . import profiles
    from .catalog import all_profiles, load
    paths = WorkspacePaths(root)
    available = all_profiles(paths)
    return {selector: load(paths, selector, available=available).get('connection', {})
            for selector in profiles(paths, available=available)}


def connection(root, site):
    from .catalog import load
    config = load(root, site)
    values = config.get('connection') or {}
    if not values.get('host') or not values.get('remote_root'):
        missing = ' and '.join(option for key, option in (('host', '--host'), ('remote_root', '--remote-root')) if not values.get(key))
        raise ValueError(f'Set up your access to {site} first: theta site configure {site.split("/")[0]} with {missing}')
    values = dict(values)
    if config.get('execution') and not Path(values.get('python', 'venv/bin/python3')).is_absolute():
        values['python'] = str(Path(values['remote_root']) / values.get('python', 'venv/bin/python3'))
    if values.get('control_python'):
        values['control_python'] = str(Path(values['remote_root']) / values['control_python'])
    return {**values, '_root': str(Path(root).resolve()), '_shortcuts': config.get('shortcuts', {})}


def ssh(config, arguments, *, input=None, log_stdout=True, binary=False, timeout=180):
    """Run a command in the remote project. `binary` returns stdout as bytes."""
    command = 'cd ' + shlex.quote(config['remote_root']) + ' && ' + shlex.join(arguments)
    from .transport import ssh_arguments
    # A command may wait in silence, for a lock or a composition; keepalives stop an idle timeout from dropping it.
    arguments = [*ssh_arguments(config['_root'], config), '-oServerAliveInterval=15', '-oServerAliveCountMax=8',
                 '--', config['host'], command]
    transfer_output.command(arguments)
    if binary and isinstance(input, str): input = input.encode()
    result = subprocess.run(arguments, input=input, capture_output=True, text=not binary, timeout=timeout)
    stderr = result.stderr.decode(errors='replace') if isinstance(result.stderr, bytes) else result.stderr
    if log_stdout: transfer_output.emit(result.stdout)
    transfer_output.emit(stderr)
    transfer_output.emit(f'Process exited with code {result.returncode}')
    if result.returncode: raise RuntimeError(stderr.strip() or 'Remote command failed')
    return result.stdout


# Commands whose answer is a gzip-compressed JSON document: a listing compresses about tenfold.
COMPRESSED = ('_index',)


def remote(root, site, command, *arguments, input=None):
    config = connection(root, site)
    python = config.get('control_python') or config['python']
    argv = [python, '-m', 'src.app.sites', command, '--root', '.', *arguments]
    if command in COMPRESSED:
        import gzip
        output = ssh(config, argv, input=input, log_stdout=False, binary=True)
        return json.loads(gzip.decompress(output))
    return json.loads(ssh(config, argv, input=input, log_stdout=False))


def require_local_rsync(config):
    executable = config.get('rsync_executable', 'rsync')
    try:
        transfer_output.command([executable, '--version'])
        result = subprocess.run([executable, '--version'], capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ValueError(f'Cannot run configured rsync executable {executable!r}: {exc}') from exc
    output = (result.stdout or '') + (result.stderr or '')
    transfer_output.emit(output)
    match = re.search(r'\brsync\s+version\s+(\d+)\.', output)
    if result.returncode or not match or int(match[1]) < 3:
        resolved = shutil.which(executable) or executable
        detected = output.strip().splitlines()[0] if output.strip() else 'version unavailable'
        raise ValueError(
            f'Theta requires rsync 3 or newer. Configured {executable!r} resolves to {resolved}: {detected}. '
            'On macOS, install with brew install rsync, then set connection.rsync_executable '
            'in the site component to the absolute installed path (usually /opt/homebrew/bin/rsync '
            'on Apple Silicon or /usr/local/bin/rsync on Intel).'
        )
    return executable


def remote_requirements(root, site):
    """Executables the selected scheduler needs remotely, as (command, missing-note) pairs.

    A `None` note marks a required command; a string is printed when an optional one is absent.
    """
    from src.app.workspace import WorkspacePaths

    from .catalog import load
    from .scheduler_api import get_scheduler
    site_config = load(root, site)
    if (site_config.get('scheduler') or 'local') == 'local':
        return []
    provider = get_scheduler(cfg={'site': site_config}, paths=WorkspacePaths(root))
    hook = getattr(provider, 'remote_requirements', None)
    requirements = list(hook(site_config)) if callable(hook) else []
    for item in requirements:
        if (not isinstance(item, (list, tuple)) or len(item) != 2 or not isinstance(item[0], str)
                or not re.fullmatch(r'[A-Za-z0-9_.+-]+', item[0]) or not (item[1] is None or isinstance(item[1], str))):
            raise ValueError(f'Scheduler remote requirement {item!r} must be (command, None | note)')
    return requirements


def check(root, site):
    config = connection(root, site)
    require_local_rsync(config)
    # This check works before the first project upload and does not require Theta remotely.
    requirements = remote_requirements(root, site)
    required = [f'command -v {command}' for command, note in requirements if note is None]
    optional = [f"{{ command -v {command} || printf '%s\\n' {shlex.quote(note)}; }}" for command, note in requirements if note is not None]
    rsync = shlex.quote(config.get('remote_rsync', 'rsync'))
    check_script = ' && '.join([*required, f'{rsync} --version', 'test -w .', *optional])
    output = ssh(config, ['bash', '-lc', check_script])
    if not re.search(r'version\s+[3-9]\.', output): raise ValueError('Remote rsync must be version 3 or newer')
    python_version = ssh(config, [config.get('control_python') or config['python'], '--version']).strip()
    return {'site': site, 'checks': output.strip(), 'python': python_version}


DATASET_ROOT = workspace_layout('datasets')
ARCHIVES = '.thetaide/bundles'
UPLOADS = '.thetaide/uploads'
# An upload stays this long, so the command its push returned can still run it.
UPLOAD_SECONDS = 7 * 86400
# Whoever activates a bundle holds this lock, and a launch keeps it until its jobs are submitted.
LAUNCH_LOCK = '.thetaide/site-launch.lock'
# A push waits this long for a launch that is submitting.
LAUNCH_LOCK_SECONDS = 600
# Runs its arguments under the launch lock: LOCK SECONDS COMMAND...
_WHEN_NO_LAUNCH_SUBMITS = '''
exec 9>>"$0"
flock -w "$1" -E 75 9; status=$?
if [ "$status" = 75 ]; then echo 'Another launch is still submitting. Push again when it has finished.' >&2; fi
[ "$status" = 0 ] || exit "$status"
shift
exec "$@"
'''


def _require_remote_layout(identity, remote_root):
    """A remote root keeps the workspace layout it was made with; an older one is refused."""
    if identity and identity.get('layout') != LAYOUT_VERSION:
        raise ValueError(f'Remote directory {remote_root} uses workspace layout {identity.get("layout")!r}, '
                         f'not {LAYOUT_VERSION}; set the site\'s connection.remote_root to a new directory')


def _upload_bases(config, project_id):
    # A staging tree can provide matching files even if activation never ran.
    # Rsync checks each candidate file by checksum, and activation verifies the bundle.
    probe = r"""
if [ -f "$2" ]; then
    cat -- "$2" || exit
else
    printf '{}'
fi
candidates=()
for candidate in "$1"/*; do
    [[ ${candidate##*/} =~ ^[0-9a-f]{32}$ && ! -L "$candidate" &&
       -f "$candidate/.theta-managed.json" && -f "$candidate/.thetaide/bundle.json" ]] || continue
    candidates+=("$candidate")
done
latest=
if (( ${#candidates[@]} )); then
    latest=$(ls -1td -- "${candidates[@]}" 2>/dev/null | head -n 1)
fi
printf '\n%s\n' "${latest##*/}"
"""
    output = ssh(config, ['bash', '-c', probe, 'theta-upload-probe', UPLOADS, workspace_layout('identity')], log_stdout=False)
    identity, _, latest = output.removesuffix('\n').rpartition('\n')
    existing = json.loads(identity)
    _require_remote_layout(existing, config['remote_root'])
    if existing.get('id') and existing['id'] != project_id:
        raise ValueError('Remote directory belongs to another project; choose a new directory')
    remote_root = config['remote_root']
    bases = [remote_root]
    if re.fullmatch(r'[0-9a-f]{32}', latest):
        bases.append(f'{remote_root}/{UPLOADS}/{latest}')
    return bases


def submission_python(config, manifest):
    """The interpreter that submits a bundle: the recipe's `site.connection.python`, else the site profile's."""
    python = manifest['experiment'].get('python')
    if not python:
        return config['python']
    return str(Path(config['remote_root']) / python) if '/' in python else python


def push(root, site, experiment, *, overrides=(), datasets=False, live_output=False, defer_activation=False):
    """Upload one experiment; optionally return a command to activate it in an allocation."""
    root = Path(root).resolve()
    config = connection(root, site)
    def announce(message):
        transfer_output.emit(message)
        if live_output: print(message, flush=True)
    announce('Checking local rsync...')
    require_local_rsync(config)
    # A launch outranks a background sync: wait for it instead of failing.
    def waiting(): announce('Waiting for a site sync to finish...')
    with transfer_lock(root, waiting=waiting), tempfile.TemporaryDirectory(prefix='theta-push-') as temporary:
        stage = Path(temporary)
        announce(f'Building the bundle of {experiment}...')
        manifest = bundle.prepare(root, experiment, overrides, stage)
        if manifest['experiment']['site'] != site:
            raise ValueError(f'{manifest["experiment"]["selector"]} runs on site {manifest["experiment"]["site"]}, not {site}')
        # Transfer a frozen list, not a tree that the user may still be editing.
        write_json(stage / '.theta-managed.json', {
            'project_id': manifest['project_id'], 'expires_at': time.time() + UPLOAD_SECONDS,
        })
        files = [*manifest['files'], bundle.MANIFEST, '.theta-managed.json']
        # Every dataset with --include-datasets; otherwise the inputs the site declares, which its jobs stage.
        sources = [root / DATASET_ROOT] if datasets else [safe_path(root, item['source']) for item in manifest['inputs']]
        for source in sources:
            if not source.exists():
                if datasets: continue
                raise ValueError(f'Declared site input {source.relative_to(root).as_posix()} does not exist')
            for path in [source, *source.rglob('*')] if source.is_dir() else [source]:
                if path.is_symlink(): raise ValueError('Dataset symlinks need a cluster-side dataset mapping')
                if path.is_file():
                    relative = path.relative_to(root).as_posix()
                    target = stage / relative
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(path, target)
                    files.append(relative)
        listing = stage / 'files.list'
        listing.write_bytes(b''.join(name.encode() + b'\0' for name in files))
        announce(f'Prepared {len(manifest["files"])} bundle files. Checking {config["host"]}:{config["remote_root"]}...')
        bases = _upload_bases(config, manifest['project_id'])
        upload = f'{config["remote_root"]}/{UPLOADS}/{uuid.uuid4().hex}'
        ssh(config, ['mkdir', '-p', upload])
        if len(bases) > 1:
            announce('Reusing matching files from the previous staging upload.')
        announce('Uploading changed files with rsync (unchanged files are reused remotely)...')
        progress_flags = ['--progress', '--human-readable'] if live_output else transfer_output.progress_flags()
        run_transfer([config.get('rsync_executable', 'rsync'), '-r', *progress_flags, '--protect-args', '--from0', '--files-from=' + str(listing),
                        '--checksum', '--partial-dir=.theta-partial', *('--link-dest=' + base for base in bases),
                        '--rsync-path=' + config.get('remote_rsync', 'rsync'), '-e', rsync_shell(root, config),
                        str(stage) + '/', config['host'] + ':' + upload + '/'], live_output=live_output)
        python = submission_python(config, manifest)
        activate_command = [python, upload + '/run_pipeline.py', 'site', '_activate',
                            '--root', config['remote_root'], '--source', upload,
                            '--bundle-sha256', manifest['bundle_sha256']]
        experiment_command = [python, 'run_pipeline.py', manifest['experiment']['selector'],
                              *manifest['experiment']['overrides']]
        # Another push may be active by the time this runs, so it activates its own upload again.
        run = (f'[ -d {shlex.quote(upload)} ] || {{ echo "This upload has expired. Push again." >&2; exit 1; }}; '
               + shlex.join([*activate_command, '--keep-upload']) + ' && exec ' + shlex.join(experiment_command))
        result = {'site': site, 'experiment': manifest['experiment']['selector'], 'bundle_sha256': manifest['bundle_sha256'],
                  'files': len(files), 'requirements': manifest['requirements']['providers'],
                  'command': 'cd ' + shlex.quote(config['remote_root']) + ' && '
                             + shlex.join(['flock', LAUNCH_LOCK, 'bash', '-c', run])}
        if defer_activation:
            announce('Bundle staged. Verification and activation will run in the allocation.')
            result['compute_command'] = (
                shlex.join(activate_command) + ' && exec ' + shlex.join(experiment_command)
            )
            return result
        announce('Verifying the uploaded bundle and activating it, after any launch that is submitting...')
        control_python = config.get('control_python') or config['python']
        ssh(config, ['bash', '-c', _WHEN_NO_LAUNCH_SUBMITS, LAUNCH_LOCK, str(LAUNCH_LOCK_SECONDS),
                     control_python, *activate_command[1:], '--keep-upload'],
            log_stdout=False, timeout=LAUNCH_LOCK_SECONDS + 180)
        state = read_json(syncs_path(root))
        state.setdefault(site, {}).update(last_push=now(), bundle_sha256=manifest['bundle_sha256'],
                                          experiment=manifest['experiment']['selector'])
        write_json(syncs_path(root), state)
        return result


def now(): return datetime.now(timezone.utc).isoformat()


def digest_name(value):
    import hashlib
    return hashlib.sha256(value.encode()).hexdigest()


def in_scope(record, *, execution_id=None, experiment=None, launch=None):
    """Whether a record falls in a sync's scope: one execution, one experiment or one launch."""
    return ((not execution_id or record.get('execution_id') == execution_id)
            and (not experiment or record.get('experiment') == experiment)
            and (not launch or (record.get('launch') or {}).get('id') == launch))


def _snapshot(cache, relative):
    """A flat snapshot name in the transfer cache: one file, no folder per execution.

    Creating folders is slow on a cluster's shared filesystem, and the name only has to be
    unique within one transfer generation.
    """
    return cache / (digest_name(relative) + Path(relative).suffix)


def _launch_entries(root, record, cache, listed):
    """A split launch's own files (its recipe and configuration), listed once for all of its jobs.

    Submission writes them on the login node; no job publishes them. Each is copied into the
    transfer's snapshot cache, like a scheduler log preview.
    """
    entries = []
    for path in launch_files(root, record):
        relative = path.relative_to(root).as_posix()
        if relative in listed:
            continue
        listed.add(relative)
        target = _snapshot(cache, relative)
        shutil.copyfile(path, target)
        entries.append({'path': relative, 'source': target.relative_to(root).as_posix(),
                        'size': target.stat().st_size, 'sha256': digest(target), 'remote_root': str(root),
                        'execution_id': record['execution_id'], 'finalized': False})
    return entries


# Site helpers wait this long for another holder of the site's lock (a launch activating its
# bundle, a publisher collecting objects, another machine's sync) before giving up.
REMOTE_LOCK_SECONDS = 300


def index(root, mode, execution_id=None, diagnostics=False, *, experiment=None, launch=None, known=()):
    from .maintenance import collect
    with transfer_lock(root, timeout=REMOTE_LOCK_SECONDS):
        # Expired leases and uploads, and the bundle archives of jobs that have ended.
        collect(root, apply=True, locked=True)
        return _index(root, mode, execution_id, diagnostics, experiment=experiment, launch=launch, known=known)


def _index(root, mode, execution_id=None, diagnostics=False, *, experiment=None, launch=None, known=()):
    """Login helper: read committed manifests.

    `known` names executions the caller already holds in full: a finished execution's files never
    change, so each gets a one-line stub instead of its record and files. A managed execution's
    published files are listed once, in its record's ``publication_manifest``; ``files`` holds
    only the transfer's own snapshots and the files of executions without a publication.
    The caller picks the files its mode wants from the manifest.
    """
    from src.app.workspace import WorkspacePaths

    from .execution import is_submission_file
    from .publication import SMALL
    from .scheduler_api import get_scheduler

    root = Path(root).resolve()
    records, files, stubs = [], [], []
    generation = uuid.uuid4().hex
    cache = results_root(root) / 'sites/.sync' / generation
    cache.mkdir(parents=True, exist_ok=True)
    try:
        launches = set()  # launch folders whose shared files are listed
        log_hooks = {}
        paths = WorkspacePaths(root)
        known = set(known)
        selected = []
        for receipt in sorted((results_root(root) / 'sites').glob('*/submission.json')):
            record = read_json(receipt)
            if not in_scope(record, execution_id=execution_id, experiment=experiment, launch=launch):
                continue
            if record['execution_id'] in known:
                stubs.append({'execution_id': record['execution_id'],
                              **({'remote_cleaned_at': record['remote_cleaned_at']} if record.get('remote_cleaned_at') else {})})
            else:
                selected.append(record)
        managed = refresh_many(root, [record for record in selected if record.get('execution_policy')])
        by_id = {record['execution_id']: record for record in managed}
        for record in selected:
            receipt = receipt_path(root, record['execution_id'])
            record = by_id[record['execution_id']] if record['execution_id'] in by_id else refresh_status(root, record)
            if record.get('execution_policy'):
                publication = ({} if record.get('remote_cleaned_at') else
                               read_json(results_root(record['execution_policy']['work_root']) / 'sites' / record['execution_id'] / 'publication.json'))
                if publication and publication.get('schema') != 'theta.publication/v1': raise ValueError('Unknown publication schema')
                if publication.get('sealed') and record.get('scheduler_state') in TERMINAL and not record.get('artifacts_finalized'):
                    record = finalize(root, record['execution_id'])
                record['last_durable'] = publication.get('durable', {})
                if not record.get('remote_cleaned_at'):
                    # A cleaned execution's publication is gone; its downloaded copy keeps the state.
                    record['publication_state'] = ('sealed' if publication.get('sealed') else
                        'incomplete' if record.get('scheduler_state') in TERMINAL else
                        'publishing' if publication else 'pending')
                    record['publication_manifest'] = publication
                # Scheduler-owned late stdout is a bounded control preview, not
                # part of the compute-sealed scientific payload/cleanup proof.
                previews = []
                selector = record['scheduler_component']
                if selector not in log_hooks:
                    provider = get_scheduler(record=record, paths=paths)
                    log_hooks[selector] = getattr(provider, 'scheduler_log_files', None)
                log_files = log_hooks[selector]
                logs = log_files(record) if callable(log_files) else {}
                for suffix in ('out', 'err'):
                    name = logs.get(suffix)
                    if not isinstance(name, str) or Path(name).name != name:
                        continue
                    log = receipt.parent / name
                    if not log.is_file() or log.is_symlink(): continue
                    with log.open('rb') as stream:
                        stream.seek(max(0, log.stat().st_size - 65536))
                        data = stream.read(65536)
                    relative = results_relative(root, f'sites/{record["execution_id"]}/scheduler.{suffix}.preview.log')
                    target = _snapshot(cache, relative)
                    target.write_bytes(data)
                    sha = __import__('hashlib').sha256(data).hexdigest()
                    files.append({'path': relative, 'source': target.relative_to(root).as_posix(),
                                  'size': len(data), 'sha256': sha, 'remote_root': str(root),
                                  'execution_id': record['execution_id'], 'finalized': False})
                    previews.append({'path': relative, 'truncated_bytes': max(0, log.stat().st_size - len(data))})
                record['scheduler_log_previews'] = previews
                records.append(record)
                files += _launch_entries(root, record, cache, launches)
                continue
            if record['state'] in TERMINAL and record.get('scheduler_state') in TERMINAL and not record.get('artifacts_finalized'):
                record = finalize(root, record['execution_id'])
            records.append(record)
            files += _launch_entries(root, record, cache, launches)
            finalized = record.get('artifacts_finalized')
            artifacts = read_json(receipt.parent / 'artifacts.json').get('files', []) if finalized else None
            paths = [safe_path(root, item['path']) for item in artifacts] if artifacts is not None else list(set(owned_files(root, record)))
            if mode == 'results' and finalized and not record.get('remote_cleaned_at'):
                paths += list(owned_files(root, record))  # include newly generated post-run outputs
            # The receipt is transferred too, so manually submitted runs are discovered.
            paths += [receipt]
            if record.get('remote_cleaned_at'): paths = [receipt]
            if finalized: paths.append(receipt.parent / 'artifacts.json')
            known_files = {item['path']: item for item in (artifacts or [])}
            for path in sorted(set(paths)):
                relative = path.relative_to(root).as_posix()
                if mode == 'metrics' and (relative.startswith(results_relative(root, 'checkpoints/')) or
                        (path.suffix.lower() not in SMALL and not is_submission_file(root, record, path)
                         and not ('/monitors/' in relative and path.name.startswith('snapshot_') and path.suffix == '.npz'))):
                    continue
                if path.name.endswith(('-wal', '-shm', '-journal')): continue
                source = relative
                if relative not in known_files:
                    # A transfer sees a fixed snapshot, even while training keeps appending.
                    backup = _snapshot(cache, relative)
                    if path.suffix.lower() in ('.db', '.sqlite', '.sqlite3'):
                        raise ValueError('Live SQLite from a run without an execution policy cannot be synced on the login node; export it on its owning compute node or sync after its processes close')
                    else:
                        length = path.stat().st_size
                        with path.open('rb') as src, backup.open('wb') as dest:
                            remaining = length
                            while remaining:
                                block = src.read(min(1024 * 1024, remaining))
                                if not block: break
                                dest.write(block)
                                remaining -= len(block)
                        # Readers only receive complete records from active append-only files.
                        if path.suffix.lower() in ('.jsonl', '.csv'):
                            with backup.open('rb+') as stream:
                                data = stream.read()
                                if data and not data.endswith(b'\n'):
                                    stream.truncate(data.rfind(b'\n') + 1)
                    source = backup.relative_to(root).as_posix()
                    path = backup
                info = path.stat()
                expected = known_files.get(relative, {}).get('sha256') or digest(path)
                files.append({'path': relative, 'source': source, 'size': info.st_size,
                              'sha256': expected, 'execution_id': record['execution_id'],
                              'finalized': bool(finalized and relative in known_files)})
        from .maintenance import LEASE_SECONDS, collect_inputs, collect_terminated
        collect_terminated(root, records)
        collect_inputs(root)
        # The lease pins only the publications this listing offers, and in them only the objects
        # it offers, so a running publisher keeps collecting its stale objects during a transfer.
        # The project lock covers the listing itself, so cleanup cannot run before the lease exists.
        offered = [record for record in records if record.get('execution_policy') and not record.get('remote_cleaned_at')]
        objects = {record['execution_id']: sorted({Path(chunk['source']).name
                                                   for item in (record.get('publication_manifest') or {}).get('files', [])
                                                   for chunk in item['chunks']}) for record in offered}
        write_json(cache / '.theta-managed.json', {'project_id': workspace_id(root), 'expires_at': time.time() + LEASE_SECONDS,
                   'executions': [record['execution_id'] for record in offered], 'objects': objects}, durable=False)
        return {'project_id': workspace_id(root), 'executions': records, 'known': stubs, 'files': files,
                'generation': generation}
    except BaseException:
        shutil.rmtree(cache)
        raise


def sync(root, site, mode='metrics', *, execution_id=None, experiment=None, launch=None, diagnostics=False, cancel_event=None, progress=None, waiting=None):
    """Pull from a site, then free the site's copy of every terminated execution now held here in full,
    unless the site's `sync.clean` is false.

    A busy project lock raises, unless `waiting` is given (see transfer_lock).
    `execution_id`, `experiment` or `launch` (a launch id: every job of one launch) scope the pull;
    the site applies the scope, so out-of-scope executions are never listed.
    """
    if mode not in ('metrics', 'results'): raise ValueError('Unknown sync mode')
    root = Path(root).resolve()
    config = connection(root, site)
    from .catalog import sync_settings
    clean = sync_settings(root, site)['clean']
    from .transport import ssh_session
    with ssh_session(root, config):
        from .detached import reconcile
        reconcile(root, site)
        return _sync(root, site, config, mode, clean=clean, execution_id=execution_id, experiment=experiment, launch=launch,
                     diagnostics=diagnostics, cancel_event=cancel_event, progress=progress, waiting=waiting)


def known_executions(root):
    """Executions held here in full, which a site lists as one-line stubs.

    An execution is held in full once its site copy is cleaned, or once a sync verified every
    file of its sealed, final publication here (``results_synced_at``).
    """
    known = []
    for receipt in sorted((results_root(root) / 'sites').glob('*/submission.json')):
        record = read_json(receipt)
        if record.get('execution_id') and (record.get('remote_cleaned_at') or record.get('results_synced_at')):
            known.append(record['execution_id'])
    return known


def _local_view(root, stub):
    """A known execution's downloaded record, with its publication state but not its file list."""
    path = receipt_path(root, stub['execution_id'])
    record = read_json(path)
    if stub.get('remote_cleaned_at') and not record.get('remote_cleaned_at'):
        record['remote_cleaned_at'] = stub['remote_cleaned_at']
        write_json(path, record)
    if record.get('execution_policy'):
        record['publication_manifest'] = _without_files(read_json(path.parent / 'publication.json'))
    return record


def _without_files(manifest):
    return {key: value for key, value in (manifest or {}).items() if key != 'files'}


def _status_record(record):
    """The record kept for display in the sync records: its publication state without the file list."""
    if isinstance(record.get('publication_manifest'), dict) and 'files' in record['publication_manifest']:
        return {**record, 'publication_manifest': _without_files(record['publication_manifest'])}
    return record


def _record_executions(state, site, checkout, pulled, scope):
    """File every pulled execution once, under the site profile it was submitted through.

    Profiles can share a remote checkout, and a sync through one of them lists the executions of
    all. An unscoped pull replaces what is recorded of the checkout; a scoped one keeps the rest.
    """
    state[site]['checkout'] = checkout
    ids = {record['execution_id'] for record in pulled}
    for entry in state.values():
        if 'executions' in entry:
            entry['executions'] = [record for record in entry['executions'] if record['execution_id'] not in ids
                                   and not (entry.get('checkout') == checkout and in_scope(record, **scope))]
    for record in pulled:
        owner = state.setdefault(record.get('site') or site, {})
        owner.update(checkout=checkout, last_sync=state[site]['last_sync'])
        owner.setdefault('executions', []).append(_status_record(record))


def _wanted(item, mode, diagnostics):
    """Whether a sync in `mode` downloads a published file."""
    return mode == 'results' or item.get('category') in (('metrics', 'diagnostics') if diagnostics else ('metrics',))


def _published_files(record, mode, diagnostics):
    """The files a sync in `mode` downloads from a managed execution's publication manifest."""
    publication = record.get('publication_manifest') or {}
    if not record.get('execution_policy') or record.get('remote_cleaned_at'):
        return []
    return [{**item, 'execution_id': record['execution_id'], 'remote_root': record['execution_policy']['work_root'],
             'finalized': publication.get('sealed', False)}
            for item in publication.get('files', []) if _wanted(item, mode, diagnostics)]


def _remote_index(root, site, options, known):
    try:
        return remote(root, site, '_index', *options, input=json.dumps(known))
    except RuntimeError as exc:
        if 'unrecognized arguments' in str(exc):
            raise ValueError(f'The Theta code on {site} predates this sync. Push or launch an experiment on {site} '
                             'to update it, then sync again.') from exc
        raise


def _sync(root, site, config, mode, *, clean=True, execution_id=None, experiment=None, launch=None, diagnostics=False, cancel_event=None, progress=None, waiting=None):
    state_path = syncs_path(root)
    scope = {'execution_id': execution_id, 'experiment': experiment, 'launch': launch}
    with transfer_lock(root, waiting=waiting):
        state = read_json(state_path)
        status = state.setdefault(site, {})
        listing = None
        try:
            options = ['--mode', mode, '--known']
            if execution_id: options += ['--execution', execution_id]
            if experiment: options += ['--experiment', experiment]
            if launch: options += ['--launch', launch]
            if diagnostics: options += ['--diagnostics']
            listing = _remote_index(root, site, options, known_executions(root))
            if listing['project_id'] != workspace_id(root): raise ValueError('Remote project identity does not match')
            held = [_local_view(root, stub) for stub in listing.get('known', [])]
            listing = {**listing, 'files': [*listing['files'], *(item for record in listing['executions']
                                                                  for item in _published_files(record, mode, diagnostics))]}
            pulled = sorted([*listing['executions'], *held], key=lambda record: record['execution_id'])
            transfer_output.emit(f'Found {len(listing["executions"])} executions to check and {len(listing["files"])} published files'
                                 + (f'; {len(held)} more are already downloaded.' if held else '.'))
            for record in listing['executions']:
                job_state = record.get('scheduler_state') or record.get('state', 'unknown')
                transfer_output.emit(f'Job {record.get("job_id") or record["execution_id"]}: {job_state}')
                detail = {key: record[key] for key in ('scheduler_state_raw', 'scheduler_reason', 'scheduler_exit_code', 'scheduler_elapsed', 'scheduler_time_limit', 'termination_reason') if record.get(key)}
                if detail:
                    transfer_output.emit('Job details: ' + json.dumps(detail))
                if record.get('status_error'):
                    transfer_output.emit('Scheduler status unavailable: ' + record['status_error'])
            if any(record.get('execution_policy') for record in listing['executions']):
                result = sync_objects(root, site, config, listing, cancel_event=cancel_event, progress=progress)
            else:
                result = _sync_files(root, site, config, listing, cancel_event=cancel_event)
            status.update(last_sync=now(), mode=mode, error=None)
            _record_executions(state, site, f'{config["host"]}:{config["remote_root"]}', pulled, scope)
            write_json(state_path, state)
        except Exception as exc:
            status['error'] = str(exc)
            write_json(state_path, state)
            raise
        finally:
            if listing and listing.get('generation'):
                try: remote(root, site, '_release', listing['generation'])
                except Exception: pass  # Remote scratch snapshots can be released on the next visit.
        # After the release: the site refuses cleanup while a transfer lease is active.
        cleanup = _auto_clean(root, site, config, pulled) if clean else {'cleaned': [], 'clean_refused': []}
        prune_ledger(root)
        prune_downloads(root)
        if cleanup['cleaned']:
            stamps = {item['execution_id']: item['remote_cleaned_at'] for item in cleanup['cleaned']}
            for record in (record for entry in state.values() for record in entry.get('executions', [])):
                if record['execution_id'] in stamps: record['remote_cleaned_at'] = stamps[record['execution_id']]
            write_json(state_path, state)
        return {'site': site, 'last_sync': status['last_sync'], **result, **cleanup,
                'executions': [_status_record(record) for record in listing['executions']]}


def _sync_files(root, site, config, listing, *, cancel_event=None):
    """Pull the files of executions without a publication, from the remote project tree."""
    ledger_file = ledger_path(root)
    ledger = read_json(ledger_file)
    pending = []
    for item in listing['files']:
        path = safe_path(root, item['path'])
        safe_path(root, item['source'])
        if not item['path'].startswith(results_relative(root) + '/') or not item['source'].startswith(results_relative(root)+'/'):
            raise ValueError('Remote artifact lies outside results')
        previous = ledger.get(ledger_key(config, item['path']))
        stamp = [path.stat().st_size, path.stat().st_mtime_ns] if path.is_file() else None
        unchanged = previous and previous.get('sha256') == item['sha256'] and previous.get('local_stamp') == stamp
        # The ledger avoids rereading unchanged checkpoints on every metrics refresh.
        if path.is_file() and (unchanged or digest(path) == item['sha256']):
            ledger[ledger_key(config, item['path'])] = ledger_entry(item, stamp)
        else:
            previous = ledger.get(ledger_key(config, item['path']))
            if path.exists() and previous is None:
                raise ValueError(f'Local output collision: {item["path"]}')
            pending.append(item)
    write_json(ledger_file, ledger)
    stage = clusters(root, 'staging', digest_name(site))
    stage.mkdir(parents=True, exist_ok=True)
    names = stage / 'files.list'
    names.write_bytes(b''.join(item['source'].encode() + b'\0' for item in pending))
    if pending:
        run_transfer([config.get('rsync_executable', 'rsync'), '-r', *transfer_output.progress_flags(), '--protect-args', '--from0', '--files-from=' + str(names),
                        '--partial-dir=.theta-partial', '--rsync-path=' + config.get('remote_rsync', 'rsync'), '-e', rsync_shell(root, config),
                        config['host'] + ':' + config['remote_root'] + '/', str(stage) + '/'],
                       cancel_event=cancel_event)
    for item in pending:  # claimed first, as in sync_objects
        ledger[ledger_key(config, item['path'])] = ledger_entry(item, None)
    write_json(ledger_file, ledger)
    for item in pending:
        source = safe_path(stage, item['source'])
        if not source.is_file() or digest(source) != item['sha256']:
            raise ValueError(f'Artifact changed during transfer; sync again: {item["path"]}')
        target = safe_path(root, item['path'])
        target.parent.mkdir(parents=True, exist_ok=True)
        os.replace(source, target)
        transfer_output.emit(f'Saved {target} ({target.stat().st_size:,} bytes)')
        ledger[ledger_key(config, item['path'])] = ledger_entry(item, [target.stat().st_size, target.stat().st_mtime_ns])
    write_json(ledger_file, ledger)
    shutil.rmtree(stage)
    return {'transferred': len(pending), 'skipped': len(listing['files']) - len(pending),
            'bytes': sum(item['size'] for item in pending)}


def manifest_digest(files):
    """One checksum of a final artifact manifest: the cleanup proof that both sides hold the same one."""
    import hashlib
    return hashlib.sha256(json.dumps(files, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def _held_locally(root, config, ledger, files):
    """Whether every file of a manifest is here, as a sync verified it, or with a matching checksum."""
    for item in files:
        target = safe_path(root, item['path'])
        if not target.is_file(): return False
        info = target.stat()
        entry = ledger.get(ledger_key(config, item['path'])) or {}
        if entry.get('sha256') == item['sha256'] and entry.get('local_stamp') == [info.st_size, info.st_mtime_ns]:
            continue
        if digest(target) != item['sha256']: return False
    return True


def _mark_cleaned(root, execution_id, stamp):
    path = receipt_path(root, execution_id)
    record = read_json(path)
    if record and not record.get('remote_cleaned_at'):
        record['remote_cleaned_at'] = stamp
        write_json(path, record)


# Files one cleanup call removes at most, so a call stays inside the SSH timeout on a slow filesystem.
CLEAN_BATCH_FILES = 4000


def incomplete_cleanable(record):
    """Whether a terminated execution's unsealed publication may be freed once it is downloaded.

    Its publisher died (a failed job), so the publication it left never changes again. A tuning
    run keeps it: a study continuation reads the parent's retained publication.
    """
    publication = record.get('publication_manifest') or {}
    return (bool(record.get('execution_policy')) and not record.get('tuner_execution')
            and not record.get('artifacts_finalized') and bool(publication.get('files'))
            and not publication.get('sealed'))


def _auto_clean(root, site, config, executions):
    """Free the site's copy of each terminated execution whose results are all here and verified.

    Only a managed execution qualifies: its sealed publication is final, or, for a failed run
    without a study, the unsealed publication its dead publisher left. A shared-workspace run's
    tree can still receive post-run outputs; `clean` removes it explicitly.
    Runs after a successful sync and never raises: a refusal leaves the site copy for the next sync.
    """
    from .result_state import execution_terminal, results_complete
    result = {'cleaned': [], 'clean_refused': []}
    candidates = []
    for record in executions:
        if (not record.get('execution_policy') or record.get('remote_cleaned_at')
                or record.get('state') == 'submission_failed' or not execution_terminal(record)):
            continue
        if record.get('artifacts_finalized') and results_complete(record):
            files = read_json(receipt_path(root, record['execution_id']).parent / 'artifacts.json').get('files')
        elif incomplete_cleanable(record):
            files = record['publication_manifest'].get('files')
        else:
            continue
        if files:
            candidates.append((record['execution_id'], files))
    if not candidates:
        return result
    ledger = read_json(ledger_path(root))
    proofs = [(execution_id, files) for execution_id, files in candidates if _held_locally(root, config, ledger, files)]
    if not proofs:
        return result
    transfer_output.emit(f'Removing {len(proofs)} terminated executions from {site}: their final results are downloaded and verified here.')
    batches, batch, size = [], [], 0
    for execution_id, files in proofs:
        if batch and size + len(files) > CLEAN_BATCH_FILES:
            batches.append(batch)
            batch, size = [], 0
        batch.append({'execution_id': execution_id, 'manifest_sha256': manifest_digest(files)})
        size += len(files)
    batches.append(batch)
    for batch in batches:
        try:
            answer = remote(root, site, '_clean', input=json.dumps({'project_id': workspace_id(root), 'executions': batch}))
        except Exception as exc:
            transfer_output.emit(f'Site cleanup stopped; the site keeps these results until the next sync: {exc}')
            result['clean_refused'] += [{'execution_id': item['execution_id'], 'error': str(exc)} for item in batch]
            break
        for item in answer['executions']:
            if item.get('error'):
                transfer_output.emit(f'Kept {item["execution_id"]} on {site}: {item["error"]}')
                result['clean_refused'].append(item)
            else:
                _mark_cleaned(root, item['execution_id'], item['remote_cleaned_at'])
                result['cleaned'].append(item)
    if result['cleaned']:
        transfer_output.emit(f'Removed {len(result["cleaned"])} executions from {site} '
                             f'({sum(item["removed"] for item in result["cleaned"]):,} files).')
    return result


def clean(root, site, execution_id, *, preview=False):
    """Explicit cleanup requires a complete, reverified local copy of the final manifest."""
    root = Path(root).resolve()
    with transfer_lock(root):
        path = receipt_path(root, execution_id)
        record = read_json(path)
        if record.get('site') != site or not record.get('artifacts_finalized'):
            raise ValueError('Sync finalized results for this site first')
        manifest = read_json(path.parent / 'artifacts.json')
        if not manifest.get('files'): raise ValueError('Final artifact manifest is missing')
        for item in manifest['files']:
            if digest(safe_path(root, item['path'])) != item['sha256']:
                raise ValueError('Local artifacts are missing or changed; cleanup refused')
        answer = remote(root, site, '_clean', *(['--preview'] if preview else []),
                        input=json.dumps({'project_id': workspace_id(root), 'executions': [
                            {'execution_id': execution_id, 'manifest_sha256': manifest_digest(manifest['files'])}]}))
        result = answer['executions'][0]
        if result.get('error'): raise ValueError(result['error'])
        if not preview: _mark_cleaned(root, execution_id, result['remote_cleaned_at'])
        return result


def clean_remote(root, request, *, preview=False):
    """Login helper: remove the site copy of each requested execution, refusing each one separately."""
    with transfer_lock(root, timeout=REMOTE_LOCK_SECONDS):
        root = Path(root).resolve()
        if request.get('project_id') != workspace_id(root): raise ValueError('Cleanup request is for another project')
        records = refresh_many(root, [read_json(path) for path in sorted((results_root(root) / 'sites').glob('*/submission.json'))])
        results = []
        for item in request.get('executions', []):
            try:
                results.append(_clean_remote(root, item['execution_id'], item['manifest_sha256'], records, preview=preview))
            except ValueError as exc:
                results.append({'execution_id': item['execution_id'], 'error': str(exc)})
        return {'executions': results}


def _clean_remote(root, execution_id, manifest_sha256, records, *, preview=False):
    path = receipt_path(root, execution_id)
    record = next((value for value in records if value.get('execution_id') == execution_id), None)
    if record is None: raise ValueError('No such execution on this site')
    manifest = read_json(path.parent / 'artifacts.json')
    if record.get('remote_cleaned_at'):
        return {'execution_id': execution_id, 'removed': 0, 'remote_cleaned_at': record['remote_cleaned_at']}
    if not record.get('artifacts_finalized') and record.get('execution_policy'):
        publication = read_json(results_root(record['execution_policy']['work_root']) / 'sites' / execution_id / 'publication.json')
        if incomplete_cleanable({**record, 'publication_manifest': publication}):
            # A failed run's last publication is its final manifest; the receipt stays as the tombstone.
            manifest = {'files': publication['files']}
    if (record.get('state') not in TERMINAL or record.get('scheduler_state') not in TERMINAL
            or not manifest.get('files')
            or manifest_digest(manifest['files']) != manifest_sha256):
        raise ValueError('Cleanup requires a matching verified terminal execution')
    if not record.get('execution_policy') and any(
            other['execution_id'] != execution_id and other.get('state') != 'submission_failed'
            and other.get('scheduler_state') not in TERMINAL for other in records):
        # A shared-workspace run's outputs sit in the project tree, where a running job may read them.
        # A managed execution's publication is its own; only a continuation reads it (checked below).
        raise ValueError('Another execution may depend on these outputs; wait for it to finish')
    for other in records:
        if other.get('continuation', {}).get('parent_execution_id') == execution_id and not other.get('remote_cleaned_at'):
            raise ValueError('Continuation pins these study/checkpoint dependencies')
    if preview:
        return {'execution_id': execution_id, 'preview': True, 'files': len(manifest['files']),
                'payload_bytes': sum(item['size'] for item in manifest['files']),
                'workspace': str(path.parent / 'workspace'), 'release_staged_inputs': bool(record.get('execution_policy')),
                'retained': ['submission.json', 'artifacts.json', 'source identity'],
                'note': 'Active transfer leases and remote integrity are checked again before deletion'}
    if record.get('execution_policy'):
        from .maintenance import active_leases
        if active_leases(root, execution_id):
            raise ValueError('A transfer lease pins this publication; the next sync retries after its release or expiry')
        work = Path(record['execution_policy']['work_root'])
        published = results_root(work) / 'sites' / execution_id
        if published.exists() and published.is_symlink(): raise ValueError('Invalid publication ownership')
        # All proofs were compared above; immutable objects were verified locally.
        # Delete only this execution's namespace; retained receipt/manifests are tombstones.
        if published.exists(): shutil.rmtree(published)
        inputs = work / 'inputs' / execution_id
        if inputs.exists() and not inputs.is_symlink(): shutil.rmtree(inputs)
        record['remote_cleaned_at'] = now()
        write_json(path, record)
        return {'execution_id': execution_id, 'removed': len(manifest['files']), 'remote_cleaned_at': record['remote_cleaned_at']}
    allowed = {p.relative_to(root).as_posix() for p in owned_files(root, record)}
    for item in manifest['files']:
        if item['path'] not in allowed or digest(safe_path(root, item['path'])) != item['sha256']:
            raise ValueError('Remote artifact changed; cleanup refused')
    for item in manifest['files']:
        safe_path(root, item['path']).unlink()
    workspace = path.parent / 'workspace'
    if workspace.is_dir() and not workspace.is_symlink(): shutil.rmtree(workspace)
    record['remote_cleaned_at'] = now()
    write_json(path, record)
    # Retain the submission receipt and final manifest as provenance/tombstones.
    return {'execution_id': execution_id, 'removed': len(manifest['files']), 'remote_cleaned_at': record['remote_cleaned_at']}


def activate(root, source, *, bundle_sha256=None, keep_upload=False):
    root, source = Path(root).resolve(), Path(source).resolve()
    # A desktop sync may be reading the project; the launch waits for it.
    with transfer_lock(root, waiting=lambda: print('Waiting for a site sync to finish...', flush=True)):
        manifest = bundle.verify(source)
        if bundle_sha256 is not None and manifest['bundle_sha256'] != bundle_sha256:
            raise ValueError('Staged bundle changed while waiting for the allocation. Launch again to upload it.')
        identity_path = root / workspace_layout('identity')
        if identity_path.exists():
            existing = read_json(identity_path)
            _require_remote_layout(existing, root)
            if existing.get('id') != manifest['project_id']:
                raise ValueError('Remote directory belongs to another project')
        previous = bundle.current(root)
        for relative in set(previous.get('files', {})) - set(manifest['files']):
            path = safe_path(root, relative)
            if path.is_file(): path.unlink()
        for relative, expected in manifest['files'].items():
            target = safe_path(root, relative)
            if target.is_file() and digest(target) == expected:
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            temporary = target.with_name(target.name + '.theta-upload')
            shutil.copyfile(safe_path(source, relative), temporary)
            os.replace(temporary, target)
        # Dataset uploads are explicit and separate from the source manifest.
        if (source / DATASET_ROOT).is_dir():
            for path in (source / DATASET_ROOT).rglob('*'):
                if path.is_file():
                    relative = path.relative_to(source).as_posix()
                    target = safe_path(root, relative)
                    target.parent.mkdir(parents=True, exist_ok=True)
                    temporary = target.with_name(target.name + '.theta-upload')
                    shutil.copyfile(safe_path(source, relative), temporary)
                    os.replace(temporary, target)
        # Build the pinned archive from the verified uploaded bundle. Transferring
        # a full ZIP on every push would defeat per-file rsync reuse.
        target = root / ARCHIVES / (manifest['bundle_sha256'] + '.zip')
        target.parent.mkdir(parents=True, exist_ok=True)
        write_json(target.parent / 'ownership.json', {'project_id': manifest['project_id']})
        if not target.exists():
            bundle.archive(source, target.with_suffix('.tmp'))
            os.replace(target.with_suffix('.tmp'), target)
        manifest['archive_sha256'] = digest(target)
        write_json(root / bundle.MANIFEST, manifest)
        lease = read_json(source / '.theta-managed.json')
        if not keep_upload and lease.get('project_id') == manifest['project_id']:
            lease['expires_at'] = 0
            write_json(source / '.theta-managed.json', lease)
    return {'bundle_sha256': manifest['bundle_sha256'], 'experiment': manifest['experiment']['selector']}


def release(root, generation):
    if not re.fullmatch(r'[a-f0-9]{32}', generation): raise ValueError('Invalid transfer generation')
    directory = safe_path(root, results_relative(root, 'sites/.sync/' + generation))
    if directory.exists(): shutil.rmtree(directory)
    return {'released': generation}


# Downloaded objects, named by their checksum, whichever site profile fetched them.
DOWNLOADS = 'downloads'
# A killed sync's temporary files are kept this long for a retry.
LEFTOVER_SECONDS = 7 * 24 * 3600

# Files that grow by appending: a sync downloads only the chunks past their cached prefix.
APPEND_ONLY = ('.csv', '.jsonl', '.log', '.out', '.err')


def ledger_entry(item, stamp):
    """What the transfer ledger keeps of a downloaded file.

    Its checksum and the local size/mtime it was saved with let a later sync skip rereading it;
    its execution lets the entry go once that execution is held in full; an append-only file
    keeps its chunk checksums, whose cached objects let it grow incrementally. The rest of the
    manifest entry already sits in the execution's downloaded manifests.
    """
    entry = {'sha256': item['sha256'], 'execution_id': item.get('execution_id'), 'local_stamp': stamp}
    if Path(item['path']).suffix in APPEND_ONLY and item.get('chunks'):
        entry['chunks'] = [{'sha256': chunk['sha256']} for chunk in item['chunks']]
    return entry


def prune_ledger(root):
    """Drop the ledger entries of executions held in full: no sync lists their files again.

    A file whose entry is gone and that a sync does list again is checksummed: a match is
    adopted, a difference is a collision, as for any file the ledger does not know.
    """
    path = ledger_path(root)
    known = set(known_executions(root))
    ledger = read_json(path)
    kept = {key: value for key, value in ledger.items() if value.get('execution_id') not in known}
    if len(kept) != len(ledger):
        write_json(path, kept)
    return len(ledger) - len(kept)


def prune_downloads(root):
    """Delete the downloaded objects no later sync needs. Runs after a sync that saved every file.

    The cache is transfer scratch, not a second copy of the results. Every file it built is in the
    results, verified. Only the append-only files of an execution that may still run need their
    objects, so that the next sync downloads just what was appended. A sync that stops half way
    never gets here, and its objects wait for the retry.
    """
    from .result_state import execution_terminal
    growing, retained = {}, set()
    for entry in read_json(ledger_path(root)).values():
        execution_id = entry.get('execution_id')
        if entry.get('chunks') and execution_id not in growing:
            receipt = read_json(receipt_path(root, execution_id)) if execution_id else {}
            growing[execution_id] = not receipt or not execution_terminal(receipt)
        if entry.get('chunks') and growing[execution_id]:
            retained.update(chunk['sha256'] for chunk in entry['chunks'])
    cache = clusters(root, DOWNLOADS)
    if cache.is_dir():
        for cached in cache.iterdir():
            if re.fullmatch(r'[a-f0-9]{64}', cached.name) and cached.name not in retained and not cached.is_symlink(): cached.unlink()
    # What syncs that were killed left behind. No other sync runs now: the caller holds the transfer lock.
    for leftover in [*clusters(root).glob('*.json.*'), *clusters(root, 'staging').glob('*')]:
        if time.time() - leftover.stat().st_mtime > LEFTOVER_SECONDS:
            shutil.rmtree(leftover) if leftover.is_dir() else leftover.unlink()


def ledger_key(config, path):
    """Key a synced file by its remote project, not by the site profile that fetched it.

    Several site profiles can share one remote checkout, and each sync lists every
    execution there. A per-profile key made files synced through one profile look
    like unknown local files to another.
    """
    return f"{config['host']}:{config['remote_root']}:{path}"


def status_local(root):
    root = Path(root).resolve()
    return refresh_many(root, [read_json(path)
            for path in sorted((results_root(root) / 'sites').glob('*/submission.json'))])


def _listed_chunks(root, item):
    """A listed file's chunks, checked: lengths add up to its size, IDs and sources are object paths."""
    chunks = item['chunks'] if 'chunks' in item else [{key: item[key] for key in ('source', 'size', 'sha256')}]
    if sum(chunk.get('length', chunk['size']) for chunk in chunks) != item['size']: raise ValueError('Invalid chunk lengths')
    for chunk in chunks:
        if not re.fullmatch(r'[a-f0-9]{64}', chunk['sha256']): raise ValueError('Invalid object ID')
        safe_path(root, chunk['source'])
        if not chunk['source'].startswith(results_relative(root) + '/'): raise ValueError('Object outside results')
    return chunks


def sync_objects(root, site, config, listing, *, cancel_event=None, progress=None):
    """Fetch immutable missing chunks, verify, then materialize the existing result layout."""
    ledger_file = ledger_path(root)
    ledger = read_json(ledger_file)
    cache = clusters(root, DOWNLOADS)
    cache.mkdir(parents=True, exist_ok=True)
    pending, objects, rejected = [], {}, []
    transferred_bytes = 0
    for item in listing['files']:
        target = safe_path(root, item['path'])
        if not item['path'].startswith(results_relative(root) + '/'): raise ValueError('Artifact outside results')
        previous = ledger.get(ledger_key(config, item['path']))
        stamp = [target.stat().st_size, target.stat().st_mtime_ns] if target.is_file() else None
        if previous and previous.get('sha256') == item['sha256'] and previous.get('local_stamp') == stamp: continue
        if target.exists() and previous is None:
            if digest(target) != item['sha256']:
                raise ValueError(f'Local output collision: {item["path"]}')
            # Already here, as downloaded before its entry was pruned: adopt it.
            ledger[ledger_key(config, item['path'])] = ledger_entry(item, stamp)
            continue
        try:
            chunks = _listed_chunks(root, item)
        except ValueError as exc:
            # One malformed entry (a publication cut short by a full disk, say) must not stop the
            # rest. Its execution is not fully here, so it is neither stubbed nor cleaned remotely.
            rejected.append({'path': item['path'], 'error': str(exc)})
            transfer_output.emit(f'Skipped {item["path"]}: {exc}')
            continue
        for chunk in chunks:
            objects[(item.get('remote_root', config['remote_root']), chunk['sha256'])] = chunk
        pending.append((item, chunks))
    try:
        total_bytes = sum(chunk['size'] for chunk in objects.values())
        completed_bytes = 0
        batches = {}
        for (remote_root, sha), chunk in objects.items():
            if cancel_event and cancel_event.is_set(): raise RuntimeError('Transfer cancelled; completed objects retained for retry')
            target = cache / sha
            if target.is_file() and digest(target) == sha:
                completed_bytes += chunk['size']
                continue
            batches.setdefault(remote_root, []).append((sha, chunk))
        renewed_at = time.monotonic()

        def renew_lease():
            nonlocal renewed_at
            if listing.get('generation') and time.monotonic() - renewed_at >= 300:
                remote(root, site, '_renew', listing['generation'])
                renewed_at = time.monotonic()

        for remote_root, batch in batches.items():
            if cancel_event and cancel_event.is_set(): raise RuntimeError('Transfer cancelled; completed objects retained for retry')
            renew_lease()
            stage = cache / 'incoming'
            stage.mkdir(exist_ok=True)
            names = stage / 'files.list'
            names.write_bytes(b''.join(chunk['source'].encode() + b'\0' for _, chunk in batch))
            transfer_output.emit(f'Downloading {len(batch)} missing objects from {remote_root} in one rsync batch.')

            def cache_completed(*, strict):
                nonlocal completed_bytes, transferred_bytes
                invalid = False
                for sha, chunk in batch:
                    source = safe_path(stage, chunk['source'])
                    valid = source.is_file() and source.stat().st_size == chunk['size'] and digest(source) == sha
                    if not valid:
                        invalid = True
                        continue
                    os.replace(source, cache / sha)
                    transferred_bytes += chunk['size']
                    completed_bytes += chunk['size']
                    if progress: progress(completed_bytes, total_bytes)
                if strict and invalid:
                    raise ValueError('Artifact changed during transfer; immutable object checksum mismatch')

            try:
                run_transfer([config.get('rsync_executable', 'rsync'), '-r', *transfer_output.progress_flags(), '--protect-args', '--from0',
                            '--files-from=' + str(names), '--partial-dir=.theta-partial',
                            '--rsync-path=' + config.get('remote_rsync', 'rsync'), '-e', rsync_shell(root, config),
                            config['host'] + ':' + remote_root + '/', str(stage) + '/'], cancel_event=cancel_event,
                            **({'on_poll': renew_lease} if listing.get('generation') else {}))
            except Exception:
                cache_completed(strict=False)
                raise
            cache_completed(strict=True)
        # Claim every path before placing any: a sync stopped mid-way leaves files the next
        # sync may replace, not collisions. The ledger is one JSON file covering every synced
        # file, so it is written once here and then in batches, never once per file.
        for item, _ in pending:
            ledger[ledger_key(config, item['path'])] = ledger_entry(item, None)
        write_json(ledger_file, ledger)
        saved_at = time.monotonic()
        for item, chunks in pending:
            target = safe_path(root, item['path'])
            target.parent.mkdir(parents=True, exist_ok=True)
            temporary = target.with_name('.' + target.name + '.theta-sync')
            try:
                with temporary.open('wb') as output:
                    for chunk in chunks:
                        with (cache / chunk['sha256']).open('rb') as source:
                            offset, length = chunk.get('offset', 0), chunk.get('length', chunk['size'])
                            if offset < 0 or length < 0 or offset + length > chunk['size']: raise ValueError('Invalid bundle range')
                            source.seek(offset)
                            while length:
                                data = source.read(min(length, 1024 * 1024))
                                if not data: raise ValueError('Truncated object')
                                output.write(data)
                                length -= len(data)
                if digest(temporary) != item['sha256']: raise ValueError('Reconstructed artifact checksum mismatch')
                os.replace(temporary, target)
                transfer_output.emit(f'Saved {target} ({target.stat().st_size:,} bytes)')
            finally:
                temporary.unlink(missing_ok=True)
            ledger[ledger_key(config, item['path'])] = ledger_entry(item, [target.stat().st_size, target.stat().st_mtime_ns])
            if time.monotonic() - saved_at >= 10:
                write_json(ledger_file, ledger)
                saved_at = time.monotonic()
        write_json(ledger_file, ledger)
        from .result_state import execution_terminal
        for record in listing['executions']:
            if not record.get('execution_policy'): continue
            local_record = dict(record)
            publication = local_record.pop('publication_manifest', {})
            path = receipt_path(root, record['execution_id'])
            old = read_json(path)
            if old and old.get('project_id') != listing['project_id']: raise ValueError('Receipt ownership collision')
            if record.get('remote_cleaned_at'):
                # The site no longer holds the publication: keep the downloaded receipt and manifests.
                write_json(path, {**local_record, **old, 'remote_cleaned_at': record['remote_cleaned_at']})
                continue
            if (execution_terminal(record) and record.get('artifacts_finalized') and publication.get('sealed')
                    and _held_locally(root, config, ledger, publication.get('files', []))):
                # Final and fully here: later syncs list this execution as a stub.
                local_record['results_synced_at'] = now()
            write_json(path, local_record)
            write_json(path.parent / 'publication.json', publication)
            if record.get('artifacts_finalized'):
                write_json(path.parent / 'artifacts.json', {'execution_id': record['execution_id'], 'files': publication.get('files', [])})
        report_errors = []
        directories = {safe_path(root, item['path']).parent for item, _ in pending
                       if '/monitors/' in item['path'] and Path(item['path']).name.startswith('snapshot_') and item['path'].endswith('.json')}
        if directories:
            from src.app.monitoring.report import write_report
            for directory in directories:
                try:
                    if all(path.with_suffix('.npz').exists() for path in directory.glob('snapshot_*.json')):
                        write_report(directory)
                except Exception as exc: report_errors.append(str(exc))
        shutil.rmtree(cache / 'incoming', ignore_errors=True)
        return {'transferred': len(pending), 'bytes': transferred_bytes, 'skipped': len(listing['files']) - len(pending) - len(rejected),
                'rejected': rejected, 'diagnostic_report_errors': report_errors}
    finally:
        # Successful chunks remain resumable; partial rsync objects retain their names.
        pass


def renew(root, generation):
    if not re.fullmatch(r'[a-f0-9]{32}', generation): raise ValueError('Invalid transfer generation')
    with transfer_lock(root):
        path = safe_path(root, results_relative(root, 'sites/.sync/' + generation + '/.theta-managed.json'))
        lease = read_json(path)
        if lease.get('project_id') != workspace_id(root): raise ValueError('Transfer lease is missing or owned by another project')
        from .maintenance import LEASE_SECONDS
        lease['expires_at'] = time.time() + LEASE_SECONDS
        write_json(path, lease)
    return {'renewed': generation}


def run_transfer(arguments, *, cancel_event=None, live_output=False, on_poll=None):
    if transfer_output.streaming():
        return transfer_output.run_streamed(arguments, cancel_event, on_poll=on_poll)
    if live_output:
        # The caller is already attached to the floating terminal PTY. Inherit
        # its streams so progress and the original rsync error remain visible.
        return subprocess.run(arguments, check=True, timeout=3600)
    if cancel_event is None and on_poll is None:
        with tempfile.TemporaryFile() as output:
            result = subprocess.run(arguments, stdout=output, stderr=output, timeout=3600)
            if result.returncode:
                output.seek(0, os.SEEK_END)
                output.seek(max(0, output.tell() - 65536))
                detail = output.read().decode(errors='replace').strip()
                raise RuntimeError(f'rsync failed (exit {result.returncode}): {detail or "no error output"}')
            return result
    import signal
    import time
    with tempfile.TemporaryFile() as output:
        process = subprocess.Popen(arguments, stdout=output, stderr=output, start_new_session=True)
        deadline = time.monotonic() + 3600
        try:
            while process.poll() is None:
                if (cancel_event and cancel_event.is_set()) or time.monotonic() > deadline:
                    raise RuntimeError('Transfer cancelled or timed out; verified objects retained for retry')
                if on_poll: on_poll()
                try: process.wait(timeout=.2)
                except subprocess.TimeoutExpired: pass
            if process.returncode:
                output.seek(0, os.SEEK_END)
                output.seek(max(0, output.tell() - 65536))
                detail = output.read().decode(errors='replace').strip()
                raise RuntimeError(f'rsync failed (exit {process.returncode}): {detail or "no error output"}')
        finally:
            if process.poll() is None:
                os.killpg(process.pid, signal.SIGTERM)
                try: process.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    os.killpg(process.pid, signal.SIGKILL)
                    process.wait()
