import json
import os
import subprocess
import threading
import time
from pathlib import Path

import pytest

from creality_mcp import slicer
from creality_mcp.catalog import Catalog
from creality_mcp.gcode import parse_gcode
from creality_mcp.settings import Settings
from creality_mcp.slicer import (
    SliceError,
    SliceHandle,
    SliceRequest,
    _execute,
    _used_from_gcode,
    log_tail,
    new_job_dir,
    run_slice,
)
from tests.helpers import wait_for_job, wait_gone

FIXTURES = Path(__file__).parent / "fixtures"
PROFILES = FIXTURES / "profiles"


@pytest.fixture(scope="module")
def catalog():
    return Catalog.load(PROFILES)


@pytest.fixture
def settings(tmp_path):
    return Settings(
        app=FIXTURES / "fake_slicer.py",
        profiles=PROFILES,
        output=tmp_path / "jobs",
        timeout_s=2,
        default_printer="A1 0.4 nozzle",
    )


@pytest.fixture
def settings_30(settings):
    return settings.model_copy(update={"timeout_s": 30})


@pytest.fixture
def cube(tmp_path):
    path = tmp_path / "cube.stl"
    path.write_text("solid cube\nendsolid cube\n")
    return path


def req(*models, **kw):
    return SliceRequest(models=[str(m) for m in models], printer_vendor="VendA", **kw)


def argv_of(result):
    return json.loads((Path(result.job_dir) / "argv.json").read_text())


def test_ok_defaults(settings, catalog, cube, monkeypatch):
    monkeypatch.setenv("FAKE_MODE", "ok")
    result = run_slice(req(cube), settings, catalog)
    assert len(result.plates) == 1
    assert result.plates[0].print_time_s == 750
    assert result.plates[0].warning is None
    assert result.used == {
        "printer": "A1 0.4 nozzle",
        "process": "0.20mm A @A1",
        "filaments": ["PLA @A1"],
        "overrides": {},
    }
    assert result.missing_stats == []
    argv = argv_of(result)
    machine = PROFILES / "VendA" / "machine" / "A1 0.4 nozzle.json"
    process = PROFILES / "VendA" / "process" / "0.20mm A @A1.json"
    assert argv[argv.index("--load-settings") + 1] == f"{machine};{process}"
    assert argv[:6] == ["--cli", "--slice", "0", "--need-gcode-file", "--outputdir", result.job_dir]
    assert argv[-1] == str(cube)


