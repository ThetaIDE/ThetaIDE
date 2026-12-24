"""The telemetry reader follows append-only streams, notices replaced ones, and sends the desktop only what changed."""
import json

import pytest

from frontend.live_run import CURVE_POINTS, LiveRun, MirroredRun
from frontend.telemetry_reader import Follower, Frames, Monitored, Reader, Source, Wanted, frame
from src.app.workspace import WorkspacePaths

LOSS = frozenset({("loss", "step")})


def metric(step, value, **more):
    return json.dumps({"v": 1, "type": "metrics", "step": step, "data": {"loss": value, **more}}) + "\n"


def version_dir(root, name="version_0"):
    folder = root / "a" / name
    folder.mkdir(parents=True)
    return folder


class Desktop:
    """The desktop's end: a mirror of each run, fed by the messages a Reader sends."""

    def __init__(self, root):
        self.messages, self.runs, self.studies = [], {}, None
        self.reader = Reader(WorkspacePaths(root), self.receive)

    def receive(self, message):
        [message] = Frames().feed(frame(message))  # as the pipe delivers it
        self.messages.append(message)
        for key, update in message.get("updates", ()):
            self.runs.setdefault(key, MirroredRun()).apply(update)
        if "studies" in message:
            self.studies = message["studies"], message["labels"]


@pytest.mark.parametrize("version", [None, "version_0"])
def test_only_appended_records_are_decoded_and_a_replaced_file_starts_over(tmp_path, monkeypatch, version):
    stream = version_dir(tmp_path) / "events.jsonl"
    stream.write_text("".join(metric(i, i) for i in range(1000)))
    decoded = []
    original = LiveRun.add
    monkeypatch.setattr(LiveRun, "add", lambda self, records, *args, **kwargs: (
        decoded.append(len(records)), original(self, records, *args, **kwargs))[1])
    follower = Follower(Source(str(tmp_path / "a"), version))
    follower.read()
    follower.read()
    assert decoded == [1000]
    with stream.open("a") as output:
        output.write(metric(1000, 7))
    follower.read()
    assert decoded == [1000, 1]
    assert len(follower.run.metrics["loss"].values) == 1001 and follower.run.latest("loss") == 7
    # A sync replaces the file whole. The new one can be longer than what was read, or shorter.
    replacement = tmp_path / "replacement"
    for count, value in ((1100, 9), (1, 3)):
        replacement.write_text("".join(metric(i, value) for i in range(count)))
        replacement.replace(stream)
        follower.read()
        assert len(follower.run.metrics["loss"].values) == count and follower.run.latest("loss") == value


def test_a_half_written_record_waits_and_a_new_version_takes_over(tmp_path):
    stream = version_dir(tmp_path) / "events.jsonl"
    record = metric(1, 2)
    stream.write_text(metric(0, 1) + record[:-1])
    follower = Follower(Source(str(tmp_path / "a")))
    follower.read()
    assert follower.run.points("loss") == [(0, 1)]
    with stream.open("a") as output:
        output.write("\n")
    follower.read()
    assert follower.run.points("loss") == [(0, 1), (1, 2)]
    (version_dir(tmp_path, "version_1") / "events.jsonl").write_text(metric(0, 5))
    follower.read()
    assert follower.run.points("loss") == [(0, 5)]


def test_a_rewritten_csv_is_read_again_and_a_stream_replaces_it(tmp_path):
    folder = version_dir(tmp_path)
    csv = folder / "metrics.csv"
    csv.write_text("step,loss\n0,1\n")
    follower = Follower(Source(str(tmp_path / "a")))
    follower.read()
    csv.write_text("step,loss\n0,1000\n1,2000\n")
    follower.read()
    assert follower.run.points("loss") == [(0, 1000), (1, 2000)]
    (folder / "events.jsonl").write_text(metric(2, 3))
    follower.read()
    assert follower.run.points("loss") == [(2, 3)]


def test_parallel_trials_of_one_method_are_kept_apart(tmp_path):
    values = {}
    for version, value in (("version_sweep_a_trial_0", 1), ("version_sweep_a_trial_1", 2)):
        (version_dir(tmp_path, version) / "metrics.csv").write_text(f"step,loss\n1,{value}\n")
        follower = Follower(Source(str(tmp_path / "a"), version))
        follower.read()
        values[version] = follower.run.latest("loss")
    assert list(values.values()) == [1, 2]


