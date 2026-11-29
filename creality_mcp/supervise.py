"""Supervisor: runs the slicer and kills its whole process group when the server is gone.

Command line: `python -I supervise.py <read fd> <argv...>`. The read fd is the read end of a
pipe whose only write end the server holds. When the server dies, the kernel closes the write
end, the read returns 0 bytes, and this process kills its own group (the slicer, its helpers
and itself). Standard library only: it runs with `-I`.
"""

import os
import signal
import subprocess
import sys
import threading

START_FAILED = "cannot start the slicer: "


def _watch(fd: int) -> None:
    while True:
        try:
            if not os.read(fd, 1):
                break
        except InterruptedError:
            continue
        except OSError as exc:
            print(f"supervisor: pipe read failed: {exc}, killing group", flush=True)
            os.killpg(0, signal.SIGKILL)
    print("supervisor: server gone, killing group", flush=True)
    os.killpg(0, signal.SIGKILL)


def main() -> int:
    fd = int(sys.argv[1])
    try:
        proc = subprocess.Popen(sys.argv[2:])  # noqa: S603 - argv comes from _execute
    except OSError as exc:
        print(f"{START_FAILED}{exc}", flush=True)
        return 127
    threading.Thread(target=_watch, args=(fd,), daemon=True).start()
    code = proc.wait()
    return code if code >= 0 else 128 - code


if __name__ == "__main__":
    sys.exit(main())
