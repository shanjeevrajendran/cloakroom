"""CLAUDE.md and the other files Claude Code puts into every conversation by itself. No hook can mask them, so Cloakroom
says once, with your message, which line of which file holds something private, and again only when that file changes. It
never stops a message, and whatever goes wrong here the message goes on (hook.py).

Claude Code's InstructionsLoaded hook names these files too, but Claude Code drops whatever that hook answers and starts it
once for each file, so this module finds them itself, by the rules of https://code.claude.com/docs/en/memory as Claude Code
2.1.358 follows them. Files in subfolders, which load later, are not covered (docs-LIMITS.md).
"""
from __future__ import annotations

import hashlib
import hmac
import itertools
import json
import os
import re
import stat
import time
from dataclasses import dataclass

from . import agents, attached, config, engine, store, typed

SECONDS = 1.0  # reading and checking stops here; the rest is checked with the next message
FILE_MAX = 256 * 1024
FILES_MAX = 200
ALL_MAX = 4 * FILE_MAX  # what is read in all
IMPORTS_MAX = 1000  # tried in one file
PIECE = 16 * 1024  # characters checked at a time: some rules take four times as long for twice the text
HOPS = 4
REMEMBERED = 1000
AGENTS_SINCE = (2, 1, 277)  # the first Claude Code that reads AGENTS.md by itself
NAMES = ("CLAUDE.md", os.path.join(".claude", "CLAUDE.md"), "CLAUDE.local.md")
PERSONAL = {"EMAIL": "an email address", "PHONE": "a phone number", "ADDRESS": "a street address"}

_NOT_IMPORTED = re.compile(r"(?i)\.(?:key|pem|mdc|local|png|jpe?g|gif|webp|bmp|tiff?|heic|pdf|zip|gz)$")
_IMPORT = re.compile(r"(?:(?<=[\s*_\[])|^)@((?:\\ |\S){1,4096})")
_FENCE = re.compile(r"(?ms)^[ \t]*(?:[-*+][ \t]+)?(`{3,}|~{3,})[^\n]*\n.*?(?:^[ \t]*\1[`~]*[ \t]*$|\Z)")
_COMMENT = re.compile(r"(?m)^ {0,3}<!--")
_FRONT = re.compile(r"(?s)\A---[ \t]*\n.*?\n---[ \t]*(?:\n|\Z)")


@dataclass(frozen=True)
class File:
    path: str
    text: str            # as Claude gets it, line for line: what Claude Code leaves out is blank
    always: bool = True  # False: a rule for some files only


def loaded(root: str) -> list[File]:
    """The files Claude Code loads by itself for a session started in root."""
    out: dict[str, File] = {}
    left, asked = [ALL_MAX], []
    home = agents.claude_home()
    real_root = os.path.realpath(root)

    def outside(path):
        return not (os.path.realpath(path) + os.sep).startswith(real_root.rstrip(os.sep) + os.sep)

    def approved():
        if not asked:
            asked.append(_approved(root))
        return asked[0]

    def add(path, yours, hops=0, rule=False):
        real = os.path.realpath(path)
        if real in out or len(out) >= FILES_MAX or (text := _read(path, left[0])) is None:
            return
        left[0] -= len(text)
        front = _FRONT.match(text) if rule else None
        always = not (front and re.search(r"(?m)^paths\s*:", front.group()))
        text = _sent(_blank(text, [front.span()]) if front else text)
        out[real] = File(path, text, always)
        for there in _imports(text, os.path.dirname(path)) if hops < HOPS else ():
            if yours or not outside(there) or approved():
                add(there, yours, hops + 1)

    def rules(folder, yours):
        top = os.path.dirname(os.path.dirname(folder))
        for path in _markdown_in(folder):
            linked = os.path.realpath(path) != os.path.join(os.path.realpath(top), os.path.relpath(path, top))
            if yours or not (linked and outside(path)) or approved():
                add(path, yours, rule=True)

    folders = _upwards(root)
    add(os.path.join(home, "CLAUDE.md"), True)
    rules(os.path.join(home, "rules"), True)
    own = set(out)
    for folder in folders:
        for name in NAMES:
            add(os.path.join(folder, name), False)
    if set(out) == own and (attached.version() or (0,)) >= AGENTS_SINCE:
        for folder in folders:
            add(os.path.join(folder, "AGENTS.md"), False)
            add(os.path.join(folder, ".claude", "AGENTS.md"), False)
    for folder in folders:
        rules(os.path.join(folder, ".claude", "rules"), False)
    return list(out.values())


