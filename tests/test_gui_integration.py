"""Acts in TS's open CrealityPrint window on mandalore. Run alone: `pytest -m gui`."""

import os
from pathlib import Path

import pytest

from creality_mcp.catalog import Catalog
from creality_mcp.gui import GuiClient, GuiError
from creality_mcp.settings import Settings
from creality_mcp.slicer import SliceRequest, run_slice

FIXTURES = Path(__file__).parent / "fixtures"
K2 = "Creality K2 Plus 0.4 nozzle"
PROCESS = "0.20mm Standard @Creality K2 Plus 0.4 nozzle"

_app = Settings().app
pytestmark = [
    pytest.mark.gui,
    pytest.mark.skipif(
        not (_app.is_file() and os.access(_app, os.X_OK)), reason=f"no AppImage at {_app}"
    ),
]


def test_window_slice_matches_v1(tmp_path):
    client = GuiClient(Settings(output=tmp_path / "gui"))
    status = client.status()
    if not status["reachable"]:
        pytest.skip(status["reason"])
    catalog = Catalog.load(Settings().profiles_dir)
    filament = catalog.compatible(catalog.find("machine", K2, None), "filament")[0].name
    cube = FIXTURES / "cube.stl"
    try:
        client.load_models([str(cube)], new_project=True)
        client.select_presets(printer=K2, process=PROCESS, filaments=[filament])
        client.set_overrides({"layer_height": 0.28})
        r = client.slice(0)
    except GuiError as exc:
        if "unsaved_changes" in str(exc):
            pytest.skip("window has unsaved changes; TS saves first")
        raise
    v1 = run_slice(
        SliceRequest(
            models=[str(cube)],
            printer=K2,
            process=PROCESS,
            filaments=[filament],
            overrides={"layer_height": 0.28},
        ),
        Settings(output=tmp_path / "v1"),
        catalog,
    )
    g, v = r.plates[0], v1.plates[0]
    assert abs(g.print_time_s - v.print_time_s) <= 0.10 * v.print_time_s
    assert abs(sum(g.filament_g) - sum(v.filament_g)) <= 0.10 * sum(v.filament_g)
