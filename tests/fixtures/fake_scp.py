#!/usr/bin/env python3
"""Fake scp: copies between local paths and <host>:<windows path> under FAKE_REMOTE_ROOT."""

import os
import re
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from fake_remote import win_to_local


def mapped(arg, root):
    m = re.match(r"^[^/\\:]{2,}:(.*)$", arg)  # host:path (a drive letter alone is 1 char)
    return win_to_local(root, m.group(1)) if m else Path(arg)


def main():
    args = sys.argv[1:]
    paths = []
    i = 0
    while i < len(args):
        if args[i] == "-o":
            i += 2
        elif args[i] == "-r":
            i += 1
        else:
            paths.append(args[i])
            i += 1
    if os.environ.get("FAKE_SSH_FAIL") == "1":
        sys.stderr.write("ssh: connect to host fakehost port 22: Connection refused\n")
        sys.exit(255)
    root = Path(os.environ["FAKE_REMOTE_ROOT"])
    *srcs, dst_arg = paths
    dst = mapped(dst_arg, root)
    for s in srcs:
        src = mapped(s, root)
        if not src.exists():
            sys.stderr.write(f"{s}: No such file or directory\n")
            sys.exit(1)
        target = dst / src.name if dst.is_dir() else dst
        target.parent.mkdir(parents=True, exist_ok=True)
        if src.is_dir():
            shutil.copytree(src, target, dirs_exist_ok=True)
        else:
            shutil.copy2(src, target)
    print("fake scp: copied")


main()
