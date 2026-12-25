import functools
import os
import shutil
import sys
from pathlib import Path

import pytest
from src.app.workspace import workspace_layout

try:
    import resource

    soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
    if soft < 4096:
        resource.setrlimit(resource.RLIMIT_NOFILE, (min(4096, hard), hard))
except Exception:
    pass

PROJECT_ROOT = Path(__file__).parent.parent
SRC_DIR = PROJECT_ROOT / "src"
TEST_WORKSPACE_CONFIG = Path(__file__).parent / "fixtures" / "workspace_config"
TEST_WORKSPACE_EXTRAS = Path(__file__).parent / "fixtures" / "workspace_extras"
BASE_WORKSPACE_FILES = Path(__file__).parent / "fixtures" / "base_workspace"

for p in [
    str(PROJECT_ROOT),
    str(SRC_DIR),
    str(SRC_DIR / "app"),
]:
    if p not in sys.path:
        sys.path.insert(0, p)



@functools.cache
def base_workspace():
    """The workspace every test runs in unless it builds its own: ``tests/fixtures/base_workspace``.

    It never reads the developer's research folder, installed packages, ignored recipes or
    ``.thetaide`` state. The fixture packages (``sb3-dev``, ``d3rlpy-dev``,
    ``gym_classic_control_dev``, ``blendrl-dev``) provide the algorithms, environment and
    composite model. Built once per test session; tests that change workspace content use
    their own ``tmp_path`` workspace.
    """
    import atexit
    import tempfile
    from src.app.workspace import create_identity
    root = Path(tempfile.mkdtemp(prefix="theta-test-workspace-"))
    atexit.register(shutil.rmtree, root, ignore_errors=True)
    shutil.copytree(BASE_WORKSPACE_FILES, root, dirs_exist_ok=True,
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    create_identity(root)
    return root


def empty_store():
    """A new, empty package store: tests never read or write the application's installed packages."""
    import atexit
    import tempfile
    store = Path(tempfile.mkdtemp(prefix="theta-test-store-"))
    atexit.register(shutil.rmtree, store, ignore_errors=True)
    return store


# Selected at import, so module-level catalog lookups during collection see it too.
os.environ["THETA_WORKSPACE"] = str(base_workspace())
os.environ["THETA_STORE"] = str(empty_store())
os.environ["XDG_CONFIG_HOME"] = str(empty_store())
os.environ.pop("THETA_DATA_DIR", None)


@pytest.fixture(scope="session", autouse=True)
def _session_workspace():
    """Select the base workspace before module- and class-scoped fixtures run."""
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("THETA_WORKSPACE", str(base_workspace()))
        patch.delenv("THETA_DATA_DIR", raising=False)
        yield


@pytest.fixture(autouse=True)
def tracked_workspace(_session_workspace, monkeypatch, tmp_path_factory, request):
    """Select the base workspace as every test's process workspace, with an empty package store.

    ``WorkspacePaths.for_process()``, ``get_catalog()``, Hydra composition and worker
    subprocesses then never resolve the developer's own research folder, installed packages or
    ``.thetaide`` state. Tests that need other packages build their own workspace and select
    it with ``THETA_WORKSPACE``.
    """
    root = base_workspace()
    monkeypatch.setenv("THETA_WORKSPACE", str(root))
    monkeypatch.setenv("THETA_STORE", str(tmp_path_factory.mktemp("store")))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path_factory.mktemp("preferences")))
    if "tmp_path" in request.fixturenames:
        # Every test's tmp_path is an empty workspace; a test that needs a plain folder uses a subfolder.
        from src.app.workspace import create_identity
        create_identity(request.getfixturevalue("tmp_path"))
    monkeypatch.delenv("THETA_DATA_DIR", raising=False)
    return root


def copy_research_config(target):
    """Copy every non-bundled profile the base workspace resolves into ``target``.

    Bundled profiles still come from the application; fixture package profiles become
    editable files of an isolated workspace.
    """
    from src.app.core.provider_catalog import DuplicateProvider
    from src.app.workspace import WorkspacePaths
    target = Path(target)
    resolver = WorkspacePaths(base_workspace()).config_resolver()
    for selector in resolver.selectors():
        try:
            resolved = resolver.resolve(selector)
        except DuplicateProvider:
            continue
        if resolved is None or resolved.origin in ("bundled", "framework"):
            continue
        destination = target / selector
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(resolved.file, destination)
    return target


def build_fixture_workspace(root):
    """Copy the base workspace plus test profiles and fixture packages into ``root``.

    ``test-models`` provides ``dnn``; see ``base_workspace`` for the rest.
    """
    from src.app.workspace import WorkspacePaths
    root = Path(root)
    shutil.copytree(base_workspace(), root, dirs_exist_ok=True)
    shutil.copytree(TEST_WORKSPACE_EXTRAS, root, dirs_exist_ok=True)
    shutil.copytree(TEST_WORKSPACE_CONFIG, root, dirs_exist_ok=True)
    return root


@pytest.fixture
def fixture_workspace(tmp_path, monkeypatch):
    """An isolated workspace: see ``build_fixture_workspace``."""
    build_fixture_workspace(tmp_path)
    monkeypatch.setenv("THETA_WORKSPACE", str(tmp_path))
    monkeypatch.delenv("THETA_DATA_DIR", raising=False)
    return tmp_path


