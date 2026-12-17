import contextlib
import json

import pytest

from src.app.core.environment_evaluation import EnvironmentEvaluator, evaluation_seed_base

pytest.importorskip("gymnasium")


class Run:
    def __init__(self, directory):
        self.version_dir, self.logged = directory, []

    def log(self, metrics, step=None, transitions=None):
        self.logged.append((metrics, step, transitions))

    @contextlib.contextmanager
    def phase(self, *args, **kwargs):
        yield


def cfg(**extra):
    return {"env": {"env_id": "CartPole-v1"}, "eval_episodes": 2, **extra}


def test_seed_base_follows_the_online_adapters():
    assert evaluation_seed_base({}) == 10000000
    assert evaluation_seed_base({"variability": {"evaluation_seed": 7}}) == 7
    assert evaluation_seed_base({"variability_evaluation_seed": 9, "variability": {"evaluation_seed": 7}}) == 9


def test_evaluates_logs_and_records_events_per_index(tmp_path):
    run = Run(tmp_path)
    evaluator = EnvironmentEvaluator(cfg(variability={"evaluation_seed": 5}), run, method="CQL", run_id="g/e/CQL")
    reward = evaluator.evaluate(lambda obs: 0, step=0, transitions=0)
    evaluator.evaluate(lambda obs: 0, step=10, transitions=1000)
    again = EnvironmentEvaluator(cfg(variability={"evaluation_seed": 5}), Run(tmp_path / "x"), method="CQL", run_id="r")
    (tmp_path / "x").mkdir()
    assert again.evaluate(lambda obs: 0, step=0, transitions=0) == reward  # same seed, same episodes
    evaluator.close()
    assert [(step, transitions) for _, step, transitions in run.logged] == [(0, 0), (10, 1000)]
    assert set(run.logged[0][0]) == {"eval/reward", "eval/reward_std"}
    events = [json.loads(line) for line in (tmp_path / "evaluation_events.jsonl").read_text().splitlines()]
    assert [(e["event_index"], e["evaluation_seed"], e["training_step"]) for e in events] == [(0, 5, 0), (1, 6, 1000)]
    assert events[0]["episode_count"] == 2 and events[0]["deterministic_actions"] is True


@pytest.mark.parametrize("config,message", [({"eval_episodes": 2}, "env.env_id"),
                                            (cfg(eval_episodes=0), "positive integer eval_episodes")])
def test_the_experiment_must_define_the_evaluation(config, message, tmp_path):
    with pytest.raises(ValueError, match=message):
        EnvironmentEvaluator(config, Run(tmp_path), method="m", run_id="r")
