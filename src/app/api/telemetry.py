"""Run telemetry: training engines outside Lightning open runs; packages provide destinations.

    ``init``                   open a run: ``run = init(group, experiment_id, agent, config=cfg)``.
    ``Run``                    the run handle; ``run.log(metrics, step=...)`` and ``run.finish()``.
    ``settings_from_config``   the host's sinks and the system-metric interval.
    ``selection_from_config``  the user's metric selection (``keeps_section``, ``keeps``).
    ``Sink``                   what a ``telemetry_sink`` capability returns: ``start``, ``write``, ``finish``.
    ``SinkContext``            the run a sink is created for, passed to ``create_sink(settings, context)``.
"""
from ._exports import lazy_exports

_EXPORTS = {
    "init": "src.app.telemetry.run:init",
    "Run": "src.app.telemetry.run:Run",
    "settings_from_config": "src.app.telemetry.run:settings_from_config",
    "selection_from_config": "src.app.telemetry.selection:selection_from_config",
    "Sink": "src.app.telemetry.sinks:Sink",
    "SinkContext": "src.app.telemetry.sinks:SinkContext",
}
__all__ = sorted(_EXPORTS)
__getattr__, __dir__ = lazy_exports(__name__, _EXPORTS)
