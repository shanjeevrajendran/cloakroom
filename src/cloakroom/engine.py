"""Detect, filter and mask. Two modes:

- full  (default): rules + PII-Tracer model. Fails closed: if the model can't load, check() raises ModelUnavailable.
- rules: rules only, labelled as such in every result.
"""
from __future__ import annotations

import hashlib
import os
import re
import time
from bisect import bisect_left, bisect_right
from collections import OrderedDict

# The model is public: no Hugging Face login needed, so hide the "unauthenticated requests" warning.
os.environ.setdefault("HF_HUB_VERBOSITY", "error")
os.environ.setdefault("HF_HUB_DISABLE_PROGRESS_BARS", "1")  # the "Loading weights" bar on every mask / check
from dataclasses import dataclass, field
from itertools import accumulate

from . import decode, keypieces, rules, safe, winlibs
from .vault import Vault

winlibs.add_dll_dirs()  # Windows: the VC++ runtime DLLs from msvc-runtime, before torch or onnxruntime load

MODEL_ID = "perplexity-ai/PII-Tracer"
MODEL_REVISION = "d25c16f2e57e321f6d2527715c01df9112f956f5"  # remote code reviewed 2026-10-08
SPAN_THRESHOLD = 0.8   # tuned on the 200-item gate test: true spans >= 0.96, false alarms <= 0.75
# Raising it was tried 2026-10-10: true spans go down to 0.959 and false alarms sit at 0.95-0.97, so no bar helps.
KIND_THRESHOLD: dict = {}
# The model reads a window at a time. A window is at most CHUNK_CHARS characters and at most WINDOW_TOKENS tokens:
# both backends drop what is past the model's 4096 tokens without a word, and dense text (logs, CSV, hex, minified
# JSON) holds far more tokens per character than prose (6000 characters of digits is 6000 tokens). Half the model's
# limit also costs about a third less time per character, measured on ONNX.
CHUNK_CHARS = 6000
WINDOW_TOKENS = 2048
OVERLAP_CHARS = 200    # the next window starts at most this far back, so a value on a cut is read whole once
MODEL_KIND = {"private_person": "PERSON", "private_email": "EMAIL", "private_phone": "PHONE",
              "private_address": "ADDRESS", "private_url": "URL", "private_date": "DATE",
              "account_number": "ACCOUNT", "secret": "SECRET"}


_EDGE_PUNCT = ",;\"'`"  # model spans sometimes take the separator next to a value


class ModelUnavailable(RuntimeError):
    """full mode was asked for but the model can't run. Install cloakroom[model,torch] or use mode='rules'."""


class OutOfTime(ModelUnavailable):
    """The model check was stopped: it would have run past the time its caller has (time_limit). Callers fail
    closed on it like on any ModelUnavailable."""


SLOW = "this check would take longer than the agent waits for Cloakroom"
_STOP_AT = [0.0]  # time.monotonic() after which model_findings stops; 0: no limit


class time_limit:
    """with time_limit(seconds): a model check inside raises OutOfTime between two windows once the time is up, so
    work nobody is waiting for any more stops (the service runs one check at a time). None: no limit. Zero or
    less: the time is up already, and the first window is not read."""

    def __init__(self, seconds: float | None):
        self.seconds = seconds

    def __enter__(self):
        self.before = _STOP_AT[0]
        if self.seconds is None:
            _STOP_AT[0] = 0.0
        else:
            _STOP_AT[0] = max(1e-9, time.monotonic() + (self.seconds if self.seconds > 0 else -1.0))

    def __exit__(self, *exc):
        _STOP_AT[0] = self.before


_MODEL = None
BACKEND = None  # "torch" or "onnx" once the model is loaded


def choose_backend() -> str:
    """CLOAKROOM_BACKEND=auto|torch|onnx. auto: torch on MPS/CUDA, else onnx when onnxruntime and the exported
    model are present, else torch."""
    choice = os.environ.get("CLOAKROOM_BACKEND", "auto")
    if choice not in ("auto", "torch", "onnx"):
        raise ValueError("CLOAKROOM_BACKEND must be 'auto', 'torch' or 'onnx'")
    if choice != "auto":
        return choice
    try:
        import torch
        if torch.backends.mps.is_available() or torch.cuda.is_available():
            return "torch"
    except Exception:  # not installed, or installed but broken (Windows without the VC++ runtime: OSError)
        pass
    try:
        import onnxruntime  # noqa: F401
        from . import onnx_backend
        if onnx_backend.model_file().exists() and (onnx_backend.model_dir() / "tokenizer.json").exists():
            return "onnx"  # a build killed half-way (before 0.2.2) left the network without its tokenizer
    except Exception:
        pass
    return "torch"


def _model():
    global _MODEL, BACKEND
    if _MODEL is None:
        backend = choose_backend()
        _MODEL = _onnx_model() if backend == "onnx" else _torch_model()
        BACKEND = backend
    return _MODEL


def model_loaded() -> bool:
    return _MODEL is not None


def load_model():
    """The model, loaded on first use (_model): raises ModelUnavailable when it can't run."""
    return _model()


def _onnx_model():
    try:
        from . import onnx_backend
        path = onnx_backend.model_file()
        if not path.exists():
            raise ModelUnavailable(f"ONNX model not found at {path}: run cloakroom export-onnx "
                                   "(needs cloakroom[torch] once), or set CLOAKROOM_BACKEND=torch")
        return onnx_backend.OnnxModel(path)
    except ImportError as e:
        raise ModelUnavailable("onnx backend needs: pip install 'cloakroom[model]'") from e
    except OSError as e:  # a DLL that onnxruntime needs is missing (Windows)
        raise ModelUnavailable(winlibs.vcpp_hint(e)) from e


def _torch_model():
    try:
        import torch
        from transformers import AutoModel
    except ImportError as e:
        raise ModelUnavailable("torch backend needs: pip install 'cloakroom[model,torch]'") from e
    except OSError as e:  # a DLL that torch needs is missing (Windows: the Visual C++ runtime)
        raise ModelUnavailable(winlibs.vcpp_hint(e)) from e
    device = "mps" if torch.backends.mps.is_available() else "cuda" if torch.cuda.is_available() else "cpu"
    return AutoModel.from_pretrained(MODEL_ID, revision=MODEL_REVISION, trust_remote_code=True).to(device).eval()


def _fit(model, text: str) -> int:
    """How many leading characters of text fit in one window's tokens: len(text) when all of it does."""
    fit = getattr(model, "fit", None)
    if fit is not None:  # onnx_backend.OnnxModel
        return fit(text, WINDOW_TOKENS)
    tokenizer = getattr(model, "tokenizer", None)  # the PyTorch model's own
    if tokenizer is None:
        return len(text)  # a stand-in model (tests)
    ends = [e for _, e in tokenizer(text, return_offsets_mapping=True, truncation=True,
                                    max_length=WINDOW_TOKENS + 1)["offset_mapping"]]
    return len(text) if len(ends) <= WINDOW_TOKENS else max(ends[:WINDOW_TOKENS])


_CUT = re.compile(r"[ \t,;|]")


def _windows(text: str, fit) -> list[tuple[int, int]]:
    """(start, end) of each stretch of text the model reads, in order. Together they cover every character. A window
    ends at a line break when its second half has one, else at a space or separator, and the next one starts at the
    last line (or word) of this one: a value is then whole in at least one window, unless it is longer than the
    overlap. fit(chunk) says how many leading characters of chunk the model reads."""
    out, pos, n = [], 0, len(text)
    while pos < n:
        end = min(n, pos + CHUNK_CHARS)
        end = pos + max(1, fit(text[pos:end]))
        half = pos + (end - pos) // 2
        if end < n:
            cut = text.rfind("\n", half, end)
            if cut < 0:
                cut = max(text.rfind(c, half, end) for c in " \t,;|")
            if cut >= 0:
                end = cut + 1
        out.append((pos, end))
        if end >= n:
            break
        low = max(half, end - OVERLAP_CHARS)
        line = text.rfind("\n", low, end - 1)
        word = _CUT.search(text, low, end - 1)
        pos = max(pos + 1, line + 1 if line >= 0 else word.end() if word else low)
    return out


KEEP_WINDOWS = 512
_READ: OrderedDict = OrderedDict()  # hash of a window's text -> what the model found in it, most recent last
_READ_BY = [None]  # the model those came from


def _predict(model, chunk: str) -> list[tuple[int, int, str, float]]:
    """(start, end, label, score) of the model's spans in chunk. The same window is often read twice in a row: a file
    a command names is checked before the command runs and again as its output. The answer is kept under a hash of
    the text (never the text), for the model that gave it."""
    if _READ_BY[0] is not model:
        _READ.clear()
        _READ_BY[0] = model
    key = hashlib.sha256(chunk.encode("utf-8", "surrogatepass")).digest()
    spans = _READ.get(key)
    if spans is None:
        spans = [(s.start, s.end, s.label, s.score) for s in model.predict(chunk)[0]]
        _READ[key] = spans
        while len(_READ) > KEEP_WINDOWS:
            _READ.popitem(last=False)
    else:
        _READ.move_to_end(key)
    return spans


