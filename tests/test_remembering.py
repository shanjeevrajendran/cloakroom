"""1.7.0: a value is looked for in later text only when it has the shape of its kind. In one long session the word
"directory" was taken for an email address and the product's own name for a key, and both followed the user through every
later text and into the saved chat. The model is a stand-in; every value is invented."""
import json

import pytest
from test_app_notes import blocked, remember
from test_false_alarms_162 import model, post  # noqa: F401  (model is a fixture)

from cloakroom import config, engine, filelog, handoff, history
from cloakroom.vault import Vault

WORD_KINDS = ["SECRET", "PASSWORD", "EMAIL", "ADDRESS", "ACCOUNT", "USERNAME", "URL"]
FORMS = ["{}", "see the {} for it", "{}.", '"{}"', "({})", "**{}**", "/opt/{}/bin", "{}'s", "{}-page", "{}: on"]


@pytest.mark.parametrize("kind", WORD_KINDS)
@pytest.mark.parametrize("word", ["directory", "Directory", "DIRECTORY", "cloakroom", "Cloakroom", "dashboard", "preferences"])
def test_an_ordinary_word_is_not_remembered(kind, word, model):  # noqa: F811
    remember(word, kind=kind)
    for form in FORMS:
        text = form.format(word)
        assert post(text) == text and not blocked(text)


def test_it_is_still_masked_where_a_detector_finds_it(model):  # noqa: F811
    """Only the memory changed: what is found in a text is masked in that text."""
    model[r"account (\w+)"] = "ACCOUNT"  # 1.7.1: an email needs an @
    assert "directory" not in post("account directory now")
    model.clear()
    assert post("the directory is empty") == "the directory is empty"


@pytest.mark.parametrize("value,kind", [
    ("o.vashti@quillmere.net", "EMAIL"), ("https://quillmere.net/a/b", "URL"), ("quillmere.net/a", "URL"), ("10.20.30.41:8080", "URL"),
    ("mgonzalez", "ACCOUNT"), ("mgonzalez", "USERNAME"), ("Rk7Wq2Zt9Bx4", "SECRET"), ("directory7", "PASSWORD"),
    ("dIrectory", "PASSWORD"), ("14 Branston Lane", "ADDRESS"), ("correct horse battery", "PASSWORD"), ("Maya Ortiz", "PERSON"),
    ("529-31-8846", "SSN"), ("4820017736", "ACCOUNT"), ("qmxtrovbakelwyz", "SECRET")])
def test_a_value_with_the_shape_of_its_kind_is_remembered_as_before(value, kind, model):  # noqa: F811
    remember(value, kind=kind)
    out = post(f"it says {value} there")
    # (one lowercase word held as a key was never looked for on its own: test_ordinary_words)
    assert (value not in out) is (value != "qmxtrovbakelwyz")


@pytest.mark.parametrize("value,kind", [("not an address", "EMAIL"), ("name@market", "EMAIL"), ("@quillmere", "EMAIL"),
                                        ("landing.html", "URL"), ("docs/setup", "URL"), ("notes.md", "URL")])
def test_one_without_it_is_not(value, kind, model):  # noqa: F811
    remember(value, kind=kind)
    assert post(f"it says {value} there") == f"it says {value} there"


def test_part_of_an_email_that_is_an_ordinary_word_says_nothing(model):  # noqa: F811
    """How "directory" came to be masked as an EMAIL: the part before the @ of an address seen earlier."""
    remember("directory@quillmere.net", "mgonzalez@quillmere.net", kind="EMAIL")
    assert post("the directory is empty") == "the directory is empty"
    assert "directory@" not in post("mail directory@quillmere.net")
    assert "mgonzalez" not in post("log in as mgonzalez")


def test_what_you_chose_yourself_is_remembered_whatever_it_is(monkeypatch, model):  # noqa: F811
    monkeypatch.setattr(handoff, "values", lambda session: {"PII_SECRET_1_aaaaaa": "directory"})
    assert post("the directory is empty") != "the directory is empty"
    assert engine.known_values(None, [("directory", "SECRET")]) == {"directory": "SECRET"}


def test_an_old_placeholder_still_gives_its_word_back(model):  # noqa: F811
    vault = Vault(config.vault_path("t"))
    ph = vault.placeholder("directory", "EMAIL")
    assert Vault(config.vault_path("t")).restore(f"open the {ph}") == ("open the directory", [])


def test_the_file_log_uses_the_same_test():
    found, _ = engine.detect("the directory of mgonzalez", "rules", files={"directory": "SECRET", "mgonzalez": "ACCOUNT"})
    assert [f.kind for f in found] == ["ACCOUNT"]
    assert filelog.known([], "") == {}


@pytest.fixture
def chat(tmp_path, monkeypatch):
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "claude"))
    path = tmp_path / "claude" / "projects" / "p" / "t.jsonl"
    path.parent.mkdir(parents=True)

    def write(*texts):
        path.write_text("".join(json.dumps({"type": "user", "message": {"content": t}}) + "\n" for t in texts))
        return path
    return write


@pytest.mark.parametrize("full", [False, True])
def test_a_saved_chat_keeps_the_word(chat, full):
    """It read "[SECRET removed by [SECRET removed by Cloakroom]]" where the product's name stood."""
    vault = Vault(config.vault_path("t"))
    history.mark_stopped("t", [vault.placeholder("Cloakroom", "SECRET"), vault.placeholder("directory", "EMAIL"),
                               vault.placeholder("Rk7Wq2Zt9Bx4", "SECRET")])
    path = chat("Cloakroom reads the directory", "use Rk7Wq2Zt9Bx4 there")
    history.scrub_session(str(path), "t", full)
    text = path.read_text()
    assert "Cloakroom reads the directory" in text and "Rk7Wq2Zt9Bx4" not in text and "removed by [" not in text


def test_a_word_after_a_label_stays_in_a_saved_chat_and_a_password_goes(chat):
    label = "pass" + "word: "
    path = chat(label + "Required", label + "Tr0ub4dor")
    history.scrub_session(str(path), "t", True)
    assert "Required" in path.read_text() and "Tr0ub4dor" not in path.read_text()


def test_the_word_list_holds_no_first_or_last_names_from_the_tests():
    for name in ("mgonzalez", "larkspur", "okafor", "lindqvist", "quillmere", "henriksen", "saunders", "guernsey"):
        assert not engine.dictionary_word(name)
    for word in ("directory", "Cloakroom", "PREFERENCES", "customers'", "dashboard's"):
        assert engine.dictionary_word(word), word
    assert not engine.dictionary_word("Rk7Wq2Zt9Bx4") and not engine.dictionary_word("")
