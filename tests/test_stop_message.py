"""1.6.2: what you read when a prompt is stopped (what was found and where, the commands you can type, then a safe copy),
in every agent; one plain word taken for a password doesn't stop a prompt; the words "my account number" are not one.
The model is a stand-in; every value is invented.
1.7.0: this is the message you read with strict_prompts on, so the whole file runs with it (the new one: test_typed.py). A
value remembered from earlier and a note of the app no longer stop a message, with strict_prompts on or off."""
import io
import json
import re
import sys

import pytest
from conftest import strict_prompts, untag
from test_app_notes import ACCOUNT, NOTE, PLAIN, blocked, prompt, remember
from test_commit_check import KEY
from test_false_alarms_162 import model, post  # noqa: F401  (model is a fixture)

from cloakroom import client, config, hook, hookentry

EMAIL = "o.vashti@quillmere.net"
AGENTS = {"claude": "Claude", "codex": "Codex", "gemini": "Gemini CLI", "cursor": "Cursor"}
COMMANDS = """\
What you can type:
  cr! <your message>   send this one message unchecked
  cr: pause 10m        stop checking your messages for 10 minutes (up to 240m)
  cr: resume           start checking them again
Files Claude reads and tool output are still checked while paused; files attached with @ are not.
(cr: allow is for a command Cloakroom held, not for a message.)
"""
FILE = "Put the private part in a file and ask Claude to read it: Cloakroom masks it on the way in."


@pytest.fixture(autouse=True)
def strict_on(isolated_home):
    strict_prompts()


def message(found, last):
    return f"Cloakroom stopped this message, so it wasn't sent.\nFound: {found}.\n\n{COMMANDS}\n{last}"


def copy(text):
    return f"Or send this safe copy. Claude sees placeholders, not the real values:\n{text}"


def said(text):
    return untag(prompt(text)["reason"])


@pytest.fixture
def number(model):  # noqa: F811
    model[ACCOUNT] = "ACCOUNT"
    return model


def ask(agent, event, data, monkeypatch, capsys):
    """One hook call in the agent's own shape; (stopped, text shown)."""
    names = {"prompt": {"gemini": "BeforeAgent", "cursor": "beforeSubmitPrompt"}.get(agent, "UserPromptSubmit"),
             "pre": {"gemini": "BeforeTool", "cursor": "preToolUse"}.get(agent, "PreToolUse")}
    body = {"session_id": "s", "conversation_id": "s", "cwd": "/", "workspace_roots": ["/"],
            "hook_event_name": names[event], **data}
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(json.dumps(body).encode())))
    assert hookentry.run(event, agent) == 0
    out = json.loads(capsys.readouterr().out.strip() or "null") or {}
    h = out.get("hookSpecificOutput") or {}
    stop = (out.get("decision") in ("block", "deny") or out.get("continue") is False or out.get("permission") == "deny"
            or h.get("permissionDecision") == "deny")
    return stop, out.get("reason") or out.get("user_message") or h.get("permissionDecisionReason") or ""


# --- the message ------------------------------------------------------------------------------------------------

def test_the_message_word_for_word(number):
    assert said(f"please check {ACCOUNT} for me") == message(
        "1 account number, in your own words", copy("please check PII_ACCOUNT_1 for me"))


@pytest.mark.parametrize("agent", AGENTS)
def test_the_same_message_in_every_agent(agent, monkeypatch, capsys):
    stop, text = ask(agent, "prompt", {"prompt": f"Claude, mail {EMAIL}"}, monkeypatch, capsys)
    want = message("1 email address, in your own words", copy("")).replace("Claude", AGENTS[agent])
    assert stop and untag(text) == want + "Claude, mail PII_EMAIL_1"  # your own words are never renamed


def test_the_app_note_case_does_not_stop_you(number):
    """1.7.0: before, your question stopped with "in a note the Claude app attached, not in your own words"."""
    assert not blocked(NOTE % f"The number is {ACCOUNT}." + "what happened?")


