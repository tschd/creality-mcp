---
date: 2026-12-01
status: draft
---

# `gui_*` tools Implementation Plan

> **For agentic workers:** execute task by task, with `/build-item` or inline — whichever the operator chose at handoff. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Five MCP tools (`gui_status`, `gui_load_models`, `gui_select_presets`,
`gui_set_overrides`, `gui_slice`) that drive the fork's `/automation/v1/` API in TS's
CrealityPrint window on mandalore through SSH, with the V1 tools unchanged.

**Architecture:** A new module `creality_mcp/gui.py` holds one `GuiClient`. Each call
reads the remote facts and the session file with `ssh <host> <cmd>`, opens one
`ssh -N -L <unix socket>:127.0.0.1:<port>` tunnel, talks HTTP over the Unix socket with
`http.client`, copies files with `scp`, and closes the tunnel in a `finally`.
`creality_mcp/server.py` registers the five tools and runs the blocking client methods in a
worker thread with a `GuiHandle` for cancel, as `slice_model` does with `SliceHandle`.

**Tech Stack:** Python 3.13, `uv`, `mcp==2.2.0` (`MCPServer`), stdlib `http.client`,
`socket`, `subprocess`, `zipfile`; pytest 9.1.1 with `pytest-asyncio`.

**Spec:** `docs/plans/2026-12-01-gui-tools-spec.md` (parent:
`docs/plans/2026-11-28-creality-mcp-v1.5-gui-spec.md`). Read both §Design sections before
a task.

## Global Constraints

- Stdout is the MCP channel. Every child process starts with `stdin=subprocess.DEVNULL` and
  its stdout to `PIPE` or `DEVNULL`, never inherited.
- Every `ssh` and `scp` call has `-o BatchMode=yes -o ConnectTimeout=5`. Subprocess
  timeout: 30 s for a command, the time left before the deadline (`gui_timeout_s`) for a copy.
- The token is never logged, never in a tool result and never in an error message.
- The client refuses a remote path that contains `"`, `%`, `&`, `|`, `^`, `<`, `>`, a line
  break or NUL before it builds a `cmd` command. Model file names reach mandalore only
  through `scp` and the JSON body, never through `cmd`.
- No tool retries a `POST`.
- The `GuiClient` constructor makes no subprocess call and no network call.
- The V1 tools and their tests do not change, except the `used_from_gcode` rename.
- The fork is not changed. The routes and JSON keys are those of `2041512c`.
- New settings: `CREALITYPRINT_GUI_HOST` default `mandalore`, `CREALITYPRINT_GUI_TIMEOUT_S`
  default `600` (`ge=1`), `CREALITYPRINT_SSH` default `ssh`, `CREALITYPRINT_SCP` default
  `scp`.
- Annotations: `_GUI_READ = ToolAnnotations(read_only_hint=True, open_world_hint=True)` for
  `gui_status`; `_GUI_WRITE = ToolAnnotations(read_only_hint=False, destructive_hint=False, open_world_hint=True)`
  for the other four.
- Plate numbers: `gui_slice(plate)` takes the fork's 0-based index; the result's
  `PlateStats.plate` is `n + 1`; the export file is `plate_<n+1>.gcode`.
- D7: the integration test has marker `gui` and runs only with `pytest -m gui`;
  `pyproject.toml` gets `addopts = "-m 'not gui'"`.
- No builder runs `pytest -m gui`, `ssh mandalore` or anything else against mandalore: the
  integration test acts in TS's window. A builder may run
  `uv run python -m pytest -q -m gui --collect-only` only.
- Lint: `uv run ruff check .`. Tests: `uv run python -m pytest -q`. Line length 100.
- Commit on the current branch with a plain message (no co-author trailer). Never commit
  `CLAUDE.md`, G-code output or job folders.

## Review Focus

1. **A cancel or an error while the write lock is held.** The lock must be released in
   every path, or every later write tool hangs. Task 4 pins it (cancel during the poll, then
   `select_presets` answers within 5 s) and Task 3 pins an error during load (a 409 on
   `POST /models`, then a second write call answers).
2. **A stale or wrong poll result after `POST /slice`.** A `GET /slice` that still shows the
   previous `done` job must not end the wait. Task 4 pins it: the fake fork's first
   `GET /slice` after the `POST` returns the old `done` job with the old `started`.
3. **cmd.exe output with `\r\n` and trailing blanks.** `echo %LOCALAPPDATA%` and `dir`
   output end with `\r\n`. The fake ssh writes `\r\n`; Task 2 asserts that the job root has
   no `\r`.
4. **The tunnel survives the tool call.** A leaked `ssh -N` holds a port on mandalore. Task 2
   asserts that each tunnel pid is gone after a success and after an error.
5. **A model file name with a space or a non-ASCII letter.** It goes only through `scp` and
   JSON. Task 3 loads `my cube ü.stl` and asserts the Windows path in the `POST /models` body.

## Risks & Rollback

- **scp path form.** Probe 2026-12-01 (read-only download from mandalore): both
  `mandalore:C:/Users/...` and `mandalore:/C:/Users/...` work. The plan uses `C:/...`
  (backslashes changed to `/`). The upload direction is checked only by the `gui`
  integration test; when it fails there, the fix is one function (`_scp_path`).
- **The fork moves.** The unit tests pin the `2041512c` JSON keys; the integration test
  catches a change on the real fork.
- **Hung threads.** A cancelled tool leaves a worker thread that ends when the killed
  tunnel or `scp` fails it; the poll loop also checks `handle.cancelled`.
- Rollback for each task: `git revert <commit>`. Tasks 2 to 5 add new files and one new
  tool group; Task 1 is a rename and an extraction with no behavior change. After a revert of
  Task 5 the V1 server is as before.

---

### Task 1: Groundwork: `is_blocked_key`, `used_from_gcode`, settings, pytest marker

**Files:**
- Modify: `creality_mcp/overrides.py:33-49` (extract the rule)
- Modify: `creality_mcp/slicer.py:113` and `:335` (rename)
- Modify: `creality_mcp/settings.py:9-17` (four settings)
- Modify: `pyproject.toml` (`[tool.pytest.ini_options]`)
- Test: `tests/test_overrides.py`, `tests/test_slicer.py:14-24` and `:247-255`,
  `tests/test_settings.py`

**Interfaces:**
- Produces: `creality_mcp.overrides.is_blocked_key(key: str) -> bool` — true when `key` is in
  `BLOCKED_KEYS` or ends with `_settings_id`.
