"""Startup must build the active editor without importing executable providers."""
import json
import os
from pathlib import Path
import subprocess
import sys
from unittest.mock import patch

import pytest
from PyQt6.QtWidgets import QApplication

from frontend.config_panes import ConfigWorkspace
from frontend.config_viewer import ConfigViewer
from src.app.pipeline.exceptions import ConfigurationError
from src.app.pipeline.validation import find_missing_components, find_unavailable_components
from src.app.workspace import WorkspacePaths
from src.app.workspace import workspace_layout
from workspace_helpers import workspace


@pytest.mark.parametrize("hide_before_activation", [False, True])
def test_components_first_open_waits_for_page_visibility(tmp_path, monkeypatch, hide_before_activation):
    from PyQt6.QtCore import QEvent, QObject
    from PyQt6.QtWidgets import QStackedWidget, QVBoxLayout, QWidget
    from frontend.components_panel import ComponentsPanel

    app = QApplication.instance() or QApplication([])
    monkeypatch.setenv("THETA_WORKSPACE", str(tmp_path))
    config = tmp_path / workspace_layout("profiles", "model/demo.yaml")
    config.parent.mkdir(parents=True)
    config.write_text("hidden_sizes: [64, 32]\nactivation: relu\n")
    host = QWidget()
    stack = QStackedWidget(host)
    QVBoxLayout(host).addWidget(stack)
    other = QWidget()
    stack.addWidget(other)
    panel = ComponentsPanel(parent=host, lazy=True)
    stack.addWidget(panel)
    shown_windows = []

    class WindowObserver(QObject):
        def eventFilter(self, watched, event):
            if event.type() == QEvent.Type.Show and isinstance(watched, QWidget) and watched.isWindow():
                shown_windows.append(watched)
            return False

    observer = WindowObserver()
    try:
        host.show()
        app.processEvents()
        app.installEventFilter(observer)
        original = panel.init_default_component
        loads = []

        def load_default():
            # Descendants have completed their show transition before rendering.
            assert panel.viewer.isVisible()
            loads.append(True)
            original()

        monkeypatch.setattr(panel, "init_default_component", load_default)
        stack.setCurrentWidget(panel)
        assert panel.active_path is None and not loads
        if hide_before_activation:
            stack.setCurrentWidget(other)
            app.processEvents()
            assert panel.active_path is None and not loads
            stack.setCurrentWidget(panel)
        app.processEvents()
        assert loads == [True]
        assert panel.active_path == config
        assert panel.viewer.raw_data["hidden_sizes"] == [64, 32]
        assert not shown_windows
        assert not host.isMinimized()
        stack.setCurrentWidget(other)
        stack.setCurrentWidget(panel)
        app.processEvents()
        assert loads == [True]
    finally:
        app.removeEventFilter(observer)
        host.close()
        host.deleteLater()


@pytest.fixture
def declared_workspace(tmp_path, monkeypatch):
    paths = WorkspacePaths(tmp_path)
    root = paths.components / "declared"
    root.mkdir(parents=True)
    (root / "provider.py").write_text("import missing_startup_dependency_123\nclass Provider: pass\n")
    manifest = {
        "id": "declared", "name": "Declared", "version": "1.0.0", "kind": "model",
        "storage_version": 3, "api_version": 1,
        "capabilities": [
            {"id": name, "kind": kind, "aliases": [alias], "entry_point": "provider.py:Provider"}
            for kind, name, alias in [("algorithm", "declared/agent", "AgentAlias"),
                                      ("model", "declared/model", "ModelAlias"),
                                      ("env", "declared/env", "EnvAlias")]
        ],
        "payload": {"implementations": ["provider.py"], "resources": [], "configs": {}},
    }
    (root / ".theta_component.json").write_text(json.dumps(manifest))
    monkeypatch.setenv("THETA_WORKSPACE", str(paths.root))
    monkeypatch.delenv("THETA_DATA_DIR", raising=False)
    return paths, root


