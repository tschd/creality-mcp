---
date: 2026-11-29
status: building
---

# A slice ends with its server: implementation plan

> **For agentic workers:** execute task by task, with `/build-item` or inline — whichever the operator chose at handoff. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** When the server ends for any reason, or the client cancels a `slice_model` request or
closes stdin, the slicer and its helpers end in 2 s or less (open item 5).

**Architecture:** Part A: `_execute` starts a small supervisor (`creality_mcp/supervise.py`)
that starts the slicer in its own process group and kills that group when the read end of a
pipe from the server reaches EOF. Part B: a `SliceHandle` lets `slice_model` kill the group
when anyio cancels the handler (stdin EOF, `notifications/cancelled`, SIGINT).

**Tech Stack:** Python 3.13, `uv`, `mcp==2.0.0`, anyio, pytest 9.1.1 + pytest-asyncio, ruff.

**Spec:** `docs/plans/2026-11-28-slice-ends-with-server-spec.md` (read it with this plan; the
facts, the prototype table and the rulings are there).

## Global Constraints

- Linux only. No Windows path (spec non-goal).
- Standard library only in `supervise.py`. No new dependency, no new setting.
- The kill signal stays SIGKILL. No cleanup of the job folder of a killed slice.
- The tool surface and a completed slice's result do not change. Only one error text
  changes: a slicer that a signal `n` killed gives `slicer failed with no result (exit 128+n)`.
- A slicer that cannot start keeps the text `cannot start the slicer: <error>`.
- Stdout of the server is the MCP channel: nothing new prints to it.
- Each "gone" check polls for at most 2 s. Cancel and lifecycle tests use a slicer timeout of
  30 s (`timeout_s=30` / `CREALITYPRINT_TIMEOUT_S=30`), never the 2 s fixture.
- All new tests use `tests/fixtures/fake_slicer.py` unchanged and run in the default suite.
- `_execute` stays under about 80 lines.
- Lint: `uv run ruff check .` clean. Tests: `uv run python -m pytest -q`.
- Forbidden: force-push to `main`; committing slicer output (`*.gcode`, job folders) or the
  AppImage; committing `CLAUDE.md` or this plan. Stage only the files a task names
  (never `git add -A` or `git add .`). Do not make, switch or merge branches; do not amend.
- Work in `/home/tsd/repos/creality-mcp-build-5` (branch `build/5-slice-ends-with-server`).
  Start each Bash call with `cd /home/tsd/repos/creality-mcp-build-5 &&`.

## Review Focus

1. A cancel that arrives after the slice completed: `cancel()` does nothing and raises nothing
   (Task 3 test `test_cancel_after_completion_is_harmless`).
2. A real slicer that exits 127 by itself, with no marker line: the normal no-result path, not
   "cannot start" (Task 2 test `test_real_exit_127_is_not_a_start_failure`).
3. Two slices at the same time: a close of one pipe ends only that slice; the second
   supervisor does not hold the first pipe's write end (Task 2 test
   `test_second_supervisor_does_not_hold_first_pipe`).
4. A server that finished its slice and then gets stdin EOF exits 0 at once, as on `main`
   (Task 1 test `test_eof_after_completed_slice_exits`).

## Risks & Rollback

- Risks: spec §Risks 1–9 apply. The plan adds one: strict `xfail` marks in Task 1 must be
  removed by the task that makes each case pass, or that task's suite fails with `XPASS(strict)`.
  This is intended: it proves each task fixed the case it names.
- A builder that kills by group must never kill the pytest group: the cleanup fixture skips a
  group ID equal to `os.getpgid(0)`.
- Rollout: a push to `main` is the release. Running Claude Code sessions keep the old server
  until they restart their MCP servers.
- Rollback: each task is one commit; `git revert` of the commits in reverse order. No state
  outside the repo changes. Task 1 alone is test-only.
- Real-system check: the full suite includes the 10 tests marked `slicer` (AppImage present on
  this box), so the integrator's full run covers spec §Tests "Real-system check".