- Produces: `creality_mcp.slicer.used_from_gcode(plate: PlateStats) -> dict` (the old
  `_used_from_gcode`, same body; no alias stays).
- Produces: `Settings.gui_host: str = "mandalore"`, `Settings.gui_timeout_s: int = Field(default=600, ge=1)`,
  `Settings.ssh: str = "ssh"`, `Settings.scp: str = "scp"`.

- [ ] **Step 1: Write the failing tests**
  - `tests/test_overrides.py`: `test_is_blocked_key` with
    `@pytest.mark.parametrize("key,blocked", [("post_process", True), ("filename_format", True), ("printer_settings_id", True), ("print_settings_id", True), ("layer_height", False), ("settings_id_x", False)])`
    asserting `is_blocked_key(key) is blocked`.
  - `tests/test_settings.py`: add `"GUI_HOST", "GUI_TIMEOUT_S", "SSH", "SCP"` to the
    `clean_env` tuple; `test_gui_defaults` asserts `s.gui_host == "mandalore"`,
    `s.gui_timeout_s == 600`, `s.ssh == "ssh"`, `s.scp == "scp"`; add `"gui_timeout_s"` to
    the `test_counts_at_least_one` parametrize list.
  - `tests/test_slicer.py`: change the import (`:19`) and the call (`:250`) to
    `used_from_gcode`.
- [ ] **Step 2: Run** `uv run python -m pytest -q tests/test_overrides.py tests/test_settings.py tests/test_slicer.py`
  Expected: FAIL (import errors for `is_blocked_key` and `used_from_gcode`).
- [ ] **Step 3: Implement**
  - `overrides.py`: add `is_blocked_key`; `build_override_flags` calls it in place of the
    inline `key in BLOCKED_KEYS or key.endswith("_settings_id")`.
  - `slicer.py`: rename `_used_from_gcode` to `used_from_gcode` at the definition and at
    `:113`. `grep -rn "_used_from_gcode" creality_mcp tests` must find nothing after.
  - `settings.py`: the four fields above.
  - `pyproject.toml` `[tool.pytest.ini_options]`:
    `markers = ["slicer: needs the real CrealityPrint AppImage", "gui: acts in TS's open CrealityPrint window on mandalore; run alone with pytest -m gui"]`
    and `addopts = "-m 'not gui'"`.
- [ ] **Step 4: Run** `uv run python -m pytest -q` and `uv run ruff check .`
  Expected: all pass (same count as before plus the new cases), ruff clean.
- [ ] **Step 5: Commit**
  `git add creality_mcp/overrides.py creality_mcp/slicer.py creality_mcp/settings.py pyproject.toml tests/test_overrides.py tests/test_settings.py tests/test_slicer.py`
  `git commit -m "refactor: is_blocked_key, public used_from_gcode, gui settings and marker (#9)"`

---

### Task 2: Test fakes and the `GuiClient` transport with `status()`

**Files:**
- Create: `tests/fixtures/fake_remote.py`, `tests/fixtures/fake_ssh.py` (mode 755),
  `tests/fixtures/fake_scp.py` (mode 755), `tests/gui_fakes.py`
- Modify: `tests/conftest.py` (three fixtures)
- Create: `creality_mcp/gui.py`
- Test: `tests/test_gui.py`

**Interfaces:**
- Consumes: Task 1 settings (`gui_host`, `gui_timeout_s`, `ssh`, `scp`).
- Produces (in `creality_mcp/gui.py`):
  - `class GuiError(Exception)` — message safe to show Claude.
  - `class ForkError(GuiError)` with attributes `status: int` and `code: str` — a fork
    error reply.
  - `class GuiHandle` — `attach(proc: subprocess.Popen) -> None`,
    `detach(proc: subprocess.Popen) -> None`, `cancel() -> None`, property
    `cancelled -> bool`. `cancel()` kills every attached process; an `attach` after
    `cancel()` kills the process at once. Thread-safe with a `threading.Lock`.
  - `class GuiClient(settings: Settings, poll_s: float = 1.0)`; `status() -> dict`.
  - Private, used by Tasks 3 and 4: `self._lock: threading.Lock` (write lock),
    `_ssh(command: str, handle: GuiHandle | None = None) -> str`,
    `_scp(srcs: list[str], dst: str, timeout: float, handle: GuiHandle | None = None) -> None`
    (argv `[settings.scp, "-o", "BatchMode=yes", "-o", "ConnectTimeout=5", *srcs, dst]`;
    `Popen` as `_ssh`; attach to the handle; exit 255 → `GuiError(f"cannot reach {host} over scp: {last stderr line}")`,
    another non-zero exit → `GuiError(f"copy failed: {last stderr line}")`),
    `_roots() -> tuple[str, str]` (`(job_root, data_root)` in Windows form),
    `_session(handle: GuiHandle | None) -> contextlib.AbstractContextManager[_Conn]`,
    `class _Conn` with `status: dict` (the liveness `/status` reply),
    `get(route: str) -> dict`, `post(route: str, body: dict) -> dict`;
    `_scp_path(win_path: str) -> str` (`f"{host}:{win_path.replace(chr(92), '/')}"`).
- Produces (tests): `tests/gui_fakes.py` `FakeFork`; conftest fixtures `remote_root`,
  `fake_fork`, `gui_settings`.

**Fake protocol (the tests and the client must agree on it):**

`tests/fixtures/fake_remote.py`:
`win_to_local(root: Path, win_path: str) -> Path` — strip a leading `/`, take the drive
letter before `:`, split the rest on `\` and `/`, and return `root / <letter> / <parts...>`.
`C:\Users\fake\x` and `C:/Users/fake/x` and `/C:/Users/fake/x` all give
`root/C/Users/fake/x`. `LOCALAPPDATA = r"C:\Users\fake\AppData\Local"`.

`tests/fixtures/fake_ssh.py` (`#!/usr/bin/env python3`; imports `fake_remote` from its own
folder; env `FAKE_REMOTE_ROOT`):
- Skips `-o <value>` pairs and `-N`; reads `-L <spec>`; the first other argument is the
  host; the rest, joined with one space, is the command.
- `FAKE_SSH_FAIL=1`: print `ssh: connect to host <host> port 22: Connection refused` to
  stderr, exit 255.
- Tunnel mode (`-L <sock>:127.0.0.1:<port>`): append its pid and a newline to the file in env
  `FAKE_SSH_PIDS` when set; print `fake ssh: tunnel up` to stdout; bind an `AF_UNIX` socket
  at `<sock>.tmp`, listen, then `os.rename` it to `<sock>` (the client waits for the file, so
  the file must not appear before `listen`, else a connect is refused and reads as stale); for each connection connect to `127.0.0.1:<port>` and
  copy bytes both ways with two threads; when the connect is refused, close the accepted
  connection (the real ssh does the same). Run until killed.
