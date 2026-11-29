---
date: 2026-11-28
status: building
---

# A slice ends with its server

Open item 5: "A slice outlives a killed server."

## Goal

When the server process ends for any reason during a slice, the slicer and its helper
processes end too. The limit is 2 seconds after the server is gone.

The server also ends its slice when its client goes away without a kill: stdin reaches EOF,
or the client cancels the request (see Decision 2).

## Non-goals

- No change to the tool surface, the settings or the result of a slice that completes. One
  error text changes: see Part A step 6.
- No cleanup of the job folder of a killed slice. `new_job_dir` prunes it later
  (`CREALITYPRINT_MAX_JOBS`).
- No fix for SIGINT. SIGINT stops the event loop of the server (`KeyboardInterrupt` in
  `asyncio/runners.py`), but the process stays until stdin closes (fact 5). This spec does
  not change that. Part B has one side effect on SIGINT: see Part B.
- No Windows support. V1.5 drives the GUI on mandalore and does not use `_execute`.
- No graceful stop of the slicer. The server uses SIGKILL today, and the slicer writes only
  into its job folder.

## Facts this spec stands on (probe, 2026-11-28)

The probe started the server from this checkout over stdio with `tests/fixtures/fake_slicer.py`
in `sleep` mode. It called `slice_model`, applied one of five events, and read
`/proc/<pid>/stat` of the slicer and of its helper. The audit of this spec ran each probe
again on the same day (HEAD `9eb8df2`) and got the same rows.

Current `main` (code as of `3fe3c3a`; HEAD `9eb8df2` changes only docs):

| Event | Server | Slicer | Helper |
|---|---|---|---|
| stdin EOF | still up after 8 s | alive | alive |
| SIGTERM | gone in 0.01 s | alive | alive |
| SIGKILL | gone in 0.01 s | alive | alive |
| SIGINT | still up after 8 s, does not answer | alive | alive |
| `notifications/cancelled` | stays up, answers `list_printers` | alive | alive |

1. SIGTERM and SIGKILL end the server at once, and the slicer runs on. This is the item.
2. On stdin EOF the server does not end. A thread dump shows the main thread in
   `threading._shutdown`. It waits for the anyio worker thread, which is in
   `proc.communicate` (`creality_mcp/slicer.py:209`).
3. `uv run` stays as the parent of the server (`pgrep`: `uv … run creality-mcp` → `python …
   creality-mcp`). `uv` holds no end of the stdio pipes. After a SIGKILL to `uv` the server
   lives on (still up after 2 s, stdin open). It gets EOF only when the client closes stdin,
   and then fact 2 applies. `uv` (0.13.4) forwards SIGTERM to the server: `uv` exits 143 and
   the server is gone in less than 1 s. `uv` does not end the server on SIGINT.
4. `anyio.to_thread.run_sync(..., abandon_on_cancel=True)` alone does not fix fact 2. The
   worker thread is not a daemon thread, so the interpreter still waits for it.
5. After SIGINT the server process stays, but its event loop is dead. Stderr holds a
   `KeyboardInterrupt` traceback, and a later `list_printers` gets no answer. The process
   exits (-2) when stdin closes. This is true for an idle server too.
6. A cancelled request does not stop its slicer on `main`: `creality_mcp/server.py:140` has
   no cancel path, and the row above shows the slicer alive.

Prototype of the design below (a copy of the package in the scratchpad, not in the repo):

| Event | Server | Slicer | Helper |
|---|---|---|---|
| stdin EOF | exit 0 in 0.21 s | gone | gone |
| SIGTERM | gone in 0.01 s | gone | gone |
| SIGKILL | gone in 0.01 s | gone | gone |
| SIGINT | stays up, does not answer (as on `main`) | gone in 0.01 s | gone |
| `notifications/cancelled` | stays up, answers `list_printers` | gone | gone |

