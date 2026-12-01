# creality-mcp

A local MCP server that lets Claude slice 3D models with
[CrealityPrint](https://github.com/CrealityOfficial/CrealityPrint). It runs the official
AppImage headless (`AppRun --cli`): Claude picks a printer, a process preset and filament
presets, changes settings when asked, and reads back print time, filament use and warnings.
No CrealityPrint window opens.

Tested with `CrealityPrint-V7.3.3.6465-x86_64-Release.AppImage` on Linux x86_64. A later
release can change CLI flags or G-code lines; the integration tests (`pytest -m slicer`)
catch that.

## Tools

| Tool | What it does |
|---|---|
| `list_printers` | Printers CrealityPrint knows (all bundled vendors), filter by `vendor` / `query` |
| `list_presets` | Process or filament presets compatible with a printer, its default first |
| `get_preset` | The resolved settings of a preset; pass `keys` for a few |
| `slice_model` | Slice STL/OBJ (or one 3MF) with presets and `overrides` such as `{"layer_height": 0.28}` |
| `read_gcode_summary` | Print time, filament use and layers of any G-code file |
| `gui_status` | Reachable or not; the presets and plates in the open window |
| `gui_load_models` | Load models into the window (add to the project, or `new_project`) |
| `gui_select_presets` | Select printer, process and filament presets in the window |
| `gui_set_overrides` | Change settings in the window, e.g. `{"layer_height": 0.28}` |
| `gui_slice` | Slice a plate in the window; print time, filament use, warnings |

## Install

1. Get the AppImage and extract it (the extracted folder avoids a FUSE mount per slice):

   ```bash
   mkdir -p ~/Applications/CrealityPrint && cd ~/Applications/CrealityPrint
   gh release download v7.3.3 -R CrealityOfficial/CrealityPrint \
     -p 'CrealityPrint-V7.3.3.6465-x86_64-Release.AppImage'
   chmod +x CrealityPrint-V7.3.3.6465-x86_64-Release.AppImage
   ./CrealityPrint-V7.3.3.6465-x86_64-Release.AppImage --appimage-extract
   ```

2. Install the server and register it with Claude Code:

   ```bash
   cd ~/repos/creality-mcp && uv sync
   claude mcp add -s user creality -- uv --directory ~/repos/creality-mcp run creality-mcp
   ```

   `claude mcp list` should show `creality` connected. Remove it with
   `claude mcp remove -s user creality`.

## Configuration

Environment variables (set them with `claude mcp add -e KEY=value ...`):

| Variable | Default | Use |
|---|---|---|
| `CREALITYPRINT_APP` | `~/Applications/CrealityPrint/squashfs-root/AppRun` | The binary |
| `CREALITYPRINT_PROFILES` | `<app dir>/resources/profiles` | System presets |
| `CREALITYPRINT_OUTPUT` | `~/.cache/creality-mcp/jobs` | One folder for each slice job |
| `CREALITYPRINT_DEFAULT_PRINTER` | `Creality K2 Plus 0.4 nozzle` | Used when the request names no printer |
| `CREALITYPRINT_TIMEOUT_S` | `600` | Kill the slicer after this time |
| `CREALITYPRINT_MAX_JOBS` | `50` | Keep this many job folders; delete the oldest |
| `CREALITYPRINT_GUI_HOST` | `mandalore` | Host of the open CrealityPrint window (`gui_*` tools) |
| `CREALITYPRINT_GUI_TIMEOUT_S` | `600` | Longest wait for a window slice, export and copy |
| `CREALITYPRINT_SSH` | `ssh` | The ssh command used for the tunnel to the window |
| `CREALITYPRINT_SCP` | `scp` | The scp command used to copy models and G-code |

A slice ends when the server ends or the client cancels the request.

## Example prompts

- "List the K2 printers."
- "Slice ~/Downloads/benchy.stl for my K2 Plus at 0.28 mm, 20% infill."
- "Slice these two parts with Hyper PLA and CR-PLA, one filament each."
- "How long does ~/Downloads/part.gcode take to print?"

## Window tools (V1.5)

The `gui_*` tools act in TS's open CrealityPrint window on mandalore (Windows), through the
fork's automation API over an ssh tunnel. V1 tools stay local and need no window.

| Tool | What it does |
|---|---|
| `gui_status` | Never an error: `reachable`, the selected presets and the plates (0-based `index`) |
| `gui_load_models(models, new_project=False)` | Copy files to mandalore and load them; `false` adds to the open project |
| `gui_select_presets(printer, process, filaments)` | Select presets; an unknown name gives the close matches |
| `gui_set_overrides(overrides)` | Change settings; the window applies them after the reply, `gui_slice` reports a failure |
| `gui_slice(plate=None)` | Slice, export and copy back the G-code; the result is as in `slice_model` (plate 1-based) |

Prerequisites:

- The fork build is running, started with `--datadir C:\Users\tschd\AppData\Local\creality-mcp\datadir`.
- `"automation_api": true` in the config of that data dir.
- `ssh mandalore` works with a key (no password prompt).

Example prompts:

- "Load cube.stl into the window as a new project and slice it at 0.28 mm layers."
- "What presets does the window have selected, and how long does the current plate print?"

Limits: no print, no project save, no app start or close. TS closes dialogs in the window;
a dialog or unsaved changes can block a call. Hosts, timeouts and the ssh and scp commands
are in [Configuration](#configuration).

## Limits (V1)

- No sending to a printer and no printer status.
- A 3MF keeps its stored printer and presets; only `overrides` apply. Old 3MF files that
  need `--allow-newer-file` are refused.
- System presets only; user presets made in the GUI are not read.
- `post_process` and `filename_format` cannot be overridden.
- Local stdio only (no remote access from Claude Desktop or the phone).

## Development

```bash
uv run python -m pytest -q        # unit + integration (integration skips without the AppImage)
uv run python -m pytest -m slicer -q
uv run ruff check .
```

Design: `docs/plans/2026-10-09-creality-mcp-v1-spec.md`.