@pytest.fixture(scope="session")
def _tuner_workspace_root(tmp_path_factory):
    from component_fixtures import install_privately
    base = tmp_path_factory.mktemp("tuner-workspace")
    root = build_fixture_workspace(base / "workspace")
    return root, install_privately(root, "search-tuner", base / "archives", base / "store")


@pytest.fixture
def tuner_workspace(_tuner_workspace_root, monkeypatch):
    """The fixture workspace with the ``search`` test tuner installed, selected for the process.

    Built once per session: tests using it must not change its files.
    """
    from component_fixtures import share_store
    root, store = _tuner_workspace_root
    share_store(store)
    monkeypatch.setenv("THETA_WORKSPACE", str(root))
    monkeypatch.delenv("THETA_DATA_DIR", raising=False)
    try:
        from frontend.config_panel.catalogs import invalidate_config_tree
    except ImportError:  # no GUI stack installed
        yield root
        return
    invalidate_config_tree()
    yield root
    invalidate_config_tree()


@pytest.fixture
def tuner_monitor_workspace(tmp_path):
    """A ready independent monitor contribution, with provider imports forbidden."""
    from src.app.workspace import WorkspacePaths
    root = tmp_path / workspace_layout('components', 'lattice')
    shutil.copytree(PROJECT_ROOT / 'tests/fixtures/contribution_tuner', root)
    (root / 'provider.py').write_text('raise AssertionError("monitor imported tuner")')
    return (WorkspacePaths(tmp_path, application=tmp_path / 'empty-app'),
            {'tuning': {'component': 'lattice', 'options': {'lattice': {'token': 'configured'}}}})


# Qt requires QtWebEngineWidgets to be imported before any QApplication exists.
# Test modules build one at import time, so whichever module pytest collects
# first would otherwise decide whether the web engine is usable for all of them
# — and the modules that need it fail to import and skip silently rather than
# failing. Importing it here, before any test module is collected, removes the
# ordering dependency.
try:
    from PyQt6 import QtWebEngineWidgets  # noqa: F401
except ImportError:
    pass


@pytest.fixture(autouse=True)
def _delete_leftover_widgets():
    """Free the windows a test leaves behind.

    close() only hides a widget, and deleteLater() is not honoured without a
    running event loop, so every Window a test builds (~800 widgets) used to
    live until the session ended. app.setStyleSheet() restyles every live
    widget, so each new Window got slower until GUI tests hit the timeout.
    """
    yield
    if "PyQt6.QtWidgets" not in sys.modules:
        return
    from PyQt6.QtCore import QEvent
    from PyQt6.QtWidgets import QApplication

    app = QApplication.instance()
    if app is None:
        return
    for widget in app.topLevelWidgets():
        widget.deleteLater()
    QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete.value)


@pytest.fixture(autouse=True)
def _no_hub_network(monkeypatch):
    """Keep the Component Hub offline in tests.

    Opening a HubView starts fetch_index_async: a thread that downloads the registry from
    GitHub and signals the view when it is done. Tests close the view straight away, so the
    thread outlived it (and wrote a .thetaide cache into the workspace); on CI that aborted
    the whole run. Tests that need components set client.components themselves.
    """
    if "frontend.hub.client" not in sys.modules:
        try:
            import frontend.hub.client  # noqa: F401
        except ImportError:  # no GUI stack installed
            return
    monkeypatch.setattr(
        sys.modules["frontend.hub.client"].HubClient, "fetch_index_async", lambda self, force=False: None
    )


@pytest.fixture(autouse=True)
def _no_system_trash(monkeypatch, tmp_path_factory):
    """Deleting in a test must not put anything in the Trash of whoever runs it."""
    try:
        import frontend.trash
    except ImportError:  # no GUI stack installed
        return

    def stand_in(path):
        path = Path(path)
        path.rename(tmp_path_factory.mktemp("trash") / path.name)
        return True

    monkeypatch.setattr(frontend.trash, "_system_trash", stand_in)


@pytest.fixture
def own_workspace(tmp_path, monkeypatch):
    """Select a copy of the base workspace in ``tmp_path``, so a run's results land in ``tmp_path``."""
    shutil.copytree(base_workspace(), tmp_path, dirs_exist_ok=True)
    monkeypatch.setenv("THETA_WORKSPACE", str(tmp_path))
    monkeypatch.delenv("THETA_DATA_DIR", raising=False)
    return tmp_path


@pytest.fixture
def workspace_results(tmp_path, monkeypatch):
    """Select ``tmp_path`` as the process workspace and return its results folder."""
    from src.app.workspace import WorkspacePaths
    monkeypatch.setenv("THETA_WORKSPACE", str(tmp_path))
    monkeypatch.delenv("THETA_DATA_DIR", raising=False)
    return WorkspacePaths.for_process().results


@pytest.fixture
def project_root():
    """Return the project root directory."""
    return PROJECT_ROOT


@pytest.fixture
def tmp_results(tmp_path):
    """Create a temporary results directory structure."""
    for sub in ["logs", "plots", "checkpoints", "datasets"]:
        (tmp_path / sub).mkdir()
    return tmp_path


@pytest.fixture(autouse=True)
def _sync_queue_checkout(monkeypatch):
    """The sync queue groups requests by the remote checkout a site reads, from its site profile.
    Test sites are stubs without one; name the checkout after the site instead."""
    from src.app.sites import sync_queue
    monkeypatch.setattr(sync_queue, 'target', lambda root, site: f'{site}:/checkout')