def test_the_desktop_gets_the_state_and_only_the_curves_it_shows(tmp_path):
    stream = version_dir(tmp_path) / "events.jsonl"
    stream.write_text("".join(metric(i, i % 7, accuracy=.5) for i in range(5000)))
    desktop, key = Desktop(tmp_path), ("job", "a")
    source = {key: Source(str(tmp_path / "a"), budget=10000)}
    desktop.reader.want(Wanted(source))
    desktop.reader.step()
    run = desktop.runs[key]
    assert list(run.metrics) == ["loss", "accuracy"] and run.progress() == 4999 and run.budget == 10000
    assert run.points("loss") is None  # not asked for yet
    desktop.reader.want(Wanted(source, {key: LOSS}))
    desktop.reader.step()
    assert run.points("loss") == desktop.reader.followers[key].run.points("loss")
    assert len(run.points("loss")) <= CURVE_POINTS + 3 and run.points("accuracy") is None

    told = len(desktop.messages)
    desktop.reader.step()
    assert len(desktop.messages) == told  # nothing new, nothing said
    with stream.open("a") as output:
        output.write(json.dumps({"type": "metrics", "step": 5000, "data": {"accuracy": .9}}) + "\n")
    desktop.reader.step()
    [(_, update)] = desktop.messages[-1]["updates"]
    assert update["curves"] == {} and update["metrics"] == []  # the curve on screen did not grow
    assert run.progress() == 5000

    # It may have grown while it was not shown, so showing it again sends it again.
    desktop.reader.want(Wanted(source))
    desktop.reader.want(Wanted(source, {key: LOSS}))
    desktop.reader.step()
    assert ("loss", "step") in desktop.messages[-1]["updates"][0][1]["curves"]


def test_a_replaced_file_clears_the_desktops_copy(tmp_path):
    stream = version_dir(tmp_path) / "events.jsonl"
    stream.write_text(metric(0, 1, old=1) + json.dumps({"type": "event", "level": "error", "message": "x"}) + "\n")
    desktop, key = Desktop(tmp_path), ("job", "a")
    desktop.reader.want(Wanted({key: Source(str(tmp_path / "a"))}, {key: LOSS}))
    desktop.reader.step()
    assert desktop.runs[key].problem and len(desktop.runs[key].events) == 1
    replacement = tmp_path / "replacement"
    replacement.write_text(metric(5, 2) + metric(6, 3) + metric(7, 4))
    replacement.replace(stream)
    desktop.reader.step()
    run = desktop.runs[key]
    assert list(run.metrics) == ["loss"] and run.points("loss") == [(5, 2), (6, 3), (7, 4)]
    assert run.problem is None and not run.events


def test_what_a_process_wrote_last_is_sent_before_it_is_let_go(tmp_path):
    stream = version_dir(tmp_path) / "events.jsonl"
    stream.write_text(metric(0, 1))
    desktop, key = Desktop(tmp_path), ("job", "a")
    desktop.reader.want(Wanted({key: Source(str(tmp_path / "a"))}))
    desktop.reader.step()
    with stream.open("a") as output:
        output.write(json.dumps({"type": "finish", "status": "failed"}) + "\n")
    desktop.reader.want(Wanted())
    assert desktop.runs[key].phase() == "failed"
    assert not desktop.reader.followers


def test_one_unreadable_run_does_not_stop_the_others(tmp_path, monkeypatch, capsys):
    version_dir(tmp_path)
    (tmp_path / "a/version_0/events.jsonl").write_text(metric(0, 1))
    good, bad = ("job", "good"), ("job", "bad")
    desktop = Desktop(tmp_path)
    desktop.reader.want(Wanted({bad: Source(str(tmp_path / "a")), good: Source(str(tmp_path / "a"))}))

    def fail():
        raise OSError("disk went away")

    monkeypatch.setattr(desktop.reader.followers[bad], "read", fail)
    desktop.reader.step()
    assert list(desktop.runs) == [good] and "disk went away" in capsys.readouterr().err


def test_a_run_from_elsewhere_is_found_and_a_newer_sync_keeps_what_was_read(tmp_path, monkeypatch):
    logs = tmp_path / "logs"
    folder = logs / "g/e/a/version_0"
    folder.mkdir(parents=True)
    (folder / "events.jsonl").write_text(metric(0, 1))

    def monitored(sync, owner="run"):
        return Wanted(monitored=(Monitored(owner, str(logs), {"group": "g", "experiment_id": "e", "agents": ["a"]},
                                           {"last_sync": sync}, False),), shown=owner)

    monkeypatch.setattr("src.app.pipeline.tuning_monitor.study_summaries", lambda *args, **kwargs: [])
    monkeypatch.setattr("src.app.pipeline.execution_data.synced_execution_sources", lambda *args: (False, [], 0))
    desktop = Desktop(tmp_path)
    desktop.reader.want(monitored("first"))
    desktop.reader.step()
    assert desktop.studies == ([], ["a"]) and list(desktop.runs[("run", "a")].metrics) == ["loss"]
    before = desktop.reader.followers[("run", "a")]
    desktop.reader.want(monitored("second"))
    desktop.reader.step()
    assert desktop.reader.followers[("run", "a")] is before
    desktop.reader.want(monitored("second", owner="other"))
    assert not desktop.reader.followers  # another run: found anew
    desktop.reader.want(Wanted())
    assert not desktop.reader.followers


