"""Independent GUI fixture: edit, save, compose, export and plot outside the checkout."""
import pytest
from pathlib import Path
from zipfile import ZipFile

pytest.importorskip('PyQt6')
from PyQt6.QtWidgets import QApplication
from src.app.workspace import WorkspacePaths
from src.app.components.configuration import ConfigurationFiles
from src.app.pipeline.compose import compose_experiment
from src.app.services.component_exporter import ComponentExporter, ComponentExportOptions
from frontend.config_viewer import ConfigViewer
from frontend.config_model import ConfigTree
from frontend.figures.view import FigureWorkspace
from frontend.local_backend import LocalBackend
from test_config_provenance import provider, recipe
from workspace_helpers import workspace_paths


def test_startup_remembers_the_last_opened_workspace(tmp_path, monkeypatch):
    from PyQt6.QtCore import QSettings
    from frontend import workspaces

    settings = QSettings(str(tmp_path / 'app.ini'), QSettings.Format.IniFormat)
    monkeypatch.setattr(workspaces, '_recent_settings', lambda: settings)
    first, last = [workspace_paths(tmp_path / name).root for name in ('first', 'last')]
    assert workspaces.last_workspace() is None
    workspaces.remember_workspace(first)
    workspaces.remember_workspace(last)
    assert workspaces.last_workspace() == last
    last.rename(last.with_name('moved'))
    assert workspaces.last_workspace() is None
    assert workspaces.recent_workspaces() == [first]


def test_empty_ide_open_action_validates_folders_and_confirms_creation(tmp_path, monkeypatch):
    from PyQt6.QtGui import QKeySequence
    from PyQt6.QtWidgets import QLabel, QMessageBox
    from frontend import workspaces

    app = QApplication.instance() or QApplication([])
    from frontend.app import Window

    validation_calls = []
    monkeypatch.setattr(Window, '_start_initial_validation', lambda self: validation_calls.append(self))
    window = Window(None)
    window.show()
    app.processEvents()
    assert not validation_calls
    file_menu = next(menu.menu() for menu in window.menuBar().actions() if menu.text() == 'File')
    action = next(action for action in file_menu.actions()
                  if action.text() == 'Open Workspace…')
    assert window.centralWidget() is window.tabs
    assert window.tabs.currentWidget() is window.config_panel
    assert window.config_tree.tree.topLevelItemCount() == 0
    assert window.config_workspace.count() == 0
    assert not hasattr(window, 'jobs')
    assert action.shortcut() in QKeySequence.keyBindings(QKeySequence.StandardKey.Open)
    assert any(label.text() == action.shortcut().toString(QKeySequence.SequenceFormat.NativeText)
               + ' to open or create workspace' for label in window.config_panel.findChildren(QLabel))
    opened, warned, asked = [], [], []
    window.workspace_requested.connect(opened.append)
    monkeypatch.setattr(workspaces.QMessageBox, 'warning', lambda *args: warned.append(args))
    answer = QMessageBox.StandardButton.No

    def confirm(*args):
        asked.append(args)
        return answer

    monkeypatch.setattr(workspaces.QMessageBox, 'question', confirm)
    monkeypatch.setattr(workspaces.QFileDialog, 'getExistingDirectory', lambda *args: selection)
    selection = ''
    action.trigger()
    incompatible = tmp_path / 'incompatible'
    incompatible.mkdir()
    (incompatible / 'notes.txt').touch()
    selection = str(incompatible)
    action.trigger()
    assert len(warned) == 1
    assert not opened and not asked

    empty = tmp_path / 'empty'
    empty.mkdir()
    selection = str(empty)
    action.trigger()
    assert len(asked) == 1 and not list(empty.iterdir())
    answer = QMessageBox.StandardButton.Yes
    action.trigger()
    assert opened == [empty] and WorkspacePaths.is_workspace(empty)
    action.trigger()
    assert opened == [empty, empty] and len(asked) == 2
    window.close()


