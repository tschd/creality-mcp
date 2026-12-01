import json
from pathlib import Path

import pytest
from mcp.client import Client

from creality_mcp.server import TOOL_NAMES, build_server
from creality_mcp.settings import Settings

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture
def settings(tmp_path):
    return Settings(
        app=FIXTURES / "fake_slicer.py",
        profiles=FIXTURES / "profiles",
        output=tmp_path / "jobs",
        timeout_s=5,
        default_printer="A1 0.4 nozzle",
    )


@pytest.fixture
def server(settings):
    return build_server(settings)


@pytest.fixture
def cube(tmp_path):
    path = tmp_path / "cube.stl"
    path.write_text("solid cube\nendsolid cube\n")
    return path


def payload(result):
    """A dict return comes back as JSON text; a list return as structured {"result": [...]}."""
    if result.structured_content is not None and "result" in result.structured_content:
        return result.structured_content["result"]
    return json.loads(result.content[0].text)


async def test_tool_names(server):
    async with Client(server) as client:
        tools = (await client.list_tools()).tools
    assert {t.name for t in tools} == TOOL_NAMES


async def test_list_printers(server):
    async with Client(server) as client:
        result = await client.call_tool("list_printers", {"query": "a1"})
    items = payload(result)
    assert [(i["name"], i["vendor"]) for i in items] == [
        ("A1 0.4 nozzle", "VendA"),
        ("A1 0.4 nozzle", "VendB"),
    ]
    assert items[0]["model"] == "A1"
    assert items[0]["nozzle"] == "0.4"


async def test_list_presets_needs_vendor(server):
    async with Client(server) as client:
        shared = await client.call_tool(
            "list_presets", {"printer": "A1 0.4 nozzle", "kind": "process"}
        )
        ok = await client.call_tool(
            "list_presets", {"printer": "A1 0.4 nozzle", "kind": "process", "vendor": "VendA"}
        )
    assert shared.is_error is True
    assert "VendA" in shared.content[0].text
    assert "VendB" in shared.content[0].text
    assert payload(ok)[0] == {"name": "0.20mm A @A1", "vendor": "VendA"}


async def test_get_preset_keys(server):
    args = {"kind": "process", "name": "0.20mm A @A1", "vendor": "VendA"}
    async with Client(server) as client:
        ok = await client.call_tool("get_preset", {**args, "keys": ["layer_height"]})
        bad = await client.call_tool("get_preset", {**args, "keys": ["layer_hieght"]})
    assert payload(ok) == {"layer_height": "0.2"}
    assert bad.is_error is True
    assert "layer_height" in bad.content[0].text


async def test_slice_model(server, cube, monkeypatch):
    monkeypatch.setenv("FAKE_MODE", "ok")
    async with Client(server) as client:
        result = await client.call_tool("slice_model", {"models": [str(cube)], "vendor": "VendA"})
    assert result.is_error is False
    data = payload(result)
    assert isinstance(data["plates"][0]["print_time_s"], int)
    assert data["used"]["process"] == "0.20mm A @A1"


async def test_slice_model_error(server, cube, monkeypatch):
    monkeypatch.setenv("FAKE_MODE", "rc17")
    async with Client(server) as client:
        result = await client.call_tool("slice_model", {"models": [str(cube)], "vendor": "VendA"})
    assert result.is_error is True
    assert "-17" in result.content[0].text


async def test_read_gcode_summary(server):
    path = FIXTURES / "gcode" / "creality_k2.gcode"
    async with Client(server) as client:
        result = await client.call_tool("read_gcode_summary", {"path": str(path)})
    assert payload(result)["layers"] > 0


async def test_missing_app(tmp_path):
    server = build_server(Settings(app=tmp_path / "nope" / "AppRun", output=tmp_path / "jobs"))
    async with Client(server) as client:
        result = await client.call_tool("list_printers", {})
    assert result.is_error is True
    assert "CREALITYPRINT_APP" in result.content[0].text


async def test_list_presets_broken_machine(tmp_path):
    machine = tmp_path / "profiles" / "V" / "machine"
    machine.mkdir(parents=True)
    (machine / "m.json").write_text(
        '{"type": "machine", "name": "M", "inherits": "gone", "instantiation": "true"}'
    )
    app = tmp_path / "AppRun"
    app.write_text("#!/bin/sh\n")
    app.chmod(0o755)
    server = build_server(Settings(app=app, profiles=tmp_path / "profiles"))
    async with Client(server) as client:
        result = await client.call_tool("list_presets", {"printer": "M", "kind": "process"})
    assert result.is_error is True
    assert "gone" in result.content[0].text


GUI_WRITE_TOOLS = {"gui_load_models", "gui_select_presets", "gui_set_overrides", "gui_slice"}


async def test_gui_annotations(server):
    async with Client(server) as client:
        tools = {t.name: t for t in (await client.list_tools()).tools}
    assert len(tools) == 10
    status = tools["gui_status"].annotations
    assert status.read_only_hint is True
    assert status.open_world_hint is True
    for name in GUI_WRITE_TOOLS:
        ann = tools[name].annotations
        assert ann.read_only_hint is False
        assert ann.destructive_hint is False
        assert ann.open_world_hint is True
    for name in TOOL_NAMES - GUI_WRITE_TOOLS - {"gui_status"}:
        assert tools[name].annotations.open_world_hint is False


async def test_gui_status_tool(gui_settings, fake_fork):
    async with Client(build_server(gui_settings)) as client:
        result = await client.call_tool("gui_status", {})
    assert result.is_error is False
    assert payload(result)["reachable"] is True


async def test_gui_status_unreachable(gui_settings, fake_fork, monkeypatch):
    monkeypatch.setenv("FAKE_SSH_FAIL", "1")
    async with Client(build_server(gui_settings)) as client:
        result = await client.call_tool("gui_status", {})
    assert result.is_error is False
    assert payload(result)["reachable"] is False


async def test_gui_error_is_tool_error(gui_settings):
    async with Client(build_server(gui_settings)) as client:
        result = await client.call_tool("gui_set_overrides", {"overrides": {"post_process": "x"}})
    assert result.is_error is True
    assert "cannot be overridden" in result.content[0].text


async def test_gui_slice_tool(gui_settings, fake_fork):
    long = gui_settings.model_copy(update={"gui_timeout_s": 30})
    async with Client(build_server(long)) as client:
        result = await client.call_tool("gui_slice", {"plate": 0})
    assert result.is_error is False
    assert payload(result)["plates"][0]["plate"] == 1


async def test_missing_ssh_keeps_v1(settings, cube, monkeypatch):
    monkeypatch.setenv("FAKE_MODE", "ok")
    broken = settings.model_copy(update={"ssh": "/nonexistent/ssh"})
    async with Client(build_server(broken)) as client:
        names = {t.name for t in (await client.list_tools()).tools}
        sliced = await client.call_tool("slice_model", {"models": [str(cube)], "vendor": "VendA"})
        status = await client.call_tool("gui_status", {})
    assert len(names) == 10
    assert sliced.is_error is False
    assert payload(status)["reachable"] is False
