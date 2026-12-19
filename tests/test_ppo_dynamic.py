import pytest
from omegaconf import OmegaConf

from src.app.api.dynamic import Boundary, MutableParameter, Replay


def test_replay_validates_parameters_and_alignment():
    parameters = {"agent.learning_rate": MutableParameter(0, exclusive_minimum=True)}
    change = {"step": 8, "parameters": {"agent.learning_rate": 0.01}}
    replay = Replay(OmegaConf.create([change]), parameters, rollout=8, start=0, stop=16)
    assert replay.update(Boundary(0, {}, {})) == {}
    assert replay.update(Boundary(8, {}, {})) == change["parameters"]
    for invalid in [
        {"step": 9, "parameters": change["parameters"]},
        {"step": 8, "parameters": {"agent.learning_rate": 0}},
        {"step": 8, "parameters": {"agent.gamma": 0.9}},
    ]:
        with pytest.raises(ValueError):
            Replay([invalid], parameters, rollout=8, start=0, stop=16)
