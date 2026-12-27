"""1.7.0: a label ("PRIVATE_KEY=", "pin:") must not hide that a longer value follows it. Up to 1.6.2 the label's first word
won over the rule that knows the whole key, and the rest stayed readable: all of it in rules-only mode, a piece at times in full. And cards in a pasted
list, and what a safe copy may hold. Every value is made up."""
import json
import random
import string

import pytest
from conftest import strict_prompts
from test_false_alarms_162 import model  # noqa: F401  (a fixture)

from cloakroom import engine, hook, typed

R = random.Random(11)


def chars(n, of=string.ascii_letters + string.digits):
    return "".join(R.choice(of) for _ in range(n))


LINES = [chars(64) for _ in range(5)]


def pem(kind):
    return f"-----BEGIN {kind}-----\n" + "\n".join(LINES) + f"\n-----END {kind}-----"


BLOCKS = {k: pem(k) for k in ("RSA PRIVATE KEY", "PRIVATE KEY", "OPENSSH PRIVATE KEY", "EC PRIVATE KEY", "PGP PRIVATE KEY BLOCK")}
FORMS = {"env": "PRIVATE_KEY=%s", "quoted": 'PRIVATE_KEY="%s"', "secret": "secret = %s", "password": "password: %s", "pin": "pin: %s",
         "glued": "token=x%s", "bare": "%s"}
LONG = {"anthropic": "sk-" + "ant-api03-" + chars(95), "pypi": "pypi-" + "AgE" + chars(150), "openai": "sk-" + "proj-" + chars(120),
        "discord": "https://discord" + ".com/api/webhooks/123456789012345678/" + chars(68),
        "jwt": "eyJ" + chars(30) + ".eyJ" + chars(90) + "." + chars(43)}
CARD, AMEX = "4532" + "015112830366", "3714" + "49635398431"
SPACED = "4532 " + "0151 1283 0366"


@pytest.fixture(params=["rules", "full"])
def mode(request, monkeypatch, model):  # noqa: F811
    monkeypatch.setenv("CLOAKROOM_MODE", request.param)
    return request.param


def output(text, session="s"):
    out = hook.handle("post", {"session_id": session, "cwd": ".", "tool_name": "Bash", "tool_input": {"command": "cat x"},
                               "tool_response": {"stdout": text}})
    return out["hookSpecificOutput"]["updatedToolOutput"]["stdout"] if out else text


def ask(text, session="s"):
    return hook.handle("prompt", {"session_id": session, "cwd": ".", "prompt": text}) or {}


def _cases():
    for kind, block in BLOCKS.items():
        for name, form in FORMS.items():
            yield pytest.param(form % block, id=f"{kind}-{name}")
        yield pytest.param('PRIVATE_KEY="%s"' % block.replace("\n", "\\n"), id=f"{kind}-one line")
        yield pytest.param(json.dumps({"type": "service_account", "private_key": block + "\n"}), id=f"{kind}-json")


CASES = list(_cases())


@pytest.mark.parametrize("text", CASES)
def test_a_private_key_after_a_label_is_one_placeholder(text, mode):
    masked = output(text)
    assert not any(line in masked for line in LINES) and "PRIVATE KEY" not in masked and masked.count("PII_SECRET_") == 1


@pytest.mark.parametrize("text", CASES)
def test_nor_is_a_line_of_it_in_the_safe_copy(text, mode):
    reason = ask(text)["reason"]
    assert "looks like a private key" in reason and not any(line in reason for line in LINES)


# a key cut off before its END line: head, a truncated output, a paste that lost its last lines
CUT_FORMS = {"bare": "%s", "env": "PRIVATE_KEY=%s", "after a line": "here it is:\n%s", "words follow": "%s\n\nThat is all I have.",
             "dots": "%s...", "numbered": None, "searched": None, "one line": None, "spaces": None}


def _cut():
    for kind, block in BLOCKS.items():
        for lost in (0, 20, 57):
            for name, form in CUT_FORMS.items():
                part = block.rsplit("\n-----END", 1)[0][:-lost or None]
                if name == "numbered":
                    text = "\n".join(f"{i:6}\t{line}" for i, line in enumerate(part.split("\n"), 1))
                elif name == "searched":
                    text = "certs/a.pem:1:" + part.replace("\n", "\ncerts/a.pem-2-")
                else:
                    text = form % part if form else part.replace("\n", "\\n" if name == "one line" else " ")
                yield pytest.param(text, id=f"{kind}-{lost}-{name}")


@pytest.mark.parametrize("text", _cut())
def test_a_private_key_without_its_end_is_masked(text, mode):
    masked, reason = output(text), ask(text, "t")["reason"]
    assert not any(line[:40] in t for line in LINES for t in (masked, reason))
    assert "looks like a private key" in reason
    if masked.startswith("[Cloakroom withheld this output"):  # a file name inside the key: as with a whole key
        return
    assert masked.count("PII_SECRET_") == 1
    assert masked.endswith("That is all I have.") or "That is all" not in text


def test_a_cut_key_with_its_header_lines_is_masked(mode):
    text = BLOCKS["RSA PRIVATE KEY"].rsplit("\n-----END", 1)[0].replace(
        "KEY-----\n", "KEY-----\nProc-Type: 4,ENCRYPTED\nDEK-Info: AES-128-CBC,0A1B2C3D4E5F60718293A4B5C6D7E8F9\n\n")
    assert not any(line in output(text) for line in LINES)


def test_a_read_of_the_first_lines_of_a_key_is_masked(mode):
    part = BLOCKS["PRIVATE KEY"].rsplit("\n", 3)[0]
    out = hook.handle("post", {"session_id": "s", "cwd": ".", "tool_name": "Read", "tool_input": {"file_path": "/x/k.pem", "limit": 4},
                               "tool_response": {"type": "text", "file": {"filePath": "/x/k.pem", "content": part, "numLines": 4,
                                                                          "startLine": 1, "totalLines": 7}}})
    assert out and not any(line in json.dumps(out) for line in LINES)


