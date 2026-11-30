---
tags: [session, creality-mcp, 3d-printing, mcp]
date: 2026-11-29
version: 2026.11.30
---

# Session 2026-11-29 — fork build done, slice ends with server, V1.5 spec answered

## Headline

- The fork builds, installs and opens its window on mandalore; the installed 7.2 data did not change.
- Item 5 shipped: a supervisor process stops the slicer when the server dies or the client cancels.
- Item 7 is on a branch with a fix for a flaky test that item 5 brought to `main`.

## What ships

**Fork build on mandalore (item 6, closed)**

- The night build swapped: 24 parallel `cl` processes need about 30 GB, and the desktop apps (`llama-server` 27.6 GB committed, Lightroom, WebView2) hold most of the 31 GB.
- `C:\Users\tschd\repos\creality-build-fork.cmd` now takes `slicer` (skip `deps`) and sets `_CL_=/MP4`. The slicer step then took 60 min and ended with exit 0.
- `run_gettext.bat` made 22 `.mo` files. Microsoft's signed WebView2 standalone installer is in `package/runtime` (untracked), so `install` completes.
- The fork started with `--datadir` as an interactive scheduled task (`CrealityForkLook`). It shows its first-run page in WebView2. The 4,436 files in `%APPDATA%\Creality` did not change (V1.5 spec fact 11).
- The recipe is in `CLAUDE.md`.

**A slice ends with its server (item 5, merged `b9de3f0`)**

- `creality_mcp/supervise.py` (new) holds the slicer and kills its process group when the pipe from the server closes.
- `SliceHandle` in `creality_mcp/slicer.py` lets `slice_model` in `creality_mcp/server.py` kill the slice on a cancel or on stdin EOF.
- Tests: 81 to 101 passed; the new lifecycle tests failed on the old code first. The 10 real-slicer tests passed through the supervisor.

**Item 7 (branch `build/7-log-slice-kill`, merge pending)**

- Log lines when the supervisor or the server kills a slice (`supervise.py`, `server.py`), and a comment on the early `detach()` in `slicer.py`.
- `fa8c929`: `test_timeout_kills_slicer` now polls with `wait_gone`. On `main` it failed in about 2 of 5 runs, because the group SIGKILL reaches the slicer after `proc.wait()` reaps the supervisor.

**V1.5 spec (item 3, closed)**

- TS answered both questions: five actions in the window, and the fork beside 7.2 with its own `--datadir`. The answers are rulings in the spec (`df0e37b`).

## Key technical decisions

1. Cap the compile parallelism with `_CL_=/MP4`, not by closing apps on mandalore: the apps are TS's, and `/MP8` still swapped.
2. Fetch the signed WebView2 installer and do not patch the fork's `install` rules: the upstream recipe stays unchanged, and the runtime is already on mandalore.
3. Start a GUI on mandalore as an interactive scheduled task: a process from SSH runs in session 0. Capture only its window with `PrintWindow`: a full-desktop screenshot shows TS's other windows.
4. Fix the flaky test, not the code: the spec allows 2 s for the kill, and the old test checked at once.
5. Release version `2026.11.30` (UTC date), not the plan's `2026.11.29.2`: the release rule sets the version from the UTC date of the heading.

## Commits

- `f3e5d65` docs: fork build on mandalore done (open item 6)
- `848734f` docs(plans): slice-ends-with-server spec (open item #5)
- `ae95919` docs(plans): slice-ends-with-server plan, audited (open item #5)
- `1070055`, `de05fdc`, `03ca53e`, `88283e4`, `af64fb8`: item 5 tests and code
- `b9de3f0` Merge build/5-slice-ends-with-server
- `c7c1a90` docs(plans): slice-ends-with-server spec and plan done (open item #5)
- `df0e37b` docs(plans): V1.5 GUI spec answered (open item #3)
- Branch `build/7-log-slice-kill`: `fa8c929`, `606eb76`, `8ecf4e2` (not merged)

## Lessons

- A build host that is also a desktop needs its parallelism set from free RAM, not from the core count. Read the commit charge and the paging rate before you blame the build.
- After a change to the process tree, re-run the suite several times. One green run hid a test that failed in 2 of 5 runs.
- `item.py close` adds a second `## <date>` heading when the date section exists. Merge the headings by hand until tsd-skills fixes it.

## Open Items for Next Session

_(snapshot as of close — canonical list lives in the Open Items note)_

1. **#7 Log the kill of a slice.** On `build/7-log-slice-kill`, merge pending; 102 passed, 0 failed.
   Resume: `git merge --no-ff build/7-log-slice-kill`
2. **#8 Build V1.5 from the spec.** It waits for TS: split it into a fork item and a creality-mcp item first?
