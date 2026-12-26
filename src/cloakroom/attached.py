"""Files attached to a message with @ in Claude Code: their text goes to the model with the message, no tool runs, and the
hook is given only the "@path" you typed (GitHub issue 36). So the file is read and checked here first.

Paths are found the way Claude Code 2.1.358 finds them: an @ at the start or after a space, quoted when the path has spaces,
with #L5 or #L5-10 for some of its lines, and any other #part for all of it. What follows the path without a space is left
off when it is punctuation or in another script ("@a.txt，请看"). The path as typed is tried first, so a file with a # in its
name is found. It attaches no folder's files, no binary and nothing much above 100 KB. An email address or an npm package
is no file: there is none by that name.
"""
from __future__ import annotations

import hashlib
import os
import re
import stat
import unicodedata
from dataclasses import dataclass

from . import client, engine, typed

SETTING = "CLAUDE_CODE_DISABLE_FILE_MENTIONS"  # Claude Code's own; cloakroom install claude and the plugin turn it on (agents.py)
SINCE = (2, 1, 299)  # the first Claude Code that knows it
WINDOWS = os.name == "nt"
FILE_MAX = 1024 * 1024
FILES_MAX = 20
MODEL_MAX = 100_000  # characters the model reads in one message's files; the rules read the rest
MODEL_SECONDS = 20.0
_MENTION = re.compile(r"(?:(?<=\s)|^)@(?:\"([^\"\n]+)\"|([^\s\"]\S{0,4096}))")
_LINES = re.compile(r"L?(\d+)(?:-L?(\d*))?")
_CUTS = 8  # how many # in one path are tried
_PICTURE = re.compile(r"(?i)\.(?:png|jpe?g|gif|webp|bmp|tiff?|heic|pdf)$")


@dataclass(frozen=True)
class File:
    at: int        # where its @ stands in the message
    name: str      # as you typed it, without the @ (on_disk)
    path: str
    first: int     # the first and last line asked for, 1 and 0: all of it
    last: int


def turned_on(value) -> bool:
    """The values Claude Code takes as on."""
    return str(value).strip().lower() in ("1", "true", "yes", "on")


def version() -> tuple | None:
    """This Claude Code's version, from AI_AGENT ("claude-code_2-1-358_harness"); None when it can't be told."""
    found = re.match(r"claude-code_(\d+)-(\d+)-(\d+)(?:_|$)", os.environ.get("AI_AGENT", ""))
    return tuple(map(int, found.groups())) if found else None


def known() -> bool:
    """This Claude Code knows SETTING; one whose version can't be told is taken as older."""
    return (version() or (0,)) >= SINCE


def read_masked() -> bool:
    """Claude Code sends only the paths, and Claude reads the files with a tool, which masks them."""
    return turned_on(os.environ.get(SETTING, "")) and known()


def on_disk(name: str) -> str:
    """The name of the file that opens: Windows drops dots and spaces at the end of a name ("a.md." is a.md)."""
    return name.rstrip(". ") if WINDOWS else name


def mentions(prompt: str, cwd: str) -> list[File]:
    """The files a message attaches: only what exists as a regular file."""
    if read_masked():
        return []
    out = []
    for m in _MENTION.finditer(prompt):
        typed_name = m.group(1) or m.group(2)
        for name, bare, part in _readings(typed_name):
            bare = on_disk(bare)
            path = os.path.join(cwd or ".", os.path.expanduser(bare))
            if bare and _regular(path):
                lines = _LINES.fullmatch(part)
                first = int(lines.group(1)) if lines else 1
                last = 0 if not lines else int(lines.group(2)) if lines.group(2) else first
                out.append(File(m.start(), on_disk(name), os.path.realpath(path), first, last))
                break
    return out


def _readings(typed_name: str):
    """(the name, its path, what follows a #) in the order they are tried: as typed, without the punctuation after it,
    without anything after it that is no ASCII letter or digit, then cut at a #, the last one first."""
    end = len(typed_name)
    while end and unicodedata.category(typed_name[end - 1])[0] == "P":
        end -= 1
    for name in dict.fromkeys((typed_name, typed_name[:end], typed_name[:_ascii_end(typed_name)])):
        yield name, name, ""
    path = name
    for _ in range(_CUTS):
        path, mark, _ = path.rpartition("#")
        if not mark:
            return
        yield name, path, name[len(path) + 1:]


def _ascii_end(name: str) -> int:
    end = len(name)
    while end and not (name[end - 1].isascii() and (name[end - 1].isalnum() or name[end - 1] == "_")):
        end -= 1
    return end


