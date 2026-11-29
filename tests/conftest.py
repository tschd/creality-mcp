import contextlib
import os
import signal
import subprocess
from pathlib import Path

import pytest

_SUPPRESS = (ProcessLookupError, PermissionError, subprocess.TimeoutExpired)


def _alive(pid: int) -> bool:
    try:
        state = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0]
    except (FileNotFoundError, ProcessLookupError):
        return False
    return state != "Z"


def _kill_group(pgid: int) -> None:
    if pgid != os.getpgid(0):
        with contextlib.suppress(*_SUPPRESS):
            os.killpg(pgid, signal.SIGKILL)


class Reaper:
    """Kills what a test started, on pass and on fail. Never kills pytest's own group."""

    def __init__(self) -> None:
        self._jobs: list[Path] = []
        self._procs: list[subprocess.Popen] = []
        self._groups: list[int] = []

    def jobs(self, path: Path) -> None:
        self._jobs.append(path)

    def proc(self, p: subprocess.Popen) -> None:
        self._procs.append(p)

    def group(self, pgid: int) -> None:
        self._groups.append(pgid)

    def finalize(self) -> None:
        for folder in self._jobs:
            for name in ("pid", "child_pid"):
                for pid_file in folder.glob(f"**/{name}"):
                    self._kill_pid_file(pid_file)
        for pgid in self._groups:
            _kill_group(pgid)
        for p in self._procs:
            with contextlib.suppress(*_SUPPRESS):
                p.kill()
            with contextlib.suppress(*_SUPPRESS):
                p.wait(timeout=5)

    @staticmethod
    def _kill_pid_file(pid_file: Path) -> None:
        try:
            pid = int(pid_file.read_text())
        except (OSError, ValueError):
            return
        if not _alive(pid):
            return
        with contextlib.suppress(*_SUPPRESS):
            _kill_group(os.getpgid(pid))
        with contextlib.suppress(*_SUPPRESS):
            os.kill(pid, signal.SIGKILL)


@pytest.fixture
def reaper():
    r = Reaper()
    yield r
    r.finalize()
