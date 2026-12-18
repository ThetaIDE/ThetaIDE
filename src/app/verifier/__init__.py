"""The verifier: the one definition of a valid experiment config.

``language.py`` lists the core's settings, ``components.py`` takes a component's from its
manifest and profile, and ``verify`` applies both with the cross-setting checks. Launches,
the desktop and tools all ask here; nothing else decides whether a config is valid.
"""
from .problems import Problem, Report
from .verify import verify

__all__ = ["Problem", "Report", "verify"]
