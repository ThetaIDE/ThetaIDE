"""Shared exception types.

``ConfigurationError``  an actionable recipe/configuration problem reported before
                        work starts. It is a ``ValueError``.
``LaunchError``         the experiment cannot be launched; ``conflict`` marks a clash
                        with existing results or queued jobs.
"""
from ._exports import lazy_exports

_EXPORTS = {
    "ConfigurationError": "src.app.pipeline.exceptions:ConfigurationError",
    "LaunchError": "src.app.services.config_service:LaunchError",
}
__all__ = sorted(_EXPORTS)
__getattr__, __dir__ = lazy_exports(__name__, _EXPORTS)
