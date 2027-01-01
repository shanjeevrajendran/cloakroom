"""The guard on Cloakroom's own folder (~/.cloakroom): which commands only read, or write somewhere else and merely name
it in their text. hook._touches_home and hook._self_cli refuse a command that names the folder or an approve command;
this module says which of those are harmless.

It reads a small part of the shell's language and gives up on the rest: a variable, a substitution, a brace, a subshell,
a background job, an unknown program or option all mean "can't tell", and then the command is refused.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field

from . import config

# --- paths ------------------------------------------------------------------------------------------------------------


def _homes() -> list[str]:
    return list({os.path.realpath(str(p)) for p in (config.HOME, os.path.expanduser("~/.cloakroom"))})


def _under(path: str, folder: str) -> bool:
    """path is folder or stands in it: by name, in any case (macOS and Windows ignore it), or as the same file on disk
    under another name."""
    if path.lower() == folder.lower() or path.lower().startswith(folder.lower().rstrip(os.sep) + os.sep):
        return True
    while True:
        try:
            if os.path.samefile(path, folder):
                return True
        except OSError:
            pass
        up = os.path.dirname(path)
        if up == path:
            return False
        path = up


def _real(path: str, cwd: str) -> str:
    return os.path.realpath(os.path.join(cwd or ".", os.path.expanduser(path)))


def inside(path: str, cwd: str = "") -> bool:
    """path is Cloakroom's own folder or something in it, links followed."""
    return any(_under(_real(path, cwd), h) for h in _homes())


def _above(path: str, cwd: str) -> bool:
    return any(_under(h, _real(path, cwd)) for h in _homes())


def named(text: str) -> bool:
    """The text names Cloakroom's own folder."""
    low = text.lower()
    return ".cloakroom" in low or str(config.HOME).lower() in low


# --- the shell's language, the part read here -------------------------------------------------------------------------

@dataclass
class Word:
    text: str
    globbed: bool = False  # an unquoted * ? or [ in it


@dataclass
class Command:
    words: list[Word] = field(default_factory=list)
    writes: list[str] = field(default_factory=list)  # files its output goes to
    reads: list[str] = field(default_factory=list)  # files its input comes from
    literals: list[tuple[int, int]] = field(default_factory=list)  # quoted parts and here-documents: positions
    documents: list[str] = field(default_factory=list)  # the here-documents' text
    piped: bool = False  # its output goes to the next command

    @property
    def program(self) -> str:
        return self.words[0].text if self.words and not self.words[0].globbed else ""

    @property
    def args(self) -> list[str]:
        return [w.text for w in self.words[1:]]


class _Unclear(Exception):
    pass


_DELIMITER = re.compile(r"""[ \t]*(?:'([A-Za-z_]\w*)'|"([A-Za-z_]\w*)"|([A-Za-z_]\w*))(?=[\s;|&<>]|$)""")


def parse(text: str) -> list[Command] | None:
    """The commands in it, in order; None when any part isn't understood for certain."""
    try:
        return _parse(text)
    except _Unclear:
        return None