def _regular(path: str) -> bool:
    try:
        return stat.S_ISREG(os.stat(path).st_mode)
    except (OSError, ValueError):
        return False


def _text(file: File) -> tuple[str, str]:
    """(the lines that go, why they can't be checked)."""
    if _PICTURE.search(file.path):
        return "", "it is a picture or a PDF"
    try:
        if os.path.getsize(file.path) > FILE_MAX:
            return "", "it is larger than 1 MB"
        with open(file.path, "rb") as f:
            raw = f.read(FILE_MAX + 1)
    except OSError:
        return "", "it can't be read"
    if b"\0" in raw[:8192] and raw[:2] not in (b"\xff\xfe", b"\xfe\xff"):
        return "", ""  # Claude Code leaves other binary files out
    text = raw.decode("utf-16" if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8", "replace")
    if file.last:
        text = "\n".join(text.split("\n")[max(0, file.first - 1):file.last])
    return text, ""


def look(files: list[File], session: str, cfg: dict, kind_words) -> list[tuple[File, typed.Found]]:
    """What the attached files hold: a critical secret or anything else private stops the message like a typed key; a file
    that can't be checked is a line. kind_words(kinds): "2 email addresses, 1 name"."""
    out, budget, seen = [], MODEL_MAX, set()
    for n, file in enumerate(files):
        if (file.path, file.first, file.last) in seen:
            continue
        seen.add((file.path, file.first, file.last))
        text, why = _text(file) if n < FILES_MAX else ("", f"only the first {FILES_MAX} files in a message are")

        def add(level, what, kind, about):  # its value is a hash: the same file with the same text, never the text itself
            key = hashlib.sha256(f"{file.path}\0{kind}\0{about}".encode("utf-8", "replace")).hexdigest()
            out.append((file, typed.Found(0, 0, level, what, kind, key, False)))
        if why:
            add(typed.WARN, why, "", "unchecked")
            continue
        found = typed.look(text, session, cfg)
        keys = [f for f in found if f.level == typed.STOP]
        out += [(file, f) for f in keys]
        partly = ""
        try:
            by_model = cfg["mode"] == "full" and len(text) <= budget and client.seconds_left() > MODEL_SECONDS + 5
            if cfg["mode"] == "full" and not by_model:
                partly = "too long for the local model"
            budget -= len(text) if by_model else 0
            private = client.find(text, session, MODEL_SECONDS) if by_model else engine.fresh(text, "rules", cfg["allow"], cfg["always"])
        except (client.Unavailable, engine.ModelUnavailable):
            partly, private = "the local model didn't answer in time", engine.fresh(text, "rules", cfg["allow"], cfg["always"])
        kinds = [k for a, b, k, _ in private if not any(f.start < b and a < f.end for f in keys)]
        if not private:
            kinds = [f.kind for f in found if f.level == typed.WARN]
        for kind in dict.fromkeys(kinds):
            add(typed.STOP, kind_words([k for k in kinds if k == kind]), kind, text)
        if partly and not kinds and not keys:
            add(typed.WARN, f"only its known formats were: {partly}", "", text)
    return out


TIP = "Ask Claude to read the file instead of attaching it with @: Cloakroom masks it on the way in."


def lines_of(found: list[tuple[File, typed.Found]]) -> str:
    """The line for files that went with the message without a full check."""
    return f"Cloakroom: sent without being checked: {', '.join(f'@{file.name} ({f.what})' for file, f in found)}. {TIP}"


def stop_line(found: list[tuple[File, typed.Found]]) -> str:
    """ "@config.env holds what looks like a live Stripe key (line 3) and 1 email address", for every file that stops the
    message."""
    each = []
    for name in dict.fromkeys(file.name for file, _ in found):
        what: dict[str, str] = {}
        for file, f in found:
            if file.name == name:  # what typed.py found stands somewhere; the rest is a count
                what.setdefault(f.what, f"{f.what} (line {_line(file, f)})" if f.end else f.what)
        said = list(what.values())
        looks = "what looks like " if any(f.end for file, f in found if file.name == name) else ""
        each.append(f"@{name} holds {looks}{', '.join(said[:-1])}{' and ' if len(said) > 1 else ''}{said[-1]}")
    return ", and ".join(each)


def _line(file: File, f: typed.Found) -> int:
    return _text(file)[0].count("\n", 0, f.start) + (file.first if file.last else 1)
