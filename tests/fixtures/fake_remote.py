"""Maps Windows paths on the fake remote host to folders under FAKE_REMOTE_ROOT."""

import re
from pathlib import Path

LOCALAPPDATA = r"C:\Users\fake\AppData\Local"


def win_to_local(root: Path, win_path: str) -> Path:
    text = win_path.lstrip("/")
    match = re.match(r"^([A-Za-z]):(.*)$", text, re.S)
    if not match:
        raise ValueError(f"not a Windows path: {win_path!r}")
    parts = [p for p in re.split(r"[\\/]", match.group(2)) if p]
    return root.joinpath(match.group(1).upper(), *parts)


def local_to_win(root: Path, local: Path) -> str:
    rel = local.relative_to(root).parts
    return rel[0] + ":\\" + "\\".join(rel[1:])
