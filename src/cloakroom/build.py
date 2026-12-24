"""Which build of Cloakroom runs, and which one is installed.

The background service keeps its code in memory, so after an upgrade it would go on with the old one. The version
label can't tell: two builds can carry the same one. So a build is a hash of the program's files: taken when a program
starts (at_start, before the rest of Cloakroom is imported), and again from the disk at each check (on_disk).
"""
from __future__ import annotations

import hashlib
import os
import re
from pathlib import Path


def on_disk(folder: str | os.PathLike | None = None) -> dict:
    """{"build", "version", "installed", "place"} of the program files as they are now. place is a hash: /health tells it
    without a token, and a folder can hold your name."""
    folder = Path(os.path.realpath(folder or Path(__file__).parent))
    digest, newest, version = hashlib.sha256(), 0.0, ""
    for path in sorted(p for p in folder.rglob("*") if p.suffix != ".pyc" and p.name != "__pycache__"):
        try:
            data, changed = path.read_bytes(), path.stat().st_mtime
        except OSError:  # a folder, or a file an installer is replacing right now: the next check sees another build
            continue
        digest.update(f"{path.relative_to(folder).as_posix()}\0{len(data)}\0".encode() + data)
        newest = max(newest, changed)
        if path.name == "__init__.py" and path.parent == folder:
            version = (re.findall(rb'^__version__ = "([^"]+)"', data, re.M) or [b""])[0].decode()
    return {"build": digest.hexdigest(), "version": version, "installed": newest,
            "place": hashlib.sha256(str(folder).encode()).hexdigest()[:16]}


_START = on_disk()  # when this module is imported: cloakroom/__init__.py does that first


def at_start() -> dict:
    """The build this process runs."""
    return dict(_START)


def outdated(service: dict, mine: dict) -> bool:
    """Whether the running service (its /health) must give way to this install (on_disk()). In one place: whenever the
    files are others. Between two installs on one computer: only the lower one of a fixed order, so that they can't go
    on replacing each other. A service that names no build is from before builds were compared."""
    if not (isinstance(service.get("build"), str) and isinstance(service.get("place"), str)):
        return True
    if service["build"] == mine["build"]:
        return False
    if service["place"] == mine["place"]:
        return True
    try:
        return _rank(service) < _rank(mine)
    except (KeyError, TypeError, ValueError):
        return True


def _rank(b: dict) -> tuple:
    return [int(n) for n in re.findall(r"\d+", b["version"])], float(b["installed"]), b["build"]
