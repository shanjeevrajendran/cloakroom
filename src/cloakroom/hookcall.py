"""What one hook call notes down, and holding a call until you allow it.

The notes are per call: hook.handle() empties them when a call starts and writes them to the log when it ends. A
hook is one process per call, so they are plain module values; cursor.py and githook.py, which run a check outside
a hook call, write them too.

A held call asks you in Claude Code's own approval prompt. Where no prompt is sure to reach you (ASK_MODES, another
agent) it is denied and remembered, per session, as a keyed hash of its command (or of the tool name and its input),
so the file never holds the command or a secret in it. Typing cr: allow arms it: the same call then passes once.
"""
from __future__ import annotations

import json
import os
import time

from . import config

_ACTION = [""]  # set when a prompt passes by your own choice (sent anyway, paused), for the event log
_NOTE = [""]  # extra detail for the hook.log line (OCR pages and time), never values
_FOUND: list[tuple[str, str]] = []  # (placeholder, kind) found during the current hook call, for the event log
_EXTRA: dict = {}  # extra event-log fields for this hook call (session start: version, mode, hooks)
_CALLER = {"session": "", "asks": False}  # whose hook call this is, and whether a hold can ask you (hook._handle)
_ASKS: list[str] = []  # the holds of this hook call that ask you: what each one is about
_PASSED: list[str] = []  # the holds of this hook call that you allowed (as in held.json), when one call has more
_SKIPS: list[tuple] = []  # checks this hook call let through without running in full: (reason, check, what, say, extra)


def _skip(reason: str, check: str, what: str = "", say: bool = True, ms: float = 0.0, **numbers):
    """A check that let this call through without running in full (fail-open): logged as a "skipped" event (no
    values) and, when say, told to you once per session for each reason and check. what: the check in the message."""
    _SKIPS.append((reason, check, what or f"this {check}", say, {"ms": round(ms, 1), **numbers}))


def _summary(kinds: list[str]) -> str:
    counts = {}
    for k in kinds:
        counts[k] = counts.get(k, 0) + 1
    return ", ".join(f"{k} x{n}" for k, n in sorted(counts.items()))


def _dry(event: str, note: str) -> bool:
    if not os.environ.get("CLOAKROOM_DRY_RUN"):
        return False
    _ACTION[0] = "dry-run"
    with open(config.private_dir() / "dry-run.log", "a") as f:
        f.write(f"{time.strftime('%Y-%m-%dT%H:%M:%S')} {event} {note}\n")
    return True


HOLD_MINUTES = 10  # how long a call you allowed with cr: allow may take to run
ALLOW_HOW = ("type cr: allow (no time limit), then ask {agent} to run the same {what} again: it passes once, within "
             f"{HOLD_MINUTES} min of that.")
# Claude Code's permission modes in which a hook's "ask" shows you a prompt. bypassPermissions can skip it.
ASK_MODES = ("default", "acceptEdits", "plan", "auto")


def _held_file():
    return config.private_dir() / "held.json"


def _command_mac(command: str) -> str:
    """A keyed hash of a held command, so the file never holds the command (or the secret in it)."""
    import hashlib
    import hmac
    return hmac.new(config.token().encode(), command.encode(), hashlib.sha256).hexdigest()


def _all_held() -> dict:
    """{session: its held call}. A held call waits for your yes however long that takes."""
    try:
        held = json.loads(_held_file().read_text())["sessions"]
        return {s: h for s, h in held.items() if isinstance(h, dict)}
    except (OSError, ValueError, KeyError, TypeError, AttributeError):  # none yet, or an older version's file
        return {}


def _save_held(held: dict):
    tmp = _held_file().with_name(f"held.json.{os.getpid()}")  # replaced in one step: another session may be reading
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump({"sessions": held}, f)
    os.replace(tmp, _held_file())


def _write_held(state: dict):
    _save_held({**_all_held(), state["session"]: state})


def _read_held() -> dict | None:
    """This session's held call; for `cloakroom allow` in your terminal, which has no session, the last one held."""
    held = _all_held()
    if _CALLER["session"]:
        return held.get(_CALLER["session"])
    return max(held.values(), key=lambda h: h.get("at", 0), default=None)


