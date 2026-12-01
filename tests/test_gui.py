import json
import socket
import subprocess
from pathlib import Path

import pytest

from creality_mcp.gui import GuiClient, GuiError, GuiHandle
from tests.conftest import SESSION_DIR
from tests.helpers import wait_gone

SESSION_FILE = "datadir/Creality Print/7.3 Alpha/automation.json"


def _client(gui_settings):
    return GuiClient(gui_settings, poll_s=0.05)


def _rewrite_session(remote_root: Path, **changes) -> None:
    path = remote_root / SESSION_DIR / SESSION_FILE
    data = json.loads(path.read_text())
    data.update(changes)
    path.write_text(json.dumps(data))


def test_status_reachable(gui_settings, fake_fork):
    result = _client(gui_settings).status()
    assert result["reachable"] is True
    assert result["app_version"] == "7.0.0.0"
    assert result["plates"]["current_plate"] == 0
    assert fake_fork.requests == [("GET", "/status", None)]


def test_status_host_down(gui_settings, fake_fork, monkeypatch):
    monkeypatch.setenv("FAKE_SSH_FAIL", "1")
    result = _client(gui_settings).status()
    assert result["reachable"] is False
    assert "fakehost" in result["reason"]


def test_status_host_down_after_roots_cached(gui_settings, fake_fork, monkeypatch):
    client = _client(gui_settings)
    client._roots()
    monkeypatch.setenv("FAKE_SSH_FAIL", "1")
    reason = client.status()["reason"]
    assert "cannot reach fakehost" in reason
    assert "app not running" not in reason


def test_status_no_session_file(gui_settings, fake_fork, remote_root):
    (remote_root / SESSION_DIR / SESSION_FILE).unlink()
    result = _client(gui_settings).status()
    assert result["reachable"] is False
    assert "app not running" in result["reason"]


def test_status_stale_port(gui_settings, fake_fork, remote_root):
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    _rewrite_session(remote_root, port=port)
    result = _client(gui_settings).status()
    assert result["reachable"] is False
    assert "stale" in result["reason"]


def test_status_401_hides_token(gui_settings, fake_fork, remote_root):
    _rewrite_session(remote_root, token="wrong-token-xyz")
    reason = _client(gui_settings).status()["reason"]
    assert "stale" in reason
    assert "wrong-token-xyz" not in reason
    assert fake_fork.token not in reason


def test_status_version_mismatch(gui_settings, fake_fork):
    fake_fork.status["app_version"] = "7.0.0.1"
    assert "stale" in _client(gui_settings).status()["reason"]


def test_roots_have_no_cr(gui_settings, fake_fork):
    job, data = _client(gui_settings)._roots()
    assert job == r"C:\Users\fake\AppData\Local\creality-mcp\jobs"
    assert data == r"C:\Users\fake\AppData\Local\creality-mcp\datadir"
    for root in (job, data):
        assert "\r" not in root and "\n" not in root


def test_roots_cached_only_on_success(gui_settings, fake_fork, monkeypatch):
    client = _client(gui_settings)
    monkeypatch.setenv("FAKE_SSH_FAIL", "1")
    with pytest.raises(GuiError):
        client._roots()
    monkeypatch.delenv("FAKE_SSH_FAIL")
    assert client._roots()[0].endswith(r"creality-mcp\jobs")


def test_tunnel_gone_after_call(gui_settings, fake_fork, tmp_path, remote_root):
    client = _client(gui_settings)
    assert client.status()["reachable"] is True
    _rewrite_session(remote_root, token="wrong-token-xyz")
    assert client.status()["reachable"] is False
    pids = [int(p) for p in (tmp_path / "tunnel_pids").read_text().split()]
    assert len(pids) == 2
    assert wait_gone(pids, 5)


def test_constructor_runs_nothing(gui_settings):
    client = GuiClient(gui_settings.model_copy(update={"ssh": "/nonexistent/ssh"}))
    result = client.status()
    assert result["reachable"] is False
    assert "cannot start ssh" in result["reason"]


def test_handle_cancel_before_attach():
    h = GuiHandle()
    h.cancel()
    assert h.cancelled is True
    p = subprocess.Popen(["sleep", "30"])
    try:
        h.attach(p)
        p.wait(timeout=5)
    finally:
        p.kill()
        p.wait()
