---
tags: [session, creality-mcp, 3d-printing, mcp]
date: 2026-11-30
version: 2026.12.01
---

# Session 2026-11-30 — item 7 merged, V1.5 fork plan, hook and first spikes

## Headline

- Item 7 is merged and released. TS split the old item 8 into #8 (fork) and #9 (`gui_*` tools).
- The fork branch `automation-api` has the HTTP hook and the spike routes. It builds on mandalore, and the first spikes hold.
- The other spikes wait for TS: the fork shows its first-run page and has no K2 preset.

## What ships

**Item 7 (merged `15e6388`, closed)**

- The supervisor and the server log each kill of a slice. The merge also carries `fa8c929`, the fix of the flaky `test_timeout_kills_slicer`.
- Tests: 102 passed, 0 failed, in 4 runs after the merge.

**Item 8, plan (`docs/plans/2026-11-30-8-v1.5-fork-automation-api-plan.md`)**

- Five tasks: hook and spike routes, spikes, auth and `/status`, action routes, review. A fresh agent audited the draft against the fork code: 14 findings, all in the text.
- The spec has `status: building`, the new path of `automation.json` (`data_dir()`), and the spike results.

**Item 8, task 1 (fork `~/repos/crealityprint`, branch `automation-api`, pushed, `f4889dbb`)**

- `HttpServer.cpp`: `/automation/` URLs go to `session::read_automation()`, which reads the method, the headers and the body. `HttpServer::post()` gives a result back to the HTTP thread.
- New `AutomationApi.{hpp,cpp}`: the switch, `run_on_gui` with a 30 s timer, the modal scan, the job-root path check, and the spike routes.
- The diff in files that upstream owns is 85 lines.

**Item 8, task 2, first part (on the build of `f4889dbb`)**

