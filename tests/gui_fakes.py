"""A fake of the fork's /automation/v1/ API (the 2041512c routes and JSON keys)."""

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from tests.fixtures.fake_remote import win_to_local

PREFIX = "/automation/v1"
GCODE = Path(__file__).parent / "fixtures" / "gcode" / "creality_k2.gcode"


def idle_job() -> dict:
    # The fork leaves out "started" until a job has run (AutomationApi.cpp JobState::to_json).
    return {"state": "idle", "message": "", "percent": 0, "plate": -1, "path": ""}


class FakeFork:
    def __init__(
        self,
        remote_root: Path,
        token: str = "tok-secret-123",  # noqa: S107
        version: str = "7.0.0.0",
    ):
        self.remote_root = remote_root
        self.token = token
        self.version = version
        self.requests: list[tuple[str, str, dict | None]] = []
        self.fail: dict[tuple[str, str], tuple[int, dict]] = {}
        self.post_504: set[str] = set()
        self.status: dict = {
            "app_version": version,
            "ready": True,
            "project": "",
            "dirty": False,
            "busy": "",
            "presets": {
                "printer": "Creality K2 Plus 0.4 nozzle",
                "process": "0.20mm Standard @Creality K2 Plus 0.4 nozzle",
                "filaments": ["Hyper PLA @Creality K2 Plus 0.4 nozzle"],
            },
            "plates": {
                "current_plate": 0,
                "plates": [{"index": 0, "name": "", "objects": 1, "sliced": False}],
            },
            "slice": idle_job(),
            "export": idle_job(),
            "override_error": "",
        }
        self.slice_script: list[dict] | None = None
        self.export_script: list[dict] | None = None
        self._active: dict[str, list[dict] | None] = {"slice": None, "export": None}
        self._lock = threading.Lock()
        fork = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def _reply(self, status: int, body: dict) -> None:
                data = json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def _handle(self, method: str) -> None:
                length = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(length) if length else b""
                body = json.loads(raw) if raw else None
                route = self.path.removeprefix(PREFIX)
                with fork._lock:
                    fork.requests.append((method, route, body))
                    if self.headers.get("Authorization") != f"Bearer {fork.token}":
                        self._reply(401, _err("unauthorized", "bad token"))
                        return
                    status, reply = fork._dispatch(method, route, body)
                self._reply(status, reply)

            def do_GET(self):
                self._handle("GET")

            def do_POST(self):
                self._handle("POST")

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._server.daemon_threads = True
        self.port: int = self._server.server_address[1]
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()

    def close(self) -> None:
        self._server.shutdown()
        self._server.server_close()

    # --- routing -------------------------------------------------------------------------

    def _dispatch(self, method: str, route: str, body: dict | None) -> tuple[int, dict]:
        if (method, route) in self.fail:
            return self.fail[(method, route)]
        if method == "GET":
            return self._get(route)
        return self._post(route, body or {})

    def _get(self, route: str) -> tuple[int, dict]:
        if route == "/status":
            return 200, self.status
        if route in ("/slice", "/export"):
            return 200, self._next_job(route[1:])
        return 404, _err("not_found", route)

    def _next_job(self, kind: str) -> dict:
        script = self._active[kind]
        if not script:
            return idle_job()
        return script.pop(0) if len(script) > 1 else script[0]

    def _post(self, route: str, body: dict) -> tuple[int, dict]:
        handlers = {
            "/models": self._post_models,
            "/presets": lambda b: (200, {"presets": b}),
            "/overrides": lambda b: (
                200,
                {"changed": {k: {"old": None, "new": v} for k, v in b.items()}},
            ),
            "/slice": self._post_slice,
            "/export": self._post_export,
        }
        if route not in handlers:
            return 404, _err("not_found", route)
        status, reply = handlers[route](body)
        if route in self.post_504:
            return 504, _err(
                "unresponsive",
                "the window did not answer within 30 s; the action can still run",
            )
        return status, reply

    def _post_models(self, body: dict) -> tuple[int, dict]:
        paths = body.get("paths", [])
        names = [p.replace("/", "\\").rsplit("\\", 1)[-1] for p in paths]
        return 200, {"plates": [{"index": 0, "objects": len(paths)}], "objects": names}

    def _post_slice(self, body: dict) -> tuple[int, dict]:
        plate = body.get("plate", self.status["plates"]["current_plate"])
        script = self.slice_script
        if script is None:
            script = [
                {**idle_job(), "state": "running", "plate": plate, "started": 1000},
                {**idle_job(), "state": "done", "plate": plate, "started": 1000, "percent": 100},
            ]
        self._active["slice"] = [dict(s) for s in script]
        return 200, {"started": True, "plate": plate}

    def _post_export(self, body: dict) -> tuple[int, dict]:
        path = body["path"]
        local = win_to_local(self.remote_root, path)
        local.parent.mkdir(parents=True, exist_ok=True)
        data = GCODE.read_bytes()
        local.write_bytes(data)
        script = self.export_script
        if script is None:
            plate = body["plate"]
            script = [
                {**idle_job(), "state": "running", "plate": plate, "started": 2000},
                {
                    **idle_job(),
                    "state": "done",
                    "plate": plate,
                    "started": 2000,
                    "percent": 100,
                    "result": {"path": path, "size": len(data)},
                },
            ]
        self._active["export"] = [dict(s) for s in script]
        return 200, {"started": True, "plate": body["plate"], "path": path}


def _err(code: str, message: str) -> dict:
    return {"error": {"code": code, "message": message}}
