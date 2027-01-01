"""One word or path misread as a password is masked where it was found and nowhere else. Before, every copy of it in
the output went too, and a path followed the user through the session. Every value is invented."""
import pytest
from test_app_notes import blocked, remember
from test_false_alarms_162 import model, post  # noqa: F401  (model is a fixture)

from cloakroom import engine, safe
from cloakroom.vault import Vault

LABEL = "pass" + "word"
FOLDER = "/opt/orbit/releases"


def masked(text, vault=None):
    return engine.mask(text, vault if vault is not None else Vault(), "rules").text


@pytest.mark.parametrize("name", ["PWD", "OLDPWD", "pwd"])
@pytest.mark.parametrize("sep", ["=", ": "])
@pytest.mark.parametrize("folder", [FOLDER, "/private/tmp/orbit-2", "~/code/orbit", "C:\\work\\orbit"])
def test_the_working_folder_is_no_password(name, sep, folder):
    text = f"SHELL=zsh\n{name}{sep}{folder}\nTERM=dumb\n"
    assert masked(text) == text


@pytest.mark.parametrize("value", ["Hq7/rt2Zp", "hunter-Gate-22", "/Zk4rTq9w", "lanternquarry", "/tmp/Qz7Rk2Lm9Xw4Tb8V"])
def test_a_password_after_pwd_is_still_masked(value):
    assert value not in masked(f"PWD={value}\n")


@pytest.mark.parametrize("path", [FOLDER, "src/orbit/engine.py", "/etc/orbit/creds.json"])
def test_a_path_after_a_secret_name_is_masked_only_there(path):
    vault = Vault()
    out = masked(f"token: {path}\nopen {path}/a\n", vault)
    assert out.count(path) == 1 and out.endswith(f"open {path}/a\n")
    assert masked(f"see {path}", vault) == f"see {path}"


@pytest.mark.parametrize("word", ["Manage", "Fetch", "output", "origin"])
def test_a_small_word_is_masked_only_there(word):
    out = masked(f"{LABEL}: {word}\n{word} issues\nthe {word} of it\n")
    assert out.endswith(f"\n{word} issues\nthe {word} of it\n") and not out.startswith(f"{LABEL}: {word}")


def test_a_word_between_two_quoted_names_does_not_take_the_others_along():
    out = masked(f'after "{LABEL}:" or "token:" it reads or writes or stops')
    assert out.endswith("it reads or writes or stops")


@pytest.mark.parametrize("value,small", [("false\n  }", True), (" or ", True), ("a " + LABEL, True), ("the", True), (LABEL, False),
                                         ("open dragon", False), ("the main file path", False), ("-- }", False), ("origin7", False)])
def test_what_counts_as_a_small_word(value, small):
    assert engine.small_word(value) is small


@pytest.mark.parametrize("value", ["Hq7rt2Zp", "dragon", "swordfish", "lantern-quarry-7", "Zk4/rTq9w/x1B"])
def test_a_real_value_is_still_masked_everywhere(value):
    assert value not in masked(f"{LABEL}: {value}\nlogin with {value} now\n")


def test_an_account_name_is_still_masked_everywhere():
    assert "zubkov" not in masked("database: crm user zubkov\nzubkov logged in\n")


def test_what_is_on_your_list_is_still_masked_everywhere():
    for value in ("origin", FOLDER):
        out = engine.mask(f"{value} and {value}", Vault(), "rules", always=[(value, "SECRET")]).text
        assert value not in out


@pytest.mark.parametrize("value,path", [(FOLDER, True), ("~/code/orbit/", True), ("docs/setup.html", True), ("Zk4/rTq9w", False),
                                        ("/tmp/Qz7Rk2Lm9Xw4Tb8V", False), ("/hunter22/", False), ("lantern", False),
                                        ("/var/0123456789abcdef0123456789abcdef", False)])
def test_what_counts_as_a_path(value, path):
    assert safe.file_path(value) is path


TOOL = "Claude" + " Code"


def test_a_products_name_is_no_person(model):  # noqa: F811
    model[TOOL] = "PERSON"
    assert post(f"restart {TOOL} now, {TOOL}'s plugin") == f"restart {TOOL} now, {TOOL}'s plugin"


def test_one_remembered_as_a_person_no_longer_follows_you(model):  # noqa: F811
    remember(TOOL, kind="PERSON")
    remember(FOLDER, kind="SECRET")
    remember("/opt/quarry/logs", kind="ACCOUNT")
    for text in (f"restart {TOOL} now", f"cd {FOLDER}/a", f"{FOLDER}", "ls /opt/quarry/logs/b"):
        assert post(text) == text and not blocked(text)


def test_a_person_is_still_one(model):  # noqa: F811
    model["Hollis Quarry"] = "PERSON"
    assert "Hollis" not in post("ask Hollis Quarry, then Hollis Quarry again")
    assert not safe.product("Claude Martin") and not safe.product("Claude")


def test_the_name_in_a_home_folder_stays_masked():
    out = masked("sudo: TTY=pts/0 ; PWD=/home/zubkov ; USER=root\nPWD=/Users/zubkov/code/orbit\n")
    assert "zubkov" not in out and out.endswith("/code/orbit\n")