## File map

| File | Task | Responsibility |
|---|---|---|
| `tests/helpers.py` | 1 | `running`, `wait_gone`, `wait_for_job`, `make_cube` |
| `tests/conftest.py` | 1 | `reaper` cleanup fixture |
| `tests/test_lifecycle.py` | 1, 2, 4 | the server over stdio (spec tests 11–14 + Review Focus 4) |
| `tests/test_slicer.py` | 1, 2, 3 | `_running` moves out; spec tests 6–9; Review Focus 1, 2 |
| `creality_mcp/supervise.py` | 2 | the supervisor |
| `tests/test_supervise.py` | 2 | spec tests 1–5; Review Focus 3 |
| `creality_mcp/slicer.py` | 2, 3 | `_start`, pipe, 127 mapping; `SliceHandle`, `handle` param |
| `creality_mcp/server.py` | 4 | `slice_model` cancels the handle |
| `README.md` | 4 | one sentence |

---

### Task 1: Test helpers, cleanup fixture and the lifecycle tests (negative control)

Test-only. Spec tests 11–14 are written against the unchanged code and must fail there; they go
in with strict `xfail` marks that Tasks 2 and 4 remove. Spec test 9 goes in and must pass on the
unchanged code (behaviour baseline).

**Files:**
- Create: `tests/helpers.py`, `tests/conftest.py`, `tests/test_lifecycle.py`
- Modify: `tests/test_slicer.py:116-133` (move `_running` out; add test 9)

**Interfaces:**
- Consumes: nothing new. `creality_mcp.server.main`, `creality_mcp.slicer._execute(argv, job,
  timeout_s) -> int`.
- Produces (later tasks import these exact names):
  - `tests.helpers.running(pid: int) -> bool` — the body of today's `_running`
    (`tests/test_slicer.py:127-133`): False when `/proc/<pid>/stat` is missing or the state is `Z`.
  - `tests.helpers.wait_gone(pids: list[int], timeout: float = 2.0) -> bool` — polls every
    0.05 s; True as soon as `running(p)` is False for every pid; False at the timeout.
  - `tests.helpers.wait_for_job(jobs: Path, timeout: float = 10.0) -> tuple[Path, int, int]` —
    polls every 0.05 s for a file `jobs/*/pid` (the fake slicer writes `child_pid` first, then
    `pid`); returns `(job_dir, pid, child_pid)`; raises `AssertionError("no slicer started")` at
    the timeout.
  - `tests.helpers.make_cube(dir: Path) -> Path` — writes `cube.stl` with
    `"solid cube\nendsolid cube\n"` and returns it.
  - Fixture `reaper` in `tests/conftest.py`: an object with `jobs(path: Path)`,
    `proc(p: subprocess.Popen)` and `group(pgid: int)`. Its finalizer (runs on pass and fail):
    for each registered folder, for each `**/pid` and `**/child_pid` file (any depth, so a job
    folder and the folder that holds job folders both work), read the pid; if
    the pid is alive, get `os.getpgid(pid)` and, if that group ID is not `os.getpgid(0)`, call
    `os.killpg(pgid, SIGKILL)`; then `os.kill(pid, SIGKILL)`. For each registered group:
    `os.killpg(pgid, SIGKILL)` (same guard). For each registered Popen: `kill()` then
    `wait(timeout=5)`. Suppress `ProcessLookupError`, `PermissionError` and
    `subprocess.TimeoutExpired` in each step.

- [ ] **Step 1: Write the helpers and the fixture**

Create `tests/helpers.py` and `tests/conftest.py` as the Interfaces block says. Put the fixture
in `conftest.py`, not in `helpers.py`: pytest finds it there with no import, and ruff then has
no unused-import or F811 finding.

- [ ] **Step 2: Move `_running`**

