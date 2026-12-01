"""Drive the fork's /automation/v1/ API in TS's CrealityPrint window on a remote Windows host.

Each call reads remote facts and the session file with `ssh <host> <cmd command>`, opens one
`ssh -N -L <unix socket>:127.0.0.1:<port>` tunnel, talks HTTP over the Unix socket, and
closes the tunnel in a `finally`. Files travel with `scp`.

Stdout is the MCP channel: this module never writes to it. Every child process gets
`stdin=DEVNULL` and its stdout on a pipe or `DEVNULL`. The token is never logged, never put
in a result and never put in an error message.
"""

import contextlib
import http.client
import json
import logging
import shutil
import socket
import subprocess
import tempfile
import threading
import time
import zipfile
from collections.abc import Iterator
from pathlib import Path
from xml.etree import ElementTree

from creality_mcp.gcode import parse_gcode
from creality_mcp.overrides import is_blocked_key
from creality_mcp.settings import Settings
from creality_mcp.slicer import JOB_NAME, SliceError, SliceResult, new_job_dir, used_from_gcode

log = logging.getLogger(__name__)

CMD_TIMEOUT_S = 30
TUNNEL_WAIT_S = 10
HTTP_TIMEOUT_S = 40
FORBIDDEN_PATH_CHARS = '"%&|^<>\r\n\x00'
STALE = "app not running (stale automation.json)"
SSH_OPTS = ["-o", "BatchMode=yes", "-o", "ConnectTimeout=5"]
MODEL_SUFFIXES = {".stl", ".obj", ".3mf", ".step", ".stp"}
PROJECT_CONFIG = "Metadata/project_settings.config"


class GuiError(Exception):
    """A failure whose message is safe to show Claude."""


class ForkError(GuiError):
    """An error reply of the fork."""

    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status = status
        self.code = code


