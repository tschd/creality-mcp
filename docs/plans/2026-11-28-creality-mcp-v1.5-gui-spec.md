---
status: done
---

# creality-mcp V1.5: Claude drives the open CrealityPrint app

Open items #3 (spec), #8 (fork part, plan
`docs/plans/2026-11-30-8-v1.5-fork-automation-api-plan.md`) and #9 (`gui_*` tools). V1 spec: `docs/plans/2026-10-09-creality-mcp-v1-spec.md` (§V1.5 boundary).

## Goal

Claude works in the CrealityPrint window that TS has open on mandalore. Claude loads a
model, selects the printer, process and filament presets, changes settings, slices a
plate and reads the result. TS sees each step in the window and can continue by hand.

V1 stays as it is: headless slicing on this box, no window.

## Facts this spec stands on

Source references are in the fork `~/repos/crealityprint` at `59ae8cbb`. `master` equals
`upstream/master` (0 commits each way, 2026-11-28).

1. The app has an HTTP server. `MainFrame` starts it (`src/slic3r/GUI/MainFrame.cpp:249`).
   It listens on the loopback address only (`HttpServer.cpp:313-314`).
2. The port is 13666 (`HttpServer.hpp:21`). When the port is in use, the server tries the
   next 19 ports (`HttpServer.cpp:395-413`). Checked on mandalore 2026-11-28: the installed
   Creality Print 7.2 listens on `127.0.0.1:13666`. A fork build that runs at the same time
   gets 13667 or later.
3. A request handler gets only the URL (`HttpServer.hpp:96`, `HttpServer.cpp:218`). It does
   not get the method, the headers or the body.
4. The server cannot use a request body. `session::read_body` reads up to 1000 bytes and
   closes the session (`HttpServer.cpp:125-133`). Header names are stored as sent, with no
   trim (`HttpServer.cpp:35-46`), and `content_length()` reads only the lowercase name
   `content-length` (`:25`). So a request with a normal `Content-Length:` header takes the
   no-body path, and its body is never read.
5. One thread serves all requests: `http_server` runs `io_service.run()` alone
   (`HttpServer.cpp:426-430`). It also serves `/device_image`, `/proxy` and the video
   streams (`:157-167`). `HttpServer::stop()` joins it from the GUI thread (`:448-449`).
   The existing login handler calls the GUI through `wxGetApp().CallAfter`
   (`HttpServer.cpp:949`).
6. Several existing responses send `Access-Control-Allow-Origin: *`
   (`HttpServer.cpp:199`, `:511`, `:599`, `:762`). No route checks a token.
7. `Plater` has the calls V1.5 needs: `load_files` (`Plater.hpp:441-443`), `reslice`
   (`:582`), `select_plate` (`:810`), `is_background_process_slicing` (`:822`),
   `get_partplate_list` (`:807`). A plate gives its result with
   `PartPlate::get_slice_result()` (`PartPlate.hpp:505`). A slice ends with
   `EVT_PROCESS_COMPLETED` (`Plater.cpp:7128`).
8. Presets: `Tab::select_preset` (`Tab.hpp:355`), `PresetBundle::set_filament_preset`
   (`PresetBundle.hpp:311`).
9. `Plater::export_gcode(bool)` (`Plater.hpp:558`) opens a file dialog.
   `Plater::export_gcode_to_path(path, bool)` (`Plater.hpp:823`) is public and opens no
   file dialog. It exports the current plate only, it can open a warnings dialog, and the
   export runs in the background until `EVT_EXPORT_FINISHED` (`Plater.cpp:7130`).
10. On Windows the data root comes from `wxStandardPaths::GetUserDataDir()` with the app
    name `Creality` (`GUI_App.cpp:3565`, `:3576-3578`): `%APPDATA%\Creality`. Inside it the
    app uses `Creality Print\<data version>` (`src/libslic3r/utils.cpp:310-335`). The fork
    and the installed 7.2 have the same root. At start the fork runs a data migration from
    an older version folder into its own (`GUI_App.cpp:3585-3590`).