In `tests/test_slicer.py` delete `_running` (lines 127-133) and add
`from tests.helpers import running` to the imports; `test_timeout_kills_slicer` calls
`running(...)`. Run: `uv run python -m pytest -q tests/test_slicer.py` — Expected: all pass.

- [ ] **Step 3: Write spec test 9 (baseline) in `tests/test_slicer.py`**

```python
def test_missing_slicer_reports_cannot_start(tmp_path):
    with pytest.raises(SliceError) as err:
        _execute(["/nonexistent/AppRun"], tmp_path, 30)
    assert str(err.value).startswith("cannot start the slicer: ")
    assert "No such file or directory" in str(err.value)
```

Import `_execute` from `creality_mcp.slicer`. Run it: Expected PASS on the unchanged code.

- [ ] **Step 4: Write `tests/test_lifecycle.py`**

Module contents:

- `REPO = Path(__file__).resolve().parent.parent`, `FIXTURES = REPO / "tests" / "fixtures"`.
- `PART_A = pytest.mark.xfail(strict=True, reason="needs the supervisor (Part A)")` and
  `PART_B = pytest.mark.xfail(strict=True, reason="needs the cancel path (Part B)")`.
- `_env(tmp_path, mode="sleep") -> dict`: `{**os.environ, "CREALITYPRINT_APP":
  str(FIXTURES / "fake_slicer.py"), "CREALITYPRINT_PROFILES": str(FIXTURES / "profiles"),
  "CREALITYPRINT_OUTPUT": str(tmp_path / "jobs"), "CREALITYPRINT_TIMEOUT_S": "30",
  "CREALITYPRINT_DEFAULT_PRINTER": "A1 0.4 nozzle", "FAKE_MODE": mode}`.
- class `_Server`: wraps `subprocess.Popen(cmd, cwd=REPO, env=env, stdin=PIPE, stdout=PIPE,
  stderr=err, start_new_session=new_session)`, inside
  `with (tmp_path / "err.log").open("wb") as err:` (the child keeps its own copy of the fd; a
  bare `open()` gives ruff SIM115, which `tests/**` does not ignore). A daemon thread
  reads `stdout` line by line, `json.loads` each line and puts it on a `queue.Queue`.
  Methods: `send(obj)` (write `json.dumps(obj) + "\n"`, encode, flush);
  `response(id_, timeout=10.0) -> dict` (take messages off the queue until one has `"id" ==
  id_`; raise `AssertionError` with the tail of `err.log` at the timeout);
  `initialize()` (send `{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params":
  {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "test",
  "version": "0"}}}`, wait for `response(1)`, then send `{"jsonrpc": "2.0", "method":
  "notifications/initialized"}`); `call(id_, name, arguments)` (send a `tools/call`
  request); `close_stdin()`.
- fixture `server_cmd`: `[sys.executable, "-c", "from creality_mcp.server import main; main()"]`.
- `_start_slice(server, tmp_path) -> tuple[int, int]`: `server.initialize()`;
  `server.call(2, "slice_model", {"models": [str(make_cube(tmp_path))], "vendor": "VendA"})`;
  return `wait_for_job(tmp_path / "jobs")[1:]`. Every test calls `reaper.jobs(tmp_path /
  "jobs")` and `reaper.proc(server.popen)` before it starts the slice.

Tests (exact assertions):

