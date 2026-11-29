import time
from pathlib import Path


def running(pid: int) -> bool:
    """False once the process is gone or a zombie (killed; its new parent reaps it later)."""
    try:
        state = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0]
    except (FileNotFoundError, ProcessLookupError):
        return False
    return state != "Z"


def wait_gone(pids: list[int], timeout: float = 2.0) -> bool:
    """True as soon as no pid in `pids` runs; False at the timeout."""
    deadline = time.monotonic() + timeout
    while True:
        if not any(running(p) for p in pids):
            return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.05)


def wait_for_job(jobs: Path, timeout: float = 10.0) -> tuple[Path, int, int]:
    """Wait for the fake slicer's `pid` file; return (job_dir, pid, child_pid)."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        for pid_file in jobs.glob("*/pid"):
            job = pid_file.parent
            try:
                return job, int(pid_file.read_text()), int((job / "child_pid").read_text())
            except (OSError, ValueError):
                pass
        time.sleep(0.05)
    raise AssertionError("no slicer started")


def make_cube(dir: Path) -> Path:
    path = dir / "cube.stl"
    path.write_text("solid cube\nendsolid cube\n")
    return path