def _parse(text: str) -> list[Command]:
    if re.search(r"[\x00-\x08\x0b-\x1f\x7f]", text):
        raise _Unclear
    out, cmd = [], Command()
    word: Word | None = None  # the word being read
    target = ""  # the redirect waiting for its word: ">", "<" or "<<<"
    waiting: list[tuple[Command, str, bool, bool]] = []  # here-documents whose text starts after this line
    i, n = 0, len(text)

    def end_word():
        nonlocal word, target
        if word is None:
            return
        if target:
            if word.globbed or not word.text:
                raise _Unclear
            {">": cmd.writes, "<": cmd.reads, "<<<": cmd.documents}[target].append(word.text)
            target = ""
        else:
            cmd.words.append(word)
        word = None

    def end_command(piped: bool, needed: bool):
        nonlocal cmd
        end_word()
        if target or not cmd.words and (needed or cmd.writes or cmd.reads or cmd.documents or any(w[0] is cmd for w in waiting)):
            raise _Unclear
        if cmd.words:
            cmd.piped = piped
            out.append(cmd)
        cmd = Command()

    while i < n:
        c = text[i]
        if c in " \t":
            end_word()
            i += 1
        elif c == "\n":
            end_command(False, False)
            if out and out[-1].piped:
                raise _Unclear
            i += 1
            for owner, name, open_, tabs in waiting:
                start = i
                while True:
                    if i >= n:
                        raise _Unclear
                    stop = text.find("\n", i)
                    stop = n if stop < 0 else stop
                    line, at = text[i:stop], i
                    i = min(stop + 1, n)
                    if (line.lstrip("\t") if tabs else line) == name:
                        break
                body = text[start:at]
                if open_ and re.search(r"[$`\\]", body):
                    raise _Unclear
                owner.documents.append(body)
                owner.literals.append((start, at))
            waiting = []
        elif c in ";|&":
            if c == "&" and text[i:i + 2] != "&&" or text[i:i + 2] in ("|&", ";;"):
                raise _Unclear
            double = text[i:i + 2] in ("&&", "||")
            end_command(c == "|" and not double, True)
            i += 2 if double else 1
        elif c in "<>":
            fd = word is not None and word.text.isdigit() and text[i - len(word.text):i] == word.text
            if fd:
                word = None
            else:
                end_word()
            if target:
                raise _Unclear
            rest = text[i:]
            if rest.startswith("<<<"):
                target, i = "<<<", i + 3
            elif rest.startswith("<<"):
                tabs = rest.startswith("<<-")
                m = _DELIMITER.match(text, i + 2 + tabs)
                if not m or fd:
                    raise _Unclear
                waiting.append((cmd, m[1] or m[2] or m[3], m[3] is not None, tabs))
                i = m.end()
            elif m := re.match(r">&(?:\d|-)(?=[\s;|<>]|$)", rest):
                i += m.end()
            else:  # >| >& <> <( and the like: what follows isn't a file's name, so it is refused there
                target = c
                i += 2 if rest.startswith(">>") else 1
        else:
            first = word is None
            word = word or Word("")
            if c == "'":
                stop = text.find("'", i + 1)
                if stop < 0:
                    raise _Unclear
                piece = text[i + 1:stop]
                cmd.literals.append((i + 1, stop))
                i = stop + 1
            elif c == '"':
                piece, start = "", i + 1
                i += 1
                while i < n and text[i] != '"':
                    if text[i] in "$`":
                        raise _Unclear
                    if text[i] == "\\" and i + 1 < n and text[i + 1] in '$`"\\\n':
                        i += 1
                        if waiting and text[i] == "\n":
                            raise _Unclear
                        if text[i] != "\n":
                            piece += text[i]
                    else:
                        piece += text[i]
                    i += 1
                if i >= n:
                    raise _Unclear
                cmd.literals.append((start, i))
                i += 1
            elif c == "\\":
                if i + 1 >= n:
                    raise _Unclear
                if text[i + 1] == "\n":
                    if waiting:
                        raise _Unclear
                    word = None if first else word
                    i += 2
                    continue
                piece = text[i + 1]
                i += 2
            else:
                if c in "$`(){}" or first and c in "=!#" or c == "~" and not (first and re.match(r"~(?=[/\s;|&]|$)", text[i:])):
                    raise _Unclear
                word.globbed |= c in "*?["
                piece = c
                i += 1
            if waiting and "\n" in piece:  # the here-document would start inside the quotes
                raise _Unclear
            word.text += piece
    end_command(False, bool(out and out[-1].piped))
    if waiting:
        raise _Unclear
    return out


# --- harmless programs ------------------------------------------------------------------------------------------------

_SEARCH = {"grep", "egrep", "fgrep", "rg"}
_READ = {"cat", "head", "tail", "wc", "cut", "nl", "ls", "stat", "cmp", "diff", "shasum", "sha256sum", "md5", "date", "sort"}
_TEXT = {"echo", "printf", "true", "pwd", "basename", "dirname"}  # their arguments are text, not files
_CHANGE = {"rm", "rmdir", "mkdir", "touch", "cp", "mv", "tee"}
_GIT = {"add", "status", "log", "diff", "show", "commit", "grep", "rev-parse"}
_KNOWN = _SEARCH | _READ | _TEXT | _CHANGE | {"cd", "tr", "uniq", "sed", "git"}
# in Cloakroom's own folder these may be read: no token, key, held call or session among them
_MAY_READ = {"hook.log", "serve.log", "dry-run.log", "bootstrap.log", "bootstrap.state", "pause.json", "config.json"}
_DOCUMENT = re.compile(r"(?i)\.(?:md|markdown|txt|rst|html|csv|tsv|log|out|jsonl)$")