7. The prototype kept the three unit paths: `ok` (750 s print time), `noresult`
   (`exit 254`), `sleep` (timeout after 2.0 s). The full suite on the prototype of the audit:
   81 passed, 0 failed, the 10 tests marked `slicer` among them.
8. The supervisor adds about 50 to 65 ms to each slice (20 runs of the probe: 1.9 ms direct,
   54.6 ms supervised; 20 runs of the audit: 3.6 ms direct, 63.8 ms supervised). A real cube
   slice takes about 1 s.

## What exists

- `creality_mcp/slicer.py:194` `_execute`: starts the slicer with `start_new_session=True`,
  waits with the timeout, and kills the process group on timeout and after each run.
- `creality_mcp/slicer.py:206-207`: a start that fails gives
  `SliceError("cannot start the slicer: <error>")`. No test covers this message.
- `creality_mcp/slicer.py:218` `_kill_group`: `os.killpg(pgid, SIGKILL)`. The design uses it
  again.
- `creality_mcp/slicer.py:229-231`: with no `result.json` the error text is
  `slicer failed with no result (exit <code>)`.
- `creality_mcp/server.py:140`: `slice_model` runs `run_slice` in `anyio.to_thread.run_sync`
  with no cancel path.
- `tests/test_slicer.py:116` `test_timeout_kills_slicer` and `:127` `_running`: the pattern
  for "process is gone" (reads `/proc/<pid>/stat`, accepts a zombie).
- `tests/test_slicer.py:34`: the fixture has `timeout_s=2`. `tests/test_server.py:19` has
  `timeout_s=5`.
- `tests/fixtures/fake_slicer.py` mode `sleep`: writes `pid` and `child_pid`, starts a helper
  in the same group, sleeps 30 s. The new tests use it as it is.
- `tests/test_integration.py:156` `test_stdio_smoke`: starts the server over stdio through
  `uv`. It needs the AppImage (mark `slicer`).
- Nothing handles the death of the server: no signal handler, no `atexit`, no
  `PR_SET_PDEATHSIG`, no watchdog (grep of `creality_mcp/`, `tests/`, `docs/`, `sessions/`).
- The V1 plan (`docs/plans/2026-10-09-creality-mcp-v1-plan.md:50-51`) asks for "no orphan
  process" only for the timeout and the segfault of the slicer.

## Design

Two parts. Part A covers a server that dies. Part B covers a server that must end or drop a
slice while it lives.

### Part A: a supervisor process holds the slicer

New module `creality_mcp/supervise.py` (about 35 lines, standard library only).

1. `_execute` makes a pipe with `os.pipe()`. The server keeps the write end and never writes
   to it.
2. `_execute` starts
   `[sys.executable, "-I", <path of supervise.py>, <read fd>, *argv]` with
   `pass_fds=(read_fd,)`. All other arguments stay: `cwd=job`, `stdin=DEVNULL`, the log file,
   `start_new_session=True`. The server closes its copy of the read end after the start.
3. The supervisor starts the slicer with `subprocess.Popen(argv)`. The slicer inherits the
   working directory, the log and the process group. `close_fds` keeps the pipe out of the
   slicer.
4. When `Popen(argv)` raises `OSError`, the supervisor prints one line
   `cannot start the slicer: <error>` to its stdout (the log) and exits with code 127.
   `_execute` reads the last line of `slicer.log` when the supervisor exits with 127. When
   that line starts with `cannot start the slicer: `, `_execute` raises `SliceError` with
   that line. The tool then returns the same message as today
   (`cannot start the slicer: [Errno 2] No such file or directory: ...`). A slicer that
   exits with 127 itself has no such last line, and its code goes on to `read_result` as
   today. The `except (OSError, ValueError)` branch in `_execute` stays: it covers a failed
   start of the supervisor.
5. A daemon thread in the supervisor reads the pipe. A read of 0 bytes means that no
   process holds a write end: the server is gone. The thread then calls
   `os.killpg(0, signal.SIGKILL)`, which kills the supervisor's own group: the slicer, its
   helpers and the supervisor.
