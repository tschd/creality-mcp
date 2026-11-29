"""The server over stdio: a slice must end with its server (open item 5)."""

import json
import os
import queue
import signal
import subprocess
import sys
import threading
from pathlib import Path

import pytest

from tests.helpers import make_cube, wait_for_job, wait_gone

REPO = Path(__file__).resolve().parent.parent
FIXTURES = REPO / "tests" / "fixtures"

PART_A = pytest.mark.xfail(strict=True, reason="needs the supervisor (Part A)")
PART_B = pytest.mark.xfail(strict=True, reason="needs the cancel path (Part B)")


def _env(tmp_path, mode="sleep") -> dict:
    return {
        **os.environ,
        "CREALITYPRINT_APP": str(FIXTURES / "fake_slicer.py"),
        "CREALITYPRINT_PROFILES": str(FIXTURES / "profiles"),
        "CREALITYPRINT_OUTPUT": str(tmp_path / "jobs"),
        "CREALITYPRINT_TIMEOUT_S": "30",
        "CREALITYPRINT_DEFAULT_PRINTER": "A1 0.4 nozzle",
        "FAKE_MODE": mode,
    }


class _Server:
    """A raw JSON-RPC client over the server's stdio."""

    def __init__(self, cmd, env, tmp_path, new_session=False):
        self.err_log = tmp_path / "err.log"
        with self.err_log.open("wb") as err:
            self.popen = subprocess.Popen(
                cmd,
                cwd=REPO,
                env=env,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=err,
                start_new_session=new_session,
            )
        self.messages: queue.Queue = queue.Queue()
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self):
        for line in self.popen.stdout:
            try:
                self.messages.put(json.loads(line))
            except ValueError:
                continue

    def send(self, obj):
        self.popen.stdin.write((json.dumps(obj) + "\n").encode())
        self.popen.stdin.flush()

    def response(self, id_, timeout=10.0) -> dict:
        while True:
            try:
                msg = self.messages.get(timeout=timeout)
            except queue.Empty:
                tail = self.err_log.read_text(errors="replace")[-2000:]
                raise AssertionError(f"no response to {id_}; stderr tail:\n{tail}") from None
            if msg.get("id") == id_:
                return msg

    def initialize(self):
        self.send(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-06-18",
                    "capabilities": {},
                    "clientInfo": {"name": "test", "version": "0"},
                },
            }
        )
        self.response(1)
        self.send({"jsonrpc": "2.0", "method": "notifications/initialized"})

    def call(self, id_, name, arguments):
        self.send(
            {
                "jsonrpc": "2.0",
                "id": id_,
                "method": "tools/call",
                "params": {"name": name, "arguments": arguments},
            }
        )

    def close_stdin(self):
        self.popen.stdin.close()


@pytest.fixture
def server_cmd():
    return [sys.executable, "-c", "from creality_mcp.server import main; main()"]


def _start_slice(server, tmp_path) -> tuple[int, int]:
    server.initialize()
    server.call(2, "slice_model", {"models": [str(make_cube(tmp_path))], "vendor": "VendA"})
    return wait_for_job(tmp_path / "jobs")[1:]


@pytest.mark.parametrize(
    "sig",
    [
        pytest.param(signal.SIGTERM, id="SIGTERM", marks=PART_A),
        pytest.param(signal.SIGKILL, id="SIGKILL", marks=PART_A),
        pytest.param(signal.SIGINT, id="SIGINT", marks=PART_B),
    ],
)
def test_slicer_dies_with_server(sig, tmp_path, server_cmd, reaper):
    reaper.jobs(tmp_path / "jobs")
    server = _Server(server_cmd, _env(tmp_path), tmp_path)
    reaper.proc(server.popen)
    pid, child = _start_slice(server, tmp_path)
    os.kill(server.popen.pid, sig)
    assert wait_gone([pid, child])
    if sig == signal.SIGINT:
        assert server.popen.poll() is None  # non-goal: the server stays after SIGINT


@PART_B
def test_stdin_eof_ends_server_and_slicer(tmp_path, server_cmd, reaper):
    reaper.jobs(tmp_path / "jobs")
    server = _Server(server_cmd, _env(tmp_path), tmp_path)
    reaper.proc(server.popen)
    pid, child = _start_slice(server, tmp_path)
    server.close_stdin()
    assert server.popen.wait(timeout=5) == 0
    assert wait_gone([pid, child])


@PART_B
def test_cancelled_request_kills_slicer(tmp_path, server_cmd, reaper):
    reaper.jobs(tmp_path / "jobs")
    server = _Server(server_cmd, _env(tmp_path), tmp_path)
    reaper.proc(server.popen)
    pid, child = _start_slice(server, tmp_path)
    server.send(
        {
            "jsonrpc": "2.0",
            "method": "notifications/cancelled",
            "params": {"requestId": 2, "reason": "test"},
        }
    )
    assert wait_gone([pid, child])
    server.call(3, "list_printers", {})
    assert "result" in server.response(3)


@pytest.mark.parametrize(
    "case",
    [pytest.param("SIGTERM", marks=PART_A), pytest.param("SIGKILL-then-EOF", marks=PART_B)],
)
def test_slicer_dies_with_uv_wrapper(case, tmp_path, reaper):
    reaper.jobs(tmp_path / "jobs")
    cmd = ["uv", "run", "--directory", str(REPO), "creality-mcp"]
    server = _Server(cmd, _env(tmp_path), tmp_path, new_session=True)
    reaper.proc(server.popen)
    reaper.group(server.popen.pid)
    pid, child = _start_slice(server, tmp_path)
    if case == "SIGTERM":
        os.kill(server.popen.pid, signal.SIGTERM)
    else:
        os.kill(server.popen.pid, signal.SIGKILL)
        server.popen.wait(timeout=5)
        server.close_stdin()
    assert wait_gone([pid, child])


def test_eof_after_completed_slice_exits(tmp_path, server_cmd, reaper):
    reaper.jobs(tmp_path / "jobs")
    server = _Server(server_cmd, _env(tmp_path, mode="ok"), tmp_path)
    reaper.proc(server.popen)
    server.initialize()
    server.call(2, "slice_model", {"models": [str(make_cube(tmp_path))], "vendor": "VendA"})
    result = server.response(2)["result"]
    assert result["isError"] is False
    server.close_stdin()
    assert server.popen.wait(timeout=5) == 0
