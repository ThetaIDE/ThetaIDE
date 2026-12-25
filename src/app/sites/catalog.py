"""Component-owned site defaults and named Hydra profiles.

A site package describes a cluster and can be shared with anyone who uses it. What belongs to one
person is in its ``_user.yaml``, layered over ``_defaults.yaml``. The package ships that file blank;
the filled-in copy is an override in the workspace, which exports leave out.
"""
import json
from pathlib import Path, PurePosixPath

import yaml
from omegaconf import OmegaConf

from src.app.core.provider_discovery import discovery_cached
from src.app.workspace import workspace_layout

from .storage import safe_path

USER = '_user.yaml'
# Settings that identify a person or their account. An export refuses a package that contains yours.
PRIVATE = ('connection.user', 'connection.identity_file', 'connection.remote_root', 'mail_user', 'resources.account')
USER_TEMPLATE = """\
# @package site
# Your settings for this cluster. The package ships this file blank. Fill in your own copy with
# `theta site configure {name} --user NAME --remote-root PATH`, which creates
# {override}. Exports and Git leave that copy out.
# Any site setting can go here; it wins over the cluster's _defaults.yaml.
#
# connection.user           your username on the cluster (null: your SSH config decides)
# connection.identity_file  your private key's path (null: your SSH config or agent decides)
# connection.remote_root    your Theta folder on the cluster, an absolute path in home storage
# connection.rsync_executable  rsync 3 or newer on this computer
# mail_user, mail_type      where the scheduler sends mail, and when
# resources.account         the account your jobs are charged to
# sync.mode                 what `theta site sync` downloads: metrics or results
# sync.diagnostics          whether a metrics sync also downloads monitor arrays
# sync.clean                after a full sync, remove ended runs from the cluster once they are
#                           completely downloaded and verified here
"""


def is_user_settings(selector):
    """Whether a config selector (``site/arc/_user.yaml``) is a site's personal settings."""
    path = PurePosixPath(str(selector))
    return path.parts[:1] == ('site',) and path.name == USER


@discovery_cached
def all_profiles(paths):
    # One resolver for the whole listing: each resolver scans every installed manifest.
    resolver = paths.config_resolver()
    def resolve(selector):
        resolved = resolver.resolve(selector)
        return resolved.file if resolved is not None else paths.config_location(selector)
    return {Path(selector).relative_to("site").with_suffix("").as_posix(): resolve(selector)
            for selector in resolver.selectors("site")}


def normalize(selector, available):
    """Profile for a selector; a bare site name selects that site's ``default`` profile."""
    if '/' not in selector and selector + '/default' in available:
        selector += '/default'
    return selector


def _paths(root):
    from src.app.workspace import WorkspacePaths
    return root if isinstance(root, WorkspacePaths) else WorkspacePaths(root)


def load(root, selector, *, available=None):
    """Merged site profile; pass ``available`` (from all_profiles) when loading several."""
    available = all_profiles(_paths(root)) if available is None else available
    selector = normalize(selector, available)
    def read(name, parents=()):
        if name in parents: raise ValueError('Cyclic site defaults')
        if name not in available: raise ValueError(f'Unknown site profile: {name}')
        data = OmegaConf.load(available[name])
        merged = OmegaConf.create({})
        for entry in data.get('defaults', []):
            if entry == '_self_':
                merged = OmegaConf.merge(merged, OmegaConf.masked_copy(data, [k for k in data if k != 'defaults']))
            elif isinstance(entry, str):
                dependency = entry.removeprefix('/site/') if entry.startswith('/site/') else entry
                merged = OmegaConf.merge(merged, read(dependency, (*parents, name)))
        if '_self_' not in data.get('defaults', []):
            merged = OmegaConf.merge(merged, OmegaConf.masked_copy(data, [k for k in data if k != 'defaults']))
        return merged
    return OmegaConf.to_container(read(selector), resolve=True)


def defaults_path(root, site):
    paths = _paths(root)
    component = normalize(site, all_profiles(paths)).split('/')[0]
    return paths.resolve_config(f'site/{component}/_defaults.yaml')


def sync_settings(root, site):
    """What `theta site sync` pulls by default and whether a full sync cleans the cluster."""
    given = load(root, site).get('sync') or {}
    values = {'mode': 'metrics', 'diagnostics': False, 'clean': True}
    if unknown := sorted(set(given) - set(values)):
        raise ValueError(f'Unknown sync settings of site {site}: ' + ', '.join(unknown))
    values.update({key: value for key, value in given.items() if value is not None})
    if values['mode'] not in ('metrics', 'results'):
        raise ValueError('sync.mode must be metrics or results')
    for key in ('diagnostics', 'clean'):
        if type(values[key]) is not bool: raise ValueError(f'sync.{key} must be true or false')
    return values