6. The main thread of the supervisor waits for the slicer and exits with its exit code. A
   slicer that a signal `n` killed gives `128 + n`. So one error text changes: for a
   slicer that a signal killed, the message `slicer failed with no result (exit -n)` becomes
   `(exit 128+n)`. A segfault shows `exit 139`, not `exit -11`.
7. In the server, `proc` is now the supervisor. It leads the session, so
   `_kill_group(proc.pid)` still kills the whole group on timeout and after each run. The
   server closes the write end in a `finally` block after the run.

Why this works for every kind of death: the kernel closes the write end when the server
process ends, with or without a signal handler. SIGKILL, SIGTERM, a crash and `os._exit`
are the same case. The supervisor kills its own group, so the kernel cannot give a process ID
to another process between the check and the kill.

`-I` keeps the package folder off `sys.path` of the supervisor, and it keeps the working
directory (the job folder) and the `PYTHON*` variables out. Without it a file in the package
folder could shadow a standard-library module.

### Part B: the client can cancel a slice

1. New class `SliceHandle` in `slicer.py`: a lock, the group ID of the running slice and a
   `cancelled` flag. Methods: `attach(pgid)`, `detach()`, `cancel()`. `cancel()` sets the flag
   and kills the group when the handle holds one. `attach()` kills the group at once when the flag
   is already set. This closes the race "cancelled before the slicer started".
2. `run_slice(req, settings, catalog, handle=None)` passes the handle to `_execute`.
   `_execute` calls `handle.attach(proc.pid)` after the start. It calls `handle.detach()`
   as the first statement after `communicate` returns, and in the timeout branch as the first
   statement: detach, kill the group, `proc.wait()`. A `finally` block calls `detach()` again
   for the error paths (a second `detach()` does nothing).
   `communicate` reaps the supervisor before it returns, so a `cancel()` between the reap
   and the `detach()` can signal a group ID that is free. This window is a few
   microseconds, and a wrong kill also needs a wrap of the process IDs in that time. The
   last `_kill_group` at `slicer.py:214` has the same window today.
3. `slice_model` makes a `SliceHandle`, calls `run_sync(..., abandon_on_cancel=True)`, and on
   the anyio cancel exception calls `handle.cancel()` and raises the exception again.
4. After `cancel()` the worker thread returns from `communicate` in milliseconds, finds no
   `result.json`, and raises a `SliceError` that anyio drops. The interpreter can then end
   (fact 2).

Three events cancel the handler: stdin EOF (the server shuts down), `notifications/cancelled`
for the request, and SIGINT (the event loop stops, fact 5). Part B treats all three the same
way. After SIGINT the slicer and the helper are gone, and the server process stays and does
not answer, as on `main`.

### Files

| File | Change |
|---|---|
| `creality_mcp/supervise.py` | New: the supervisor. The `Popen` call needs `# noqa: S603 - argv comes from _execute`, as `slicer.py:198` has (`ruff` selects `S`; only `tests/**` has an ignore). |
| `creality_mcp/slicer.py` | `SliceHandle`; `_execute` starts the supervisor, holds the pipe, attaches the handle, maps the start failure; `run_slice` takes `handle`. |
| `creality_mcp/server.py` | `slice_model` cancels the handle. |
| `tests/helpers.py` | New: `_running` and the cleanup fixture. |
| `tests/test_supervise.py` | New. |
| `tests/test_slicer.py`, `tests/test_lifecycle.py` | New tests (below). |
| `README.md` | One sentence: a slice ends when the server ends or the client cancels the request. |

Keep `_execute` under the 80-line soft cap: move the start of the supervisor to a helper
`_start(argv, job, log) -> tuple[Popen, int]` if it grows past it.

## Tests

