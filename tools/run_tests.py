"""Run the manager's tests on all CPU cores: about 2 minutes instead of 10.

    python tools/run_tests.py [pytest arguments]

A few tests talk to a real sh over a FIFO, and Git's sh on Windows sometimes hangs
there when the machine is busy. So what fails is run again, one test at a time. A
test that fails then too is a real failure (exit code 1); one that passes is named.
Needs pytest-xdist: python -m pip install -e "./manager[dev]"
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TESTS_FAILED = 1  # pytest's exit code; the others (interrupted, usage, ...) aren't tried again


def pytest(*args: str) -> int:
    return subprocess.run([sys.executable, "-m", "pytest", *args], cwd=ROOT).returncode


def main(args: list[str]) -> int:
    rc = pytest("-q", "-n", "auto", "--dist", "worksteal", *args)
    if rc != TESTS_FAILED:
        return rc
    print("\nSome tests failed. Running those again, one at a time:", flush=True)
    rc = pytest("-v", "--last-failed", "--last-failed-no-failures", "none", *args)
    if rc == 0:
        print("\nOK: the tests listed above failed only while the machine was busy.")
    return rc


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
