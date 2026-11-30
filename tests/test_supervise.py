"""The supervisor process: it holds the slicer and dies with the server (open item 5, part A)."""

import os
import signal
import time
from pathlib import Path

from creality_mcp.slicer import _start
from creality_mcp.supervise import START_FAILED
from tests.helpers import running, wait_gone

FIXTURES = Path(__file__).parent / "fixtures"


def _argv(job: Path) -> list[str]:
    return [str(FIXTURES / "fake_slicer.py"), "--outputdir", str(job)]


def _wait_pids(job: Path, timeout: float = 10.0) -> tuple[int, int]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            return int((job / "pid").read_text()), int((job / "child_pid").read_text())
        except (OSError, ValueError):
            time.sleep(0.05)
    raise AssertionError("no slicer started")


def _begin(job: Path, reaper):
    job.mkdir(exist_ok=True)
    reaper.jobs(job)
    with (job / "slicer.log").open("wb") as log:
        proc, write_fd = _start(_argv(job), job, log)
    reaper.group(proc.pid)
    reaper.proc(proc)
    return proc, write_fd


def test_closed_pipe_kills_group(tmp_path, monkeypatch, reaper):
    monkeypatch.setenv("FAKE_MODE", "sleep")
    proc, write_fd = _begin(tmp_path, reaper)
    try:
        pid, child = _wait_pids(tmp_path)
    finally:
        os.close(write_fd)
    assert proc.wait(timeout=2) == -signal.SIGKILL
    assert wait_gone([pid, child])


def test_open_pipe_keeps_slicer(tmp_path, monkeypatch, reaper):
    monkeypatch.setenv("FAKE_MODE", "sleep")
    proc, write_fd = _begin(tmp_path, reaper)
    try:
        pid, child = _wait_pids(tmp_path)
        time.sleep(1)
        assert proc.poll() is None
        assert running(pid)
        assert running(child)
    finally:
        os.close(write_fd)


def test_passes_exit_code(tmp_path, monkeypatch, reaper):
    monkeypatch.setenv("FAKE_MODE", "noresult")
    proc, write_fd = _begin(tmp_path, reaper)
    try:
        assert proc.wait(timeout=10) == 254
    finally:
        os.close(write_fd)


def test_signal_death_gives_128_plus_n(tmp_path, monkeypatch, reaper):
    monkeypatch.setenv("FAKE_MODE", "sleep")
    proc, write_fd = _begin(tmp_path, reaper)
    try:
        pid, _ = _wait_pids(tmp_path)
        os.kill(pid, signal.SIGTERM)
        assert proc.wait(timeout=5) == 143
    finally:
        os.close(write_fd)


def test_missing_slicer_exits_127(tmp_path, reaper):
    reaper.jobs(tmp_path)
    with (tmp_path / "slicer.log").open("wb") as log:
        proc, write_fd = _start([str(tmp_path / "nope")], tmp_path, log)
    reaper.group(proc.pid)
    reaper.proc(proc)
    try:
        assert proc.wait(timeout=10) == 127
    finally:
        os.close(write_fd)
    lines = (tmp_path / "slicer.log").read_text().splitlines()
    assert len(lines) == 1
    assert lines[0].startswith(START_FAILED)


def test_second_supervisor_does_not_hold_first_pipe(tmp_path, monkeypatch, reaper):
    monkeypatch.setenv("FAKE_MODE", "sleep")
    proc_a, fd_a = _begin(tmp_path / "a", reaper)
    proc_b, fd_b = _begin(tmp_path / "b", reaper)
    try:
        pid_a, child_a = _wait_pids(tmp_path / "a")
        pid_b, _ = _wait_pids(tmp_path / "b")
        os.close(fd_a)
        assert wait_gone([pid_a, child_a])
        assert running(pid_b)
        assert proc_b.poll() is None
        assert proc_a.wait(timeout=2) == -signal.SIGKILL
    finally:
        os.close(fd_b)


def test_kill_leaves_marker_in_log(tmp_path, monkeypatch, reaper):
    monkeypatch.setenv("FAKE_MODE", "sleep")
    proc, write_fd = _begin(tmp_path, reaper)
    try:
        _wait_pids(tmp_path)
    finally:
        os.close(write_fd)
    proc.wait(timeout=2)
    assert "supervisor: server gone, killing group" in (tmp_path / "slicer.log").read_text()
