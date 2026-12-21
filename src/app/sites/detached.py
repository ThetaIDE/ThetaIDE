"""Frozen queue inputs, shared content-addressed staging and local launch tickets."""
from collections.abc import Sequence
import json
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import tempfile
import uuid

from src.app.workspace import WorkspacePaths
from . import bundle, transfer
from .storage import digest, read_json, record_lock, safe_path, transfer_lock, workspace_id, write_json
from src.app.workspace import EXPERIMENT_GROUP, workspace_layout

REMOTE = '.thetaide/site-launch'


def batch_shell(profile):
    """An explicitly configured noninteractive Slurm submission shell, including timeout wrappers."""
    shell = profile.get('submission_shell') or []
    if (profile.get('auto_submit') is not True or profile.get('interactive_allocation') is not None
            or not isinstance(shell, Sequence) or isinstance(shell, str)
            or any(not isinstance(arg, str) for arg in shell)):
        return None
    for i, argument in enumerate(shell):
        if Path(argument).name == 'sbatch':
            options = [arg for arg in shell[i + 1:] if arg not in ('--wait', '-W', '--parsable')]
            return [*shell[:i + 1], *options, '--parsable']
    return None


def freeze(root, directory, site, experiment, overrides=()):
    """Capture config roots now. The worker fills in code and builds the bundle later."""
    from src.app.core.provider_catalog import get_catalog
    from src.app.core.workspace_resources import workspace_directories
    from .catalog import all_profiles, load, normalize
    from .scheduler_api import get_scheduler
    paths = WorkspacePaths(root)
    available = all_profiles(paths)
    selected_site = normalize(site, available)
    profile = load(root, site, available=available)
    get_scheduler(cfg={'site': profile}, paths=paths)
    command = batch_shell(profile)
    if not command:
        raise ValueError('Detached launch requires auto_submit and an sbatch submission_shell')
    config = transfer.connection(root, site)
    workspace_id(root)
    shadow = directory / 'workspace'
    packages = get_catalog(paths).packages
    trees = [(paths.experiments, workspace_layout('experiments')), (paths.profiles, workspace_layout('profiles')),
             (paths.framework_config, 'src/app/config_defaults')]
    sources = {}
    for package in packages:
        if package.origin == 'python_distribution':
            continue
        if any(package.root.is_relative_to(p) for p in paths.app_roots):
            continue
        if package.origin == 'bundled':
            if not package.root.is_relative_to(paths.application): continue
            relative = package.root.relative_to(paths.application).as_posix()
        else:
            relative = bundle.remote_package_path(paths, package)
        sources[relative] = str(package.root)
        trees.append((package.root / 'configs', relative + '/configs'))
        # Package profiles may live anywhere named by the component manifest.
        for name in {'.theta_component.json', *(package.manifest.get('payload', {}).get('configs') or {}).values()}:
            path = package.resource(name)
            if not path.is_relative_to(package.root / 'configs'):
                trees.append((path, relative + '/' + name))
    for source in workspace_directories(paths, packages):
        sources[source.relative_to(paths.root).as_posix()] = str(source)
    for relative in bundle.APPLICATION_TREES + bundle.APPLICATION_FILES:
        sources[relative] = str(paths.application / relative)
    for source, relative in trees:
        if source.is_dir():
            # A launch's config snapshot keeps its experiments inside the profiles; they are copied apart.
            skip = (lambda folder, names: [EXPERIMENT_GROUP] if Path(folder) == paths.profiles else [])
            shutil.copytree(source, shadow / relative, symlinks=True, dirs_exist_ok=True, ignore=skip)
        elif source.is_file():
            target = shadow / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target)
    for source, relative in [*((paths.data_dir / name, '.thetaide/' + name) for name in bundle.WORKSPACE_STATE),
                             (paths.root / workspace_layout('identity'), workspace_layout('identity'))]:
        if source.exists():
            target = shadow / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target)
    request = dict(site=site, selected_site=selected_site, experiment=experiment, overrides=list(overrides),
                   command=command, connection=config, sources=sources, frozen=[relative for _, relative in trees])
    write_json(directory / 'request.json', request)
    return dict(site=selected_site, experiment=experiment, command=command, connection=config)


def prepare(root, directory, upload):
    request = read_json(directory / 'request.json')
    shadow = directory / 'workspace'
    frozen = set(request['frozen'])
    for relative, source in request['sources'].items():
        source = Path(source)
        target = shadow / relative
        if source.is_dir():
            def ignore(current, names):
                prefix = Path(relative) / Path(current).relative_to(source)
                return [n for n in names if n in bundle.EXCLUDED or (prefix / n).as_posix() in frozen]
            shutil.copytree(source, target, dirs_exist_ok=True, ignore=ignore, symlinks=True)
        elif source.is_file():
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target)
    selection = bundle.select(shadow, request['experiment'], request['overrides'], paths=bundle.tree_paths(shadow))
    with tempfile.TemporaryDirectory() as temporary:
        stage = Path(temporary)
        manifest = bundle.build(selection, stage)
        if manifest['experiment']['site'] != request['selected_site']:
            raise ValueError('The queued experiment selects a different site')
        bundle.check(stage, manifest)
        objects = upload / 'objects'
        objects.mkdir(exist_ok=True)
        def store(path, sha):
            if not (objects / sha).exists():
                shutil.copyfile(path, objects / sha)
        for relative, sha in manifest['files'].items():
            store(stage / relative, sha)
        inputs = {}
        for item in manifest['inputs']:
            source = safe_path(root, item['source'])
            if not source.exists():
                raise ValueError(f'Missing site input {source}')
            for path in source.rglob('*') if source.is_dir() else [source]:
                if path.is_symlink():
                    raise ValueError(f'Dataset symlink requires a site mapping: {path}')
                if path.is_file():
                    sha = digest(path)
                    store(path, sha)
                    inputs[path.relative_to(root).as_posix()] = sha
        return dict(ticket=directory.name, manifest=manifest, inputs=inputs)


