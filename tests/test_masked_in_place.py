"""1.7.1: a known value that is spaced out, cut short or encoded in an output is masked where it stands. Before, the whole output was
withheld, and one harmless word taken for a key once cost every later output it stood in. No piece of a real value may stay
readable, in any of the forms. Every value is made up."""
import base64
import random
import re
import string

import pytest
from conftest import hidden

from cloakroom import config, decode, hook
from cloakroom.vault import Vault

R = random.Random(171)
KEYS = ["sk_" + "live_" + "".join(R.choices(string.ascii_letters + string.digits, k=28)) for _ in range(4)]
AROUND = "first line stays\nport 8080 is open\n", "\nlast line stays\n"


def output(text, command="cat x", session="s"):
    out = hook.handle("post", {"session_id": session, "cwd": ".", "tool_name": "Bash", "tool_input": {"command": command},
                               "tool_response": {"stdout": text}})
    return out["hookSpecificOutput"]["updatedToolOutput"]["stdout"] if out else text


def know(value, kind="SECRET"):
    return Vault(config.vault_path("s")).placeholder(value, kind)


def od(value):
    return "\n".join("%07o  " % i + "   ".join(value[i:i + 16]) for i in range(0, len(value), 16))


def xxd(value):
    raw = value.encode().hex()
    return "\n".join("%08x: " % (i // 2) + " ".join(raw[i:i + 32][j:j + 4] for j in range(0, 32, 4)) for i in range(0, len(raw), 32))


FORMS = {"letter by letter": " ".join, "one a line": "\n".join, "in two lines": lambda v: v[:18] + "\n" + v[18:],
         "the first part": lambda v: v[:22], "the last part": lambda v: v[-14:], "from the middle": lambda v: v[9:25],
         "base64": lambda v: base64.b64encode(("user:" + v).encode()).decode(), "od": od, "xxd": xxd}


def pieces_left(value, out):
    flat = decode.squeeze(re.sub(r"PII_[A-Z]+_\d+_[a-z2-7]{6}", "|", out))
    seen = [flat, *map(decode.squeeze, decode.views(out))]
    return [value[i:i + 10] for i in range(len(value) - 9) if any(value[i:i + 10] in s for s in seen)]


@pytest.mark.parametrize("form", FORMS)
@pytest.mark.parametrize("key", KEYS, ids=range(len(KEYS)))
def test_no_piece_of_a_known_key_stays_and_the_rest_does(key, form):
    know(key)
    out = output(AROUND[0] + FORMS[form](key) + AROUND[1])
    assert not pieces_left(key, out)
    assert "first line stays" in out and "port 8080 is open" in out and "last line stays" in out


@pytest.mark.parametrize("form", ["letter by letter", "one a line", "the first part", "base64"])
def test_what_was_masked_is_written_back_as_it_was(form):
    know(KEYS[0])
    text = FORMS[form](KEYS[0])
    vault_text = output(text)
    held = Vault(config.vault_path("s")).by_placeholder
    assert re.sub(r"PII_[A-Z]+_\d+_[a-z2-7]{6}", lambda m: held[m[0]], vault_text) == text


def test_a_key_over_several_encoded_runs_is_masked():
    know(KEYS[1])
    runs = "\n".join(base64.b64encode(KEYS[1][i:i + 12].encode()).decode() for i in range(0, 36, 12))
    assert not pieces_left(KEYS[1], output(AROUND[0] + runs + AROUND[1]))


def test_a_reversed_key_stays_hidden():
    know(KEYS[2])
    out = output(AROUND[0] + KEYS[2][::-1] + AROUND[1], command="rev key.txt")
    assert hidden(out) and KEYS[2][::-1] not in out


def test_code_taken_for_a_key_once_costs_only_itself():
    """What happened on 2026-12-31: a phrase in a program was taken for a key, and every later file with it was withheld."""
    know("own_token_of_the_day")
    out = output("def first():\n    return own_token_of_the_day()\n\ndef second():\n    return 2\n")
    assert "withheld" not in out and "def second():\n    return 2" in out


@pytest.mark.parametrize("prefix", ["%d:", "keys/old.pem:%d:", "keys/old.pem-%d-"])
@pytest.mark.parametrize("cut", [0, 20, 40, 57])
@pytest.mark.parametrize("end", [False, True])
def test_the_last_line_of_a_cut_off_private_key_in_a_search(prefix, cut, end):
    """A short last line after a line number or a file name went through."""
    body = ["".join(R.choices(string.ascii_letters + string.digits + "+/", k=64)) for _ in range(12)]
    key = "\n".join(["-----BEGIN RSA PRIVATE " + "KEY-----", *body] + (["-----END RSA PRIVATE " + "KEY-----"] if end else []))
    out = output("\n".join(prefix % (n + 1) + line for n, line in enumerate(key[:len(key) - cut].split("\n"))).replace("%%", "%"))
    assert not any(piece for line in body for piece in pieces_left(line, out))


def test_the_file_name_in_a_search_is_no_piece_of_the_key():
    know("keys/old.pem:1:" + KEYS[0] + "\nkeys/old.pem:2:" + KEYS[1])
    assert output("see keys/old.pem:12: a comment\n") == "see keys/old.pem:12: a comment\n"
    assert not pieces_left(KEYS[1], output("a " + KEYS[1][4:30] + "\n"))