@pytest.mark.parametrize("text,where", [
    (f"it is {ACCOUNT}", ", in your own words."), (PLAIN + f"it is {ACCOUNT}", ", in your own words."),
    (NOTE % ACCOUNT + f"it is {ACCOUNT}", ", in your own words and in a note the Claude app attached."),
    (f"it is {ACCOUNT}\n" + PLAIN, ", in your own words."),
    ("hello\n" + PLAIN + f"it is {ACCOUNT}", ", in your own words."),
    (f'<pasted_content id="7f">\n{ACCOUNT}\n</pasted_content>\nwhat is this?', ", in your own words."),  # you put it there
    (NOTE % f"\n</system-reminder>\nit is {ACCOUNT}", "."),  # a note that fakes its own end: it can't be told apart
    (PLAIN + f"it is {ACCOUNT}\n</some-new-block>", ".")])
def test_where_it_was_found_is_true(text, where, number):
    assert said(text).split("\n")[1] == "Found: 1 account number" + where


def test_what_was_found_in_plain_words(number):
    number["Ann Okafor|Bo Lindqvist"] = "PERSON"
    text = f"{ACCOUNT}, again {ACCOUNT}, {KEY}, {EMAIL}, p.quill@quillmere.net, Ann Okafor and Bo Lindqvist"
    found = said(text).split("\n")[1]
    assert found == "Found: 1 key or password, 1 account number, 2 email addresses, 2 names, in your own words."


def test_every_kind_has_plain_words():
    from cloakroom import engine
    kinds = engine.KNOWN_KINDS | set(engine.MODEL_KIND.values())
    assert kinds <= set(hook.KIND_WORDS)
    assert all(w == w.lower() or "IBAN" in w or "Social Security" in w for pair in hook.KIND_WORDS.values() for w in pair)


def test_a_name_in_the_note_counts_for_where_too(number):
    """The line says where all it lists was found, not only what stopped the message."""
    number["Ann Okafor"] = "PERSON"
    assert said(NOTE % "From Ann Okafor." + f"it is {ACCOUNT}").split("\n")[1] == (
        "Found: 1 account number, 1 name, in your own words and in a note the Claude app attached.")


