import contextlib
import json
import os
import signal
import subprocess
from pathlib import Path

import pytest

from creality_mcp.settings import Settings
from tests.gui_fakes import FakeFork

FIXTURES = Path(__file__).parent / "fixtures"
SESSION_DIR = "C/Users/fake/AppData/Local/creality-mcp"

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


@pytest.fixture
def remote_root(tmp_path, monkeypatch):
    root = tmp_path / "remote"
    root.mkdir()
    monkeypatch.setenv("FAKE_REMOTE_ROOT", str(root))
    monkeypatch.setenv("FAKE_SSH_PIDS", str(tmp_path / "tunnel_pids"))
    return root


@pytest.fixture
def fake_fork(remote_root):
    fork = FakeFork(remote_root)
    base = remote_root / SESSION_DIR
    session = base / "datadir" / "Creality Print" / "7.3 Alpha"
    session.mkdir(parents=True)
    (session / "automation.json").write_text(
        json.dumps({"port": fork.port, "token": fork.token, "pid": 4242, "version": "7.0.0.0"})
    )
    (base / "jobs").mkdir()
    yield fork
    fork.close()


@pytest.fixture
def gui_settings(tmp_path):
    return Settings(
        app=FIXTURES / "fake_slicer.py",
        profiles=FIXTURES / "profiles",
        output=tmp_path / "jobs",
        gui_host="fakehost",
        gui_timeout_s=2,
        ssh=str(FIXTURES / "fake_ssh.py"),
        scp=str(FIXTURES / "fake_scp.py"),
        max_jobs=50,
    )