def _upwards(root: str) -> list[str]:
    """root and the folders above it, the highest first, without the top of the disk."""
    out = []
    while os.path.dirname(root) != root:
        out.append(root)
        root = os.path.dirname(root)
    return out[::-1]


def _markdown_in(folder: str) -> list[str]:
    out, been = [], set()
    for base, folders, names in os.walk(folder, followlinks=True):
        real = os.path.realpath(base)
        if real in been or len(been) > FILES_MAX:
            folders[:] = []
            continue
        been.add(real)
        out += [os.path.join(base, n) for n in sorted(names) if n.endswith(".md")]
    return out[:FILES_MAX]


def _regular(path: str) -> bool:
    try:
        return stat.S_ISREG(os.stat(path).st_mode)
    except (OSError, ValueError):
        return False


def _read(path: str, left: int) -> str | None:
    try:
        if not _regular(path) or os.path.getsize(path) > min(FILE_MAX, left):
            return None
        with open(path, "rb") as f:
            raw = f.read(FILE_MAX)
    except OSError:
        return None
    return None if b"\0" in raw[:8192] else raw.decode("utf-8", "replace").replace("\r\n", "\n")


def _blank(text: str, spans: list[tuple[int, int]]) -> str:
    """text with nothing but its line breaks in these places (in order, none in another)."""
    out, last = [], 0
    for a, b in spans:
        out += [text[last:a], re.sub(r"[^\n]", " ", text[a:b])]
        last = b
    return "".join(out) + text[last:]


def _sent(text: str) -> str:
    """Without the comments that Claude Code leaves out; one inside a code block is sent."""
    if "<!--" not in text:
        return text
    code, spans, n, last = [m.span() for m in _FENCE.finditer(text)], [], 0, 0
    for m in _COMMENT.finditer(text):
        while n < len(code) and code[n][1] <= m.start():
            n += 1
        if m.start() < last or n < len(code) and code[n][0] <= m.start():
            continue
        last = text.find("-->", m.end()) + 3
        if last < 3:
            break
        spans.append((m.start(), last))
    return _blank(text, spans)


def _code_spans(text: str) -> list[tuple[int, int]]:
    """`code` and ``code``: from one run of backticks to the next as long. In one pass: a stranger's CLAUDE.md must not
    hold up your message."""
    runs = [m.span() for m in re.finditer("`+", text)]
    after: dict[int, list[int]] = {}
    for a, b in reversed(runs):
        after.setdefault(b - a, []).append(b)
    out, last = [], 0
    for a, b in runs:
        ends = after[b - a]
        while ends and ends[-1] <= b:
            ends.pop()
        if a >= last and ends:
            last = ends[-1]
            out.append((a, last))
    return out


def _imports(text: str, folder: str) -> list[str]:
    """The files text imports with @, outside code."""
    if "@" not in text:
        return []
    text = _blank(text, [m.span() for m in _FENCE.finditer(text)])
    text = _blank(text, _code_spans(text))
    out = []
    for m in itertools.islice(_IMPORT.finditer(text), IMPORTS_MAX):
        name = m.group(1).replace("\\ ", " ").split("#")[0]
        for each in dict.fromkeys(map(attached.on_disk, (name, name.split("]")[0].rstrip(".,:;!?)*_")))):
            if not each or each.startswith(("//", "\\\\", "/net/", "/Network/")) or _NOT_IMPORTED.search(each):
                continue  # (a network path is not looked up)
            path = os.path.normpath(os.path.join(folder, os.path.expanduser(each) if each.startswith("~/") else each))
            if _regular(path):
                out.append(path)
                break
    return out


def _approved(root: str) -> bool:
    """You let this project import files from outside it: Claude Code asks once, and loads none before."""
    folder = os.environ.get("CLAUDE_CONFIG_DIR") or os.path.dirname(agents.claude_home())
    try:
        with open(os.path.join(folder, ".claude.json"), encoding="utf-8") as f:
            return json.load(f)["projects"][root]["hasClaudeMdExternalIncludesApproved"] is True
    except (OSError, ValueError, KeyError, TypeError):
        return False