- Command mode: identify the command by its prefix and take the path from the one
  `"..."` argument. Print with `\r\n` line ends.
  - `echo %LOCALAPPDATA%` → `C:\Users\fake\AppData\Local\r\n`.
  - `dir /s /b "<dir>\automation.json"` → each `automation.json` under the mapped `<dir>`
    as a Windows path (`C:\...`), one per line; none → stderr `File Not Found`, exit 1.
  - `type "<path>"` → the file text; missing → stderr `The system cannot find the file specified.`, exit 1.
  - `dir /b /ad "<dir>"` → the names of the sub-folders, sorted; missing → exit 1.
  - `rmdir /s /q "<dir>"` → `shutil.rmtree`; `mkdir "<dir>"` → `mkdir(parents=True, exist_ok=False)`, exists → exit 1.
  - Any other command → stderr `fake ssh: unknown command`, exit 2.

`tests/fixtures/fake_scp.py` (`#!/usr/bin/env python3`): skips `-o <value>` pairs and
`-r`; the last argument is the destination; an argument `<host>:<path>` maps with
`win_to_local`; copies files (`shutil.copy2`; into a folder when the destination is a
folder); prints `fake scp: copied` to stdout; `FAKE_SSH_FAIL=1` → exit 255; a missing source
→ exit 1.

`tests/gui_fakes.py` `FakeFork(remote_root: Path, token: str = "tok-secret-123", version: str = "7.0.0.0")`:
- A `http.server.ThreadingHTTPServer(("127.0.0.1", 0), ...)` in a daemon thread;
  `log_message` does nothing. `port: int`, `requests: list[tuple[str, str, dict | None]]`
  (method, route without the `/automation/v1` prefix, parsed body), `close()`.
- A request without `Authorization: Bearer <token>` → 401
  `{"error": {"code": "unauthorized", "message": "bad token"}}`.
- `fail: dict[tuple[str, str], tuple[int, dict]]` — when `(method, route)` is in it, the
  fake replies that status and body (and still records the request).
- `status: dict` — `GET /status` reply, default
  `{"app_version": version, "ready": True, "project": "", "dirty": False, "busy": "", "presets": {"printer": "Creality K2 Plus 0.4 nozzle", "process": "0.20mm Standard @Creality K2 Plus 0.4 nozzle", "filaments": ["Hyper PLA @Creality K2 Plus 0.4 nozzle"]}, "plates": {"current_plate": 0, "plates": [{"index": 0, "name": "", "objects": 1, "sliced": False}]}, "slice": <idle job>, "export": <idle job>, "override_error": ""}`.
  An idle job is `{"state": "idle", "message": "", "percent": 0, "plate": -1, "started": 0, "path": ""}`.
- `slice_script: list[dict]` and `export_script: list[dict]` — after a `POST /slice`
  (`POST /export`), each `GET /slice` (`GET /export`) pops the next entry, and the last
  entry repeats. Before any `POST` the `GET` returns the idle job. Default `slice_script`:
  `[{"state": "running", "plate": P, "started": 1000, ...}, {"state": "done", "plate": P, "started": 1000, "percent": 100, ...}]`
  with `P` the resolved plate. Default `export_script`: the same with `started: 2000` and
  `"result": {"path": <path>, "size": <bytes>}` on `done`.
- `POST /slice`: plate = body `plate` when present, else `status["plates"]["current_plate"]`
  (the test sets it); reply `{"started": True, "plate": plate}`. `POST /export`: writes
  `tests/fixtures/gcode/creality_k2.gcode` to `win_to_local(remote_root, body["path"])`,
  replies `{"started": True, "plate": body["plate"], "path": body["path"]}`.
  `POST /models`: reply `{"plates": [{"index": 0, "objects": len(paths)}], "objects": [<basename>...]}`.
  `POST /presets`: reply `{"presets": <body>}`. `POST /overrides`: reply
  `{"changed": {k: {"old": None, "new": v} for k, v in body.items()}}`.
- `post_504: set[str]` — for each route in it, the `POST` replies 504
  `{"error": {"code": "unresponsive", "message": "the window did not answer within 30 s; the action can still run"}}`
  and still starts the script.

conftest fixtures:
- `remote_root(tmp_path, monkeypatch)` → `tmp_path / "remote"`; sets env
  `FAKE_REMOTE_ROOT` and `FAKE_SSH_PIDS = tmp_path / "tunnel_pids"`.
- `fake_fork(remote_root)` → a `FakeFork`; writes `automation.json`
  `{"port": fork.port, "token": fork.token, "pid": 4242, "version": "7.0.0.0"}` at
  `remote_root/C/Users/fake/AppData/Local/creality-mcp/datadir/Creality Print/7.3 Alpha/automation.json`;
  creates `remote_root/C/Users/fake/AppData/Local/creality-mcp/jobs`; `close()` on teardown.
- `gui_settings(tmp_path)` → `Settings(app=FIXTURES / "fake_slicer.py", profiles=FIXTURES / "profiles", output=tmp_path / "jobs", gui_host="fakehost", gui_timeout_s=2, ssh=str(FIXTURES / "fake_ssh.py"), scp=str(FIXTURES / "fake_scp.py"), max_jobs=50)`.

**Client behavior (spec §Design 1-6, 8):**
- `_ssh`: argv `[settings.ssh, "-o", "BatchMode=yes", "-o", "ConnectTimeout=5", host, command]`;
  `Popen` with `stdin=DEVNULL, stdout=PIPE, stderr=PIPE`; attach to the handle;
  `communicate(timeout=30)`; on `TimeoutExpired` kill and raise
  `GuiError(f"ssh to {host} timed out after 30 s")`; `FileNotFoundError`/`PermissionError`
  on start → `GuiError(f"cannot start ssh ({settings.ssh}): {exc.strerror}")`; exit 255 →
  `GuiError(f"cannot reach {host} over ssh: {last stderr line}")`; another non-zero exit →
  `GuiError(f"remote command failed on {host}: {last stderr line}")`. Returns stdout text.
- `_roots`: `echo %LOCALAPPDATA%`, `.strip()`; an empty result or one that still contains
  `%` → `GuiError`. Keep a success in `self._base` for the life of the client; never keep a
  failure. Returns `(base + r"\creality-mcp\jobs", base + r"\creality-mcp\datadir")`.
