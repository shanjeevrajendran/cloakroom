"""1.6.2: an ordinary word after a key's name and a colon is masked where it stands at most. It is not looked for in
everything after, and one an earlier build remembered stops spreading. Every value is invented.
1.7.0: every test runs as installed and with strict_prompts on; a password after its label stops you only with it on."""
import pytest
from test_commit_check import KEY
from test_false_alarms_162 import model  # noqa: F401  (a fixture)

from cloakroom import config, engine, hook
from cloakroom.vault import Vault

pytestmark = pytest.mark.usefixtures("strict")

WORD = "Larkspur"
REAL = ["larkspur" + "7", "Lark" + "Spur", "lark" + "-spur!", KEY]


def named(name, value, sep=": "):
    return name + sep + value


def sentence(word, name="token"):
    return "The service " + named(name, word) + " reads it once."


def output(text, session="w"):
    out = hook.handle("post", {"session_id": session, "cwd": ".", "tool_name": "Bash", "tool_input": {"command": "cat a"},
                               "tool_response": {"stdout": text}})
    return ((out or {}).get("hookSpecificOutput") or {}).get("updatedToolOutput", {"stdout": text})["stdout"]


def stopped(text, session="w"):
    return (hook.handle("prompt", {"session_id": session, "cwd": ".", "prompt": text}) or {}).get("decision") == "block"


def send(text, session="w"):
    out = hook.handle("pre", {"session_id": session, "cwd": ".", "tool_name": "SendMessage",
                              "tool_input": {"to": "local_1", "message": text}})
    h = (out or {}).get("hookSpecificOutput") or {}
    return h.get("permissionDecisionReason", "") if h.get("permissionDecision") == "deny" else ""


def remember(value, kind="SECRET", session="w"):
    return Vault(config.vault_path(session)).placeholder(value, kind)


@pytest.mark.parametrize("name", ["token", "key", "password", "secret", "api key"])
@pytest.mark.parametrize("word", [WORD, WORD.lower()])
def test_a_word_in_a_sentence_does_not_spread(name, word):
    output(sentence(word, name))
    assert output(f"{word} is on") == f"{word} is on"


def test_nor_in_the_same_output():
    assert output(f'"""{sentence(WORD)}"""\n{WORD} is on\n').endswith(f"\n{WORD} is on\n")


@pytest.mark.parametrize("kind", ["SECRET", "PASSWORD"])
@pytest.mark.parametrize("word", [WORD, WORD.lower()])
def test_a_word_remembered_before_stops_spreading(kind, word):
    remember(word, kind)
    for text in (f"{word} is on", f"see /opt/{word}/bin", f"**{word}** — {word}, ({word})!", " ".join(word)):
        assert output(text) == text


@pytest.mark.parametrize("word", [WORD, WORD.lower()])
def test_with_a_digit_attached_it_is_still_masked_and_only_there(word):
    remember(word)
    out = output(f"{word} is on, use {word}22 now")
    assert out.startswith(f"{word} is on, use ") and f"{word}22" not in out
    assert not stopped(f"use {word}22 now")  # 1.7.0: a remembered value is no reason to stop a message


@pytest.mark.parametrize("form", ["is {} on?", "is {}?", "**{}** is on", "({}) is on", "{} — is it on?", "open {}-page"])
def test_a_remembered_word_does_not_stop_a_prompt(form):
    remember(WORD)
    assert not stopped(form.format(WORD))


def test_a_capitalized_word_found_for_the_first_time_still_stops_you(model, strict):  # noqa: F811
    model[rf"password is ({WORD})"] = "PASSWORD"
    assert stopped(f"the password is {WORD}") is strict  # 1.7.0: only the model found it


def test_in_a_prompt_a_sentence_does_not_stop_you():
    assert not stopped(sentence(WORD) + " Why?")


@pytest.mark.parametrize("value", REAL, ids=range(4))
def test_a_real_value_in_a_sentence_stops_a_prompt(value, strict):
    assert stopped(sentence(value)) is (strict or value == KEY)  # 1.7.0: a line, not a stop, for a value after a label