def _document(path: str, cwd: str) -> bool:
    """A file that is read, not run. By the name of what a link leads to."""
    real = _real(path, cwd)
    return real == os.devnull or bool(_DOCUMENT.search(real))


def _readable(path: str, cwd: str) -> bool:
    if not inside(path, cwd):
        return True
    real = _real(path, cwd)
    return any(os.path.dirname(real).lower() == h.lower() for h in _homes()) and os.path.basename(real) in _MAY_READ


def _outside(path: str, cwd: str) -> bool:
    return not inside(path, cwd) and not _above(path, cwd)


def _harmless(cmd: Command, cwd: str) -> bool:
    name, args = cmd.program, cmd.args
    options, files = [a for a in args if a.startswith("-") and a != "-"], [a for a in args if not a.startswith("-")]
    if any(w.globbed for w in cmd.words):
        return False
    if name in _TEXT:
        return True
    if any(named(o) for o in options) or "--" in options or inside(".", cwd) and any("=" in o for o in options):
        return False
    if name in _SEARCH:
        if any(o.startswith(("--pre", "--hostname-bin")) for o in options):
            return False
        # options can be glued together (-5f) and long ones shortened (--fil)
        if not any(re.match(r"-[^-]*[ef]|--[fr]", o) for o in options):
            files = files[1:]  # the first is the pattern (or an option's number, and then the pattern counts as a file)
        whole = name == "rg" or any(re.match(r"-[^-]*[rRd]|--[rd]", o) for o in options)
        return all(_readable(f, cwd) and not _above(f, cwd) for f in files) and (bool(files) or not whole or _outside(".", cwd))
    if name == "ls":
        return True
    if name == "sort" and not all(re.fullmatch(r"-[bdfghinMrRuVkt0-9.,:]+", o) for o in options):
        return False
    if name in _READ:
        return all(_readable(f, cwd) and not _above(f, cwd) for f in files)
    if name == "tr":
        return True
    if name == "uniq":
        return not files and all(re.fullmatch(r"-[cdiu]+", o) for o in options)
    if name == "sed":
        return len(args) > 1 and args[0] == "-n" and bool(re.fullmatch(r"\d+(?:,\d+)?p", args[1])) and len(options) == 1 \
            and all(_readable(f, cwd) and not _above(f, cwd) for f in files[1:])
    if name in _CHANGE:
        return all(re.fullmatch(r"-[A-Za-su-z]+", o) for o in options) and all(_outside(f, cwd) for f in files) \
            and (name != "tee" or all(_document(f, cwd) for f in files))
    return name == "git" and _harmless_git(args, cwd)  # any other program: can't tell


def _harmless_git(args: list[str], cwd: str) -> bool:
    if not args or args[0] not in _GIT or not _outside(".", cwd):
        return False
    if args[0] == "add":
        return all(re.fullmatch(r"-[AuvN]+|--all", a) if a.startswith("-") else _outside(a, cwd) for a in args[1:])
    if args[0] != "commit":
        # their long options may be shortened, so by their first letters: an output file, a pager or helper to run
        return not any(re.match(r"-O|--(?:o|ext|text)", a) or not a.startswith("-") and not _outside(a, cwd) for a in args[1:])
    text = False  # the word after -m is the message
    for a in args[1:]:
        if text:
            text = False
        elif a in ("-m", "-am", "-qm", "-qam"):
            text = True
        elif a not in ("-q", "-a", "-s", "--quiet", "--all", "--allow-empty") and (a.startswith("-") or not _outside(a, cwd)):
            return False
    return not text


