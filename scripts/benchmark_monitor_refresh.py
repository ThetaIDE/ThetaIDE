"""How long the monitor takes to show a long run, and how long the window stops answering meanwhile.

Writes a synthetic telemetry stream to a temporary folder and follows it as the desktop does: the reader's
process, the store and the monitor panel. No user runs are read or changed.

    venv/bin/python scripts/benchmark_monitor_refresh.py [--rows 50000] [--metrics 12] [--seconds 10]
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--rows", type=int, default=50000)
    parser.add_argument("--metrics", type=int, default=12)
    parser.add_argument("--seconds", type=float, default=10, help="how long to keep streaming")
    args = parser.parse_args()
    from PyQt6.QtCore import QTimer
    from PyQt6.QtWidgets import QApplication

    from frontend.config_panel.catalogs import config_tree
    from frontend.monitor.panel import MonitorPanel
    from frontend.telemetry_reader import Source
    from frontend.telemetry_store import TelemetryStore
    from src.app.workspace import WorkspacePaths

    app = QApplication([])
    config_tree()  # the desktop has read the installed components by the time a monitor opens
    beats = []  # (how long the event loop took to come round, this thread's CPU time in it), in ms

    last = []

    def beat():
        now = time.perf_counter(), time.thread_time()
        beats.append(((now[0] - last[0]) * 1000, (now[1] - last[1]) * 1000))
        last[:] = now

    def report(what):
        waits = sorted(wait for wait, _ in beats)
        print(f"{what}: longest wait {waits[-1]:.0f} ms ({max(cpu for _, cpu in beats):.0f} ms of work at most), "
              f"99.9% under {waits[int(len(waits) * .999)]:.0f} ms")
        beats.clear()

    def record(step):
        data = {f"loss/{i}": float((step * (i + 3)) % 97) for i in range(args.metrics)}
        return json.dumps({"v": 1, "type": "metrics", "step": step, "data": data}) + "\n"

    with tempfile.TemporaryDirectory() as directory:
        stream = Path(directory) / "a" / "version_0" / "events.jsonl"
        stream.parent.mkdir(parents=True)
        stream.write_text("".join(map(record, range(args.rows))))
        store = TelemetryStore(WorkspacePaths.for_process())
        run = {"id": "run", "status": "running", "simulated": False, "config": {}, "backend": {"job_id": "job"}}
        panel = MonitorPanel(SimpleNamespace(
            selected=run, runs=[run], run_folder=lambda run: None, job_lives=store.runs,
            monitored=lambda run: ([], store.runs("job"), False)))
        store.changed.connect(panel.telemetry_changed)
        panel.resize(1300, 850)
        panel.show()
        timer = QTimer()
        timer.timeout.connect(beat)
        last[:] = time.perf_counter(), time.thread_time()
        timer.start(0)

        def drawn(step):
            """Whether every process is read up to `step` and every chart in view shows a curve."""
            live = store.runs("job").get("a")
            charts = panel.charts_view._charts_in_view().values()
            return live is not None and live.progress() == step and charts and all(chart.series for chart in charts)

        start = time.perf_counter()
        store.follow("job", {"a": Source(str(stream.parent.parent))})
        while not drawn(args.rows - 1) and time.perf_counter() - start < 60:
            app.processEvents()
        print(f"{args.rows:,} rows of {args.metrics} metrics ({stream.stat().st_size / 1e6:.0f} MB) "
              f"shown after {time.perf_counter() - start:.2f} s")
        report("Loading")
        step, until, after = args.rows, time.perf_counter() + args.seconds, 0.0
        with stream.open("a") as output:
            while time.perf_counter() < until:
                if time.perf_counter() > after:  # 50 rows a second
                    output.write("".join(record(step + i) for i in range(20)))
                    output.flush()
                    step, after = step + 20, time.perf_counter() + .4
                app.processEvents()
        report("Streaming")
        store.shutdown()
        panel.close()


if __name__ == "__main__":
    main()