- Session file: `dir /s /b "<data root>\automation.json"`; a non-zero exit other than 255
  there → `GuiError("app not running, or automation_api is off (no automation.json on <host>)")`.
  Exit 255 keeps the `cannot reach {host} over ssh` error (the roots are cached, so a host
  that goes down after the first call fails here, not in `_roots`).
  Take the first non-empty line, `.strip()`; `type "<path>"`; `json.loads`; `port` must be
  an `int`, `token` and `version` `str`, else `GuiError(f"automation.json on {host} is not readable")`.
- Tunnel: `tempfile.mkdtemp(prefix="creality-gui-")` (mode 0700), socket `<dir>/t.sock`;
  argv `[settings.ssh, "-N", "-o", "BatchMode=yes", "-o", "ConnectTimeout=5", "-o", "ExitOnForwardFailure=yes", "-o", "StreamLocalBindUnlink=yes", "-L", f"{sock}:127.0.0.1:{port}", host]`;
  `stdin=DEVNULL, stdout=DEVNULL, stderr=<open file <dir>/ssh.err>`; attach to the handle.
  Wait up to 10 s (checks each 0.05 s) for the socket file; when the process exits first →
  `GuiError(f"cannot reach {host} over ssh: {last line of ssh.err}")`; at 10 s →
  `GuiError(f"ssh tunnel to {host} did not start within 10 s")`. `finally`: kill, `wait(5)`,
  detach, `shutil.rmtree(dir, ignore_errors=True)`.
- HTTP: `_UnixHTTPConnection(http.client.HTTPConnection)` with `connect()` opening an
  `AF_UNIX` socket to the path, timeout 40 s. One connection for each request. Headers:
  `Authorization: Bearer <token>`; for a `POST` `Content-Type: application/json` and the
  JSON body bytes (http.client adds `Content-Length` and `Host: 127.0.0.1`). No `Origin`.
  A reply body that is not a JSON object → `GuiError(f"fork reply to {method} {route} is not JSON (HTTP {status})")`.
  A status >= 400 with `{"error": {"code", "message"}}` →
  `ForkError(status, code, f"{code}: {message}" + extra)`; `extra` is
  `f"; close: {', '.join(close_matches)}"` for `unknown_preset` with a non-empty
  `close_matches`, `" Ask TS to close the dialog in the window."` for `modal`, and
  `" Ask TS to save or discard the change in the window."` for `unsaved_changes` and
  `unsaved_preset`. Any other status >= 400 → `ForkError(status, "http", f"HTTP {status} from {method} {route}")`.
- Liveness (in `_session`, the first request): `GET /status`. Any `ConnectionError`
  (`ConnectionRefusedError`, `ConnectionResetError`, `BrokenPipeError`: the fake or ssh can
  close the channel before the request is sent; `http.client.RemoteDisconnected` is a
  `ConnectionResetError`),
  `http.client.BadStatusLine`, a `ForkError` with status 401, or `app_version != version`
  → `GuiError("app not running (stale automation.json)")`. A later `OSError` or
  `http.client.HTTPException` → `GuiError(f"connection to the window lost: {type(exc).__name__}")`.
- `status()`: no lock; `with self._session(None) as conn: return {**conn.status, "reachable": True}`;
  `except GuiError as exc: return {"reachable": False, "reason": str(exc)}`.
- Log with `logging.getLogger(__name__)` only; never log the token or a request header.

- [ ] **Step 1: Write the fakes and the failing tests** in `tests/test_gui.py`. Each test
  builds `client = GuiClient(gui_settings, poll_s=0.05)`.
  - `test_status_reachable`: `result = client.status()`; `result["reachable"] is True`,
    `result["app_version"] == "7.0.0.0"`, `result["plates"]["current_plate"] == 0`,
    `fake_fork.requests == [("GET", "/status", None)]`.
  - `test_status_host_down` (`monkeypatch.setenv("FAKE_SSH_FAIL", "1")`):
    `reachable is False`, `"fakehost" in result["reason"]`.
  - `test_status_host_down_after_roots_cached`: `client._roots()` succeeds; then
    `FAKE_SSH_FAIL=1`; `reason` contains `cannot reach fakehost`, not `app not running`.
  - `test_status_no_session_file`: delete the `automation.json`; `reachable is False`,
    `"app not running" in reason`.
  - `test_status_stale_port`: rewrite `automation.json` with a closed port (bind a socket
    to `("127.0.0.1", 0)`, read the port, close it); `"stale" in reason`.
  - `test_status_401_hides_token`: rewrite `automation.json` with `"token": "wrong-token-xyz"`;
    `"stale" in reason`, `"wrong-token-xyz" not in reason`, `fake_fork.token not in reason`.
  - `test_status_version_mismatch`: `fake_fork.status["app_version"] = "7.0.0.1"`; `"stale" in reason`.
  - `test_roots_have_no_cr`: `job, data = client._roots()`;
    `job == r"C:\Users\fake\AppData\Local\creality-mcp\jobs"`; no `\r` or `\n` in either.
  - `test_roots_cached_only_on_success`: first call with `FAKE_SSH_FAIL=1` raises
    `GuiError`; unset it; the next `_roots()` succeeds.
  - `test_tunnel_gone_after_call` (read the pids from `tmp_path / "tunnel_pids"`): after `client.status()` and after a stale `status()`, every
    pid in the file satisfies `wait_gone([pid], 5)` (`tests/helpers.py`).
  - `test_constructor_runs_nothing`: `GuiClient(gui_settings.model_copy(update={"ssh": "/nonexistent/ssh"}))`
    does not raise; `.status()` gives `reachable False` and `"cannot start ssh"` in reason.
  - `test_handle_cancel_before_attach`: `h = GuiHandle(); h.cancel()`; start
    `subprocess.Popen(["sleep", "30"])`, `h.attach(p)`; `p.wait(timeout=5)` returns.
- [ ] **Step 2: Run** `uv run python -m pytest -q tests/test_gui.py` — Expected: FAIL
  (`creality_mcp.gui` does not exist).
- [ ] **Step 3: Implement** `creality_mcp/gui.py` as above. Keep each function under 80
  lines. Module docstring: what the module does and that stdout is never written.
- [ ] **Step 4: Run** `uv run python -m pytest -q tests/test_gui.py` and
  `uv run ruff check .` — Expected: PASS, ruff clean. Then `uv run python -m pytest -q`.
