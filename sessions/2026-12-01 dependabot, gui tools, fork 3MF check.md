---
tags: [session, creality-mcp, 3d-printing, mcp]
date: 2026-12-01
version: 2026.12.01.3
---

# Session 2026-12-01 — dependabot, gui tools, fork 3MF check

## Headline

- Release 2026.12.01.2 carries #10, #9 and #11. No open items are left.
- The `gui_*` tools drive the fork window on mandalore. The window test runs only with `pytest -m gui`.
- Four security reviews found gaps in the 3MF `post_process` check. Both checks now fail closed.

## What ships

**#10 Dependabot (`0d81552`)**

- `mcp` 2.0.0 to 2.2.0 and `opentelemetry-api` 1.45.1 to 1.45.2 close the 10 alerts. GitHub shows 0 open alerts after the push.
- This bump replaces the Dependabot branch, which was on an old `main` and left the opentelemetry alert open. I closed PR #1 as superseded.

**#9 `gui_*` tools (merge `44fe3ec`)**

- New spec `docs/plans/2026-12-01-gui-tools-spec.md` (`done`), written and audited by `/build-item` (28 findings, all folded in).
- New `creality_mcp/gui.py`: an `ssh -L` tunnel to a Unix socket for each call, `scp`, `http.client`, 504 recovery and cancel.
- Five tools in `server.py`: `gui_status`, `gui_load_models`, `gui_select_presets`, `gui_set_overrides`, `gui_slice`. `gui_slice` returns the V1 result shape.
- Shared helpers: `is_blocked_key` in `overrides.py` and public `used_from_gcode` in `slicer.py`.
- Tests: 102 to 187 passed. A read-only `gui_status` reached the fork (7.0.0.0, idle).

**#11 3MF check (gui.py `21e8f32`, fork `5cf607b4`)**

- `gui.py` reads each zip entry with its name in lower case and forward slashes. It refuses a duplicate project config and decodes each settings entry as strict JSON, DTD-free XML or `key = value` lines.
- The fork uses the same rule in the new header `src/slic3r/GUI/AutomationZipCheck.hpp`. Its host test `scripts/automation_zipcheck_test.cpp` gives 21 refused, 6 ok, 13 real 3MF files ok.
- Fork build on mandalore: slicer exit 0 in 17 min. Smoke: 45 passed, 0 failed (3 new 3MF cases).

## Key technical decisions

1. The bump was made with `uv lock --upgrade-package` on a new branch, not by a merge of the Dependabot branch. That branch was on an old `main` and missed the transitive alert.
2. The `gui` integration test runs only with `pytest -m gui` (TS: "Go with recs"). A plain run, also by `/handoff` and `/preflight`, never acts in the fork window.
3. #11 was built in the session, not with `build.js`. The workflow runs its test command on this box, but the fork builds and runs its smoke test only on mandalore.
4. The fork check is a header with no wx and no boost, so `g++` on this box can test it. Its XML rule needs no parser: no real XML config names `post_process`, so any mention refuses.
5. The loader reads embedded presets by name prefix only (`bbs_3mf.cpp:2571-2583`). Both checks read each entry with such a prefix, whatever its suffix.

## Commits

