"""cloakroom install git-hook: the commit check for commits you make yourself, with no agent running.

It also adds post-checkout and post-merge hooks that warn (never block) when a pull, checkout or merge adds or
changes a command in the repo's agent config (configscan.py): the trusted-repo gap no coding agent re-asks about.

Adds pre-commit and pre-push hooks to the current repo (core.hooksPath respected). They run `cloakroom git-check`,
which scans the added lines with the agent commit hold's code (hook.git_added): the rules and your always-mask
entries, keys and passwords only. Git for Windows runs the same hook with its own sh, whichever shell you commit
from. A hook file that isn't Cloakroom's is never changed: install skips it and says how to chain it by hand. Skip
the check once with git's own --no-verify.
"""
from __future__ import annotations

import os
import shlex
import subprocess
import sys
import time

from . import config

MARK = "# cloakroom git hook"
SECONDS = 10.0  # your own commit can wait longer than an agent's tool call (hook.GIT_SECONDS)
HOOKS = {"pre-commit": "commit", "pre-push": "push", "post-checkout": "checkout", "post-merge": "merge"}
POST = ("checkout", "merge")  # warn only: configscan.check
ZERO = "0" * 40


def _script(program: str, kind: str) -> str:
    """The hook git runs with sh. On Windows that's Git for Windows' own sh, which reads C:/Users/a b/cloakroom.exe
    as-is: forward slashes, so no backslash is ever taken as an escape."""
    if sys.platform == "win32":
        program = program.replace("\\", "/")
    verb = "git commit" if kind == "commit" else "git push"
    what, skip, args = ((f"warns when this {kind} adds or changes agent config commands", "It never blocks.", ' "$@"')
                        if kind in POST else
                        (f"checks the keys and passwords this {kind} adds", f"Skip it once: {verb} --no-verify.", ""))
    return (f"#!/bin/sh\n{MARK}: {what} (cloakroom install git-hook).\n"
            f"# {skip} Remove it: cloakroom uninstall git-hook\n"
            f"p={shlex.quote(program)}\n"
            '[ -x "$p" ] || p=$(command -v cloakroom) || {\n'
            f'  echo "cloakroom: not installed, so this {kind} was not checked" >&2; exit 0; }}\n'
            f'exec "$p" git-check {kind}{args}\n')


def hooks_dir(cwd: str = ".") -> str:
    """The folder git runs this repo's hooks from: core.hooksPath when set, else .git/hooks (shared by worktrees)."""
    top = _git(cwd, "rev-parse", "--show-toplevel")
    return os.path.normpath(os.path.join(top, os.path.expanduser(_git(top, "rev-parse", "--git-path", "hooks"))))


def _git(cwd: str, *argv) -> str:
    r = subprocess.run(["git", "-C", cwd, *argv], capture_output=True, text=True, timeout=10)
    if r.returncode != 0:
        raise ValueError(r.stderr.strip() or "git failed")
    return r.stdout.strip()


def _ours(path: str) -> bool:
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return MARK in f.read(4096)
    except OSError:
        return False


def install(remove: bool = False, cwd: str = ".") -> int:
    """cloakroom install|uninstall git-hook, for the repo cwd is in. Safe to run twice."""
    try:
        d = hooks_dir(cwd)
    except (ValueError, OSError) as e:
        print(f"cloakroom: not in a git repo ({e})", file=sys.stderr)
        return 1
    if not remove:
        from . import agents
        program = agents.program()
        if not program:
            print("cloakroom: can't find the cloakroom program for the hook to run; install it first "
                  "(uv tool install 'cloakroom[model,torch]')", file=sys.stderr)
            return 1
        os.makedirs(d, exist_ok=True)
    skipped = 0
    for name, kind in HOOKS.items():
        path = os.path.join(d, name)
        exists = os.path.lexists(path)
        if exists and not _ours(path):
            if not remove:
                skipped += 1
                print(f"cloakroom: {path} is another tool's hook, left as it is. To add the check, put this line "
                      f"near its top: " + (f'cloakroom git-check {kind} "$@"' if kind in POST
                                           else f"cloakroom git-check {kind} || exit 1"))
            continue
        if remove:
            if exists:
                os.remove(path)
                print(f"cloakroom: removed {path}")
            continue
        tmp = path + ".cloakroom-tmp"
        with open(tmp, "w", encoding="utf-8", newline="\n") as f:
            f.write(_script(program, kind))
        os.chmod(tmp, 0o755)
        os.replace(tmp, path)
        print(f"cloakroom: {'updated' if exists else 'added'} {path}")
    if not remove:
        print("Commits and pushes in this repo are now checked for keys and passwords, with the same rules as the "
              "agent hold and your own always-mask values. Skip once: --no-verify. Pulls, checkouts and merges that add or "
              "change commands in the agent config (.claude, .mcp.json, .codex, .gemini, .vscode/tasks.json) get a "
              "warning. Remove: cloakroom uninstall git-hook")
    return 1 if skipped else 0