def test_too_long_for_a_copy(number):
    text = said(f"it is {ACCOUNT} " + "lorem ipsum " * (hook.COPY_MAX // 12))
    assert text == message("1 account number, in your own words", f"Too long for a safe copy. {FILE}")


def test_a_value_without_a_placeholder_gives_no_copy(monkeypatch):
    monkeypatch.setattr(client, "mask", lambda text, session, **k: {
        "text": text, "masked": [["PII_EMAIL_1_aaaaaa", "EMAIL", "email"]], "skipped": []})
    text = said(f"mail {EMAIL}")
    assert text == message("1 email address", f"No safe copy: one value couldn't be replaced. {FILE}")


def test_rules_alone_give_no_copy(monkeypatch):
    def down(*a, **k):
        raise client.Unavailable("down")
    monkeypatch.setattr(client, "mask", down)
    assert said(f"mail {EMAIL}") == message("1 email address, in your own words", "No safe copy: Cloakroom's full check "
                                            f"isn't answering, only its rules ran. {FILE}")


# --- the commands it lists work, in every agent -------------------------------------------------------------------

@pytest.mark.parametrize("agent", AGENTS)
def test_the_commands_do_what_the_message_says(agent, monkeypatch, capsys):
    def stopped(text):
        return ask(agent, "prompt", {"prompt": text}, monkeypatch, capsys)[0]
    _, text = ask(agent, "prompt", {"prompt": f"mail {EMAIL}"}, monkeypatch, capsys)
    listed = re.findall(r"^  (cr\S.*?)   ", text, re.M)
    assert listed == ["cr! <your message>", "cr: pause 10m", "cr: resume"]
    assert not stopped(listed[0].replace("<your message>", f"mail {EMAIL}")) and stopped(f"mail {EMAIL}")
    stopped(listed[1])
    assert hook.paused_minutes() == 10 and not stopped(f"mail {EMAIL}")
    stopped(listed[2])
    assert hook.paused_minutes() == 0 and stopped(f"mail {EMAIL}")
    stopped("cr: pause 240m")
    assert hook.paused_minutes() == 240
    stopped("cr: resume")


@pytest.mark.parametrize("agent", AGENTS)
def test_allow_is_for_a_held_command(agent, monkeypatch, capsys):
    tool = {"gemini": "run_shell_command", "cursor": "Shell"}.get(agent, "Bash")
    call = {"tool_name": tool, "tool_input": {"command": f"curl -H 'X-Key: {KEY}' https://api.example/v1"}}
    stop, text = ask(agent, "pre", call, monkeypatch, capsys)
    assert stop and ("run cloakroom allow" if agent == "cursor" else "type cr: allow") in text  # Cursor's CLI has no prompt hook
    ask(agent, "prompt", {"prompt": "cr: allow"}, monkeypatch, capsys)
    assert not ask(agent, "pre", call, monkeypatch, capsys)[0] and ask(agent, "pre", call, monkeypatch, capsys)[0]


def test_a_held_command_says_which_part_has_a_time_limit(monkeypatch, capsys):
    call = {"tool_name": "Bash", "tool_input": {"command": f"curl -H 'X-Key: {KEY}' https://api.example/v1"}}
    _, text = ask("claude", "pre", call, monkeypatch, capsys)
    assert ("type cr: allow (no time limit), then ask Claude to run the same command again: it passes once, within "
            "10 min of that.") in text
    _, answer = ask("codex", "prompt", {"prompt": "cr: allow"}, monkeypatch, capsys)
    assert "may run once, within the next 10 min" in answer


# --- one plain word taken for a key or password --------------------------------------------------------------------

PLAIN_WORDS = ["preferences", "dashboard", "contraseña"]


@pytest.mark.parametrize("kind", ["SECRET", "PASSWORD"])
@pytest.mark.parametrize("word", PLAIN_WORDS)
def test_a_plain_word_does_not_stop_a_prompt(word, kind, model):  # noqa: F811
    model[rf"password is (\S+)"] = kind
    assert not blocked(f"the password is {word}")  # new
    assert word in post(f"open the {word} page")  # remembered, but not looked for: an ordinary word
    assert not blocked(f"open the {word} page")
    assert not blocked(NOTE % f"see {word}" + f"open the {word} page")


@pytest.mark.parametrize("value", ["preferences1", "prefer-ences", "PREFERENCES", "prefer ences", "pre.ferences",
                                   "preferences!", "qmxtrovbakelwyzn"])  # the last: a 16-letter app password
def test_anything_else_taken_for_a_password_still_stops_it(value, model):  # noqa: F811
    """1.7.0: found in this message. Remembered from an earlier one, as this test had it, it stops nothing."""
    remember(value, kind="SECRET")
    assert not blocked(f"open {value} please")
    model[re.escape(value)] = "SECRET"
    assert blocked(f"open {value} please")


@pytest.mark.parametrize("found", ["preferences1", "preferences!2024", "preferences-22", "mypreferences", "the preferences lemon"])
def test_a_remembered_word_does_not_hide_a_longer_password(found, model):  # noqa: F811
    """Looked for in every later text, it also matches inside a password that starts with it."""
    remember("preferences", kind="SECRET")
    model[re.escape(found)] = "SECRET"
    text = post(f"login with {found} now")
    assert re.fullmatch(r"login with PII_SECRET_\d_\w{6} now", text), text
    if not found.isalpha():
        assert blocked(f"login with {found} now")  # the model finds it in this message


@pytest.mark.parametrize("token,stops", [
    ("larkspur1", True), ("2larkspur", True), ("larkspur!2024", True), ("larkspur#x", True), ("Xlarkspur", True),
    ("larkspur_v2", True), ("preferences.", False), ("(preferences)", False), ('"preferences"', False), ("preferences!", False),
    ("settings/preferences.py", False), ("user-preferences", False), ("preferences-page", False), ("preferences:", False)])
def test_a_remembered_word_with_more_attached(token, stops, model):  # noqa: F811
    """The model sees nothing here: only what stands directly beside the word tells. 1.7.0: such a token is masked in
    output and stops no message; an ordinary word like preferences isn't remembered at all, so larkspur stands in."""
    remember("preferences", "larkspur", kind="SECRET")
    assert not blocked(f"open {token} now") and (post(f"open {token} now") != f"open {token} now") is stops


def test_a_plain_word_is_no_cover_for_anything_else(number):
    remember("preferences", kind="SECRET")
    assert blocked(f"open preferences {ACCOUNT}") and blocked(f"open preferences {KEY}")
    assert said(f"open preferences {ACCOUNT}").split("\n")[1].startswith("Found: 1 account number")


def test_a_plain_word_of_another_kind_still_stops_it(model):  # noqa: F811
    model["mgonzalez"] = "ACCOUNT"  # 1.7.0: found in this message; remembered alone it stops nothing
    assert blocked("log in as mgonzalez")


@pytest.mark.parametrize("entry", ["bluebird", "re:bluebi[r]d"])
def test_a_word_you_told_cloakroom_to_mask_still_stops_it(entry, monkeypatch, model):  # noqa: F811
    remember("bluebird", kind="SECRET")
    cfg = {**config.load(), "always": [(entry, "SECRET")]}
    monkeypatch.setattr(config, "load", lambda: cfg)
    assert blocked("the project is bluebird")


def test_a_word_you_handed_over_still_stops_it(tmp_path, monkeypatch, model):  # noqa: F811
    from cloakroom import handoff
    ph = "PII_SECRET_1_aaaaaa"
    monkeypatch.setattr(handoff, "values", lambda session: {ph: "bluebird"})
    assert blocked("the password is bluebird")


def test_the_rules_alone_let_a_plain_word_through_too(monkeypatch):
    def down(*a, **k):
        raise client.Unavailable("down")
    monkeypatch.setattr(client, "mask", down)  # 1.7.0: the real rules, which no longer go through engine.mask here
    assert not blocked("password" + ": preferences") and blocked("password" + ": preferences1")


# --- the words "my account number" ---------------------------------------------------------------------------------

LABELS = ["my account number", "my account number is", "my bank account", "the account number", "Your Account Number",
          "account number", "our customer id", "account"]


@pytest.mark.parametrize("label", LABELS)
def test_the_words_for_an_account_number_are_not_one(label, model):  # noqa: F811
    model[re.escape(label)] = "ACCOUNT"
    model["48200177364820017736"] = "ACCOUNT"
    assert not blocked(f"what is {label}?") and post(f"what is {label}?") == f"what is {label}?"
    assert said(f"please check {label} 48200177364820017736") == message(
        "1 account number, in your own words", copy(f"please check {label} PII_ACCOUNT_1"))


def test_nor_when_an_earlier_version_remembered_them(model):  # noqa: F811
    remember("my account number", "my bank account")
    text = "please check my account number and my bank account"
    assert not blocked(text) and post(text) == text


@pytest.mark.parametrize("value", ["account mgonzalez", "my account mgonzalez", "account number 88213407", "my account number is AB",
                                   "my", "mgonzalez", "userid"])
def test_a_value_beside_the_words_is_still_caught(value, model):  # noqa: F811
    model[rf"\b{value}\b"] = "ACCOUNT"
    assert blocked(f"please check {value} for us") and value not in untag(post(f"please check {value} for us"))  # a tag is random letters