def model_findings(text: str) -> list[rules.Finding]:
    model = _model()
    out: dict = {}  # in order, without the doubles from the overlap between windows
    for start, end in _windows(text, lambda chunk: _fit(model, chunk)):
        chunk = text[start:end]
        if not chunk.strip():
            continue
        if _STOP_AT[0] and time.monotonic() > _STOP_AT[0]:
            raise OutOfTime(SLOW)
        for a, b, label, score in _predict(model, chunk):
            if label in MODEL_KIND and score >= KIND_THRESHOLD.get(MODEL_KIND[label], SPAN_THRESHOLD):
                kind = MODEL_KIND[label]
                for a2, b2, k in _pieces(text, start + a, start + b, kind):
                    out.setdefault((a2, b2, k, label), rules.Finding(a2, b2, k, f"model:{label}"))
    return list(out.values())


_FIELD_TAG = re.compile(r":?\d{2,3}[A-Z]?:|\d{1,3}=")  # SWIFT MT ":35E:" / FIX "54=" field tags


# a standard's name right before the number: RFC 5737, ISO 27001, ISO/IEC 27001, ICAO 9303, PEP 8
_STANDARD = re.compile(r"\b(?:RFC|ISO(?:/IEC)?|IEC|IEEE|ICAO|ECMA|PEP)[ -]?(?:Doc\.? )?$")


# a code constant right before a short number: SYS_FUTEX_WAIT = 5323. Its name must not contain a secret word anywhere
# (ADMIN_PIN = 4821, DB_APIKEY = 482193 stay masked), at the cost of constants like SYS_PKEY_FREE.
_CONSTANT = re.compile(r"\b([A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+)[ \t]*[:=][ \t]*$")
_SECRET_IN_NAME = re.compile(r"KEY|TOKEN|SECRET|PASS|PWD|AUTH|PIN|OTP|CODE|CRED|SALT|SEED|PRIVATE")
# a GPG key id under a name that says so: GPG_KEY_ID = 'C105B9DE', "64bit key id" => '1054B7A24BD6EC30'
_GPG_ID = re.compile(r"(?i)(?:gpg|pgp)[\w ]*key[_ ]?id|\bkey[_ ]id\b|\bkeyid\b")


# A UI string under a key that names a message or a label, not a secret: "incorrectPassword": "Wrong user name or
# password", 'Reset Password' => 'Ailosod Cyfrinair'. The key must be a quoted label (a space, a final period or a
# capital first letter) or a message key around the secret word, and the value two or more words with no digits, so
# password: "correct horse battery staple" and ADMIN_PASSWORD=Summer Rain 2026 stay masked.
_MSG_WORDS = r"(?:Required|Failed|Title|Message|Error|Label|Placeholder|Hint|Text|Prompt|Description|Help|Tooltip|NotSupported)"
_SECRET_WORD = r"(?:[Pp]ass(?:word|phrase)?|[Tt]oken|[Aa]uth|[Ss]ecret|[Kk]ey|[Pp]in)"
_UI_KEY = (r"[A-Z][a-z]+(?: [\w-]+)*\.?|[a-z][\w-]*(?: [\w-]+)+\.?|[a-z]+\.|"  # 'Reset Password', 'Invalid key.'
           r"\w*" + _SECRET_WORD + r"\w*" + _MSG_WORDS + r"\w*|"  # passwordRequired, tokenAuthFailedTitle
           r"(?:incorrect|invalid|wrong|enter|forgot|join)\w*" + _SECRET_WORD + r"\w*")  # incorrectPassword
_UI_PAIR = re.compile(r"""(["'])(""" + _UI_KEY + r""")\1\s*(?:=>|:)\s*(["'])((?:(?!\3)[^\n\d])+)\3""")


def _ui_strings(text: str) -> list[tuple[int, int]]:
    out = []
    for m in _UI_PAIR.finditer(text):
        key, value = m.group(2), m.group(4)
        if re.search(_SECRET_WORD, key, re.I) and len(value.split()) >= 2:
            out.append(m.span(4))
    return out


_XAML_NAME = re.compile(r"\bx:(?:Key|Name|Uid)=[\"']$")  # <Color x:Key="CoolBlue">: a resource name, not a person


def _not_account(value: str) -> bool:
    """A short account match with no digits ('DDA', ':CRED') or a bare field tag ('77S', '62F'). A longer one with no
    digits (a member ID like MBR-ALPLCBLKIW) stays masked."""
    value = value.strip(":")
    return (not any(c.isdigit() for c in value) and len(value) <= 5) or re.fullmatch(r"\d{2,3}[A-Z]", value) is not None


_NEWLINE = re.compile(r"\n")
_NAME_SHAPE = re.compile(r"[A-Z][a-z'-]+(?: (?:[A-Z]\.|[A-Z][a-z'-]+)){1,3}")  # Tabea V. Thies
_SPLIT = re.compile(r"\n|[,;\t|]")
_SHAPE = {"PERSON": lambda v: any(c.isalpha() for c in v) and not any(c.isdigit() or c == "@" for c in v),
          "EMAIL": lambda v: re.fullmatch(r"[^\s,;<>]+@[^\s,;<>]+", v) is not None,
          "PHONE": lambda v: sum(c.isdigit() for c in v) >= 7 and re.fullmatch(r"[\d\s()+.\-]+", v) is not None}


# "STRIPE_KEY=", "api_key: ", "\"email\": " in front of a value. A colon counts only with space after it, or space
# or a quote before it, so "admin:hunter2" (a credential pair) and "https://" stay whole.
_KEY_PREFIX = re.compile(r"""[A-Za-z_][\w.\-]*(?:["']?[ \t]*=[ \t]*(?!=)|[ \t]*:[ \t]+|["'][ \t]*:[ \t]*|[ \t]+:[ \t]*)""")


def _unkey(text: str, a: int, b: int) -> tuple[int, int]:
    """Trim a model span to the value: the model sometimes starts a span at the key ("STRIPE_KEY=sk_...") or on the
    "=" ("=priya@..."). A masked key would be dropped by restore on write-back and corrupt the file. A span that
    would trim to nothing is kept whole: over-masking beats leaking."""
    a0, b0 = a, b
    while a < b:
        m = _KEY_PREFIX.match(text, a, b)
        if m and m.end() < b:
            a = m.end()
        elif text[a] in "=:" or text[a].isspace() or text[a] in _EDGE_PUNCT:
            a += 1
        else:
            break
    while b > a and (text[b - 1] == ":" or text[b - 1].isspace()):
        b -= 1
    return (a, b) if a < b else (a0, b0)


def _pieces(text: str, start: int, end: int, kind: str) -> list[tuple[int, int, str]]:
    """Clean up one model span. The model sometimes runs a span across rows (a CSV row's phone, city, the next rows,
    up to the next name): split such a span at line breaks and separators and keep the pieces that fit the kind.
    A piece that clearly has another kind's shape (a phone inside a runaway email span) takes that kind, so the
    right safe-value checks apply. Each piece is trimmed, then widened to whole words so a mask never leaves part
    of a value showing ("2PII_DATE")."""
    raw = text[start:end]
    parts = [(start, end)]
    trimmed = raw.strip().strip("".join(_EDGE_PUNCT))
    # names, emails and phones split at line breaks and separators; accounts and secrets at line breaks only; an
    # address or a date may rightly run over two lines
    split = _SPLIT if kind in _SHAPE else _NEWLINE
    if (kind not in ("ADDRESS", "DATE") and "\n" in raw) or (kind in _SHAPE and _SPLIT.search(raw) and not _SHAPE[kind](trimmed)):
        cuts = [start] + [start + m.end() for m in split.finditer(raw)]
        ends = [start + m.start() for m in split.finditer(raw)] + [end]
        parts = list(zip(cuts, ends))
    out = []
    for a, b in parts:
        while a < b and (text[a].isspace() or text[a] in _EDGE_PUNCT):
            a += 1
        while b > a and (text[b - 1].isspace() or text[b - 1] in _EDGE_PUNCT):
            b -= 1
        a, b = _unkey(text, a, b)
        if b <= a:
            continue
        piece = text[a:b]
        plain_words = not any(c.isdigit() or c == "@" for c in piece)
        # Over-masking beats leaking: a piece is dropped only when it is plain words that don't fit the kind
        # (a city cut out of a runaway name span); anything with digits or an @ stays masked whatever its label.
        if len(parts) > 1 and plain_words and kind in _SHAPE and (
                not _SHAPE[kind](piece) or (kind == "PERSON" and len(piece.split()) < 2)):
            continue
        tag = _FIELD_TAG.match(text, a, b) if kind != "DATE" else None  # "18:00" is a time, not a ":18:" field tag
        if tag and tag.end() < b:  # a SWIFT / FIX field tag in front of a value is not part of it
            a, piece = tag.end(), text[tag.end():b]
        k = kind
        if len(parts) > 1 and not (kind in _SHAPE and _SHAPE[kind](piece)):
            k = next((other for other in ("EMAIL", "PHONE") if _SHAPE[other](piece)), kind)
            if k == kind and kind != "PERSON" and _NAME_SHAPE.fullmatch(piece):
                k = "PERSON"  # a name on its own line inside a runaway account / secret match
        elif kind == "ACCOUNT" and _not_account(piece):
            continue  # only a whole model match is judged this way; a piece of a split keeps its mask
        while a > 0 and text[a - 1].isalnum() and text[a].isalnum():
            a -= 1
        if _ESCAPED_BREAK.match(text, a, b) and len(re.search(r"\\*\Z", text[max(0, a - 20):a])[0]) % 2:
            a += 1
        while b < len(text) and text[b].isalnum() and text[b - 1].isalnum():
            b += 1
        out.append((a, b, k))
    return out