11. `--datadir <folder>` gives the app its own data root: `GUI_Init.cpp:98` sets it, and
    `GUI_App.cpp:3574` then skips the default root and the migration (`:3600-3602`:
    "Explicit --datadir ... never imports another installation"). Run 2026-11-29 on the
    fork build: the app wrote only into the `--datadir` folder (`Creality Print\7.3 Alpha\`),
    and the 4,436 files in `%APPDATA%\Creality` did not change (path, size and write time).
12. A `CallAfter` function can run while a modal dialog is open, because the dialog has its
    own event loop. The fork has a scan for an open modal dialog: `wxTopLevelWindows` with
    `dlg->IsModal() && dlg->IsShown()` (`GUI_App.cpp:5058-5070`).
13. `Tab::select_preset` asks in a modal dialog when the current preset has changes
    (`may_discard_current_dirty_preset`, `Tab.cpp:8283`), unless `force_select` is set.
14. The app config has `get_bool` and `set_bool` (`src/libslic3r/AppConfig.hpp:108`, `:157`).
15. mandalore, probe of 2026-11-28: SSH works from this box (`ssh mandalore`, Tailscale
    `100.70.233.55`). The toolchain of item 4 is in place (VS 2022 Build Tools `vcvars64.bat`,
    CMake, Strawberry Perl). The clone `C:\Users\tschd\Desktop\repos\CrealityPrint` and the
    folder `Desktop\repos` do not exist. The other repos are in `C:\Users\tschd\repos`.
16. Item 4 result (2026-10-13): VS 2022 Build Tools (MSVC 14.44 + `VC.ATL`), SDK
    10.0.22000, CMake 4.4.4 with `CMAKE_POLICY_VERSION_MINIMUM=3.5`. The deps took 14m40s
    and the slicer 14m40s: about 29 minutes for a clean build. Item 6 is open: the
    `install` step, the translations and the first look at the main window.

Spike results, 2026-11-30, fork build `f4889dbb` on mandalore (plan #8, task 2):

- Fact 4, holds: the new `/automation/` hook reads the method, the headers and a JSON body
  (`spike/echo`: `body_length` 7).
- Fact 5 and §Fork changes 2, holds: a `CallAfter` function from the `http_server` thread
  runs on the GUI thread, and its result comes back through the `io_service`
  (`spike/ping_gui`: 200).
- Fact 7, part: `load_files` from that function loads `cube.stl` onto plate 0, with no
  dialog. The slice: see the second part below.
- Fact 11, holds again: 4,436 files in `%APPDATA%\Creality`, 0 changed after the fork ran
  for 35 minutes with the API on.
- Fact 12, holds: with a modal dialog open, the scan says `modal: true`, and a `CallAfter`
  function still runs. The test dialog closes by itself.
- Guards, hold: an `Origin` header → 403, a `Host` that is not the loopback name → 403, a
  `POST` with no JSON content type → 400. A UNC path, a `\\?\` path, a path with `..`, a
  path outside the job root and a path through a junction → 400 each.
- A build of the fork takes 33 to 34 minutes at `/MP4`, also for a change in one file.

Spike results, 2026-11-30 (second part), same build, after TS completed the first-run page
of the fork (printer Creality K2 Plus 0.4 nozzle). No call sent anything to a printer:

- Fact 7, holds: `cube.stl` loads, `select_plate` + `reslice` ends in less than 3 s, and
  `get_slice_result()` has 5,758 moves and 682 s.
- Fact 8, holds for a name that exists: process and filament change, and change back
  (`selected_after`). **Fails for a name that does not exist:** `Tab::select_preset("0.16mm
  Optimal @Creality K2 Plus 0.4 nozzle")` returns true and selects `0.06mm Standard
  @Creality GS-03 0.2 nozzle`, a preset of another printer. See the ruling in §Decisions.
- Fact 9, holds: `export_gcode_to_path` writes 302,534 bytes with the K2 Plus preset ids
  in the G-code, with no file dialog and no warnings dialog (`modal` false after it).
- Fact 13, holds: after a 3MF with changed process keys loads, `dirty_before.process` is
  true, and the route does not select without `allow_dirty`.
- Risk "a loaded 3MF carries `post_process`", **holds as a risk**. The test 3MF has
  `post_process` in its project config and that key in `different_settings_to_system[0]`.
  It loads, and the export runs the script (the marker file has `ran <temp>\.gcode.pp`). A
  3MF without the key in that list loads the preset value instead
  (`PresetBundle.cpp:4041-4053`). See §Endpoints, `POST /models`.
- Fact 11, holds for the fork: 19 lines changed in `%APPDATA%\Creality\Creality Print\7.3`,
  all from the installed 7.2 (pid 36232 closed at 15:06, pid 69968 started at 15:07). No
  file holds a fork pid. The check is weaker than the first: 7.2 ran in the same window.
- A hard stop of the fork (`forkstop.ps1`) with models on the plate leaves a backup in
  `%LOCALAPPDATA%\Temp\crealityprint_model\<day>\<time>#<pid>#…`. The next start opens a
  restore dialog (`modal` true) that no script can close. Removing the folders of that pid
  before the start (`clearbackup.ps1 <pid>`) prevents it.

Facts 7 to 9 and 11 to 13 show that the code exists. They do not show that a call from the
HTTP thread works. The plan starts with a spike for each (§Build order, step 2).

## Scope

In:

- New endpoints in the fork, under `/automation/v1/`, off by default.
- New `gui_*` tools in the same MCP server (`creality_mcp/`). The V1 tools do not change.
- One mandalore, one app instance, one caller.

Out:

- Sending a print to a printer, and printer status.
- Saving or overwriting a project file of TS.
- Starting or closing the app. TS starts it.
- A pull request to `CrealityOfficial/CrealityPrint`.
- Linux or macOS builds of the fork.
- Screenshots of the window (possible later item).

Open question 1 asks TS to confirm this scope.

## Design

### Path

```
Claude Code (this box)
  └─ creality-mcp, stdio (this box)
       ├─ scp model files ──────────────► mandalore: %LOCALAPPDATA%\creality-mcp\jobs\<id>\
       └─ ssh -L <local>:127.0.0.1:<port> ► mandalore: fork CrealityPrint, /automation/v1/
                                               └─ CallAfter ► Plater, Tab, PresetBundle
```

The app keeps the loopback bind of fact 1. Nothing new listens on the network.

### Fork changes (branch `automation-api`, `master` stays a mirror)

Keep the diff to upstream small: new files hold the logic, and existing files get short
hooks.

1. **`HttpServer.cpp`, session.** A URL that starts with `/automation/` goes to the new
   handler. The check is in `read_next_line`, before the `content_length() == 0` branch
   (`HttpServer.cpp:148`) and before the `OPTIONS` drop (`:150`). For these URLs only, the
   hook:
   - reads header names in lowercase and trims names and values (fact 4);
   - gives 411 for a `POST` with no length or a negative length, and 413 above 1 MB, before
     it allocates the body;
   - first takes the body bytes that `async_read_until` left in `buff`, then reads the rest;
   - passes the method, the headers and the body to the handler.
   All other URLs keep today's behaviour.
2. **New `src/slic3r/GUI/AutomationApi.{hpp,cpp}`.** Routes, the token check, JSON in and
   out. No route blocks the `http_server` thread (fact 5). A route starts its GUI work with
   `CallAfter`. The GUI function posts the response back with `io_service.post`. A
   `deadline_timer` sends 504 `unresponsive` after 30 s. The GUI function does nothing when
   `m_is_closing` is set (`GUI_App.hpp:282`). An action that timed out can still run later;
   the 504 body says so.
3. **Status snapshot.** The GUI thread keeps a snapshot of the state for `GET /status` and
   updates it after each action and each slicing event. A mutex guards it. `GET /status`
   reads the snapshot on the `http_server` thread and never waits for the GUI.
4. **Switch.** The app config key `automation_api` (default off), read with `get_bool`
   (fact 14). When it is off the app sends 404 for `/automation/` and behaves as upstream.
   TS sets it once in the fork build.
5. **Session file.** With the switch on, the app writes `automation.json` at start, in the
   data folder of the run (`data_dir()`: `<--datadir folder>\Creality Print\<version>\`,
   `src/libslic3r/utils.cpp:333`; plan audit 2026-11-30):
   `{"port", "token", "pid", "version"}`. It writes a temp file and renames it. The token
   is 32 random bytes, new at each start, and the app never logs it. The file has the
   access rights of the user's data folder. The app deletes the file at exit.

### Auth

- Each request needs `Authorization: Bearer <token>`. A wrong or missing token gives 401.
  The compare takes constant time.
- A request with an `Origin` header gives 403, and the routes send no CORS header. A web
  page in a browser on mandalore can reach `127.0.0.1` (fact 6), but it cannot set the
  `Authorization` header across origins.
- The MCP server reads `automation.json` over SSH. So the SSH key is the one secret, as
  today. After a crash the file can be stale: the client checks that `pid` runs and that
  `GET /status` answers with the same `version`, else it reports "app not running".

### Endpoints

All bodies are JSON. Errors are `{"error": {"code", "message"}}`.

| Route | Does | Returns |
|---|---|---|
| `GET /status` | nothing | app version, project name, `dirty`, `busy` (`idle`/`slicing`/`exporting`/`modal`), selected printer, process and filaments, plates with their objects, the `slice` and `export` jobs, `override_error` (the last deferred override apply that failed) |
| `POST /models` `{paths[], new_project}` | `load_files`; with `new_project` first a new project | the plates and objects after the load |
| `POST /presets` `{printer?, process?, filaments?[]}` | selects each named preset | the selected presets after the change |
| `POST /overrides` `{key: value}` | sets process settings in the open process preset (it shows as changed, not saved) | the changed keys with old and new values |
| `POST /slice` `{plate?}` | `select_plate` + `reslice`; returns at once | `{"started": true}` |
| `GET /slice` | nothing | `{state, percent, message}`; when done, the plate stats |
| `POST /export` `{plate, path}` | `select_plate`, then `export_gcode_to_path` (fact 9); returns at once | `{"started": true}` |
| `GET /export` | nothing | `{state}`; when done, the path and size |

- **Busy.** Each `POST` first runs the modal scan of fact 12 on the GUI thread. An open
  modal dialog gives 409 `modal`; a running slice or export gives 409 `busy`. Without the
  scan a route would change the plater under an open dialog. A native dialog that the scan
  cannot see ends in the 504 `unresponsive` of the timer. `GET /status` always answers
  (§Fork changes 3).
- **Unsaved work.** `POST /models` with `new_project: true` gives 409 `unsaved_changes`
  when the project is dirty. `POST /presets` gives 409 `unsaved_preset` when the current
  preset has changes (fact 13); it never sets `force_select`. Claude then asks TS. No route
  discards work.
- **Paths.** `POST /models` and `POST /export` accept only paths inside
  `%LOCALAPPDATA%\creality-mcp\jobs\`. The check makes the path canonical
  (`fs::weakly_canonical`) and compares its parts with the job root, without case. It
  refuses `..`, UNC and `\\?\` paths, and a junction or symlink in the path. `/export`
  needs the extension `.gcode` and an existing parent folder.
- **Preset names.** An unknown name gives 404 with close matches. Before `select_preset`,
  the route finds the name in the preset collection, visible and compatible with the
  selected printer. After the call, it compares the selection with the name. A difference
  gives 500 `preset_mismatch`. `Tab::select_preset` alone selects another
  preset for an unknown name (spike 2026-11-30).
- **3MF with a script.** `POST /models` opens each `.3mf` before `load_files` and refuses
  it with 400 `post_process` when `Metadata/project_settings.config` has a non-empty
  `post_process`, whatever `different_settings_to_system` says. The GUI export runs that
  script (spike 2026-11-30). `gui.py` checks the same before the `scp`. The file check can
  miss a script (another entry name, an embedded preset), so `POST /slice` and
  `POST /export` also give 409 `post_process` when the active config has a script.
  `POST /models` accepts only `.stl`, `.obj`, `.3mf`, `.step` and `.stp`.
- **OBJ names.** The OBJ loader calls `exists()` on each `mtllib` and `map_Kd` name
  (`OBJ.cpp:61`, `:352-356`), so a UNC name makes Windows contact that server. `POST /models`
  parses each `.obj` with the loader's own parser and refuses (400) a material or texture
  name that is absolute, has a colon or `..`, exists in the app's folder, or fails the
  path check.
- **Old results.** A model, preset or override change resets the `slice` and `export` jobs
  to `idle`. `/export` deletes an old file at the path first, and gives 409
  `export_not_started` when the window schedules no export. After a 504, `gui.py` compares
  the job's `started` with its request time.
- **One filament slot.** `POST /presets` also selects the filament in the filament tab when
  the project is not multi-filament: `full_config()` reads the tab there, not
  `filament_presets[0]` (`PresetBundle.cpp:3530`).
- **Refused keys.** `/overrides` refuses what V1 refuses (`creality_mcp/overrides.py:38`):
  `post_process`, `filename_format`, the preset metadata keys and each key that ends in
  `_settings_id`. `gui.py` refuses them with the V1 `BLOCKED_KEYS`, and the C++ route
  refuses them too, because the GUI export runs `post_process` scripts
  (`BackgroundSlicingProcess.cpp:1107`).

### MCP tools

| Tool | Input | Output |
|---|---|---|
| `gui_status` | none | `/status`, plus `reachable` and the reason when it is not |
| `gui_load_models` | `models[]` (paths on this box), `new_project?` | plates and objects |
| `gui_select_presets` | `printer?`, `process?`, `filaments?[]` | the selected presets |
| `gui_set_overrides` | `overrides{}` | changed keys |
| `gui_slice` | `plate?` | the V1 result: `job_dir`, `plates[]`, `used` and `missing_stats`, so the same prompts work |

`gui_slice` starts the slice, polls `GET /slice`, starts the export, polls `GET /export`,
copies the G-code to the job folder on this box and parses it with `gcode.py`. So the stats come from the same parser as
V1, and `read_gcode_summary` works on the copy.

New module `creality_mcp/gui.py`: the SSH tunnel, `scp`, the HTTP client. New settings
`CREALITYPRINT_GUI_HOST` (default `mandalore`), `CREALITYPRINT_GUI_TIMEOUT_S`, and
`CREALITYPRINT_SSH` and `CREALITYPRINT_SCP` (the binaries; the tests set them). The job
folder on mandalore keeps the newest jobs only, with the V1 `max_jobs` limit
(`settings.py`). Each SSH
and HTTP call has a timeout (`ConnectTimeout=5`), a logged error and a `ToolError` with a
short message. When mandalore is off or the app does not run, every `gui_*` tool says so
and the V1 tools still work.

## Tests

- Unit (this repo, no mandalore): `tests/test_gui.py` with a fake HTTP server, and fake
  `ssh` and `scp` scripts that the settings name, as `tests/test_slicer.py:31` does with
  `fake_slicer.py`. Cases: 401, 409 modal, 409 busy, 409 unsaved, a refused override key,
  unreachable host, missing and stale `automation.json`, a slice that ends, a slice that
  fails, a 504.
- Fork: no unit harness for the GUI. A smoke script (`scripts/automation_smoke.ps1` in the
  fork branch) calls each route against the running build and prints pass or fail for
  each. It also checks: no token → 401; `Origin` header → 403; switch off → 404; a body
  above 1 MB → 413; a path with `..`, a UNC path and a path outside the job root → 400;
  a `POST` while a modal dialog is open → 409 `modal`.
- Integration (marker `gui`, registered in `pyproject.toml`, skipped when `gui_status` is
  not reachable): load the cube,
  select K2 Plus 0.4 with `0.20mm Standard`, set `layer_height` 0.28, slice, and compare
  time and filament with the V1 slice of the same input.

## Build order

1. Item 6: a fork build on mandalore that shows its main window. The clone is new
   (`C:\Users\tschd\repos\CrealityPrint`, see §Decisions). Each start of the fork build
   uses `--datadir`, from the first start (fact 11, §Risks).
2. Spikes on the build, one for each of facts 7, 8, 9, 12 and 13: call it from a test
   route and look at the window. The first start also checks fact 11: the data folder of
   the installed app does not change. A fact that fails changes this spec before the plan.
3. Fork: session hook, `AutomationApi`, switch, session file, `/status`.
4. Fork: the other routes, then the smoke script.
5. This repo: `gui.py`, the tools, the unit tests, the integration test, README.

Steps 1 to 4 are done (2026-11-30): fork branch `automation-api` at `2041512c`, smoke 42 PASS,
0 FAIL, switch-off 2 PASS, 0 FAIL (plan #8). Step 5 is item #9, merged 2026-12-01 at `44fe3ec`.

## Rollout and rollback

- The fork build runs from its build folder, always with
  `--datadir C:\Users\tschd\AppData\Local\creality-mcp\datadir`. The installed Creality
  Print 7.2 stays.
- Rollback: set `automation_api` to `0`, or close the fork build and use the installed app.
  In this repo: `git revert` of the `gui_*` commits; the V1 tools do not depend on them.

## Risks

- **The fork build changes TS's real app data** (fact 10). A start without `--datadir`
  runs the migration in `%APPDATA%\Creality`, and the migration refuses to run while
  another `CrealityPrint.exe` runs (`DataDirectoryMigration.cpp:129-140`). So the fork
  build never starts without `--datadir`. The first start checks it (§Build order 2); when
  it does not hold, the work stops and this risk goes to TS.
- **A modal dialog is open.** `load_files` can ask a question (3MF version, several
  files). The modal scan reports it; no route closes a dialog. Claude tells TS.
- **A loaded 3MF carries `post_process`.** Checked 2026-11-30: the export runs the script.
  `POST /models` refuses a 3MF with that key (§Endpoints, "3MF with a script").
- **A hard stop leaves a restore dialog.** The next start shows it, and the API reports
  `modal`. Test scripts remove the backup folders of the stopped pid before a start;
  Claude never stops TS's app (ruling of 2026-11-29).
- **Upstream moves.** The branch rebases on each upstream release. Small hooks in
  `HttpServer.cpp` keep the conflicts short; a rebuild takes about 29 minutes.
- **A 29-minute build uses all cores of mandalore.** It is TS's workstation. A build
  starts only when TS says so.
- **Version distance.** The AppImage here is 7.3.0, the installed app on mandalore is 7.2,
  and the fork is upstream `master`. Preset names can differ; `gui_select_presets` reads
  the names from the running app, never from the V1 catalog.

## Decisions

- Ruling: SSH carries everything (a local forward for HTTP, `scp` for files); no
  `tailscale serve` and no new listening port — SSH to mandalore works today and is
  already authenticated, and the app keeps its loopback bind — cost if wrong: one module
  (`gui.py`) changes its transport.
- Ruling: the routes need a bearer token and refuse an `Origin` header — any local web
  page can reach the port (fact 6) — cost if wrong: none for a single caller.
- Ruling: `/automation/` gets its own handler with method, headers and body; the existing
  handler signature does not change — smaller conflicts on each upstream rebase (facts 3,
  4) — cost if wrong: a refactor inside two fork files.
- Ruling: the API is off by default behind `automation_api` — with the switch off the
  fork behaves as upstream — cost if wrong: one config line.
- Ruling: `gui_slice` takes its stats from the exported G-code with the V1 parser, not
  from the app's in-memory statistics — one parser, the same result shape as V1 — cost if
  wrong: one more route (`GET /slice` returns stats) and a second mapping.
- Ruling: new `gui_*` tools next to the V1 tools, in the same server — Claude chooses
  headless or window by tool name, and V1 keeps working when mandalore is off — cost if
  wrong: a rename before first use.

- Ruling: the fork clone on mandalore is `C:\Users\tschd\repos\CrealityPrint`, and the
  clean build runs in the night of 2026-11-28 — TS «yes clone it again to
  C:\Users\tschd\repos, build tonight», 2026-11-28, Open Items #6 answer line.
- Ruling: no route blocks the HTTP thread; responses come back through `io_service.post`
  with a timer — one thread serves all requests and the GUI joins it at exit (fact 5) —
  cost if wrong: none; a blocking wait is the simpler code this replaces.
- Ruling: the fork build always starts with `--datadir` — the installed app's data stays
  as it is (facts 10, 11) — cost if wrong: the fork build does not see TS's user presets
  until open question 2 is answered.

- Ruling: Claude gets five actions in the window: read the status, load models, select
  presets, change settings, slice; not send to a printer, save a project, close the app or
  take screenshots — TS «yes to all three», 2026-11-29, Open Items #3 Answer line.
- Ruling: the fork build runs next to the installed Creality Print 7.2, with its own
  `--datadir`, until V1.5 works — TS «yes to all three», 2026-11-29, Open Items #3 Answer
  line. The first start on 2026-11-29 left `%APPDATA%\Creality` as it was (fact 11).
- Ruling: `POST /presets` checks the name before `select_preset` and the selection after
  it — `select_preset` returns true and selects another printer's preset for an unknown
  name (spike 2026-11-30) — cost if wrong: one lookup and one compare per call.
- Ruling: `POST /models` refuses a 3MF with a non-empty `post_process` in its project
  config, in C++ and in `gui.py` — the GUI export runs it (spike 2026-11-30) — cost if
  wrong: TS strips the key from such a 3MF before loading it through Claude.

## Open questions

None. TS answered both on 2026-11-29 (see §Decisions).
