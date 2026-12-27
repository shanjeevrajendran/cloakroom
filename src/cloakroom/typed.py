"""What happens to a message you type (hook.py's prompt event; a prompt can only be stopped or let through, not masked).

It stops once for what a fixed rule recognises in it: a live key or token, a private key, a password in a link, a card
or social security number, and what you put on your own list. The same value sent again within RESEND_SECONDS goes
through. Less certain or less costly finds (LABELLED, WARNED) go through with one line. Everything else, and everything
only the model found, goes through without a word. Nothing remembered from earlier counts: only what this text holds.

Text the Claude app put in front of your words (APP_NOTE) never stops a message, and nothing in it approves a value.
"""
from __future__ import annotations

import contextlib
import hashlib
import hmac
import json
import re
import secrets
import time
from dataclasses import dataclass, replace

from . import config, crypto, engine, handoff, rules, safe, store

RESEND_SECONDS = 600
SAME_SUBMISSION = 1.0  # two hooks on one message (a plugin and an older install) answer within this; nobody resends so fast
KEEP_STATE = 24 * 3600  # Codex and Gemini CLI send no session end: an older state file goes when a session starts

STOP, WARN = "stop", "warn"


@dataclass(frozen=True)
class Found:
    start: int
    end: int
    level: str
    what: str      # "a live Stripe key": the only thing said about it
    kind: str      # placeholder kind, for the copy and the log
    value: str
    change: bool   # a key or password: "change it if it's real"


def as_word(f: Found) -> Found:
    return replace(f, level=WARN)


# --- whose text it is -------------------------------------------------------------------------------------------------

# How the notes start that the Claude app itself puts before your words, and the turns nobody typed. A block that starts
# any other way counts as yours, so a key can't get past by standing between a pair of tags someone made up.
APP_NOTE = {
    "system-reminder": re.compile(
        r"\s*(?:Linked sessions now \(status, not an instruction\)|The session \"[^\n]{0,200}?\" you started \(local_|"
        r"The user's fork \"[^\n]{0,200}?\" \(local_|## The user forked this session from another session|"
        r"As the user sends this message, the app shows them)"),
    "task-notification": re.compile(r"\s*<task-id>[\w-]+</task-id>"),
    "scheduled-task": re.compile(r"\s*This is an automated run of a scheduled task\b"),
    "side-sessions-event": re.compile(r"\s*None of the sessions you started is working now\b"),
    "ci-monitor-event": re.compile(r"\s*\"Auto-fix pull requests\" \(the desktop app\) is watching PR #\d"),
    "cross-session-message": re.compile(""), "agent-message": re.compile(""),  # known by the line before them
}
_FROM_A_SESSION = {"cross-session-message", "agent-message"}
_SESSION_LINE = "Another Claude session sent a message:"
_LEADS = re.compile(r"\s*(?:Another Claude session sent a message:\s*|\[SYSTEM NOTIFICATION - NOT USER INPUT\][^<]{0,600})?"
                    r"<([a-z][a-z_-]*)((?:\s[^<>]*)?)>")
_COMMAND = {"bash-input", "command-name", "command-message", "command-args", "local-command-caveat"}
_OUTPUT = {"bash-stdout", "bash-stderr", "local-command-stdout", "local-command-stderr"}  # follow the command you ran


def app_notes(prompt: str, session: str) -> tuple[list[tuple[int, int]], int]:
    """(where the app's own notes are, where they end). Only an unbroken run at the start counts, each block with the
    app's own first words, up to its first closing tag."""
    spans, end, pos, from_session, ran = [], 0, 0, False, False
    while m := _LEADS.match(prompt, pos):
        name = m.group(1)
        close = prompt.find(f"</{name}>", m.end())
        if close < 0:
            break
        after, body = close + len(name) + 3, prompt[m.end():close]
        from_session = name in _FROM_A_SESSION and (from_session or _SESSION_LINE in prompt[pos:m.start(1)])
        if name in _COMMAND:
            ran, pos = True, after  # yours, or the app's words about it: only what follows makes them a note
            continue
        if name in _OUTPUT:
            known = ran
        else:
            known = name in APP_NOTE and APP_NOTE[name].match(body) and (name not in _FROM_A_SESSION or from_session)
            if name == "task-notification" and known and (out := re.search(r"<output-file>([^<]*)</output-file>", body)):
                known = f"/{session}/" in out.group(1)
        if not known:
            break
        spans.append((pos, after))
        pos = end = after
    return spans, end


