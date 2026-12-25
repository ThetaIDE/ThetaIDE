"""What a MonitorPanel needs around it, for tests: runs built from what they logged, and a window to read them from."""
from types import SimpleNamespace

from frontend.averages import average
from frontend.live_run import AverageRun, LiveRun


def log(live, *rows):
    """Log `rows` ({"step": 1, "loss": 0.5}) to a run."""
    live.add([{"type": "metrics", "step": row.get("step"),
               "data": {key: value for key, value in row.items() if key != "step"}} for row in rows])
    return live


def logged(*rows, **fields):
    """A run that logged `rows`."""
    return log(LiveRun(**fields), *rows)


class Averaged(AverageRun):
    """An average worked out here, not by the reader."""

    def __init__(self, seeds):
        super().__init__()
        self.follow(seeds)

    def points(self, metric, axis="step"):
        return average([run.metrics[metric].curve(axis) for run in self.members.values() if metric in run.metrics])


def monitor_host(selected, lives=None, studies=(), pending=False, **more):
    """The window's side of a MonitorPanel. Change `host.lives` or `host.studies` and refresh the panel.
    `host.finished` are the processes of the finished run it compares with."""
    host = SimpleNamespace(selected=selected, runs=[selected] if selected else [], lives=lives or {},
                           studies=list(studies), pending=pending, finished={}, run_folder=lambda run: None)
    host.monitored = lambda run: (list(host.studies), dict(host.lives), host.pending)
    host.run_processes = lambda run: (list(host.studies), dict(host.lives), 0)
    host.averages = lambda run, groups: {name: Averaged(seeds) for name, seeds in groups.items()}
    host.finished_processes = lambda run: host.finished
    host.job_lives = lambda job_id: host.lives
    vars(host).update(more)
    return host


def charted(panel):
    """The processes whose curves the panel draws, by label."""
    return set(panel.charts_view._visible())