```python
@pytest.mark.parametrize(
    "sig",
    [
        pytest.param(signal.SIGTERM, id="SIGTERM", marks=PART_A),
        pytest.param(signal.SIGKILL, id="SIGKILL", marks=PART_A),
        pytest.param(signal.SIGINT, id="SIGINT", marks=PART_B),
    ],
)
def test_slicer_dies_with_server(sig, tmp_path, server_cmd, reaper):
    # start, then os.kill(server.popen.pid, sig)
    assert wait_gone([pid, child])
    if sig == signal.SIGINT:
        assert server.popen.poll() is None  # non-goal: the server stays after SIGINT

@PART_B
def test_stdin_eof_ends_server_and_slicer(...):
    # start, then server.close_stdin()
    assert server.popen.wait(timeout=5) == 0
    assert wait_gone([pid, child])

@PART_B
def test_cancelled_request_kills_slicer(...):
    # start, then send {"jsonrpc": "2.0", "method": "notifications/cancelled",
    #                   "params": {"requestId": 2, "reason": "test"}}
    assert wait_gone([pid, child])
    server.call(3, "list_printers", {})
    assert "result" in server.response(3)

@pytest.mark.parametrize(
    "case", [pytest.param("SIGTERM", marks=PART_A), pytest.param("SIGKILL-then-EOF", marks=PART_B)]
)
def test_slicer_dies_with_uv_wrapper(case, tmp_path, reaper):
    # cmd ["uv", "run", "--directory", str(REPO), "creality-mcp"], new_session=True,
    # reaper.group(server.popen.pid) before the slice.
    # SIGTERM: os.kill(uv_pid, SIGTERM). SIGKILL-then-EOF: os.kill(uv_pid, SIGKILL);
    # server.popen.wait(timeout=5); server.close_stdin().
    assert wait_gone([pid, child])

def test_eof_after_completed_slice_exits(tmp_path, server_cmd, reaper):
    # env mode "ok"; initialize; call slice_model (id 2); response(2) has "result"
    # and result["isError"] is False; close_stdin()
    assert server.popen.wait(timeout=5) == 0
```

In the uv case, `close_stdin()` closes the test's write end; the server holds the other end,
so it gets EOF (spec fact 3).

- [ ] **Step 5: Run the negative control**