def surely_yours(prompt: str, end: int) -> tuple[int, int]:
    """The part of a prompt that is yours for certain (end: where app_notes ends); only a value there can be approved
    by sending it again. After any block of the app or one with a name like its blocks have, that is what follows the
    last closing tag: a block's text can fake its own end, but the real one still follows."""
    from .hook import _BLOCKS, _YOUR_BLOCKS, _in_a_block
    opened = next((m for m in re.finditer(rf"(?m)^[ \t]*<({_BLOCKS})(?:\s[^<>]*)?>", prompt)
                   if m.start() >= end and not _YOUR_BLOCKS.match(m.group())), None)
    unknown = re.match(r"\s*<([a-z]+[-_][a-z_-]+)(?:\s[^<>]*)?>", prompt[end:])
    if unknown and _YOUR_BLOCKS.match(unknown.group()):
        unknown = None
    if not end and not opened and not unknown:
        return 0, len(prompt)
    if not end and opened and prompt[:opened.start()].strip() and not unknown:
        return 0, opened.start()
    names = _BLOCKS + (f"|{unknown.group(1)}" if unknown else "")
    last = max((m.end() for m in re.finditer(rf"</(?:{names})>", prompt)
                if not re.match(r"</(?:pasted_content|command-|bash-input)", m.group())), default=len(prompt) if opened or unknown else end)
    last = max(last, end)
    return (last, len(prompt)) if not _in_a_block(prompt, last) else (last, last)


# --- what is in it ----------------------------------------------------------------------------------------------------

# rule id (rules.py) -> what the stop says
KEYS = {"private-key": "a private key", "aws-key-id": "an AWS key ID", "github-token": "a GitHub token",
        "anthropic-key": "an Anthropic key", "openai-key": "an OpenAI key", "stripe-key": "a live Stripe key",
        "sendgrid-key": "a SendGrid key", "slack-token": "a Slack token", "huggingface-token": "a Hugging Face token",
        "gitlab-token": "a GitLab token", "npm-token": "an npm token", "pypi-token": "a PyPI token",
        "digitalocean-token": "a DigitalOcean token", "xai-key": "an xAI key", "groq-key": "a Groq key",
        "slack-webhook": "a Slack webhook", "discord-webhook": "a Discord webhook", "telegram-bot-token": "a Telegram bot token"}
WARNED = {"jwt": ("a login token (JWT)", True), "google-api-key": ("a Google API key", True),
          "passport": ("a passport number", False), "iban": ("an IBAN", False),
          "bank-account": ("a bank account number", False), "bank-account-paired": ("a bank account number", False),
          "nacha-entry": ("a bank account number", False)}
LABELLED = {"keyed-password": "a password", "keyed-secret": "a key or password"}
YOURS = "a value from your own list"

_LINK = re.compile(r"\b[a-z][a-z0-9+.-]*://([^\s:/@\"'<>]*):([^\s@/\"']{3,})@(\[[0-9A-Fa-f:.]+\]|[^\s/:?#,;\"'`)\]}>]+)", re.I)
_LINK_FIELD = re.compile(r"\b[a-z][a-z0-9+.:-]*://([^\s/:?#@\"']+)[^\s\"'<>]{0,500}?[?&;](?:password|pwd)=([^\s&;\"'<>]{3,})", re.I)
_HOST_FIELD = re.compile(r"(?i)(?<![\w-])(?:server|data source|host|hostname|address)\s*=\s*(?:tcp:)?[\"']?([^;,\s\"']+)")
_PASSWORD_FIELD = re.compile(r"(?i)(?<![\w-])(?:password|pwd)\s*=\s*(?:\"([^\"\n]{3,})\"|'([^'\n]{3,})'|([^;\s\"'<]{3,}))")
_CONNECTION = re.compile(r"(?i);|(?<![\w-])(?:user|dbname|port)\s*=")
_STAND_IN = re.compile(r"(?i)(?:my|your|the|db|user|some|new|old)?[_-]?(?:password|passwd|passphrase|pass|pwd|pw|secret|token)[_-]?"
                       r"(?:here|goes[_-]?here|value)?\d{0,3}|change[_-]?(?:me|this|it)|replace[_-]?(?:me|this)|user(?:name)?|test(?:ing)?|"
                       r"none|null|undefined|foo|bar|baz|x+|\*+|\.+|…+|[<{$%\[(].*|PII_.*")
