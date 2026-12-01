import json
import logging
import shutil
import socket
import subprocess
import threading
import time
import warnings
import zipfile
from pathlib import Path

import pytest

from creality_mcp.gui import GuiClient, GuiError, GuiHandle
from creality_mcp.slicer import JOB_NAME
from tests.conftest import FIXTURES, SESSION_DIR
from tests.gui_fakes import idle_job
from tests.helpers import make_cube, wait_gone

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


# --- Task 3: load_models, select_presets, set_overrides ------------------------------------

JOBS_REL = "C/Users/fake/AppData/Local/creality-mcp/jobs"
JOBS_WIN = r"C:\Users\fake\AppData\Local\creality-mcp\jobs"


def _jobs(remote_root: Path) -> Path:
    return remote_root / JOBS_REL


def _job_folders(remote_root: Path) -> list[Path]:
    return [p for p in _jobs(remote_root).iterdir() if JOB_NAME.match(p.name)]


def _cube(tmp_path: Path, name: str = "cube.stl", sub: str = "in") -> Path:
    folder = tmp_path / sub
    folder.mkdir(exist_ok=True)
    cube = make_cube(folder)
    if cube.name != name:
        cube = cube.rename(folder / name)
    return cube


def test_load_models_copies_and_posts(gui_settings, fake_fork, remote_root, tmp_path):
    cube = _cube(tmp_path, "my cube \u00fc.stl")
    r = _client(gui_settings).load_models([str(cube)])
    (job,) = _job_folders(remote_root)
    assert (job / "my cube \u00fc.stl").is_file()
    assert fake_fork.requests[-1] == (
        "POST",
        "/models",
        {"paths": [JOBS_WIN + "\\" + job.name + "\\my cube \u00fc.stl"], "new_project": False},
    )
    local = Path(r["job_dir"])
    assert local.parent == gui_settings.output
    assert (local / "my cube \u00fc.stl").is_file()
    assert r["objects"] == ["my cube \u00fc.stl"]


def test_load_models_modal(gui_settings, fake_fork, tmp_path):
    fake_fork.fail[("POST", "/models")] = (
        409,
        {"error": {"code": "modal", "message": "a dialog is open"}},
    )
    client = _client(gui_settings)
    with pytest.raises(GuiError, match=r"modal: a dialog is open.*Ask TS"):
        client.load_models([str(_cube(tmp_path))])
    assert client.select_presets(printer="X") == {"presets": {"printer": "X"}}


def _make_3mf(path: Path, config: str | None) -> Path:
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("3D/3dmodel.model", "<model/>")
        if config is not None:
            z.writestr("Metadata/project_settings.config", config)
    return path


@pytest.mark.parametrize(
    ("config", "refused"),
    [
        ('{"post_process": ["/bin/x"]}', "post_process script"),
        ('{"post_process": "x"}', "post_process script"),
        ('{"post_process": [""]}', None),
        ('{"post_process": []}', None),
        (None, None),
        ("not json", "not readable JSON"),
        ("[1]", "not readable JSON"),
        ('{"post_process": [], "post_process": ["x"]}', "not readable JSON"),
    ],
)
def test_3mf_checks(gui_settings, fake_fork, remote_root, tmp_path, config, refused):
    model = _make_3mf(tmp_path / "m.3mf", config)
    client = _client(gui_settings)
    if refused:
        with pytest.raises(GuiError, match=refused):
            client.load_models([str(model)])
        assert fake_fork.requests == []
        assert _job_folders(remote_root) == []
    else:
        client.load_models([str(model)])
        assert len(_job_folders(remote_root)) == 1


