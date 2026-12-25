"""The desktop's telemetry store and the reader's process, together."""
import json
import os
import signal
import time

import pytest

pytest.importorskip("PyQt6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PyQt6.QtWidgets import QApplication

from frontend.telemetry_reader import Monitored, Source
from frontend.telemetry_store import TelemetryStore
from src.app.workspace import WorkspacePaths

app = QApplication.instance() or QApplication([])


def metric(step, value):
    return json.dumps({"type": "metrics", "step": step, "data": {"loss": value}}) + "\n"


def wait_for(condition):
    deadline = time.monotonic() + 60  # it starts a process, on a machine that may be busy
    while not condition() and time.monotonic() < deadline:
        app.processEvents()
        time.sleep(.01)
    assert condition()


@pytest.fixture
def stream(tmp_path):
    folder = tmp_path / "a" / "version_0"
    folder.mkdir(parents=True)
    path = folder / "events.jsonl"
    path.write_text(metric(0, 1))
    return path


@pytest.fixture
def store():
    store = TelemetryStore(WorkspacePaths.for_process())
    yield store
    store.shutdown()


def test_no_process_is_started_until_there_is_something_to_read(store):
    store.watch([], None)
    for _ in range(5):
        app.processEvents()
    assert store._process is None


def test_views_get_what_is_written_and_a_killed_reader_starts_again(store, stream, tmp_path):
    changed, reasons = [], []
    store.changed.connect(changed.append)
    store.failed.connect(reasons.append)
    store.follow("job", {"a": Source(str(tmp_path / "a"))})
    run = store.runs("job")["a"]
    assert changed == ["job"] and not run.has_data
    run.show("a view", {("loss", "step")})
    wait_for(lambda: run.points("loss") == [(0, 1)])
    with stream.open("a") as output:
        output.write(metric(1, 2))
    wait_for(lambda: run.points("loss") == [(0, 1), (1, 2)])

    os.kill(store._process.processId(), signal.SIGKILL)
    wait_for(lambda: reasons)
    assert run.points("loss") == [(0, 1), (1, 2)]  # what was known stays on screen meanwhile
    with stream.open("a") as output:
        output.write(metric(2, 3))
    wait_for(lambda: run.points("loss") == [(0, 1), (1, 2), (2, 3)])
    assert store.runs("job")["a"] is run  # the views keep the run they hold

    run.show("a view", ())
    store._tell()
    points = run.points("loss")
    assert points  # a curve switched off stays, so switching it on again draws it at once
    run.apply({"reset": False, "state": {}, "metrics": [], "system": [], "artifacts": [], "events": [],
               "curves": {("loss", "step"): list(points)}})
    assert run.points("loss") is points  # and what did not change is not drawn anew


def test_a_reader_that_keeps_failing_is_restarted_ever_later(store, monkeypatch):
    from frontend import telemetry_store

    waits = []
    monkeypatch.setattr(telemetry_store.QTimer, "singleShot", lambda wait, call: waits.append(wait))

    class Ended:
        readAllStandardError = staticmethod(lambda: b"why")
        deleteLater = staticmethod(lambda: None)

    def fail(after=0.0):
        store._process = process = Ended()
        store._started_at = time.monotonic() - after
        store._ended(process)

    for _ in range(5):
        fail()
    assert waits == [500, 2000, 10000, 60000, 60000]
    fail(after=telemetry_store.STEADY_SECONDS + 1)
    assert waits[-1] == 500


def test_the_seeds_of_a_method_are_averaged_from_what_they_logged(store, tmp_path):
    view, sources = object(), {}
    for seed in range(2):
        folder = tmp_path / f"seed{seed}" / "version_0"
        folder.mkdir(parents=True)
        (folder / "events.jsonl").write_text(metric(0, seed) + metric(1, seed + 2))
        sources[f"a · seed {seed}"] = Source(str(folder.parent))
    store.follow("job", sources)
    store.watch([Monitored("run", str(tmp_path), {"job_id": "job"}, {}, owned=True)], "run")
    wait_for(lambda: all(run.metrics for run in store.runs("job").values()))
    average = store.averages("run", {"a · average": store.runs("job")})["a · average"]
    average.show(view, {("loss", "step")})
    wait_for(lambda: average.points("loss", "step"))
    assert [(x, mean, seeds) for x, mean, _, seeds in average.points("loss", "step")] == [(0, .5, 2), (1, 2.5, 2)]
    assert store.averages("run", {"a · average": store.runs("job")})["a · average"] is average
    with open(folder / "events.jsonl", "a") as stream:
        stream.write(metric(2, 7))
    wait_for(lambda: len(average.points("loss", "step")) == 3)


def test_the_store_says_when_everything_asked_for_has_arrived(store, stream, tmp_path):
    assert not store.loading
    store.follow("job", {"a": Source(str(tmp_path / "a"))})
    assert store.loading
    wait_for(lambda: not store.loading)
    run = store.runs("job")["a"]
    metric = next(iter(run.metrics))
    run.show("view", {(metric, "step"), ("never logged", "step")})
    assert store.loading and run.points(metric) is None
    wait_for(lambda: not store.loading)
    assert run.points(metric)


def test_events_are_heard_once_though_the_reader_starts_over_and_again_on_request(store, stream, tmp_path):
    def event(message, when):
        return json.dumps({"type": "event", "t": when, "kind": "note", "level": "info", "message": message}) + "\n"

    heard = []
    store.reported.connect(lambda owner, label, events: heard.extend(each["message"] for each in events))
    with open(stream, "a") as file:
        file.write(event("before this window opened", 1.0))
    store.follow("job", {"a": Source(str(tmp_path / "a"))})
    wait_for(lambda: heard)
    first = store._process
    os.kill(first.processId(), signal.SIGKILL)
    wait_for(lambda: store._process not in (None, first))
    with open(stream, "a") as file:
        file.write(event("new", time.time() + 60))
    wait_for(lambda: len(heard) > 1)
    assert heard == ["before this window opened", "new"]
    store.report_again(["job", "unknown"])
    assert heard[2:] == heard[:2]