def only_names(command: str, cwd: str) -> bool:
    """A POSIX shell command that names Cloakroom's own folder or an approve command, and does nothing to either: every
    program in it is known, reads (nothing secret of Cloakroom's), or writes somewhere else; text goes to documents only."""
    cmds = parse(command)
    if not cmds or os.environ.get("CDPATH"):
        return False
    cwds = {_real(".", cwd)}  # a cd can fail or be skipped, so every folder the agent may stand in
    moved = wrote = False  # an earlier command moved or copied something, maybe a link; wrote a document
    for i, cmd in enumerate(cmds):
        if moved and (cmd.program not in _TEXT | {"ls"} or cmd.writes or cmd.reads):
            return False
        if not all(_readable(p, c) for p in cmd.reads for c in cwds) \
                or not all(_outside(p, c) and _document(p, c) for p in cmd.writes for c in cwds):
            return False
        if cmd.program == "cd":
            to = cmd.args[0] if len(cmd.words) == 2 and not cmd.words[1].globbed else ""
            # the shell takes ".." by the name of a link it went through
            if not to or to.startswith("-") or ".." in to or cmd.piped or i and cmds[i - 1].piped:
                return False
            cwds |= {_real(to, c) for c in cwds}
            if len(cwds) > 16:
                return False
        elif not all(_harmless(cmd, c) for c in cwds):
            return False
        moved |= cmd.program in ("cp", "mv")
        if moved and wrote:  # a document that is renamed after it was written could be run
            return False
        wrote |= bool(cmd.writes) or cmd.program == "tee"
    return True


# --- patterns that would match hidden folders -------------------------------------------------------------------------

# programs that run a text or a list they are given
_RUN = {"sh", "bash", "zsh", "dash", "ksh", "fish", "csh", "tcsh", "eval", "exec", "source", ".", "xargs", "parallel", "ssh", "sudo", "env",
        "nohup", "time", "command", "builtin", "noglob", "nice", "find", "fd", "make", "perl", "ruby", "node", "php", "osascript", "busybox"}
# what a Python script would need to expand a pattern, run a shell with it or write one: shells, their file commands, listing
_PY_RISK = re.compile(r"(?i)\b(?:sh|bash|zsh|dash|ksh|fish|rm|rmdir|mv|cp|ln|chmod|chflags|chown|touch|truncate|tee|xargs|find|cd|dd)\b"
                      r"|glob|listdir|scandir|walk|iterdir|readdir|fnmatch|system|popen|spawn|subprocess|\bpty\b|ctypes|exec|eval|__"
                      r"|importlib|getattr|shutil|rmtree|unlink|remove|base64|decode|fromhex|chr\(|codecs|\\x|\\u|\\N|\\[0-7]{2}")
_SED = re.compile(r"((?:\d+(?:,\d+)?|/[^/\n]*/)?)s([/|,#])((?:\\.|(?!\2)[^\\\n])*)\2((?:\\.|(?!\2)[^\\\n])*)\2[gpI0-9]*")


def _sed_only_looks(script: str) -> bool:
    """A sed script of substitutions, one or several with a ; between them, none of which writes a pattern out."""
    at = 0
    while at < len(script):
        m = _SED.match(script, at)
        if not m or re.search(r"[*?\[]", m[4]):
            return False
        for looked_for in (m[1], m[3]):  # a [ left open: the separator stood inside it, so sed reads the rest otherwise
            if "[" in re.sub(r"\[\^?\]?[^\]]*\]", "", re.sub(r"\\.", "", looked_for)):
                return False
        gap = re.compile(r"[ \t]*(?:;[ \t]*|\Z)").match(script, m.end())
        if not gap:
            return False
        at = gap.end()
    return True


def _keeps_literal(cmds: list[Command], i: int) -> bool:
    """The quoted text of command i reaches nothing that would expand a pattern in it."""
    cmd = cmds[i]
    line = [cmd]  # the commands its output goes through
    while line[-1].piped and i + 1 < len(cmds):
        i += 1
        line.append(cmds[i])
    if any(c.program not in _KNOWN | {"python", "python3"} for c in line) \
            or any(os.path.basename(c.program) in _RUN or not c.program for c in cmds):
        return False
    if cmd.program in ("python", "python3"):
        script = "\n".join(cmd.documents + cmd.args[1:2])
        return (cmd.args in ([], ["-"]) and bool(cmd.documents) or len(cmd.args) == 2 and cmd.args[0] == "-c") \
            and len(line) == 1 and not _PY_RISK.search(script)
    if any(c.program in ("python", "python3") for c in line[1:]):
        return False
    if cmd.program == "sed":  # in what it looks for, not in what it writes
        return all(_sed_only_looks(a) for a in cmd.args if re.search(r"[*?\[]", a))
    if cmd.program in _SEARCH:
        return not any(a.startswith(("--pre", "--hostname-bin")) for a in cmd.args)
    if cmd.program == "git":
        return cmd.args[:1] in (["commit"], ["log"], ["grep"], ["show"], ["diff"]) and not any(re.match(r"-O|--(?:o|ext)", a) for a in cmd.args)
    # it writes its text out: to the screen, or to a document no other program here is handed
    kept = [p for c in line for p in c.writes + (c.args if c.program == "tee" else [])]
    return all(_document(p, "") for p in kept if not p.startswith("-")) and (not kept or all(c.program in _KNOWN for c in cmds))