def test_availability_uses_aliases_variants_and_one_discovery_pass(declared_workspace, monkeypatch):
    paths, root = declared_workspace
    cfg = {"paradigm": "online_rl", "env": "EnvAlias", "methods": {
        "one": {"agent": "AgentAlias_variant", "model": "ModelAlias"},
        "two": {"agent": "declared/agent", "model": "declared/model"},
        "disabled": {"enabled": False, "agent": "absent", "model": "absent"},
    }}
    # Count actual discovery without suppressing freshness checks.
    original = WorkspacePaths.manifests
    calls = []
    def manifests(self, *args, **kwargs):
        calls.append(self)
        return original(self, *args, **kwargs)
    monkeypatch.setattr(WorkspacePaths, "manifests", manifests)
    with patch("src.app.core.provider_loader.load_capability", side_effect=AssertionError("executed")):
        assert find_unavailable_components(cfg, paths=paths) == []
    assert calls.count(paths) == 1
    # Runtime preflight still proves imports work and reports missing dependencies.
    with pytest.raises(ConfigurationError, match="missing_startup_dependency_123"):
        find_missing_components(cfg)
    # External removals and additions are visible on the next operation.
    manifest = root / ".theta_component.json"
    content = manifest.read_text()
    manifest.unlink()
    assert "model: ModelAlias" in find_unavailable_components(cfg, paths=paths)
    manifest.write_text(content)
    assert find_unavailable_components(cfg, paths=paths) == []


def _saved_layout(rels, current):
    return {"root": {"tabs": [{"path": rel, "pinned": False} for rel in rels], "current": current}, "active": 0}


def test_restore_loads_only_active_and_reads_latest_inactive_file(tmp_path):
    app = QApplication.instance() or QApplication([])
    paths = WorkspacePaths(workspace(tmp_path))
    folder = paths.experiments / "g"
    folder.mkdir(parents=True)
    for name in ("one", "two", "three"):
        (folder / f"{name}.yaml").write_text(f"experiment_id: {name}\nseed: 1\n")
    manager = ConfigWorkspace()
    events = []
    manager.current_tab_changed.connect(lambda rel, viewer: events.append(rel))
    rels = [f"experiment/g/{name}.yaml" for name in ("one", "two", "three")]
    loaded = []
    original = ConfigViewer.load_file
    def load(self, path, rel):
        loaded.append(rel)
        return original(self, path, rel)
    with patch.object(ConfigViewer, "load_file", load):
        assert manager.restore_layout(paths.config_location, _saved_layout(rels + [rels[0]], 1))
        assert loaded == [rels[1]]
        assert events == [rels[1]]
        assert [viewer.current_rel_path for viewer in manager.viewers()] == rels
        assert not any(manager.is_pinned(viewer) for viewer in manager.viewers())
        inactive = manager.viewers()[0]
        assert inactive.raw_data == {}
        replacement = folder / "one.tmp"
        replacement.write_text("experiment_id: one\nseed: 123\n")
        replacement.replace(folder / "one.yaml")
        manager._reload_external_changes()
        manager.reload_open_files()
        manager.refresh_component_choices()
        assert inactive.raw_data == {}  # Refreshes do not materialize hidden forms.
        manager.focus_viewer(inactive)
        assert inactive.raw_data["seed"] == 123
        assert loaded.count(rels[0]) == 1
        inactive.raw_data["seed"] = 456
        inactive.is_dirty = True
        manager.active_pane().setCurrentIndex(1)
        manager.focus_viewer(inactive)
        assert inactive.raw_data["seed"] == 456 and inactive.is_dirty
        # Unseen tabs can be renamed and closed without loading or writing YAML.
        (folder / "three.yaml").rename(folder / "renamed.yaml")
        manager._on_viewer_file_renamed(rels[2], "experiment/g/renamed.yaml")
        manager.close_tabs_matching(lambda rel: rel.endswith("renamed.yaml"))
        assert rels[2] not in loaded
        assert not any(v.current_rel_path == "experiment/g/renamed.yaml" for v in manager.viewers())
    manager.close()