@pytest.mark.parametrize("text", [
    'if "-----BEGIN PRIVATE KEY-----" in text:\n    return find_the_private_key_block(text)',
    "It starts with -----BEGIN PRIVATE KEY----- and a few lines follow.", "-----BEGIN PRIVATE KEY-----\n...\n",
    "-----BEGIN RSA PRIVATE KEY-----\n<your key here>\n", "-----BEGIN PUBLIC KEY-----\n" + "\n".join(LINES)])
def test_the_words_that_open_a_key_are_not_a_key(text):
    assert output(text) == text and not ask(text)


def test_many_openings_do_not_take_long():
    import time
    from cloakroom import rules
    rx = next(r for name, _, r, _, _ in rules._COMPILED if name == "private-key")
    opening = "-----BEGIN PRIVATE KEY-----"
    for text in (opening + " " * 200_000, opening + "\\" * 200_000, opening + "\n" + "a:" * 100_000,
                 opening + ("\n" + "Ab1" * 20) * 3000 + "\n!", opening + "\n" + "A" * 200_000 + "!"):
        began = time.perf_counter()
        list(rx.finditer(text))
        assert time.perf_counter() - began < 1


@pytest.mark.parametrize("value", LONG.values(), ids=LONG)
@pytest.mark.parametrize("label", ["pin: %s", "passcode=%s", "password: %s", "api_key='%s'", "%s"])
def test_a_long_key_is_masked_to_its_end(label, value, mode):
    masked = output(label % value)
    assert value[-12:] not in masked and masked.count("PII_") == 1


@pytest.mark.parametrize("value", [SPACED, "DE89 " + "3704 0044 0532 0130 00", "(415) " + "820-4471"])
@pytest.mark.parametrize("label", ["pin: %s", "password: %s"])
def test_a_number_with_spaces_too(label, value, mode):
    masked = output(label % value)
    assert value[-4:] not in masked and "PII_SECRET" not in masked  # named for what it is, not as a password


def test_where_the_label_reaches_further_nothing_is_lost_either(mode):
    assert output("password='my " + SPACED + " ok'").count("PII_") == 1 and SPACED[-4:] not in output(f"password=x{SPACED} y")
    assert output("see https://app:Zx81harbor@db.quillmere.net/x").endswith("@db.quillmere.net/x")  # the host stays readable


def test_the_first_words_an_older_version_remembered_do_not_win_later(mode):
    from cloakroom import config
    from cloakroom.vault import Vault
    Vault(config.vault_path("s")).placeholder("-----BEGIN", "SECRET")
    masked = output("cat key.pem\n" + BLOCKS["RSA PRIVATE KEY"])
    assert not any(line in masked for line in LINES)


@pytest.mark.parametrize("copy,value,held", [
    ("a\nb " + LINES[0], BLOCKS["PRIVATE KEY"], True), ("x " + LINES[2][5:20], BLOCKS["PRIVATE KEY"], True),
    ("card " + SPACED, CARD, True), ("card " + CARD, SPACED, True), ("PII_SECRET_1_abcdef ok", BLOCKS["PRIVATE KEY"], False),
    ("pay 4532 now", CARD, False), ("deploy it with care", "Zx81-harbor-Quill", False)])
def test_what_counts_as_still_in_the_copy(copy, value, held):
    assert typed.still_in(copy, value) is held


@pytest.mark.parametrize("strict", [False, True])
def test_no_copy_when_a_piece_of_the_value_is_left_in_it(strict, monkeypatch):
    if strict:
        strict_prompts()
    from cloakroom import client
    real = client.mask

    def halfway(text, *a, **k):  # a masker that swaps the first word only, as up to 1.6.2
        r = dict(real("PRIVATE_KEY=" + LINES[0], *a, **k))
        return {**r, "text": text.replace("-----BEGIN", r["masked"][0][0], 1)}
    monkeypatch.setattr(client, "mask", halfway)
    reason = ask("PRIVATE_KEY=" + BLOCKS["PRIVATE KEY"])["reason"]
    assert "No safe copy" in reason and not any(line in reason for line in LINES)


@pytest.mark.parametrize("text", [
    f"name,card,exp\nmario,{CARD},04/29\nlucia,{AMEX},05/30", f"mario,{CARD},04/29", f"17,{CARD},3", f"[{CARD},{AMEX}]", f"a,{SPACED},b",
    f"{CARD}/0429", f"{CARD}/04/29", f"{SPACED}/12/2029", f"card #{CARD}", f"Card#{CARD}"])
def test_a_card_in_a_list_stops(text, mode):
    out = ask(text)
    assert out["decision"] == "block" and "a card number" in out["reason"] and CARD not in out["reason"] and SPACED not in out["reason"]


@pytest.mark.parametrize("text", [
    f"https://shop.quillmere.net/orders/{CARD}", f"https://quillmere.net/p/{CARD}/edit", f"order #{CARD}", f"/v1/items/{CARD}/0429",
    f"see {CARD}/7", f"0,{CARD}", f"ratio 0.{CARD}", f"a,{CARD[:-1]}7,b", f"id-{CARD}", "a,4242424242424242,b"])
def test_a_link_an_order_number_and_a_decimal_do_not(text, mode):
    assert "decision" not in ask(text)


def test_merging_stays_quick():
    import time
    text = "\n".join(f"pin: {i:04d} token=ab{i}cdefgh x{i}@quillmere.net" for i in range(20000))
    began = time.time()
    engine.mask(text, mode="rules")
    assert time.time() - began < 20
