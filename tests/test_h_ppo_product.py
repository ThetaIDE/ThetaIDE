import json
from pathlib import Path
from types import SimpleNamespace

import pytest
import torch

from src.usr.models.h_ppo_product.product import HppoProduct, product_distribution


@pytest.fixture
def product_case():
    path = Path(__file__).parent / "fixtures/h_ppo_product/cases.json"
    return json.loads(path.read_text())


@pytest.mark.parametrize("guided", [True, False])
def test_distribution_and_gradient_match_hand_calculation(product_case, guided):
    neural = torch.tensor(product_case["probabilities"], dtype=torch.float64)
    logits = neural.log().requires_grad_()
    mask = torch.tensor(product_case["entailed"]) & guided
    expected = torch.tensor(
        product_case["guided_probabilities"] if guided else product_case["probabilities"],
        dtype=torch.float64,
    )
    distribution = product_distribution(logits, mask, product_case["strength"])
    chosen = torch.tensor(2)
    log_prob = distribution.log_prob(chosen)
    log_prob.backward()

    torch.testing.assert_close(distribution.probs, expected, rtol=0, atol=1e-15)
    torch.testing.assert_close(log_prob, expected[2].log(), rtol=0, atol=1e-15)
    torch.testing.assert_close(distribution.entropy(), -(expected * expected.log()).sum(), rtol=0, atol=1e-15)
    torch.testing.assert_close(logits.grad, torch.eye(5, dtype=torch.float64)[2] - expected, rtol=0, atol=1e-15)


def test_zero_strength_defers_even_with_entailed_actions(product_case):
    neural = torch.tensor(product_case["probabilities"], dtype=torch.float64)
    mask = torch.tensor(product_case["entailed"])
    torch.testing.assert_close(product_distribution(neural.log(), mask, 0).probs, neural)


def test_symbolic_features_are_isolated_and_rollout_strength_is_replayed():
    obs = torch.zeros((2, 152))
    obs[0, -2] = 1
    env = SimpleNamespace(observation_space=SimpleNamespace(shape=(152,)),
                          get_action_meanings=lambda: ["left", "right", "forward", "pickup", "toggle"])
    model = HppoProduct(env, 1.0, 0.4, 0.0, 200, 0.5)
    model.on_rollout_start(100, 200)
    sampled = model.get_action_and_value(obs, phase="rollout")
    context = sampled.aux["rollout_context"]
    torch.testing.assert_close(context, torch.full((2, 1), 0.4))
    neural = model.get_action_probs(obs)
    torch.testing.assert_close(neural[0], neural[1], rtol=0, atol=0)
    torch.testing.assert_close(sampled.value[0], sampled.value[1], rtol=0, atol=0)
    assert sampled.entropy[0] < sampled.entropy[1]
    model.on_env_step([False] * 2, [])
    model.on_rollout_start(500, 600)
    final = model.get_action_and_value(obs, phase="rollout")
    torch.testing.assert_close(final.aux["rollout_context"], torch.zeros_like(context))
    replayed = model.get_action_and_value(obs, sampled.action, phase="update", context=context)
    torch.testing.assert_close(replayed.logprob, sampled.logprob)
    torch.testing.assert_close(replayed.entropy, sampled.entropy)
    torch.testing.assert_close(replayed.value, sampled.value)


def test_episode_outcome_rates_reset_after_each_rollout():
    env = SimpleNamespace(observation_space=SimpleNamespace(shape=(152,)),
                          get_action_meanings=lambda: ["left", "right", "forward", "pickup", "toggle"])
    model = HppoProduct(env, 1.0, 0.4, 0.0, 200, 0.5)
    model.on_env_step([True, True, False], [
        {"hppo_outcome": {"wrong_key": True, "reached_goal": False}},
        {"hppo_outcome": {"wrong_key": False, "reached_goal": True}},
        {},
    ])
    assert model.training_metrics() == {"hppo_wrong_key_rate": 0.5, "hppo_reached_goal_rate": 0.5}
    assert model.training_metrics() == {}