Run: `uv run python -m pytest -q tests/test_lifecycle.py -rxX`
Expected: `1 passed, 7 xfailed` (`test_eof_after_completed_slice_exits` passes; the 7 marked
cases fail on the unchanged code, as the spec's `main` table and fact 3 say). If a marked case
XPASSes, or the unmarked test fails, stop and report: the premise of the spec is broken. Then
run the leak check `pgrep -af '[f]ake_slicer[.]py|[t]ime[.]sleep[(]30'` — Expected: no output
(the reaper worked). The pattern also finds the helper (`python -c "import time;
time.sleep(30)"`), which has no `fake_slicer.py` in its command line, and the brackets keep
it from matching the Bash tool's own shell, whose command line holds the pattern text.

- [ ] **Step 6: Lint and commit**

Run: `uv run ruff check . && uv run python -m pytest -q` — Expected: clean; `83 passed,
7 xfailed` (81 + test 9 + Review Focus 4).

```bash
git -C /home/tsd/repos/creality-mcp-build-5 add tests/helpers.py tests/conftest.py tests/test_lifecycle.py tests/test_slicer.py
git -C /home/tsd/repos/creality-mcp-build-5 commit -m "test: lifecycle tests for a slice that outlives its server (item 5, xfail until fixed)"
```

---

### Task 2: Part A — the supervisor holds the slicer

**Files:**
- Create: `creality_mcp/supervise.py`, `tests/test_supervise.py`
- Modify: `creality_mcp/slicer.py:7-22` (imports), `:194-215` (`_execute`, new `_start`,
  new `_start_failure`)
- Modify: `tests/test_slicer.py` (spec test 8, Review Focus 2), `tests/test_lifecycle.py`
  (remove 3 `PART_A` marks)

**Interfaces:**
- Consumes: Task 1 `running`, `wait_gone`, `wait_for_job`, `reaper`.
- Produces:
  - `creality_mcp.supervise.START_FAILED = "cannot start the slicer: "` and `main() -> int`.
    Command line: `python -I supervise.py <read fd> <argv...>`.
  - `creality_mcp.slicer.SUPERVISOR = Path(__file__).with_name("supervise.py")`.
  - `creality_mcp.slicer._start(argv: list[str], job: Path, log: BinaryIO) ->
    tuple[subprocess.Popen, int]` — returns the supervisor process and the write end of the
    pipe; the caller must `os.close` the write end.
  - `creality_mcp.slicer._execute(argv, job, timeout_s) -> int` keeps its signature (Task 3
    adds `handle`).

- [ ] **Step 1: Write `tests/test_supervise.py` (spec tests 1–5 + Review Focus 3)**

Each test starts the supervisor with `_start(argv, job, log)` from `creality_mcp.slicer`, with
`argv = [str(FIXTURES / "fake_slicer.py"), "--outputdir", str(job)]` (the fake slicer needs
`--outputdir`), `job = tmp_path`, and the log opened as
`with (job / "slicer.log").open("wb") as log: proc, write_fd = _start(argv, job, log)` (the
supervisor keeps its own copy of the fd, so the test may close it at once; a bare `open()`
gives ruff SIM115). `FAKE_MODE` is set with `monkeypatch.setenv`. Each test calls `reaper.jobs(tmp_path)` before the start and
`reaper.group(proc.pid)` and `reaper.proc(proc)` right after it. A test that does not close
the write end itself closes it in a `finally` after its assertions. Wait for the slicer with a
local poll for `job / "pid"` (10 s, every 0.05 s), not `wait_for_job` (which looks one folder
down).

1. `test_closed_pipe_kills_group`: mode `sleep`; wait for `pid`; `os.close(write_fd)`. Assert
   `proc.wait(timeout=2) == -signal.SIGKILL` and `wait_gone([pid, child])`.
2. `test_open_pipe_keeps_slicer`: mode `sleep`; wait for `pid`; `time.sleep(1)`. Assert
   `proc.poll() is None`, `running(pid)`, `running(child)`.
3. `test_passes_exit_code`: mode `noresult`. Assert `proc.wait(timeout=10) == 254`.
4. `test_signal_death_gives_128_plus_n`: mode `sleep`; wait for `pid`;
   `os.kill(pid, signal.SIGTERM)`. Assert `proc.wait(timeout=5) == 143`.
5. `test_missing_slicer_exits_127`: `argv = [str(tmp_path / "nope")]`. Assert
   `proc.wait(timeout=10) == 127`; the log text has exactly one line, and it starts with
   `START_FAILED`.
6. `test_second_supervisor_does_not_hold_first_pipe` (Review Focus 3): two job folders
   `tmp_path / "a"` and `tmp_path / "b"`, both mode `sleep`, started one after the other while
   both write ends are open. Close only the write end of `a`. Assert
   `wait_gone([pid_a, child_a])`, then `running(pid_b)` and `proc_b.poll() is None`.

Run: `uv run python -m pytest -q tests/test_supervise.py` — Expected: FAIL at import
(`_start` does not exist).

- [ ] **Step 2: Write spec test 8 and Review Focus 2 in `tests/test_slicer.py`**

```python
def _fd_count() -> int:
    return len(os.listdir("/proc/self/fd"))

def test_no_fd_leak(settings, catalog, cube, monkeypatch, tmp_path, reaper):
    reaper.jobs(settings.output)
    monkeypatch.setenv("FAKE_MODE", "ok")
    run_slice(req(cube), settings, catalog)          # warm-up: imports, caches
    before = _fd_count()
    run_slice(req(cube), settings, catalog)
    monkeypatch.setenv("FAKE_MODE", "sleep")
    with pytest.raises(SliceError, match="timed out"):
        run_slice(req(cube), settings, catalog)      # the 2 s fixture timeout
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
```

The `monkeypatch.setattr(subprocess, "Popen", ...)` patch works because `slicer.py` calls
`subprocess.Popen` through the module. Run both — Expected: `test_no_fd_leak` PASS or FAIL
(today's code has no pipe), `test_real_exit_127_is_not_a_start_failure` PASS. Both must pass
after Step 3.

- [ ] **Step 3: Write `creality_mcp/supervise.py`**

About 35 lines, standard library only, module docstring as in the spec Part A. Behaviour:

- `_watch(fd)`: loop `os.read(fd, 1)`; retry on `InterruptedError`; stop on `b""` or other
  `OSError`; then `os.killpg(0, signal.SIGKILL)` (kills the supervisor's own group).
- `main()`: `fd = int(sys.argv[1])`; `proc = subprocess.Popen(sys.argv[2:])  # noqa: S603 -
  argv comes from _execute`; on `OSError as exc`: `print(f"{START_FAILED}{exc}", flush=True)`
  and `return 127`. Then start `threading.Thread(target=_watch, args=(fd,), daemon=True)`;
  `code = proc.wait()`; `return code if code >= 0 else 128 - code`.
- `if __name__ == "__main__": sys.exit(main())`.

The slicer inherits cwd, stdout (the log) and the process group. `Popen`'s default
`close_fds=True` keeps the read fd out of the slicer.

- [ ] **Step 4: Change `creality_mcp/slicer.py`**

Add `import sys`, `from typing import BinaryIO` and
`from creality_mcp.supervise import START_FAILED` (sorted, top level). Add
`SUPERVISOR = Path(__file__).with_name("supervise.py")` next to the other constants.

```python
def _start(argv: list[str], job: Path, log: BinaryIO) -> tuple[subprocess.Popen, int]:
    """Start the supervisor, which starts the slicer and kills its group when the server is
    gone. The caller closes the returned write end after the run."""
    alive_r, alive_w = os.pipe()
    try:
        proc = subprocess.Popen(  # noqa: S603 - argv list, no shell; paths checked first
            [sys.executable, "-I", str(SUPERVISOR), str(alive_r), *argv],
            cwd=job,
            stdin=subprocess.DEVNULL,  # stdin is the MCP channel: the slicer never reads it
            stdout=log,
            stderr=subprocess.STDOUT,
            start_new_session=True,
            pass_fds=(alive_r,),
        )
    except (OSError, ValueError) as exc:
        os.close(alive_w)
        raise SliceError(f"cannot start the slicer: {exc}") from exc
    finally:
        os.close(alive_r)
    return proc, alive_w
```

`_execute(argv, job, timeout_s) -> int`: open the log as today; `proc, alive_w = _start(...)`;
then a `try` around today's `communicate` / timeout branch / `_kill_group(proc.pid)` lines
(unchanged order), with `finally: os.close(alive_w)`. After the `with` block:
`if proc.returncode == 127 and (line := _start_failure(job)): raise SliceError(line)`; then
`return proc.returncode`.

`_start_failure(job: Path) -> str | None`: the last line of `job / "slicer.log"`
(`read_text(encoding="utf-8", errors="replace").splitlines()`, empty list or `OSError` →
`None`); return it when it starts with `START_FAILED`, else `None`.

- [ ] **Step 5: Remove the Part A marks**

In `tests/test_lifecycle.py` remove `marks=PART_A` from `SIGTERM`, `SIGKILL` and the uv
`SIGTERM` case. Delete the `PART_A` constant (it is now unused).

- [ ] **Step 6: Run the tests**

Run: `uv run python -m pytest -q tests/test_supervise.py tests/test_slicer.py tests/test_lifecycle.py -rxX`
Expected: all pass, `4 xfailed` (the `PART_B` cases). `test_no_result` still shows `exit 254`,
`test_timeout_kills_slicer` passes. Then the leak check of Task 1 Step 5 — Expected: no output.

- [ ] **Step 7: Lint and commit**

Run: `uv run ruff check .` — Expected: clean. Then:

```bash
git -C /home/tsd/repos/creality-mcp-build-5 add creality_mcp/supervise.py creality_mcp/slicer.py tests/test_supervise.py tests/test_slicer.py tests/test_lifecycle.py
git -C /home/tsd/repos/creality-mcp-build-5 commit -m "fix: a supervisor kills the slicer group when the server dies (item 5, part A)"
```

---

### Task 3: Part B in the slicer — `SliceHandle`

**Files:**
- Modify: `creality_mcp/slicer.py` (new class after `SliceError`; `run_slice` at `:59`;
  `_execute`), `tests/test_slicer.py`

**Interfaces:**
- Consumes: Task 2 `_start`, `_execute`; Task 1 `running`, `wait_gone`, `wait_for_job`, `reaper`.
- Produces:
  - `class SliceHandle` with `attach(pgid: int) -> None`, `detach() -> None`,
    `cancel() -> None`. Fields: `threading.Lock`, `_pgid: int | None`, `_cancelled: bool`.
    `attach` stores the pgid and calls `_kill_group(pgid)` at once when `_cancelled`;
    `detach` sets `_pgid = None` (a second call does nothing); `cancel` sets `_cancelled`
    and calls `_kill_group(self._pgid)` when it is not `None`. All three hold the lock.
  - `run_slice(req, settings, catalog, handle: SliceHandle | None = None) -> SliceResult`.
  - `_execute(argv, job, timeout_s, handle: SliceHandle | None = None) -> int`.

- [ ] **Step 1: Write the tests in `tests/test_slicer.py`**

Add a fixture `settings_30` (same as `settings`, `timeout_s=30`).

```python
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
```

The `_kill_group` spy makes the test able to fail: `_kill_group` suppresses
`ProcessLookupError`, so without the spy a missing `detach()` would still pass. Import the
module as `from creality_mcp import slicer`.

Import `threading`, `SliceHandle` and `tests.helpers.wait_for_job`, `wait_gone`. Run: `uv run python -m pytest -q tests/test_slicer.py -k cancel` — Expected: FAIL
(`SliceHandle` does not exist).

- [ ] **Step 2: Implement**

Add `import threading`. Add `SliceHandle` as the Interfaces block says. `run_slice` passes
`handle` to `_execute`. `_execute` body (this order is the requirement, spec Part B step 2 and
the `detach()` ruling):

```python
    handle = handle or SliceHandle()
    with (job / "slicer.log").open("wb") as log:
        proc, alive_w = _start(argv, job, log)
        try:
            handle.attach(proc.pid)
            try:
                proc.communicate(timeout=timeout_s)
            except subprocess.TimeoutExpired:
                handle.detach()
                _kill_group(proc.pid)
                proc.wait()
                raise SliceError(f"slicer timed out after {timeout_s} s") from None
            handle.detach()
            _kill_group(proc.pid)  # helpers the slicer left behind
        finally:
            handle.detach()
            os.close(alive_w)
    if proc.returncode == 127 and (line := _start_failure(job)):
        raise SliceError(line)
    return proc.returncode
```

- [ ] **Step 3: Run the tests**

Run: `uv run python -m pytest -q tests/test_slicer.py tests/test_supervise.py` — Expected: all
pass. A cancelled slice raises `slicer failed with no result (exit -9)`.

- [ ] **Step 4: Lint and commit**

Run: `uv run ruff check .` — Expected: clean.

```bash
git -C /home/tsd/repos/creality-mcp-build-5 add creality_mcp/slicer.py tests/test_slicer.py
git -C /home/tsd/repos/creality-mcp-build-5 commit -m "feat: SliceHandle lets a caller kill a running slice (item 5, part B)"
```

---

### Task 4: Part B in the server — a cancelled handler kills its slice

**Files:**
- Modify: `creality_mcp/server.py:23` (import), `:139-141` (`slice_model`)
- Modify: `tests/test_lifecycle.py` (remove the `PART_B` marks), `README.md` (one sentence)

**Interfaces:**
- Consumes: Task 3 `SliceHandle`, `run_slice(req, settings, catalog, handle)`.
- Produces: nothing new for other code.

- [ ] **Step 1: Remove the Part B marks (the tests are the failing tests)**

In `tests/test_lifecycle.py` remove `marks=PART_B` / `@PART_B` from `SIGINT`,
`test_stdin_eof_ends_server_and_slicer`, `test_cancelled_request_kills_slicer` and the uv
`SIGKILL-then-EOF` case; delete the `PART_B` constant and the `PART_A` one if it is still
there. Run: `uv run python -m pytest -q tests/test_lifecycle.py` — Expected: 4 FAIL.

- [ ] **Step 2: Implement**

Import `SliceHandle` from `creality_mcp.slicer`. In `slice_model`:

```python
        handle = SliceHandle()
        with _tool_errors():
            try:
                result = await anyio.to_thread.run_sync(
                    run_slice, req, settings, cat, handle, abandon_on_cancel=True
                )
            except anyio.get_cancelled_exc_class():
                handle.cancel()
                raise
        return asdict(result)
```

The cancel exception is not a `CatalogError` or `SliceError`, so `_tool_errors` passes it on.

- [ ] **Step 3: README**

In `README.md`, after the settings table (the `CREALITYPRINT_TIMEOUT_S` row is at line 55),
add one sentence: "A slice ends when the server ends or the client cancels the request."

- [ ] **Step 4: Run the tests**

Run: `uv run python -m pytest -q tests/test_lifecycle.py tests/test_server.py -rxX` — Expected:
all pass, 0 xfailed. Then the leak check of Task 1 Step 5 — Expected: no output.

- [ ] **Step 5: Lint and commit**

Run: `uv run ruff check .` — Expected: clean.

```bash
git -C /home/tsd/repos/creality-mcp-build-5 add creality_mcp/server.py tests/test_lifecycle.py README.md
git -C /home/tsd/repos/creality-mcp-build-5 commit -m "fix: a cancelled slice_model request or stdin EOF kills its slicer (item 5, part B)"
```

After Task 4 the integrator runs the full suite. Expected: 101 passed, 0 failed, 0 xfailed
(81 existing + 20 new: `test_lifecycle.py` 8, `test_supervise.py` 6, `test_slicer.py` 6).

## Decisions

The spec's rulings and TS's answer to Decision 2 (build Part B) apply. Plan rulings:

- Ruling: the lifecycle tests land first with strict `xfail` marks that the fixing tasks remove — it runs the spec's negative control on the unchanged code and keeps each commit green — a wrong mark shows at once as `XPASS(strict)` or a failure.
- Ruling: the `reaper` fixture lives in `tests/conftest.py`, the plain helpers in `tests/helpers.py` — a fixture imported from a module gives ruff F811 at each use — one file move.
- Ruling: the helper is named `running` (was `_running`) — it is now imported from another module — a rename.
- Ruling: `_start` is a separate helper from the first commit, not only past 80 lines — `test_supervise.py` starts the supervisor exactly as `_execute` does through it — one function to inline.
- Ruling: `START_FAILED` is defined in `supervise.py` and imported by `slicer.py` — one source for the marker text — one constant to move.
- Ruling: the raw JSON-RPC lifecycle client uses `protocolVersion` `2025-06-18` — the spec probes used it with `mcp==2.0.0`, and a check on 2026-11-29 got `rc 0` in 0.21 s for EOF after a completed slice on this branch — one string to change.

## Self-review

- Spec coverage: Part A steps 1–7 → Task 2; Part B steps 1–4 → Tasks 3, 4; Files table → file
  map (cleanup fixture in `tests/conftest.py`, see rulings); spec tests 1–5 → Task 2,
  6–7 → Task 3, 8 → Task 2, 9 → Task 1, 10 → every task's run, 11–14 → Tasks 1/2/4; negative
  control → Task 1 Step 5; README → Task 4; rollback → §Risks & Rollback.
- Placeholders: none.
- Names: `running`, `wait_gone`, `wait_for_job`, `make_cube`, `reaper`, `_start`,
  `_start_failure`, `START_FAILED`, `SUPERVISOR`, `SliceHandle` are the same in every task.