_ESCAPED_BREAK = re.compile(r"[nrt](?=[A-Z])")  # in JSON a line break is \n: its n is no part of the word behind it


@dataclass
class Result:
    text: str                                      # masked text
    mode: str
    masked: list = field(default_factory=list)     # (placeholder, kind, source) - never the value
    skipped: list = field(default_factory=list)    # (kind, source, reason) - findings judged safe

    @property
    def changed(self) -> bool:
        return bool(self.masked)


def _merge(findings: list[rules.Finding]) -> list[rules.Finding]:
    """Keep non-overlapping findings, longest first; a keyed secret wins over an overlapping shape match. (Other keyed
    findings - an address or birth date under its key - don't: a longer model match covers a multi-line address.)"""
    ranked = sorted(findings, key=lambda f: (-(f.keyed and f.kind == "SECRET"), -(f.end - f.start), f.start))
    if any(f.end <= f.start for f in ranked):
        return _merge_slow(ranked)
    # the kept ones never overlap, so sorted by start they are sorted by end too: a new one can only touch the
    # one before it and the one after it (every finding against every kept one took seconds on a large CSV)
    starts: list[int] = []
    chosen: list[rules.Finding] = []
    for f in ranked:
        i = bisect_left(starts, f.start)
        if (i == 0 or chosen[i - 1].end <= f.start) and (i == len(starts) or f.end <= starts[i]):
            starts.insert(i, f.start)
            chosen.insert(i, f)
    return chosen


_LABELS = {"keyed-secret", "keyed-password"}
_RULE_IDS = {r[0] for r in rules.SECRET_RULES + rules.PII_RULES}


def _whole(findings: list[rules.Finding]) -> list[rules.Finding]:
    """A keyed secret wins an overlap (_merge), but it may be only the first piece of a value another rule knows from end
    to end: "PRIVATE_KEY=-----BEGIN" and the rest of the key, "pin: 4111" and the rest of the card. Such a piece is
    dropped for the longer match; where the two only overlap, the keyed one grows over both. For a value from a label any
    rule's match counts. For one seen before, on your list or in a link, only a key format's does: an email rule reads
    "password@host" of a link as an email."""
    exact = sorted((f for f in findings if f.end > f.start and not f.keyed and f.source in _RULE_IDS), key=lambda f: f.start)
    if not exact:
        return findings
    starts, ends = [f.start for f in exact], list(accumulate((f.end for f in exact), max))
    out = []
    for f in findings:
        a, b, part = f.start, f.end, False
        if f.keyed and f.kind == "SECRET" and b > a:
            i = bisect_left(starts, b) - 1
            while i >= 0 and ends[i] > f.start:
                r = exact[i]
                i -= 1
                if r.end <= f.start or not (r.kind == "SECRET" or f.source in _LABELS):
                    continue
                part = part or r.start <= f.start and f.end <= r.end and (r.start, r.end) != (f.start, f.end)
                a, b = min(a, r.start), max(b, r.end)
        if not part:
            out.append(f if (a, b) == (f.start, f.end) else rules.Finding(a, b, f.kind, f.source, f.keyed))
    return out


def _merge_slow(ranked: list[rules.Finding]) -> list[rules.Finding]:
    """_merge's rule, every finding against every kept one: for an empty finding, which the fast way can't place."""
    chosen: list[rules.Finding] = []
    for f in ranked:
        if all(f.end <= c.start or f.start >= c.end for c in chosen):
            chosen.append(f)
    return sorted(chosen, key=lambda f: f.start)


def _covered(spans: list[tuple[int, int]], starts: list[int], a: int, b: int) -> bool:
    """a..b lies inside one of spans (in order, not overlapping; starts: their first positions)."""
    i = bisect_right(starts, a) - 1
    return i >= 0 and b <= spans[i][1]


def _own_username(value: str) -> bool:
    """Your own login name: Claude Code already shows it to the model in the working folder (/Users/<you>/...),
    so masking it protects nothing and blocks any prompt holding a path. "mask_own_username": true masks it again."""
    import getpass
    from . import config
    try:
        return value.lower() == getpass.getuser().lower() and not config.load().get("mask_own_username")
    except Exception:
        return False


# Group columns that sit next to the owner in `ls -l` / `dir /q` output; the model can read "kai  staff" as a name.
_ACCOUNT_GROUPS = {"staff", "wheel", "admin", "admins", "everyone", "users", "root", "domain", "sudo", "adm",
                   "administrators", "builtin", "authority", "system", "nt"}


def _own_account(value: str) -> bool:
    """A model PERSON span made only of your login name and group words: the owner column of a file listing.
    A real name that merely starts with your login ("John Smith" for login john) still has another word, so stays
    masked."""
    value = re.sub(r"['\u2019]s$", "", value.strip())  # "alex's"
    words = [w.lower() for w in re.findall(r"[A-Za-z0-9._-]+", value) if not w.isdigit()]  # link counts, sizes
    return any(_own_username(w) for w in words) and all(_own_username(w) or w in _ACCOUNT_GROUPS for w in words)


_PERSONAL_DATE = re.compile(
    r"(?i)(?:\b(?:born|birth|birthday|b-?day|dob|date of birth|age[ds]?|died|death|deceased|passed away|anniversary|"
    r"geboren|nacid[oa]|naci[óo]?|fecha de nacimiento|date de naissance)\b|\bd\.o\.b\b|\bgeb\.|\bn[ée]\(?e?\)? le\b)")
_GAP = re.compile(r"[\s,;:|()'\"\-\u2013\u2014]*")  # only punctuation between a name and its date


def _personal_date(text: str, start: int, end: int, names=()) -> bool:
    """A date the model found is personal when birth / death / age words are near it (60 characters before, 30 after),
    or when it belongs to a person's record: right next to a name with only punctuation between ("Vlad Popa
    (01/19/1998)", "Signed: Julien Moreau, 11/19/1977"), or in a CSV / table / SQL row that holds a name.
    Other dates (a deadline, "remind me to call Priya on 20 October", a log line) stay visible: in a prompt they
    would block it outright. "mask_all_dates": true masks every date again."""
    if _PERSONAL_DATE.search(text, max(0, start - 60), min(len(text), end + 30)):
        return True
    line_a, line_b = text.rfind("\n", 0, start) + 1, text.find("\n", end)
    line_b = len(text) if line_b < 0 else line_b
    row = sum(text.count(sep, line_a, line_b) for sep in (",", "|", ";", "\t")) >= 2
    for a, b in names:
        if not (line_a <= a and b <= line_b):
            continue
        gap = text[b:start] if b <= start else text[end:a]
        if row or _GAP.fullmatch(gap):
            return True
    from . import config
    try:
        return bool(config.load().get("mask_all_dates"))
    except Exception:
        return True  # can't read the setting: mask, the safe side


def _allowed(value: str, allow) -> bool:
    """User allowlist: exact values, or 're:<regex>' entries matched against the whole value."""
    for a in allow:
        if a.startswith("re:") and re.fullmatch(a[3:], value) or a == value:
            return True
    return False


def _always(text: str, always) -> list[rules.Finding]:
    """Your always-mask rules: exact values, or 're:<regex>' found anywhere. Keyed, so they win overlaps."""
    out = []
    for entry, kind in always:
        rx = entry[3:] if entry.startswith("re:") else re.escape(entry)
        for m in re.finditer(rx, text):
            if m.end() > m.start():
                out.append(rules.Finding(m.start(), m.end(), kind, "your-rule", keyed=True))
    return out


# OCR text: a run of 10+ digits, spaces or dashes allowed between them, is taken as an account or card number.
# OCR drops and adds spaces inside numbers ("4417 22901185 3306"), and the rules alone don't catch account numbers
# that fail the card checksum, so in OCR text these are masked without the usual safe-value judgement.
OCR_DIGITS = re.compile(r"(?<![\d.,])\d(?:[ -]?\d){9,}(?!\d)")