def private_values(settings):
    """The personal values in a site's settings, by dotted key."""
    from omegaconf import OmegaConf
    config = OmegaConf.create(settings)
    found = {key: OmegaConf.select(config, key) for key in PRIVATE}
    return {key: str(value) for key, value in found.items() if value not in (None, '')}


def _default_resources(root, scheduler):
    """The defaults of the allocation settings `scheduler` declares, as a new site's `resources`."""
    from src.app.verifier.components import scheduler_settings
    declared = (scheduler_settings({'scheduler': scheduler}, _paths(root)).get('resources') or {}).get('properties') or {}
    defaults = {key: schema['default'] for key, schema in declared.items() if 'default' in schema}
    return {'resources': defaults} if defaults else {}


def create(root, name, data=None, variants=None, *, scheduler=None):
    """Author a site component. `scheduler` names an installed scheduler capability;
    omitted, the profile records none and launch reports the missing selection."""
    component = safe_path(root, workspace_layout('components', name))
    directory = component / 'configs/site' / name
    directory.mkdir(parents=True, exist_ok=True)
    data = dict(data or {'scheduler': scheduler, 'venv_dir': 'venv', **_default_resources(root, scheduler)})
    data.setdefault('connection', {'host': None, 'python': 'venv/bin/python3',
        'ssh_config': f'package://{name}-site/ssh_config', 'ssh_connect_timeout_seconds': 60, 'remote_rsync': 'rsync'})
    data.setdefault('shortcuts', {'directory': workspace_layout('state', 'shortcuts', name)})
    data = {'defaults': ['_self_', f'/site/{name}/_user'], **data}
    personal = {'connection': {'user': None, 'identity_file': None, 'remote_root': None, 'rsync_executable': 'rsync'},
                'mail_user': None, 'sync': {'mode': 'metrics', 'diagnostics': False, 'clean': True}}
    header = USER_TEMPLATE.format(name=name, override=workspace_layout('profiles', 'site', name, USER))
    (directory / USER).write_text(header + yaml.safe_dump(personal, sort_keys=False))
    note = '' if data.get('scheduler') else '# Set scheduler to the capability ID of an installed scheduler component.\n'
    (directory / '_defaults.yaml').write_text('# @package site\n' + note + yaml.safe_dump(data, sort_keys=False))
    for profile, overrides in {'default': {}, **(variants or {})}.items():
        value = {'defaults': [f'/site/{name}/_defaults', '_self_'], **overrides}
        (directory / (profile + '.yaml')).write_text('# @package site\n' + yaml.safe_dump(value, sort_keys=False))
    (component / 'site.py').write_text('"""Site metadata; execution uses the shared scheduler adapter."""\nSITE = ' + repr({'scheduler': data.get('scheduler')}) + '\n')
    (component / 'ssh_config').write_text('# OpenSSH aliases of this cluster. Your username and key go in _user.yaml.\nInclude ~/.ssh/config\n')
    configs = {f'site/{name}/{p.name}': f'configs/site/{name}/{p.name}' for p in directory.glob('*.yaml')}
    manifest = {'id': name + '-site', 'name': name, 'kind': 'site', 'version': '1.0.0', 'storage_version': 3, 'api_version': 1,
                'compatibility': {'sdk': '>=3.14,<4'},
                'capabilities': [{'id': name, 'kind': 'site', 'entry_point': 'site.py:SITE'}],
                'config_paths': list(configs), 'payload': {'implementations': ['site.py'], 'resources': ['ssh_config'], 'configs': configs}}
    (component / '.theta_component.json').write_text(json.dumps(manifest, indent=2) + '\n')
    return component


def configure(root, selector, values, *, scheduler=None):
    """Set connection values: the address in a cluster package you author, the rest in your own settings."""
    from src.app.components.configuration import ConfigurationFiles
    paths = _paths(root)
    component = normalize(selector, all_profiles(paths)).split('/')[0]
    shared = f'site/{component}/_defaults.yaml'
    if paths.config_resolver().resolve(shared) is None:
        if not values.get('host') or not values.get('remote_root'):
            raise ValueError(f'There is no site {component!r}. To create it, give its --host and --remote-root')
        create(paths.root, component, scheduler=scheduler)
    files = ConfigurationFiles(paths)
    values = dict(values)
    defaults = paths.config_resolver().resolve(shared, required=True)
    if 'host' in values and defaults.package and defaults.package.origin == 'user' and not defaults.overridden:
        _assign(files, defaults.file, {'host': values.pop('host')})
    if values:
        _assign(files, files.create_override(f'site/{component}/{USER}'), values)
    return load(paths, selector)['connection']


def _assign(files, path, connection):
    files.configure(path, [f'connection.{key}={json.dumps(value)}' for key, value in connection.items()])