All new tests use the fake slicer. None needs the AppImage, so all run in the default
`uv run python -m pytest -q`. Each "gone" check uses `_running` and a poll of at most 2 s.
Move `_running` to `tests/helpers.py` and import it in the three files.

Timeout: tests 6, 7, 9 and 11 to 14 run with a slicer timeout of 30 s (`timeout_s=30` in a
separate fixture, `CREALITYPRINT_TIMEOUT_S=30` for a server subprocess). The existing fixture
has `timeout_s=2`, which equals the limit of the "gone" poll: with it the timeout kill makes
these tests pass without the new code. The fake slicer sleeps 30 s, so the poll of 2 s
always ends first.

Cleanup: each test that starts a `sleep` slicer uses one fixture with a finalizer. The
finalizer runs on pass and on fail. It sends SIGKILL to the recorded `pid` and `child_pid`,
to the group of the supervisor and to the server process. In test 14 it kills the process
group of `uv`. Without it a failed test or the negative control leaves processes alive for 30 s.

`tests/test_supervise.py` (the supervisor alone, started as `_execute` starts it):

1. `test_closed_pipe_kills_group`: start with `FAKE_MODE=sleep`, wait for `pid` and
   `child_pid`, close the write end. The supervisor, the slicer and the helper are gone.
2. `test_open_pipe_keeps_slicer` (negative control): the same start, wait 1 s with the write
   end open. All three run. The finalizer kills the group.
3. `test_passes_exit_code`: `FAKE_MODE=noresult` → the supervisor exits 254.
4. `test_signal_death_gives_128_plus_n`: SIGTERM to the slicer only → the supervisor exits
   143. The helper still runs then; the finalizer kills the group.
5. `test_missing_slicer_exits_127`: an argv whose first item does not exist → the supervisor
   exits 127, and its output is one line that starts with `cannot start the slicer: `.

`tests/test_slicer.py`:

6. `test_cancel_kills_slicer`: run `run_slice` in a thread with a handle and
   `FAKE_MODE=sleep`. Call `handle.cancel()` after `pid` exists. The thread ends with
   `SliceError` in under 2 s, the error text does not contain `timed out`, and both
   processes are gone.
7. `test_cancel_before_start`: call `handle.cancel()` first, then `run_slice`. It raises
   `SliceError` in under 2 s, and the error text does not contain `timed out`.
8. `test_no_fd_leak`: count `/proc/self/fd` before and after one `ok` slice, one timeout
   slice (this one with `timeout_s=2`) and one start that fails. The counts are equal.
9. `test_missing_slicer_reports_cannot_start`: `_execute(["/nonexistent/AppRun"], job, 30)`
   raises `SliceError`, and the message starts with `cannot start the slicer: ` and
   contains `No such file or directory`. Run it on `main` first: it must pass there too
   (behaviour baseline).
10. The existing tests stay unchanged and pass, `test_timeout_kills_slicer` and
    `test_no_result` among them.

`tests/test_lifecycle.py` (the server as a subprocess over stdio, started with
`[sys.executable, "-c", "from creality_mcp.server import main; main()"]`). The environment
holds the fixture settings: `CREALITYPRINT_APP` (the fake slicer), `CREALITYPRINT_PROFILES`,
`CREALITYPRINT_OUTPUT`, `CREALITYPRINT_TIMEOUT_S=30`,
`CREALITYPRINT_DEFAULT_PRINTER="A1 0.4 nozzle"` and `FAKE_MODE=sleep`. Each `slice_model`
call passes `vendor: "VendA"`, because two fixture vendors share that printer name.

11. `test_slicer_dies_with_server[SIGTERM]`, `[SIGKILL]` and `[SIGINT]`: start a slice, signal
    the server. The slicer and the helper are gone. The `[SIGINT]` case asserts only this:
    the server process stays (non-goal).
12. `test_stdin_eof_ends_server_and_slicer`: close stdin during a slice. The server exits
    with code 0 in under 5 s, and both processes are gone.