# Kinds whose stored values are looked for again in every later text, plain and encoded (decode.find_known);
# emails only as hashes and as a distinctive local part (decode.find_parts)
KNOWN_KINDS = {"SECRET", "PASSWORD", "CARD", "SSN", "IBAN", "ACCOUNT", "BANK"}
SEED_KINDS = KNOWN_KINDS | decode.HASH_ONLY


# The ids the Claude app gives a session and a tool call, and a background task's id where the app writes it. The model
# takes them for accounts, names or keys.
_SESSION_ID = r"_[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}"
_CALL_ID = r"toolu_01[A-Za-z0-9]{22}"
# where a message to another session goes: the session's address in the cloud, alone or with how it is reached in front
# (a message's id in a project is its project's id and its own, one behind the other)
_PLACE_ID = r"(?:bridge:)?(?:(?:cse|session|chan|user|file|msg)_01[A-Za-z0-9]{22}|cmsg_01[A-Za-z0-9]{22}(?:[A-Za-z0-9]{22})?)"
_TASK_ID = r"(?:[a-z][a-z0-9]{8}|a[0-9a-f]{16})"
_TASK_PLACE = r"(?:(?<=<task-id>)|(?<=/tasks/))%s(?=</task-id>|\.output\b)"
_APP_ID = re.compile(rf"(?<![A-Za-z0-9_])(?:local{_SESSION_ID}(?![\w-])|(?:{_CALL_ID}|{_PLACE_ID})(?!\w))|{_TASK_PLACE % _TASK_ID}")
_APP_ID_VALUE = re.compile(rf"[^\w]*(?:(?:local)?{_SESSION_ID}|{_CALL_ID}|{_PLACE_ID})")
_APP_ID_PART = re.compile(rf"[\W_]*(?:{_TASK_ID}|(?:local_)?[0-9a-f]{{4,12}}(?:-[0-9a-f]{{4,12}})*)-?")


# "my account number is", "our customer id": every word is from this list, so no value can be in it
ACCOUNT_WORDS = re.compile(r"(?i)(?:(?:my|our|your|his|her|their|the|this|that)\s+)?"
                           r"(?:(?:bank|checking|savings|customer|client|member|account)\s+){0,3}"
                           r"(?:account|number|no\.?|id)(?:\s+(?:is|was))?:?")


def _trimmed(text: str, a: int, b: int) -> int:
    """Where a finding starts without the ">" or "_" the model took along."""
    while a < b and not text[a].isalnum():
        a += 1
    return a


def app_task_id(text: str, a: int, b: int) -> bool:
    """text[a:b] is a background task's id: where the app writes it, or, with a digit in it, anywhere in a text that
    has it in such a place too."""
    a = _trimmed(text, a, b)
    v = text[a:b]
    if not re.fullmatch(_TASK_ID, v):
        return False
    place = re.compile(_TASK_PLACE % v)
    return bool(place.match(text, a) or any(c.isdigit() for c in v) and place.search(text))


def _app_id_copy(text: str, a: int, b: int) -> bool:
    """A copy of a value seen before is a task's id, or whole groups of a session id it stands in ("-b6861b517272": the
    model can cut one short). Digits alone never count: they can be an account number."""
    if app_task_id(text, a, b):
        return True
    a = _trimmed(text, a, b)
    return (any(c.isalpha() for c in text[a:b]) and not (a and text[a - 1].isalnum()) and not text[b:b + 1].isalnum()
            and any(m.start() <= a and b <= m.end() for m in _APP_ID.finditer(text, max(0, a - 60), b + 60)))


def app_id(value: str, kind: str, text: str) -> bool:
    """A value taken for private data earlier in the session is an id of the Claude app: by its form, or, for a task's
    id or a part of a session's (too short to tell alone, so never one held as a key), by where every copy of it
    stands in this text."""
    if _APP_ID_VALUE.fullmatch(value):
        return True
    if kind in ("SECRET", "PASSWORD") or not _APP_ID_PART.fullmatch(value):
        return False
    copies = [m.span() for m in re.finditer(re.escape(value), text)]
    return bool(copies) and all(_app_id_copy(text, a, b) for a, b in copies)


_WORDS: set[str] = set()  # words.txt, read at the first question


def dictionary_word(value: str) -> bool:
    """One ordinary word (words.txt: English and computing words of 8 to 15 letters; nothing shorter is looked for in
    later text), as a sentence writes it: lowercase, with a first capital or in capitals, maybe with a full stop, a quote
    or an 's. A name, an account name (mgonzalez) and random letters are not in the list."""
    word = re.sub(r"['\u2019]s$", "", value.strip(" .,;:'\"`*()[]<>\u2018\u2019\u201c\u201d"))
    if not (8 <= len(word) <= 15 and word.isalpha() and (word.islower() or word.isupper() or word[1:].islower())):
        return False
    if not _WORDS:
        from importlib.resources import files
        _WORDS.update(files(__package__).joinpath("words.txt").read_text(encoding="utf-8").split())
    return word.lower() in _WORDS


_WORD_KINDS = {"SECRET", "PASSWORD", "EMAIL", "ADDRESS", "ACCOUNT", "USERNAME", "URL"}
# Words of sentences, commands and code, too short for words.txt. Chosen by hand: no names, and none of the words people
# take as a password (dragon, summer, admin).
_SMALL_WORDS = set("""
a an and any are as at be been but by can did do does each for from had has have he her his how i if in into is it its
just like may more most must no nor not of off on once one only or other our out over own same she so some such than that
the their them then there these they this those to too under until up use used uses very was we were what when where
which while who why will with would you your
add added build change changes check clone close copy create delete edit fetch find get help install list make manage
merge move open print pull push read reads remove rename reset restore run runs save send set show start status stop
stops switch sync update view watch work write writes
branch class command commit const def default dict else enum error false file files final float folder group import int
issue issues key keys kind label line lines local main name names none null number object option options org origin
output page path paths pr pull remote repo return script secret secrets self session state str string table tag text
title token tokens true try except raise elif lambda yield async await assert break continue finally tuple type types undefined upstream user users value values var void
""".split())


def small_word(value: str) -> bool:
    """One word of _SMALL_WORDS, or two or three of them ("a password"), with the punctuation and line breaks a detector
    took along."""
    words = value.lower().split()
    return 0 < len(words) <= 3 and all(w.strip(".,:;'\"`*()[]{}<>") in _SMALL_WORDS or len(words) > 1 and w == "password"
                                       or not re.search(r"\w", w) for w in words) and re.search(r"[a-z]", value.lower()) is not None


def copied(f: rules.Finding, text: str) -> bool:
    """The other copies of this value in the text are masked too. One misread must not spread: a small word or a path
    taken for a key, an account or an address is masked where it was found, and only there."""
    value = f.value(text)
    if f.source == "your-rule" or f.source.startswith("known") or f.kind not in _WORD_KINDS:
        return True
    return not small_word(value) and (f.kind == "URL" or not safe.file_path(value))
_HOST = re.compile(r"(?i)[a-z][a-z0-9+.-]*://[^\s/]|(?<![\w.-])(?:[a-z0-9-]+\.)+[a-z]{2,24}(?=[/?#:])|"
                   r"(?<![\w.-])(?:[a-z0-9-]+\.)+(?!(?:html?|md|txt|py|js|ts|tsx|jsx|json|ya?ml|toml|css|sh|csv|xml|pdf|png|jpe?g|svg|"
                   r"log|lock|ini|cfg|go|rs|java|rb|php|sql|ipynb)(?!\w))[a-z]{2,24}(?![\w.-])|(?<![\d.])(?:\d{1,3}\.){3}\d{1,3}(?![\d.])")


def fits(kind: str, value: str) -> bool:
    """The value has the shape of its kind, so it is worth remembering: an email has an @ and a dotted domain, a web
    address has a host, and no ordinary word is a key, a password, an email, an address, an account or a link. A
    detector can misread one word once; it must not follow you through every later text."""
    if kind in _WORD_KINDS and (dictionary_word(value) or small_word(value)):
        return False
    if kind in _WORD_KINDS and kind != "URL" and safe.file_path(value) or kind == "PERSON" and safe.product(value):
        return False
    if kind == "EMAIL":
        return re.search(r"[^\s@]@[^\s@]+\.[^\s@.]", value) is not None
    return kind != "URL" or _HOST.search(value) is not None


def remembered(vault: Vault, ph: str) -> bool:
    """What the vault holds under this placeholder is looked for in later text. It stays in the vault either way, so its
    placeholder is still restored. One you handed over (cloakroom give) is your decision. A copy derived from a known
    value (a hash, a part) has another shape than its kind; only an ordinary word is none."""
    kind, value = ph.split("_")[1], vault.by_placeholder.get(ph, "")
    if ph in vault.given:
        return True
    return not (kind in _WORD_KINDS and dictionary_word(value)) if ph in vault.derived else fits(kind, value)


