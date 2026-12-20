"""Manual sync UI must stay offline until explicitly invoked."""
import os
from types import SimpleNamespace

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PyQt6.QtWidgets import QApplication

from frontend.site_sync import SiteSyncControl
from src.app.sites import transfer
from src.app.workspace import WorkspacePaths

app = QApplication.instance() or QApplication([])


def test_sync_is_explicit_and_reports_completion(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(WorkspacePaths, 'for_process', classmethod(lambda cls: cls(tmp_path)))
    transfer.configure(tmp_path, 'cluster', 'alias', '/cluster/project')
    monkeypatch.setattr(transfer, 'sync', lambda root, site, mode, **kwargs: calls.append((site, mode)) or {'last_sync': '2026-11-09T12:00:00Z'})
    widget = SiteSyncControl('metrics')
    widget.populate()
    assert calls == []
    completed = []
    widget.synced.connect(completed.append)
    widget.start('cluster', 'sync')
    assert not widget.button.isEnabled()
    widget.backend.wait()
    app.processEvents()
    assert calls == [('cluster', 'metrics')]
    assert completed == ['cluster']
    assert '12:00:00' in widget.status.text()
    assert widget.button.isEnabled()


def test_remote_stop_never_cancels_a_local_job():
    from frontend.app import Window
    host = SimpleNamespace(selected={'remote': {'site': 'cluster'}}, active={'simulated': False},
                           jobs=SimpleNamespace(cancel=lambda *args: (_ for _ in ()).throw(AssertionError('cancel called'))))
    Window.stop_run(host)


def test_a_remote_site_without_batch_submission_is_refused_not_queued_locally(monkeypatch):
    from unittest.mock import Mock

    from frontend.app import Window
    launch = Mock()
    monkeypatch.setattr('frontend.site_launch.launch', launch)
    status = SimpleNamespace(showMessage=Mock())
    host = SimpleNamespace(composed_config={'site': {'scheduler': 'batch'}}, statusBar=lambda: status,
                           check_missing_components=Mock(side_effect=AssertionError('took the local path')))
    Window.add_to_queue(host, start=True)
    launch.assert_not_called()
    status.showMessage.assert_called_once_with('This site requires an interactive launch from Run.', 5000)


def test_a_batch_site_queues_through_the_site_launcher(monkeypatch):
    from unittest.mock import Mock

    from frontend.app import Window
    launch = Mock(return_value='launched')
    monkeypatch.setattr('frontend.site_launch.launch', launch)
    site = {'scheduler': 'batch', 'auto_submit': True, 'submission_shell': ['sbatch']}
    host = SimpleNamespace(composed_config={'site': site},
                           check_missing_components=Mock(side_effect=AssertionError('took the local path')))
    assert Window.add_to_queue(host) is None
    launch.assert_called_once_with(host, queue_only=True, overrides=(), done=None)