def test_descriptions_are_looked_up_once_per_configuration_after_the_curves(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from src.app.telemetry import monitors

    asked = []

    def available(config, **kwargs):
        asked.append(dict(config))
        return [SimpleNamespace(name="loss", description=config["help"]), SimpleNamespace(name="x", description="")]

    monkeypatch.setattr(monitors, "available_monitors", available)
    stream = version_dir(tmp_path) / "events.jsonl"
    stream.write_text(json.dumps({"type": "start", "config": {"help": "first"}}) + "\n" + metric(0, 1))
    desktop, key = Desktop(tmp_path), ("job", "a")
    desktop.reader.want(Wanted({key: Source(str(tmp_path / "a"))}))
    desktop.reader.step()
    assert desktop.runs[key].metrics and desktop.runs[key].descriptions == []  # the data does not wait for them
    desktop.reader.step()
    desktop.reader.step()
    assert desktop.runs[key].descriptions == [("loss", "first")] and len(asked) == 1
    with stream.open("a") as output:
        output.write(json.dumps({"type": "config", "config": {"help": "second"}}) + "\n")
    desktop.reader.step()
    desktop.reader.step()
    assert desktop.runs[key].descriptions == [("loss", "second")] and len(asked) == 2


def test_messages_survive_being_cut_anywhere():
    messages = [{"a": 1}, list(range(500)), "x"]
    data = b"".join(map(frame, messages))
    for size in (1, 7, 8, 9, len(data)):
        frames = Frames()
        assert [message for i in range(0, len(data), size) for message in frames.feed(data[i:i + size])] == messages


def test_every_active_run_is_followed_and_the_one_on_screen_is_read_first(tmp_path, monkeypatch):
    from frontend import telemetry_reader

    logs = tmp_path / "logs"
    for name in ("one", "two"):
        folder = logs / "g" / name / "a" / "version_0"
        folder.mkdir(parents=True)
        (folder / "events.jsonl").write_text("".join(metric(i, i) for i in range(50)))
    monkeypatch.setattr("src.app.pipeline.tuning_monitor.study_summaries", lambda *args, **kwargs: [])
    runs = tuple(Monitored(name, str(logs), {"group": "g", "experiment_id": name, "agents": ["a"]}, {}, False)
                 for name in ("one", "two"))
    desktop = Desktop(tmp_path)
    desktop.reader.want(Wanted(monitored=runs, shown="two"))
    desktop.reader.step()
    desktop.reader.step()  # each step looks one run up
    assert set(desktop.runs) == {("one", "a"), ("two", "a")}
    followers = dict(desktop.reader.followers)
    desktop.reader.want(Wanted(monitored=runs, shown="one"))  # switching reads nothing again
    assert desktop.reader.followers == followers

    # While the run on screen has more to read, the others wait.
    monkeypatch.setattr(telemetry_reader, "READ_BYTES", 200)
    for name in ("one", "two"):
        with (logs / "g" / name / "a" / "version_0" / "events.jsonl").open("a") as output:
            output.write("".join(metric(i, i) for i in range(50, 100)))
    desktop.reader.step()
    while followers["one", "a"].behind:
        desktop.reader.step()
    assert followers["one", "a"].run.progress() == 99 and followers["two", "a"].run.progress() < 99


def test_a_turn_ends_on_time_and_the_next_goes_on_from_there(tmp_path):
    version_dir(tmp_path)
    (tmp_path / "a/version_0/events.jsonl").write_text(metric(0, 1))
    keys = [("job", str(i)) for i in range(3)]
    desktop = Desktop(tmp_path)
    desktop.reader.want(Wanted({key: Source(str(tmp_path / "a")) for key in keys}))
    desktop.reader.step(0)
    assert list(desktop.runs) == keys[:1] and desktop.reader.behind
    desktop.reader.step(0)
    desktop.reader.step(0)
    assert list(desktop.runs) == keys and not desktop.reader.behind


def test_a_finished_run_is_read_without_looking_for_its_studies(tmp_path, monkeypatch):
    logs = tmp_path / "logs"
    folder = logs / "g/e/a/version_0"
    folder.mkdir(parents=True)
    (folder / "events.jsonl").write_text(metric(0, 1))
    monkeypatch.setattr("src.app.pipeline.tuning_monitor.study_summaries", None)
    monkeypatch.setattr("src.app.pipeline.execution_data.synced_execution_sources", lambda *args: (False, [], 0))
    desktop = Desktop(tmp_path)
    desktop.reader.want(Wanted(monitored=(Monitored("run", str(logs), {
        "group": "g", "experiment_id": "e", "agents": ["a"]}, {}, False, finished=True),)))
    desktop.reader.step()
    assert desktop.runs[("run", "a")].is_finished() and list(desktop.runs[("run", "a")].metrics) == ["loss"]