def known_values(vault: Vault | None, always=()) -> dict[str, str]:
    """{value: kind} for the session's known secrets (vault values of the kinds above, not copies derived from one)
    and your exact always-mask values. Never logged."""
    out = {}
    if vault is not None:
        for ph, v in vault.by_placeholder.items():
            kind = ph.split("_")[1]
            if kind in SEED_KINDS and len(v) >= decode.KNOWN_MIN and ph not in vault.derived \
                    and not _APP_ID_VALUE.fullmatch(v) and not ACCOUNT_WORDS.fullmatch(v) and not stray_word(vault, ph) \
                    and remembered(vault, ph):
                out[v] = kind
    for entry, kind in always:
        if not entry.startswith("re:") and len(entry) >= decode.KNOWN_MIN:
            out.setdefault(entry, kind)
    return out


def plain_word(value: str) -> bool:
    """One lowercase word, which a detector can take for a password. A run of 16 letters is what an app password looks
    like, so no word that long."""
    return value.isalpha() and value.islower() and len(value) <= 15


def _ordinary(value: str) -> bool:
    return plain_word(value[:1].lower() + value[1:])


def stray_word(vault: Vault, ph: str) -> bool:
    """A remembered key or password that is one ordinary word, lowercase or with a first capital: most likely a word
    of a sentence taken for one. It is masked where a detector finds it, but looked for in later text only where more
    is attached to it (attached). One you handed over (cloakroom give) is your decision."""
    return ph.split("_")[1] in ("SECRET", "PASSWORD") and _ordinary(vault.by_placeholder.get(ph, "")) and ph not in vault.given


_BESIDE = r"""[^\s/.,:;"'`()\[\]{}<>]*"""  # what stands directly beside a word, up to a space, a quote or a path's end


def attached(text: str, a: int, b: int) -> bool:
    """A digit, a capital or a symbol stands directly beside the word at text[a:b], so it may be part of a password.
    Punctuation, Markdown's stars and a hyphenated lowercase word don't count."""
    sides = re.search(_BESIDE + r"\Z", text[max(0, a - 200):a]).group(), re.match(_BESIDE, text[b:b + 200]).group()
    left = [re.sub("[-_]", "", s) for s in (sides[0].strip("*—–…“”‘’"), sides[1].strip("!?*—–…“”‘’"))]
    return not all(not s or s.isalpha() and s.islower() for s in left)


def _stray(text: str, vault: Vault) -> list[rules.Finding]:
    """Remembered ordinary words with more attached to them."""
    return [rules.Finding(m.start(), m.end(), ph.split("_")[1], "known", keyed=True)
            for ph, v in vault.by_placeholder.items() if len(v) >= decode.KNOWN_MIN and stray_word(vault, ph) and remembered(vault, ph)
            for m in re.finditer(re.escape(v), text) if attached(text, m.start(), m.end())]


# module.call( or some_call(argument), and Optional[str]) or its like
_CODE_SHAPE = re.compile(r"(?:(?:[A-Za-z_]\w*\.){1,3}[A-Za-z_]\w*|[A-Za-z]+(?:_[a-z]+)+)\((?:[rbfu]?|[\w.,=]*\)+:?)|"
                         r"(?:Optional|Union|List|Dict|Set|Tuple|Sequence|Iterable|Callable|Type|list|dict|set|tuple|type)"
                         r"\[[\w.,|\[\]]+\]\)*:?")


# one name in it: lowercase, with a short number at its end or after a first b (sha256, b64decode), or camelCase in parts of
# three letters or more. None as long as an app password (16 letters).
_CODE_NAME = re.compile(r"(?=[^\W\d]{1,15}(?![^\W\d]))(?:[a-z]{2,}|[A-Z]?[a-z]{2,}(?:[A-Z][a-z]{2,})+|[A-Z][a-z]{2,})\d{0,3}|"
                        r"b\d\d[a-z]{3,12}|\d{1,3}")


def code_fragment(vault: Vault, ph: str) -> bool:
    """A remembered piece of code taken for a key: "re.compile(r", "load_token(path)". Its shape is a call or a type and
    its names are words. A key in random characters is not, nor one with anything after the call. One you handed over
    (cloakroom give) is your decision."""
    v = vault.by_placeholder.get(ph, "")
    if ph in vault.given or len(v) > 80 or not _CODE_SHAPE.fullmatch(v):
        return False
    return all(_CODE_NAME.fullmatch(name) for name in re.findall(r"[^\W_]+", re.sub(r"\([rbfu]$", "", v)))


_SENTENCE = re.compile(r"[ \t]+[a-z]+\b(?=[^\n]*\b(?:a|an|and|are|as|at|by|for|from|in|is|it|its|not|of|on|once|or|that|the|then|"
                       r"this|to|was|when|which|will|with)\b)")


def in_sentence(text: str, a: int, b: int) -> bool:
    """What stands at text[a:b] follows a colon and a sentence goes on after it ("the token: X reads it once"), so it
    isn't a config line, which ends or has a comment there."""
    return bool(re.search(r":[ \t]+$", text[max(0, a - 4):a]) and _SENTENCE.match(text, b))


def _no_part(local: str) -> bool:
    """The part of a known email before the @ says nothing on its own: your own login name, or an ordinary word."""
    return _own_username(local) or dictionary_word(local)


def _known(text: str, known: dict) -> list[rules.Finding]:
    """A known secret seen again: plain keeps its placeholder; an encoded, hashed or partial copy keeps the kind but
    gets a placeholder of its own (source known-<how>), so restoring it puts that exact text back. Keyed, so they win
    overlaps."""
    return [rules.Finding(a, b, known[v], "known" if how == "plain" else "known-" + how.split("-")[0].lower(),
                          keyed=True)
            for a, b, v, how in decode.find_known(text, known) + decode.find_parts(text, known, _no_part)]


def _logged(text: str, files: dict) -> list[rules.Finding]:
    """Values the file log says Cloakroom restored into files this output may come from (filelog.known): exact
    matches, keyed, so they are masked even where detection would miss them."""
    out = []
    for v, kind in files.items():
        i = text.find(v) if fits(kind, v) else -1
        while i >= 0:
            out.append(rules.Finding(i, i + len(v), kind, "file-log", keyed=True))
            i = text.find(v, i + len(v))
    return out


# The browser tools a browser_batch step names in its "name" field (Claude in Chrome and the desktop app's own
# browser). The model reads "name": "computer" as a person, and then the wait's duration beside it as that person's
# date, so a batch of plain steps was stopped where the same calls one by one went through.
BROWSER_TOOLS = {"computer", "navigate", "find", "form_input", "get_page_text", "read_page", "javascript_tool",
                 "read_console_messages", "read_network_requests", "resize_window", "gif_creator", "upload_image",
                 "file_upload", "tabs_context", "tabs_context_mcp", "tabs_create", "tabs_create_mcp", "tabs_close",
                 "tabs_close_mcp", "tabs_select"}
BROWSER_ACTIONS = {"left_click", "right_click", "double_click", "triple_click", "left_click_drag", "type", "key", "screenshot",
                   "wait", "scroll", "scroll_to", "zoom", "hover"}
KEY_NAMES = {"Return", "Enter", "Escape", "Tab", "Backspace", "Delete", "Space", "Home", "End", "PageUp", "PageDown", "ArrowUp",
             "ArrowDown", "ArrowLeft", "ArrowRight"}
_STEP_FIELDS = {"name": BROWSER_TOOLS, "action": BROWSER_ACTIONS, "text": KEY_NAMES}
_STEP_FIELD = re.compile(r'"(name|action|text)":[ \t]*"$')


def _tool_name(text: str, start: int, end: int) -> bool:
    """Whether text[start:end] is a browser tool's own word, as the whole value of its field: the tool ("name"), what it does
    ("action") or the key it presses ("text")."""
    field = _STEP_FIELD.search(text, max(0, start - 14), start)
    return bool(field) and text[start:end] in _STEP_FIELDS[field.group(1)] and text[end:end + 1] == '"'


class _Where:
    """What the checks below need to know about the text around a finding."""

    def __init__(self, text: str, found: list[rules.Finding], commits=(), roots=()):
        self.text = text
        self.roots = roots  # the working folders, for the owner of their git remotes (_own_repo)
        self.commits = commits  # short hashes git confirmed as commits (gitcheck.commit_hashes)
        self.ui = _ui_strings(text)
        self.ui_starts = [a for a, _ in self.ui]
        self._found, self._people = found, None

    def people(self) -> list[tuple[int, int]]:
        """Where the people in the text are, worked out at the first model date."""
        if self._people is None:
            self._people = [(n.start, n.end) for n in self._found
                            if n.kind == "PERSON" and not _own_account(n.value(self.text))
                            and not _tool_name(self.text, n.start, n.end)]
        return self._people


