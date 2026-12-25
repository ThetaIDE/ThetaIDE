"""scripts/run_tests.py: which files it picks, their order, and what it reports."""
import importlib.util
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parents[1] / "scripts/run_tests.py"


@pytest.fixture
def checkout(tmp_path, monkeypatch):
    """A checkout holding a copy of the runner, one module and three test files."""
    root = tmp_path / "checkout"
    for folder in ("scripts", "src/app", "tests"):
        (root / folder).mkdir(parents=True)
    (root / "scripts/run_tests.py").write_text(SCRIPT.read_text())
    (root / "src/app/thing.py").write_text("VALUE = 1\n")
    (root / "tests/helpers.py").write_text("")
    (root / "tests/test_direct.py").write_text("def test_it():\n    from src.app import thing\n    assert thing.VALUE == 1\n")
    (root / "tests/test_patched.py").write_text("import helpers\nTARGET = 'src.app.thing.VALUE'\ndef test_it(): pass\n")
    (root / "tests/test_other.py").write_text("def test_it(): assert 1 == 2\n")
    monkeypatch.setenv("TMPDIR", str(tmp_path))
    return root


def run(root, *args):
    return subprocess.run([sys.executable, "scripts/run_tests.py", *args], cwd=root, capture_output=True, text=True)


def module(root):
    spec = importlib.util.spec_from_file_location("run_tests_copy", root / "scripts/run_tests.py")
    loaded = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(loaded)
    return loaded


def test_a_source_file_selects_the_tests_that_name_its_module(checkout):
    assert run(checkout, "--list", "src/app/thing.py").stdout.split() == ["tests/test_direct.py", "tests/test_patched.py"]
    assert run(checkout, "--list", "tests/helpers.py").stdout.split() == ["tests/test_patched.py"]


def test_changed_files_are_the_default_and_a_module_no_test_names_is_reported(checkout):
    git = ["git", "-c", "user.name=t", "-c", "user.email=t@t"]
    for command in (["init", "-q"], ["add", "-A"], ["commit", "-qm", "base"]):
        subprocess.run([*git, *command], cwd=checkout, check=True)
    assert run(checkout, "--list").stdout.strip() == "No test files selected."
    (checkout / "tests/test_other.py").write_text("def test_it(): pass\n")
    (checkout / "src/app/unused.py").write_text("")
    output = run(checkout, "--list").stdout
    assert "No test file names: src/app/unused.py" in output
    assert output.splitlines()[-1] == "tests/test_other.py"


def test_a_failure_is_printed_remembered_and_rerun_alone(checkout):
    result = run(checkout, "--all")
    assert result.returncode == 1
    assert "FAILED tests/test_other.py" in result.stdout and "2 of 3 files passed" in result.stdout
    assert run(checkout, "--failed", "--list").stdout.split() == ["tests/test_other.py"]
    (checkout / "tests/test_other.py").write_text("def test_it(): pass\n")
    assert run(checkout, "--failed").returncode == 0
    assert run(checkout, "--failed", "--list").stdout.strip() == "No test files selected."


def test_filtered_runs_do_not_change_the_history_and_an_empty_file_passes(checkout):
    assert run(checkout, "--all", "--", "-k", "nothing_matches").returncode == 0
    assert not (checkout / ".pytest_cache/run_tests/history.json").exists()


def test_the_machine_limit_follows_available_memory_unless_overridden(checkout, monkeypatch):
    runner = module(checkout)
    monkeypatch.delenv("THETA_TEST_JOBS", raising=False)
    limits = []
    for memory in (0.1, 2 * runner.GB_PER_FILE, 1000, None):
        monkeypatch.setattr(runner, "available_memory", lambda memory=memory: memory)
        limits.append(runner.machine_limit())
    assert limits == [1, 2, runner.MOST_FILES, runner.MOST_FILES]
    monkeypatch.setenv("THETA_TEST_JOBS", "5")
    assert runner.machine_limit() == 5


@pytest.mark.skipif(os.name == "nt", reason="file locks")
def test_a_held_slot_keeps_another_run_waiting(checkout, monkeypatch):
    monkeypatch.setenv("THETA_TEST_JOBS", "1")
    runner = module(checkout)
    monkeypatch.setattr(runner.tempfile, "gettempdir", lambda: str(checkout))
    monkeypatch.setattr(runner.time, "sleep", lambda seconds: (_ for _ in ()).throw(TimeoutError))
    with runner.machine_slot(), pytest.raises(TimeoutError):
        with runner.machine_slot():
            pass
    with runner.machine_slot():
        pass


def test_another_checkout_can_be_tested(checkout):
    result = subprocess.run([sys.executable, str(SCRIPT), "--root", str(checkout), "tests/test_direct.py"],
                            capture_output=True, text=True)
    assert "1 of 1 files passed" in result.stdout
    assert (checkout / ".pytest_cache/run_tests/history.json").exists()


def test_failures_start_first_then_the_slowest(checkout):
    names = ["test_direct.py", "test_other.py", "test_patched.py"]
    history = {"test_direct.py": {"failed": False, "seconds": 1}, "test_other.py": {"failed": False, "seconds": 9},
               "test_patched.py": {"failed": True, "seconds": 0.1}}
    order = module(checkout).ordered([checkout / "tests" / name for name in names], history)
    assert [test.name for test in order] == ["test_patched.py", "test_other.py", "test_direct.py"]


@pytest.mark.skipif(os.name == "nt", reason="process groups")
def test_a_time_limit_and_a_terminated_run_end_the_test_process(checkout):
    pid = checkout / "pid"
    (checkout / "tests/test_other.py").write_text(
        f"import os, time\ndef test_it():\n    open({str(pid)!r}, 'w').write(str(os.getpid()))\n    time.sleep(60)\n")

    def ended():
        try:
            os.kill(int(pid.read_text()), 0)
        except ProcessLookupError:
            return True
        return False

    result = run(checkout, "tests/test_other.py", "--timeout", "3")
    assert result.returncode == 1 and "time limit" in result.stdout and ended()
    pid.unlink()
    runner = subprocess.Popen([sys.executable, "scripts/run_tests.py", "tests/test_other.py"], cwd=checkout,
                              stdout=subprocess.DEVNULL)
    deadline = time.monotonic() + 30
    while not (pid.exists() and pid.read_text()) and time.monotonic() < deadline:
        time.sleep(0.05)
    runner.send_signal(signal.SIGTERM)
    assert runner.wait(20) == 130 and ended()
    assert json.loads((checkout / ".pytest_cache/run_tests/history.json").read_text())["test_other.py"]["failed"]
