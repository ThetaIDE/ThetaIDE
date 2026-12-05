"""Workflows: experiments and plots as nodes, with artifacts passed along their connections.

``document`` parses the workflow file, ``ports`` derives what each node produces and accepts,
``artifacts`` reads what a finished launch recorded, and ``executor`` checks, runs and records a
workflow run. See docs/reference/WORKFLOWS.md.
"""