def _record(*args, **kw) -> None:
    from . import events
    try:
        events.record(*args, **kw)
    except Exception:  # noqa: BLE001 - a log that can't be written never stops your commit
        pass


def check(kind: str, stdin=None, args=()) -> int:
    """The hook itself: exit 1 (git stops) when the commit or push adds a key or password, else 0. Fails open, with a
    line on stderr, when it can't check (git error, too large, too slow, bad settings). Both land in the event log
    like the agent commit hold's: a "held" line, or a "skipped" line for check "git commit (git hook)" (no values)."""
    if kind in POST:
        from . import configscan
        return configscan.check(kind, list(args))
    from . import events, hook, hookcall
    t0 = time.monotonic()
    label = f"git {kind} (git hook)"
    if kind == "commit":
        argvs = [["diff", "--cached"]]  # git sets GIT_INDEX_FILE for commit -a and commit <paths>: this is what commits
    else:  # pre-push: "<local ref> <local sha> <remote ref> <remote sha>" per ref on stdin
        argvs = [["log", "-p", "--format=", parts[1], "--not", "--remotes"]
                 for parts in (line.split() for line in (stdin or sys.stdin)) if len(parts) == 4 and parts[1] != ZERO]
        if not argvs:
            return 0
    hookcall.SKIPS.clear()
    try:
        found = hook.git_added(".", argvs, None, config.load(), t0 + SECONDS, label)
    except (TimeoutError, subprocess.TimeoutExpired):
        found = None
        hookcall.skip("too-slow", label, ms=1000 * (time.monotonic() - t0), limit=SECONDS)
    except (RuntimeError, OSError):  # git failed or is missing
        found = None
        hookcall.skip("git-error", label)
    except Exception as e:  # noqa: BLE001 - never stop your own commit because the check broke
        print(f"cloakroom: this {kind} was not checked ({type(e).__name__})", file=sys.stderr)
        return 0
    ms = 1000 * (time.monotonic() - t0)
    data = {"session_id": "git-hook", "tool_name": "git hook"}
    for reason, check_, what, _, numbers in hookcall.SKIPS:
        numbers = dict(numbers)
        _record("skipped", data, "skipped", [], numbers.pop("ms") or ms, "", {"reason": reason, "check": check_,
                                                                              **numbers})
        why = events.skip_why({"reason": reason, **numbers})
        print(f"Cloakroom didn't check {what.replace(' (git hook)', '')}: {why}", file=sys.stderr)
    if not found:
        return 0
    _record("pre", data, "held", [("", k) for _, _, k, *_ in found], ms)
    pairs = list(dict.fromkeys(f"a {k} in {name} line {n}" for name, _, k, n, _ in found))
    what = "; ".join(pairs[:3]) + (f" (and {len(pairs) - 3} more)" if len(pairs) > 3 else "")
    fix = "unstage it" if kind == "commit" else "take it out of those commits (git commit --amend, git rebase)"
    print(f"cloakroom: stopped this {kind}: it adds {what}. A pushed secret can't be called back: move the value to "
          f".env (git-ignored) and {fix}. To {kind} anyway: git {kind} --no-verify", file=sys.stderr)
    return 1


ours = _ours  # update.py