def test_missing_saved_active_falls_back_to_first_tab(tmp_path):
    app = QApplication.instance() or QApplication([])
    paths = WorkspacePaths(workspace(tmp_path))
    root = paths.profiles
    root.mkdir(parents=True)
    (root / "one.yaml").write_text("seed: 7\n")
    manager = ConfigWorkspace()
    state = {"root": {"tabs": [{"path": "one.yaml"}, {"path": "gone.yaml"}], "current": 1}, "active": 3}
    assert manager.restore_layout(paths.config_location, state)
    assert manager.current_viewer().raw_data["seed"] == 7
    manager.close()


@pytest.mark.parametrize("saved_session", [True, False])
def test_fresh_window_restores_without_training_imports_or_initial_composition(tmp_path, saved_session):
    # Use a fresh interpreter so earlier tests cannot conceal eager imports.
    script = r'''
import importlib.abc, json, sys
from pathlib import Path
attempted = []
class RejectTraining(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if fullname.split('.')[0] in {'torch', 'lightning', 'pytorch_lightning', 'matplotlib', 'stable_baselines3', 'optuna'}:
            attempted.append(fullname)
            raise AssertionError('startup imported ' + fullname)
sys.meta_path.insert(0, RejectTraining())
from PyQt6.QtCore import QObject, Qt
from PyQt6.QtWidgets import QApplication, QWidget
import frontend.app as module
from frontend.job_manager import JobManager
QApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts, True)
app = QApplication([])
class Terminal(QWidget):
    def __init__(self, *, parent=None, **kwargs):
        super().__init__(parent)
        self.terminals = []
    def apply_theme(self, *args): pass
    def configure(self, **kwargs): pass
    def set_font_size(self, *args): pass
class Jobs(JobManager):
    def __init__(self, **kwargs):
        QObject.__init__(self, kwargs.get('parent'))
        self.jobs = {}
        self._queue = {'running': False, 'active': [], 'queued': [], 'finished': []}
    def shutdown(self): pass
class Backend:
    def __init__(self, *args, **kwargs): self.compositions = []; self.schemas = []; self.revisions = []
    def compose(self, *args, **kwargs): self.compositions.append((args, kwargs))
    def config_schema(self, *args): self.schemas.append(args)
    def config_revision(self, root, done): self.revisions.append((root, done))
    def list_runs(self, *args, **kwargs): pass
module.TerminalPanel = Terminal
module.JobManager = Jobs
module.LocalBackend = Backend
root = Path(sys.argv[1])
from src.app.workspace import workspace_layout
folder = root / workspace_layout('experiments', 'g')
folder.mkdir(parents=True)
for name in ('one', 'two'):
    (folder / (name + '.yaml')).write_text('experiment_id: ' + name + '\nmethods: {m: {agent: startup/agent, model: startup/model}}\n')
provider = root / workspace_layout('components', 'startup')
provider.mkdir(parents=True)
(provider / 'provider.py').write_text('import torch\nraise AssertionError("provider executed")\n')
(provider / '.theta_component.json').write_text(json.dumps({
    'id': 'startup', 'name': 'Startup', 'version': '1.0.0', 'kind': 'model',
    'storage_version': 3, 'api_version': 1,
    'capabilities': [{'kind': k, 'id': 'startup/' + n, 'entry_point': 'provider.py:Provider'}
                     for k, n in [('algorithm', 'agent'), ('model', 'model'), ('env', 'env')]],
    'payload': {'implementations': ['provider.py'], 'resources': [], 'configs': {}}}))
data = root / '.thetaide'
data.mkdir(exist_ok=True)
(data / 'settings.toml').write_text('[plugins]\nenabled = []\ndisabled = ["documentation", "text_editor", "arxiv_papers", "tensorboard", "model_builder"]\n'
    '[session]\nactive_pane = "config"\n'
    '[session.config_layout]\nroot = { tabs = [{ path = "experiment/g/one.yaml" }, { path = "experiment/g/two.yaml" }], current = 1 }\nactive = 0\n')
saved_session = sys.argv[2] == 'True'
if not saved_session:
    settings = (data / 'settings.toml').read_text().replace(
        '{ path = "experiment/g/one.yaml" }, { path = "experiment/g/two.yaml" }',
        '{ path = "experiment/g/missing.yaml" }')
    (data / 'settings.toml').write_text(settings)
expected = 'experiment/g/two.yaml' if saved_session else 'experiment/g/one.yaml'
loads = []
fallbacks = []
load = module.ConfigViewer.load_file
fallback = module.Window.init_default_experiment
module.ConfigViewer.load_file = lambda self, path, rel: (loads.append(rel), load(self, path, rel))[-1]
module.Window.init_default_experiment = lambda self: (fallbacks.append(True), fallback(self))[-1]
window = module.Window(data, workspace=root)
assert not attempted, attempted
assert not window.settings_view.page_widgets
assert window.components_panel.active_path is None
assert window.backend.compositions == [] and window.backend.schemas == []
assert not window.backend.revisions
assert loads.count(expected) == 1, loads
assert bool(fallbacks) is not saved_session
assert window.config_workspace.count() == (2 if saved_session else 1)
if saved_session:
    assert 'experiment/g/one.yaml' not in loads
assert not window.start_button.isEnabled()
compose_delay = window.compose_timer.interval()
window.compose_timer.setInterval(60_000)  # This section tests navigation, then requests validation explicitly.
window.show()
app.processEvents()
# First pane selection must not reload the already loaded form.
assert loads.count(expected) == 1, loads
assert len(window.backend.revisions) == 1
window.backend.revisions[0][1](123, None)
for _ in range(50):
    window.tabs.setCurrentWidget(window.console_panel)
    window.tabs.setCurrentWidget(window.config_panel)
app.processEvents()
assert len(window.backend.revisions) == 1
assert loads.count(expected) == 1, loads
assert not window.backend.compositions
window.compose_timer.setInterval(compose_delay)
window.request_compose()
assert len(window.backend.compositions) == 1
assert window.backend.compositions[0][0][0] == expected.removeprefix('experiment/').removesuffix('.yaml')
assert not window.start_button.isEnabled()
assert not window.backend.schemas
window.save_session()
if saved_session:
    assert 'experiment/g/one.yaml' not in loads
# A successful result enables Run without searching unrelated recipes.
callback = window.backend.compositions[0][0][2]
report = {'valid': True, 'errors': [], 'config_yaml': 'seed: 1',
          'config': {'env': 'startup/env', 'methods': {'m': {'agent': 'startup/agent', 'model': 'startup/model'}}}}
callback(report, None)
assert window.start_button.isEnabled(), window.start_button.toolTip()
assert not window.backend.schemas
if saved_session:
    window.config_workspace.focus_viewer(window.config_workspace.viewers()[0])
    assert loads.count('experiment/g/one.yaml') == 1
    assert not window.start_button.isEnabled()
    callback(report, None)  # The preceding tab's validation must stay obsolete.
    assert not window.start_button.isEnabled()
    from PyQt6.QtTest import QTest
    QTest.qWait(300)  # rapid tab changes coalesce before starting validation
    latest = window.backend.compositions[-1][0][2]
    latest(None, 'provider dependency unavailable')
    assert not window.start_button.isEnabled()
    assert window.compose_error == 'provider dependency unavailable'
# Lazily built settings remain usable in any navigation order.
for category in ('hotkeys', 'appearance', 'terminal', 'workspaces', 'backend', 'plugins', 'editor'):
    window.settings_view.show_tab(category)
    assert category in window.settings_view.page_widgets
window.close()
assert not attempted, attempted
'''
    result = subprocess.run([sys.executable, "-c", script, str(tmp_path), str(saved_session)],
                            cwd=Path(__file__).resolve().parents[1],
                            env={**os.environ, "QT_QPA_PLATFORM": "offscreen"},
                            capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stdout + result.stderr
