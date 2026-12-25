"""`theta runs list` and `theta runs scores`: short enough to read, and averaged over the right seeds."""
import json

import pytest

from src.app import cli
from src.app.workspace import workspace_layout


@pytest.fixture
def runs(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("THETA_WORKSPACE", str(tmp_path))
    logs = tmp_path / workspace_layout("results", "logs")

    def save(version, *values, metric="eval/reward", run="study/first"):
        folder = logs / run / version
        folder.mkdir(parents=True)
        (logs / run / "config.yaml").write_text("seed: 1\n")
        # Lightning leaves the cells of a row that does not report the metric empty.
        lines = [f"{step},{value}\n{step}," for step, value in enumerate(values, 1)]
        (folder / "metrics.csv").write_text(f"transitions,{metric}\n" + "\n".join(lines) + "\n")

    def run(*arguments):
        assert cli.runs(list(arguments)) == 0
        return capsys.readouterr().out
    run.save = save
    return run


def test_scores_average_each_methods_seeds(runs):
    runs.save("A/seed_1", 1, 5, 3)
    runs.save("A/seed_2", 2, 6)
    runs.save("B/seed_1", 7)
    a, b = json.loads(runs("scores", "study", "--json"))
    assert (a["method"], a["seeds"], a["last"], a["best"], a["step"]) == ("A", 2, 4.5, 5.5, 2)
    assert a["last_sd"] == pytest.approx(2.1213, abs=1e-4)
    assert (b["method"], b["seeds"], b["last"], b["last_sd"]) == ("B", 1, 7, None)
    assert [line.split() for line in runs("scores", "study/first").splitlines()] == [
        ["study/first"], ["method", "metric", "seeds", "last", "sd", "best", "sd", "step"],
        ["A", "eval/reward", "2", "4.5", "2.121", "5.5", "0.7071", "2"], ["B", "eval/reward", "1", "7", "-", "7", "-", "1"]]


def test_each_trial_is_scored_from_its_seeds_not_its_aggregate(runs):
    runs.save("A/trial_0", 100)
    runs.save("A/trial_0/seed_1", 1)
    runs.save("A/trial_0/seed_2", 3)
    runs.save("A/trial_1", 9)
    assert [(e["trial"], e["seeds"], e["last"]) for e in json.loads(runs("scores", "study", "--json"))] == [
        ("trial_0", 2, 2), ("trial_1", 1, 9)]


def test_a_diverged_seed_is_not_hidden(runs):
    runs.save("A/seed_1", 1, 2)
    runs.save("A/seed_2", 4, "nan")
    assert "nan" in runs("scores", "study")


def test_a_missing_metric_names_the_ones_logged(runs):
    runs.save("A/seed_1", 1, metric="rollout/return")
    assert "No eval/reward from A, which logged these: rollout/return, transitions" in runs("scores", "study")
    assert json.loads(runs("scores", "study", "--metric", "rollout/return", "--json"))[0]["last"] == 1


def test_scores_read_only_the_folder_asked_for(runs):
    runs.save("A/seed_1", 1)
    runs.save("A/seed_1", 2, run="study/second")
    runs.save("A/seed_1", 3, run="study/second/0101-0101")
    assert [line for line in runs("scores", "study/second").splitlines() if line.startswith("study")] == [
        "study/second", "study/second/0101-0101"]
    for folder in ("study/missing", "../logs", "/study"):
        with pytest.raises((FileNotFoundError, ValueError)):
            cli.runs(["scores", folder])


def test_list_prints_one_line_per_run_and_takes_a_folder(runs):
    runs.save("A/seed_1", 1)
    runs.save("B/seed_1", 1, run="study/deep/second")
    runs.save("C/seed_1", 1, run="other/third")
    assert [line.split()[-2:] for line in runs("list").splitlines()] == [
        ["other/third", "C"], ["study/deep/second", "B"], ["study/first", "A"]]
    assert [line.split()[-2:] for line in runs("list", "study/deep").splitlines()] == [["study/deep/second", "B"]]
    assert json.loads(runs("list", "study/deep", "--json"))[0]["agents"][0]["latest_reward"] == 1
