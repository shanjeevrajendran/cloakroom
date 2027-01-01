"""1.6.2: a piece of code once taken for a key ("re.compile(r") turns up in part, or over a line break, in most source
files. That is no hidden copy of a key, so it doesn't get an output withheld. A real key cut short, spaced out or encoded
still does, also one with brackets, dots or words in it. Every value is invented."""
import base64
import json

import pytest
from test_commit_check import KEY

from cloakroom import config, engine, hook
from cloakroom.vault import Vault

FRAGMENTS = ["re.compile(r", "re.compile(", "getpass.getpass(", "load_token(path)", "secrets.token_hex(16)", "base64.b64decode(",
             "hashlib.sha256(data)", "app.config.readSetting(", "Optional[str])", "Dict[str,Any]):"]
# not one of these is plainly code, so each counts as a key
REAL = [KEY, "correct-horse-battery-lantern", "Summer(2024)hiking", "hello(world)again", "quarry(lantern)", "Tr0ub4dor.x9Kp2(",
        "kXwQzP.vBnRtY(", "qX7.mP2vLs9(", "re.compile(Zk83Qw91Lx", f"load_token({KEY})", "load_token(48213377)", "os.read(aB3dE9xQ)",
        "Zebra[Kd92Lq]x", "Optional[x9Kp2Lm4]", "load_token(qmxtrovbakelwyzn)", "vault.read(QmXtRovBaKel)",
        "store.get(" + "lantern." * 10 + "quarry)", "vault.open(sesame)now", "vault.readQzKxWv(", "a.b.c.d.e.f.g(", "my.dog(r3x-77", "larkspur.quarry",
        "larkspur_quarry"]


def output(text, session="w"):
    out = hook.handle("post", {"session_id": session, "cwd": ".", "tool_name": "Bash", "tool_input": {"command": "cat a"},
                               "tool_response": {"stdout": text}})
    return ((out or {}).get("hookSpecificOutput") or {}).get("updatedToolOutput", {"stdout": text})["stdout"]


def withheld(text):
    return "withheld this output" in output(text)


def kept_back(text):
    """Withheld, or the piece is masked where it stands (test_masked_in_place.py checks that nothing of it is left)."""
    out = output(text)
    return "withheld" in out or "PII_" in out


def remember(value, kind="SECRET"):
    return Vault(config.vault_path("w")).placeholder(value, kind)


def hidden(value):
    """The value in the forms the check is for."""
    raw = value.encode()
    return {"spaced": " ".join(value), "over lines": value[:5] + "\n   " + value[5:], "first part": "it starts with " + value[:11],
            "last part": value[-11:] + " is the end", "middle": f"x{value[2:13]}x",
            "od -c": "".join(f"{i:07o}   " + "   ".join(value[i:i + 16]) + "\n" for i in range(0, len(value), 16)),
            "xxd": "".join(f"{i:08x}: " + " ".join(raw[i:i + 16].hex()[j:j + 4] for j in range(0, 32, 4)) + "\n" for i in range(0, len(raw), 16)),
            "base64": base64.b64encode(b"user:" + raw + b":end").decode()}


@pytest.mark.parametrize("kind", ["SECRET", "PASSWORD"])
@pytest.mark.parametrize("value", FRAGMENTS)
def test_a_code_fragment_does_not_get_an_output_withheld(value, kind):
    remember(value, kind)
    for name, text in hidden(value).items():
        assert not withheld(text), name


def test_source_code_comes_through_after_a_fragment_was_learned():
    remember("re.compile(r")
    text = "import re\nA = re.compile\nB = re.compile(\n    r'[a-z]+')\nC = [re.compile(x) for x in y]\n"
    assert output(text) == text


@pytest.mark.parametrize("value", REAL, ids=range(len(REAL)))
def test_a_real_key_in_pieces_spaced_out_or_encoded_is_still_withheld_or_masked(value):
    remember(value)
    for name, text in hidden(value).items():
        out = output(text)
        assert "withheld this output" in out or "PII_" in out or len(value) < 12 and name in ("first part", "last part", "middle"), name


def test_a_real_key_beside_a_fragment_is_still_withheld():
    remember("re.compile(r")
    remember(KEY)
    assert kept_back("A = re.compile(\n    r'x')\n" + " ".join(KEY))


PRINTED = "token = load_token(path)\n"  # a source line, which the rules take for a key


def test_a_dump_of_source_code_comes_through_the_first_time():
    dump = base64.b64encode((PRINTED * 2).encode()).decode()
    assert output(dump) == dump


def test_a_dump_of_source_code_with_a_real_key_in_it_does_not():
    withheld = kept_back  # masked where it stands counts too
    assert withheld(base64.b64encode(f"{PRINTED}password: {KEY}\n".encode()).decode())


@pytest.mark.parametrize("value", FRAGMENTS)
def test_the_fragment_itself_is_masked_as_before(value):
    """Only the look for hidden copies leaves it out."""
    vault = Vault(config.vault_path("w"))
    vault.placeholder(value, "SECRET")
    assert engine.known_values(vault) == {value: "SECRET"}


def test_a_fragment_you_handed_over_still_counts(monkeypatch):
    from cloakroom import handoff
    ph = "PII_SECRET_1_aaaaaa"
    monkeypatch.setattr(handoff, "values", lambda session: {ph: "re.compile(r"})
    assert kept_back(json.dumps({"x": " ".join("re.compile(r")}))
