"""1.7.0: a private key without its BEGIN line. `sed 's/=.*/=<redacted>/' .env` hides the first line of a key in quotes and prints the
others, and so do `tail` and a read that starts in the middle. Reported by Jvc0n (anthropics/claude-code#80153). Every value is made up."""
import random
import re
import string
import time

import pytest
from test_false_alarms_162 import model  # noqa: F401  (a fixture)
from test_label_overlap import ask, mode, output  # noqa: F401  (mode is a fixture)
from test_typed import clock  # noqa: F401  (a fixture)

from cloakroom import keypieces, rules

R = random.Random(23)
B64 = string.ascii_letters + string.digits + "+/"


def chars(n):
    return "".join(R.choice(B64) for _ in range(n))


BEGIN, END = "-----BEGIN " + "PRIVATE KEY-----", "-----END " + "PRIVATE KEY-----"
PKCS8 = "MIIEvQIBADANBgkqhkiG9w0BAQEFAASC"  # how every 2048-bit RSA key in this format starts; the rest is random
LINES = [chars(64) for _ in range(6)] + [chars(30) + "=="]
BODY = "\n".join(LINES)
STARTS = {"rsa pkcs8": PKCS8, "rsa pkcs1": "MIIEpAIBAAKCAQEA", "ec": "MIGHAgEAMBMGByqGSM49AgEGCCqGSM49AwEH", "ec sec1": "MHcCAQEEI",
          "ed25519": "MC4CAQAwBQYDK2VwBCIEI", "encrypted": "MIIFHDBOBgkqhkiG9w0BBQ0w", "openssh": "b3BlbnNzaC1rZXktdjEAAAAA"}


def sed(text):
    return re.sub(r"(?m)=.*", "=<redacted>", text)


def left(text, lines=LINES):
    return [line for line in lines if line.rstrip("=")[:16] in text or line.rstrip("=")[-16:] in text]


ENV = f'APP=demo\nNPM_TOKEN=\nKEY="{BEGIN}\n{BODY}\n{END}"\nLOG_LEVEL=info\nDEBUG=1\n'
NUMBERED = [f"{i:6}\t{line}" for i, line in enumerate([*LINES, END], 9)]
FOUND = {"the reported case": sed(ENV), "no END line either": sed(ENV).replace(END + '"\n', ""), "tail": f"{BODY}\n{END}\n",
         "tail -c": f"{chars(23)}\n{BODY}\n{END}\n", "cat -n": "\n".join(NUMBERED), "windows": f"{BODY}\n{END}".replace("\n", "\r\n"),
         "grep -n": "\n".join(f"certs/a.pem-{i}-{line}" for i, line in enumerate([*LINES, END], 9)),
         "one line": '"' + f"{BODY}\n{END}\n".replace("\n", "\\n") + '"', "spaces": f"{BODY} {END}".replace("\n", " "),
         "indented": f"  {BODY}\n{END}".replace("\n", "\n  "), "quote": f'{BODY}\n{END}"',
         "a diff": "-" + f"{BODY}\n{END}".replace("\n", "\n-"),
         "docker logs": "web-1  | " + f"{BODY}\n{END}".replace("\n", "\nweb-1  | "),
         "stars": f"SIGNING=***\n{BODY}\nLOG=1", "a label": f'PRIVATE_KEY="{BODY}"\nLOG=1',
         "yaml": "private_key: |\n  " + BODY.replace("\n", "\n  "),
         "pgp": f"{BODY}\n=Ab3d\n-----END PGP " + "PRIVATE KEY BLOCK-----"}


@pytest.mark.parametrize("text", FOUND.values(), ids=FOUND)
def test_a_key_without_its_first_line_is_masked(text, mode):  # noqa: F811
    masked = output(text)
    assert not left(masked)
    if masked.startswith("[Cloakroom withheld"):  # a file name inside the key: as with a whole key
        assert "certs/a.pem" in text
        return
    assert masked.count("PII_SECRET_") == 1


@pytest.mark.parametrize("start", STARTS.values(), ids=STARTS)
def test_how_a_key_starts_is_enough(start, mode):  # noqa: F811
    lines = [start + chars(64 - len(start)), *LINES[1:]]
    assert not left(output("\n".join(lines)), lines)
    assert not left(output("key: " + lines[0]), lines[:1])  # a short key on one line