# commas may touch it (a pasted customer list), but "0,4532..." is a decimal. After a slash or a # it is an id in a link or an
# order number far more often than a card, so there only "card #" before it or an expiry date after it ("/04/29") counts
_CARD = re.compile(r"(?i:(?<![\w./#-])(?<!\b0,)|(?<=\bcard #)|(?<=\bcard#))"
                   r"(?:\d{4}([ -])\d{4}\1\d{4}\1\d{4}|\d{4}([ -])\d{6}\2\d{4,5}|\d{13,19})"
                   r"(?![\w-]|\.\d|/(?!(?:0[1-9]|1[0-2])/?(?:20)?\d\d(?!\d)))")
_ISSUED = re.compile(r"4\d{12}(?:\d{3}(?:\d{3})?)?|(?:5[1-5]\d\d|222[1-9]|22[3-9]\d|2[3-6]\d\d|27[01]\d|2720)\d{12}|3[47]\d{13}|"
                     r"(?:6011|64[4-9]\d|65\d\d)\d{12}|3(?:0[0-5]|[68]\d)\d{11}|35(?:2[89]|[3-8]\d)\d{12}|62\d{14,17}")
# more numbers payment providers publish for testing, beside safe.TEST_CARDS
_TEST_CARDS = {"4012888888881881", "4222222222222", "4000002500003155", "4000002760003184", "4000000000009995",
               "4000000000000069", "4000000000000127", "4000000000000119", "4242424242424241", "5200828282828210",
               "2223003122003222", "2223000048400011", "5019717010103742", "5555341244441115", "6011000990139424",
               "6011981111111113", "378734493671000", "30569309025904", "38520000023237", "3566002020360505",
               "3530111333300000", "6200000000000005", "6200000000000047", "4917610000000000", "4111111145551142"}
_SSN = re.compile(r"(?<![\w.-])(?!000|666|9\d\d)\d{3}-(?!00)\d{2}-(?!0000)\d{4}(?![\w-]|\.\d)")
_SSN_LABELLED = re.compile(r"(?i)(?<![a-z])(?:ssn|social security(?: number| no\.?| #)?)[^\w\n]{0,4}(?:(?:is|number|no)\b[^\w\n]{0,3})?"
                           r"((?!000|666|9\d\d)\d{3}[ -]?(?!00)\d{2}[ -]?(?!0000)\d{4})(?![\w-]|\.\d)")
_FAKE_SSN = {"078051120", "219099999", "457555462", "123456789"}  # printed on sample cards and in every example


def _near(host: str) -> bool:
    """This machine, a container's short name or an example: a password for it opens nothing elsewhere."""
    h = host.strip("[]").lower().rstrip(".")
    return ("." not in h and ":" not in h or bool(re.match(r"[<{$%]", h)) or safe._doc_ips_only(h) or h == "::1" or h == "0.0.0.0"
            or h.startswith("127.") or h == "host.docker.internal"
            or bool(re.search(r"(?:^|\.)(?:local|localhost|test|example|invalid|example\.(?:com|org|net))$", h)))


def _links(text: str):
    """(start, end, host, user) for each password in a link or a connection string."""
    for m in _LINK.finditer(text):
        yield *m.span(2), m.group(3), m.group(1)
    for m in _LINK_FIELD.finditer(text):
        yield *m.span(2), m.group(1), ""
    for line in re.finditer(r"[^\n]+", text) if "=" in text else ():
        host = _HOST_FIELD.search(line.group())
        if host and _CONNECTION.search(line.group()):
            for m in _PASSWORD_FIELD.finditer(line.group()):
                a, b = m.span(m.lastindex)
                yield line.start() + a, line.start() + b, host.group(1), ""


def _worth_a_word(text: str, f: rules.Finding) -> bool:
    """What stands after "password:" or "token:" looks like a value, not like a word of a sentence, a path or code."""
    v = f.value(text)
    return not (engine.plain_word(v) or engine.dictionary_word(v) or v.lower() in ("true", "false") or _STAND_IN.fullmatch(v)
                or engine._ordinary(v) and engine.in_sentence(text, f.start, f.end)
                or re.match(r"(?:~|\.{1,2})?/|[a-z][a-z0-9+.-]*://", v))


