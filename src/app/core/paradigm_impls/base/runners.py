"""The base paradigms' runners.

They hold no training code, so validating an experiment loads them without Torch or Lightning. The data
modules and evaluation protocols, which need both, are in the module named after each paradigm.
"""

from __future__ import annotations

from src.app.core.interfaces import BaseParadigmRunner
from src.app.core.paradigm_loader import register_component


class BackendRunner(BaseParadigmRunner):
    """Executes one resolved method through its declared backend."""

    def run(self, cfg, context):
        from src.app.core.execution import execute_backend
        return execute_backend(cfg, context)


@register_component("OnlineRLRunner")
class OnlineRLRunner(BackendRunner):
    """Runs the online RL training loop for simulator-based agents."""


@register_component("OfflineRLRunner")
class OfflineRLRunner(BackendRunner):
    """Runs the offline RL training loop for each (dataset, agent) pair."""


@register_component("SupervisedRunner")
class SupervisedRunner(BackendRunner):
    """Runs the Lightning training loop for supervised learning."""


@register_component("UnsupervisedRunner")
class UnsupervisedRunner(SupervisedRunner):
    """Runs the supervised loop for representation learning.

    The difference lives in the model's own loss, which reconstructs its input instead of predicting a label.
    """