| Check | Result |
|---|---|
| Hook reads method, headers, body (fact 4) | holds |
| `CallAfter` from the HTTP thread and back (fact 5) | holds |
| `load_files` loads `cube.stl` (fact 7, part) | holds, no dialog |
| `%APPDATA%\Creality` after 35 min (fact 11) | 4,436 files, 0 changed |
| Modal scan, call under a dialog (fact 12) | holds |
| `Origin`, wrong `Host`, no JSON content type | 403, 403, 400 |
| 8 bad paths (UNC, `\\?\`, `..`, junction, outside) | 400 each |
| Presets, slice, export, dirty preset (facts 7, 8, 9, 13) | not checked |

**Other**

- `CLAUDE.md`: the measured build time and the place of the work scripts on mandalore.
- `~/.claude/settings.json`: TS changed the default model from `fable` to `opus`.

## Key technical decisions

1. Item 8 runs in the session, not through `/build-item`. Its code is in the fork and builds on mandalore, and `/build-item` works in a worktree of this repo.
2. The spikes run through the real hook and the real dispatch. They then also prove the body read and the `CallAfter` path.
3. The GUI function holds only a `weak_ptr` to the pending reply. A `CallAfter` function that is still in the queue at exit is destroyed after the `io_service`, so it must not own a session or a timer.
4. The spike build got guards before the token of task 3: no `Origin` header, a loopback `Host`, a JSON content type, and the real path check. The security review of the first commit showed that a web page on mandalore could reach the routes.
5. The path check does its lexical checks before any file-system call. A UNC path that reaches the file system makes Windows contact the named server.
6. A route that opens a modal dialog and ends it by a timer replaces "TS at the window" for the modal checks.

## Commits

creality-mcp, `main`:

- `fa8c929`, `606eb76`, `8ecf4e2`: item 7 tests and code
- `15e6388` Merge build/7-log-slice-kill
- `60f3ff5` docs(plans): V1.5 fork plan, audited; spec to building
- `31dad6d` docs(plans): V1.5 spike results, first part

Fork `tschd/CrealityPrint`, branch `automation-api`:

- `5f75c74b` automation: session hook, dispatch and spike routes
- `5c682522` automation: refuse Origin, check Host and content type, real job-root path check
- `f4889dbb` automation: path check is lexical before any file-system call

## Lessons

- A build of the fork takes 33 to 34 minutes also for a change in one file. Read each call and its access level before the push; a compile error costs one full build.
- An idle MSBuild worker process is not a running build. Check the state of the task and the `cl` and `link` processes.
- A process that SSH sees has no window title, because SSH runs in session 0. Read the port and the window through the interactive task.
- Spike code on a loopback port needs its guards from the first commit. "The token comes in a later task" left the routes open to a web page.
- Give each helper script on mandalore a folder of its own from the first one. Four early scripts went to `C:\Users\tschd\` with no check for a file of the same name.

## Open Items for Next Session

_(snapshot as of close — canonical list lives in the Open Items note)_

1. **#8 ⏳TS Build the V1.5 fork part.** Task 1 and the first half of task 2 are done. Next: the other spikes, then task 3.
   Ask: Complete the first-run page in the fork window on mandalore (software mode, region, printer K2 Plus 0.4 nozzle, no login)? — recommend yes (the fork's data folder has only Default Printer)
   Resume: `ssh -o ConnectTimeout=5 mandalore "powershell -NoProfile -ExecutionPolicy Bypass -File repos\creality-build-logs\mcp8\state.ps1"`
   Detail: `docs/plans/2026-11-30-8-v1.5-fork-automation-api-plan.md`
2. **#9 Build the V1.5 creality-mcp part: the `gui_*` tools.** Not started.
   Blocked: 8
3. **#10 Review the Dependabot alerts and the open Dependabot branch.** GitHub reports 10 alerts on `main`.

State on mandalore at close: the fork runs (pid 65448, port 13667) with the API on and the spike routes in the build. To close it: `powershell -File repos\creality-build-logs\mcp8\forkstop.ps1`. The files `probe.ps1`, `startbuild.ps1`, `buildstat.ps1` and `ls.ps1` in `C:\Users\tschd\` are from this session.

## Addendum 23:45

### Headline

- #8 is done: the fork automation API passes smoke 42/42 and switch-off 2/2 at `2041512c` on mandalore.
- A fresh review and two automated security reviews found 1 must and 7 should defects; the fixes pass their tests.
- Nothing went to the printer: each run loaded, sliced and exported to local files only.

### What ships

- Fork `AutomationApi.cpp`: the task 3 and 4 routes, session file, snapshot and job states; spike routes removed.
- Fork review fixes (`688f2795`): `/presets` selects a filament in the filament tab on a one-slot project, because `full_config()` reads the tab there (`PresetBundle.cpp:3530`).
- `/export` deletes an old file first and checks the new `Plater::is_export_scheduled()`; an export that does not start gives 409 `export_not_started`.
- Model, preset and override changes reset the slice and export jobs. The deferred override apply and the process-completed handler catch exceptions, and `/status` has `override_error`.
- OBJ check (`c2fbf1ec`, `2041512c`): the loader's own parser reads each `mtllib` and `map_Kd` name; a UNC, absolute, `..`, app-folder or linked name gives 400.
- `path_in_job_root` walks the given path for links before `weakly_canonical`, which follows links.
- Smoke script: 42 cases, with the filament in the G-code, an export over an old file and three bad OBJ files.
- Records: plan #8 `done`; spec rules and build-order state; `CLAUDE.md` switch, smoke and build times; #8 closed, #9 unblocked.

### Key technical decisions

1. The OBJ check runs `ObjParser::objparse` and `mtlparse`, not a line reader. The loader also ends a line at a bare `\r`, so a separate reader could read other names.
2. `Plater::is_export_scheduled()` is a new public accessor (2 lines in upstream files, 96 in total). Only the GUI thread clears the export path, so the check right after the call is exact.
3. #9 handles a 504 on `/slice` or `/export`: `gui.py` compares the job's `started` with its request time. This keeps the "only the GUI thread writes the snapshot" rule.
4. Five nice findings stay open in the plan (body read before auth, no read deadline, 411/413 with the switch off, `debug/dialog` in release, `last_output_dir` change).

### Commits

creality-mcp `main`: `7a308a1`, `40c416a`, `4becf6e`, `f484796`, `43fbbf3`, `54fb334`, `a420412`, `febe735`, `986597f`, `b0d4702` (docs: spike results, rulings, smoke results, review, close of #8).

Fork `automation-api`:

- `44be24be`, `3719b784`, `d6f7fe46`, `a8b535b3`: tasks 3 and 4, the security fix, smoke script
- `5c0f62e9` an export ends at `EVT_PROCESS_COMPLETED`
- `496351ef` with the switch off, remove an old `automation.json`
- `688f2795` review fixes; `c2fbf1ec`, `2041512c` OBJ name and link checks

### Lessons

- `finalize_gcode()` sends no `EVT_EXPORT_FINISHED` for a non-Bambu printer; the end of the process is the end of the export.
- A check in front of a loader must use the loader's parser. A second parser reads other values for the same bytes, and the review found two gaps that way.
- The build time on mandalore depends on the load more than on the change: 13 to 52 min, also for `Plater.hpp`.

### Open Items for Next Session

_(snapshot as of close — canonical list lives in the Open Items note)_

1. **#9 Build the V1.5 creality-mcp part: the `gui_*` tools.** It is not blocked now; the fork API is done.
   Detail: `docs/plans/2026-11-28-creality-mcp-v1.5-gui-spec.md`
2. **#10 Review the Dependabot alerts and the open Dependabot branch.** GitHub reports 10 alerts on `main`.

State on mandalore at close: a fork window from the last smoke run is open (pid 49284); the API switch is on. To close it: `powershell -File repos\creality-build-logs\mcp8\forkstop.ps1`.
