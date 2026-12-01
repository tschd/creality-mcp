---
date: 2026-12-01
status: building
---

# Item #9: the `gui_*` tools in creality-mcp

Open item #9. Parent spec: `docs/plans/2026-11-28-creality-mcp-v1.5-gui-spec.md`
(§MCP tools, §Tests, §Build order 5). The fork part (item #8) is done: branch
`automation-api` at `2041512c`, smoke 42 PASS, 0 FAIL
(`docs/plans/2026-11-30-8-v1.5-fork-automation-api-plan.md`).

## Goal

Claude uses five new tools to work in the CrealityPrint window that TS has open on
mandalore: `gui_status`, `gui_load_models`, `gui_select_presets`, `gui_set_overrides` and
`gui_slice`. The tools call the fork's `/automation/v1/` routes through SSH. `gui_slice`
returns the V1 result shape, so the V1 prompts work on the window result.

The V1 tools do not change. When mandalore is off or the fork does not run, each `gui_*`
tool says so, and the V1 tools still work.

## Non-goals

- A change to the fork. The routes, their JSON and their error codes stay as they are at
  `2041512c`. A gap in the fork becomes a new open item.
- Sending a print to a printer, printer status, saving a project, closing or starting the
  app, and screenshots (parent spec §Scope, TS ruling of 2026-11-29).
- A second caller, a second mandalore or a second app instance.
- Remote access from Claude Desktop or the phone. The server stays local stdio.
- A `gui_*` tool for the fork's `debug/dialog` route. It is a test route for the smoke
  script only.
- A fork route that lists all presets. The fork has none at `2041512c`; see §Tools,
  INSTRUCTIONS. If Claude needs one, it becomes a fork open item.

## What exists

Searched in `creality_mcp/`, `tests/`, `docs/plans/`, `sessions/`, the fork branch and the
memories (check-existing-tools-first, grep-for-existing-helper-first,
check-existing-tests-first).

- **No GUI code in this repo.** `grep -rn gui creality_mcp tests pyproject.toml` finds
  nothing. There is no `gui.py`, no `tests/test_gui.py` and no `gui` pytest marker.
- **`creality_mcp/overrides.py:11` `BLOCKED_KEYS`** and the `_settings_id` suffix rule. The
  rule is inline in `build_override_flags` (`:38`). The build extracts it to
  `is_blocked_key(key) -> bool` in `overrides.py`. `build_override_flags` and `gui.py` call
  it. The fork's `/overrides` route has the same list (`AutomationApi.cpp:1020-1026`).
- **`creality_mcp/gcode.py` `parse_gcode`** gives the `PlateStats` of one G-code file.
  `gui_slice` uses it on the copied G-code (parent spec ruling: one parser).
- **`creality_mcp/slicer.py`:**
  - `new_job_dir` (`:186`) makes a dated job folder and deletes the oldest beyond
    `max_jobs`. `gui_load_models` and `gui_slice` use it for the local job folder, and its
    name is also the remote job name.
  - `JOB_NAME` (`:29`) is the job folder pattern. The remote prune uses it.
  - `SliceResult` (`:76`) is the result shape that `gui_slice` returns.
  - `_used_from_gcode` (`:335`, called at `:113`) reads printer, process and filaments from
    the G-code config block. `gui_slice` needs it, so it becomes public
    (`used_from_gcode`). `tests/test_slicer.py` imports the private name (`:19`) and calls
    it (`:250`).
  - `_check_models` (`:128`) checks paths for V1. Its rules differ (V1 refuses `.step`
    and mixes of 3MF and STL), so `gui.py` has its own short check.
- **`creality_mcp/settings.py`** has the `CREALITYPRINT_*` settings and `max_jobs`. The new
  settings go there.
- **`creality_mcp/server.py`** has `build_server`, `TOOL_NAMES` (`:34`), the `_READ` and
  `_WRITE` annotations (`:36-37`, both `open_world_hint=False`), `_tool_errors` and
  `INSTRUCTIONS`. `slice_model` (`:139-149`) shows the cancel pattern: a `SliceHandle`
  and `anyio.to_thread.run_sync(..., abandon_on_cancel=True)`. The new tools go in
  `build_server`. `tests/test_server.py:46` checks `TOOL_NAMES` against the listed tools.
  `tests/test_server.py:25`, `:111` and `:127` call `build_server`.
- **README.md** has a `## Configuration` table of the `CREALITYPRINT_*` settings (`:45`).
- **Test patterns:** `tests/fixtures/fake_slicer.py` and the `settings` fixture in
  `tests/test_slicer.py:36` show how a test names a fake binary in the settings.
  `tests/conftest.py` `reaper` kills what a test starts. `tests/test_integration.py:25-32`
  shows the `slicer` marker plus an AppImage `skipif`.
- **Fork side (read, not changed):** `src/slic3r/GUI/AutomationApi.cpp` at `2041512c`:
  - The session file is `data_dir()/automation.json` (`:1284`) with
    `{"port", "token", "pid", "version"}` (`:1294`). On mandalore it is
    `C:\Users\tschd\AppData\Local\creality-mcp\datadir\Creality Print\7.3 Alpha\automation.json`
    (checked 2026-12-01 with `dir /s /b`). Every fork build writes version `7.0.0.0`
    (live probe 2026-12-01: the file and `/status` `app_version` both say `7.0.0.0`).
  - The job root is `%LOCALAPPDATA%\creality-mcp\jobs` (`:149-154`). Model and export
    paths must be in it.
  - `GET /status` returns `app_version`, `ready`, `project`, `dirty`, `busy`, `presets`,
    `plates`, `slice`, `export`, `override_error` (`:556-566`).
  - `/status` `plates` is an object, not a list:
    `{"current_plate": 0, "plates": [{"index", "name", "objects", "sliced"}]}`
    (`:326-341`, live probe 2026-12-01).
  - `/status` `presets` holds only the selected names: `printer`, `process`, `filaments`
    (`:345-351`). No route lists the other presets (routes `:1229-1272`). A 404
    `unknown_preset` body has `error.close_matches` (`:921-938`).
  - `POST /overrides` takes the overrides as the top-level JSON object: each key is a
    setting (`:1030-1075`). The fork replies first and applies the change later with
    `CallAfter` (`:1069-1080`). An apply failure shows only in `/status`
    `override_error`.
  - `POST /slice`: a missing `plate` is `-1`, the current plate (`:1108-1111`). The reply is
    `{"started": true, "plate": <index used>}` (`:1129`). `body.value("plate", -1)`
    (`:1264`) throws on `null`, and dispatch maps it to 400 `bad_request` (`:1376-1380`).
  - A job (`slice`, `export`) has `state` (`idle`, `running`, `done`, `failed`),
    `message`, `percent`, `plate`, `started` (epoch seconds, mandalore clock), `path`, and
    `result` when done (`:438-447`). The export `result` is `{path, size}` (`:648`).
    `JobState.start` sets `started` for both jobs (`:450-458`, `:1173-1176`).
  - The fork's own limits: slice 1800 s, export 120 s (`:483-484`), action timer 30 s
    (504 `unresponsive`). After a 504 the action stays in the GUI queue and can still run
    later (`run_on_gui`, `:106-120`; message at `:112-113`).
  - `project_3mf_safe` (`:743-783`) checks a 3MF before a load. It refuses a non-empty
    `post_process` string, or a list with a non-empty string. It refuses a config that it
    cannot read or that is not JSON. A 3MF with no config entry is safe.
  - The model suffix list is at `:879-880`.
  - The error codes are in §Design, "Errors".
- **Smoke script** `scripts/automation_smoke.ps1` (fork) shows the working sequence: read
  the session file, wait for `ready` and `busy != modal`, load, select, slice, export.

## Design

### Path

```
gui_* tool (this box)
  ├─ ssh <host> <cmd command>            read LOCALAPPDATA and automation.json, mkdir, prune
  ├─ scp -r <local job> <host>:<jobs>/   models to the remote job folder
  ├─ ssh -N -L <socket>:127.0.0.1:<port> one tunnel for each tool call
  │     └─ HTTP over the Unix socket ──► fork /automation/v1/ (Bearer token)
  └─ scp <host>:<remote gcode> <local job>/   the exported G-code back
```

### Settings (`settings.py`)

| Variable | Default | Use |
|---|---|---|
| `CREALITYPRINT_GUI_HOST` | `mandalore` | The SSH host |
| `CREALITYPRINT_GUI_TIMEOUT_S` | `600` | Longest wait of `gui_slice` for the slice and the export together |
| `CREALITYPRINT_SSH` | `ssh` | The ssh binary; the tests name a fake |
| `CREALITYPRINT_SCP` | `scp` | The scp binary; the tests name a fake |

Each `ssh` and `scp` call gets `-o BatchMode=yes -o ConnectTimeout=5` and a subprocess
timeout (30 s for a command, `gui_timeout_s` for a copy). Each child process starts with
`stdin=DEVNULL` and its stdout to a pipe or `DEVNULL`, never to the MCP stdout. The local
job folder is the V1 `output` folder with the V1 `max_jobs`.

### Module `creality_mcp/gui.py`

One class `GuiClient(settings)`, built once in `build_server`. The constructor makes no
subprocess call and no network call. Public methods, one for each tool. All are blocking;
the server runs them with `anyio.to_thread.run_sync(..., abandon_on_cancel=True)`.

1. **Remote facts.** The first `gui_*` call runs `ssh <host> echo %LOCALAPPDATA%` to get
   the remote base. The client keeps a successful value for the life of the server. It
   does not keep a failure, so the next call tries again. The job root is
   `<base>\creality-mcp\jobs`. The data root is `<base>\creality-mcp\datadir`.
2. **Session.** `ssh <host> dir /s /b "<data root>\automation.json"` finds the file (the
   version folder name changes with the fork version). The client reads the first match
   with `ssh <host> type "<path>"`, and parses the JSON. A missing file gives
   "app not running, or `automation_api` is off". The token is never logged and never
   goes into a tool result or an error message.
3. **Tunnel.** For each tool call, the client starts
   `ssh -N -o ExitOnForwardFailure=yes -o StreamLocalBindUnlink=yes -L <sock>:127.0.0.1:<port> <host>`,
   with `<sock>` in a new `0700` temp folder. `<port>` comes from `automation.json`. The
   client waits up to 10 s for the socket file. It kills the ssh process and removes the
   folder in a `finally`.
4. **HTTP.** `http.client.HTTPConnection` subclass that connects to the Unix socket. Each
   request sends `Host: 127.0.0.1`, `Authorization: Bearer <token>`, and for a `POST`
   `Content-Type: application/json` and a `Content-Length`. No `Origin` header. Socket
   timeout 40 s (the fork's 30 s timer plus margin). A response that is not JSON, or a
   JSON without the expected keys, gives a `GuiError` with a short message.
5. **Liveness.** The first call through the tunnel is `GET /status`. The session is live
   when it answers 200 and its `app_version` equals the session file `version`. These
   results give "app not running (stale `automation.json`)":
   - `ConnectionRefusedError`, `http.client.RemoteDisconnected`, `ConnectionResetError`,
     or an empty response. Through `ssh -L` the local connect succeeds; when nothing
     listens on the remote port, ssh closes the channel and the client gets
     `RemoteDisconnected` (probe against mandalore, 2026-12-01).
   - A 401.
   - Another version.
6. **Errors.** A fork error body `{"error": {"code", "message"}}` becomes
   `GuiError("<code>: <message>")`. For `unknown_preset` the text also gets
   `close: a, b, c` from `error.close_matches`. The server turns `GuiError` into a
   `ToolError`, as `_tool_errors` does for `SliceError`. The codes at `2041512c`:
   `unauthorized`, `forbidden`, `bad_request`, `not_found`, `unresponsive`, `busy`,
   `modal`, `unsaved_changes`, `unsaved_preset`, `unknown_preset`, `preset_not_selected`,
   `preset_mismatch`, `refused_key`, `unknown_key`, `bad_value`, `bad_path`,
   `post_process`, `empty_plate`, `slice_not_started`, `not_sliced`, `file_in_use`,
   `export_not_started`, `internal`. `modal`, `unsaved_changes` and `unsaved_preset` get
   the extra words "Ask TS to close the dialog / save or discard the change." No tool
   retries a `POST`.
7. **Lock.** One `threading.Lock` in the client. A second write call (`gui_load_models`,
   `gui_select_presets`, `gui_set_overrides`, `gui_slice`) waits for it. `gui_status` does
   not take the lock: it only reads, and it opens its own tunnel. So a status call during
   a slice answers at once and shows the slice progress.
8. **Cancel.** Each write call has a `GuiHandle`, as `SliceHandle` in V1. Its `cancel()`
   kills the tunnel ssh and a running `scp`. The abandoned thread then fails on the
   closed socket or the killed child, and releases the lock in a `finally`.

### Tools (`server.py`)

| Tool | Input | Does | Output |
|---|---|---|---|
| `gui_status` | none | session, tunnel, `GET /status` | the `/status` JSON plus `reachable: true`; else `{reachable: false, reason}` (no `ToolError`) |
| `gui_load_models` | `models: list[str]` (paths on this box), `new_project: bool = False` | checks, copies, `POST /models` | the fork's plates and objects, and `job_dir` |
| `gui_select_presets` | `printer?`, `process?`, `filaments?: list[str]` | `POST /presets` | the selected presets |
| `gui_set_overrides` | `overrides: dict[str, str \| int \| float \| bool]` | local `is_blocked_key` check, `POST /overrides` with the dict as the body | the changed keys with `old` and `new` |
| `gui_slice` | `plate: int \| None = None` (0-based, as the fork; default the current plate) | see below | the V1 `SliceResult` |

Annotations: two new constants in `server.py`.
`_GUI_READ = ToolAnnotations(read_only_hint=True, open_world_hint=True)` is for
`gui_status`.
`_GUI_WRITE = ToolAnnotations(read_only_hint=False, destructive_hint=False, open_world_hint=True)`
is for the other four. All five reach another machine. `TOOL_NAMES` gets the five new
names.

`INSTRUCTIONS` gets these lines:

- The `gui_*` tools work in TS's open CrealityPrint window on mandalore. Call `gui_status`
  first.
- `gui_status` shows the presets selected in the window. To choose another preset, call
  `gui_select_presets`. An unknown name gives the close matches.
- `list_presets` names come from the 7.3.0 AppImage and can differ from the window
  (parent spec, risk "version distance").

The `gui_set_overrides` description says that the window applies the change after the
reply, and that `gui_slice` reports an apply failure.

**`gui_load_models`:**

1. Each path: exists, is a file, suffix in `.stl .obj .3mf .step .stp` (the fork's list,
   `AutomationApi.cpp:879-880`), no NUL. Not empty.
2. A `.3mf`: the check is the same as the fork's `project_3mf_safe`. The tool refuses:
   - a zip that does not open;
   - a `Metadata/project_settings.config` that it cannot read, or that is not a JSON
     object;
   - a `post_process` that is a non-empty string, or a list with a non-empty string.

   It accepts a 3MF with no config entry, and a `post_process` of `[]` or `[""]`. A refusal
   uses the parent spec ruling words.
3. `new_job_dir(settings.output, max_jobs)`; copy the models into it (file names kept;
   two models with one name get a refusal, not a rename).
4. Prune the remote job root (see "Remote prune").
5. `scp -r <local job> <host>:<jobs>/`.
6. `POST /models {paths: [<jobs>\<job>\<name>, ...], new_project}`.

**Remote prune:** `ssh <host> dir /b /ad "<jobs>"`, then `rmdir /s /q "<jobs>\<name>"` for
the oldest names that match `JOB_NAME` beyond `max_jobs - 1`. Other names (`smoke`,
`spike`) are never touched. The tool logs a prune failure and goes on.

**`gui_slice`:**

1. `GET /status`. When `override_error` is not empty, refuse with
   `GuiError("override failed: <override_error>")` before any `POST`. Then `GET /slice`
   and `GET /export`: keep their `started` values.
2. `POST /slice`. When `plate` is `None`, the body is `{}`; else it is `{"plate": plate}`.
   The client never sends `"plate": null`. The resolved index `n` is the reply `plate`.
   Poll `GET /slice` each second until `done` or `failed`. `failed` gives
   `GuiError("slice failed: <message>")`.
3. **A 504 on `POST /slice`.** The action can still run in the window, so a 504 is not a
   "did not start". The tool polls `GET /slice` each second until `started` differs from
   the step 1 value. It then takes `n` from `GET /slice` `plate` and goes on with step 2.
   At the deadline (step 8) it gives a `GuiError`. The text says that the slice did not
   start yet and can still start. Claude calls `gui_status` before a retry.
4. A new local job folder. The remote prune runs, then `ssh <host> mkdir "<jobs>\<job>"`.
5. `POST /export {plate: n, path: <jobs>\<job>\plate_<n+1>.gcode}`. Poll `GET /export`
   until `done` or `failed`. The tool handles a 504 as in step 3, with the export `started`.
6. `scp <host>:<path> <local job>/plate_<n+1>.gcode`. Check its size against the export
   `result.size`.
7. `parse_gcode(local, plate=n+1)`. `used` comes from `used_from_gcode`, plus
   `overrides: {}`. The window's changed keys are in `gui_set_overrides` results, not in
   the G-code. Return `SliceResult(job_dir, [stats], used, missing_stats)`.
8. One deadline of `gui_timeout_s` covers steps 2 to 6. At the deadline the tool says the
   slice or export can still run in the window.
9. A cancel kills the tunnel and a running `scp` (`GuiHandle`). The slice in the window
   goes on, because the tool cannot stop it. The next `gui_status` shows it.

Plate numbers: the fork counts from 0; V1 and `PlateStats.plate` count from 1. `gui_slice`
takes the fork's 0-based index. Claude reads it from `gui_status`
`plates.plates[].index`, and the current plate from `plates.current_plate`. The result's
`plate` is `n + 1`, as in V1. The tool description says this.

### README

A `## Window tools (V1.5)` section has:

- what the five tools do;
- the mandalore and fork prerequisites (fork build with `--datadir`,
  `"automation_api": true`);
- two example prompts;
- the limits (no print, no project save, TS closes dialogs).

The four new settings go in the `## Configuration` table, and the new section links to it.
The `Limits (V1)` section stays.

## Tests

Unit, `tests/test_gui.py`, no mandalore. Fixtures:

- `tests/fixtures/fake_ssh.py`: a fake `ssh`.
  - With `-L <sock>:127.0.0.1:<port>` it opens the Unix socket and forwards each
    connection to the `<port>` of the `-L` argument, until killed. When nothing listens
    on that port, it accepts the connection and then closes it, as the real ssh does.
  - With a command it answers `echo %LOCALAPPDATA%`, `dir /s /b`, `type`, `dir /b /ad`,
    `rmdir` and `mkdir` from a temp folder that stands for mandalore (env
    `FAKE_REMOTE_ROOT`).
  - Env `FAKE_SSH_FAIL=1` gives exit 255 ("host down").
  - It prints a line to stdout by default.
- `tests/fixtures/fake_scp.py`: copies between the local path and the fake remote root.
  It prints a line to stdout by default.
- A fake fork: a `http.server.ThreadingHTTPServer` on `127.0.0.1:0` in a thread, with a
  route table the test sets. The test writes its port into the fake `automation.json`.
  Its `/status` uses the `2041512c` shape (`plates` as `{current_plate, plates: [...]}`).

Cases (each asserts the tool output or the `ToolError` text):

1. `gui_status`: reachable, with the `/status` JSON.
2. `gui_status`: host down → `reachable: false`, reason names the host.
3. `gui_status`: no `automation.json` → `reachable: false`, "app not running".
4. `gui_status`: stale file (nothing listens on the port; the fake ssh accepts and closes)
   → `reachable: false`, "stale".
5. 401 from the fork → "stale"; the token is not in the reason.
6. Version mismatch → "stale".
7. 409 `modal` on `POST /models` → `ToolError` with "Ask TS".
8. 409 `busy` on `POST /slice`.
9. 409 `unsaved_preset` on `POST /presets`.
10. 404 `unknown_preset` with `close_matches` → the `ToolError` text lists them.
11. `gui_set_overrides({"post_process": "x"})` and `{"printer_settings_id": "x"}` →
    refused before any HTTP call (the fake fork counts 0 requests).
12. `gui_set_overrides({"layer_height": 0.28})` → the fake fork got
    `{"layer_height": 0.28}` as the body.
13. `gui_load_models` with a 3MF:
    - `post_process` set → refused before `scp`;
    - `post_process` `[""]` → accepted;
    - no config entry → accepted;
    - a config that is not JSON → refused.
14. `gui_load_models`: the fake remote root has the models in the job folder, and
    `POST /models` got the Windows paths.
15. Remote prune: with `max_jobs=2` and three old job folders plus `smoke`, two old folders
    go, `smoke` stays. The same prune runs in `gui_slice`.
16. `gui_slice`: slice ends, export ends, the fake scp copies the G-code, the result has
    `job_dir`, `plates[0].plate == 1`, print time and filament from the fixture
    `tests/fixtures/gcode/creality_k2.gcode`.
17. `gui_slice()` with no `plate`: the `POST /slice` body has no `plate` key. The fake fork
    replies `plate: 1`. The export path ends in `plate_2.gcode` and the result plate is 2.
18. `gui_slice`: slice `failed` → `ToolError` with the fork's message.
19. `gui_slice`: `override_error` set in `/status` → `ToolError` "override failed", and
    the fake fork got no `POST /slice`.
20. `gui_slice`: 504 on `POST /slice`. The fake fork sets a new `started` only after 3
    polls → the tool polls on and ends.
21. `gui_slice`: 504 on `POST /slice`, and `started` never changes → at the deadline a
    `ToolError` that says the slice did not start yet and can still start.
22. `gui_slice`: 504 on `POST /export`, with the same two cases as 20 and 21.
23. `gui_slice`: deadline → `ToolError` that says the slice can still run in the window.
24. Cancel `gui_slice` while it polls, then call `gui_status` and `gui_select_presets`.
    Both answer within 5 s.
25. `gui_status` while `gui_slice` polls answers within 5 s.
26. The tunnel ssh process is gone after each tool call, also after an error (the
    `reaper` fixture plus a pid check).
27. Nothing reaches fd 1: with pytest `capfd`, `out == ""` after `gui_load_models` and
    `gui_slice` (the fakes print to stdout, so a client that does not redirect child
    stdout fails).
28. `build_server` with `CREALITYPRINT_SSH` set to a missing binary: the tools list, and a
    V1 tool call works.
29. `tests/test_server.py:46` passes with the new `TOOL_NAMES`; the V1 tests pass
    unchanged. `tests/test_overrides.py` passes after the `is_blocked_key` extraction.

Integration, `tests/test_gui_integration.py`, marker `gui` (registered in
`pyproject.toml`), it runs only with `pytest -m gui` (D7). It also has the AppImage `skipif` from
`tests/test_integration.py`, because it compares with a V1 `run_slice`.

The test loads `tests/fixtures/cube.stl` with `new_project: true`. It selects the printer
`Creality K2 Plus 0.4 nozzle`. It selects the process
`0.20mm Standard @Creality K2 Plus 0.4 nozzle` and the printer's default filament. It sets
`layer_height` 0.28 and slices plate 0. It compares print time and filament grams with a V1
`run_slice` of the same input. They agree within 10 %. The fork is upstream `master` and
the AppImage is 7.3.0, so exact equality is not expected.

It skips when `gui_status` is not reachable. On 409 `unsaved_changes` it stops with a skip,
not a fail, because no test discards TS's work. On 2026-12-01 the window is `dirty: true`,
so the test skips until TS saves. That skip is correct, not a fault.

Gates: `uv run python -m pytest -q` and `uv run ruff check .` green, with exact counts in
the record.

## Risks

- **Windows path forms in `scp`.** OpenSSH 10 `scp` uses SFTP. The Windows server accepts
  `C:/Users/...` and `/C:/Users/...`; which form works is not yet checked. The build checks
  it on mandalore with one copy of `cube.stl` into `jobs\` before it writes the code.
- **`cmd.exe` quoting.** Paths with spaces (`Creality Print\7.3 Alpha`) go in double
  quotes, and the client refuses a path with `"`, `%`, `&`, `|`, `^`, `<` or `>` before it
  builds a command. The tool makes the local job names. Model file names reach the remote
  side only through `scp`, never through `cmd`.
- **A slow tunnel start.** One SSH login takes about 1 s over Tailscale. `gui_slice` makes
  about 7 SSH or scp connections. That is acceptable for a slice that takes more time.
- **The fork moves.** A rebase can change a JSON key. The unit tests pin the keys of
  `2041512c`; the integration test catches a change on the real fork.
- **TS's window changes.** `gui_load_models` with `new_project: false` adds models to TS's
  open project. That is the parent-spec scope; the tool description says it.
- **The remote prune and the loaded models.** The prune can delete the remote folder of
  models that the window has loaded. The window keeps its own copy of a loaded model, so
  the project stays as it is.
- **The integration test acts in TS's window.** It runs only with `pytest -m gui` (D7).

## Rollout and rollback

- Rollout: merge to `main` (`RELEASE_TARGET`); the server runs from this checkout, so the
  next start of Claude Code has the tools. mandalore needs no setting change. The
  fork must run with `"automation_api": true`.
- Rollback: `git revert` of the item commits. The V1 tools do not depend on `gui.py`. On
  mandalore: `setapi.ps1 false`, or close the fork.

## Decisions

Decided by the spec (no ask):

- Ruling: the HTTP client is `http.client` over a Unix socket, not `httpx2` — `httpx2`
  comes only with `mcp` — cost if wrong: one class.
- Ruling: `_used_from_gcode` becomes public `used_from_gcode`, with all four call sites in
  one commit — a second module needs it — cost if wrong: one rename.
- Ruling: `gui.py` checks model paths itself, not with `_check_models` — the rules differ
  — cost if wrong: a merge of two short checks.
- Ruling: write calls share one lock; `gui_status` takes none — writes race; a read must
  answer during a slice — cost if wrong: one SSH login.
- Ruling: a `GuiHandle` kills the tunnel and `scp` on a cancel — else the lock stays held
  up to `gui_timeout_s` — cost if wrong: one small class.
- Ruling: the `GuiClient` constructor makes no subprocess call — the V1 tools must work
  when mandalore is off — cost if wrong: one SSH call at first use.
- Ruling: the blocked-key rule moves to `is_blocked_key(key)` in `overrides.py` — one rule,
  one place — cost if wrong: one function.
- Ruling: the remote roots come from `%LOCALAPPDATA%`, and `dir /s /b` finds the session
  file — the version folder changes — cost if wrong: one fixed-path setting.
- Ruling: the integration test passes within 10 % for time and grams — fork and AppImage
  versions differ — cost if wrong: one number.
- Ruling: the tunnel's local end is a Unix socket in a `0700` folder — no other user and
  no port race — cost if wrong: one function.
- Ruling: one `ssh -L` tunnel for each tool call — no idle tunnel, and the fork port can
  change — cost if wrong: about 1 s for each call.
- Ruling: the 3MF check in `gui.py` matches `project_3mf_safe` — an unread file is not a
  checked file — cost if wrong: one refused 3MF.
- Ruling: liveness is the token on `GET /status`, with no `pid` check — the token is new at
  each start — cost if wrong: one `tasklist` call.
- Ruling: after a 504, `gui_slice` polls until `started` changes — the action can still
  run, and clocks differ — cost if wrong: a slow error.
- Ruling: the remote prune keeps `max_jobs` `JOB_NAME` folders, in load and slice — it
  touches only tool folders — cost if wrong: one more copy.

The version compare in liveness is a cheap guard only: every fork build reports
`7.0.0.0`. The parent spec §Auth gets one line about the `pid` check.

- Ruling: D7, the `gui` integration test runs only with `pytest -m gui`, and `addopts = "-m 'not gui'"` in `pyproject.toml` — TS «Go with recs», 2026-12-01, Open Items #9 Chat line — cost if wrong: one `addopts` line.