@pytest.mark.parametrize(
    ("entries", "refused"),
    [
        ({"metadata/PROJECT_settings.config": '{"post_process": "x"}'}, "post_process script"),
        ({"Metadata\\project_settings.config": '{"post_process": "x"}'}, "post_process script"),
        (
            {
                "Metadata/project_settings.config": "{}",
                "metadata/project_settings.config": '{"post_process": "x"}',
            },
            "2 project configs",
        ),
        ({"Metadata/other.config": '{"post_process": "x"}'}, "sets post_process"),
        ({"Metadata/process_settings_1.json": '{"post_process": "x"}'}, "sets post_process"),
        ({"metadata/Filament_Settings_2": '{"post_process": ["x"]}'}, "sets post_process"),
        ({"Metadata/plate_1.png": b"\x89PNG\x00\xff"}, None),
        ({"Metadata/other.config": '{"a": {"post\\u005fprocess": ["x"]}}'}, "sets post_process"),
        (
            {
                "Metadata/model_settings.config": (
                    '<c><metadata key="post&#95;process" value="x"/></c>'
                )
            },
            "sets post_process",
        ),
        ({"Metadata/Slic3r_PE.config": "; post_process = /bin/x\n"}, "sets post_process"),
        ({"Metadata/Slic3r_PE.config": "; post_process = \n"}, None),
        ({"Metadata/Slic3r_PE.config": "; a = 1\n; post_process = \n; post_process = x\n"}, "sets"),
        ({"Metadata/other.config": "post_process: /bin/x\n"}, "cannot be read"),
        ({"Metadata/other.config": '{"post_process": "", "POST_PROCESS": "x"}'}, "cannot be read"),
        (
            {
                "Metadata/model_settings.config": (
                    '<c xmlns:p="u"><p:post_process>x</p:post_process></c>'
                )
            },
            "sets post_process",
        ),
        ({"Metadata/other.config": b"\xff\xfe"}, "cannot be read"),
        ({"Metadata/model_settings.config": "<config/>"}, None),
        (
            {"Metadata/model_settings.config": (
                '<c><metadata key="name" value="post_process"/></c>'
            )},
            None,
        ),
        (
            {"Metadata/model_settings.config": '<!DOCTYPE c [<!ENTITY e "x">]><c>&e;</c>'},
            "cannot be read",
        ),
    ],
)
def test_3mf_entry_spellings(gui_settings, fake_fork, remote_root, tmp_path, entries, refused):
    model = tmp_path / "m.3mf"
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")  # zipfile warns on a duplicate name
        with zipfile.ZipFile(model, "w") as z:
            z.writestr("3D/3dmodel.model", "<model/>")
            for entry, text in entries.items():
                z.writestr(entry, text)
    client = _client(gui_settings)
    if refused:
        with pytest.raises(GuiError, match=refused):
            client.load_models([str(model)])
        assert fake_fork.requests == []
    else:
        client.load_models([str(model)])
        assert len(_job_folders(remote_root)) == 1


def test_3mf_not_zip(gui_settings, fake_fork, tmp_path):
    model = tmp_path / "m.3mf"
    model.write_text("x")
    with pytest.raises(GuiError, match="not a readable 3MF"):
        _client(gui_settings).load_models([str(model)])
    assert fake_fork.requests == []


def test_model_checks(gui_settings, fake_fork, tmp_path):
    client = _client(gui_settings)
    with pytest.raises(GuiError, match="no model given"):
        client.load_models([])
    gcode = tmp_path / "a.gcode"
    gcode.write_text("x")
    with pytest.raises(GuiError, match="not a supported model"):
        client.load_models([str(gcode)])
    with pytest.raises(GuiError, match="not a file"):
        client.load_models([str(tmp_path / "missing.stl")])
    with pytest.raises(GuiError, match="NUL"):
        client.load_models(["a\x00.stl"])
    one, two = _cube(tmp_path, sub="one"), _cube(tmp_path, sub="two")
    with pytest.raises(GuiError, match=r"two models are named cube\.stl"):
        client.load_models([str(one), str(two)])
    upper = _cube(tmp_path, name="Cube.stl", sub="up")
    with pytest.raises(GuiError, match="two models are named"):
        client.load_models([str(upper), str(one)])
    assert fake_fork.requests == []


def test_reply_without_key(gui_settings, fake_fork):
    fake_fork.fail[("GET", "/slice")] = (200, {"state": "idle"})
    with pytest.raises(GuiError, match=r"fork reply to /slice has no 'started'"):
        _client(gui_settings).slice()


def test_remote_prune(gui_settings, fake_fork, remote_root, tmp_path):
    settings = gui_settings.model_copy(update={"max_jobs": 2})
    for name in (
        "20260101T000000Z-aaaaaa",
        "20260102T000000Z-bbbbbb",
        "20260103T000000Z-cccccc",
        "smoke",
    ):
        (_jobs(remote_root) / name).mkdir()
    _client(settings).load_models([str(_cube(tmp_path))])
    names = {p.name for p in _jobs(remote_root).iterdir()}
    assert {"smoke", "20260103T000000Z-cccccc"} < names
    assert len(names) == 3
    assert "20260101T000000Z-aaaaaa" not in names
    assert "20260102T000000Z-bbbbbb" not in names


def test_prune_failure_goes_on(gui_settings, fake_fork, remote_root, tmp_path, caplog):
    shutil.rmtree(_jobs(remote_root))
    with caplog.at_level(logging.WARNING, logger="creality_mcp.gui"):
        _client(gui_settings).load_models([str(_cube(tmp_path))])
    assert "remote prune failed" in caplog.text
    assert len(_job_folders(remote_root)) == 1


def test_select_presets_unknown(gui_settings, fake_fork):
    fake_fork.fail[("POST", "/presets")] = (
        404,
        {
            "error": {
                "code": "unknown_preset",
                "message": "no process preset 'x'",
                "close_matches": ["0.20mm A", "0.20mm B"],
            }
        },
    )
    with pytest.raises(GuiError, match=r"close: 0\.20mm A, 0\.20mm B"):
        _client(gui_settings).select_presets(process="x")


