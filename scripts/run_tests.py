#!/usr/bin/env python
"""Run test files in parallel, one pytest process per file.

    python scripts/run_tests.py                          # tests for the files changed since HEAD
    python scripts/run_tests.py --since main             # ... since the branch left main
    python scripts/run_tests.py src/app/workspace.py     # tests that import this module
    python scripts/run_tests.py tests/test_sites.py tests/test_verifier.py
    python scripts/run_tests.py --all                    # the whole suite
    python scripts/run_tests.py --failed                 # files that failed the last time they ran
    python scripts/run_tests.py --all -- -m "not slow"   # everything after -- goes to pytest

Files that failed last time start first, then the slowest. Only failures are printed; the full output of
every file is kept in the log folder named at the end. Tests are chosen by the modules a test file names,
so a change that reaches a test only through other modules needs --all.
"""

import argparse
import ast
import contextlib
import json
import os
import re
import signal
import subprocess
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STATE = ROOT / ".pytest_cache" / "run_tests"
CORES = os.cpu_count() or 2
MOST_FILES = max(2, CORES * 3 // 8)  # the rest of the cores stay free for training, the app and other agents
GB_PER_FILE = 0.8  # available memory each running file needs: about 0.4 GB, and as much for its workers
NO_TESTS = 5  # pytest's exit code when a file has nothing to run, such as when every test was deselected


def available_memory():
    """Memory in GB that can be used without swapping, or None where the system doesn't say."""
    try:
        if sys.platform == "darwin":
            free, total = subprocess.run(["sysctl", "-n", "kern.memorystatus_level", "hw.memsize"], check=True,
                                         capture_output=True, text=True).stdout.split()
            return int(free) / 100 * int(total) / 2**30
        meminfo = Path("/proc/meminfo").read_text()
        return int(re.search(r"MemAvailable:\s+(\d+)", meminfo)[1]) / 2**20
    except (OSError, ValueError, TypeError, subprocess.CalledProcessError):
        return None


def machine_limit():
    """Test files that may run at once on this machine, over every checkout. ``THETA_TEST_JOBS`` overrides it."""
    if override := os.environ.get("THETA_TEST_JOBS"):
        return max(1, int(override))
    memory = available_memory()
    return MOST_FILES if memory is None else max(1, min(MOST_FILES, int(memory / GB_PER_FILE)))


def changed_files(since):
    def git(*args):
        return subprocess.run(["git", *args], cwd=ROOT, check=True, capture_output=True, text=True).stdout.split("\0")
    base = git("merge-base", since, "HEAD")[0].strip() if since else "HEAD"
    names = git("diff", "--name-only", "-z", base) + git("ls-files", "--others", "--exclude-standard", "-z")
    return [ROOT / name for name in names if name]


def imported_modules(path):
    """Every module a file names in an import, at any depth, or in a dotted string such as a patch target."""
    names = set()
    for node in ast.walk(ast.parse(path.read_bytes())):
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            names.add(node.module)
            names.update(f"{node.module}.{alias.name}" for alias in node.names)
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            for target in re.findall(r"\b(?:src|frontend|scripts)(?:\.\w+)+", node.value):
                # A patch target ends in attributes, so its module is one of its prefixes.
                parts = target.split(".")
                names.update(".".join(parts[:end]) for end in range(2, len(parts) + 1))
    return names


def tests_for(paths):
    """The test files among ``paths``, and those that name a changed module."""
    suite = sorted((ROOT / "tests").glob("test_*.py"))
    selected, modules, unmatched = set(), {}, []
    for path in paths:
        path = path.resolve()
        if path in suite:
            selected.add(path)
        elif path.suffix == ".py" and path.is_relative_to(ROOT) and path.exists():
            parts = path.relative_to(ROOT).with_suffix("").parts
            # Test files import their helpers by bare name.
            parts = parts[1:] if parts[0] == "tests" else parts
            modules[".".join(parts[:-1] if parts[-1] == "__init__" else parts)] = path
    if modules:
        named = {test: imported_modules(test) for test in suite}
        for module, path in modules.items():
            users = {test for test, names in named.items() if module in names}
            selected |= users
            if not users:
                unmatched.append(path.relative_to(ROOT).as_posix())
    return sorted(selected), unmatched


@contextlib.contextmanager
def machine_slot():
    """Hold one of the machine's test slots, so runs started from several checkouts don't overload it."""
    if os.name == "nt":
        yield
        return
    import fcntl
    folder = Path(tempfile.gettempdir()) / f"theta-test-slots-{os.getuid()}"
    folder.mkdir(exist_ok=True)
    waiting = False
    while True:
        for number in range(machine_limit()):  # asked again on every pass, as memory comes and goes
            with open(folder / str(number), "w") as slot:
                try:
                    fcntl.flock(slot, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    continue
                yield
                return
        if not waiting:
            waiting = True
            print(f"Waiting: this machine has room for {machine_limit()} test files now, and they are taken.", flush=True)
        time.sleep(1)


class Runner:
    def __init__(self, pytest_args, timeout, logs):
        self.pytest_args, self.timeout, self.logs = pytest_args, timeout, logs
        self.running, self.lock, self.stopped = set(), threading.Lock(), False

    def run(self, test):
        log = self.logs / f"{test.stem}.log"
        command = [sys.executable, "-m", "pytest", str(test), "-q", "-rfE", "-p", "no:cacheprovider", *self.pytest_args]
        env = {"QT_QPA_PLATFORM": "offscreen", **os.environ}
        with machine_slot(), open(log, "w") as output:
            started = time.monotonic()
            with self.lock:
                if self.stopped:
                    return test, None, 0.0, log
                process = subprocess.Popen(command, cwd=ROOT, env=env, stdout=output, stderr=subprocess.STDOUT,
                                           stdin=subprocess.DEVNULL, start_new_session=True)
                self.running.add(process)
            try:
                code = process.wait(self.timeout)
            except subprocess.TimeoutExpired:
                self.kill(process)
                code = "timeout"
            finally:
                with self.lock:
                    self.running.discard(process)
            return test, code, time.monotonic() - started, log

    @staticmethod
    def kill(process):
        """End a test file together with the workers it started."""
        # macOS answers PermissionError, not ProcessLookupError, for a group whose processes have just exited.
        with contextlib.suppress(ProcessLookupError, PermissionError):
            if os.name == "nt":
                process.kill()
            else:
                os.killpg(process.pid, signal.SIGKILL)
        process.wait()

    def stop(self):
        with self.lock:
            self.stopped = True
            running = list(self.running)
        for process in running:
            self.kill(process)


def read_history():
    try:
        return json.loads((STATE / "history.json").read_text())
    except (OSError, ValueError):
        return {}


def write_history(results):
    """Merge this run into the history, which another run may have updated meanwhile."""
    STATE.mkdir(parents=True, exist_ok=True)
    history = {**read_history(), **results}
    temporary = STATE / f"history.{os.getpid()}.tmp"
    temporary.write_text(json.dumps(history, indent=1, sort_keys=True))
    temporary.replace(STATE / "history.json")


def ordered(tests, history):
    """Last failures first, then the longest, so one slow file doesn't finish alone at the end."""
    def key(test):
        record = history.get(test.name)
        # A new file's size stands in for its time: about 20 KB per second.
        return (not (record and record["failed"]), -(record["seconds"] if record else test.stat().st_size / 20_000))
    return sorted(tests, key=key)


def summary(log, code):
    lines = log.read_text(errors="replace").splitlines()
    if code == "timeout":
        return ["  stopped at the time limit; last output:", *(f"  {line[:200]}" for line in lines[-3:])]
    failures = [line for line in lines if line.startswith(("FAILED ", "ERROR "))]
    return [f"  {line[:240]}" for line in (failures or lines[-8:])[:12]]


def main(argv=None):
    global ROOT, STATE
    argv = list(sys.argv[1:] if argv is None else argv)
    split = argv.index("--") if "--" in argv else len(argv)
    pytest_args = argv[split + 1:]
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("paths", nargs="*", type=Path, help="test files, or source files whose tests to run")
    choice = parser.add_mutually_exclusive_group()
    choice.add_argument("--all", action="store_true", help="the whole suite")
    choice.add_argument("--failed", action="store_true", help="files that failed the last time they ran")
    choice.add_argument("--since", metavar="REF", help="files changed since this branch left REF")
    parser.add_argument("-j", "--jobs", type=int, default=machine_limit() if "THETA_TEST_JOBS" in os.environ else MOST_FILES,
                        help="files at once (default: %(default)s); all runs on the machine share a lower limit when "
                             "memory is short, which THETA_TEST_JOBS overrides")
    parser.add_argument("--timeout", type=float, default=600, help="seconds allowed per file (default: %(default)s)")
    parser.add_argument("--root", type=Path, default=ROOT, help="the checkout to test (default: this script's)")
    parser.add_argument("--list", action="store_true", help="print the selected files and stop")
    args = parser.parse_args(argv[:split])
    if args.paths and (args.all or args.failed or args.since):
        parser.error("name files, or use --all, --failed or --since")
    ROOT = args.root.resolve()
    STATE = ROOT / ".pytest_cache" / "run_tests"
    args.paths = [path if path.exists() else ROOT / path for path in args.paths]
    missing = [str(path) for path in args.paths if not path.exists()]
    if missing:
        parser.error("no such file: " + ", ".join(missing))

    history, unmatched = read_history(), []
    if args.all:
        tests = sorted((ROOT / "tests").glob("test_*.py"))
    elif args.failed:
        tests = [ROOT / "tests" / name for name, record in history.items() if record["failed"]]
        tests = [test for test in tests if test.is_file()]
    else:
        tests, unmatched = tests_for(args.paths or changed_files(args.since))
    if unmatched:
        print("No test file names: " + ", ".join(unmatched))
    if args.list or not tests:
        print("\n".join(test.relative_to(ROOT).as_posix() for test in tests) or "No test files selected.")
        return 0

    logs = Path(tempfile.mkdtemp(prefix="theta-tests-"))
    jobs = min(max(1, args.jobs), len(tests))
    print(f"{len(tests)} test files, {jobs} at a time; logs in {logs}", flush=True)
    # A terminated run ends its test processes, as Ctrl+C does.
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    runner, results, failed, started = Runner(pytest_args, args.timeout, logs), {}, [], time.monotonic()
    with ThreadPoolExecutor(jobs) as pool:
        futures = [pool.submit(runner.run, test) for test in ordered(tests, history)]
        try:
            for future in as_completed(futures):
                test, code, seconds, log = future.result()
                bad = code not in (0, NO_TESTS)
                results[test.name] = {"failed": bad, "seconds": round(seconds, 1)}
                if bad:
                    failed.append(test)
                    print(f"FAILED {test.relative_to(ROOT).as_posix()} ({seconds:.0f} s) {log}", flush=True)
                    print("\n".join(summary(log, code)), flush=True)
        except KeyboardInterrupt:
            runner.stop()
            print("Stopped.")
            return 130
        finally:
            if not pytest_args:  # a filtered run says nothing about the whole file
                write_history(results)
    print(f"{len(tests) - len(failed)} of {len(tests)} files passed in {time.monotonic() - started:.0f} s; logs in {logs}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