- [ ] **Step 5: Commit** `git add creality_mcp/gui.py tests/test_gui.py tests/gui_fakes.py tests/conftest.py tests/fixtures/fake_remote.py tests/fixtures/fake_ssh.py tests/fixtures/fake_scp.py`
  (check `git ls-files -s tests/fixtures/fake_ssh.py` shows mode `100755`)
  `git commit -m "feat(gui): GuiClient transport and status over an ssh tunnel (#9)"`

---

### Task 3: `load_models`, `select_presets`, `set_overrides` and the remote prune

**Files:**
- Modify: `creality_mcp/gui.py`
- Test: `tests/test_gui.py`, `tests/fixtures/` (3MF files are built in `tmp_path` by the
  tests, not committed)

**Interfaces:**
- Consumes: Task 2 `GuiClient._lock`, `_ssh`, `_scp`, `_scp_path`, `_roots`, `_session`,
  `_Conn.post`, `GuiError`, `ForkError`, `GuiHandle`; Task 1 `is_blocked_key`;
  `creality_mcp.slicer.new_job_dir`, `JOB_NAME`, `SliceError`.
- Produces:
  - `GuiClient.load_models(models: list[str], new_project: bool = False, handle: GuiHandle | None = None) -> dict`
    — the fork's `POST /models` reply plus `"job_dir": <local job folder>`.
  - `GuiClient.select_presets(printer: str | None = None, process: str | None = None, filaments: list[str] | None = None, handle: GuiHandle | None = None) -> dict`
    — the fork reply unchanged.
  - `GuiClient.set_overrides(overrides: dict[str, str | int | float | bool], handle: GuiHandle | None = None) -> dict`
    — the fork reply unchanged.
  - `GuiClient._prune_remote(job_root: str, handle: GuiHandle | None) -> None` and
    `GuiClient._new_remote_job(handle: GuiHandle | None) -> tuple[Path, str]` (prunes, makes
    the local job with `new_job_dir(settings.output, settings.max_jobs)`, runs
    `mkdir "<job_root>\<name>"`, returns `(local_job, remote_job_win)`), both used by Task 4.
  - `check_model_paths(models: list[str]) -> list[Path]` and `check_3mf(path: Path) -> None`
    (module functions, raise `GuiError`).

**Behavior (spec §Tools `gui_load_models`, Remote prune):**
- `check_model_paths`: empty list → `GuiError("no model given")`; each path: no NUL, then
  `Path(p).expanduser().resolve()`; must be a file; suffix (lower case) in
  `{".stl", ".obj", ".3mf", ".step", ".stp"}`; two paths with the same `name` →
  `GuiError(f"two models are named {name}; rename one")`. Each `.3mf` → `check_3mf`.
- `check_3mf`: `zipfile.ZipFile` fails (`zipfile.BadZipFile`, `OSError`) →
  `GuiError(f"{name}: not a readable 3MF")`. No `Metadata/project_settings.config` → accept.
  The entry does not read, is not JSON or is not a JSON object →
  `GuiError(f"{name}: its project config is not readable JSON, so it cannot be checked for a post_process script")`.
  `post_process` a non-empty `str`, or a `list` with a non-empty `str` →
  `GuiError(f"{name}: this 3MF has a post_process script in its project config, and the window's export would run it. Strip the key before loading it through Claude.")`.
  `[]`, `[""]` and a missing key are accepted.
- `load_models` order: `check_model_paths` (before any ssh); `with self._lock:`; open
  `_session(handle)`; `_new_remote_job`; copy the models into the local job
  (`shutil.copy2`, names kept); `_scp([<each local copy>], self._scp_path(remote_job + "\\"), settings.gui_timeout_s, handle)`
  — one `scp` call with every file as a source and the remote job folder as the
  destination; `conn.post("/models", {"paths": [remote_job + "\\" + name, ...], "new_project": new_project})`;
  return `{**reply, "job_dir": str(local_job)}`. A `SliceError` from `new_job_dir` →
  `GuiError(str(exc))`.
- `_prune_remote`: `dir /b /ad "<job_root>"`; names matching `JOB_NAME`, sorted; remove the
  oldest `len(names) - (max_jobs - 1)` (when > 0), each with `rmdir /s /q "<job_root>\<name>"`.
  A `GuiError` in the prune → `log.warning("remote prune failed: %s", exc)` and go on.
  Other names are never touched.
- `select_presets`: all three `None` → `GuiError("name at least one of printer, process, filaments")`
  before any ssh; body has only the given keys; `with self._lock:` + `_session` +
  `conn.post("/presets", body)`.
- `set_overrides`: empty → `GuiError("no override given")`; each key with
  `is_blocked_key(key)` → `GuiError(f"setting '{key}' cannot be overridden")` before any
  ssh; then lock + session + `conn.post("/overrides", overrides)` (the dict itself is the
  body).

- [ ] **Step 1: Write the failing tests** (client built as in Task 2; `jobs_dir = remote_root / "C/Users/fake/AppData/Local/creality-mcp/jobs"`; `make_cube` from `tests/helpers.py`):
  - `test_load_models_copies_and_posts`: a cube at `tmp_path / "in" / "my cube ü.stl"`;
    `r = client.load_models([str(cube)])`; exactly one folder under `jobs_dir` that matches
    `JOB_NAME`, holding `my cube ü.stl`; the last request is
    `("POST", "/models", {"paths": [r"C:\Users\fake\AppData\Local\creality-mcp\jobs" + "\\" + job + r"\my cube ü.stl"], "new_project": False})`;
    `r["job_dir"]` is a folder under `gui_settings.output` holding the same file.
  - `test_load_models_modal`: `fake_fork.fail[("POST", "/models")] = (409, {"error": {"code": "modal", "message": "a dialog is open"}})`;
    `pytest.raises(GuiError, match="modal: a dialog is open.*Ask TS")`; then
    `client.select_presets(printer="X")` returns (the lock was released).
  - `test_3mf_checks` parametrized over the config entry
    (`None` = no entry, else the text): `'{"post_process": ["/bin/x"]}'` → refused,
    `'{"post_process": "x"}'` → refused, `'{"post_process": [""]}'` → accepted,
    `'{"post_process": []}'` → accepted, `None` → accepted, `'not json'` → refused,
    `'[1]'` → refused. Build the 3MF with `zipfile.ZipFile(path, "w")` and a
    `3D/3dmodel.model` entry. A refused case asserts that `fake_fork.requests == []` and
    `jobs_dir` has no job folder.
  - `test_3mf_not_zip`: a `.3mf` with text `x` → `GuiError` "not a readable 3MF".
  - `test_model_checks`: `[]` → "no model given"; a `.gcode` path → refused; a missing
    path → refused; two `cube.stl` in two folders → "two models are named cube.stl".
  - `test_remote_prune`: `gui_settings.model_copy(update={"max_jobs": 2})`; create
    `jobs_dir / "20260101T000000Z-aaaaaa"`, `"20260102T000000Z-bbbbbb"`,
    `"20260103T000000Z-cccccc"` and `"smoke"`; `load_models([cube])`; remaining: `smoke`,
    `20260103T000000Z-cccccc` and the new job (3 folders); the two oldest are gone.
  - `test_prune_failure_goes_on`: delete `jobs_dir` (`shutil.rmtree`); the prune's `dir`
    fails and is logged, `mkdir` makes the path, `load_models` succeeds.
  - `test_select_presets_unknown`: `fake_fork.fail[("POST", "/presets")] = (404, {"error": {"code": "unknown_preset", "message": "no process preset 'x'", "close_matches": ["0.20mm A", "0.20mm B"]}})`;
    `match="close: 0.20mm A, 0.20mm B"`.
  - `test_select_presets_unsaved`: 409 `unsaved_preset` → `match="Ask TS"`.
  - `test_select_presets_body`: `select_presets(process="P")` → body `{"process": "P"}`;
    no argument → `GuiError` and `fake_fork.requests == []`.
  - `test_overrides_blocked` parametrized `{"post_process": "x"}`,
    `{"printer_settings_id": "x"}` → `GuiError` "cannot be overridden" and
    `fake_fork.requests == []`.
  - `test_overrides_body`: `set_overrides({"layer_height": 0.28})` → last request
    `("POST", "/overrides", {"layer_height": 0.28})`; the reply has `changed`.