def test_the_example_in_the_report(mode):  # noqa: F811
    masked = output(sed(f'A=1\nKEY="{BEGIN}\nMIIEfakefakefake\n{END}"\n'))
    assert "fakefake" not in masked and masked.startswith("A=<redacted>\nKEY=<redacted>\n")


def test_the_lines_around_it_stay():
    masked = output(sed(ENV))
    assert masked.startswith("APP=<redacted>\nNPM_TOKEN=<redacted>\nKEY=<redacted>\n")
    assert masked.endswith(f'=<redacted>\n{END}"\nLOG_LEVEL=<redacted>\nDEBUG=<redacted>\n')
    assert output(f"/etc/ssl/private/keys\n{BODY}\n{END}").startswith("/etc/ssl/private/keys\n")


def test_a_typed_one_stops_once(clock):  # noqa: F811
    text = f"why does this fail?\n{BODY}\n{END}"
    first = ask(text)
    assert first["decision"] == "block" and "a private key" in first["reason"] and not left(first["reason"])
    clock(30)
    assert "decision" not in ask(text)


def test_a_whole_key_is_no_example_because_of_what_sed_or_chance_put_in(mode):  # noqa: F811
    whole = f"{BEGIN}\n{BODY}\n{END}\n"
    assert not left(output(sed(whole))) and not left(output(whole.replace(LINES[2][20:24], "xXxx")), LINES[:2])
    example = f"{BEGIN}\n{'MIIE' + 'x' * 60}\n{'x' * 64}\n{END}\n"
    assert output(example, "another") == example


CERT, PUBLIC = (f"-----BEGIN {kind}-----\n{BODY}\n-----END {kind}-----" for kind in ("CERTIFICATE", "PUBLIC KEY"))
STAYS = {"certificate": CERT, "public key": PUBLIC, "end of a certificate": f"{BODY}\n-----END CERTIFICATE-----",
         "certificate in a hidden .env": sed(f'CHAIN="{CERT}"\nB=1'), "public key in a hidden .env": sed(f'KEY="{PUBLIC}"\nB=1'),
         "hidden certificate, no end": f"TLS_CERT=<redacted>\n{BODY}\nB=1", "public key after its name": f'public_key: "{BODY}"',
         "attachment": f"Content-Type: image/png\nContent-Transfer-Encoding: base64\n\n{BODY}\n", "bare base64": BODY,
         "lock file": "\n".join(f'      "integrity": "sha512-{chars(86)}==",' for _ in range(5)),
         "requirements": "\n".join(f"    --hash=sha256:{R.getrandbits(256):064x} \\" for _ in range(5)),
         "checksums": "\n".join(f"{R.getrandbits(256):064x}  file{i}" for i in range(5)),
         "checksum after a hidden key": f"KEY=<redacted>\n{R.getrandbits(256):064x}\nB=1", "words": f"it ends with\n{END}\nand that is all",
         "code": f'if "{END}" in text:\n    return find_the_private_key_block(text)', "a key and nothing in it": f"...\n{END}"}


@pytest.mark.parametrize("text", STAYS.values(), ids=STAYS)
def test_what_only_looks_like_it_is_no_key(text):
    assert not keypieces.spans(text)
    assert not any(f.source == "private-key" for f in rules.scan(text))


def test_long_inputs_do_not_take_long():
    row = LINES[0] + "\n"
    for text in (chars(1000) * 500, chars(1000) * 500 + END, row * 8000 + END, (END + "\n") * 15000, (END + " ") * 15000, " " * 500_000 + END,
                 ("Ab1" * 7 + " ") * 20000 + END, "KEY=<redacted>\n" * 25000, "*" * 250_000, "k=" * 200_000, "\\" * 250_000 + END,
                 (PKCS8 + "A" * 32 + "\n") * 5000, ("private_key: " + row) * 5000, "KEY=***\n" + "a:" * 150_000, "KEY=***\n" * 2 + "\n" * 250_000,
                 "private-" * 50_000, ("KEY=***\n" + row * 2 + "-----END CERTIFICATE-----\n") * 3000):
        began = time.perf_counter()
        keypieces.spans(text)
        assert time.perf_counter() - began < 2