def _pieces(text: str):
    """(where it starts, the piece): a long text cut at an empty line, else at a line's end, else anywhere."""
    at = 0
    while at < len(text):
        end = at + PIECE
        if end < len(text):
            cut = max(text.rfind("\n\n", at + PIECE // 2, end), 0) or max(text.rfind("\n", at + PIECE // 2, end), 0)
            end = cut + 1 if cut else end
        yield at, text[at:end]
        at = end


def finds(text: str, session: str, cfg: dict) -> list[list]:
    """[line, what] for what counts, keys first: what a typed message is checked for (typed.py), and emails, phone numbers
    and street addresses in a known format. Fixed rules only, so names go without a word. These files are full of
    examples: a value known only by the label before it must look like one."""
    places = []
    for base, piece in _pieces(text):
        keys = [f for f in typed.look(piece, session, cfg)
                if f.what not in typed.LABELLED.values() or len(f.value) >= 8 and re.search(r"\d", f.value)]
        places += [(f.level != typed.STOP, base + f.start, f.what) for f in keys]
        places += [(True, base + a, PERSONAL[k]) for a, b, k, _ in engine.fresh(piece, "rules", cfg["allow"], cfg["always"])
                   if k in PERSONAL and not any(f.start < b and a < f.end for f in keys)]
    said: dict[str, int] = {}
    for _, at, what in sorted(places):
        said.setdefault(what, text.count("\n", 0, at) + 1)
    return [[line, what] for what, line in said.items()]


# --- what was said ----------------------------------------------------------------------------------------------------

def _state():
    return config.private_dir() / "instructions.json"


def _load() -> dict:
    try:
        files = json.loads(_state().read_text())["files"]
        return files if isinstance(files, dict) else {}
    except (OSError, ValueError, KeyError, TypeError):
        return {}


def _save(files: dict):
    store.write_atomic(_state(), json.dumps({"files": dict(list(files.items())[-REMEMBERED:])}).encode())


def check(root: str, session: str, cfg: dict, tell: bool = False) -> str:
    """Look at the files that are new or changed. tell: return the line for what was not said yet, and note that it was."""
    if attached.turned_on(os.environ.get("CLAUDE_CODE_DISABLE_CLAUDE_MDS", "")):
        return ""
    end = time.monotonic() + SECONDS
    secret = config.token().encode()  # a short file's text could be found back from a plain hash

    def mac(text):
        return hmac.new(secret, text.encode("utf-8", "replace"), hashlib.sha256).hexdigest()
    now = [(mac(f.path), mac(f.text), f) for f in loaded(root)]
    if not now:
        return ""
    with store.locked(config.private_dir() / "instructions.lock", 2):
        files, changed, say = _load(), False, []
        for path, text, f in now:
            if (files.get(path) or {}).get("text") != text:
                if time.monotonic() > end:
                    continue
                files.pop(path, None)
                files[path] = {"text": text, "say": finds(f.text, session, cfg)}
                changed = True
            if tell and files[path]["say"]:
                say.append((f, files[path]["say"]))
                files[path] = {"text": text, "say": []}
                changed = True
        if changed:
            _save(files)  # first: what can't be noted isn't said, or it would be said every time
    return line(say, root) if say else ""


def _name(path: str, root: str) -> str:
    for folder, short in ((root, ""), (os.path.expanduser("~"), "~/")):
        if path.startswith(folder.rstrip("/\\") + os.sep):
            return short + path[len(folder.rstrip("/\\")) + 1:].replace(os.sep, "/")
    return path


def line(say: list[tuple[File, list]], root: str) -> str:
    each = []
    for f, found in say[:3]:
        name = _name(f.path, root)
        if len(found) == 1:
            each.append(f"{name} line {found[0][0]} holds what looks like {found[0][1]}")
            continue
        parts = [f"{what} (line {n})" for n, what in found[:3]] + ([f"{len(found) - 3} more"] if len(found) > 3 else [])
        each.append(f"{name} holds what looks like {', '.join(parts[:-1])} and {parts[-1]}")
    more = len(say) - 3
    one = len(say) == 1
    return (f"Cloakroom: {'; '.join(each)}" + (f"; and {more} more file{'s' if more > 1 else ''}" if more > 0 else "") + ". Claude gets "
            + ("this file as it is" if one else "these files as they are")
            + (", in every session." if all(f.always for f, _ in say) else ", when it loads it." if one else "."))
