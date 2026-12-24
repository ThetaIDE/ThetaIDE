"""Runs on a cluster are brought up to date by themselves, without getting in anyone's way."""
import time
from types import SimpleNamespace

import pytest

pytest.importorskip("PyQt6")
from PyQt6.QtWidgets import QApplication

from frontend import cluster_updates
from frontend.cluster_updates import ClusterUpdates, pulls
from frontend.site_sync import SiteSyncRecords
from src.app.sites import transfer
from src.app.sites.storage import transfer_lock, write_json

app = QApplication.instance() or QApplication([])


def remote_run(name, state="running", site="cluster", **remote):
    return {"id": name, "status": state, "backend": {"group": "g", "experiment_id": name},
            "remote": {"site": site, "execution_id": f"execution-{name}", "state": state, **remote}}


@pytest.fixture
def cluster(tmp_path, monkeypatch):
    """Updates of `cluster.runs`, at the time `cluster.now`, that pull from nowhere."""
    cluster = SimpleNamespace(runs=[], now=1000.0, calls=[], error=None, enabled=True, announced=[], updated=[], said=[])

    def sync(root, site, mode, *, cancel_event, **options):
        cluster.calls.append((site, mode, options))
        write_json(cluster.records.path, {site: {"calls": len(cluster.calls)}})
        if cluster.error is not None:
            raise cluster.error

    monkeypatch.setattr(transfer, "sync", sync)
    monkeypatch.setattr(cluster_updates.time, "monotonic", lambda: cluster.now)
    paths = SimpleNamespace(root=tmp_path)
    cluster.records = SiteSyncRecords(paths)
    cluster.records.recorded.connect(lambda: cluster.announced.append(1))
    updates = cluster.updates = ClusterUpdates(paths, lambda: cluster.runs, cluster.records, lambda: cluster.enabled)
    updates.updated.connect(cluster.updated.append)
    updates.status_changed.connect(lambda text, detail: cluster.said.append((text, detail)))

    def check(after=0.0):
        """The names pulled at the check `after` seconds from the last."""
        cluster.now, before = cluster.now + after, len(cluster.calls)
        updates.check()
        deadline = time.time() + 20
        while updates._cancel is not None and time.time() < deadline:
            app.processEvents()
            time.sleep(.002)
        assert updates._cancel is None
        return [next(iter(options.values())) for _, _, options in cluster.calls[before:]]

    cluster.check = check
    yield cluster
    updates.shutdown()


def test_only_runs_still_going_on_a_cluster_are_pulled_and_a_launch_once():
    launch = {"members": ["a", "b"], "launch": {"id": "L"}}
    found = pulls([remote_run("done", "completed"), {"id": "local", "status": "running"}, remote_run("a", **launch),
                   remote_run("b", **launch), remote_run("c", status_error="scheduler did not answer")])
    assert [(pull.scope, pull.runs) for pull in found] == [
        ({"launch": "L"}, {("g", "a"), ("g", "b")}), ({"execution_id": "execution-c"}, {("g", "c")})]


def test_the_run_on_screen_is_pulled_more_often_and_never_two_at_once(cluster):
    cluster.runs = [remote_run("shown"), remote_run("other")]
    assert cluster.check() == ["execution-shown"]
    assert cluster.check(1) == []  # a pause between any two
    assert cluster.check(15) == ["execution-other"]
    assert cluster.check(20) == []
    assert cluster.check(30) == ["execution-shown"]
    assert cluster.updated == [{("g", "shown")}, {("g", "other")}, {("g", "shown")}]


def test_metrics_alone_are_pulled_and_nothing_is_removed_from_the_cluster(cluster):
    cluster.runs = [remote_run("a")]
    cluster.check()
    assert cluster.calls == [("cluster", "metrics", {"execution_id": "execution-a", "cleanup": False})]


def test_an_automatic_pull_does_not_list_every_run_again_but_another_sync_does(cluster):
    cluster.runs = [remote_run("a")]
    cluster.check()
    cluster.records.check()
    assert not cluster.announced
    write_json(cluster.records.path, {"cluster": {"by": "someone else"}})
    cluster.records.check()
    assert cluster.announced == [1]


def test_a_site_that_fails_is_left_alone_ever_longer_and_the_others_go_on(cluster):
    cluster.runs = [remote_run("a"), remote_run("b", site="second")]
    cluster.error = RuntimeError("no route")
    assert cluster.check() == ["execution-a"]
    assert "No updates from cluster" in cluster.said[0][0] and cluster.said[0][1] == "no route"
    cluster.error = None
    assert cluster.check(16) == ["execution-b"]
    del cluster.runs[1]
    assert cluster.check(60) == []
    cluster.error = RuntimeError("no route")
    assert cluster.check(60) == ["execution-a"]
    cluster.error = None
    assert cluster.check(200) == [] and cluster.check(60) == ["execution-a"]
    assert cluster.said[-1][0].startswith("Updated ")


def test_a_launch_or_sync_under_way_is_not_waited_for(tmp_path, monkeypatch, cluster):
    monkeypatch.undo()
    monkeypatch.setattr(cluster_updates.time, "monotonic", lambda: cluster.now)
    monkeypatch.setattr(transfer, "connection", lambda *_: {"host": "cluster", "remote_root": "/project"})
    monkeypatch.setattr("src.app.sites.detached.reconcile", lambda *_: None)
    monkeypatch.setattr(transfer, "remote", lambda *_, **__: pytest.fail("asked the site"))
    cluster.runs = [remote_run("a")]
    with transfer_lock(tmp_path):
        cluster.check()
    assert not cluster.said and not cluster.updated and not cluster.updates._failures
    assert cluster.updates._due(cluster.now) is not None  # its turn comes again


def test_nothing_is_pulled_while_switched_off(cluster):
    cluster.runs, cluster.enabled = [remote_run("a")], False
    assert cluster.check() == []
    cluster.enabled = True
    assert cluster.check() == ["execution-a"]


def test_a_sync_without_cleanup_keeps_what_the_site_has(tmp_path, monkeypatch):
    from src.app.sites.storage import workspace_id

    asked = []
    monkeypatch.setattr(transfer, "connection", lambda *_: {"host": "cluster", "remote_root": "/project"})
    monkeypatch.setattr("src.app.sites.detached.reconcile", lambda *_: None)
    monkeypatch.setattr(transfer, "remote", lambda *_, **__: {
        "project_id": workspace_id(tmp_path), "files": [], "executions": [{"execution_id": "x", "state": "completed"}]})
    monkeypatch.setattr(transfer, "_auto_clean", lambda root, site, config, executions: asked.append(
        [record["execution_id"] for record in executions]) or {"cleaned": [], "clean_refused": []})
    transfer.sync(tmp_path, "cluster", "metrics", execution_id="x", cleanup=False)
    transfer.sync(tmp_path, "cluster", "metrics", execution_id="x")
    assert asked == [[], ["x"]]
