"""What a MonitorPanel needs around it, for tests: runs built from what they logged, and a window to read them from."""
from types import SimpleNamespace

from frontend.live_run import LiveRun


def log(live, *rows):
    """Log `rows` ({"step": 1, "loss": 0.5}) to a run."""
    live.add([{"type": "metrics", "step": row.get("step"),
               "data": {key: value for key, value in row.items() if key != "step"}} for row in rows])
    return live


def logged(*rows, **fields):
    """A run that logged `rows`."""
    return log(LiveRun(**fields), *rows)


def monitor_host(selected, lives=None, studies=(), pending=False, **more):
    """The window's side of a MonitorPanel. Change `host.lives` or `host.studies` and refresh the panel."""
    host = SimpleNamespace(selected=selected, runs=[selected] if selected else [], lives=lives or {},
                           studies=list(studies), pending=pending, run_folder=lambda run: None)
    host.monitored = lambda run: (list(host.studies), dict(host.lives), host.pending)
    host.job_lives = lambda job_id: host.lives
    vars(host).update(more)
    return host


def charted(panel):
    """The processes whose curves the panel draws, by label."""
    return set(panel.charts_view._visible())