# Why a finding is safe where it stands, when its value alone doesn't say so. Each takes the finding and its
# surroundings and gives the reason, or nothing. _CONTEXT_CHECKS is their order: the first reason found is the one
# reported.

def _plain_date(f: rules.Finding, w: _Where):
    if f.kind == "DATE" and f.source.startswith("model:") and not _personal_date(w.text, f.start, f.end, w.people()):
        return "plain date (no birth, death or age words near it)"


def _own_name(f: rules.Finding, w: _Where):
    if (f.source == "home-dir-user" and _own_username(f.value(w.text))
            or f.kind == "PERSON" and _own_account(f.value(w.text))):
        return "your own username (already visible in the working folder)"


def _cut_short(f: rules.Finding, w: _Where):
    if f.kind in ("SECRET", "ACCOUNT") and not f.keyed and safe.ELLIPSIS.match(w.text, f.end) \
            and safe.reason(f.value(w.text) + "...", f.kind, f.keyed):
        return "cut short with ... (a placeholder, not a key)"  # "sk-...your-key-here...": the span stops at "sk-"


def _spec_number(f: rules.Finding, w: _Where):
    if f.kind == "ACCOUNT" and _STANDARD.search(w.text, max(0, f.start - 12), f.start) \
            and re.fullmatch(r"\d{1,5}(?:[-:]\d{1,4})?", f.value(w.text).strip()):
        return "standard or spec number (RFC 5737, ISO 27001)"


def _xaml_name(f: rules.Finding, w: _Where):
    if f.kind == "PERSON" and _XAML_NAME.search(w.text, max(0, f.start - 8), f.start):
        return "XAML resource name"


def _ui_text(f: rules.Finding, w: _Where):
    if f.kind in ("SECRET", "PERSON") and _covered(w.ui, w.ui_starts, f.start, f.end):
        return "UI text under a message or label key"


def _constant_number(f: rules.Finding, w: _Where):
    if f.kind in ("ACCOUNT", "SECRET") and not f.keyed and re.fullmatch(r"\d{1,6}", f.value(w.text)):
        c = _CONSTANT.search(w.text, max(0, f.start - 80), f.start)
        if c and not _SECRET_IN_NAME.search(c.group(1)):
            return "number given to a code constant"


def _gpg_id(f: rules.Finding, w: _Where):
    if f.kind in ("ACCOUNT", "SECRET") and not f.keyed \
            and re.fullmatch(r"[0-9A-Fa-f]{8}|[0-9A-Fa-f]{16}", f.value(w.text)) \
            and _GPG_ID.search(w.text, max(0, f.start - 40), f.start):
        return "GPG key id (public)"


def _test_card(f: rules.Finding, w: _Where):
    if f.kind in ("CARD", "ACCOUNT") and _digit_run(w.text, f) in safe.TEST_CARDS:
        return "published test card"


def _part_of_a_word(f: rules.Finding, w: _Where):
    """A PERSON finding that is part of a longer word: judged as that whole word."""
    if f.kind == "PERSON":
        a, b = f.start, f.end
        while a > 0 and w.text[a - 1].isalpha():
            a -= 1
        while b < len(w.text) and w.text[b].isalpha():
            b += 1
        if (a, b) != (f.start, f.end):
            return safe.reason(w.text[a:b], f.kind, f.keyed)


# a browser tool's tab number: "tabId":1893274651, tabId 1893274651, Tab ID: 1893274651, "tabGroupId": ...,
# "selectedTabId":1893274651, and the browser tools' own messages "Closed tab 1893274651." and "Opened in tab ..."
_TAB_ID = re.compile(r"""(?i)(?:(?<![A-Za-z0-9])|(?<=selected))tab(?:[_ ]?group)?[_ ]?id\\*["']?[ \t]*[:=]?[ \t]*\\*["']?$"""
                     r"""|(?<![A-Za-z0-9])(?:closed|opened in) tab[ \t]+$""")


# "the executor reads", "each planner", "an orchestrator's": a lower-case word the same text uses right after an
# article or a determiner is a common noun there, not a name ("maria writes", never "the maria").
_DETERMINER = r"(?i:the|a|an|each|every|any|another|this|that|our|your|their|its)"


def common_noun(word: str, text: str) -> bool:
    """Whether word, one lower-case word of six letters or more, is used in text as a common noun: right after an
    article or a determiner somewhere in it ("the planner", "each planners"). The model's first reading of a word
    in an owner's slot ("owner: planner") is a person's name."""
    w = word.strip()
    if not re.fullmatch(r"[a-z]{6,}", w):
        return False
    stem = w[:-1] if w.endswith("s") else w
    return bool(re.search(rf"(?<![\w-]){_DETERMINER}\s+{stem}s?(?![\w-])", text))


def _browser_tool(f: rules.Finding, w: _Where):
    if f.kind == "PERSON" and f.source.startswith("model:") and _tool_name(w.text, f.start, f.end):
        return "a browser tool's own word in a browser_batch step"


def _common_noun(f: rules.Finding, w: _Where):
    if f.kind == "PERSON" and f.source.startswith("model:") and common_noun(f.value(w.text), w.text):
        return "a word the text uses as a common noun (after the, a, each...), not a name"


def _tab_number(f: rules.Finding, w: _Where):
    """The browser tools take the number itself, so a placeholder there stops them. Browsers count tabs below 2^31."""
    value = f.value(w.text)
    if f.source.startswith("model:") and re.fullmatch(r"[0-9]{1,10}", value) and int(value) < 2 ** 31 \
            and _TAB_ID.search(w.text, max(0, f.start - 24), f.start):
        return "browser tab number"


_GIT_TIME = re.compile(r"(?<![\w.+-])[12]\d{9} [+-](?:0\d|1[0-4])[0-5]\d(?!\d)")


def _git_time(f: rules.Finding, w: _Where):
    """A time as git stores it, "1735500000 -0500": seconds since 1970 and the time zone, in a reflog or a raw log."""
    if f.kind in ("ACCOUNT", "DATE", "PHONE") and f.source.startswith("model:") \
            and any(m.start() <= f.start and f.end <= m.end() for m in _GIT_TIME.finditer(w.text, max(0, f.start - 20), f.end + 8)):
        return "a time in git's own form"


_MARKER = re.compile(r"(?<![\w:.@+-])[a-z][a-z_]{2,30}:(1\d{9})_\d{1,6}(?=_?\.[0-9a-f]{8}-)")


def _page_marker(f: rules.Finding, w: _Where):
    """The clock time inside a page marker an app hands out, "notes:1712345678_104233_.<id>": seconds since 1970, of about now."""
    if f.kind in ("ACCOUNT", "DATE", "PHONE") and f.source.startswith("model:") \
            and any(m.start() <= f.start and f.end <= m.end() and abs(int(m[1]) - time.time()) < 2 * 365 * 86400
                    for m in _MARKER.finditer(w.text, max(0, f.start - 40), f.end + 48)):
        return "the time in a page marker"


_CLICK_AT = re.compile(r'"(?:start_)?coordinate"\s*:\s*\[\s*\d{1,5}\s*,\s*\d{1,5}\s*\]')


def _click_place(f: rules.Finding, w: _Where):
    if f.source.startswith("model:") and any(m.start() <= f.start and f.end <= m.end()
                                             for m in _CLICK_AT.finditer(w.text, max(0, f.start - 40), f.end + 20)):
        return "where a browser tool clicks"


# a browser call's own numbers, one field after the other: "tabId": 1203948571, "coordinate": [512, 304]
_BROWSER_FIELDS = re.compile(r'(?:"(?:tabId|tabGroupId|selectedTabId|coordinate|start_coordinate|region|scroll_amount|duration|repeat|width|height)"'
                             r'\s*:\s*(?:\d{1,10}|\[\s*\d{1,5}(?:\s*,\s*\d{1,5}){1,3}\s*\])(?=\s*[,}])[\s,}]*){2,}')


def _browser_numbers(f: rules.Finding, w: _Where):
    """The model reads the tab's number and the place of a click beside it as one street address."""
    if f.source.startswith("model:"):
        for m in _BROWSER_FIELDS.finditer(w.text, max(0, f.start - 200), f.end + 200):
            if m.start() <= f.start and f.end <= m.end() and all(int(n) < 2 ** 31 for n in re.findall(r"\d+", m.group())):
                return "a browser call's own numbers (the tab, the place of a click)"


_AT = re.compile(r"(?i)@|%40|&#64;|\\u0040|\bat\b")


def _no_at(f: rules.Finding, w: _Where):
    """An email address has an @ (or an "at" written for it), in it or right beside it where the model cut it short."""
    if f.kind == "EMAIL" and f.source.startswith("model:") and not _AT.search(w.text[max(0, f.start - 1):f.end + 1]):
        return "no email address (it has no @)"


