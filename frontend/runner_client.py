"""File IPC shared by CLI and desktop launch clients."""
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import uuid

from src.app.sites.storage import write_json
from src.app.workspace import WorkspacePaths
from src.app.user_settings import user_settings_path


def start_runner(config):
    directory = Path(config['ipc_dir'])
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    # A unique config avoids concurrent desktop startups overwriting each other's file.
    config_path = directory / (uuid.uuid4().hex + '.config')
    write_json(config_path, config)
    env = os.environ.copy()
    env.update(WorkspacePaths(config['project_root']).process_environment())
    # Runs execute experiment and Hub component code: they get no access to an MCP server's tools.
    for name in ('THETA_MCP_URL', 'THETA_MCP_TOKEN'):
        env.pop(name, None)
    source_root = str(Path(__file__).resolve().parent.parent)
    env['PYTHONPATH'] = source_root + os.pathsep + env.get('PYTHONPATH', '')
    options = {'start_new_session': True} if os.name != 'nt' else {
        'creationflags': subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.DETACHED_PROCESS}
    with open(directory / 'runner.log', 'ab') as output:
        return subprocess.Popen(
            [sys.executable, '-m', 'frontend.job_runner', str(config_path)],
            cwd=source_root, env=env, stdin=subprocess.DEVNULL, stdout=output, stderr=output, **options,
        )


def launch(root, site, experiment, overrides):
    paths = WorkspacePaths(root)
    directory = paths.jobs / 'runner'
    process = start_runner(dict(
        store_path=str(paths.jobs / 'jobs.db'), project_root=str(paths.root),
        ipc_dir=str(directory), settings_path=str(user_settings_path()),
    ))
    ticket = uuid.uuid4().hex
    request = directory / (ticket + '.request')
    write_json(request, dict(method='site_launch', args=[site, experiment, overrides]))
    reply = request.with_suffix('.reply')
    deadline = time.monotonic() + 60
    while not reply.exists():
        if process.poll() not in (None, 0):
            raise RuntimeError(f"Could not start the desktop queue runner. See {directory / 'runner.log'}")
        if time.monotonic() >= deadline:
            raise RuntimeError(f'Runner acknowledgment timed out for ticket {ticket}. See {directory / "runner.log"}')
        time.sleep(.025)
    value = json.loads(reply.read_text())
    reply.unlink(missing_ok=True)
    if 'error' in value:
        raise ValueError(value['error'])
    return value['result']
