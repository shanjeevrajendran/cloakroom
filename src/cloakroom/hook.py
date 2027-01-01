"""Claude Code hooks. Reads the hook JSON on stdin, prints the hook's JSON answer.

  prompt  (UserPromptSubmit): block prompts holding secrets/PII - a prompt can't be rewritten, only blocked.
  post    (PostToolUse): mask every string in the tool result before Claude sees it.
  pre     (PreToolUse): local tools get real values back; Bash only when safe; outbound tools keep placeholders
                        and are denied if they carry a real value.

Fail-closed: any error blocks the prompt, withholds the output, or denies the call.
"""
from __future__ import annotations

import json
import os
import re
import sys
import time
from urllib.parse import unquote_plus, urlsplit

from . import attached, client, config, crypto, decode, egress, engine, events, filelog, handoff, history, media, money, ownfolder, safe, shell, typed
# The git commit and push check (gitcheck.py) and what one hook call notes down and how a call is held (hookcall.py)
# were part of this file, and their names are still here: tests, githook.py and cursor.py use them from hook.
from .gitcheck import (COMMIT_KINDS, GIT_MAX_TEXT, GIT_SECONDS, _git_bash_path, _git_hold,  # noqa: F401
                       _git_steps, _git_would_commit, commit_hashes, git_added)
from .hookcall import (ALLOW_HOW, ASK_MODES, HOLD_MINUTES, _ACTION, _ASKS, _CALLER, _EXTRA, _FOUND, _NOTE, _PASSED,  # noqa: F401
                       _SKIPS, _allowed_once, _arm_held, _ask, _command_mac, _deny, _dry, _held_file,
                       _hold, _read_held, _resent, _skip, _summary, _write_held)
from .hookentry import STRUCTURAL, _withhold, closed
from .vault import ANY_PLACEHOLDER, OLD_FORMAT, PLACEHOLDER, Vault

SHELL_TOOLS = {"Bash", "PowerShell"}
LOCAL_FILE_TOOLS = {"Read", "Write", "Edit", "MultiEdit", "NotebookEdit", "NotebookRead", "Glob", "Grep", "LS",
                    "apply_patch"}  # apply_patch: Codex's file edits (agents.py)
GUIDE = ("Cloakroom note: values like PII_EMAIL_1_k7q2ab are placeholders for real data kept on this machine. Use them "
         "verbatim in Write, Grep and local Bash commands, and in Edit's new_string: Cloakroom restores the real "
         "values before the tool runs and masks them again in the output. Edit's old_string must not contain a "
         "placeholder (the file holds the real value, so it won't match): anchor old_string on nearby text without "
         "placeholders, or rewrite the file with Write. Copy placeholders exactly, tag included: Cloakroom restores "
         "only the ones it issued in this session. Don't try to recover the real values.")
PRIME_MAX_BYTES = 512 * 1024
STOPPED = "Cloakroom stopped this message, so it wasn't sent."  # agents.py reads this and COPY_HEAD
COMMANDS = """\
What you can type:
  cr! <your message>   send this one message unchecked
  cr: pause 10m        stop checking your messages for 10 minutes (up to 240m)
  cr: resume           start checking them again
Files Claude reads and tool output are still checked while paused; files attached with @ are not.
(cr: allow is for a command Cloakroom held, not for a message.)
"""
COPY_HEAD = "Or send this safe copy. Claude sees placeholders, not the real values:\n"
FILE_TIP = "Put the private part in a file and ask Claude to read it: Cloakroom masks it on the way in."
# What each kind is called in that message: one, several
KIND_WORDS = {"SECRET": ("key or password", "keys or passwords"), "PASSWORD": ("key or password", "keys or passwords"),
              "ACCOUNT": ("account number", "account numbers"), "CARD": ("card number", "card numbers"),
              "SSN": ("Social Security number", "Social Security numbers"), "IBAN": ("IBAN", "IBANs"),
              "BANK": ("bank account or routing number", "bank account or routing numbers"),
              "EMAIL": ("email address", "email addresses"), "PHONE": ("phone number", "phone numbers"),
              "ADDRESS": ("postal address", "postal addresses"), "URL": ("web address", "web addresses"),
              "DATE": ("date", "dates"), "PERSON": ("name", "names")}
# Claude Code caps its own hook text (systemMessage, additionalContext) at 10,000 characters and Codex at about 2,500
# tokens; none of the three agents caps a stop reason, but a longer copy is no longer something to read and resend.
COPY_MAX = 10_000
_ALLOW_CMD = re.compile(r"(?i)^\s*cr:\s*allow(?:\s+once)?\s*$")
_GIVE_CMD = re.compile(r"(?i)\bcr:\s*give\b")
GIVE_TIP = "Cloakroom: never type a value here. In a terminal run: cloakroom give NAME (hidden prompt), then paste the placeholder it prints."
_PAUSE_CMD = re.compile(r"(?i)^\s*cr:\s*(pause(?:\s+(\d{1,3})\s*m(?:in(?:utes?)?)?)?|resume)\s*$")


def _strings(value, fn):
    """Apply fn to every string leaf; returns (new value, changed)."""
    if isinstance(value, str):
        new = fn(value)
        return new, new != value
    if isinstance(value, dict):
        out, changed = {}, False
        for k, v in value.items():
            if k in STRUCTURAL:  # never touch fields Claude Code needs to accept the result
                out[k] = v
                continue
            out[k], c = _strings(v, fn)
            changed |= c
        return out, changed
    if isinstance(value, list):
        out, changed = [], False
        for v in value:
            nv, c = _strings(v, fn)
            out.append(nv)
            changed |= c
        return out, changed
    return value, False


def _skip_message(session: str) -> str:
    """The first-in-this-session skip notes, e.g. "Cloakroom didn't check this git push: it was larger than 4 MB"."""
    out = []
    for reason, check, what, say, numbers in _SKIPS:
        if not say:
            continue
        flag = config.private_dir("skip-noted") / f"{config.safe_name(session)}.{reason}.{''.join(c for c in check if c.isalnum())}"
        if flag.exists():
            continue
        flag.touch(mode=0o600)
        msg = f"Cloakroom didn't check {what}: {events.skip_why({'reason': reason, **numbers})}"
        if msg not in out:
            out.append(msg)
    return " · ".join(out)


PROMPT_OK = {"PERSON"}  # names you type yourself go through; Cloakroom can only block a prompt, not mask it


def _strict_stops(text: str, found, given, always) -> bool:
    """With strict_prompts on: one of these fresh finds (typed.Found-like: start, end, kind, source) is a reason to stop a
    prompt. Names only are none, nor is one plain lowercase word taken for a key or password ("preferences") or a word of
    a sentence ("the token: Word reads it once"). Not one with a digit, a capital or a symbol beside it (the start of a
    password), nor one you told Cloakroom to mask or handed over (cloakroom give)."""
    def ordinary(start, end, kind, source):
        word = text[start:end]
        if kind not in ("SECRET", "PASSWORD") or source == "your-rule" or word in given or any(word in f.value(text) for f in always):
            return False
        return (engine.plain_word(word) and not engine.attached(text, start, end)
                or engine._ordinary(word) and engine.in_sentence(text, start, end))
    return any(kind not in PROMPT_OK and not ordinary(start, end, kind, source) for start, end, kind, source in found)


def _pause_file():
    return config.private_dir() / "pause.json"