def test_select_presets_unsaved(gui_settings, fake_fork):
    fake_fork.fail[("POST", "/presets")] = (
        409,
        {"error": {"code": "unsaved_preset", "message": "preset modified"}},
    )
    with pytest.raises(GuiError, match="Ask TS"):
        _client(gui_settings).select_presets(process="P")


def test_select_presets_body(gui_settings, fake_fork):
    client = _client(gui_settings)
    client.select_presets(process="P")
    assert fake_fork.requests[-1] == ("POST", "/presets", {"process": "P"})
    fake_fork.requests.clear()
    with pytest.raises(GuiError, match="at least one"):
        client.select_presets()
    assert fake_fork.requests == []


@pytest.mark.parametrize("overrides", [{"post_process": "x"}, {"printer_settings_id": "x"}])
def test_overrides_blocked(gui_settings, fake_fork, overrides):
    with pytest.raises(GuiError, match="cannot be overridden"):
        _client(gui_settings).set_overrides(overrides)
    assert fake_fork.requests == []


def test_overrides_empty(gui_settings, fake_fork):
    with pytest.raises(GuiError, match="no override given"):
        _client(gui_settings).set_overrides({})
    assert fake_fork.requests == []


def test_overrides_body(gui_settings, fake_fork):
    r = _client(gui_settings).set_overrides({"layer_height": 0.28})
    assert fake_fork.requests[-1] == ("POST", "/overrides", {"layer_height": 0.28})
    assert "changed" in r


# --- Task 4: slice ---------------------------------------------------------------------------

GCODE_SIZE = (FIXTURES / "gcode/creality_k2.gcode").stat().st_size
K2_USED = {
    "printer": "Creality K2 Plus 0.4 nozzle",
    "process": "0.20mm Standard @Creality K2 Plus 0.4 nozzle",
    "filaments": ["Hyper PLA @Creality K2 Plus 0.4 nozzle"],
    "overrides": {},
}


def _job(state: str, started: int = 1000, plate: int = 0, **extra) -> dict:
    return {**idle_job(), "state": state, "started": started, "plate": plate, **extra}


def _posts(fork, route: str) -> list[dict]:
    return [b for m, r, b in fork.requests if m == "POST" and r == route]


def test_slice_ok(gui_settings, fake_fork):
    r = _client(gui_settings).slice(0)
    assert r.plates[0].plate == 1
    assert r.plates[0].print_time_s == 750
    assert r.plates[0].filament_g == [4.34]
    assert r.used == K2_USED
    assert Path(r.job_dir, "plate_1.gcode").is_file()
    assert _posts(fake_fork, "/export")[0]["path"].endswith("\\plate_1.gcode")


def test_slice_default_plate(gui_settings, fake_fork):
    fake_fork.status["plates"]["current_plate"] = 1
    r = _client(gui_settings).slice()
    assert _posts(fake_fork, "/slice") == [{}]
    assert _posts(fake_fork, "/export")[0]["path"].endswith("\\plate_2.gcode")
    assert r.plates[0].plate == 2


def test_slice_negative_plate(gui_settings, fake_fork):
    with pytest.raises(GuiError, match="0-based index"):
        _client(gui_settings).slice(-1)
    assert fake_fork.requests == []


def test_slice_busy(gui_settings, fake_fork):
    busy = {"error": {"code": "busy", "message": "a slice runs"}}
    fake_fork.fail[("POST", "/slice")] = (409, busy)
    with pytest.raises(GuiError, match="busy: a slice runs"):
        _client(gui_settings).slice(0)


def test_slice_failed(gui_settings, fake_fork):
    fake_fork.slice_script = [_job("failed", message="empty plate")]
    with pytest.raises(GuiError, match="slice failed: empty plate"):
        _client(gui_settings).slice(0)


def test_slice_override_error(gui_settings, fake_fork):
    fake_fork.status["override_error"] = "bad value for layer_height"
    with pytest.raises(GuiError, match="override failed: bad value for layer_height"):
        _client(gui_settings).slice(0)
    assert _posts(fake_fork, "/slice") == []


def test_slice_ignores_previous_done(gui_settings, fake_fork):
    old = _job("done", started=500)
    fake_fork._active["slice"] = [old]
    fake_fork.slice_script = [old, _job("running"), _job("done", percent=100)]
    r = _client(gui_settings).slice(0)
    assert r.plates[0].plate == 1
    posted = [i for i, (m, rt, _) in enumerate(fake_fork.requests) if (m, rt) == ("POST", "/slice")]
    later = [x for x in fake_fork.requests[posted[0] :] if x[:2] == ("GET", "/slice")]
    assert len(later) >= 3