def test_a_sentence_is_no_cover_for_a_password_line(strict):
    text = sentence(WORD) + "\n" + named("password", WORD)
    assert stopped(text) is strict
    assert strict or "looks like a password (line 2)" in hook.handle("prompt", {"session_id": "new", "cwd": ".", "prompt": text})["systemMessage"]


@pytest.mark.parametrize("entry", [WORD, "re:(?<=token: )[A-Z][a-z]+"])
def test_a_word_on_your_list_stops_a_prompt_in_a_sentence_too(entry, monkeypatch):
    cfg = {**config.load(), "always": [(entry, "SECRET")]}
    monkeypatch.setattr(config, "load", lambda: cfg)
    assert stopped(sentence(WORD))


def test_after_an_equals_sign_it_is_no_sentence():
    text = "DB_PASSWORD= " + f"{WORD} is the one\n"
    assert WORD not in output(text + f"use {WORD} there\n")


def test_a_note_of_the_app_with_the_word_does_not_stop_a_question(model):  # noqa: F811
    remember(WORD)
    note = f"<system-reminder>\nThe file notes.md was changed. {WORD} reads it at the start.\n</system-reminder>\n"
    assert not stopped(note + "what is next?")
    assert stopped(note.replace("at the start", f"with {KEY}") + "what is next?")


@pytest.mark.parametrize("value", [WORD, *REAL], ids=range(5))
def test_in_a_prompt_a_password_line_still_stops_you(value, strict):
    assert stopped(named("password", value)) is (strict or value == KEY)


@pytest.mark.parametrize("form", range(5))
@pytest.mark.parametrize("word", [WORD, WORD.lower()])
def test_in_a_config_file_it_stays_masked_there(form, word):
    line = [named("password", word), named("password", word, " = "), named("DB_PASSWORD", word, "="),
            named('"password"', f'"{word}"'), named("password", word) + "  # the test server"][form]
    assert word not in output(f"user: app\n{line}\nport: 5432\n")


@pytest.mark.parametrize("value", REAL, ids=range(4))
def test_a_real_value_is_masked_there_and_later(value):
    assert value not in output(named("password", value) + "\n") and value not in output(f"it is {value} now")


@pytest.mark.parametrize("value", REAL, ids=range(4))
def test_a_real_value_in_a_sentence_is_masked_there_and_later(value):
    assert value not in output(sentence(value)) and value not in output(f"it is {value} now")


def test_a_phrase_after_the_name_is_not_a_sentence():
    text = named("password", "larkspur quarry lantern mitten")
    assert output(text) != text


def test_a_word_you_chose_still_counts():
    """Your always-mask list and cloakroom give are your decision."""
    assert engine.known_values(None, [(WORD, "SECRET")]) == {WORD: "SECRET"}
    vault = Vault(config.vault_path("w"))
    ph = vault.placeholder(WORD, "SECRET")
    assert engine.known_values(vault) == {}
    vault.given = {ph: WORD}
    assert engine.known_values(vault) == {WORD: "SECRET"}


def test_your_own_rule_still_spreads_from_a_sentence():
    always = [("re:(?<=token: )[A-Z][a-z]+", "SECRET")]
    assert WORD not in engine.mask(sentence(WORD) + f"\n{WORD} is on", mode="rules", always=always).text


# --- an outgoing message ---------------------------------------------------------------------------------------------

def test_an_ordinary_word_remembered_before_does_not_stop_a_message(model):  # noqa: F811
    remember(WORD)
    remember("planner", "PASSWORD")
    assert send(f"{WORD} is on, the planner is done") == ""


def test_a_real_remembered_value_does_and_the_refusal_names_its_placeholder(model):  # noqa: F811
    ph = remember(REAL[0])
    why = send(f"use {REAL[0]} for it")
    assert ph in why and REAL[0] not in why and "SECRET x1" in why


def test_the_refusal_names_every_placeholder_it_means(model):  # noqa: F811
    model["Ann Okafor"] = "PERSON"
    ph = remember(REAL[1])
    why = send(f"tell Ann Okafor {REAL[1]}")
    assert ph in why and "PII_PERSON_" in why and "Ann" not in why