- [ ] **Step 2: Run** `uv run python -m pytest -q tests/test_gui.py` — Expected: the new
  tests FAIL (`AttributeError: load_models`).
- [ ] **Step 3: Implement** the methods and functions above in `creality_mcp/gui.py`.
- [ ] **Step 4: Run** `uv run python -m pytest -q tests/test_gui.py`, `uv run ruff check .` —
  Expected: PASS, clean.
- [ ] **Step 5: Commit** `git add creality_mcp/gui.py tests/test_gui.py`
  `git commit -m "feat(gui): load_models with 3MF check and remote prune, select_presets, set_overrides (#9)"`

---

### Task 4: `GuiClient.slice`

**Files:**
- Modify: `creality_mcp/gui.py`
- Test: `tests/test_gui.py`

**Interfaces:**
- Consumes: Task 2 `_session`, `_Conn.get/post`, `ForkError` (`status`, `code`), `_scp`,
  `_scp_path`, `GuiHandle.cancelled`; Task 3 `_new_remote_job`; Task 1 `used_from_gcode`;
  `creality_mcp.gcode.parse_gcode`; `creality_mcp.slicer.SliceResult`.
- Produces: `GuiClient.slice(plate: int | None = None, handle: GuiHandle | None = None) -> SliceResult`.

**Behavior (spec §Tools `gui_slice` 1-9):**
1. `plate` given and `< 0` → `GuiError("plate is the 0-based index from gui_status plates.plates[].index")`.
   `with self._lock:`, `with self._session(handle) as conn:`.
2. `conn.status["override_error"]` truthy → `GuiError(f"override failed: {override_error}")`
   before any `POST`. `s0 = conn.get("/slice")["started"]`, `e0 = conn.get("/export")["started"]`.
3. `deadline = time.monotonic() + settings.gui_timeout_s`.
4. `POST /slice` with `{}` when `plate is None`, else `{"plate": plate}`. A `ForkError` with
   status 504 → `n = None`; any other error raises. Else `n = reply["plate"]`.
5. `job = self._wait_job(conn, "slice", s0, deadline, handle)`: poll `GET /slice` each
   `poll_s` until `job["started"] != s0` and `job["state"] in ("done", "failed")`. Check
   `handle.cancelled` each round (→ `GuiError("cancelled")`). At the deadline: when
   `started` never changed → `GuiError("the slice did not start yet and can still start in the window; call gui_status before a retry")`;
   else `GuiError(f"the slice is still running after {gui_timeout_s} s and can still finish in the window; call gui_status")`.
   `failed` → `GuiError(f"slice failed: {job['message']}")`. When `n is None`,
   `n = job["plate"]`.
6. `local_job, remote_job = self._new_remote_job(handle)`;
   `remote_path = remote_job + f"\\plate_{n + 1}.gcode"`;
   `POST /export {"plate": n, "path": remote_path}` (504 handled as in step 4);
   `job = self._wait_job(conn, "export", e0, deadline, handle)` (same messages with
   "export"); `failed` → `GuiError(f"export failed: {message}")`.
7. `local = local_job / f"plate_{n + 1}.gcode"`;
   `self._scp([self._scp_path(remote_path)], str(local), max(1.0, deadline - time.monotonic()), handle)`;
   `local.stat().st_size != job["result"]["size"]` →
   `GuiError(f"copied G-code is {a} bytes, the export wrote {b}")`.
8. `stats = parse_gcode(local, plate=n + 1)`;
   `return SliceResult(job_dir=str(local_job), plates=[stats], used={**used_from_gcode(stats), "overrides": {}}, missing_stats=sorted(stats.missing))`.
   Split steps 4-7 into helpers so no function passes 80 lines.