def test_path_with_space_and_non_ascii(settings, catalog, tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_MODE", "ok")
    model = tmp_path / "cube (ñ) 1.stl"
    model.write_text("solid\n")
    assert argv_of(run_slice(req(model), settings, catalog))[-1] == str(model)


def test_relative_path_made_absolute(settings, catalog, cube, tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_MODE", "ok")
    monkeypatch.chdir(tmp_path)
    assert argv_of(run_slice(req("cube.stl"), settings, catalog))[-1] == str(cube)


def test_overrides_reach_argv(settings, catalog, cube, monkeypatch):
    monkeypatch.setenv("FAKE_MODE", "ok")
    result = run_slice(req(cube, overrides={"layer_height": 0.28}), settings, catalog)
    assert "--layer-height=0.28" in argv_of(result)
    assert result.used["overrides"] == {"layer_height": 0.28}


def test_unknown_override(settings, catalog, cube, monkeypatch):
    monkeypatch.setenv("FAKE_MODE", "ok")
    with pytest.raises(SliceError, match="layer_height"):
        run_slice(req(cube, overrides={"layer_hieght": 0.28}), settings, catalog)


def test_return_code_error(settings, catalog, cube, monkeypatch):
    monkeypatch.setenv("FAKE_MODE", "rc17")
    with pytest.raises(SliceError, match="return_code -17"):
        run_slice(req(cube), settings, catalog)


def test_no_result(settings, catalog, cube, monkeypatch):
    monkeypatch.setenv("FAKE_MODE", "noresult")
    with pytest.raises(SliceError) as err:
        run_slice(req(cube), settings, catalog)
    assert "exit 254" in str(err.value)
    assert "boom" in str(err.value)
    assert "[trace]" not in str(err.value)


def test_timeout_kills_slicer(settings, catalog, cube, monkeypatch):
    monkeypatch.setenv("FAKE_MODE", "sleep")
    start = time.monotonic()
    with pytest.raises(SliceError, match="timed out"):
        run_slice(req(cube), settings, catalog)
    assert time.monotonic() - start < 4
    [job] = settings.output.iterdir()
    # The slicer and its helper are children of the supervisor: proc.wait() reaps only the
    # supervisor, and the group SIGKILL reaches them a moment later. Poll, as the spec says.
    assert wait_gone([int((job / name).read_text()) for name in ("pid", "child_pid")])


def test_3mf_refuses_presets(settings, catalog, tmp_path):
    model = tmp_path / "box.3mf"
    model.write_bytes(b"PK")
    with pytest.raises(SliceError, match="3MF"):
        run_slice(req(model, printer="A1 0.4 nozzle"), settings, catalog)


def test_3mf_uses_used_from_gcode(settings, catalog, tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_MODE", "ok")
    model = tmp_path / "box.3mf"
    model.write_bytes(b"PK")
    result = run_slice(
        SliceRequest(models=[str(model)], overrides={"layer_height": 0.28}), settings, catalog
    )
    assert result.used == {
        "printer": "Creality K2 Plus 0.4 nozzle",
        "process": "0.20mm Standard @Creality K2 Plus 0.4 nozzle",
        "filaments": ["Hyper PLA @Creality K2 Plus 0.4 nozzle"],
        "overrides": {"layer_height": 0.28},
    }
    argv = argv_of(result)
    assert "--load-settings" not in argv
    assert "--layer-height=0.28" in argv


def test_mixed_and_missing_models(settings, catalog, cube, tmp_path):
    three = tmp_path / "box.3mf"
    three.write_bytes(b"PK")
    with pytest.raises(SliceError):
        run_slice(req(cube, three), settings, catalog)
    missing = tmp_path / "gone.stl"
    with pytest.raises(SliceError, match=str(missing)):
        run_slice(req(missing), settings, catalog)
    bad = tmp_path / "model.step"
    bad.write_text("x")
    with pytest.raises(SliceError):
        run_slice(req(bad), settings, catalog)


def test_process_compatibility(settings, catalog, cube, monkeypatch):
    monkeypatch.setenv("FAKE_MODE", "ok")
    result = run_slice(req(cube, process="any printer"), settings, catalog)
    assert result.used["process"] == "any printer"
    with pytest.raises(SliceError, match="list_presets"):
        run_slice(req(cube, process="cond only"), settings, catalog)


def test_filament_ids_checked(settings, catalog, cube):
    with pytest.raises(SliceError):
        run_slice(req(cube, filament_ids=[1, 2]), settings, catalog)
    with pytest.raises(SliceError):
        run_slice(req(cube, cube, filament_ids=[1, 2]), settings, catalog)


def test_new_job_dir_prunes_only_job_folders(tmp_path):
    for i in range(5):
        (tmp_path / f"2026010{i}T000000Z-abcde{i}").mkdir()
    (tmp_path / "keep-me").mkdir()
    job = new_job_dir(tmp_path, max_jobs=3)
    left = sorted(p.name for p in tmp_path.iterdir())
    assert left == ["20260103T000000Z-abcde3", "20260104T000000Z-abcde4", job.name, "keep-me"]


def test_log_tail_skips_noise(tmp_path):
    lines = [f"line {i}" for i in range(30)] + ["[debug] x", "[trace] y"]
    (tmp_path / "slicer.log").write_text("\n".join(lines) + "\n")
    tail = log_tail(tmp_path, n=3)
    assert tail == "line 27\nline 28\nline 29"


def test_plates_in_numeric_order_with_warnings(settings, catalog, cube, monkeypatch):
    monkeypatch.setenv("FAKE_MODE", "warn")
    plates = run_slice(req(cube), settings, catalog).plates
    assert [(p.plate, p.warning) for p in plates] == [(2, None), (10, "overhang")]


def test_success_without_gcode(settings, catalog, cube, monkeypatch):
    monkeypatch.setenv("FAKE_MODE", "nogcode")
    with pytest.raises(SliceError, match="no G-code"):
        run_slice(req(cube), settings, catalog)


def test_nul_in_inputs(settings, catalog, cube):
    with pytest.raises(SliceError):
        run_slice(req(cube, overrides={"layer_height": "0.2\x00"}), settings, catalog)
    with pytest.raises(SliceError, match="NUL"):
        run_slice(req(f"{cube}\x00"), settings, catalog)


def test_new_job_dir_leaves_symlinks(tmp_path):
    target = tmp_path / "target"
    target.mkdir()
    out = tmp_path / "jobs"
    out.mkdir()
    (out / "20260101T000000Z-abcdef").symlink_to(target)
    new_job_dir(out, max_jobs=1)
    assert (out / "20260101T000000Z-abcdef").is_symlink()
    assert target.is_dir()


def test_job_dir_error_is_slice_error(tmp_path):
    blocker = tmp_path / "file"
    blocker.write_text("x")
    with pytest.raises(SliceError, match="job folder"):
        new_job_dir(blocker / "jobs", max_jobs=3)


def test_used_from_gcode_without_ids():
    stats = parse_gcode(FIXTURES / "gcode" / "creality_k2.gcode")
    stats.settings = {}
    assert _used_from_gcode(stats) == {
        "printer": "unknown",
        "process": "unknown",
        "filaments": ["unknown"],
    }


def test_missing_slicer_reports_cannot_start(tmp_path):
    with pytest.raises(SliceError) as err:
        _execute(["/nonexistent/AppRun"], tmp_path, 30)
    assert str(err.value).startswith("cannot start the slicer: ")
    assert "No such file or directory" in str(err.value)


def _fd_count() -> int:
    return len(os.listdir("/proc/self/fd"))


def test_no_fd_leak(settings, catalog, cube, monkeypatch, tmp_path, reaper):
    reaper.jobs(settings.output)
    monkeypatch.setenv("FAKE_MODE", "ok")
    run_slice(req(cube), settings, catalog)  # warm-up: imports, caches
    before = _fd_count()
    run_slice(req(cube), settings, catalog)
    monkeypatch.setenv("FAKE_MODE", "sleep")
    with pytest.raises(SliceError, match="timed out"):
        run_slice(req(cube), settings, catalog)  # the 2 s fixture timeout
    with pytest.raises(SliceError, match="cannot start"):
        _execute(["/nonexistent/AppRun"], tmp_path, 30)

    def boom(*a, **k):
        raise OSError("no fork")

    monkeypatch.setattr(subprocess, "Popen", boom)
    with pytest.raises(SliceError, match="cannot start the slicer: no fork"):
        _execute(["/nonexistent/AppRun"], tmp_path, 30)
    assert _fd_count() == before


def test_real_exit_127_is_not_a_start_failure(tmp_path):
    assert _execute(["/bin/sh", "-c", "echo plain line; exit 127"], tmp_path, 30) == 127


def test_cancel_kills_slicer(settings_30, catalog, cube, monkeypatch, reaper):
    monkeypatch.setenv("FAKE_MODE", "sleep")
    reaper.jobs(settings_30.output)
    handle = SliceHandle()
    errors: list[BaseException] = []

    def work():
        try:
            run_slice(req(cube), settings_30, catalog, handle)
        except BaseException as exc:
            errors.append(exc)

    thread = threading.Thread(target=work)
    thread.start()
    _, pid, child = wait_for_job(settings_30.output)
    handle.cancel()
    thread.join(timeout=2)
    assert not thread.is_alive()
    assert len(errors) == 1 and isinstance(errors[0], SliceError)
    assert "timed out" not in str(errors[0])
    assert wait_gone([pid, child])


def test_cancel_before_start(settings_30, catalog, cube, monkeypatch, reaper):
    monkeypatch.setenv("FAKE_MODE", "sleep")
    reaper.jobs(settings_30.output)
    handle = SliceHandle()
    handle.cancel()
    start = time.monotonic()
    with pytest.raises(SliceError) as err:
        run_slice(req(cube), settings_30, catalog, handle)
    assert time.monotonic() - start < 2
    assert "timed out" not in str(err.value)


def test_cancel_after_completion_is_harmless(settings, catalog, cube, monkeypatch):
    monkeypatch.setenv("FAKE_MODE", "ok")
    handle = SliceHandle()
    result = run_slice(req(cube), settings, catalog, handle)
    kills: list[int] = []
    monkeypatch.setattr(slicer, "_kill_group", kills.append)
    handle.cancel()  # no group attached: no kill, no error
    assert kills == []
    assert result.plates[0].print_time_s == 750