13. `test_cancelled_request_kills_slicer`: send `notifications/cancelled` for the request.
    Both processes are gone, and a later `list_printers` call still answers.
14. `test_slicer_dies_with_uv_wrapper[SIGTERM]` and `[SIGKILL-then-EOF]`: start the server
    with `["uv", "run", "--directory", <repo>, "creality-mcp"]` (the real start path, in a new
    session, same environment) and start a slice. Case 1: SIGTERM to `uv`. Case 2: SIGKILL to
    `uv`, then close stdin. In both cases the slicer and the helper are gone.

Negative control for the plan: run tests 11 (all three cases), 12, 13 and 14 (both cases) on
`main` before the change. They must fail there (the `main` table and fact 3 show that they
do). Tests 6 and 7 cannot run on `main` (no `handle`): the 30 s timeout and the `timed out`
assertion are their control.

Real-system check before done: `uv run python -m pytest -q -m slicer` with the AppImage. The
10 tests marked `slicer` (9 in-process tests and `test_stdio_smoke`) must pass through the
supervisor. The baseline before the change is 81 passed, 0 failed, 0 skipped in the full
suite, and `uv run ruff check .` clean. Report exact counts.

## Risks

1. **The slicer leaves the process group.** A slicer that calls `setsid` escapes the kill.
   The timeout kill has the same limit today. `AppRun` ends in `exec` and the real slices
   showed no such process.
2. **A leaked write end keeps a dead server's slicer alive.** `os.pipe()` gives
   non-inheritable descriptors and `Popen` closes others by default. Test 1 fails if the
   slicer inherits the write end.
3. **A leaked descriptor in the server.** Each slice opens two. Both close in `finally`
   blocks, and the `Popen` error path closes both. Test 8 checks it.
4. **Slower slices.** About 50 to 65 ms for each slice (fact 8). Accepted.
5. **A cancel now loses work.** A cancel kills a slice that could have ended.
   The client no longer waits for the result, and a new call makes a new job folder.
   See Decision 2.
6. **An SDK change.** Part B relies on the SDK cancelling the handler on EOF and on
   `notifications/cancelled`. `pyproject.toml` pins `mcp==2.0.0`, and tests 12 and 13 fail if a later
   version stops doing it. Part A does not depend on the SDK.
7. **Partial output.** A killed slice leaves a job folder with a partial `slicer.log` and
   maybe a partial G-code file. Nothing reads it, and the prune removes it.
8. **A changed exit number in one error text.** A slicer that a signal killed shows
   `exit 128+n`, not `exit -n` (Part A step 6). No test and no code reads the negative form.
   Not run with a real segfault of the real slicer; the mapping was run with the fake
   slicer (SIGTERM gave 143).
9. **A real slicer that exits with 127.** `_execute` reports "cannot start" only when the
   last log line also has the marker of the supervisor (Part A step 4). A real exit 127
   keeps its normal error text.

## Rollout and rollback

- Rollout: a push to `main` is the release. A running Claude Code session keeps its old
  server process until the session restarts its MCP servers. Three such servers ran at
  spec time.
- No migration, no new setting, no new dependency.
- After the merge, close item 5 in the Open Items note with the SHA.
- Rollback: `git revert` of the change. No state outside the repo changes.

## Decisions

The record holds no ruling for this item. Searched: `docs/plans/`, `sessions/`, the Closed
Items note, the project memory and `~/repos/tsd-skills/memories/`. The only mentions repeat
the item text ("the risk is low").

### Decision 2 (decision, scope): does the server also kill the slice on stdin EOF and on a cancelled request