def test_slice_504_then_starts(gui_settings, fake_fork):
    fake_fork.post_504 = {"/slice"}
    idle = idle_job()
    fake_fork.slice_script = [idle, idle, idle, _job("running"), _job("done", percent=100)]
    assert _client(gui_settings).slice(0).plates[0].plate == 1


def test_slice_504_never_starts(gui_settings, fake_fork):
    fake_fork.post_504 = {"/slice"}
    fake_fork.slice_script = [idle_job()]
    with pytest.raises(GuiError, match="did not start yet and can still start"):
        _client(gui_settings).slice(0)


def test_export_504_then_starts(gui_settings, fake_fork):
    fake_fork.post_504 = {"/export"}
    done = _job("done", started=2000, percent=100, result={"size": GCODE_SIZE})
    idle = idle_job()
    fake_fork.export_script = [idle, idle, _job("running", started=2000), done]
    assert _client(gui_settings).slice(0).plates[0].plate == 1


def test_export_504_never_starts(gui_settings, fake_fork):
    fake_fork.post_504 = {"/export"}
    fake_fork.export_script = [idle_job()]
    with pytest.raises(GuiError, match="export did not start yet and can still start"):
        _client(gui_settings).slice(0)


def test_slice_deadline(gui_settings, fake_fork):
    fake_fork.slice_script = [_job("running")]
    with pytest.raises(GuiError, match=r"still running.*can still finish"):
        _client(gui_settings).slice(0)


def test_slice_size_mismatch(gui_settings, fake_fork):
    fake_fork.export_script = [_job("done", started=2000, result={"size": 1})]
    with pytest.raises(GuiError, match="bytes"):
        _client(gui_settings).slice(0)


def test_slice_prunes_remote(gui_settings, fake_fork, remote_root):
    settings = gui_settings.model_copy(update={"max_jobs": 2})
    for name in ("20260101T000000Z-aaaaaa", "20260102T000000Z-bbbbbb", "20260103T000000Z-cccccc"):
        (_jobs(remote_root) / name).mkdir()
    _client(settings).slice(0)
    names = {p.name for p in _jobs(remote_root).iterdir()}
    assert "20260103T000000Z-cccccc" in names
    assert len(names) == 2
    assert "20260101T000000Z-aaaaaa" not in names


def _slice_in_thread(client, handle) -> tuple[threading.Thread, list]:
    out: list = []

    def run():
        try:
            client.slice(0, handle)
        except GuiError as exc:
            out.append(str(exc))

    thread = threading.Thread(target=run)
    thread.start()
    return thread, out


def _wait_polling(fork) -> None:
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        reqs = list(fork.requests)
        posts = [i for i, (m, r, _) in enumerate(reqs) if (m, r) == ("POST", "/slice")]
        if posts and any(x[:2] == ("GET", "/slice") for x in reqs[posts[0] :]):
            return
        time.sleep(0.02)
    raise AssertionError("the slice never started polling")


def test_cancel_releases_lock(gui_settings, fake_fork):
    settings = gui_settings.model_copy(update={"gui_timeout_s": 30})
    client = _client(settings)
    fake_fork.slice_script = [_job("running")]
    handle = GuiHandle()
    thread, out = _slice_in_thread(client, handle)
    _wait_polling(fake_fork)
    handle.cancel()
    t0 = time.monotonic()
    assert client.status()["reachable"] is True
    client.select_presets(printer="X")
    assert time.monotonic() - t0 < 5
    thread.join(5)
    assert not thread.is_alive()
    assert out == ["cancelled"]


def test_status_during_slice(gui_settings, fake_fork):
    settings = gui_settings.model_copy(update={"gui_timeout_s": 30})
    client = _client(settings)
    fake_fork.slice_script = [_job("running")]
    fake_fork.status["slice"] = _job("running")
    handle = GuiHandle()
    thread, _out = _slice_in_thread(client, handle)
    _wait_polling(fake_fork)
    t0 = time.monotonic()
    result = client.status()
    assert time.monotonic() - t0 < 5
    assert result["slice"]["state"] == "running"
    handle.cancel()
    thread.join(5)
    assert not thread.is_alive()


def test_nothing_on_stdout(gui_settings, fake_fork, tmp_path, capfd):
    client = _client(gui_settings)
    client.load_models([str(_cube(tmp_path))])
    client.slice(0)
    assert capfd.readouterr().out == ""


def test_tunnels_gone_after_slice_error(gui_settings, fake_fork, tmp_path):
    fake_fork.slice_script = [_job("failed", message="empty plate")]
    with pytest.raises(GuiError):
        _client(gui_settings).slice(0)
    pids = [int(p) for p in (tmp_path / "tunnel_pids").read_text().split()]
    assert pids
    assert wait_gone(pids, 5)