def look(text: str, session: str, cfg: dict) -> list[Found]:
    """What the fixed rules recognise in text, in its order: what stops a message and what gets a line. No model, no
    memory of the session."""
    raw = rules.scan(text)
    where, out = engine._Where(text, raw), []

    def add(a, b, level, what, kind, change=True):
        out.append(Found(a, b, level, what, kind, text[a:b], change))

    def real(f):
        return not engine._why_safe(f, where, cfg["allow"])

    for f in raw:
        v = f.value(text)
        if f.source == "stripe-key" and safe.TEST_KEY.match(v):
            if not safe.EXAMPLE_MARKERS.search(v) and not engine._allowed(v, cfg["allow"]):
                add(f.start, f.end, WARN, "a Stripe test key", f.kind)
        elif f.source in KEYS:
            wordy = f.source == "openai-key" and not (re.search(r"\d", v) and re.search(r"[A-Z]", v)) and len(v) < 48
            if real(f) and not wordy:  # (a class name can start with "sk-" too)
                add(f.start, f.end, STOP, KEYS[f.source], f.kind)
        elif f.source in WARNED and real(f):
            what, change = WARNED[f.source]
            if not (f.source == "nacha-entry" and len(v) == 9 and rules._aba_ok(v)):  # its routing number is public
                add(f.start, f.end, WARN, what, f.kind, change)
        elif f.source == "csv-column" and f.kind == "SSN" and re.fullmatch(r"(?!000|666|9)\d{9}", v) and v not in _FAKE_SSN and real(f):
            add(f.start, f.end, STOP, "a social security number", f.kind, False)
    for a, b, host, user in _links(text):
        f = rules.Finding(a, b, "SECRET", "url-password", keyed=True)
        if not (_near(host) or _STAND_IN.fullmatch(text[a:b]) or text[a:b].lower() == user.lower()) and real(f):
            add(a, b, WARN if safe._is_internal_ip(host) else STOP, "a password in a link", "SECRET")
    for m in _CARD.finditer(text):
        digits, f = re.sub(r"\D", "", m.group()), rules.Finding(*m.span(), "CARD", "card")
        if _ISSUED.fullmatch(digits) and rules._luhn(digits) and digits not in _TEST_CARDS and real(f):
            add(*m.span(), STOP, "a card number", "CARD", False)
    for rx, g in ((_SSN, 0), (_SSN_LABELLED, 1)):
        for m in rx.finditer(text):
            if re.sub(r"\D", "", m.group(g)) not in _FAKE_SSN and real(rules.Finding(*m.span(g), "SSN", "ssn")):
                add(*m.span(g), STOP, "a social security number", "SSN", False)
    for f in engine._always(text, cfg["always"]):
        add(f.start, f.end, STOP, YOURS, f.kind, False)
    for v in set(handoff.values(session).values()):
        for m in re.finditer(re.escape(v), text):
            add(*m.span(), STOP, YOURS, handoff.KIND, False)
    taken = [(f.start, f.end) for f in out]
    for f in raw:
        if f.source in LABELLED and not any(a < f.end and f.start < b for a, b in taken) \
                and not any(a <= f.start and f.end <= b for a, b, _, _ in _links(text)) and real(f) and _worth_a_word(text, f):
            add(f.start, f.end, WARN, LABELLED[f.source], f.kind)
    own = [m.span() for m in rules.OWN_PLACEHOLDER.finditer(text)]
    out = [f for f in out if not any(a <= f.start and f.end <= b for a, b in own)]
    keep: list[Found] = []  # one find per place: what stops first, then the first rule that named it (the most exact)
    for f in sorted(out, key=lambda f: f.level != STOP):
        if not any(k.start < f.end and f.start < k.end for k in keep):
            keep.append(f)
    return sorted(keep, key=lambda f: f.start)


# --- sent again -------------------------------------------------------------------------------------------------------

class Seen:
    """What this session stopped, approved and warned about: keyed hashes under a random secret of this session, in one
    encrypted file that goes when the session ends. Never a value, and never a plain hash (a card or social security
    number could be found back from one by trying them all)."""

    def __init__(self, session: str):
        self.path = config.vault_path(session).with_suffix(".typed")
        self.data = {"key": secrets.token_hex(32), "stopped": {}, "approved": [], "said": []}
        if self.path.exists():
            with contextlib.suppress(Exception):  # unreadable: nothing was approved
                self.data = json.loads(crypto.decrypt(self.path.read_bytes()))

    def mac(self, value: str) -> str:
        return hmac.new(bytes.fromhex(self.data["key"]), value.encode("utf-8", "replace"), hashlib.sha256).hexdigest()

    def save(self) -> bool:
        with contextlib.suppress(Exception):
            store.write_atomic(self.path, crypto.encrypt(json.dumps(self.data).encode()))
            return True
        return False

    @classmethod
    @contextlib.contextmanager
    def of(cls, session: str):
        """The session's file, held until the block ends: two hooks on one message must not each miss the other."""
        with store.locked(config.vault_path(session).with_suffix(".typed-lock"), 5):
            yield cls(session)