def test_opening_another_workspace_drops_state_from_the_current_process(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from frontend import workspaces
    first, second = [workspace_paths(tmp_path / name) for name in ('first', 'second')]
    window = SimpleNamespace(workspace_paths=first)
    monkeypatch.setenv('THETA_WORKSPACE', str(first.root))
    monkeypatch.setenv('THETA_DATA_DIR', str(first.data_dir))
    starts = []

    class Process(workspaces.QProcess):
        def startDetached(self):
            starts.append(self)
            return True, 123

    monkeypatch.setattr(workspaces, 'QProcess', Process)
    workspaces.open_in_new_process(window, first.root)
    workspaces.open_in_new_process(window, second.root)
    assert len(starts) == 1
    child = starts[0]
    assert child.arguments()[-2:] == ['--workspace', str(second.root)]
    assert child.workingDirectory() == str(second.root)
    assert not child.processEnvironment().contains('THETA_DATA_DIR')
    assert not child.processEnvironment().contains('THETA_WORKSPACE')


def test_two_desktops_keep_editor_backend_and_figures_in_their_workspace(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    unrelated = tmp_path / 'launch'
    unrelated.mkdir()
    monkeypatch.chdir(unrelated)
    viewers, figures, backends = [], [], []
    workspaces = [workspace_paths(tmp_path / name) for name in ('one', 'two')]
    try:
        for width, paths in enumerate(workspaces, 17):
            provider(paths, 'independent', width)
            recipe(paths)
            override = ConfigurationFiles(paths).create_override('model/fixture/net')
            viewer = ConfigViewer(workspace=paths)
            viewers.append(viewer)
            viewer.is_component_mode = True
            viewer.load_file(override, 'model/fixture/net.yaml')
            assert viewer.tree.workspace == paths
            assert viewer.raw_data['width'] == width
            viewer.document.set(('width',), width - 1)
            assert viewer.save_to_disk()
            assert compose_experiment('probe', workspace=paths).cfg.model.width == width - 1
            result = ComponentExporter(paths).export(override, ComponentExportOptions(output_path=paths.root / 'model.zip'))
            assert result.success, result.error
            with ZipFile(result.export_path) as archive:
                assert f'width: {width - 1}' in archive.read('configs/model/fixture/net.yaml').decode()
            fig = FigureWorkspace(paths=paths)
            figures.append(fig)
            assert fig.source.paths == paths
            backend = LocalBackend(workspace=paths, isolate_validation=True)
            backends.append(backend)
        # A second window must not redirect the first viewer's schema, save or validation worker.
        for width, paths, viewer, backend in zip((17, 18), workspaces, viewers, backends):
            assert viewer.tree.models['fixture/net'].parameters['width'] == width - 1
            report = backend._validator.call('compose', 'probe', [], None)
            assert report['config']['model']['width'] == width - 1
        assert not list(unrelated.iterdir())
    finally:
        for backend in backends: backend.shutdown()
        for widget in [*viewers, *figures]: widget.close(); widget.deleteLater()
        app.processEvents()


def test_optional_settings_lifecycle_and_clean_host(tmp_path):
    from frontend.extension_settings import ExtensionSettings
    from frontend.site_sync import SiteSyncControl
    from component_fixtures import install_fixture
    from src.app.core.contributions import ContributionRegistry
    app = QApplication.instance() or QApplication([])
    paths = workspace_paths(tmp_path / 'workspace')
    host = ExtensionSettings('settings.site', workspace=paths)
    host.show()
    sync = SiteSyncControl('results', workspace=paths)
    sync.show()
    app.processEvents()
    assert not host.scope.active and host.maximumHeight() == 0
    assert not sync.button.isVisible()
    install_fixture(paths, 'batch-scheduler', tmp_path / 'archives')
    host.reconcile()
    assert len(host.scope.active) == 1
    cfg = {'site': {'scheduler': 'batch', 'connection': {'host': 'fixture', 'remote_root': '/scratch/test'}}}
    sync._config = cfg
    assert sync._refresh_availability()
    ContributionRegistry(paths).set_enabled('scheduler', 'batch', False)
    host.reconcile()
    sync._refresh_availability()
    assert not host.scope.active and not sync.button.isVisible()
    ContributionRegistry(paths).set_enabled('scheduler', 'batch', True)
    host.reconcile()
    assert host.scope.active
    host.close()
    host.reconcile()  # queued notifications cannot remount a closed host
    assert not host.scope.active and not host.timer.isActive()
    sync.close()
    host.deleteLater(); sync.deleteLater()
    app.processEvents()