_SEARCHED = re.compile(r"(?i)(?<![\w.-])(?:from|to|site):(?:[a-z0-9-]+\.)+[a-z]{2,24}(?![\w@/:-]|\.\w)")


def _search_site(f: rules.Finding, w: _Where):
    if f.kind in ("EMAIL", "URL") and f.source.startswith("model:") and any(
            m.start() <= f.start and f.end <= m.end() for m in _SEARCHED.finditer(w.text, max(0, f.start - 80), f.end + 80)):
        return "a site's name in a search (from:, to:, site:)"


def _own_repo(f: rules.Finding, w: _Where):
    """The owner of your repository's public git remote, alone or as owner/repo and owner/repo@branch: like your login name,
    the model sees it in the working folder. A long number in it is no part of a name, so that stays a finding."""
    if f.kind not in ("PERSON", "DATE", "EMAIL", "URL", "ACCOUNT") or not f.source.startswith("model:") or not w.roots:
        return None
    from .gitcheck import repo_owners
    for owner in repo_owners(w.roots):
        rx = re.compile(rf"(?i)(?<![\w.-]){re.escape(owner)}(?:/[a-z][\w.-]{{0,80}}(?:@[a-z][\w./-]{{0,80}})?)?(?![\w@-]|\.\w)")
        if any(m.start() <= f.start and f.end <= m.end() and not re.search(r"\d{6}", m.group())
               for m in rx.finditer(w.text, max(0, f.start - 180), f.end + 180)):
            return "your own repository on a public git host"


def _commit_hash(f: rules.Finding, w: _Where):
    if w.commits and f.source.startswith("model:") \
            and all(h in w.commits for h in re.split(r"\.{2,3}", f.value(w.text))):  # old..new in git push
        return "commit hash (git knows it)"


# a line git prints with a public repository's address: "origin<tab>... (fetch)", "To ...", "From ...", "remote:   ...".
# A tool call is checked as one line of JSON, so this never clears an address on its way out (a name or number can sit
# in a branch or repository name).
_GIT_LINE = re.compile(r"(To |From |remote:[ \t]+|[\w./-]+\t)(" + safe.PUBLIC_REPO + r")(?: \((?:fetch|push)\))?\s*")


def _public_repo(f: rules.Finding, w: _Where):
    """A model URL finding in such a line, on the address or a part of it ("github.com:acme"), or a PERSON finding on
    the owner or repository (not on a branch name). A URL finding may start at the usual remote names; another word
    in front of the address is not git's for certain, so it stays masked."""
    if f.kind in ("URL", "PERSON") and f.source.startswith("model:"):
        a = w.text.rfind("\n", 0, f.start) + 1
        b = w.text.find("\n", f.start)
        m = _GIT_LINE.fullmatch(w.text, a, len(w.text) if b < 0 else b)
        if m and f.end <= (m.end() if f.kind == "URL" else m.end("repo")) and (
                f.start >= m.start(2) or f.kind == "URL" and m.group(1) in ("origin\t", "upstream\t")):
            return "public git remote"


def _app_id(f: rules.Finding, w: _Where):
    """A finding on an id of the Claude app or a part of it, whatever kind it was taken for. One that runs on past the
    id stays."""
    a = _trimmed(w.text, f.start, f.end)
    if any(m.start() <= a and f.end <= m.end() for m in _APP_ID.finditer(w.text, max(0, a - 60), f.end + 60)) \
            or app_task_id(w.text, a, f.end):
        return "an id of the Claude app (a session, a tool call or a background task)"


# a field that holds only the app's own handle: "session_id": "@parent", "task_id": "b1x2c3d4e", "ref": "ref_12"
_HANDLE = re.compile(rf'"(?:session_id|task_id|ref)"\s*:\s*"(?:@[a-z]{{2,12}}|ref_\d{{1,6}}|{_TASK_ID})"')


def _app_handle(f: rules.Finding, w: _Where):
    if f.source.startswith("model:") and any(m.start() <= f.start and f.end <= m.end()
                                             for m in _HANDLE.finditer(w.text, max(0, f.start - 40), f.end + 20)):
        return "a handle of the Claude app or of a browser tool"


def _bare_site(f: rules.Finding, w: _Where):
    """A site's front page that the browser check lets open too: nothing stands behind the name."""
    if f.kind == "URL" and f.source.startswith("model:"):
        from .egress import _plain_page
        return "a well-known site's plain page" if _plain_page(f.value(w.text)) == [] else None


_STAMP = re.compile(r"(20\d\d)-\d\d-\d\d[T ]\d\d:\d\d(?::\d\d)?")


def _time_stamp(f: rules.Finding, w: _Where):
    """A day of this or last year with a clock time is when something happened, not when somebody was born."""
    m = _STAMP.fullmatch(f.value(w.text)) if f.kind == "DATE" and f.source.startswith("model:") else None
    if m and int(m[1]) >= safe._this_year() - 1 and not _PERSONAL_DATE.search(w.text, max(0, f.start - 60), f.end + 30):
        return "a recent time stamp"


def _account_words(f: rules.Finding, w: _Where):
    """The words for an account number, before the number or without one."""
    if f.kind == "ACCOUNT" and ACCOUNT_WORDS.fullmatch(f.value(w.text)):
        return "the words for an account number"


def _code_call(f: rules.Finding, w: _Where):
    """What follows a secret-like name in code, NAME = module.call( with a quote or the line's end next: the finding
    is the call itself. A key inside its quotes is a finding of its own."""
    if (f.source == "keyed-secret" and w.text[f.end:f.end + 1] in ('"', "'", "\n")
            and re.fullmatch(r"(?:[A-Za-z_]\w{0,30}\.){1,3}[A-Za-z_]\w{0,30}\([rbfu]?", f.value(w.text))):
        return "a function call in code"


_CONTEXT_CHECKS = (_plain_date, _own_name, _cut_short, _spec_number, _xaml_name, _ui_text, _constant_number, _gpg_id,
                   _test_card, _part_of_a_word, _browser_tool, _common_noun, _tab_number, _commit_hash, _public_repo,
                   _git_time, _click_place, _browser_numbers, _no_at, _search_site, _own_repo,
                   _code_call, _app_id, _app_handle, _bare_site, _time_stamp, _page_marker, _account_words)


_NUMBER_PLACES = (_tab_number, _git_time, _own_repo)


def _seen_but_safe(f: rules.Finding, w: _Where) -> str | None:
    """A copy of an account number seen before, where the text says it is none (a tab's number, a git time). The model takes
    such a number for an account once, and it followed you through the whole session."""
    if f.source != "known" or f.kind != "ACCOUNT":
        return None
    g = rules.Finding(f.start, f.end, f.kind, "model:seen")
    return next((why for why in (check(g, w) for check in _NUMBER_PLACES) if why), None)


def safe_here(value: str, kind: str, text: str, roots=()) -> bool:
    """Every copy of a remembered value in this text is safe where it stands (_seen_but_safe)."""
    where = _Where(text, [], roots=roots) if kind == "ACCOUNT" and value in text else None
    return where is not None and all(_seen_but_safe(rules.Finding(m.start(), m.end(), kind, "known"), where)
                                     for m in re.finditer(re.escape(value), text))


def _why_safe(f: rules.Finding, w: _Where, allow) -> str | None:
    """The reason a finding is not masked: on your allowlist, safe by its value (safe.reason), or safe where it
    stands (the checks above, in their order). Nothing when it is to be masked."""
    value = f.value(w.text)
    judged = keypieces.as_judged(value) if f.source == "private-key" else value
    why = "on your allowlist" if _allowed(value, allow) else safe.reason(judged, f.kind, f.keyed)
    for check in () if why else _CONTEXT_CHECKS:
        why = check(f, w)
        if why:
            break
    return why