- **A. Yes: build Part B (recommended).** Without it, two events leave the server and the slicer up
  until the slice ends (facts 2 and 3). The events: a SIGKILL to the `uv` wrapper followed by
  a close of stdin, and a plain close of stdin. The first one is part of the item as written
  ("When Claude Code kills the server"), because Claude Code signals `uv`. Part B changes
  three behaviours at the next release:
  1. A cancelled `slice_model` request stops its slicer. Today that slicer runs on and the
     server drops the result (fact 6, measured).
  2. On stdin EOF the server ends in less than 1 s. Today it waits for the slice.
  3. SIGINT during a slice kills the slicer. The server process stays and does not answer,
     as today.
- **B. No: build Part A only.** Part A covers SIGTERM and SIGKILL of the server process, and
  SIGTERM to `uv`. The EOF path stays as it is: the server and the slicer run on for at most
  `CREALITYPRINT_TIMEOUT_S`. Test 14 case 2 and tests 12 and 13 then do not exist.
- **C. EOF only.** Not practical: the SDK cancels the handler the same way in both cases,
  and the server cannot tell them apart without more code.

Ruling: TS answered "Should a cancelled slice request, and a closed connection to the server, also stop the slicer?" with "yes" (A: build Part B) — TS «yes to all three, build 5», 2026-11-29, Open Items #5 Answer line.

Evidence: facts 2, 3 and 6. The prototype rows `stdin EOF`, `SIGINT` and
`notifications/cancelled` show the slicer gone, and after the cancel the server still
answers. The audit ran `uv run --directory <repo> creality-mcp` on `main`: the server was
alive 2 s after the SIGKILL of `uv`, and gone only after the client closed stdin.

### Rulings

Decision 1 of the draft (how the slicer learns that the server is gone) is a reversible
technical choice. It is the first ruling. Two options were not chosen and not built:

- `PR_SET_PDEATHSIG` in a `preexec_fn`. The kernel signals only the direct child, so helpers
  live on. The kernel ties the signal to the worker thread that started the child.
  `preexec_fn` is not safe in a process with threads (Python `subprocess` documentation).
- Signal handlers and `atexit` in the server. They do not cover SIGKILL or a crash.


- Ruling: a supervisor process with a pipe holds the slicer (Part A) — it covers SIGKILL, kills the whole group and has no race on process IDs (prototype tables) — one module to revert, and 50 to 65 ms for each slice.
- Ruling: SIGKILL stays the kill signal — the code uses it today, and the slicer writes only into its job folder — a partial file in a job folder that the prune removes.
- Ruling: start the supervisor by file path with `-I`, not with `-m` — the supervisor needs one file and the standard library, and `-m` imports the package first — one argument list to change.
- Ruling: no cleanup of the job folder of a killed slice — the log helps a later diagnosis — one folder until the prune.
- Ruling: the lifecycle tests use the fake slicer and run in the default suite, test 14 through `uv` included — the real slicer ends a cube in 1 s, too fast to kill on time, and `test_stdio_smoke` already starts `uv` — about 8 s more suite time.
- Ruling: a slicer that cannot start keeps the message `cannot start the slicer: <error>` (supervisor exit 127 plus a marker line, Part A step 4) — the tool result does not change — one branch in `_execute` to change.
- Ruling: a slicer that a signal killed shows `exit 128+n` in the no-result message, with no map back to `-n` — a map back gives a wrong sign for a slicer that exits above 128 by itself — one changed number in an error text that no code reads.
- Ruling: the cancel tests and the lifecycle tests use a slicer timeout of 30 s, and tests 6 and 7 assert that the error text has no `timed out` — with the 2 s fixture the timeout kill makes them pass without the new code — tests that are falsely green.
- Ruling: `detach()` is the first statement after `communicate` returns and the first statement of the timeout branch — the window for a kill of a free group ID then equals that of the existing `_kill_group` — a kill of a foreign process group, which also needs a wrap of the process IDs.
- Ruling: SIGINT gets the `[SIGINT]` case of test 11 and no fix of the server — Part B changes what SIGINT does to the slicer, and the dead event loop is behaviour of the `mcp` SDK — a server that stays after SIGINT until stdin closes, as today.