def _passes(seen: Seen, value: str, may: bool, message_id: str) -> bool:
    """This value was approved, or is sent again now. may: it stands where only you can have put it."""
    h, now = seen.mac(value), time.time()
    if h in seen.data["approved"]:
        return True
    if not may:
        return False
    at, first_id = seen.data["stopped"].get(h, (0, ""))
    again = SAME_SUBMISSION < now - at <= RESEND_SECONDS and not (message_id and message_id == first_id)
    if again:
        seen.data["approved"].append(h)
        del seen.data["stopped"][h]
    elif not 0 <= now - at <= RESEND_SECONDS:
        seen.data["stopped"][h] = (now, message_id)
    return again


def decide(found: list[Found], may, session: str, message_id: str = "", resend: bool = True) -> tuple[list[Found], list[Found], bool]:
    """(what stops the message, what to say a word about, whether sending it again would work). may(f): f stands where
    only you can have put it."""
    if not found:
        return [], [], True
    stops, words = [f for f in found if f.level == STOP], [f for f in found if f.level == WARN]
    try:
        with Seen.of(session) as seen:
            if resend:
                stops = [f for f, ok in [(f, _passes(seen, f.value, may(f), message_id)) for f in stops] if not ok]
            if not stops:  # said once for each value, and only when the message goes
                words = [f for f in words if seen.mac(f.value) not in seen.data["said"]]
                seen.data["said"] += list(dict.fromkeys(seen.mac(f.value) for f in words))
            saved = seen.save()
    except Exception:
        saved = False
    return stops, words, resend and saved and all(may(f) for f in stops)


def forget(session: str):
    for suffix in (".typed", ".typed-lock"):
        config.vault_path(session).with_suffix(suffix).unlink(missing_ok=True)


def sweep():
    """Remove what sessions left that never said they ended."""
    for path in config.private_dir("sessions").glob("*.typed*"):
        with contextlib.suppress(OSError):
            if time.time() - path.stat().st_mtime > KEEP_STATE:
                path.unlink()


# --- what you read ----------------------------------------------------------------------------------------------------

NOT_SENT = "Not sent: "  # agents.py reads this, COPY and COMMANDS
COPY = "\n\nOr send this safe copy. Claude sees placeholders, not the real values:\n"
COMMANDS = "\n\nOther ways: cr! <your message> sends one message unchecked; cr: pause 10m stops checking for 10 minutes; cr: resume starts again."


def named(found: list[Found], text: str, base: int = 0) -> str:
    """ "a live Stripe key (line 3) and a card number": each kind once, with its first line when there are several."""
    lines = "\n" in text[base:].strip("\n")
    skipped = len(text[base:]) - len(text[base:].lstrip("\n"))
    said: dict[str, str] = {}
    for f in found:
        line = f" (line {text.count(chr(10), base + skipped, f.start) + 1})" if lines and f.start >= base else ""
        said.setdefault(f.what, f.what + line)
    each = list(said.values())
    return ", ".join(each[:-1]) + (" and " if len(each) > 1 else "") + each[-1]


def still_in(copy: str, value: str) -> bool:
    """A safe copy still holds the value or a piece of it: 12 characters in a row, whatever the line breaks; a number
    counts however it is grouped."""
    if value in copy:
        return True
    if re.fullmatch(r"\d[\d -]{7,}", value):
        return re.sub(r"\D", "", value) in re.sub(r"(?<=\d)[ -](?=\d)", "", copy)

    def squeeze(t):
        return re.sub(r"\s+|\\[nr]", "", rules.OWN_PLACEHOLDER.sub("\0", t))
    v, c = squeeze(value), squeeze(copy)
    return any(v[i:i + 12] in c for i in range(len(v) - 11))


def stop_reason(what: str, again: bool, copy: str, no_copy: str = "") -> str:
    """what: "looks like a card number". copy: the message with placeholders; no_copy: why there is none."""
    how = "Send the same message again to send it as it is." if again else "To send it as it is, put cr! in front of it."
    return f"{NOT_SENT}{what}. {how}" + (f"\n\n{no_copy}" if no_copy else COPY + copy) + COMMANDS


def warning(what: str, change: bool, who: str = "your message") -> str:
    return f"Cloakroom: {who} was sent with what looks like {what}." + (" Change it if it's real." if change else "")