def detect(text: str, mode: str = "full", allow=(), always=(), ocr: bool = False,
           known: dict | None = None, files: dict | None = None, commits=(),
           stray=(), roots=()) -> tuple[list[rules.Finding], list[tuple]]:
    """Findings to mask, and findings skipped as safe (with the reason). ocr: the text came from OCR.
    known: {value: kind} of secrets already seen, matched plain and encoded (known_values).
    files: {value: kind} from the file log, matched plain. commits: short hashes git confirmed as commits.
    roots: the working folders (_own_repo)."""
    if mode not in ("full", "rules"):
        raise ValueError("mode must be 'full' or 'rules'")
    found = rules.scan(text)
    if mode == "full":
        found += model_findings(text)
    own = [m.span() for m in rules.OWN_PLACEHOLDER.finditer(text)]
    own_starts = [a for a, _ in own]
    keep, skipped = [], []
    where = _Where(text, found, commits, roots)
    rule_verdict: dict = {}  # (start, end) -> (rule kind, skip reason or None); rules come before the model in found
    for f in _logged(text, files or {}) + found + _always(text, always) + _known(text, known or {}) + list(stray):
        if _covered(own, own_starts, f.start, f.end):
            continue
        if f.source in ("your-rule", "file-log") or f.source.startswith("known"):  # no safe-value judgement
            if f.source == "known" and f.kind not in ("SECRET", "PASSWORD") and _app_id_copy(text, f.start, f.end):
                skipped.append((f.kind, f.source, "an id of the Claude app"))
                continue
            why = _seen_but_safe(f, where)
            (skipped.append((f.kind, f.source, why)) if why else keep.append(f))
            continue
        if f.source.startswith("model:") and (f.start, f.end) in rule_verdict:
            # Same span as a rule finding: judge it as the rule's kind, so whether a value is safe doesn't depend on
            # which detector's label wins (a 555-01xx phone the model calls an account number)
            kind, rule_why = rule_verdict[(f.start, f.end)]
            if rule_why:
                skipped.append((f.kind, f.source, rule_why))
                continue
            f = rules.Finding(f.start, f.end, kind, f.source, f.keyed)
        why = _why_safe(f, where, allow)
        if not f.source.startswith("model:"):
            rule_verdict.setdefault((f.start, f.end), (f.kind, why))
        (skipped.append((f.kind, f.source, why)) if why else keep.append(f))
    if ocr:
        keep += [rules.Finding(m.start(), m.end(), "ACCOUNT", "ocr-digits") for m in OCR_DIGITS.finditer(text)
                 if not _covered(own, own_starts, m.start(), m.end())]
    keep = _whole(_unmerge_runs(text, _drop_inner_words(text, keep)))  # before _repeats: it looks for each piece again
    spread = [f for f in keep if copied(f, text)]
    spread = [f for f in spread if f.source == "your-rule" or f.kind not in ("SECRET", "PASSWORD") or not _ordinary(f.value(text))
              or f.source != "known" and not in_sentence(text, f.start, f.end)]
    return _merge(_whole(keep + _repeats(text, spread))), skipped


def _drop_inner_words(text: str, keep: list[rules.Finding]) -> list[rules.Finding]:
    """An ordinary word seen before must not win over the longer finding it is a part of ("preferences!2024"): the rest
    of that password would stay readable."""
    if not any(f.source == "known" for f in keep):
        return keep
    others = sorted((f.start, f.end) for f in keep if f.source != "known")
    ends = list(accumulate((b for _, b in others), max))  # the furthest end of any finding up to this one

    def inner(f):
        before, here = bisect_left(others, (f.start,)), bisect_left(others, (f.start + 1,))
        return before and ends[before - 1] >= f.end or here and ends[here - 1] > f.end
    return [f for f in keep if not (f.source == "known" and plain_word(f.value(text)) and inner(f))]


def _unmerge_runs(text: str, keep: list[rules.Finding]) -> list[rules.Finding]:
    """A model ACCOUNT / SECRET span that runs over two or more kept rule findings ("415-820-4471 SSN 529-31-8846")
    would win the merge as the longest and hide the words between them under the wrong label. Drop it and keep the
    rule findings; a gap between them that holds a digit stays masked under the model's label, so nothing leaks."""
    by_rule = [f for f in keep if not f.source.startswith("model:")]
    out = []
    for f in keep:
        if not (f.source.startswith("model:") and f.kind in ("ACCOUNT", "SECRET")):
            out.append(f)
            continue
        inside = sorted((r for r in by_rule if f.start <= r.start and r.end <= f.end), key=lambda r: r.start)
        if len(inside) < 2:
            out.append(f)
            continue
        last = f.start
        for a, b in [(r.start, r.end) for r in inside] + [(f.end, f.end)]:
            if a > last and any(c.isdigit() for c in text[last:a]):
                g, h = last, a
                while g < h and (text[g].isspace() or text[g] in _EDGE_PUNCT):
                    g += 1
                while h > g and (text[h - 1].isspace() or text[h - 1] in _EDGE_PUNCT):
                    h -= 1
                out.append(rules.Finding(g, h, f.kind, f.source, f.keyed))
            last = max(last, b)
    return out


def _digit_run(text: str, f: rules.Finding) -> str:
    """Digits of the whole number around a finding, so a span cut short still matches a known value."""
    a, b = f.start, f.end
    while a > 0 and (text[a - 1].isdigit() or text[a - 1] in " -" and a > 1 and text[a - 2].isdigit()):
        a -= 1
    while b < len(text) and (text[b].isdigit() or text[b] in " -" and b + 1 < len(text) and text[b + 1].isdigit()):
        b += 1
    return re.sub(r"\D", "", text[a:b])


REPEAT_MIN = 4  # shorter values are left alone, to avoid masking common words
_REPEAT_SCANS = 4_000_000  # values x characters above which one pass over the text beats one search per value


def _longest_of(values: list[str], k: int = 0) -> str:
    """A pattern for what follows the first k characters of values (sorted, all different, the same up to k): at any
    position it matches the longest value that starts there. Shared starts are written once, so the text is read
    once however many values there are."""
    ends_here = len(values[0]) == k
    rest = values[1:] if ends_here else values
    branches, i = [], 0
    while i < len(rest):
        j = i
        while j + 1 < len(rest) and rest[j + 1][k] == rest[i][k]:
            j += 1
        first, last, same = rest[i], rest[j], k + 1  # sorted: what the first and last share, all between share
        while same < len(first) and same < len(last) and first[same] == last[same]:
            same += 1
        branches.append(re.escape(first[k:same]) + _longest_of(rest[i:j + 1], same))
        i = j + 1
    if not branches:
        return ""
    if len(branches) == 1 and not ends_here:
        return branches[0]
    return "(?:" + "|".join(branches) + ")" + ("?" if ends_here else "")


def _repeats(text: str, found: list[rules.Finding]) -> list[rules.Finding]:
    """Every other exact appearance of a value already judged sensitive (a username caught in one path
    still leaks where it repeats). Values under 4 characters are left alone to avoid masking common words."""
    wanted = {(f.value(text), f.kind) for f in found}
    wanted = [(v, k) for v, k in wanted if len(v) >= REPEAT_MIN]
    if len(wanted) * len(text) > _REPEAT_SCANS:
        try:
            return _repeats_one_pass(text, wanted)
        except (RecursionError, re.error, OverflowError):  # values nested too deep for one pattern
            pass
    return [rules.Finding(m.start(), m.end(), kind, "repeat")
            for value, kind in wanted for m in re.finditer(re.escape(value), text)]


def _repeats_one_pass(text: str, wanted: list[tuple[str, str]]) -> list[rules.Finding]:
    """_repeats for a customer list: thousands of values, each searched through the whole text, took seconds. Here
    the text is read once. Per value the same matches as one search each (left to right, not overlapping itself)."""
    kinds: dict[str, list[str]] = {}
    for value, kind in wanted:
        kinds.setdefault(value, []).append(kind)
    at_position = re.compile("(?=(" + _longest_of(sorted(kinds)) + "))")
    out, free, also = [], {}, {}  # free: where a value's next match may start; also: the values a value starts with
    for m in at_position.finditer(text):
        i, longest = m.start(), m.group(1)
        if longest not in also:
            also[longest] = [longest] + [longest[:n] for n in range(REPEAT_MIN, len(longest)) if longest[:n] in kinds]
        for value in also[longest]:
            if i >= free.get(value, 0):
                free[value] = i + len(value)
                out += [rules.Finding(i, i + len(value), kind, "repeat") for kind in kinds[value]]
    return out


def kinds_in(texts, vault: Vault | None, mode: str = "full", allow=(), always=()) -> set[str]:
    """The kinds of data found in any of the texts, each read alone. Nothing is stored."""
    known = known_values(vault, always)
    return {f.kind for t in texts for f in detect(t, mode, allow, always, known=known)[0]}


def fresh(text: str, mode: str = "full", allow=(), always=()) -> list[tuple[int, int, str, str]]:
    """(start, end, kind, source) for what the text itself shows, without anything remembered. Nothing is stored."""
    return [(f.start, f.end, f.kind, f.source) for f in detect(text, mode, allow, always)[0]]


def mask(text: str, vault: Vault | None = None, mode: str = "full", allow=(), always=(), ocr: bool = False,
         files: dict | None = None, commits=(), roots=()) -> Result:
    vault = vault if vault is not None else Vault()
    findings, skipped = detect(text, mode, allow, always, ocr, known_values(vault, always), files, commits,
                               _stray(text, vault), roots)
    out, last, masked = [], 0, []
    with vault.batch():  # one write of the session file for all of them (it was one per new value)
        for f in findings:
            ph = vault.placeholder(f.value(text), f.kind, derived=f.source.startswith("known-"))
            out += [text[last:f.start], ph]
            last = f.end
            masked.append((ph, f.kind, f.source))
    out.append(text[last:])
    return Result("".join(out), mode, masked, skipped)
