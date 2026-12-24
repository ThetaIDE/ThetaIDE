"""Everything running, one row for each run: how far it is, how long it has left, how it scores, what is wrong.

`summarize` works a row out from what the run's processes reported; `RunsOverview` lists the rows. A click opens
the run in the monitor.
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from PyQt6.QtCore import QRectF, Qt, pyqtSignal
from PyQt6.QtGui import QColor
from PyQt6.QtWidgets import QHeaderView, QStyledItemDelegate, QTreeWidget, QTreeWidgetItem

from ..live_run import RunState, format_duration
from ..results.inspector import format_value
from ..results.metrics_catalog import describe
from ..run_health import judged_metric, share_done, training_length
from ..theme import theme_color
from .selection import by_method

FINISHED_TRIALS = ("complete", "fail", "pruned")
FRACTION = Qt.ItemDataRole.UserRole + 1


@dataclass(frozen=True)
class RunSummary:
    state: str  # what its processes are doing
    fraction: float | None = None  # of all it was asked to train
    left: str = "—"
    score: str = "—"  # its best method's latest, on the metric the run is judged by
    scores: str = ""  # that of every method
    problem: str = ""


def time_left(run: RunState) -> float | None:
    rate, length = run.rate(), training_length(run)
    return (length - (run.progress() or 0)) / rate if rate and length else None


def _progress(processes, waiting, studies):
    """(how much of everything asked for is done, how many trials are still to come)."""
    asked = [(study.get("requested_trials"), study.get("trials", [])[study.get("initial_trials") or 0:])
             for _, study in studies if study.get("stop_reason", "running") == "running"]
    if asked:
        if not all(isinstance(requested, int) and requested > 0 for requested, _ in asked):
            return None, 0
        finished = sum(trial.get("state") in FINISHED_TRIALS for _, trials in asked for trial in trials)
        total = sum(requested for requested, _ in asked)
        return min(1.0, finished / total), max(0, sum(requested - len(trials) for requested, trials in asked))
    shares = [share_done(run) for run in processes]
    if not shares or None in shares:
        return None, waiting
    return sum(shares) / (len(shares) + waiting), waiting  # those that have not started are at nothing


def _scores(processes: Mapping[str, RunState]) -> tuple[str, str]:
    metric = judged_metric(processes)
    if metric is None:
        return "—", ""
    found = {}
    for method, seeds in by_method(processes).items():
        values = [value for run in seeds.values() if (value := run.latest(metric)) is not None]
        if values:
            found[method] = sum(values) / len(values)
    if not found:
        return "—", ""
    ranked = sorted(found, key=found.get, reverse=describe(metric).higher_is_better is not False)
    best = format_value(metric, found[ranked[0]])
    return (f"{ranked[0].rsplit('/', 1)[-1]}  {best}" if len(ranked) > 1 else best,
            f"Latest {describe(metric).label.lower()}, averaged over seeds\n" + "\n".join(
                f"{method}: {format_value(metric, found[method])}" for method in ranked))


def summarize(processes: Mapping[str, RunState], waiting: int = 0, studies=(), status: str = "running",
              synced: bool = False) -> RunSummary:
    """A run's row, from its processes (those that are done too), how many have not started, and its studies.

    A `synced` run is known only as it was at its last sync, so that it says nothing new means nothing."""
    from .live_view import latest_problem

    processes = {name: run for name, run in processes.items() if run.has_data}
    if not processes:
        return RunSummary(status.capitalize())
    training = {name: run for name, run in processes.items() if not run.is_finished()}
    done = len(processes) - len(training)
    fraction, to_come = _progress(processes.values(), waiting, studies)
    counts = ((len(training), "training"), (done, "done"), (to_come, "waiting"))
    lefts = [time_left(run) for run in training.values()]
    left = "—"
    if lefts and None not in lefts:
        # What has not started yet takes longer than anyone can tell from here.
        left = ("over " if to_come else "") + format_duration(max(lefts))
    quiet = [] if synced else sorted(name for name, run in training.items() if run.stalled())
    problem = latest_problem(training)
    if problem is not None:
        text = f"{problem[0]}: {problem[1].get('message', '')}"
    elif quiet:
        text = f"{quiet[0]}{f' and {len(quiet) - 1} more' if quiet[1:] else ''}: no new data"
    else:
        text = ""
    return RunSummary("  ·  ".join(f"{count} {word}" for count, word in counts if count), fraction, left,
                      *_scores(processes), text)


class _ProgressBar(QStyledItemDelegate):
    """The share done, as a bar with its number."""

    def paint(self, painter, option, index):
        super().paint(painter, option, index)
        fraction = index.data(FRACTION)
        if fraction is None:
            return
        room = QRectF(option.rect).adjusted(56, option.rect.height() / 2 - 3, -16, -(option.rect.height() / 2 - 3))
        painter.save()
        painter.setRenderHint(painter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(theme_color("raised")))
        painter.drawRoundedRect(room, 3, 3)
        painter.setBrush(QColor(theme_color("accent")))
        painter.drawRoundedRect(QRectF(room.left(), room.top(), room.width() * fraction, room.height()), 3, 3)
        painter.restore()


class RunsOverview(QTreeWidget):
    COLUMNS = ("Run", "Where", "Processes", "Progress", "Time left", "Latest score", "Problem")
    opened = pyqtSignal(str)  # the id of the run to open

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setColumnCount(len(self.COLUMNS))
        self.setHeaderLabels(self.COLUMNS)
        self.setRootIsDecorated(False)
        self.setUniformRowHeights(True)
        self.setItemDelegateForColumn(3, _ProgressBar(self))
        header = self.header()
        header.setStretchLastSection(True)
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        for column, width in enumerate((330, 110, 210, 170, 100, 170)):
            header.resizeSection(column, width)
        self._rows: dict[str, QTreeWidgetItem] = {}
        self.itemClicked.connect(self._open)
        self.itemActivated.connect(self._open)

    def show_runs(self, runs: list[tuple[str, str, str, RunSummary]]):
        """(id, name, where it runs, its summary) of every run, in order. Rows are kept, and so is the selection."""
        if [run_id for run_id, *_ in runs] != list(self._rows):
            self.clear()
            self._rows = {run_id: QTreeWidgetItem(self) for run_id, *_ in runs}
        for run_id, name, where, row in runs:
            item = self._rows[run_id]
            item.setData(0, Qt.ItemDataRole.UserRole, run_id)
            share = "—" if row.fraction is None else f"{row.fraction:.0%}"
            for column, text in enumerate((name, where, row.state, share, row.left, row.score, row.problem)):
                if item.text(column) != text:
                    item.setText(column, text)
                    item.setToolTip(column, text)
            item.setToolTip(5, row.scores)
            item.setData(3, FRACTION, row.fraction)

    def _open(self, item, _column=0):
        self.opened.emit(item.data(0, Qt.ItemDataRole.UserRole))
