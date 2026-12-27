"""A private key that lost its BEGIN line: `tail key.pem`, a read that starts in the middle, or `sed 's/=.*/=<redacted>/' .env`, which
hides the first line of a key in quotes and prints the others. The rule for whole keys needs the BEGIN line; the local model misses most
of these lines. Three things give such a piece away: the END line after it, how the encoded key starts, or a value that was hidden, or
only named, right before it. A piece with none of them looks like any other base64 and stays readable (docs-LIMITS.md)."""
from __future__ import annotations

import re

_B64 = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/="
_TRAIL = " \t\r\"'`,;+$"  # what may follow a key line: quotes, "..." +, a CR, the $ of cat -A
_MAX = 200_000            # characters looked at before an END line; the longest real keys are far shorter
_WIDTHS = (64, 70, 76)    # how openssl, ssh-keygen and base64 / gpg break lines
_NL = re.compile(r"\n|\\{1,4}[nr]")
_TOKEN = re.compile(r"[A-Za-z0-9+/]+={0,2}|=[A-Za-z0-9+/]{4}")
_END = re.compile(r"-----END [A-Z ]{0,40}PRIVATE KEY(?: BLOCK)?-----")
_OTHER_END = re.compile(r"[^\n]{0,200}?(?:\s|\\{1,4}[nr]){0,10}[^\n]{0,200}?-----END (?![A-Z ]{0,40}PRIVATE KEY)")

# How an encoded private key starts: PKCS#8 (RSA, EC, Ed25519 and its kin, encrypted), PKCS#1, SEC 1, OpenSSH. A certificate, a public
# key and a signing request start with other bytes: no version number 0 or 1 followed by the key itself.
_START = re.compile(
    r"(?:MII[A-P][A-Za-z0-9+/]{2}IBADANBgkqhkiG9w0BAQEF|MII[A-P][A-Za-z0-9+/]{2}IBAAK[BC]|MI[GH][A-Za-z0-9+/]AgEAM[A-Za-z0-9+/]{2}GByqGSM49AgEG"
    r"|M[C-H][A-Za-z0-9+/]CAQAwBQYDK2V|MII[A-P][A-Za-z0-9+/]{4}BgkqhkiG9w0BBQ0|MI[GH][A-Za-z0-9+/]M[A-Za-z0-9+/]{2}GCSqGSIb3DQEFD"
    r"|MII[A-P][A-Za-z0-9+/]{2}IBADCC[A-Za-z0-9+/]{3}GByqGSM49AgE|MHcCAQEEI|MIGkAgEBBD[A-D]|MIH[A-Za-z0-9+/]AgEBBE[I-L]"
    r"|b3BlbnNzaC1rZXktdjEA)[A-Za-z0-9+/]*={0,2}")
_INSIDE = set(_B64 + "_.-")  # a start in the middle of a longer run is chance
# before a key line: a line number, a file name and number (grep -n), a container's name or a time (logs)
_PREFIX = r"(?:[ \t]*\d{1,7}[ \t:|>-]+|[^\s\"'=]{0,200}[:|>-]|[^\n]{0,60}\|[ \t]+|\d{4}-\d\d-\d\dT\S{1,40}[ \t]+)?"
# <redacted>, [hidden], ***, xxxx: what stands where somebody hid a value
_MARK = (r"(?:[<\[({]{1,2}[ \t]*(?i:redacted|hidden|masked|removed|secret|private|omitted|filtered|censored|\*+|x+|\.+)"
         r"[^\n<>\[\](){}]{0,30}[>\])}]{1,2}|\*{3,}|(?i:x{4,}|redacted|hidden|masked)|\u2022{3,}|\.{3})[\"']?")