def paused_minutes() -> int:
    """Minutes left on a prompt-check pause you started with `cr: pause`, 0 when not paused."""
    try:
        left = json.loads(_pause_file().read_text())["until"] - time.time()
    except (OSError, ValueError, KeyError):
        return 0
    return max(0, -(-int(left) // 60)) if left > 0 else 0


# The blocks the Claude app puts in a prompt beside your words: its notes, other sessions' messages, a command's output,
# text you pasted. They can quote anything, a cr: command too.
_BLOCKS = ("(?:system-reminder|side-sessions-event|task-notification|cross-session-message|agent-message|ci-monitor-event|"
           "scheduled-task|pasted_content|local-command-(?:caveat|stdout|stderr)|command-(?:name|message|args)|"
           "bash-(?:input|stdout|stderr))")
_BLOCK_OPEN = re.compile(rf"(?m)^[ \t]*<{_BLOCKS}(?:\s[^<>]*)?>")
_BLOCK_CLOSE = re.compile(rf"</{_BLOCKS}>")
_ANY_TAG = re.compile(r"<(/?)([A-Za-z][\w-]*)")


def _own_words(prompt: str) -> str:
    """The part of a prompt that is yours for certain; only a command there counts. After blocks that come first, it
    starts at the last closing tag: a block's text can fake its own end, but the real one still follows. "" when even
    then a tag closes that never opened (a block this list doesn't know)."""
    first = _BLOCK_OPEN.search(prompt)
    if not first:
        return prompt
    if prompt[:first.start()].strip():
        return prompt[:first.start()]
    end = _blocks_end(prompt)
    return "" if _in_a_block(prompt, end) else prompt[end:]


def _blocks_end(prompt: str) -> int:
    return max((m.end() for m in _BLOCK_CLOSE.finditer(prompt)), default=len(prompt))


def _in_a_block(prompt: str, start: int) -> bool:
    """A tag closes after start that never opened there: start may be inside a block."""
    opened = set()
    for m in _ANY_TAG.finditer(prompt, start):
        if m.group(1) and m.group(2) not in opened:
            return True
        opened.add(m.group(2))
    return False


_YOUR_BLOCKS = re.compile(r"\s*<(?:pasted_content|command-(?:name|message|args)|bash-input)\b")  # you put those there


def _where_found(r: dict) -> str:
    """Which part of a stopped prompt holds what was found, read from its masked copy: your words, a note of the app or
    both. "" when a part can't be told for certain (a note can fake its own end)."""
    copy, notes, pos = r["text"], [], 0
    while opened := _BLOCK_OPEN.search(copy, pos):
        end = copy.find(f"</{re.search(r'[a-z][a-z-]*', opened.group()).group()}>", opened.end())
        pos = copy.index(">", end) + 1 if end >= 0 else len(copy)
        notes.append((opened.start(), pos, "yours" if _YOUR_BLOCKS.match(opened.group()) else "note"))
    first, end = notes[0][0] if notes else len(copy), _blocks_end(copy)
    after = "" if notes and _in_a_block(copy, end) else "yours"
    parts = set()
    for ph in {p for p, _, _ in r["masked"]}:
        at = [m.start() for m in re.finditer(re.escape(ph), copy)] if ph else []
        parts |= {next((whose for a, b, whose in notes if a <= i < b), "yours" if i < first else after if i >= end else "")
                  for i in at} or {""}
    return {("yours",): ", in your own words", ("note",): ", in a note the Claude app attached, not in your own words",
            ("note", "yours"): ", in your own words and in a note the Claude app attached"}.get(tuple(sorted(parts)), "")


def _control(prompt: str) -> dict | None:
    """Your own controls, typed as a prompt. They are answered here and never reach Claude (a block is the only way
    a prompt hook can stop a prompt), so only you can pause: Claude never sends these. In Claude Code they
    are answered without a stop (_not_stopped)."""
    if _ALLOW_CMD.match(prompt):
        _ACTION[0] = "allow armed"
        return {"decision": "block", "reason": _arm_held()}
    if _GIVE_CMD.search(prompt):
        _ACTION[0] = "give stopped"
        return {"decision": "block", "reason": GIVE_TIP}
    m = _PAUSE_CMD.match(prompt)
    if not m:
        return None
    if m.group(1).lower() == "resume":
        _ACTION[0] = "pause off"
        _pause_file().unlink(missing_ok=True)
        return {"decision": "block", "reason": "Cloakroom: prompt checks are back on."}
    minutes = min(int(m.group(2) or 10), 240)
    _ACTION[0] = "pause on"
    fd = os.open(_pause_file(), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump({"until": time.time() + 60 * minutes}, f)
    return {"decision": "block", "reason": f"Cloakroom: prompt checks paused for {minutes} min. Tool output is still "
                                           "masked. Turn checks back on early: cr: resume."}


def _egress_hold(command: str, session: str, vault: Vault, powershell: bool, money_why: str = "") -> dict | None:
    """Hold a command that would send a known secret off this machine: a value already in the session vault (plain
    or encoded), a key the rules recognise, or a literal token in a credential header. Labels only in the reason.
    money_why: the command would also move money (money.reason): one hold names both, one cr: allow covers it."""
    via = shell.egress(command, powershell)
    if not via:
        return _money_hold(command, money_why) if money_why else None
    cfg = config.load()
    found, spans = [], []
    by_value = vault.by_value
    known = {v: k for v, k in engine.known_values(vault, cfg["always"]).items() if k in engine.KNOWN_KINDS}
    for a, b, value, how in decode.find_known(command, known):
        ph = by_value.get(value)
        label = ph or "one of your always-mask values"
        found.append(label if how == "plain" else f"{label} ({how})")
        spans.append((a, b))
        _FOUND.append((ph or "", ph.split("_")[1] if ph else "SECRET"))
    literal = [] if found else shell.literal_tokens(command)  # a literal token the rules may not know
    for where in literal:
        found.append(f"a literal token in an {where}" if where[0].lower() in "aeioux" else
                     f"a literal token in a {where}")
        _FOUND.append(("", "SECRET"))
    keys, _ = engine.detect(command, "rules", cfg["allow"], cfg["always"])
    for f in keys:
        if f.kind not in ("SECRET", "PASSWORD") or any(a < f.end and f.start < b for a, b in spans):
            continue
        if literal and f.source == "keyed-secret":  # the same header value, already named above
            continue
        found.append(f"a {f.kind} ({f.source})")
        _FOUND.append(("", f.kind))
    if not found:
        return _money_hold(command, money_why) if money_why else None
    if money_why:
        _NOTE[0], _EXTRA["money"] = f"money: {money_why}", money_why
    what = ", ".join(dict.fromkeys(found))
    also = f" and it would move money ({money_why})" if money_why else ""
    return _hold(command, f"Cloakroom held this command: it would send {what} off this machine (via {via}){also}. A "
                          f"secret that has left can't be called back. To send it anyway, "
                          f"{ALLOW_HOW.format(agent='Claude', what='command')} Claude: "
                          f"don't change or re-encode the value to get past this; use an environment variable the "
                          f"user sets, or ask the user.", f"egress via {via}: would hold")


def _money_hold(key: str, why: str) -> dict | None:
    """Hold a call that would move money (money.py) until you type cr: allow; key is the command, or the tool name and
    its input, so only the same call passes once."""
    _NOTE[0], _EXTRA["money"] = f"money: {why}", why
    return _hold(key, f"Cloakroom held this call: it would move money ({why}). To run it, "
                      f"{ALLOW_HOW.format(agent='Claude', what='call')} Claude: don't "
                      f"change the call to get past this; ask the user.", f"money ({why}): would hold")


def _long_hold(command: str) -> dict | None:
    """Codex, with codex_hold_long_running on: hold a command that obviously keeps running (shell.long_running).
    Codex stops waiting on it after a while and runs no PostToolUse hook on what it prints after that, so that
    output would reach the model unmasked. Held events carry hold=long-running, so false holds can be counted."""
    what = shell.long_running(command)
    if not what:
        return None
    _NOTE[0], _EXTRA["hold"] = f"long-running: {what}", "long-running"
    return _hold(command, f"Cloakroom held this command: {what} keeps running, and what it prints after Codex stops "
                          f"waiting won't be masked. To run it anyway, "
                          f"{ALLOW_HOW.format(agent='Codex', what='command')} Codex: don't change the command "
                          "to get past this; ask the user.", f"long-running ({what}): would hold")


def on_prompt(data: dict) -> dict | None:
    out = _on_prompt(data)
    note = (_install_note_once(data.get("session_id", "default")) or crypto.denial_notice() or _plugin_setting(data, True)
            or _fewer_stops_note(data))
    if _ACTION[0] != "paused" and (out or {}).get("decision") != "block":  # kept for the message that goes
        note = " · ".join(filter(None, (note, _instructions(data, True))))
    if note:
        out = dict(out or {})
        out["systemMessage"] = note + (" · " + out["systemMessage"] if out.get("systemMessage") else "")
    return out


def _not_stopped(control: dict, prompt: str) -> dict | None:
    """Claude Code shows a stopped prompt as an error, and your own control holds nothing private: it is answered and
    goes on, and Claude is told what it did. cr: give is stopped only with something typed after it that isn't a bare
    NAME (it may be the value); else None: the prompt is checked like any other."""
    if _GIVE_CMD.search(prompt):
        if re.match(r"\s*(?i:cr:\s*give)\s+(?![A-Z][A-Z0-9_]*\s*$)\S", prompt):
            return control
        _ACTION[0] = ""
        return None
    said = control["reason"]
    todo = ("Run the call Cloakroom last held in this session again now, unchanged." if "may run once" in said else
            "If Cloakroom held a call earlier in this conversation, run that same call again, unchanged: it will be held "
            "or asked about anew. Else tell the user nothing is held." if _ALLOW_CMD.match(prompt) else
            "Nothing else to do: say so in one line.")
    return {"systemMessage": said, "hookSpecificOutput": {
        "hookEventName": "UserPromptSubmit", "additionalContext":
        f"The user typed a Cloakroom control, and Cloakroom has already acted on it: {said} {todo}"}}


def _on_prompt(data: dict) -> dict | None:
    prompt = data.get("prompt", "")
    own = _own_words(prompt)
    control = _control(own)
    if control and data.get("_cloakroom_agent", "claude") == "claude":
        control = _not_stopped(control, own)
    if control:
        return control
    if own.lstrip().lower().startswith("cr!"):  # you chose to send this one prompt as it is
        _ACTION[0] = "sent anyway"
        return None
    left = paused_minutes()
    if left:
        _ACTION[0] = "paused"
        return {"systemMessage": f"cloakroom: prompt checks paused, {left} min left (cr: resume to turn them back on)"}
    session = data.get("session_id", "default")
    masked = client.mask(prompt, session)  # what it holds is remembered, so files and tool output with it are masked
    strict = client.find(prompt, session) if config.load().get("strict_prompts") is True else None
    return _judge(data, prompt, masked, strict)


def _judge(data: dict, prompt: str, masked: dict | None, strict: list | None, no_copy: str = "") -> dict | None:
    """Stop a prompt, let it through with a line, or let it through (typed.py). masked: its masked copy, None when the
    service isn't answering. strict: with strict_prompts on, everything found in it now ((start, end, kind, source));
    then any of it stops the prompt, and only cr! gets past, as before 1.7.0."""
    session, cfg = data.get("session_id", "default"), config.load()
    notes, end = typed.app_notes(prompt, session)

    def in_a_note(f):
        return any(a <= f[0] < b for a, b in notes)
    found = typed.look(prompt, session, cfg)
    note = [f for f in found if f.level == typed.STOP and in_a_note((f.start,))]
    own = [f for f in found if not in_a_note((f.start,)) and not (strict is not None and f.level == typed.WARN)]
    files = {}  # id of a find in a file you attached with @ -> (the file, the find)
    if data.get("_cloakroom_agent", "claude") == "claude" and "@" in prompt:
        yours = [f for f in attached.mentions(prompt, data.get("cwd") or os.getcwd()) if not in_a_note((f.at,))]
        files = {id(f): (file, f) for file, f in attached.look(yours, session, cfg, _in_words)}
    sure = typed.surely_yours(prompt, end)

    def surely(f):
        a, b = (files[id(f)][0].at,) * 2 if id(f) in files else (f.start, f.end)
        return sure[0] <= a and b <= sure[1]
    stops, words, again = typed.decide(own + [typed.as_word(f) for f in note] + [f for _, f in files.values()], surely, session,
                                       str(data.get("prompt_id") or data.get("turn_id") or ""), resend=strict is None)
    in_files, stops = [files[id(f)] for f in stops if id(f) in files], [f for f in stops if id(f) not in files]
    went, words = [files[id(f)] for f in words if id(f) in files], [f for f in words if id(f) not in files]
    fresh = [f for f in strict or () if not in_a_note(f)]
    if stops or in_files or _strict_stops(prompt, fresh, set(handoff.values(session).values()), engine._always(prompt, cfg["always"])):
        cut = notes + [(file.at, file.at + 1) for file in dict.fromkeys(file for file, _ in in_files)]  # the copy without that @
        old_style = strict is not None and bool(stops or _strict_stops(prompt, fresh, (), ()))
        return _stop(data, "".join(_outside(prompt, sorted(cut))), prompt, stops, in_files, masked, old_style, again, no_copy, end)
    said = [typed.warning(typed.named(w, prompt, base), any(f.change for f in w), who) for w, base, who in (
        ([f for f in words if not in_a_note((f.start,))], end, "your message"),
        ([f for f in words if in_a_note((f.start,))], len(prompt), "a note the Claude app added")) if w]
    said += [attached.lines_of(went)] if went else []
    return {"systemMessage": " · ".join(said)} if said else None


def _outside(text: str, spans: list[tuple[int, int]]) -> list[str]:
    at = [0, *(x for span in spans for x in span), len(text)]
    return [text[a:b] for a, b in zip(at[::2], at[1::2])]


def _in_words(kinds: list[str]) -> str:
    """ "1 key or password, 2 email addresses"."""
    counts: dict = {}
    for k in sorted(kinds, key=lambda k: list(KIND_WORDS).index(k) if k in KIND_WORDS else 99):
        words = KIND_WORDS.get(k, (f"{k.lower()} value", f"{k.lower()} values"))
        counts[words] = counts.get(words, 0) + 1
    return ", ".join(f"{n} {words[n > 1]}" for words, n in counts.items())


def _stop(data: dict, yours: str, prompt: str, stops: list, in_files: list, masked: dict | None, strict: bool, again: bool, no_copy: str,
          end: int) -> dict | None:
    """The answer that stops a prompt, its line in the log, and its values out of the session's transcript. yours: the
    prompt without the app's own notes, which is what the safe copy repeats. in_files: what stops it in files attached
    with @. strict: the message as it was before 1.7.0."""
    session = data.get("session_id", "default")
    if masked is not None and yours != prompt and not strict:
        masked = client.mask(yours, session)
    r = dict(masked or {"text": "", "masked": []})
    if masked is None and strict:  # to say what was found; its placeholders are nobody's, so there is no copy
        cfg = config.load()
        only_rules = engine.mask(prompt, Vault(), "rules", cfg["allow"], cfg["always"])
        r = {"text": only_rules.text, "masked": only_rules.masked}
    if masked is not None:
        vault = handoff.vault_for(session)
        for f in stops:  # a value only typed.py's own rules know (a number after "ssn") is in the copy as it was typed
            if f.value in r["text"]:
                ph = vault.placeholder(f.value, f.kind)
                r["text"] = r["text"].replace(f.value, ph)
                r["masked"] = [*r["masked"], (ph, f.kind, "typed")]
        ph_of = {f.value: vault.by_value.get(f.value, "") for f in stops}
        if any(typed.still_in(r["text"], f.value) for f in [*stops, *(f for _, f in in_files)]):
            no_copy = no_copy or "No safe copy: one value couldn't be replaced."
    listed = r["masked"] if strict else [(ph_of[f.value] if masked is not None else "", f.kind, "") for f in stops]
    listed = [*listed, *(("", f.kind, "") for _, f in in_files)]
    _FOUND.extend((p, k) for p, k, _ in listed)
    if _dry("prompt", f"would block: {_summary([k for _, k, _ in listed])}"):
        return None
    if strict:
        reason = _stop_reason(r, no_copy) + (f"\n\nAlso {attached.stop_line(in_files)}. {attached.TIP}" if in_files else "")
    else:
        if not no_copy and not r["text"].strip():
            no_copy = "No safe copy."
        if len(r["text"]) > COPY_MAX:
            no_copy = "Too long for a safe copy."
        what = [f"looks like {typed.named(stops, prompt, end)}"] if stops else []
        what += [f"{attached.stop_line(in_files)}. {attached.TIP[:-1]}"] if in_files else []
        reason = typed.stop_reason(", and ".join(what), again, r["text"].strip("\n"), f"{no_copy} {FILE_TIP}" if no_copy else "")
    out = {"decision": "block", "reason": reason}
    # the transcript may already hold the text, or get it just after this hook: scrub now and at the next stop and end
    try:
        line = ""
        if masked is not None:
            history.mark_stopped(session, [p for p, k, _ in listed if p and k not in PROMPT_OK])
            line = _scrub(data, full=False)
    except Exception:
        line = ""  # the prompt is stopped either way; the session end tries again
    return {**out, "systemMessage": line} if line else out


def _scrub(data: dict, full: bool) -> str:
    """Take stopped prompts' values (full: and every key and password) out of this session's own Claude Code
    transcript; the report line, or "" when nothing changed. Codex and Gemini transcripts are not touched (docs-LIMITS)."""
    if data.get("_cloakroom_agent", "claude") != "claude":
        return ""
    tally, root = history.scrub_session(data.get("transcript_path"), data.get("session_id", "default"), full)
    if not tally:
        return ""
    events.record("scrub", data, "scrubbed", [("", k) for k, n in tally.items() for _ in range(n)], 0.0)
    return history.summary(tally, root)


def on_scrub(data: dict) -> dict | None:
    """Stop (after each reply: does something only when a prompt was stopped in this session), SessionEnd (the
    safety net: also every key and password in the transcript, then the stopped list is done) and PostToolUseFailure."""
    if data.get("hook_event_name") == "PostToolUseFailure":
        # a failed call's error text: Claude Code lets this hook add context but not change the text, so it can't be
        # masked, only counted as unchecked (logged, told once per session, shown in `cloakroom report`)
        _skip("failed-command", "error output of a failed tool call", "the error output of this failed tool call")
        return None
    end = data.get("hook_event_name") == "SessionEnd"
    if end and data.get("_cloakroom_agent") == "cursor":
        from . import cursor
        cursor.cleanup(data.get("session_id", "default"))
    line = _scrub(data, full=end)
    if end:
        history.clear_stopped(data.get("session_id", "default"))
        typed.forget(data.get("session_id", "default"))
    return {"systemMessage": line} if line else None


def _stop_reason(r: dict, no_copy: str = "") -> str:
    """What you read when a prompt is stopped: what was found and where, what you can type, then your prompt back with
    placeholders the session's vault holds, so the agent's later use of them is restored locally like any masked value.
    Without a copy (no_copy, too long, or a value that got no placeholder): why, and the advice to use a file."""
    found = _in_words([k for _, k in {(p, k) for p, k, _ in r["masked"]}])
    copy = r.get("text", "")
    if not all(p and p in copy for p, _, _ in r["masked"]):  # every value must have become a placeholder
        no_copy = no_copy or "No safe copy: one value couldn't be replaced."
    elif len(copy) > COPY_MAX:
        no_copy = no_copy or "Too long for a safe copy."
    return (f"{STOPPED}\nFound: {found}{_where_found(r)}.\n\n{COMMANDS}\n"
            + (f"{no_copy} {FILE_TIP}" if no_copy else COPY_HEAD + copy))


def on_post(data: dict) -> dict | None:
    if data.get("_cursor_event") == "postToolUse" and not str(data.get("tool_name", "")).startswith("mcp__"):
        return None  # Cursor: only an MCP tool's output can be replaced (cursor.py masks the rest before it runs)
    session, kinds = data.get("session_id", "default"), []
    if data.get("tool_use_id"):  # a restoring write ran: log where its real values landed (filelog.py)
        filelog.complete(str(data["tool_use_id"]), Vault(config.vault_path(session)))
    roots = [data.get("cwd") or os.getcwd()]
    read = str((data.get("tool_input") or {}).get("file_path") or "") if data.get("tool_name") == "Read" else ""
    raw, converted = data.get("tool_response"), ""
    if data.get("tool_name") == "Read":  # PDFs become their text layer, scans and pictures OCR text (media.py)
        stop, answer, raw, converted = _convert_read(data, raw)
        if stop:
            return answer
    img, n = "", None  # img: what happened to MCP images, for every message below
    view = data.get("tool_name") == "view_image"  # Codex's picture tool: the same policy as MCP pictures
    if str(data.get("tool_name", "")).startswith("mcp__") or view:  # screenshots and pictures: OCR text, never pixels
        stop, answer, raw, converted, img, n = _convert_pictures(data, raw, roots, view, converted)
        if stop:
            return answer
    new, changed = _mask_strings(raw, session, converted, roots, read, kinds, _commits(data, raw, roots[0]))
    before = len(kinds)
    new, hits = _encoded_check(new, data, session, roots, kinds)
    return _post_answer(data, session, new, changed or len(kinds) > before, converted, kinds, img, n, hits)


def _commits(data: dict, raw, cwd: str) -> set[str]:
    """The commit hashes in a shell command's output, when it ran git (gitcheck.commit_hashes)."""
    command = (data.get("tool_input") or {}).get("command", "") if data.get("tool_name") in SHELL_TOOLS else ""
    if not isinstance(command, str) or "git" not in command:
        return set()
    texts = []
    _strings(raw, lambda s: texts.append(s) or s)
    return commit_hashes("\n".join(texts), command, cwd, data.get("tool_name") == "PowerShell")


def _convert_read(data: dict, raw):
    """A Read result: PDFs become their text layer, scans and pictures OCR text (media.py).
    Returns (stop, answer, raw, converted); stop is True when answer is already the hook's answer."""
    cfg = config.load()
    ocr = media.Ocr.from_config(cfg)
    raw, converted = media.convert(raw, (data.get("tool_input") or {}).get("file_path", ""),
                                   allow_images=bool(cfg.get("allow_images")), ocr=ocr)
    if ocr.pages or ocr.error:
        _NOTE[0] = (f"ocr pages={ocr.pages} ms={ocr.ms:.0f}" if not ocr.error else
                    f"ocr failed ({ocr.error})")
    if converted == "image-allowed":
        _ACTION[0] = "image passed"
        return True, {"systemMessage": "cloakroom: an image went to Claude unchecked (allow_images is on)"}, raw, converted
    if converted == "held":
        _ACTION[0] = "withheld"
        if _dry("post", "Read: would hold back a non-text result"):
            return True, None, raw, converted
        return True, {"hookSpecificOutput": {"hookEventName": "PostToolUse", "updatedToolOutput": raw},
                      "systemMessage": "cloakroom: held back a Read result it can't check (image or PDF without text)"
                      }, raw, converted
    return False, None, raw, converted


def _convert_pictures(data: dict, raw, roots: list[str], view: bool, converted: str):
    """MCP pictures and Codex's view_image: OCR text, never pixels.
    Returns (stop, answer, raw, converted, img, n); stop is True when answer is already the hook's answer."""
    cfg = config.load()
    ocr = media.Ocr.from_config(cfg)
    if view and cfg.get("allow_images"):
        _ACTION[0] = "image passed"
        return (True, {"systemMessage": "cloakroom: an image went to Claude unchecked (allow_images is on)"}, raw,
                converted, "", None)
    raw, n = media.convert_mcp(raw, allow_images=bool(cfg.get("allow_images")), ocr=ocr)
    if view and not any(n.values()):  # a result shape Cloakroom doesn't know: read the picture from its path
        ti = data.get("tool_input") or {}
        where = str((ti.get("path") or ti.get("command") if isinstance(ti, dict) else ti) or "")
        raw, n = media.convert_mcp(media.file_image(os.path.join(roots[0], where)), ocr=ocr)
    if ocr.pages or ocr.error:
        _NOTE[0] = f"ocr pages={ocr.pages} ms={ocr.ms:.0f}" + (f" ocr failed ({ocr.error})" if ocr.error else "")
    img = "; ".join(x for x in (
        f"{n['ocr']} image(s) read by local OCR, the picture not sent" if n["ocr"] else "",
        f"{n['held']} image(s) held back (no OCR text)" if n["held"] else "",
        f"{n['allowed']} image(s) sent unchecked (allow_images is on)" if n["allowed"] else "") if x)
    if n["ocr"]:
        converted = "ocr"  # the OCR text gets OCR masking (digit runs), like a Read picture
    elif n["held"]:
        converted = "held"
    if n["allowed"] and not (n["ocr"] or n["held"]):
        _ACTION[0] = "image passed"
    return False, None, raw, converted, img, n


def _mask_strings(raw, session: str, converted: str, roots: list[str], read: str, kinds: list, commits=()):
    """Mask every string in the tool result; kinds and _FOUND get what was found. Returns (new value, changed)."""
    token = _own_token()

    def fn(s):
        if len(s) < 4:
            return s
        r = client.mask(s, session, ocr=converted == "ocr", roots=roots, read=read,
                        **({"commits": commits} if commits else {}))
        kinds.extend(k for _, k, _ in r["masked"])
        _FOUND.extend((p, k) for p, k, _ in r["masked"])
        if token and token in r["text"]:
            kinds.append("SECRET")
            _FOUND.append(("", "SECRET"))
            return r["text"].replace(token, OWN_TOKEN)
        return r["text"]
    return _strings(raw, fn)


def _mask_seen(t: str, values: dict, vault: Vault, kinds: list) -> str:
    """Mask plain copies of names, addresses, links... this session masked before and the engine left alone here. The
    model can misread an ordinary word as a name once, and every later output with that word was withheld as encoded.
    A copy may be wrapped over two lines; the whole word around it is masked, so a write-back restores it."""
    found = []
    for v, kind in values.items():
        if kind in engine.KNOWN_KINDS or len(decode.squeeze(v)) < decode.KNOWN_MIN:
            continue
        words = r"\s*".join(re.escape(w) for w in v.split())
        found += [(*decode.word_edges(t, *m.span()), kind) for m in re.finditer(words, t)]
    own = [m.span() for m in ANY_PLACEHOLDER.finditer(t)]
    out, last = [], 0
    for a, b, kind in sorted(found, key=lambda f: (f[0], -f[1])):
        if a < last or any(a < d and c < b for c, d in own):
            continue
        ph = vault.placeholder(t[a:b], kind, derived=t[a:b] not in values)
        kinds.append(kind)
        _FOUND.append((ph, kind))
        out += [t[last:a], ph]
        last = b
    return "".join(out) + t[last:]


def _hide(t: str, places: list, values: dict, vault: Vault, kinds: list) -> str:
    """Mask these places (decode.places) and the words around them; a write-back restores what stood there."""
    own = [m.span() for m in ANY_PLACEHOLDER.finditer(t)]
    spans = []
    for a, b, v in sorted((*decode.word_edges(t, a, b), v) for a, b, v in places):
        if any(a < d and c < b for c, d in own):
            continue  # what is left is found again by the caller's second look
        if spans and a < spans[-1][1]:
            spans[-1][1] = max(b, spans[-1][1])
        else:
            spans.append([a, b, values.get(v, "SECRET")])
    out, last = [], 0
    for a, b, kind in spans:
        ph = vault.placeholder(t[a:b], kind, derived=t[a:b] not in values)
        kinds.append(kind)
        _FOUND.append((ph, kind))
        out += [t[last:a], ph]
        last = b
    return "".join(out) + t[last:]


def _hide_encoded(t: str, private, vault: Vault, kinds: list) -> str:
    """Mask the base64 runs that hold something private, and take out the lines of a memory dump that does.
    private(view): the decoded text holds something."""
    runs = decode.base64_places(t)
    hit = [r for r in runs if private(r[2])]
    if not hit and runs and private("\n".join(r[2] for r in runs)):
        hit = runs  # one value over several runs
    t = _hide(t, [(a, b, "") for a, b, _ in hit], {}, vault, kinds)
    lines = t.splitlines(keepends=True)
    dump = set(decode.dump_lines(t))
    if dump and any(private(v) for v in (decode._od_chars(t), decode._hex_dump(t)) if len(v.strip()) >= 6):
        first = min(dump)
        note = (f"[Cloakroom withheld this output's memory dump ({len(dump)} lines): decoded, it holds secrets or personal data. "
                "The rest of the output is complete.]\n")
        kinds.append("SECRET")
        _FOUND.append(("", "SECRET"))
        t = "".join(note if i == first else "" if i in dump else line for i, line in enumerate(lines))
    return t


def _encoded_check(new, data: dict, session: str, roots: list[str], kinds: list):
    """Re-check the masked output for known values in an encoded or spaced-out form; a plain copy of a name, address
    or link seen before is masked (_mask_seen; kinds and _FOUND get it).
    Returns (new value, hits); each text field that hit is replaced by the withheld note."""
    # Encoded output (od -c, xxd, base64, rev...) can carry values the detectors can't read: decode and re-check
    # each text field, and replace only the fields that hit (structural fields must stay as they are).
    # dates are left out: a fragment like "Oct 11 12:16" repeats harmlessly across a file listing or a log
    vault = Vault(config.vault_path(session))
    known = {v: ph.split("_")[1] for ph, v in vault.by_placeholder.items()
             if "_DATE_" not in ph and not engine.stray_word(vault, ph) and engine.remembered(vault, ph)
             and not engine.code_fragment(vault, ph)}  # pieces of it stand in most source files
    # in the output as typed, a 10-character run counts for keys and numbers (head, cut); an email's or a name's run
    # sits in plain text the engine already judged ("sam.x@quillmere.net" known, "sam.x@example.com" shown)
    secrets = [v for v, k in known.items() if k in engine.KNOWN_KINDS]
    cmd = (data.get("tool_input") or {}).get("command", "")
    reverse = bool(re.search(r"\brev\b|\[array\]::Reverse|-join\s*\(.*\[-1", cmd))
    msg = ("[Cloakroom withheld this output: it holds secrets or personal data in an encoded or spaced-out "
           "form it can't mask safely. " + (
               "This was a direct read already, so the same read gives the same answer. Claude: read the file in "
               "smaller parts (offset and limit); the parts without that data come through. If the rest matters, ask "
               "the user to open the file and look.]" if data.get("tool_name") == "Read" else
               "Read the file directly instead; Cloakroom masks it on the way in.]"))
    hits = []

    def holds_private(view):
        masked = client.mask(view, session, roots=roots)["masked"]
        now = Vault(config.vault_path(session)) if masked else vault  # read again: it holds what this view added
        return not all(engine.code_fragment(now, ph) for ph, *_ in masked)

    def check(t):
        if len(t) < 6:
            return t
        # a word masked once as a name that this text uses as a common noun ("the planner"), or that is a job title,
        # is an ordinary word here: not masked again, not a reason to withhold. Nor is an id of the Claude app or the
        # words "my account number".
        seen = {v: k for v, k in known.items() if not engine.app_id(v, k, t) and not engine.safe_here(v, k, t, roots) and not engine.ACCOUNT_WORDS.fullmatch(v)
                and (k != "PERSON" or not (safe.reason(v, k, False) or engine.common_noun(v, t)))}
        keys = {v: known[v] for v in secrets if v in seen}

        def private(view):
            return decode.known_value_hit(view, seen) or holds_private(view)
        shown = t
        # Only the piece is masked, not the whole output withheld: one word taken for a key once would otherwise cost
        # every later output it stands in. What can't be placed is still withheld.
        if decode.known_value_hit(shown, keys, as_typed=True):
            shown = _hide(shown, decode.places(shown, keys, as_typed=True), keys, vault, kinds)
        if decode.known_value_hit(shown, seen, as_typed=True, runs=False):
            shown = _mask_seen(shown, seen, vault, kinds)
            shown = _hide(shown, decode.places(shown, seen, as_typed=True, runs=False), seen, vault, kinds)
        hit = decode.known_value_hit(shown, keys, as_typed=True) or decode.known_value_hit(shown, seen, as_typed=True, runs=False)
        if not hit and any(private(v) for v in decode.views(shown)):
            shown = _hide_encoded(shown, private, vault, kinds)
            hit = any(private(v) for v in decode.views(shown))
        if not hit and reverse:
            hit = any(private(v) for v in decode.views(shown, reverse=True))
        if hit:
            hits.append(1)
            return msg
        return shown
    new, _ = _strings(new, check)
    return new, hits


def _post_answer(data: dict, session: str, new, changed: bool, converted: str, kinds: list, img: str, n, hits: list):
    """The PostToolUse answer: withheld, masked, checked with nothing to mask, or None when nothing changed."""
    tail = f" (MCP: {img})" if img else ""
    mcp = str(data.get("tool_name", "")).startswith("mcp__")

    def output(value):  # MCP output: also the older field, for Claude Code versions before updatedToolOutput
        o = {"hookEventName": "PostToolUse", "updatedToolOutput": value}
        if mcp:
            o["updatedMCPToolOutput"] = value
        return o
    if hits:
        if _dry("post", f"{data.get('tool_name')}: would withhold encoded output"):
            return None
        return {"hookSpecificOutput": output(new),
                "systemMessage": f"cloakroom: withheld encoded {data.get('tool_name')} output{tail}"}
    if img and not (n["ocr"] or n["held"]) and not changed:  # only allow_images passes: nothing replaced
        return {"systemMessage": f"cloakroom: {img}"}
    if not changed and not converted:
        return None
    if _dry("post", f"{data.get('tool_name')}: would mask {_summary(kinds)}{tail}"):
        return None
    out = output(new)
    what = {"pdf": "PDF text", "ocr": "OCR text", "figures": "notebook (figures held back)"}.get(converted, f"{data.get('tool_name')} output")
    if mcp:
        what = f"{data.get('tool_name')} output"
    if not changed:
        return {"hookSpecificOutput": out, "systemMessage": f"cloakroom: checked {what}, nothing to mask{tail}"}
    guide = _guide_once(session)
    if guide:
        out["additionalContext"] = guide
    return {"hookSpecificOutput": out,
            "systemMessage": f"cloakroom: masked {_summary(kinds)} in {what}{tail}"}


def _prime(command: str, cwd: str, session: str, powershell: bool = False):
    """Scan files a command names before it runs, so the vault knows their values and transformed output
    (od, head -c, cut, sed...) can be recognised afterwards. Cached by path, size and mtime."""
    import shlex
    try:
        # posix=False keeps Windows backslashes; strip the quotes it leaves on
        words = [w.strip("\"'") for w in shlex.split(command, posix=not (powershell or os.name == "nt"))]
    except ValueError:
        words = command.split()
    seen = config.private_dir("primed") / f"{''.join(c for c in session if c.isalnum() or c in '-_')[:80]}.json"
    cache = json.loads(seen.read_text()) if seen.exists() else {}
    for w in words:
        path = os.path.join(cwd, os.path.expanduser(w))
        if w.startswith("-") or not os.path.isfile(path):
            continue
        st = os.stat(path)
        key = f"{os.path.realpath(path)}:{st.st_size}:{st.st_mtime_ns}"
        if st.st_size > PRIME_MAX_BYTES:
            # logged only: the command's output is still masked, so telling you "not checked" would be wrong
            _skip("too-large", "pre-read of a file a command names", say=False, size=st.st_size,
                  limit=PRIME_MAX_BYTES)
            continue
        if key in cache:
            continue
        with open(path, encoding="utf-8", errors="replace") as f:
            client.mask(f.read(), session)
        cache[key] = 1
    fd = os.open(seen, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(cache, f)


def _guide_once(session: str) -> str | None:
    flag = config.private_dir("guided") / config.safe_name(session)
    if flag.exists():
        return None
    flag.touch(mode=0o600)
    return GUIDE


HOME_DENY = ("Cloakroom: its own settings (~/.cloakroom) are changed only by you: from the dashboard, by "
             "typing cr: pause / cr: resume, or in your own terminal. Claude can't change them, and this call might. If the "
             "name only belongs in a document, Claude can write it with the Edit or Write tool.")
WRITE_TOOLS = {"Write", "Edit", "MultiEdit", "NotebookEdit", "apply_patch"}
_PATCH_FILE = re.compile(r"^\*\*\* (?:Add File|Update File|Delete File|Move to): (.+?)\s*$", re.M)


def _write_paths(tool: str, args: dict) -> list[str]:
    """The files a write tool changes: one for Claude Code's tools, every file a Codex patch names."""
    if tool == "apply_patch":
        return _PATCH_FILE.findall(str(args.get("command", "")))
    return [str(args.get("file_path") or args.get("notebook_path") or "")]


def _touches_home(tool: str, args: dict, cwd: str = "") -> bool:
    """A tool call that would change Cloakroom's own files (~/.cloakroom: pause, rules, vault, token). A shell command
    that names them is refused unless it is certain that it only reads or writes somewhere else (ownfolder.py)."""
    import glob
    if tool in WRITE_TOOLS:
        return any(ownfolder.inside(p, cwd) for p in _write_paths(tool, args))
    if tool in SHELL_TOOLS:
        cmd = str(args.get("command", ""))
        posix = tool == "Bash" and os.name != "nt"
        if ownfolder.named(cmd) and not (posix and ownfolder.only_names(cmd, cwd)):
            return True
        # a globbed name (.cloak*/held.json), expanded from the agent's folder and from your home folder; not one of
        # signs alone (.*/) in a text that no shell or program expands
        hits = [m for m in re.finditer(r"[^\s'\"`;|&<>()]*[*?[][^\s'\"`;|&<>()]*", cmd)
                if any(ownfolder.inside(f) for root in (cwd or ".", os.path.expanduser("~"))
                       for f in glob.glob(os.path.join(root, os.path.expanduser(m.group())))[:50])]
        text = ownfolder.literal_spans(cmd) if hits and posix else []
        return any(re.search(r"[\w~]", m.group()) or not any(a <= m.start() and m.end() <= b for a, b in text) for m in hits)
    return False


READ_DENY = ("Cloakroom: its own files (~/.cloakroom) hold the token and the encrypted values behind the placeholders, so Claude "
             "can't open them. Its settings and logs can be read: config.json, pause.json, hook.log, serve.log, dry-run.log.")
_PATH_FIELD = re.compile(r"(?i)path|file|dir|uri|folder|notebook")
_NAMES_ONLY = {"Glob", "LS"}  # they list names, as ls may in a shell


def _reads_home(tool: str, args: dict, cwd: str) -> bool:
    """A tool other than the shell would open one of Cloakroom's own files: any field that names a path counts, so other
    servers' file tools do too. Its logs and settings may be read (ownfolder.py), as from the shell."""
    if tool in SHELL_TOOLS or tool in WRITE_TOOLS or tool in _NAMES_ONLY:
        return False

    def paths(value, named=False):
        if isinstance(value, dict):
            return [p for k, v in value.items() for p in paths(v, bool(_PATH_FIELD.search(str(k))))]
        if isinstance(value, list):
            return [p for v in value for p in paths(v, named)]
        return [re.sub(r"^file://(?:localhost)?", "", value)] if named and isinstance(value, str) and 0 < len(value) < 4096 else []
    if tool == "Grep" and ownfolder.named(str(args.get("glob") or "")):
        return True
    return any("\0" not in p and not ownfolder._readable(p, cwd) for p in paths(args))


OWN_TOKEN = "[Cloakroom's own token]"


def _own_token() -> str:
    """The service's token, to take out of what a search from a folder above ~/.cloakroom prints. "" when there is none."""
    try:
        token = (config.HOME / "token").read_text().strip()
    except OSError:
        return ""
    return token if len(token) >= 20 else ""


KEY_DENY = ("Cloakroom: its vault key in your Keychain is read only by Cloakroom: it unlocks the real values behind "
            "the placeholders. Claude can't read it.")
# Anywhere in the command (bash -c, $(...), a pipe into `security -i`): Apple's security tool with a read of
# Cloakroom's item, a decrypted dump of the whole Keychain, or keyring reading it the way 1.3 stored it
_SECURITY_TOOL = re.compile(r"(?:^|[\s;&|(`'\"/])security(?:\s|$)")
_KEY_ITEM = re.compile(r"(?i)\b(?:find-generic-password|find-internet-password|export)\b[^\n]*?(?:cloakroom|vault-key)"
                       r"|(?:cloakroom|vault-key)[^\n]*?\b(?:find-generic-password|find-internet-password)\b"
                       r"|\bdump-keychain\b[^;&|\n]*?(?:\s-[a-zA-Z]*d|cloakroom)")
_KEYRING_READ = re.compile(r"(?i)\bkeyring\s+get\s+['\"]?cloakroom\b|get_password\s*\(\s*['\"]cloakroom['\"]")


def _reads_key(command: str) -> bool:
    return bool(_SECURITY_TOOL.search(command) and _KEY_ITEM.search(command) or _KEYRING_READ.search(command))


SELF_DENY = ("Cloakroom: approving a held call, approving a site, or switching Cloakroom off is yours to do: type "
             "cr: allow, or run the command in your own terminal. Claude can't run it.")
# The cloakroom program (any path, python -m, uvx, a pty wrapper's ['cloakroom', 'allow']) with a subcommand that
# approves or switches Cloakroom off; the agents' own switches for Cloakroom; its Python API for the same.
_Q = r"""['"]?\s*,?\s*['"]?"""
_SELF_CLI = re.compile(
    r"(?i)(?:^|[\s/'\"`(;|&=,\[])cloakroom(?:\.exe)?" + _Q +
    r"(?:allow(?![\w-])|allow-host(?!\s+--list)|uninstall\b|proxy" + _Q + r"uninstall\b|hook" + _Q + r"prompt\b)"
    r"|\b(?:claude\s+plugins?|gemini\s+extensions?)\s+(?:disable|uninstall|remove|rm)\b[^;&|\n]*\bcloakroom"
    r"|\b(?:pip[\d.]*|pipx|uv\s+(?:tool|pip)|brew)\s+(?:uninstall|remove|rm)\b[^;&|\n]*(?<![\w-])cloakroom(?![\w-])"
    r"|\b(?:import|from)\s+cloakroom\b[^\n]*\b(?:_arm_held|_write_held|set_allowed_hosts|uninstall)")
_RUNNERS = {"sh", "bash", "zsh", "dash", "ksh", "fish", "source", ".", "python", "python3", "node", "perl", "ruby"}
_SEGMENTS = re.compile(r"&&|\|\||[;|\n]")


_REMOVERS = {"rm", "rmdir", "unlink", "mv", "trash", "shred", "chmod", "chflags", "truncate", "cp", "ln", "install"}


def _program_paths() -> list[str]:
    """Where the installed Cloakroom lives (the program on PATH or the one this hook runs, its uv or pipx tool
    folder, an installed package folder): removing any of them leaves the agents' hooks nothing to run."""
    import shutil
    from . import agents
    home, env = os.path.expanduser("~"), os.environ.get
    # tool folders: uv (docs: reference/storage.md) and pipx (paths.py: platformdirs' data folder, then the older
    # ~/.local/pipx and, on Windows, ~/pipx); the defaults stay guarded when UV_TOOL_DIR or PIPX_HOME points elsewhere
    roots = [(home, ".local", "share", "uv", "tools"), (env("XDG_DATA_HOME"), "uv", "tools"),
             (env("APPDATA"), "uv", "data", "tools"), (env("UV_TOOL_DIR"),),
             (home, ".local", "pipx", "venvs"), (home, "pipx", "venvs"), (home, ".local", "share", "pipx", "venvs"),
             (env("XDG_DATA_HOME"), "pipx", "venvs"), (home, "Library", "Application Support", "pipx", "venvs"),
             (env("LOCALAPPDATA"), "pipx", "pipx", "venvs"), (env("PIPX_HOME"), "venvs")]
    found = [shutil.which("cloakroom"), agents.program()] + [os.path.join(*r, "cloakroom") for r in roots if r[0]]
    package = os.path.dirname(os.path.abspath(__file__))
    found += [package] if "site-packages" in package else []  # not a source checkout you work on
    # POSIX: also the link's own name (norm resolves links); Windows: norm's one spelling is the only one
    return list(dict.fromkeys(q for p in found if p
                              for q in (filelog.norm(p),) + (() if os.name == "nt" else (os.path.abspath(p),))))


def _removes_program(command: str, cwd: str) -> bool:
    """rm, mv, chmod... of the installed program, its tool folder, or (rm, mv) a folder holding them."""
    import shlex
    homes = _program_paths()

    def hit(w, up):  # norm's spelling uses "/" on every OS; Git Bash's rm finds cloakroom.exe from "cloakroom"
        p = filelog.norm(_git_bash_path(w, False), cwd)
        return any(q == h or q.startswith(h + "/") or (up and h.startswith(q.rstrip("/") + "/"))
                   for q in (p, p + ".exe") for h in homes)
    if any(hit(t.strip("\"'"), False) for t in _REDIRECT.findall(command)):
        return True
    for seg in _SEGMENTS.split(command):
        try:  # as _command_paths: Windows keeps its backslashes
            words = [w.strip("'\"") for w in shlex.split(seg, posix=os.name != "nt")]
        except ValueError:
            words = [w.strip("'\"") for w in seg.split()]
        first = os.path.basename(words[0]) if words else ""
        if first not in _REMOVERS:
            continue
        args = [w for w in words[1:] if w and not w.startswith("-")]
        if first in ("cp", "ln", "install"):  # only what it writes to
            args = args[-1:]
        if any(hit(w, first in ("rm", "rmdir", "mv", "trash")) for w in args):
            return True
    return False


_SEARCHERS = {"grep", "egrep", "fgrep", "rg", "cat", "head", "tail", "wc", "cut", "nl", "ls", "cd"}


def _only_searches(command: str) -> bool:
    """Every program in a POSIX shell command only reads and prints (_SEARCHERS), so the words of an approve command
    in it are text to look for. Anything that could run or write something else answers False: a substitution, a
    subshell, a redirect, a second line, a background &, another program, a path to one, ripgrep's helper options."""
    import shlex
    command = re.sub(r"\s2>(?:/dev/null|&1)(?=\s|$)", " ", command)
    if re.search(r"[\n\r`]|\$[({'\"\[]", command):
        return False
    lex = shlex.shlex(command, posix=True, punctuation_chars="();<>|&")
    lex.whitespace_split, lex.commenters = True, ""
    try:
        words = list(lex)
    except ValueError:
        return False
    start = True
    for w in words:
        if w and not w.strip("();<>|&"):  # an operator (or a quoted one: read as an operator, the safe side)
            if start or w not in ("|", "||", "&&", ";"):
                return False
            start = True
        elif start and w not in _SEARCHERS or w.startswith(("--pre", "--hostname-bin")):
            return False
        else:
            start = False
    return not start


def _self_cli(command: str, cwd: str, posix: bool = False) -> bool:
    """The command (or a script file it runs: sh x.sh, python x.py, ./x) approves or switches Cloakroom off, or
    removes its installed program. posix: a POSIX shell runs it, so a search for those words can be told apart."""
    if _removes_program(command, cwd):
        return True
    if posix and (_only_searches(command) or ownfolder.only_names(command, cwd)):
        return False
    if _SELF_CLI.search(command):
        return True
    for seg in _SEGMENTS.split(command):
        words = [w.strip("'\"") for w in seg.split()]
        first = os.path.basename(words[0]) if words else ""
        target = next((w for w in words[1:] if not w.startswith("-")), "") if first in _RUNNERS \
            else (words[0] if words and "/" in words[0] else "")
        if target and _SELF_CLI.search(_existing(os.path.join(cwd, os.path.expanduser(target)))):
            return True
    return False


SECRET_FILES = (".env*", ".envrc", "*.pem", "*.key", "credentials*", "*.p12")  # where a key belongs
_DRY_DENY = {"dry-run": "would deny"}  # _commit_check in dry run: log only, and skip the restore's own dry line
# > f, >> f, 2> f, | tee [-a] f; not the arrows in -> and =>, nor >=
_REDIRECT = re.compile(r"(?:(?<![-=>\d])\d?>>?(?!=)|\|\s*tee(?:\s+-a)?)\s*([^\s|;&<>=][^\s|;&<>]*)")
# MCP and agent config files a repo may commit: a token there belongs in an environment reference
AGENT_CONFIGS = (".mcp.json", ".claude/settings.json", ".claude/settings.local.json", ".cursor/mcp.json",
                 ".cursor/hooks.json", ".gemini/settings.json", ".codex/config.toml", ".codex/hooks.json",
                 "claude_desktop_config.json")
_AGENT_DIRS = re.compile(r"(?:^|/)(?:\.gemini/extensions/[^/]+|\.claude/plugins/.*cloakroom[^/]*)(?:/|$)")
_CONFIG_SECRET = re.compile(r'(?i)"(?P<key>[^"\n]*(?:token|key|secret|passw|auth|credential|bearer)[^"\n]*)"\s*:\s*'
                            r'"(?:bearer\s+|token\s+|basic\s+)?(?P<value>[^"\s]*)"')


def _agent_config(path: str) -> bool:
    """An agent's config file (its hooks and MCP servers run commands), or a Gemini extension or Cloakroom's plugin."""
    p = path.replace("\\", "/")
    return any(p == c or p.endswith("/" + c) for c in AGENT_CONFIGS) or bool(_AGENT_DIRS.search(p))


_PATCH_PART = re.compile(r"^\*\*\* (Add File|Update File|Delete File): (.+?)\s*$", re.M)


def _new_text(tool: str, args: dict, raw: str, old: str) -> str | None:
    """The file raw as this write leaves it ("" when deleted); None when Cloakroom can't work it out."""
    if tool == "Write":
        return str(args.get("content", ""))
    if tool == "Delete":
        return ""
    if tool in ("Edit", "MultiEdit"):
        for e in (args.get("edits") or []) if tool == "MultiEdit" else [args]:
            if isinstance(e, dict):
                a, b = str(e.get("old_string", "")), str(e.get("new_string", ""))
                old = old.replace(a, b) if e.get("replace_all") else old.replace(a, b, 1)
        return old
    if tool != "apply_patch":
        return None
    parts = _PATCH_PART.split(str(args.get("command", "")))
    for kind, p, body in zip(parts[1::3], parts[2::3], parts[3::3]):
        if p != raw:
            continue
        lines = [ln for ln in body.splitlines() if not ln.startswith("***")]
        if kind != "Update File":
            return "\n".join(ln[1:] for ln in lines if ln.startswith("+")) if kind == "Add File" else ""
        for hunk in re.split(r"(?m)^@@.*$", "\n".join(lines)):
            rows = hunk.strip("\n").splitlines()
            a = "\n".join(ln[1:] for ln in rows if ln[:1] in (" ", "-"))
            b = "\n".join(ln[1:] for ln in rows if ln[:1] in (" ", "+"))
            if a and a not in old:
                return None
            old = old.replace(a, b, 1) if a else old + b
        return old
    return None


_READERS = {"cat", "head", "tail", "less", "more", "grep", "egrep", "fgrep", "rg", "jq", "ls", "wc", "diff", "stat",
            "file", "bat", "git", "cloakroom", "code", "open", "test", "[", "shasum", "sha256sum", "md5", "cd"}


_FILTERS = _READERS | {"sort", "uniq", "cut", "tr", "echo", "printf", "true", "column"}
_QUOTED = re.compile(r"'[^']*'|\"[^\"]*\"")


def _segments(command: str) -> list[str]:
    """The commands of a line, split at | ; && and line ends, but not inside a quoted pattern ('pre|post'). Where the
    quotes can't be read for certain, split there too: that holds more, never less."""
    quoted = [m.group() for m in _QUOTED.finditer(command)]
    rest = _QUOTED.sub("", command)
    if any(x in command for x in ("\\'", '\\"', "$'", "<<")) or "'" in rest or '"' in rest \
            or any("\n" in q or q[0] == '"' and ("$(" in q or "`" in q) for q in quoted):
        return _SEGMENTS.split(command)
    blank = _QUOTED.sub(lambda m: "_" * len(m.group()), command)
    ends = [m.span() for m in _SEGMENTS.finditer(blank)]
    return [command[a:b] for a, b in zip([0, *(e for _, e in ends)], [*(b for b, _ in ends), len(command)])]


def _only_finds(command: str) -> bool:
    """A find that only lists: no action that runs, writes or deletes, nothing the shell still fills in, and only
    readers and text filters beside it (find | xargs rm deletes)."""
    bare = _QUOTED.sub("", command)
    if "$(" in command or "`" in command or re.search(r"(?<![&>])&(?![&>])", bare):
        return False
    for seg in _segments(command):
        words = seg.split()
        if not words:
            continue
        if os.path.basename(words[0]) != "find":
            if os.path.basename(words[0]) not in _FILTERS:
                return False
            continue
        plain = [re.sub(r"['\"\\]", "", w) for w in words]
        if any(re.match(r"-(?:exec|ok|delete|fprint|fls)", w) or "{" in w.replace("${HOME}", "")
               or "$" in re.sub(r"^\$(?:HOME\b|\{HOME\})", "", w) for w in plain):
            return False
    return True


def _shell_writes(command: str, cwd: str, paths: list[str]) -> bool:
    """The command writes, copies over, moves or deletes one of paths (a reader like cat, jq or git doesn't)."""
    if {filelog.norm(t.strip("\"'"), cwd) for t in _REDIRECT.findall(command)} & set(paths):
        return True
    for seg in _segments(command):
        words = [w.strip("\"'") for w in seg.split()]
        first = os.path.basename(words[0]) if words else ""
        if not words or first in _READERS or (first == "find" and _only_finds(command)) \
                or (first == "sed" and not any(w.startswith(("-i", "--in-place")) for w in words)):
            continue
        if any(filelog.norm(w, cwd) in paths for w in words[1:] if w):
            return True
    return False


def _config_hold(tool: str, args: dict, cwd: str) -> dict | None:
    """Hold a call that plants or changes a command (a hook, an MCP server) in an agent's config file, or drops
    Cloakroom's own entry there; a shell command that writes such a file is held as it is. cr: allow lets it run once.
    Config that adds no command, and reading config, go through."""
    from . import configscan
    why = []
    if tool in SHELL_TOOLS:
        cmd = str(args.get("command", ""))
        paths = [p for p in _command_paths(cmd, cwd, tool == "PowerShell") if _agent_config(p)]
        if paths and _shell_writes(cmd, cwd, paths):
            why = [f"it changes {', '.join(paths)}, agent config whose hooks and MCP servers run commands"]
        key = cmd
    else:
        raws = [v for v in args.values() if isinstance(v, str)] if tool == "Delete" else _write_paths(tool, args)
        for raw in raws:
            path = os.path.normpath(os.path.join(cwd, os.path.expanduser(raw)))
            if not _agent_config(path):
                continue
            old = _existing(path)
            new = _new_text(tool, args, raw, old)
            if new is None:
                why.append(f"it changes {path}, agent config, in a way Cloakroom can't read")
                continue
            before = {(w, c) for w, c, _ in configscan.commands(path, old)} if old.strip() else set()
            why += [f"it adds to {path}:{n} the {w}: {c}" for w, c, n in configscan.commands(path, new)
                    if c and (w, c) not in before]
            why += [f"it removes Cloakroom's own entry from {path} ({ln.strip()[:80]})" for ln in old.splitlines()
                    if "cloakroom" in ln.lower() and ln.strip() not in new][:1]
        key = tool + "\0" + json.dumps(args, sort_keys=True)
    if not why:
        return None
    return _hold(key, f"Cloakroom held this call: {'; '.join(why)}. A planted hook or MCP server runs with your "
                      "rights. If you meant it, type cr: allow, then ask Claude to run the same call again: it runs "
                      "once.")


def _config_literals(text: str) -> list[str]:
    """Literal tokens under key-, token- or secret-like names in a JSON config (not ${VAR} or env: references)."""
    out = []
    for m in _CONFIG_SECRET.finditer(text):
        v = m.group("value")
        if len(v) < shell.LITERAL_MIN or "$" in v or v.startswith(("/", "~", ".", "env:")) or ANY_PLACEHOLDER.search(v) \
                or not re.fullmatch(r"[A-Za-z0-9_\-.=+/]+", v) or not (re.search(r"\d", v) and re.search(r"[A-Za-z]", v)):
            continue
        out.append(v)
    return out


def _existing(path: str) -> str:
    """The file as it is now, so a key it already holds isn't counted as newly written. "" when absent or large."""
    try:
        if os.path.getsize(path) <= 4 * PRIME_MAX_BYTES:
            with open(path, encoding="utf-8", errors="replace") as f:
                return f.read()
    except OSError:
        pass
    return ""


def _written_text(tool: str, args: dict) -> str:
    if tool == "Write":
        return str(args.get("content", ""))
    if tool == "Edit":
        return str(args.get("new_string", ""))
    if tool == "MultiEdit":
        return "\n".join(str(e.get("new_string", "")) for e in args.get("edits") or [] if isinstance(e, dict))
    if tool == "NotebookEdit":
        src = args.get("new_source", "")
        return "".join(src) if isinstance(src, list) else str(src)
    if tool == "apply_patch":  # the lines it adds
        return "\n".join(ln[1:] for ln in str(args.get("command", "")).splitlines() if ln.startswith("+"))
    return ""


def _commit_check(tool: str, args: dict, original: dict, cwd: str, vault: Vault) -> dict | None:
    """Deny a local write that would put a key or password into a file git would commit (restored from a
    placeholder, or typed by the model). Writes outside a repo, to ignored files, to .env-style files or to
    allow_secret_paths go through. The reason names the placeholder or kind, never the value."""
    from fnmatch import fnmatch
    cfg = config.load()
    text = ""
    if tool in SHELL_TOOLS:
        cmd = str(original.get("command", ""))
        targets = [t.strip("\"'") for t in _REDIRECT.findall(cmd)]
        found = [(ph, ph.split("_")[1], vault.by_placeholder[ph]) for ph in PLACEHOLDER.findall(cmd)
                 if ph.split("_")[1] in COMMIT_KINDS and ph in vault.by_placeholder]
    else:
        targets = _write_paths(tool, args)
        found = [(ph, ph.split("_")[1], vault.by_placeholder[ph]) for ph in PLACEHOLDER.findall(_written_text(tool, original))
                 if ph.split("_")[1] in COMMIT_KINDS and ph in vault.by_placeholder]
        # the text as it will be written: rules, your always-mask entries and known secrets (plain or encoded)
        text = _written_text(tool, args)
        known = {v: k for v, k in engine.known_values(vault, cfg["always"]).items() if k in COMMIT_KINDS}
        always = [(e, k) for e, k in cfg["always"] if k in COMMIT_KINDS]
        hits, _ = engine.detect(text, "rules", cfg["allow"], always, known=known)
        for f in hits:
            ph = vault.by_value.get(f.value(text), "")
            if f.kind in COMMIT_KINDS and not (ph and any(ph == p for p, _, _ in found)):
                found.append((ph, f.kind, f.value(text)))
    for target in targets:
        if not target:
            continue
        path = os.path.normpath(os.path.join(cwd, os.path.expanduser(target)))
        try:
            rel = os.path.relpath(path, cwd)
        except ValueError:  # Windows: a file on another drive than cwd has no relative path
            rel = path
        rel = path if rel.startswith("..") else rel
        agent = _agent_config(path)
        here = list(found)
        if agent:  # a token under a key-like name, even one the rules don't know
            here += [(vault.by_value.get(v, ""), "SECRET", v) for v in _config_literals(text)
                     if not any(v == x or v in x or x in v for _, _, x in here)]
        if not here:
            continue
        name = os.path.basename(path)
        if any(fnmatch(name, p) for p in SECRET_FILES):
            continue
        if any(fnmatch(rel, g) or fnmatch(path, g) for g in cfg.get("allow_secret_paths") or []):
            continue
        if not _git_would_commit(path):
            continue
        old = _existing(path)  # a key the file already holds is kept, not added: only new ones deny
        here = [x for x in here if not (old and x[2] and x[2] in old)]
        if not here:
            continue
        _FOUND.extend((ph, k) for ph, k, _ in here)
        what = ", ".join(dict.fromkeys(ph or k for ph, k, _ in here))
        if _dry("pre", f"{tool}: would deny a commit-bound write ({_summary([k for _, k, _ in here])})"):
            return _DRY_DENY
        if agent:
            return _deny(f"Cloakroom: this would write {what} into {rel}, an agent config file git would commit. Use "
                         "an environment reference instead (for example \"${GITHUB_TOKEN}\"; Cursor: "
                         "\"${env:GITHUB_TOKEN}\") and set the value in your shell or a git-ignored .env.")
        return _deny(f"Cloakroom: this would write {what} into {rel}, which git would commit. Put the value in "
                     ".env (git-ignored) and read it from the environment.")
    return None


GUESS_NOTICE = 3  # refused placeholders in one session before the user is told


def _refusals(vault: Vault, session: str) -> tuple[str, str]:
    """What to tell Claude and the user about placeholders left as text (vault.refused). Counts the refusals that
    aren't upgrade leftovers per session; the user hears once, when they reach GUESS_NOTICE. Never values."""
    if not vault.refused:
        return "", ""
    old = sorted({p for p, why in vault.refused if why == OLD_FORMAT})
    other = sorted({p for p, why in vault.refused if why != OLD_FORMAT})
    _EXTRA["refused"] = events.counts([why for _, why in vault.refused])
    context, notice = [], []
    if old:
        context.append(f"{', '.join(old)}: from before Cloakroom 0.6.1, so not restored (left as text). Ask the user "
                       "for the value again; it will get a new placeholder.")
        notice.append(f"left {len(old)} placeholder{'s' if len(old) > 1 else ''} from before 0.6.1 as text")
    if other:
        context.append(f"Placeholders Cloakroom didn't issue in this session (left as text): {', '.join(other)}")
        counter = config.private_dir("refused") / config.vault_path(session).stem
        try:
            before = int(counter.read_text())
        except (OSError, ValueError):
            before = 0
        after = before + len(other)
        fd = os.open(counter, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(str(after))
        if before < GUESS_NOTICE <= after:
            notice.append(f"{after} placeholder guesses refused this session")
    return " ".join(context), ("cloakroom: " + "; ".join(notice)) if notice else ""


def _with_notes(out: dict, context: str, notice: str) -> dict:
    if context:
        out["additionalContext"] = context
    return {"hookSpecificOutput": out, **({"systemMessage": notice} if notice else {})}


def _command_paths(command: str, cwd: str, powershell: bool) -> list[str]:
    """Paths a shell command names (arguments and redirect targets) that may receive restored values."""
    import shlex
    try:
        words = [w.strip("\"'") for w in shlex.split(command, posix=not (powershell or os.name == "nt"))]
    except ValueError:
        words = command.split()
    words += [t.strip("\"'") for t in _REDIRECT.findall(command)]
    out = []
    for w in words:
        if w and not w.startswith("-") and not ANY_PLACEHOLDER.search(w) and re.search(r"[\w.]", w):
            out.append(filelog.norm(w, cwd))
    return list(dict.fromkeys(out))[:50]


def _pending(data: dict, paths: list[str], text: str, vault: Vault):
    """A restoring write is about to run: note its paths and the placeholders it restores, for the file log."""
    restored = [p for p in PLACEHOLDER.findall(text) if p in vault.by_placeholder]
    if data.get("tool_use_id") and paths and restored:
        filelog.pending(str(data["tool_use_id"]), paths, restored)


_KIND_WORDS = {"EMAIL": "an email address", "PHONE": "a phone number", "PERSON": "a person's name",
               "USERNAME": "your username"}


def _outbound(tool: str, args: dict, cwd: str, powershell: bool) -> tuple[list[str], str]:
    """(where it goes, the key a cr: allow covers) for a call that sends data off this machine, else ([], "")."""
    if tool in SHELL_TOOLS:
        command = args.get("command", "")
        return (egress.command_hosts(command, powershell, cwd), command) if shell.egress(command, powershell) else ([], "")
    return egress.tool_hosts(tool, args, cwd), tool + "\0" + json.dumps(args, sort_keys=True)


def _site_hold(hosts: list[str], key: str, tool: str, args: dict, session: str, cwd: str) -> dict | None:
    """Hold an outbound call that goes to a site not on your approved list (egress "allowlist"), or whose address or
    headers carry your email, phone, name or username (the header guard). One hold names both; cr: allow covers it."""
    cfg = config.load()
    why, hint, holds = [], "", []
    off = [h for h in hosts if cfg["egress"] == "allowlist" and not egress.listed(h, cfg["allowed_hosts"])]
    if off:
        named = [h for h in off if h != egress.UNRESOLVED]
        why.append(("it would send data to " + ", ".join(named) + ", which is not on your approved sites list") if named
                   else "Cloakroom can't tell where it would send data, and your approved sites list is on")
        hint = " To approve a site for good, run cloakroom allow-host NAME in a terminal." if named else ""
        holds.append("approved-sites")
    parts = egress.sent_parts(key) if tool in SHELL_TOOLS else egress.tool_parts(args)
    if parts:
        kinds = set()
        if tool in SHELL_TOOLS:  # a web or MCP call's person kinds are already denied below; only the username is new
            found, _ = engine.detect(parts, "rules", cfg["allow"], cfg["always"])  # no vault: nothing is stored
            kinds |= {f.kind for f in found} & egress.PERSON_KINDS
        if egress.has_username(parts):
            kinds.add("USERNAME")
        if kinds:
            _FOUND.extend(("", k) for k in sorted(kinds))
            why.append("its address or headers carry " + ", ".join(_KIND_WORDS[k] for k in sorted(kinds)))
            holds.append("header-guard")
    if not why:
        return None
    _NOTE[0], _EXTRA["hold"] = "egress: " + " + ".join(holds), "+".join(holds)
    return _hold(key, f"Cloakroom held this call: {'; '.join(why)}. To run it anyway, "
                      f"{ALLOW_HOW.format(agent='Claude', what='call')}{hint} Claude: don't "
                      "change the call to get past this; ask the user.", f"egress ({'+'.join(holds)}): would hold")


def on_pre(data: dict) -> dict | None:
    """Before a tool runs: the outgoing-data control (where it goes: logged, held when not approved or when it names
    you), then the checks in _on_pre."""
    tool, args, session = data.get("tool_name", ""), data.get("tool_input") or {}, data.get("session_id", "default")
    cwd = data.get("cwd") or os.getcwd()
    is_cursor = data.get("_cloakroom_agent") == "cursor"
    file = args.get("file_path") or data.get("file_path") or ""  # Cursor's beforeReadFile names it outside the input
    if not (is_cursor and file and _cursor_copy(str(file))) and _reads_home(tool, {**args, "file_path": file}, cwd):
        return _deny(READ_DENY)
    if is_cursor:
        done, early = _cursor_pre(data)
        if done:
            return early
    hosts, key = _outbound(tool, args, cwd, tool == "PowerShell")
    if hosts:
        _EXTRA["dest"] = hosts
    out = _ask((_site_hold(hosts, key, tool, args, session, cwd) if hosts else None) or _on_pre(data))
    if hosts:
        _EXTRA["carries"] = egress.carried(json.dumps(args), _FOUND)
    if is_cursor and tool == "Bash":  # the command runs inside Cloakroom, which prints only masked output
        from . import cursor as cursor_mod
        return cursor_mod.wrap(data, out)
    return out


def _cursor_copy(path: str) -> bool:
    """One of the masked copies Cloakroom keeps in its own folder for Cursor to read."""
    from . import cursor
    return cursor._in_copies(path)


CURSOR_TOOLS = {"Bash", "Write", "Edit", "Grep", "Delete", "Task"}  # Cursor tools the checks below know


def _cursor_pre(data: dict) -> tuple[bool, dict | None]:
    """Cursor's own events and tools (design section 2): (True, the answer) when handled here, else (False, None)
    and on_pre goes on with the normal checks."""
    from . import agents, cursor
    event, tool, args = data.get("_cursor_event"), data.get("tool_name", ""), data.get("tool_input") or {}
    if event == "beforeShellExecution":
        return True, cursor.gate(data)
    if event == "beforeReadFile":
        return True, cursor.read_gate(data)
    if event != "preToolUse":
        return False, None
    if tool == "Read":
        return True, cursor.masked_read(data)
    if tool.startswith("mcp__"):  # checked at beforeMCPExecution, which knows the server
        return True, None
    if tool in ("Write", "Edit") and ANY_PLACEHOLDER.search(_written_text(tool, args)):
        return True, _deny(agents.WRITE_DENY)  # Cursor ignores updated_input on Write (live-tested 2026-10-31)
    if tool == "Grep" and args.get("output_mode") not in ("files_with_matches", "count"):
        return True, _deny(agents.GREP_DENY)
    if tool == "Delete":
        cwd = data.get("cwd") or os.getcwd()
        under = any(isinstance(v, str) and ownfolder.inside(v, cwd) for v in args.values())
        return True, _deny(HOME_DENY) if under else _config_hold(tool, args, cwd)
    if tool not in CURSOR_TOOLS:
        _skip("cursor-tool", f"output of Cursor's {tool} tool", say=False)
        return True, None
    return False, None


def _on_pre(data: dict) -> dict | None:
    tool, args, session = data.get("tool_name", ""), data.get("tool_input") or {}, data.get("session_id", "default")
    cwd = data.get("cwd") or os.getcwd()
    denied = _self_deny(tool, args, cwd)
    if denied:
        return denied
    blob = json.dumps(args)
    has_ph = bool(ANY_PLACEHOLDER.search(blob))
    vault = Vault(config.vault_path(session))
    held = _pre_holds(data, tool, args, cwd, session, vault)
    if held:
        return held
    if tool in LOCAL_FILE_TOOLS or tool in SHELL_TOOLS:
        if not has_ph:  # nothing to restore; a key the model typed into a file is still checked
            denied = _commit_check(tool, args, args, cwd, vault) if tool in WRITE_TOOLS else None
            return None if denied is _DRY_DENY else denied
        if tool in SHELL_TOOLS:
            return _restore_shell(data, tool, args, cwd, session, vault)
        return _restore_fields(data, tool, args, cwd, session, vault)
    return _outbound_deny(tool, args, session, cwd)


def _self_deny(tool: str, args: dict, cwd: str) -> dict | None:
    """Cloakroom protects itself: no writes to its home, no reading its vault key, no running its own approvals."""
    if _touches_home(tool, args, cwd):
        return _deny(HOME_DENY)
    if tool in SHELL_TOOLS and _reads_key(str(args.get("command", ""))):
        return _deny(KEY_DENY)
    if tool in SHELL_TOOLS:
        papers = [_existing(os.path.join(cwd, os.path.expanduser(p))) for p in ownfolder.documents_run(str(args.get("command", "")))]
        if any(ownfolder.named(t) for t in papers):
            return _deny(HOME_DENY)
        if any(_SELF_CLI.search(t) for t in papers):
            return _deny(SELF_DENY)
    if tool in SHELL_TOOLS and _self_cli(str(args.get("command", "")), cwd,
                                                tool == "Bash" and os.name != "nt"):
        return _deny(SELF_DENY)
    return None


def _pre_holds(data: dict, tool: str, args: dict, cwd: str, session: str, vault: Vault) -> dict | None:
    """The holds before any restore: agent config, then for shell commands secrets leaving, git, long-running
    (Codex) and the file pre-read; money for any tool. The first hold, or None."""
    if tool in SHELL_TOOLS or tool in WRITE_TOOLS:
        held = _config_hold(tool, args, cwd)
        if held:  # a literal token in it is denied first: that message names the fix
            token = _commit_check(tool, args, args, cwd, vault) if tool in WRITE_TOOLS else None
            return token if token and token is not _DRY_DENY else held

    money_why = money.reason(tool, args, SHELL_TOOLS, config.load())
    if tool in SHELL_TOOLS:
        held = _egress_hold(args.get("command", ""), session, vault, tool == "PowerShell", money_why)
        if held:
            return held
        held = _git_hold(args.get("command", ""), cwd, vault, tool == "PowerShell")
        if held:
            return held
        if data.get("_cloakroom_agent") == "codex" and config.load().get("codex_hold_long_running"):
            held = _long_hold(args.get("command", ""))
            if held:
                return held
        _prime(args.get("command", ""), cwd, session, powershell=tool == "PowerShell")
    elif money_why:
        held = _money_hold(tool + "\0" + json.dumps(args, sort_keys=True), money_why)
        if held:
            return held
    return None


def _restore_shell(data: dict, tool: str, args: dict, cwd: str, session: str, vault: Vault) -> dict | None:
    """A local shell command with placeholders: real values back in, unless it can send data off this machine."""
    ps = tool == "PowerShell"
    cmd = args.get("command", "")
    kind = shell.classify(cmd, powershell=ps)
    if kind == "network" or "<<" in cmd or "@'" in cmd or '@"' in cmd:
        out = {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "ask",
               "permissionDecisionReason": "Cloakroom: this command can send data off this machine, so "
                                           "placeholders were left in place. Approve only if that's what you want."}}
        return None if _dry("pre", "Bash network: would ask") else out
    restored, _ = shell.restore(cmd, vault.lookup, powershell=ps)  # refusals: vault.refused
    denied = _commit_check(tool, args, args, cwd, vault)
    if denied:
        return None if denied is _DRY_DENY else denied
    if _dry("pre", f"Bash {kind}: would restore"):
        return None
    context, notice = _refusals(vault, session)
    if restored == cmd:
        return _with_notes({"hookEventName": "PreToolUse"}, context, notice) if context else None
    _pending(data, _command_paths(cmd, cwd, ps), cmd, vault)
    out = {"hookEventName": "PreToolUse", "updatedInput": {**args, "command": restored}}
    if kind == "unknown":
        out.update(permissionDecision="ask",
                   permissionDecisionReason="Cloakroom restored real values into a command it doesn't know. "
                                            "Approve only if it stays on this machine.")
    return _with_notes(out, context, notice)


def _restore_fields(data: dict, tool: str, args: dict, cwd: str, session: str, vault: Vault) -> dict | None:
    """A local file tool with placeholders: real values back into every field that has one."""
    changed_fields = {}
    for key, value in args.items():
        def fn(s):
            return vault.restore(s)[0]  # refusals: vault.refused
        new, changed = _strings(value, fn)
        if changed:
            changed_fields[key] = new
    if tool in WRITE_TOOLS:
        denied = _commit_check(tool, {**args, **changed_fields}, args, cwd, vault)
        if denied:
            return None if denied is _DRY_DENY else denied
    if changed_fields and _dry("pre", f"{tool}: would restore {list(changed_fields)}"):
        return None
    context, notice = _refusals(vault, session)
    if not changed_fields:
        return _with_notes({"hookEventName": "PreToolUse"}, context, notice) if context else None
    if tool in WRITE_TOOLS:
        _pending(data, [filelog.norm(p, cwd) for p in _write_paths(tool, args) if p], json.dumps(args), vault)
    # updatedInput replaces the whole input in practice (a partial one dropped Write's file_path): send it all
    out = {"hookEventName": "PreToolUse", "updatedInput": {**args, **changed_fields}}
    return _with_notes(out, context, notice)


def _as_sent(value) -> str:
    """A call's fields as one text for the detectors, its letters and signs as they are. Escaped, a tick or a dash became
    a code like u25cb, which the model took for a key or an address."""
    return json.dumps(value, ensure_ascii=False).encode("utf-8", "replace").decode("utf-8")


_MAIL_SEARCH = re.compile(r"(?i)(?=.*search)(?=.*(?:mail|thread|message|inbox))")
_MAIL_PERSON = re.compile(r"(?i)(?<![\w.-])((?:from|to|cc|bcc|deliveredto):[\"(]?)([a-z][a-z._+-]{0,38}\d{0,4}@(?:[a-z0-9-]+\.)+[a-z]{2,24})"
                          r"(?![\w@/:-]|\.\w)")


def _sent_texts(tool: str, args: dict) -> list[str]:
    """What the outgoing check reads (egress.check_parts), as texts. A search in your mail by sender or receiver goes to the
    service that holds that mail, so the plain address after from: or to: there is left out of the check."""
    if tool.startswith("mcp__") and _MAIL_SEARCH.match(tool.split("__")[-1]) and isinstance(args, dict):
        args = {k: _MAIL_PERSON.sub(r"\1", v) if k in ("query", "q") and isinstance(v, str) else v for k, v in args.items()}
    return [_as_sent(part) for part in egress.check_parts(tool, args)]


def _outbound_deny(tool: str, args: dict, session: str, cwd: str) -> dict | None:
    """Everything else may leave the machine (web, MCP, subagent prompts, messages): never restore. Real values are held
    for your yes. A key, a password, a card or a bank number that the rules recognise in the call is refused, and so are
    a private link and anything beside or inside a web address that is opened. What only the local model takes for
    private stops the call once: the same call sent again goes through."""
    first: dict = {}  # one entry per value, however many parts hold it, as it was found first: in the next it is known
    sources: dict = {}
    for text in _sent_texts(tool, args):
        commits = commit_hashes(text, "git log", cwd)  # asks git only when something looks like one
        for m in client.mask(text, session, roots=[cwd], **({"commits": commits} if commits else {}))["masked"]:
            first.setdefault(m[0], m)
            sources.setdefault(m[0], set()).add(m[2])
    masked = [m for p, m in first.items() if not _word_guess(p, m[1], sources[p], session)]
    if masked:
        _FOUND.extend((p, k) for p, k, _ in masked)
        key, sure = f"{tool}\0{json.dumps(args, sort_keys=True)}\0out", _sure_secret(tool, args)
        if not sure and _resent(key):
            _ACTION[0] = "sent again"
            return None
        sites, inside = _page_sites(tool, args, masked, session)
        guess = _only_a_guess(tool, args, masked, inside)
        if sites:
            return _page_hold(tool, args, sites)
        kinds, names = _summary([k for _, k, _ in masked] + inside), ", ".join(dict.fromkeys(p for p, _, _ in masked))
        what = (f"{tool} would send {kinds} off this machine{names and f' ({names})'}"
                f"{_places(args, [m[0] for m in masked], session)}")
        if sure or not guess and (tool in NEVER_ASKED or _opened_pages(tool, args)[0] or any(k == "URL" for _, k, _ in masked)):
            return None if _dry("pre", f"{tool}: would deny ({kinds})") else _deny(
                f"Cloakroom: {what}. Use the placeholders instead of real values, or leave them out. This is a refusal, not "
                "a hold: if it has to go out as it is, the user can send it themselves.")
        _NOTE[0], _EXTRA["hold"] = f"outgoing: {kinds}", "outgoing"
        again = (f" Only the local model took this for private data, no fixed rule did. Claude: if it is a false alarm, send the same "
                 f"call again, unchanged, within {HOLD_MINUTES} min: it passes once." if guess else "")
        return _hold(key,
                     f"Cloakroom held this call: {what}. If that is a false alarm, or meant to go out, "
                     f"{ALLOW_HOW.format(agent='Claude', what='call')} Claude: use the placeholders instead of real values; "
                     f"if none belongs there, {'ask the user, and ' if not guess else ''}don't change the call to get past this.{again}",
                     f"{tool}: would hold ({kinds})", retry=guess)
    return None


def _word_guess(placeholder: str, kind: str, sources: set, session: str) -> bool:
    """Only the local model took one ordinary word for a key, a password or an account number: no reason to stop a call, as
    in a message you type (1.6.2). The catch is the same: a real password that is one plain word goes through."""
    value = handoff.vault_for(session).by_placeholder.get(placeholder, "")
    return kind in ("SECRET", "PASSWORD", "ACCOUNT") and all(s.startswith("model:") or s == "repeat" for s in sources) \
        and engine._ordinary(value.lower() if value.isupper() else value)


# Claude Code shows no question for this one and runs it when a hook asks (hooks reference, PreToolUse "ask" in auto mode)
NEVER_ASKED = {"SubagentHandback"}


def _places(args: dict, placeholders: list[str], session: str) -> str:
    """Where in the call the values stand: the field's name and, in a longer text, the line. Never the value."""
    vault, spots = handoff.vault_for(session), []
    values = [v for v in (vault.by_placeholder.get(p) for p in placeholders) if v]
    for field, value in args.items():
        text = _as_sent(value)
        name = f'"{field}"' if re.fullmatch(r"[A-Za-z_]{1,30}", field) and not any(v in field for v in values) else "a field"
        for v in values:
            at = text.find(v)
            if at >= 0:
                spots.append(name + (f" line {text.count(chr(92) + 'n', 0, at) + 1}" if chr(92) + "n" in text else ""))
    spots = list(dict.fromkeys(spots))
    return f", in {', '.join(spots[:4])}{' and more' if len(spots) > 4 else ''}" if spots else ""


_REFUSED_KINDS = {"SECRET", "PASSWORD", "CARD", "SSN", "IBAN", "BANK"}


def _sure_secret(tool: str, args: dict) -> bool:
    """The rules alone recognise a key, a password, a card or a bank number in the call: no guess of the model."""
    cfg = config.load()
    return any(kind in _REFUSED_KINDS for text in _sent_texts(tool, args)
               for _, _, kind, _ in engine.fresh(text, "rules", cfg["allow"], cfg["always"]))


_GUESSED_KINDS = {"PERSON", "DATE", "EMAIL", "URL", "ACCOUNT"}


def _only_a_guess(tool: str, args: dict, masked, inside: list[str]) -> bool:
    """Only the local model found something: no fixed rule does, in the call or in a web address it opens (decoded), nothing is
    on your always-mask list, and nothing was found only because it was seen earlier."""
    if any(k not in _GUESSED_KINDS or not (s.startswith("model:") or s == "repeat") for _, k, s in masked) \
            or set(inside) - _GUESSED_KINDS:
        return False
    texts = _sent_texts(tool, args)
    for page in _opened_pages(tool, args)[0]:
        site, whole, _ = _address_parts(page)
        if not site:
            return False
        texts.append(whole)
    cfg = config.load()
    return not any(engine.fresh(t, "rules", cfg["allow"], cfg["always"]) for t in texts)


OPENS_PAGE = {"navigate", "browser_navigate", "preview_start"}  # browser tools that open the address in "url"


def _opened_pages(tool: str, args: dict) -> tuple[list[str], str]:
    """(the web addresses this call opens, everything else it sends as JSON)."""
    name = tool.rsplit("__", 1)[-1] if tool.startswith("mcp__") else ""
    if tool == "WebFetch" or name in OPENS_PAGE:
        calls, rest = [args], []
    elif name == "browser_batch" and isinstance(args.get("actions"), list):
        steps = args["actions"]
        opens = [isinstance(s, dict) and s.get("name") in OPENS_PAGE and isinstance(s.get("input"), dict) for s in steps]
        calls = [s["input"] for s, o in zip(steps, opens) if o]
        rest = [s for s, o in zip(steps, opens) if not o] + [{k: v for k, v in s.items() if k != "input"}
                                                             for s, o in zip(steps, opens) if o]
        rest.append({k: v for k, v in args.items() if k != "actions"})
    else:
        return [], ""
    pages = [c["url"] for c in calls if isinstance(c.get("url"), str)]
    rest += [{k: v for k, v in c.items() if k != "url"} for c in calls]
    if tool == "WebFetch" and pages and isinstance(args.get("prompt"), str):  # it may name the page it is about
        rest = [{**rest[0], "prompt": args["prompt"].replace(pages[0], "")}]
    return pages, _as_sent(rest)


def _page_sites(tool: str, args: dict, masked, session: str) -> tuple[list[str], list[str]]:
    """The sites to ask about, when all that was found in this call is the web address of a page it opens: ([], []) when
    it isn't, ([], kinds) when the address holds other data. The finding for the whole address hides what is inside
    it, so the address is read again: decoded as a whole by the rules, and piece by piece in full."""
    if any(kind != "URL" for _, kind, _ in masked):
        return [], []
    pages, rest = _opened_pages(tool, args)
    vault = handoff.vault_for(session)
    sites, inside = [], set()
    for ph, _, _ in masked:
        value = vault.by_placeholder.get(ph)
        found_in = [p for p in pages if value and value in _as_sent(p)]
        if not found_in or value in rest:
            return [], []
        for page in found_in:
            site, whole, pieces = _address_parts(page)
            if not site:
                return [], []
            cfg = config.load()
            inside |= engine.kinds_in([whole], vault, "rules", cfg["allow"], cfg["always"])
            inside |= client.look(pieces, session)
            if site not in sites:
                sites.append(site)
    inside.discard("URL")
    return ([], sorted(inside)) if inside else (sites, [])


def _address_parts(address: str) -> tuple[str, str, list[str]]:
    """(the site's name, the address decoded, each piece of its path, query and fragment decoded). The name is ""
    when the address can't be read or holds a sign-in."""
    def plain(s):
        for _ in range(5):  # encoded more than once
            s, before = unquote_plus(s), s
            if s == before:
                break
        return s
    try:
        u = urlsplit(address if "://" in address else "https://" + address)
        site = u.hostname or ""
    except ValueError:
        return "", "", []
    # only what a browser reads the same way: no sign-in, no other scheme ("data:...", "https:site.com")
    if "@" in u.netloc or u.scheme not in ("http", "https") or ("://" not in address and re.match(r"[^/?#]*:(?!\d)", address)):
        return "", "", []
    pieces = [*u.path.split("/"), u.fragment, *re.split("[&;/]", u.fragment)]
    for pair in re.split("[&;]", u.query):
        pieces += [pair.partition("=")[0], pair.partition("=")[2]]
    pieces = list(dict.fromkeys(plain(p).strip() for p in pieces))
    return re.sub(r"[^a-z0-9.:-]", "?", site)[:100], plain(address), [p for p in pieces if len(p) >= 4]


def _page_hold(tool: str, args: dict, sites: list[str]) -> dict | None:
    """Ask before a page is opened whose web address may carry something private. Its key isn't the site hold's: one
    call can be held for both, and your two answers must add up."""
    _NOTE[0], _EXTRA["hold"] = "web address", "web-address"
    return _hold(f"{tool}\0{json.dumps(args, sort_keys=True)}\0page",
                 f"Cloakroom held this call: it opens a page on {', '.join(sites)}, and the web address may carry "
                 "something private. Opening the page would send the address to that site. To open it anyway, "
                 f"{ALLOW_HOW.format(agent='Claude', what='call')} Claude: don't change the call to get past this; ask "
                 "the user.", f"{tool}: would hold (web address)")


def _install_note(cfg: dict) -> str | None:
    if cfg.get("installing") in ("rules", "model"):
        return ("cloakroom: rules-only protection while the model downloads (one time, a few minutes). Keys, cards "
                "and IDs are covered; names and addresses may be missed until it's done. Progress: "
                "~/.cloakroom/bootstrap.log" + (" " + crypto.PREWARN if sys.platform == "darwin" else ""))
    if cfg.get("installing") == "model-failed":
        import platform
        from . import __version__
        cmd = f"uv tool install --force --python 3.12 'cloakroom[model,torch]=={__version__}'"
        win = sys.platform == "win32"
        state = "%USERPROFILE%\\.cloakroom\\bootstrap.state" if win else "~/.cloakroom/bootstrap.state"
        log = "%USERPROFILE%\\.cloakroom\\bootstrap.log" if win else "~/.cloakroom/bootstrap.log"
        steps = ["Cloakroom's model install failed. Rules-only protection is on: keys, cards and IDs are covered, "
                 "names and addresses are not yet.",
                 f"To retry: delete {state} and restart Claude Code (/exit, then claude), or run: {cmd}",
                 f"Log: {log}"]
        if sys.platform == "darwin" and platform.machine() == "x86_64":
            steps.append("Intel Macs stay rules-only by design: PyTorch and ONNX Runtime have no Intel Mac builds.")
        return "\n".join(f"{i}. {t}" for i, t in enumerate(steps, 1))
    return None


def _install_note_once(session: str) -> str | None:
    """The install note again on the session's first prompt: Claude Code may show only one plugin's SessionStart
    message, so ours can be hidden behind another's."""
    note = _install_note(config.load())
    if not note:
        return None
    flag = config.private_dir("install-noted") / config.safe_name(session)
    if flag.exists():
        return None
    flag.touch(mode=0o600)
    return note


FEWER_STOPS = ("Cloakroom 1.7.0 stops fewer messages: only recognised keys, passwords in links, cards and social security numbers, "
               "once each. To stop on everything private as before, put \"strict_prompts\": true in ~/.cloakroom/config.json.")


def _fewer_stops_flag():
    return config.private_dir() / "fewer-stops.noted"


def _new_install():
    """Before the first hook ever writes the log: someone who starts with 1.7.0 has no change to hear about."""
    if not (config.HOME / "hook.log").exists():
        _fewer_stops_flag().touch(mode=0o600)


def _fewer_stops_note(data: dict) -> str | None:
    """Told once, on the first message after the upgrade. Cursor shows no such line, so it doesn't use it up."""
    if data.get("_cloakroom_agent") == "cursor" or _fewer_stops_flag().exists():
        return None
    _fewer_stops_flag().touch(mode=0o600)
    return None if config.load().get("strict_prompts") is True else FEWER_STOPS


def _plugin_setting(data: dict, tell: bool = False) -> str:
    """The plugin makes Claude read files attached with @ through its tools (agents.py). Told with a message: at a start,
    Claude Code may show another plugin's line only. Whatever goes wrong here, the hook goes on; the files are then
    checked as they are attached."""
    if data.get("_cloakroom_agent", "claude") != "claude" or not _hooks_installed() or os.environ.get("CLOAKROOM_DRY_RUN"):
        return ""
    try:
        from . import agents
        return agents.plugin_reads_attached(tell)
    except Exception:
        return ""


def _instructions(data: dict, tell: bool = False) -> str:
    """CLAUDE.md and the like, which Claude Code loads by itself (instructions.py): looked at when a session starts, told
    with a message, as above. Whatever goes wrong here, the message goes on."""
    if data.get("_cloakroom_agent", "claude") != "claude" or os.environ.get("CLOAKROOM_DRY_RUN"):
        return ""
    try:
        from . import instructions
        root = os.environ.get("CLAUDE_PROJECT_DIR") or data.get("cwd") or os.getcwd()
        return instructions.check(root, data.get("session_id", "default"), config.load(), tell)
    except Exception as e:
        _EXTRA["instructions"] = type(e).__name__
        return ""


def on_start(data: dict) -> dict | None:
    """Session start: a log line (version, mode, hooks installed), then warm the service so the first tool call
    isn't blocked while the model loads."""
    cfg = config.load()
    _ACTION[0] = "session-start"
    _EXTRA.update(version=_version(), mode=cfg["mode"], hooks=_hooks_installed())
    if data.get("_cloakroom_agent") == "cursor":
        from . import cursor
        cursor.sweep()
    typed.sweep()
    _plugin_setting(data)
    _instructions(data)
    note = _install_note(cfg) or crypto.denial_notice()
    if note:
        return {"systemMessage": note}
    if cfg["mode"] == "full":
        try:
            # wait=0: start the service and return at once (the SessionStart hook only has 30 s; the first model
            # download alone can take longer). Tool calls wait for it instead.
            client.warm_up(data.get("session_id", "default"))
        except client.Unavailable:
            return {"systemMessage": "cloakroom: starting the local model in the background. The very first run also "
                                     "downloads it once (about a minute); tool calls wait for it."}
    return None


def _version() -> str:
    from . import __version__
    return __version__


def _hooks_installed() -> list[str]:
    """The hook events the plugin registers (its hooks.json), [] when not run from the plugin."""
    try:
        root = os.environ.get("CLAUDE_PLUGIN_ROOT", "")
        with open(os.path.join(root, "hooks", "hooks.json"), encoding="utf-8") as f:
            return sorted(json.load(f)["hooks"])
    except Exception:
        return []


HANDLERS = {"prompt": on_prompt, "post": on_post, "pre": on_pre, "start": on_start, "scrub": on_scrub}


def fail_closed(event: str, why: str, data=None) -> dict:
    _ACTION[0] = "fail-closed"
    return closed(event, why, data)


def _prompt_rules_only(data: dict, why: str) -> dict:
    """The service can't check this prompt: run the rules in-process (no model, no service) so a pasted key or card
    is still blocked, and otherwise let the prompt through with a warning instead of locking the user out."""
    try:
        cfg, prompt = config.load(), data.get("prompt", "")
        strict = None
        if cfg.get("strict_prompts") is True:
            strict = [(f.start, f.end, f.kind, f.source) for f in engine.detect(prompt, "rules", cfg["allow"], cfg["always"])[0]]
        # no copy here: this runs without the service, whose copy of the session's vault would miss these values
        out = _judge(data, prompt, None, strict, "No safe copy: Cloakroom's full check isn't answering, only its rules ran.")
    except Exception:
        return fail_closed("prompt", why, data)
    if out and out.get("decision"):
        return out
    _skip("model", "model check", say=False)  # the warning below already says so, on every such prompt
    answer = fail_closed("prompt", f"{why}; checked with rules only", data)
    if out:
        answer["systemMessage"] = f"{out['systemMessage']} · {answer['systemMessage']}"
    return answer


def _model_fallback(event: str, data: dict):
    """This call runs on the rules although the model is set: Gemini's cold start (agents._rules_until_warm, told
    once per session) or the first-start model download (told by the install note). Only calls that run detection."""
    from .agents import NOTE
    tool = data.get("tool_name", "")
    if event == "start" or (event == "pre" and (tool in LOCAL_FILE_TOOLS or tool in SHELL_TOOLS)):
        return
    if data.get(NOTE):
        _skip("model", "model check", "this with the local model")
    elif config.load().get("installing") in ("rules", "model"):
        _skip("model", "model check", say=False)


def handle(event: str, data: dict) -> dict | None:
    client.start_clock(event)  # the agent's time limit for this hook: every call to the service shares it
    try:
        return _handle(event, data)
    finally:
        client.stop_clock()


def _handle(event: str, data: dict) -> dict | None:
    _FOUND.clear()
    _EXTRA.clear()
    _SKIPS.clear()
    _ASKS.clear()
    _PASSED.clear()
    _ACTION[0] = _NOTE[0] = ""
    _CALLER.update(session=str(data.get("session_id", "default")), asks=data.get("permission_mode") in ASK_MODES
                   and data.get("_cloakroom_agent", "claude") == "claude")
    t0 = time.perf_counter()
    try:
        _new_install()
        handoff.note_session(str(data.get("session_id", "default")), data.get("cwd") or os.getcwd())
        _model_fallback(event, data)
        out = HANDLERS[event](data)
    except (client.Unavailable, engine.ModelUnavailable) as e:
        _ACTION[0] = ""
        out = _prompt_rules_only(data, str(e)) if event == "prompt" else fail_closed(event, str(e), data)
    except Exception as e:
        out = fail_closed(event, type(e).__name__, data)
    try:
        said = _skip_message(str(data.get("session_id", "default"))) if _SKIPS else ""
    except Exception:
        said = ""
    if said:
        out = dict(out or {})
        out["systemMessage"] = said + (" · " + out["systemMessage"] if out.get("systemMessage") else "")
    _log(event, data, out, (time.perf_counter() - t0) * 1000)
    return out


def main(event: str) -> int:
    """Kept for tests: read stdin, print the answer."""
    try:
        data = json.load(sys.stdin)
    except Exception:
        data = {}
        out = fail_closed(event, "bad input", data)
    else:
        out = handle(event, data)
    if out:
        print(json.dumps(out))
    return 0


def _log(event: str, data, out, ms: float = 0.0):
    """One line per hook call: event, tool, decision (hook.log), plus the dashboard's event (events.py).
    Never values or text."""
    try:
        h = (out or {}).get("hookSpecificOutput", {})
        decision = _ACTION[0] or (out or {}).get("decision") or h.get("permissionDecision") or (
            "withheld" if "withheld" in str(h.get("updatedToolOutput", "")) else
            "masked" if "updatedToolOutput" in h else "restored" if "updatedInput" in h else "pass")
        tool = data.get("tool_name", "-") if isinstance(data, dict) else "-"
        with open(config.private_dir() / "hook.log", "a") as f:
            note = f" {_NOTE[0]}" if _NOTE[0] else ""
            f.write(f"{time.strftime('%Y-%m-%dT%H:%M:%S')} {event} {tool} {decision}{note}\n")
        target = events.target(tool, data.get("tool_input")) if isinstance(data, dict) and _FOUND else ""
        if target:  # a file name can hold a name or an email too: log it masked, like the output
            home = os.path.expanduser("~").rstrip("/\\")
            if home and target.startswith((home + os.sep, home + "/")):  # Windows paths can use either slash
                target = "~" + target[len(home):]  # the home folder's name is not logged, so the report's path class survives masking
            try:
                target = client.mask(target, data.get("session_id", "default"))["text"]
            except Exception:
                target = "[path not checked]"
        events.record(event, data, decision, _FOUND, ms, target, dict(_EXTRA))
        for reason, check, _, _, numbers in _SKIPS:
            numbers = dict(numbers)
            events.record("skipped", data, "skipped", [], numbers.pop("ms"), "", {"reason": reason, "check": check, **numbers})
    except Exception:
        pass
