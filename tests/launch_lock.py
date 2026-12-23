"""A stand-in for the util-linux ``flock`` command, which macOS lacks."""
import os
import shutil
import sys

STAND_IN = '''#!{python}
import fcntl, os, subprocess, sys, time
arguments, wait, conflict = sys.argv[1:], None, 1
while arguments[0] in ('-w', '-E'):
    if arguments[0] == '-w': wait = float(arguments[1])
    else: conflict = int(arguments[1])
    del arguments[:2]
target, *command = arguments
descriptor = int(target) if target.isdigit() else os.open(target, os.O_CREAT | os.O_RDWR)
deadline = None if wait is None else time.monotonic() + wait
while True:
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        break
    except BlockingIOError:
        if deadline is not None and time.monotonic() >= deadline: sys.exit(conflict)
        time.sleep(0.05)
sys.exit(subprocess.call(command) if command else 0)
'''


def provide_flock(tmp_path, monkeypatch):
    """Put ``flock`` on PATH, unless the machine has it."""
    if shutil.which('flock'): return
    directory = tmp_path / 'flock-bin'
    directory.mkdir()
    (directory / 'flock').write_text(STAND_IN.format(python=sys.executable))
    (directory / 'flock').chmod(0o700)
    monkeypatch.setenv('PATH', str(directory) + os.pathsep + os.environ['PATH'])