class GuiHandle:
    """Lets another thread kill the child processes of one gui call. A process attached
    after `cancel()` is killed at once."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._procs: list[subprocess.Popen] = []
        self._cancelled = False

    @property
    def cancelled(self) -> bool:
        with self._lock:
            return self._cancelled

    def attach(self, proc: subprocess.Popen) -> None:
        with self._lock:
            self._procs.append(proc)
            if self._cancelled:
                _kill(proc)

    def detach(self, proc: subprocess.Popen) -> None:
        with self._lock:
            if proc in self._procs:
                self._procs.remove(proc)

    def cancel(self) -> None:
        with self._lock:
            self._cancelled = True
            for proc in self._procs:
                _kill(proc)


def _kill(proc: subprocess.Popen) -> None:
    with contextlib.suppress(OSError):
        proc.kill()


def _last_line(text: str) -> str:
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    return lines[-1] if lines else "no output"


def _check_remote_path(path: str) -> str:
    """The client builds `cmd` commands only from paths free of cmd metacharacters."""
    if any(c in path for c in FORBIDDEN_PATH_CHARS):
        raise GuiError("remote path has a character that cmd.exe could misread")
    return path


def _norm_entry(entry: str) -> str:
    """Zip entry name as a loader that ignores case and accepts backslashes reads it."""
    return entry.replace("\\", "/").lstrip("/").casefold()


# The loader reads embedded presets by name prefix only, whatever the suffix
# (CrealityPrint bbs_3mf.cpp:2571-2583).
_PRESET_PREFIXES = (
    "metadata/print_setting_",
    "metadata/process_settings_",
    "metadata/filament_settings_",
    "metadata/machine_settings_",
)


def _settings_entry(entry: str) -> bool:
    """An entry the loader can read as settings: each metadata/*.config, and each name
    with an embedded-preset prefix."""
    return entry.startswith("metadata/") and (
        entry.endswith(".config") or entry.startswith(_PRESET_PREFIXES)
    )


def _scripted(post: object) -> bool:
    if isinstance(post, list):
        return any(isinstance(p, str) and p for p in post)
    return isinstance(post, str) and bool(post)


def _json_scripted(node: object) -> bool:
    """True when a decoded JSON value holds a post_process key with a script, at any depth."""
    if isinstance(node, dict):
        return any(
            (str(k).casefold() == "post_process" and _scripted(v)) or _json_scripted(v)
            for k, v in node.items()
        )
    if isinstance(node, list):
        return any(_json_scripted(v) for v in node)
    return False


class _DuplicateKey(ValueError):
    pass


def _no_duplicates(pairs: list[tuple[str, object]]) -> dict[str, object]:
    keys = [k.casefold() for k, _ in pairs]
    if len(keys) != len(set(keys)):
        raise _DuplicateKey
    return dict(pairs)


def _local_name(tag: object) -> str:
    """XML tag or attribute value without a `{namespace}` or a `prefix:` part."""
    return str(tag).rpartition("}")[2].rpartition(":")[2].casefold()


def _other_config_scripted(raw: bytes) -> bool:
    """Decode a non-project `Metadata/*.config` as the loaders do and report a post_process
    with a script. Fail closed: an entry that is not UTF-8, not strict JSON with unique keys,
    not DTD-free XML, and not made only of comment and `key = value` lines counts as
    scripted, because an unread file is not a checked file."""
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return True
    try:
        return _json_scripted(json.loads(text, object_pairs_hook=_no_duplicates))
    except _DuplicateKey:
        return True
    except ValueError:
        pass
    if text.lstrip().startswith("<"):
        if "<!" in text.replace("<![CDATA[", ""):
            return True  # a DTD could define entities; with none, only char refs expand
        try:
            root = ElementTree.fromstring(text)  # noqa: S314 - no DTD, checked above
        except ElementTree.ParseError:
            return True
        return any(
            any(_local_name(n) == "post_process" for n in (el.tag, el.get("key", "")))
            and _scripted(el.get("value", el.text or "").strip())
            for el in root.iter()
        )
    seen = 0
    for line in text.splitlines():
        body = line.strip()
        if not body:
            continue
        key, sep, value = body.lstrip(";# \t").partition("=")
        if not sep:
            if body.startswith((";", "#")):
                continue  # a plain comment
            return True  # a line that is no comment and no key = value
        if key.strip().casefold() == "post_process":
            seen += 1
            if seen > 1 or _scripted(value.strip()):
                return True
    return False


def check_3mf(path: Path) -> None:
    """Refuse a 3MF whose project config holds a post_process script: the window's export
    would run it.

    Every entry is read with its name normalised (case, backslashes), so a second copy of
    the config under another spelling cannot hide a script from this check. More than one
    project config is refused, and any other `Metadata/*.config` that names post_process
    is refused too.
    """
    name = path.name
    project = PROJECT_CONFIG.casefold()
    try:
        with zipfile.ZipFile(path) as z:
            configs = [
                (_norm_entry(i.filename), z.read(i))
                for i in z.infolist()
                if _settings_entry(_norm_entry(i.filename))
            ]
    except (zipfile.BadZipFile, OSError) as exc:
        raise GuiError(f"{name}: not a readable 3MF") from exc
    except (RuntimeError, EOFError, zipfile.LargeZipFile, NotImplementedError):
        raise GuiError(_unreadable_config(name)) from None
    projects = [raw for entry, raw in configs if entry == project]
    if len(projects) > 1:
        raise GuiError(
            f"{name}: this 3MF has {len(projects)} project configs, so it cannot be "
            "checked for a post_process script. Save it again in CrealityPrint."
        )
    for entry, raw in configs:
        if entry != project and _other_config_scripted(raw):
            raise GuiError(
                f"{name}: {entry} sets post_process or cannot be read, so the 3MF cannot be "
                "checked for a script. Save it again in CrealityPrint."
            )
    if not projects:
        return
    try:
        config = json.loads(projects[0], object_pairs_hook=_no_duplicates)
    except ValueError:
        raise GuiError(_unreadable_config(name)) from None
    if not isinstance(config, dict):
        raise GuiError(_unreadable_config(name))
    if _scripted(config.get("post_process")):
        raise GuiError(
            f"{name}: this 3MF has a post_process script in its project config, and the "
            "window's export would run it. Strip the key before loading it through Claude."
        )


def _unreadable_config(name: str) -> str:
    return (
        f"{name}: its project config is not readable JSON, so it cannot be checked for a "
        "post_process script"
    )


def check_model_paths(models: list[str]) -> list[Path]:
    if not models:
        raise GuiError("no model given")
    paths: list[Path] = []
    seen: set[str] = set()
    for text in models:
        if "\x00" in text:
            raise GuiError("a model path has a NUL character")
        path = Path(text).expanduser().resolve()
        if not path.is_file():
            raise GuiError(f"{text}: not a file")
        if path.suffix.lower() not in MODEL_SUFFIXES:
            raise GuiError(
                f"{path.name}: not a supported model (use {', '.join(sorted(MODEL_SUFFIXES))})"
            )
        # The remote side is Windows (NTFS): names that differ only in case are one file.
        if path.name.lower() in seen:
            raise GuiError(f"two models are named {path.name}; rename one")
        seen.add(path.name.lower())
        if path.suffix.lower() == ".3mf":
            check_3mf(path)
        paths.append(path)
    return paths


def _started(job: dict) -> object:
    """A job's start time. The fork leaves out "started" until the job has run: that is 0."""
    return job.get("started", 0)


def _field(reply: object, *keys: str, route: str) -> object:
    """Walk `keys` into a fork reply. A missing key or a wrong type is a GuiError."""
    value = reply
    for key in keys:
        try:
            value = value[key]  # type: ignore[index]
        except (KeyError, TypeError, IndexError) as exc:
            raise GuiError(f"fork reply to {route} has no '{key}'") from exc
    return value


class _UnixHTTPConnection(http.client.HTTPConnection):
    def __init__(self, path: str):
        super().__init__("127.0.0.1", timeout=HTTP_TIMEOUT_S)
        self._path = path

    def connect(self) -> None:
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.settimeout(HTTP_TIMEOUT_S)
        sock.connect(self._path)
        self.sock = sock


def _fork_error(status: int, method: str, route: str, body: dict) -> ForkError:
    err = body.get("error")
    if not isinstance(err, dict) or not isinstance(err.get("code"), str):
        return ForkError(status, "http", f"HTTP {status} from {method} {route}")
    code, message = err["code"], str(err.get("message", ""))
    extra = ""
    close = err.get("close_matches")
    if code == "unknown_preset" and isinstance(close, list) and close:
        extra = f"; close: {', '.join(str(c) for c in close)}"
    elif code == "modal":
        extra = " Ask TS to close the dialog in the window."
    elif code in ("unsaved_changes", "unsaved_preset"):
        extra = " Ask TS to save or discard the change in the window."
    return ForkError(status, code, f"{code}: {message}{extra}")


class _Conn:
    """HTTP to the fork over the tunnel's Unix socket; one connection for each request."""

    def __init__(self, sock_path: str, token: str):
        self._sock = sock_path
        self._token = token
        self.status: dict = {}

    def _request(self, method: str, route: str, body: dict | None) -> dict:
        headers = {"Authorization": f"Bearer {self._token}"}
        data = None
        if method == "POST":
            headers["Content-Type"] = "application/json"
            data = json.dumps(body or {}).encode()
        conn = _UnixHTTPConnection(self._sock)
        try:
            conn.request(method, f"/automation/v1{route}", body=data, headers=headers)
            resp = conn.getresponse()
            raw = resp.read()
        finally:
            conn.close()
        try:
            parsed = json.loads(raw)
        except ValueError:
            parsed = None
        if not isinstance(parsed, dict):
            raise GuiError(f"fork reply to {method} {route} is not JSON (HTTP {resp.status})")
        if resp.status >= 400:
            raise _fork_error(resp.status, method, route, parsed)
        return parsed

    def _call(self, method: str, route: str, body: dict | None) -> dict:
        try:
            return self._request(method, route, body)
        except (OSError, http.client.HTTPException) as exc:
            raise GuiError(f"connection to the window lost: {type(exc).__name__}") from exc

    def get(self, route: str) -> dict:
        return self._call("GET", route, None)

    def post(self, route: str, body: dict) -> dict:
        return self._call("POST", route, body)


class GuiClient:
    """Blocking client for the gui tools. The constructor runs no process."""

    def __init__(self, settings: Settings, poll_s: float = 1.0):
        self.settings = settings
        self.poll_s = poll_s
        self._lock = threading.Lock()  # write lock; the write methods take it
        self._base: str | None = None

    # --- child processes -----------------------------------------------------------------

    def _spawn(self, argv: list[str], handle: GuiHandle | None, **kwargs) -> subprocess.Popen:
        try:
            proc = subprocess.Popen(  # noqa: S603 - argv list, no shell
                argv, stdin=subprocess.DEVNULL, **kwargs
            )
        except OSError as exc:
            raise GuiError(f"cannot start ssh ({argv[0]}): {exc.strerror}") from exc
        if handle is not None:
            handle.attach(proc)
        return proc

    def _communicate(
        self, argv: list[str], handle: GuiHandle | None, timeout: float, what: str
    ) -> tuple[int, str, str]:
        host = self.settings.gui_host
        proc = self._spawn(argv, handle, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        try:
            out, err = proc.communicate(timeout=timeout)
        except subprocess.TimeoutExpired as exc:
            _kill(proc)
            proc.communicate()
            raise GuiError(f"{what} to {host} timed out after {int(timeout)} s") from exc
        finally:
            if handle is not None:
                handle.detach(proc)
        return proc.returncode, out.decode("utf-8", "replace"), err.decode("utf-8", "replace")

    def _run(self, command: str, handle: GuiHandle | None = None) -> tuple[int, str, str]:
        """Run one remote command. Raises on a failed start, a timeout and exit 255."""
        s = self.settings
        argv = [s.ssh, *SSH_OPTS, s.gui_host, command]
        rc, out, err = self._communicate(argv, handle, CMD_TIMEOUT_S, "ssh")
        if rc == 255:
            raise GuiError(f"cannot reach {s.gui_host} over ssh: {_last_line(err)}")
        return rc, out, err

    def _ssh(self, command: str, handle: GuiHandle | None = None) -> str:
        rc, out, err = self._run(command, handle)
        if rc != 0:
            raise GuiError(f"remote command failed on {self.settings.gui_host}: {_last_line(err)}")
        return out

    def _scp(
        self, srcs: list[str], dst: str, timeout: float, handle: GuiHandle | None = None
    ) -> None:
        s = self.settings
        argv = [s.scp, *SSH_OPTS, *srcs, dst]
        rc, _out, err = self._communicate(argv, handle, timeout, "scp")
        if rc == 255:
            raise GuiError(f"cannot reach {s.gui_host} over scp: {_last_line(err)}")
        if rc != 0:
            raise GuiError(f"copy failed: {_last_line(err)}")

    def _scp_path(self, win_path: str) -> str:
        return f"{self.settings.gui_host}:{win_path.replace(chr(92), '/')}"

    # --- remote facts and session --------------------------------------------------------

    def _roots(self) -> tuple[str, str]:
        if self._base is None:
            base = self._ssh("echo %LOCALAPPDATA%").strip()
            if not base or "%" in base:
                raise GuiError(f"cannot read LOCALAPPDATA on {self.settings.gui_host}")
            self._base = base
        return self._base + r"\creality-mcp\jobs", self._base + r"\creality-mcp\datadir"

    def _read_session(self, handle: GuiHandle | None) -> tuple[int, str, str]:
        host = self.settings.gui_host
        data_root = _check_remote_path(self._roots()[1])
        rc, out, _ = self._run(f'dir /s /b "{data_root}\\automation.json"', handle)
        lines = [line.strip() for line in out.splitlines() if line.strip()]
        if rc != 0 or not lines:
            raise GuiError(
                f"app not running, or automation_api is off (no automation.json on {host})"
            )
        text = self._ssh(f'type "{_check_remote_path(lines[0])}"', handle)
        try:
            doc = json.loads(text)
            port, token, version = doc["port"], doc["token"], doc["version"]
        except (ValueError, KeyError, TypeError):
            raise GuiError(f"automation.json on {host} is not readable") from None
        if not (isinstance(port, int) and isinstance(token, str) and isinstance(version, str)):
            raise GuiError(f"automation.json on {host} is not readable")
        return port, token, version

    # --- tunnel and session --------------------------------------------------------------

    @contextlib.contextmanager
    def _tunnel(self, port: int, handle: GuiHandle | None) -> Iterator[str]:
        s = self.settings
        folder = Path(tempfile.mkdtemp(prefix="creality-gui-"))
        sock = folder / "t.sock"
        argv = [
            s.ssh, "-N", *SSH_OPTS, "-o", "ExitOnForwardFailure=yes",
            "-o", "StreamLocalBindUnlink=yes", "-L", f"{sock}:127.0.0.1:{port}", s.gui_host,
        ]  # fmt: skip
        proc = None
        try:
            with open(folder / "ssh.err", "wb") as err:
                proc = self._spawn(argv, handle, stdout=subprocess.DEVNULL, stderr=err)
            self._wait_socket(proc, sock, folder / "ssh.err", handle)
            yield str(sock)
        finally:
            if proc is not None:
                _kill(proc)
                with contextlib.suppress(subprocess.TimeoutExpired):
                    proc.wait(5)
                if handle is not None:
                    handle.detach(proc)
            shutil.rmtree(folder, ignore_errors=True)

    def _wait_socket(
        self, proc: subprocess.Popen, sock: Path, err_file: Path, handle: GuiHandle | None
    ) -> None:
        host = self.settings.gui_host
        deadline = time.monotonic() + TUNNEL_WAIT_S
        while not sock.exists():
            if handle is not None and handle.cancelled:
                raise GuiError("cancelled")
            if proc.poll() is not None:
                text = err_file.read_text(errors="replace") if err_file.exists() else ""
                raise GuiError(f"cannot reach {host} over ssh: {_last_line(text)}")
            if time.monotonic() >= deadline:
                raise GuiError(f"ssh tunnel to {host} did not start within 10 s")
            time.sleep(0.05)

    @contextlib.contextmanager
    def _session(self, handle: GuiHandle | None) -> Iterator[_Conn]:
        port, token, version = self._read_session(handle)
        with self._tunnel(port, handle) as sock:
            conn = _Conn(sock, token)
            try:
                conn.status = conn._request("GET", "/status", None)
            except (ConnectionError, http.client.BadStatusLine):
                raise GuiError(STALE) from None
            except ForkError as exc:
                if exc.status == 401:
                    raise GuiError(STALE) from None
                raise
            except (OSError, http.client.HTTPException) as exc:
                raise GuiError(f"connection to the window lost: {type(exc).__name__}") from exc
            if conn.status.get("app_version") != version:
                raise GuiError(STALE)
            yield conn

    # --- remote job folders --------------------------------------------------------------

    def _prune_remote(self, job_root: str, handle: GuiHandle | None) -> None:
        """Delete the oldest job folders on the host beyond `max_jobs - 1`. Never raises."""
        try:
            root = _check_remote_path(job_root)
            out = self._ssh(f'dir /b /ad "{root}"', handle)
            names = sorted(
                n for n in (line.strip() for line in out.splitlines()) if JOB_NAME.match(n)
            )
            for name in names[: max(0, len(names) - (self.settings.max_jobs - 1))]:
                self._ssh(f'rmdir /s /q "{root}\\{name}"', handle)
        except GuiError as exc:
            log.warning("remote prune failed: %s", exc)

    def _new_remote_job(self, handle: GuiHandle | None) -> tuple[Path, str]:
        job_root = self._roots()[0]
        self._prune_remote(job_root, handle)
        try:
            local_job = new_job_dir(self.settings.output, self.settings.max_jobs)
        except SliceError as exc:
            raise GuiError(str(exc)) from exc
        remote_job = f"{job_root}\\{local_job.name}"
        self._ssh(f'mkdir "{_check_remote_path(remote_job)}"', handle)
        return local_job, remote_job

    # --- write tools ---------------------------------------------------------------------

    def load_models(
        self, models: list[str], new_project: bool = False, handle: GuiHandle | None = None
    ) -> dict:
        paths = check_model_paths(models)
        with self._lock, self._session(handle) as conn:
            local_job, remote_job = self._new_remote_job(handle)
            copies = []
            for path in paths:
                copies.append(Path(shutil.copy2(path, local_job / path.name)))
            self._scp(
                [str(c) for c in copies],
                self._scp_path(remote_job + "\\"),
                self.settings.gui_timeout_s,
                handle,
            )
            body = {"paths": [f"{remote_job}\\{p.name}" for p in paths], "new_project": new_project}
            reply = conn.post("/models", body)
        return {**reply, "job_dir": str(local_job)}

    def select_presets(
        self,
        printer: str | None = None,
        process: str | None = None,
        filaments: list[str] | None = None,
        handle: GuiHandle | None = None,
    ) -> dict:
        given = {"printer": printer, "process": process, "filaments": filaments}
        body = {k: v for k, v in given.items() if v is not None}
        if not body:
            raise GuiError("name at least one of printer, process, filaments")
        with self._lock, self._session(handle) as conn:
            return conn.post("/presets", body)

    def set_overrides(
        self, overrides: dict[str, str | int | float | bool], handle: GuiHandle | None = None
    ) -> dict:
        if not overrides:
            raise GuiError("no override given")
        for key in overrides:
            if is_blocked_key(key):
                raise GuiError(f"setting '{key}' cannot be overridden")
        with self._lock, self._session(handle) as conn:
            return conn.post("/overrides", overrides)

    def slice(self, plate: int | None = None, handle: GuiHandle | None = None) -> SliceResult:
        if plate is not None and plate < 0:
            raise GuiError("plate is the 0-based index from gui_status plates.plates[].index")
        with self._lock, self._session(handle) as conn:
            override_error = conn.status.get("override_error")
            if override_error:
                raise GuiError(f"override failed: {override_error}")
            s0 = _started(conn.get("/slice"))
            e0 = _started(conn.get("/export"))
            deadline = time.monotonic() + self.settings.gui_timeout_s
            n = self._start_slice(conn, plate)
            job = self._wait_job(conn, "slice", s0, deadline, handle)
            if n is None:
                n = _field(job, "plate", route="/slice")
            local_job, remote_job = self._new_remote_job(handle)
            remote_path = f"{remote_job}\\plate_{n + 1}.gcode"
            self._start_export(conn, n, remote_path)
            job = self._wait_job(conn, "export", e0, deadline, handle)
            local = local_job / f"plate_{n + 1}.gcode"
            self._fetch_gcode(local, remote_path, job, deadline, handle)
        stats = parse_gcode(local, plate=n + 1)
        return SliceResult(
            job_dir=str(local_job),
            plates=[stats],
            used={**used_from_gcode(stats), "overrides": {}},
            missing_stats=sorted(stats.missing),
        )

    @staticmethod
    def _post_start(conn: _Conn, route: str, body: dict) -> dict | None:
        """POST a start route. A 504 means the window may still start it: return None."""
        try:
            return conn.post(route, body)
        except ForkError as exc:
            if exc.status == 504:
                return None
            raise

    def _start_slice(self, conn: _Conn, plate: int | None) -> int | None:
        reply = self._post_start(conn, "/slice", {} if plate is None else {"plate": plate})
        return None if reply is None else _field(reply, "plate", route="/slice")

    def _start_export(self, conn: _Conn, n: int, remote_path: str) -> None:
        self._post_start(conn, "/export", {"plate": n, "path": remote_path})

    def _wait_job(
        self, conn: _Conn, kind: str, first: int, deadline: float, handle: GuiHandle | None
    ) -> dict:
        """Poll GET /<kind> until a job newer than `first` is done. Returns it."""
        job: dict = {}
        while True:
            if handle is not None and handle.cancelled:
                raise GuiError("cancelled")
            job = conn.get(f"/{kind}")
            route = f"/{kind}"
            started = _started(job)
            if started != first and _field(job, "state", route=route) in ("done", "failed"):
                break
            if time.monotonic() >= deadline:
                raise GuiError(self._deadline_message(kind, started != first))
            time.sleep(self.poll_s)
        if job["state"] == "failed":
            raise GuiError(f"{kind} failed: {job.get('message', '')}")
        return job

    def _deadline_message(self, kind: str, started: bool) -> str:
        if not started:
            return (
                f"the {kind} did not start yet and can still start in the window; "
                "call gui_status before a retry"
            )
        return (
            f"the {kind} is still running after {self.settings.gui_timeout_s} s "
            "and can still finish in the window; call gui_status"
        )

    def _fetch_gcode(
        self, local: Path, remote_path: str, job: dict, deadline: float, handle: GuiHandle | None
    ) -> None:
        self._scp(
            [self._scp_path(remote_path)], str(local), max(1.0, deadline - time.monotonic()), handle
        )
        size = local.stat().st_size
        expected = _field(job, "result", "size", route="/export")
        if size != expected:
            raise GuiError(f"copied G-code is {size} bytes, the export wrote {expected}")

    # --- public --------------------------------------------------------------------------

    def status(self) -> dict:
        try:
            with self._session(None) as conn:
                return {**conn.status, "reachable": True}
        except GuiError as exc:
            return {"reachable": False, "reason": str(exc)}