_HIDDEN = re.compile(r"[:=][ \t]*[\"']?" + _MARK + r"[ \t\r]*(?=\n)")
_NAME = re.compile(r"[\w.-]{1,80}(?=[\"']?[ \t]*$)")  # what stands before the = or the :
# the last key line when `sed` cut it at its own "=": Ab3d=<redacted>
_LAST_HIDDEN = re.compile(r"[ \t\r\"'`,;+$]*(?:\s|\\{1,4}[nr]){1,40}" + _PREFIX + r"([A-Za-z0-9+/]+)=" + _MARK + r"(?=[ \t\r]*(?:\n|$))")
_HIDDEN_TAIL = re.compile(r"(?<=[A-Za-z0-9+/])=" + _MARK + r"$")
_LABEL = re.compile(  # PRIVATE_KEY="MII..., private_key: |
    r"(?:[Pp](?i:rivate)|[Ss](?i:ecret|igning))(?i:[_-]?key(?:[_.-][\w.-]{0,40})?)[\"']?[ \t]*[:=][ \t]*"
    r"(?:[|>][+-]?[ \t]*\r?\n[ \t]*|[\"'`]{0,3}(?:\r?\n[ \t]*|\\{1,4}n)?)(?=[A-Za-z0-9+/]{64})")
_NOT_PRIVATE = re.compile(r"(?i)cert|public|pub(?![a-z])|(?<![a-z])(?:ca|crt|chain|csr)(?![a-z])")
_NEXT = re.compile(r"[ \t\r\"'`,;+$]*(?:\s|\\{1,4}[nr]){1,40}[ \t\"'`]*" + _PREFIX + r"([A-Za-z0-9+/]+={0,2}|=[A-Za-z0-9+/]{4})"
                   r"(?=[ \t\r\"'`,;+$]*(?:\n|\\|$)|[ \t])")


def _mixed(token: str) -> bool:
    """Upper case, lower case and a digit: a cut-off key line, not a path or a word (/etc/ssl/private/key has only letters)."""
    return any(c.isupper() for c in token) and any(c.islower() for c in token) and any(c.isdigit() for c in token)


def as_judged(value: str) -> str:
    """A private key for the check that lets examples through: without what looks like one by accident. `sed` writes <redacted> at the
    "=" of the last line, and four x in a row turn up in about one of a thousand random keys. A longer row of x is an example."""
    value = re.sub(r"(?<=[A-Za-z0-9+/])=" + _MARK, "", value)
    return re.sub(r"[A-Za-z0-9+/]{40,}", lambda m: re.sub(r"(?<![xX])[xX]{4,5}(?![xX])", "", m[0]), value)


def _before_end(text: str, low: int, end: int, close: int) -> tuple[int, int] | None:
    """The key lines right before the END line at end..close, with that line; None: none there. Not looked at before `low`. When `sed` cut
    the last line, up to there only: "=<redacted>" in the value would make every other "=<redacted>" look like a copy of the key."""
    breaks = [low] + [p for m in _NL.finditer(text, low, end) for p in m.span()] + [end]
    lines = [(breaks[i], breaks[i + 1]) for i in range(0, len(breaks), 2)]
    first, last, width, total, blank = None, True, 0, 0, 0
    for n, (a, b) in enumerate(reversed(lines)):
        line = text[a:b].rstrip(_TRAIL)
        if last and (cut_off := _HIDDEN_TAIL.search(line, max(0, len(line) - 60))):
            line, close = line[:cut_off.start()], a + cut_off.start()
        if not line.strip():
            blank += 1
            if blank > 10:
                break
            continue
        head = line.rstrip(_B64)
        m = _TOKEN.fullmatch(line, len(head)) if len(head) < len(line) else None
        if not m:  # "KEY=abc": the part after the last "=" that isn't padding
            cut = line.rstrip("=").rfind("=", len(head)) + 1
            m = _TOKEN.fullmatch(line, cut) if cut and cut < len(line) else None
        if n == 0 and (not m or not (len(m[0]) >= 16 or re.search(r"[A-Za-z0-9+/]{16,}[ \t]+$", line[:m.start()]))):
            if b - a > 200:
                break
            continue  # what stands before "-----END" on its own line: a line number, a file name, a quote
        if not m:
            break
        start, size = m.start(), len(m[0])
        while True:  # key lines joined by spaces
            joined = re.search(r"(?<![^\s\"'=:|>-])[A-Za-z0-9+/]{16,}[ \t]+$", line[max(0, start - 200):start])
            if not joined:
                break
            size = max(size, len(joined[0].rstrip()))
            start -= len(joined[0])
        lead = line[:start].strip(" \t\"'`")
        if lead and (len(lead) > 200 or line[start - 1] not in " \t:|>-\"'`=" or not (last or size >= 40)):
            break
        if not last:
            if size < 16 or width and size > width or size < 40 and not _mixed(m[0]):
                break
        first, total = a + start, total + size
        if "=" in lead or not last and width and size < width:
            break  # the label it stands after, or a first line that was cut off
        if not last:
            width = size
        last, blank = last and m[0].startswith("="), 0  # the short checksum line of a PGP block: the last line comes before it
    return (first, close) if first is not None and total >= 16 else None


