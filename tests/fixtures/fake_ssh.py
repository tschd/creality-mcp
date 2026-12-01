#!/usr/bin/env python3
"""Fake ssh: runs the few cmd.exe commands the client uses against FAKE_REMOTE_ROOT, or
forwards a Unix socket to 127.0.0.1:<port> (the -L form)."""

import contextlib
import os
import re
import shutil
import socket
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from fake_remote import LOCALAPPDATA, local_to_win, win_to_local


def parse(argv):
    spec = None
    rest = []
    i = 0
    while i < len(argv):
        a = argv[i]
        if a == "-o":
            i += 2
            continue
        if a == "-N":
            i += 1
            continue
        if a == "-L":
            spec = argv[i + 1]
            i += 2
            continue
        rest.append(a)
        i += 1
    return spec, rest[0], " ".join(rest[1:])


def pump(src, dst):
    try:
        while True:
            data = src.recv(65536)
            if not data:
                break
            dst.sendall(data)
    except OSError:
        pass
    finally:
        with contextlib.suppress(OSError):
            dst.shutdown(socket.SHUT_WR)


def handle(conn, port):
    try:
        up = socket.create_connection(("127.0.0.1", port), timeout=5)
    except OSError:
        conn.close()
        return
    threading.Thread(target=pump, args=(conn, up), daemon=True).start()
    pump(up, conn)
    up.close()
    conn.close()


def tunnel(spec):
    sock_path, _, port = spec.rsplit(":", 2)
    pids = os.environ.get("FAKE_SSH_PIDS")
    if pids:
        with open(pids, "a") as f:
            f.write(f"{os.getpid()}\n")
    print("fake ssh: tunnel up", flush=True)
    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    srv.bind(sock_path + ".tmp")
    srv.listen(8)
    os.rename(sock_path + ".tmp", sock_path)
    while True:
        conn, _ = srv.accept()
        threading.Thread(target=handle, args=(conn, int(port)), daemon=True).start()
        time.sleep(0)


def out(text):
    sys.stdout.write(text.replace("\n", "\r\n"))
    sys.stdout.flush()


def fail(msg, code=1):
    sys.stderr.write(msg + "\r\n")
    sys.exit(code)


def quoted(command):
    m = re.search(r'"([^"]*)"', command)
    return m.group(1) if m else ""


def run(command, root):
    if command.startswith("echo %LOCALAPPDATA%"):
        out(LOCALAPPDATA + "\n")
    elif command.startswith("dir /s /b"):
        base = win_to_local(root, quoted(command)).parent
        found = sorted(base.rglob("automation.json")) if base.is_dir() else []
        if not found:
            fail("File Not Found")
        out("".join(local_to_win(root, p) + "\n" for p in found))
    elif command.startswith("type "):
        path = win_to_local(root, quoted(command))
        if not path.is_file():
            fail("The system cannot find the file specified.")
        out(path.read_text())
    elif command.startswith("dir /b /ad"):
        path = win_to_local(root, quoted(command))
        if not path.is_dir():
            fail("File Not Found")
        out("".join(p.name + "\n" for p in sorted(path.iterdir()) if p.is_dir()))
    elif command.startswith("rmdir /s /q"):
        shutil.rmtree(win_to_local(root, quoted(command)))
    elif command.startswith("mkdir "):
        try:
            win_to_local(root, quoted(command)).mkdir(parents=True, exist_ok=False)
        except FileExistsError:
            fail("A subdirectory or file already exists.")
    else:
        fail("fake ssh: unknown command", 2)


def main():
    spec, host, command = parse(sys.argv[1:])
    if os.environ.get("FAKE_SSH_FAIL") == "1":
        fail(f"ssh: connect to host {host} port 22: Connection refused", 255)
    if spec:
        tunnel(spec)
    else:
        run(command, Path(os.environ["FAKE_REMOTE_ROOT"]))


main()