def _arm_held() -> str:
    """cr: allow - let the last held command run once (Claude can't type this: it is your prompt)."""
    state = _read_held()
    if not state:
        return ("Cloakroom: no command is being held in this session, so there is nothing to allow. Ask Claude to run it "
                "again first.")
    state.update(armed=True, until=time.time() + 60 * HOLD_MINUTES)
    _write_held(state)
    return (f"Cloakroom: the held command may run once, within the next {HOLD_MINUTES} min. Ask Claude to run it again, "
            "unchanged; a changed command is held again.")


def _resent(command: str) -> bool:
    """The same call again, after it was held for a guess of the local model alone (_hold, retry): it passes this one
    time. Two calls within a second are one call checked twice, or two sent together, not a second try."""
    state, mac = _read_held() or {}, _command_mac(command)
    if not 1 <= time.time() - state.get("again", {}).get(mac, 0) <= 60 * HOLD_MINUTES:
        return False
    del state["again"][mac]
    _write_held(state)
    return True


def _allowed_once(command: str) -> bool:
    """The command you allowed with cr: allow, run unchanged: it passes this one time."""
    state, mac = _read_held(), _command_mac(command)
    if not (state and state.get("armed") and state.get("until", 0) > time.time()
            and mac in (state.get("mac"), *state.get("passed", ()))):
        return False
    _PASSED.append(mac)
    if mac != state.get("mac"):  # you allowed this hold before the call's next one: that one uses the answer up
        return True
    _save_held({s: h for s, h in _all_held().items() if s != state["session"]})
    return True


def _hold(key: str, reason: str, dry: str = "", retry: bool = False) -> dict | None:
    """Hold a call until you say yes. When Claude Code can ask you, what it is held for is noted and the checks go on
    (None): _ask() puts the question once none of them refused the call. Else the deny answer with reason, until you
    type cr: allow: the call is noted (as a keyed hash of key: the command, or the tool name and its input) so that
    only the same call passes, once, within HOLD_MINUTES. None when this is that call, or in a dry run (dry: its log
    line; "" for a hold that a dry run keeps). retry: only the local model found something, so you aren't asked, and the
    same call sent again passes once, without your yes."""
    if _allowed_once(key):
        _ACTION[0] = "allowed once"
        return None
    if dry and _dry("pre", dry):
        return None
    if _CALLER["asks"] and not retry:  # up to the sentence about cr: allow (the last one: a held command can hold those words too)
        _ASKS.append(reason.rpartition("type cr: allow")[0].rpartition(". ")[0] + ".")
        return None
    now, mac = time.time(), _command_mac(key)
    again = {m: at for m, at in (_read_held() or {}).get("again", {}).items() if now - at <= 60 * HOLD_MINUTES}
    _write_held({"session": _CALLER["session"], "mac": mac, "at": now, "armed": False, "passed": list(_PASSED),
                 "again": {**again, mac: now} if retry else again})
    _ACTION[0] = "held"
    return _deny(reason)


def _ask(out: dict | None) -> dict | None:
    """The checks' answer, with the holds that ask you put to it: a refusal stays a refusal."""
    h = dict((out or {}).get("hookSpecificOutput") or {"hookEventName": "PreToolUse"})
    if not _ASKS or h.get("permissionDecision") == "deny":
        return out
    asks = _ASKS + ([h["permissionDecisionReason"]] if h.get("permissionDecision") == "ask" else [])
    h.update(permissionDecision="ask", permissionDecisionReason=" ".join(asks) + " Allow it only if you meant it: it "
             "runs this once. (Claude: if it is not allowed, don't change the call to get past this.)")
    _ACTION[0] = "held"
    return {**(out or {}), "hookSpecificOutput": h}


def _deny(reason: str) -> dict:
    return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                   "permissionDecisionReason": reason}}


# What other modules use from here (cursor.py, githook.py, gitcheck.py). hook.py takes them under the names it
# always had. _arm_held and _write_held have no public name on purpose: a command that imports them is refused
# (hook._SELF_CLI), and that check goes by their names.
ACTION, NOTE, FOUND, EXTRA, SKIPS = _ACTION, _NOTE, _FOUND, _EXTRA, _SKIPS
skip, summary, dry, deny, hold = _skip, _summary, _dry, _deny, _hold
