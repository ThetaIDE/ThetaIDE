"""Evaluator providers and environment evaluation.

    ``register_evaluator``    decorator registering an evaluator class under one or more names.
    ``EnvironmentEvaluator``  episodic evaluation in the experiment's environment for a policy
                              ``act(obs) -> action``; logs ``eval/reward`` and evaluation events.
"""
from ._exports import lazy_exports

_EXPORTS = {"register_evaluator": "src.app.core.eval_registry:register_evaluator",
            "EnvironmentEvaluator": "src.app.core.environment_evaluation:EnvironmentEvaluator"}
__all__ = sorted(_EXPORTS)
__getattr__, __dir__ = lazy_exports(__name__, _EXPORTS)