def status(directory, state, **values):
    record = {**read_json(directory / 'status.json'), **values, 'state': state, 'ticket': directory.name}
    if 'error' not in values:
        record.pop('error', None)
    write_json(directory / 'status.json', record)
    log = directory.parent.parent / (directory.name + '.log')
    with log.open('a') as stream:
        details = values.get('error') or values.get('job_ids') or values.get('submission_job_id') or ''
        stream.write(f'{state} {details}\n')
        if values.get('remote_log'):
            stream.write(f"Remote log: {values['remote_log']}\n")
    return record


def stage_batch(root, directories):
    request = read_json(directories[0] / 'request.json')
    config = request['connection']
    batch = uuid.uuid4().hex
    with tempfile.TemporaryDirectory() as temporary:
        upload = Path(temporary)
        items = []
        for directory in directories:
            try:
                status(directory, 'staging')
                items.append(prepare(root, directory, upload))
            except Exception as exc:
                status(directory, 'failed', error=str(exc))
            finally:
                shutil.rmtree(directory / 'workspace', ignore_errors=True)
        if not items:
            return
        project = workspace_id(root)
        remote = f'{REMOTE}/{project}'
        batch_dir = upload / batch
        batch_dir.mkdir()
        write_json(batch_dir / 'batch.json', items)
        write_json(batch_dir / 'layout.json', {'site_records': workspace_layout('results', 'sites')})
        shutil.copyfile(Path(__file__).with_name('submission_batch.py'), batch_dir / 'submit.py')
        script = batch_dir / 'submit.sh'
        script.write_text('#!/bin/bash\ncd ' + shlex.quote(config['remote_root']) + ' || exit 1\nexec ' +
                          shlex.join(['flock', '.thetaide/site-launch.lock', config['python'],
                                      f'{remote}/{batch}/submit.py', config['python']]) + '\n')
        with transfer_lock(root, waiting=lambda: None):
            transfer.require_local_rsync(config)
            transfer._upload_bases(config, project)
            transfer.ssh(config, ['mkdir', '-p', remote])
            transfer.run_transfer([config.get('rsync_executable', 'rsync'), '-r', '--checksum', '--protect-args',
                                   '--rsync-path=' + config.get('remote_rsync', 'rsync'),
                                   '-e', transfer.rsync_shell(root, config), str(upload) + '/',
                                   config['host'] + ':' + config['remote_root'] + '/' + remote + '/'])
        destination = f'{remote}/{batch}'
        for item in items:
            status(directories[0].parent / item['ticket'], 'submitting', remote_batch=destination)
        command = [*request['command'], '--output=' + destination + '/submit.log', destination + '/submit.sh']
        # The login-side helper commits the ID before replying. A lost SSH response
        # can be reconciled by ticket without submitting the same work again.
        try:
            output = transfer.ssh(config, [config.get('control_python') or 'python3', destination + '/submit.py',
                                           '--enqueue', *command], log_stdout=False)
            receipt = json.loads(output)
        except Exception as exc:
            receipt = dict(state='unconfirmed', error=str(exc))
        for item in items:
            status(directories[0].parent / item['ticket'], **receipt)


def tickets(root, site):
    directory = WorkspacePaths(root).jobs / 'site-launch'
    return [record for path in sorted(directory.glob('*/status.json'))
            if (record := read_json(path)).get('site', '').removesuffix('/default') == site.removesuffix('/default')]


def reconcile(root, site):
    """Fetch receipts only on an explicit status or sync, including before first activation."""
    pending = [r for r in tickets(root, site) if r['state'] in ('accepted', 'unconfirmed')]
    errors = {}
    for batch in dict.fromkeys(r['remote_batch'] for r in pending):
        group = [r for r in pending if r['remote_batch'] == batch]
        directory = WorkspacePaths(root).jobs / 'site-launch'
        config = read_json(directory / group[0]['ticket'] / 'request.json')['connection']
        try:
            result = transfer.ssh(config, [config.get('control_python') or 'python3', batch + '/submit.py',
                                           '--status', *[r['ticket'] for r in group]], log_stdout=False)
            receipts = json.loads(result)
        except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as exc:
            errors.update({r['ticket']: str(exc) for r in group})
            transfer.transfer_output.emit(f'Could not read submission receipts: {exc}')
            continue
        for ticket, record in receipts.items():
            if ticket in {r['ticket'] for r in group}:
                path = directory / ticket
                with record_lock(path / 'status.json'):
                    current = read_json(path / 'status.json')
                    if current['state'] in ('accepted', 'unconfirmed') and any(
                            current.get(key) != value for key, value in record.items()):
                        status(path, **record)
    return errors


if __name__ == '__main__':
    directories = [Path(p) for p in sys.argv[2:]]
    try:
        stage_batch(Path(sys.argv[1]), directories)
    except Exception as exc:
        for directory in directories:
            if read_json(directory / 'status.json').get('state') in ('queued', 'staging'):
                status(directory, 'failed', error=str(exc))
        raise