- `0d81552` deps: mcp 2.0.0 -> 2.2.0, opentelemetry-api 1.45.1 -> 1.45.2 (#10)
- `267b8bf` docs(spec): V1 stack pin is mcp 2.2.0 (#10)
- `efcddf4` docs(plans): gui-tools spec (open item #9)
- `44fe3ec` Merge build/9-gui-tools: V1.5 gui_* tools (#9) — 12 commits: plan, 5 tasks, 2 review fixes, 3 security fixes
- `f6637bc` docs(plans): #9 done; V1.5 spec and gui-tools spec status done
- `21e8f32` Merge fix/11-gui-preset-prefix: 3MF check reads embedded-preset entries (#11)
- Fork `automation-api`: `93cfcd41` (3MF check fails closed), `5cf607b4` (embedded-preset prefix).

## Lessons

- A file check that reads one entry name has a parser differential: a loader can match without case, by prefix, or take another duplicate. Read every entry, normalise names, and fail closed when a decode of an entry fails.
- A security fix in one repo can have a twin in the other. The `gui.py` finding pointed at the fork check, and the fork finding pointed back at `gui.py`.
- TS does no work in the fork window; its unsaved changes come from Claude's tests. Memory `fork-window-is-claudes`.

## Open Items for Next Session

_(snapshot as of close — canonical list lives in [[Open Items]])_

No open items. The priority (#10) is met; the priority agent put a new proposal on the open-items page on 2026-11-30.

## Addendum 21:10 — CrealityPrint 7.3.3 (AFK close)

### Headline

- V1 slicing runs on CrealityPrint 7.3.3; the fork's 14 automation commits build on v7.3.3 and pass the smoke test (45 passed).
- The live check found a `gui_slice` bug from #9: it failed on a window with no slice yet. The fix waits on a merge (#12).

### What ships

- `a3dabbe`: the default app path holds the 7.3.3.6465 AppImage (`~/Applications/CrealityPrint`). The 7.3.0 copy is at `~/Applications/CrealityPrint-7.3.0`. Slicer tests 10 passed, suite 187 passed.
- Fork branch `automation-api-7.3.3` (`68392527`): the 14 commits applied to v7.3.3 with no conflict. The mandalore build ran `deps` (current, 3 min) and `slicer` (44 min, exit 0); smoke 45 passed, 0 failed.
- Live check from devrat with `GuiClient`: load `cube.stl` and slice gave G-code back (16m 8s, 11.72 g, 72 layers).
- `1aa0d55` on `fix/gui-slice-idle-started`: a job reply with no `started` key is a job that has not run (`gui.py` `_started`). The test fake now leaves out the key, as the fork does (`AutomationApi.cpp` `JobState::to_json`).
- Fork `master` fast-forwarded to upstream `eda82ef8`. Tag `automation-api-7.3.0` keeps the old tip `5cf607b4`. The build task `CrealityForkBuild` is back to `slicer` only.

### Key technical decisions

1. Ruling: build 7.3.3 in the existing mandalore clone, not a second clone — a second clone needs its own `deps` tree — a rebuild of `automation-api` restores the 7.3.0 exe.
2. The 7.3.3 `deps` changes are macOS and Linux-arm only, so the Windows `deps` stayed current. One FFmpeg "Cannot restore timestamp" line in `deps.log` is a regeneration fault, not a failed build.
3. The 3MF loader changes in 7.3.3 are `auto_drop`, layer sequence and skeleton density. They do not touch the config entries that the fork's 3MF check reads, so its rules stay valid.

### Commits

- `a3dabbe` slicer: move to CrealityPrint 7.3.3.6465 (on `main`)
- `1aa0d55` gui: a fork job with no 'started' key has not run (branch `fix/gui-slice-idle-started`, not merged)
- Fork: branch `automation-api-7.3.3` at `68392527`; tag `automation-api-7.3.0` at `5cf607b4`.

### Lessons

- A test fake that sends a field the real peer leaves out hides a bug. Build fakes from the real reply shape (here `JobState::to_json`), and run one live call before a release.
- This session's MCP connection listed only the 5 V1 tools, so the `gui_*` check ran through `GuiClient` directly. Reconnect with `/mcp` to use the window tools in chat.

### Open Items for Next Session

_(snapshot as of close — canonical list lives in [[Open Items]])_

12. **📦 Merge the gui_slice fix for a fresh window** — waits on TS; rec yes.
13. **Point fork branch automation-api at the 7.3.3 build** — waits on TS; rec yes.

Unapplied: the one-off mandalore scripts `startbuild733.ps1`, `check733.ps1`, `resettask.ps1` stay in `mcp8\` (dropped from the repo: one-off). The worktree `~/repos/crealityprint-733` holds branch `automation-api-7.3.3`; remove it after #13.