def _onward(text: str, pos: int, width: int) -> int:
    """The end of the key lines that go on after `pos`: as long as the first one, and a shorter last one."""
    while True:
        cut_off = _LAST_HIDDEN.match(text, pos)  # the length of the whole line is a multiple of 4: a setting's name rarely fits
        if cut_off and len(cut_off[1]) < width and len(cut_off[1]) % 4 > 1 and (len(cut_off[1]) >= 16 or not cut_off[1].isupper()):
            return cut_off.end(1)
        m = _NEXT.match(text, pos)
        if not m or len(m[1]) > width:
            return pos
        if len(m[1]) < width and (width % 4 == 0 and len(m[1]) % 4 or m[1].isalpha() and m[1].islower()):
            return pos
        pos = m.end()
        if len(m[1]) < width:
            return pos


def _before(text: str, pos: int) -> str:
    """The part of a name that stands before pos: "public_" of public_secret_key."""
    return re.search(r"[\w.-]*$", text[max(0, pos - 60):pos])[0]


def spans(text: str) -> list[tuple[int, int]]:
    """The pieces of private keys without a BEGIN line in text, in order and apart from each other."""
    out, low = [], 0
    for m in _END.finditer(text):
        piece = _before_end(text, max(low, m.start() - _MAX), *m.span())
        if piece:
            out.append(piece)
        low = m.end()
    seen = 0  # lines already walked over are not walked over again: a long file of keys would take minutes
    for m in _START.finditer(text):
        if m.start() >= seen and text[max(0, m.start() - 1):m.start()] not in _INSIDE:
            seen = _onward(text, m.end(), len(m[0])) if len(m[0]) in _WIDTHS else m.end()
            out.append((m.start(), seen))
    for rx, hidden in ((_HIDDEN, True), (_LABEL, False)):
        seen = 0
        for m in rx.finditer(text):
            name = _NAME.search(text, max(0, m.start() - 90), m.start()) if hidden else m
            if m.end() < seen or not name or _NOT_PRIVATE.search(name[0]) or not hidden and _NOT_PRIVATE.search(_before(text, m.start())):
                continue
            first = _NEXT.match(text, m.end()) if hidden else _TOKEN.match(text, m.end())
            if not first or len(first[first.lastindex or 0]) not in _WIDTHS:
                continue
            token = first[first.lastindex or 0]
            seen = end = _onward(text, first.end(), len(token))
            if end == first.end() and (not hidden or re.fullmatch(r"[0-9a-fA-F]+", token)) or _OTHER_END.match(text, end):
                continue  # one line alone after a name is the keyed-secret rule's; a checksum; a certificate
            out.append((end - len(text[first.end() - len(token):end]), end))
    merged: list[tuple[int, int]] = []
    for a, b in sorted(out):
        if merged and a < merged[-1][1]:
            merged[-1] = (merged[-1][0], max(b, merged[-1][1]))
        else:
            merged.append((a, b))
    return merged