- [ ] **Step 1: Write the failing tests** (client with `poll_s=0.05`; `gui_settings`
  `gui_timeout_s=2`):
  - `test_slice_ok`: `r = client.slice(0)`; `r.plates[0].plate == 1`;
    `r.plates[0].print_time_s == 750` (12m 30s in `creality_k2.gcode`);
    `r.plates[0].filament_g == [4.34]`;
    `r.used == {"printer": "Creality K2 Plus 0.4 nozzle", "process": "0.20mm Standard @Creality K2 Plus 0.4 nozzle", "filaments": ["Hyper PLA @Creality K2 Plus 0.4 nozzle"], "overrides": {}}`;
    `Path(r.job_dir, "plate_1.gcode").is_file()`; the `POST /export` body `path` ends with
    `\plate_1.gcode`.
  - `test_slice_default_plate`: `fake_fork.status["plates"]["current_plate"] = 1`;
    `client.slice()`; the `POST /slice` body is `{}` (no `plate` key); the export path ends
    with `plate_2.gcode`; `r.plates[0].plate == 2`.
  - `test_slice_busy`: `fail[("POST", "/slice")] = (409, {"error": {"code": "busy", "message": "a slice runs"}})` → `match="busy: a slice runs"`.
  - `test_slice_failed`: `slice_script = [{..."state": "failed", "message": "empty plate", "started": 1000, "plate": 0}]`
    → `match="slice failed: empty plate"`.
  - `test_slice_override_error`: `fake_fork.status["override_error"] = "bad value for layer_height"`
    → `match="override failed: bad value for layer_height"`; no `POST /slice` in requests.
  - `test_slice_ignores_previous_done`: before the slice, `fake_fork` idle `GET /slice` is
    `{"state": "done", "started": 500, "plate": 0, ...}`; `slice_script` first entry is the
    same old `done` job (started 500), then running 1000, then done 1000; the result is
    from the new job (at least 3 `GET /slice` after the `POST`).
  - `test_slice_504_then_starts`: `post_504 = {"/slice"}`; `slice_script` = the idle job 3
    times, then running (started 1000, plate 0), then done → succeeds, plate 1.
  - `test_slice_504_never_starts`: `post_504 = {"/slice"}`; `slice_script` = [idle] →
    `match="did not start yet and can still start"`.
  - `test_export_504_then_starts` and `test_export_504_never_starts`: the same with
    `post_504 = {"/export"}` and `export_script` (the fake writes the G-code on the `POST`).
    The `then_starts` case makes its `done` entry carry the right `result.size`
    (`(FIXTURES / "gcode/creality_k2.gcode").stat().st_size`).
  - `test_slice_deadline`: `slice_script = [running]` → `match="still running.*can still finish"`.
  - `test_slice_size_mismatch`: export `done` with `size: 1` → `match="bytes"`.
  - `test_slice_prunes_remote`: as `test_remote_prune` in Task 3 but with `client.slice(0)`.
  - `test_cancel_releases_lock`: `slice_script = [running]`, `gui_timeout_s` 30; run
    `client.slice(0, h)` in a `threading.Thread`; wait until a `GET /slice` after the
    `POST` is in `fake_fork.requests`; `h.cancel()`; then within 5 s
    (`time.monotonic()` around the calls) `client.status()["reachable"] is True` and
    `client.select_presets(printer="X")` returns; `thread.join(5)`; not alive.
  - `test_status_during_slice`: `slice_script = [running]`, `gui_timeout_s` 30; slice in a
    thread; `client.status()` answers within 5 s and shows `slice.state == "running"` (set
    `fake_fork.status["slice"]` to the running job); then cancel the handle and join.
  - `test_nothing_on_stdout(capfd)`: `client.load_models([cube])`, `client.slice(0)`;
    `capfd.readouterr().out == ""`.
  - `test_tunnels_gone_after_slice_error`: after `test_slice_failed`'s setup, every pid in
    `tunnel_pids` is gone (`wait_gone`).
- [ ] **Step 2: Run** `uv run python -m pytest -q tests/test_gui.py` — Expected: the new
  tests FAIL (`AttributeError: slice`).
- [ ] **Step 3: Implement** `slice` and its helpers.
- [ ] **Step 4: Run** `uv run python -m pytest -q tests/test_gui.py`, `uv run ruff check .`
  — Expected: PASS, clean. Run `tests/test_gui.py` 3 times to catch a timing flake.
- [ ] **Step 5: Commit** `git add creality_mcp/gui.py tests/test_gui.py tests/gui_fakes.py`
  `git commit -m "feat(gui): slice with 504 recovery, deadline, export copy and V1 result (#9)"`

---

### Task 5: Server tools, README and the `gui` integration test

**Files:**
- Modify: `creality_mcp/server.py:1-40` (imports, `INSTRUCTIONS`, `TOOL_NAMES`,
  annotations), `build_server` (five tools before `return server`), `_tool_errors`
  (`:199-205`)
- Modify: `README.md` (`## Tools` table, `## Configuration` table, new
  `## Window tools (V1.5)` before `## Limits (V1)`)
- Create: `tests/test_gui_integration.py`
- Test: `tests/test_server.py`

**Interfaces:**
- Consumes: `GuiClient`, `GuiHandle`, `GuiError` and the five client methods from Tasks 2-4.
- Produces: tools `gui_status() -> dict`,
  `gui_load_models(models: list[str], new_project: bool = False) -> dict`,
  `gui_select_presets(printer: str | None = None, process: str | None = None, filaments: list[str] | None = None) -> dict`,
  `gui_set_overrides(overrides: dict[str, str | int | float | bool]) -> dict`,
  `gui_slice(plate: int | None = None) -> dict` (`asdict(SliceResult)`).

**Behavior:**
- `build_server` makes `gui = GuiClient(settings)` once. A helper
  `async def _run_gui(fn, *args)` creates a `GuiHandle`, runs
  `anyio.to_thread.run_sync(functools.partial(fn, *args, handle=handle), abandon_on_cancel=True)`
  inside `with _tool_errors():`, and on `anyio.get_cancelled_exc_class()` logs
  `"gui call cancelled; tunnel killed"`, calls `handle.cancel()` and re-raises.
  `gui_status` runs `gui.status` in a thread (no handle) and never raises a `ToolError`.
- `_tool_errors` catches `(CatalogError, SliceError, GuiError)`.
- `TOOL_NAMES` gains the five names. `_GUI_READ` and `_GUI_WRITE` as in Global Constraints.
- `INSTRUCTIONS` gets three lines, word for word from the spec §Tools:
  `The gui_* tools work in TS's open CrealityPrint window on mandalore. Call gui_status first.`
  `gui_status shows the presets selected in the window. To choose another preset, call gui_select_presets. An unknown name gives the close matches.`
  `list_presets names come from the 7.3.0 AppImage and can differ from the window.`
- Descriptions: `gui_load_models` says that `new_project: false` adds the models to the open
  project; `gui_set_overrides` says that the window applies the change after the reply and
  that `gui_slice` reports an apply failure; `gui_slice` says that `plate` is the 0-based
  `plates.plates[].index` from `gui_status`, default the current plate, and that the
  result's plate number is 1-based as in V1.