_VARIABLE = "\ue000"
# a Python script in a here-document the shell leaves as it is (its closing word is quoted), fed to Python or written to a
# .py file, on a line of its own
_BLOCK = re.compile(r"^(?:cat[ \t]+>[ \t]*[\w$/.{}~+-]+\.py[ \t]*<<[ \t]*(['\"])(\w+)\1|cat[ \t]+<<[ \t]*(['\"])(\w+)\3[ \t]*>[ \t]*[\w$/.{}~+-]+\.py|"
                    r"python3?[ \t]+(?:-[ \t]*)?<<[ \t]*(['\"])(\w+)\5)[ \t]*\n", re.M)


def _python_blocks(command: str) -> list[tuple[int, int]]:
    """Such scripts in a command that is otherwise not understood (a variable in a path): a pattern in one is only text when
    the script holds nothing that could use it and no other program here runs a text. Nothing in front of a block may
    hold a quote, a comment or another redirect from a document, so the block is surely one."""
    spans, rest, at = [], "", 0
    while m := _BLOCK.search(command, at):
        before = command[at:m.start()]
        end = re.compile(rf"^{m[2] or m[4] or m[6]}$", re.M).search(command, m.end())
        if not end or re.search(r"['\"`\\#<]|\$\(|\(\(", before) or _PY_RISK.search(command[m.end():end.start()]):
            return []
        spans.append((m.end(), end.start()))
        rest += before
        at = end.end()
    words = {os.path.basename(w) for w in re.split(r"[\s;|&<>(){}'\"`=$]+", rest + command[at:])}
    return [] if words & (_RUN | {"chmod", "mv", "cp", "ln", "awk"}) else spans


def literal_spans(command: str) -> list[tuple[int, int]]:
    """The parts of a POSIX command that no shell or program expands: a pattern in one is only text there."""
    cmds = parse(command)
    if cmds is None:  # a variable's name read as a word of the same length: what it holds is unknown, so it may be no program
        cmds = parse(re.sub(r"\$(?:[A-Za-z_]\w*|\{[A-Za-z_]\w*\}|[?$])", lambda m: _VARIABLE * len(m[0]), command))
        if cmds is None or any(c.program.startswith(_VARIABLE) or c.program == "printf" and "-v" in "".join(c.args) for c in cmds):
            return _python_blocks(command)
    return [span for i, cmd in enumerate(cmds) if cmd.literals and _keeps_literal(cmds, i) for span in cmd.literals]


# --- a document run as a script ---------------------------------------------------------------------------------------

_RUNS = re.compile(r"(?:sh|bash|zsh|dash|ksh|fish|source|\.|python[\d.]*|node|perl|ruby)")
_BEFORE = {"env", "nohup", "command", "exec", "time", "sudo", "nice", "builtin", "noglob"}


def documents_run(command: str) -> list[str]:
    """The documents (guide.md, notes.txt) a command runs, by itself or handed to a shell or an interpreter as its script:
    named, fed or piped in. A shell command may write any text to a document, so running one is looked at here."""
    cmds = parse(command)
    if cmds is not None:
        parts = [([w.text for w in c.words], c.reads, i > 0 and cmds[i - 1].piped) for i, c in enumerate(cmds)]
    else:  # by its looks: more is taken for a script than is one
        rows = [[w.strip("'\"") for w in p.replace("<", " < ").split()] for p in re.split(r"&&|\|\||[;|\n]", command)]
        parts = [([w for w in r if w != "<"], [b for a, b in zip(r, r[1:]) if a == "<"], True) for r in rows]
    out, before = [], []
    for words, fed, piped in parts:
        while words and (words[0] in _BEFORE or re.match(r"\w+=", words[0])):
            words = words[1:]
        if words and _RUNS.fullmatch(os.path.basename(words[0])):
            script = [w for w in words[1:] if not w.startswith("-") and w not in fed][:1]
            out += script or fed or (before if piped else [])
        else:
            out += words[:1]
        before = words[1:] + fed
    return [w for w in out if _DOCUMENT.search(w)]