- README `## Window tools (V1.5)`: the five tools (one table row each); prerequisites (the
  fork build started with `--datadir C:\Users\tschd\AppData\Local\creality-mcp\datadir`,
  `"automation_api": true` in its config, ssh to `mandalore` with a key); two example
  prompts ("Load cube.stl into the window as a new project and slice it at 0.28 mm layers."
  and "What presets does the window have selected, and how long does the current plate
  print?"); limits (no print, no project save, no app start or close, TS closes dialogs);
  a link to `## Configuration`. The four settings go in the `## Configuration` table.
  `## Limits (V1)` stays.
- `tests/test_gui_integration.py`: `pytestmark = [pytest.mark.gui, <the AppImage skipif from tests/test_integration.py:25-32>]`.
  Module docstring: "Acts in TS's open CrealityPrint window on mandalore. Run alone:
  `pytest -m gui`." One test `test_window_slice_matches_v1(tmp_path)`:
  `client = GuiClient(Settings(output=tmp_path / "gui"))`; `client.status()` not reachable
  → `pytest.skip(reason)`; the K2 default filament is
  `catalog.compatible(catalog.find("machine", K2, None), "filament")[0].name`;
  `load_models([FIXTURES / "cube.stl"], new_project=True)`,
  `select_presets(printer=K2, process="0.20mm Standard @Creality K2 Plus 0.4 nozzle", filaments=[filament])`,
  `set_overrides({"layer_height": 0.28})`, `r = client.slice(0)`. All four calls are in one
  `try`: a `GuiError` whose text contains `unsaved_changes` (from any call; with
  `new_project=True` it comes from `load_models`) → `pytest.skip("window has unsaved changes; TS saves first")`.
  V1: `run_slice(SliceRequest(models=[str(FIXTURES / "cube.stl")], printer=K2, process=<same>, filaments=[filament], overrides={"layer_height": 0.28}), Settings(output=tmp_path / "v1"), catalog)`.
  With `g = r.plates[0]` and `v = v1.plates[0]`, assert
  `abs(g.print_time_s - v.print_time_s) <= 0.10 * v.print_time_s` and the same for
  `sum(g.filament_g)` against `sum(v.filament_g)`.

- [ ] **Step 1: Write the failing tests** in `tests/test_server.py` (reuse `payload`; the
  Task 2 fixtures `gui_settings`, `fake_fork`, `remote_root` from conftest):
  - `test_tool_names` stays; it now fails until the tools exist (10 names).
  - `test_gui_annotations`: from `list_tools`, `gui_status` has `readOnlyHint True` and
    `openWorldHint True`; the other four `readOnlyHint False`, `destructiveHint False`,
    `openWorldHint True`; the V1 five keep `openWorldHint False`.
  - `test_gui_status_tool(gui_settings, fake_fork)`: `call_tool("gui_status", {})` →
    `is_error False`, `payload["reachable"] is True`.
  - Every test below that calls a `gui_*` tool builds the server with `gui_settings` (or a
    `model_copy` of it), never with the `settings` fixture: that one has the default
    `ssh` and host `mandalore`, and a builder must not reach mandalore.
  - `test_gui_status_unreachable(gui_settings, fake_fork)`: `FAKE_SSH_FAIL=1` → `is_error False`,
    `payload["reachable"] is False`.
  - `test_gui_error_is_tool_error(gui_settings)`: `call_tool("gui_set_overrides", {"overrides": {"post_process": "x"}})`
    → `is_error True`, `"cannot be overridden"` in the text.
  - `test_gui_slice_tool(gui_settings, fake_fork)`: server from
    `gui_settings.model_copy(update={"gui_timeout_s": 30})` (the server's client polls each
    1.0 s, so the 2 s test deadline would end the wait during the export);
    `call_tool("gui_slice", {"plate": 0})` → `payload["plates"][0]["plate"] == 1`.
  - `test_missing_ssh_keeps_v1(settings, cube, monkeypatch)`:
    `build_server(settings.model_copy(update={"ssh": "/nonexistent/ssh"}))`; `list_tools`
    has the 10 names; `slice_model` with `FAKE_MODE=ok` works; `gui_status` gives
    `reachable False`.
- [ ] **Step 2: Run** `uv run python -m pytest -q tests/test_server.py` — Expected: FAIL.
- [ ] **Step 3: Implement** the server changes, the README section and
  `tests/test_gui_integration.py`.
- [ ] **Step 4: Run** `uv run python -m pytest -q`, `uv run ruff check .`, and
  `uv run python -m pytest -q -m gui --collect-only` (must list 1 test; never run it
  without `--collect-only`). Confirm the default run shows the gui test as deselected.
  Expected: all pass; record the exact counts in the commit body.
- [ ] **Step 5: Commit** `git add creality_mcp/server.py README.md tests/test_server.py tests/test_gui_integration.py`
  `git commit -m "feat(server): gui_* tools, README window section, gui integration test (#9)"`

## Decisions

- Ruling: scp uses the `host:C:/Users/...` path form — a read-only probe on 2026-12-01
  downloaded with both `C:/` and `/C:/` forms — cost if wrong: one function (`_scp_path`).
- Ruling: `gui_load_models` runs `mkdir` on the remote job and copies the files into it with
  one `scp`, not `scp -r <local job>` — it works when `jobs` does not exist and is the same
  path as `gui_slice` — cost if wrong: one call.
- Ruling: the tools open the session and check liveness before the local job and the copy —
  a stopped app fails fast with no copy — cost if wrong: none.
- Ruling: `GuiClient.status()` itself returns `{reachable: false, reason}` — the server and
  the integration test share it — cost if wrong: a move of four lines.
- Ruling: `GuiClient(settings, poll_s=1.0)` takes the poll interval — the unit tests poll at
  0.05 s — cost if wrong: one argument.
- Ruling: the job wait ends only when `started` differs from the value read before the
  `POST`, for a 200 and for a 504 — a `GET` can still show the previous `done` job — cost if
  wrong: one compare.
- Ruling: the fork replies of `/models`, `/presets` and `/overrides` pass through unchanged
  (plus `job_dir`) — the fork's JSON is the contract, and the unit tests use the fake's
  shape — cost if wrong: a reshaping layer later.
- Ruling: one HTTP connection for each request — the fork's keep-alive is not specified —
  cost if wrong: a few ms per request.
- Ruling: the tunnel's stderr goes to a file in the `0700` temp folder — a pipe could fill
  and block ssh — cost if wrong: one file.
- Ruling: the fakes share `win_to_local` in `tests/fixtures/fake_remote.py`; `FakeFork` is in
  `tests/gui_fakes.py` and its fixtures in `tests/conftest.py` — `test_gui.py` and
  `test_server.py` both use them — cost if wrong: a move.
- Ruling: the cancel and concurrency cases (spec tests 24, 25) run at client level with a
  thread and a `GuiHandle`; the server cancel path copies the `slice_model` pattern — the V1
  server-level cancel test needs a stdio subprocess — cost if wrong: one more test.
- Ruling: spec test 15 for `gui_slice` is `test_slice_prunes_remote` — same check, second
  entry point — cost if wrong: none.
