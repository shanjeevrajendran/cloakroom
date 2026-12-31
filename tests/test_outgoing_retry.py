"""1.7.1: harmless calls and git output that were stopped on 2026-12-23 to 29, and what happens to a call that only the local
model objects to: it is stopped once, and the same call sent again passes. The model is a stand-in that makes the same
mistakes; every value is made up."""
import json
import random
import string
import subprocess
import time

import pytest

from cloakroom import client, config, decode, engine, handoff, hook, hookcall, rules
from cloakroom.vault import Vault

R = random.Random(1712)
OWNER = "quillmere-dev"
KEY = "sk_" + "live_" + "".join(R.choices(string.ascii_letters + string.digits, k=28))
CARD, SSN = "4532" + "015112830366", "518-47-" + "2913"
EMAIL = "o.vashti@" + "quillmere.net"
TAB = 1893274651
CHROME = "mcp__claude-in-chrome__"
SAY = {"to": "worker", "message": "ask Ann Okafor about it"}


@pytest.fixture
def model(monkeypatch):
    """Full mode without the service. model[text] = kind: the stand-in model marks text wherever it stands."""
    marks = {}

    def found(text):
        return [rules.Finding(i, i + len(v), kind, "model:x") for v, kind in marks.items()
                for i in range(len(text)) if text.startswith(v, i)]

    def mask(text, session, ocr=False, roots=None, read="", **more):
        r = engine.mask(text, handoff.vault_for(session), "full", always=config.load()["always"], ocr=ocr, roots=roots or (), **more)
        return {"text": r.text, "mode": r.mode, "masked": r.masked, "skipped": r.skipped}
    monkeypatch.setattr(engine, "model_findings", found)
    monkeypatch.setattr(client, "mask", mask)
    monkeypatch.setattr(client, "look", lambda pieces, session: engine.kinds_in(pieces, None, "full"))
    return marks


@pytest.fixture
def clock(monkeypatch):
    now = [time.time()]
    monkeypatch.setattr(hookcall.time, "time", lambda: now[0])

    def later(seconds=5):
        now[0] += seconds
    return later


@pytest.fixture
def repo(tmp_path):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    subprocess.run(["git", "-C", str(tmp_path), "remote", "add", "origin", f"git@github.com:{OWNER}/lantern.git"], check=True)
    return tmp_path


def pre(tool, args, mode="auto", session="t", cwd="."):
    out = hook.handle("pre", {"session_id": session, "cwd": str(cwd), "tool_name": tool, "tool_input": args, "permission_mode": mode})
    h = (out or {}).get("hookSpecificOutput") or {}
    return h.get("permissionDecision", "runs"), h.get("permissionDecisionReason", "")


def post(text, session="t", cwd="."):
    out = hook.handle("post", {"session_id": session, "cwd": str(cwd), "tool_name": "Bash", "tool_input": {"command": "git log"},
                               "tool_response": {"stdout": text}})
    return ((out or {}).get("hookSpecificOutput") or {}).get("updatedToolOutput", {"stdout": text})["stdout"]


def allow(session="t"):
    hook.handle("prompt", {"session_id": session, "cwd": ".", "prompt": "cr: allow"})


def step(action, **more):
    return {"name": "computer", "input": {"action": action, "tabId": TAB, **more}}


# --- the four reports -------------------------------------------------------------------------------------------------

def test_1_typing_your_own_repository_into_a_page(model, repo):
    typed = f"{OWNER}/lantern-plugin@directory"
    model.update({'type': "PERSON", "Return": "PERSON", typed: "PERSON", "directory": "DATE", OWNER: "PERSON"})
    steps = {"actions": [step("left_click", coordinate=[640, 412]), step("type", text=typed), step("key", text="Return")]}
    assert pre(CHROME + "browser_batch", steps, cwd=repo) == ("runs", "")


@pytest.mark.parametrize("query,site,kind", [
    ("from:orchard-news-q.net reply newer_than:5d", "orchard-news-q.net", "EMAIL"), ("from:harborpost-q.net newer_than:5d", "harborpost-q.net", "EMAIL"),
    ("from:writersden-q.net newer_than:5d", "writersden-q.net", "URL"), ("to:writersden-q.net", "to:writersden-q.net", "URL"), ("x site:writersden-q.net y", "writersden-q.net", "URL")])
def test_2_a_site_in_a_mail_search(query, site, kind, model):
    model[site] = kind
    assert pre("mcp__gmail__search_threads", {"query": query}) == ("runs", "")


@pytest.mark.parametrize("word", ["lantern", "quillmere.net", "comment newer"])
def test_2_an_email_needs_an_at(word, model):
    model[word] = "EMAIL"
    assert pre("mcp__gmail__search_threads", {"query": f"about {word} today"}) == ("runs", "")
    assert post(f"about {word} today") == f"about {word} today"


@pytest.mark.parametrize("before", [False, True])
def test_3_a_tab_number_taken_for_an_account_once(before, model):
    if before:  # the model's one mistake used to follow the number through the session
        handoff.vault_for("t").placeholder(str(TAB), "ACCOUNT")
    model.update({str(TAB): "ACCOUNT", "[512, 300]": "ADDRESS"})
    assert pre(CHROME + "computer", {"action": "left_click", "coordinate": [512, 300], "tabId": TAB}) == ("runs", "")
    said = json.dumps({"tabId": TAB, "title": "x"})
    assert post(said) == said


LOG = "5e2a1b9 Merge pull request #37 from quillmere-dev/fix/a-b\n9c0d3e4 Fix the way it is cut\n1a2b3c4 Say so in the log of it\n"
REFLOG = ("5e2a1b9 HEAD@{1766973556 -0500}: commit: Fix the way it is cut\n9c0d3e4 HEAD@{1766970001 -0500}: checkout: moving on\n")


def test_4_git_output_comes_through(model, repo):
    handoff.vault_for("t").placeholder("1766973556", "ACCOUNT")
    model.update({"#37": "ACCOUNT", "Fixthewayitis": "PERSON", "theis": "PERSON", OWNER: "PERSON", "1766973556": "ACCOUNT",
                  "1766970001": "ACCOUNT", "-0500": "ACCOUNT"})
    model.pop("#37")
    refs = "5e2a1b9c0d3e4f5a6b7c8d9e0f1a2b3c4d5e6f7a\trefs/heads/main\n"
    for text in (LOG, REFLOG, refs, "On branch main\nnothing to commit, working tree clean\ntree clean: yes\n", LOG + REFLOG + refs):
        assert post(text, cwd=repo) == text


def test_a_log_line_is_no_dump_and_a_dump_still_is():
    assert decode.views(LOG) == []
    value = "Zx81-harbor-Quill"
    dump = "".join(f"{i:07o}   " + "   ".join(value[i:i + 16]) + "\n" for i in range(0, len(value), 16))
    assert value in decode.views(dump)[0]
    assert value in decode.views(LOG + dump)[0]


# --- what is private stays so -------------------------------------------------------------------------------------------

@pytest.mark.parametrize("text,kind", [
    ("write to o.vashti at quillmere dot net", "EMAIL"), ("from:orchard-news-q.net/in/o-vashti", "URL"), ("see quillmere.net", "URL"),
    ("account 1766973556", "ACCOUNT"), ("other-dev/lantern", "PERSON"), (f"{OWNER}/x-518472913", "ACCOUNT"), ("type", "PERSON")])
def test_the_same_words_elsewhere_still_count(text, kind, model, repo):
    model[text] = kind
    assert pre("SendMessage", {"to": "worker", "message": text}, cwd=repo)[0] == "deny"
    assert text not in post(f"so {text} it is", cwd=repo)


def test_an_address_at_your_own_name_is_still_an_email(model, repo):
    assert "PII_EMAIL" in post(f"mail {OWNER}@quillmere.net", cwd=repo)


def test_a_remembered_account_number_is_still_found_beside_a_tab_number(model):
    handoff.vault_for("t").placeholder("1766973556", "ACCOUNT")
    assert "1766973556" not in post('{"tabId": 1766973556, "note": "pay 1766973556"}').split("note")[1]


# --- stopped once, then the same call passes ----------------------------------------------------------------------------

MODES = ["auto", "default", "bypassPermissions", "dontAsk", None]


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("kind", ["PERSON", "DATE", "EMAIL", "URL", "ACCOUNT"])
@pytest.mark.parametrize("tool", ["SendMessage", "mcp__crm__note", "SubagentHandback"])
def test_a_guess_of_the_model_stops_the_call_once(tool, kind, mode, model, clock):
    value = {"EMAIL": "o.vashti at quillmere", "DATE": "3 May 1961", "URL": "quilt-club.net/a/b", "ACCOUNT": "QX7731902"}.get(kind, "Ann Okafor")
    model.update({value: kind, "Ann Okafor": "PERSON"})  # a date is private beside a name
    args = {"to": "worker", "message": f"see Ann Okafor, {value}"}
    decision, why = pre(tool, args, mode)
    assert decision == "deny" and "the same call again" in why and "cr: allow" in why and value not in why
    clock()
    assert pre(tool, args, mode)[0] == "runs"


def test_it_passes_one_time_and_only_unchanged_in_its_session_and_within_ten_minutes(model, clock):
    model["Ann Okafor"] = "PERSON"
    assert pre("SendMessage", SAY)[0] == "deny"
    clock()
    assert pre("SendMessage", {**SAY, "message": SAY["message"] + "!"})[0] == "deny"
    assert pre("SendMessage", SAY, session="other")[0] == "deny"
    assert pre("SendMessage", SAY)[0] == "runs"
    clock()
    assert pre("SendMessage", SAY)[0] == "deny"
    clock(601)
    assert pre("SendMessage", SAY)[0] == "deny"


def test_two_calls_stopped_together_both_pass_next(model, clock):
    model["Ann Okafor"] = "PERSON"
    other = {"q": "Ann Okafor"}
    assert pre("SendMessage", SAY)[0] == pre("SendMessage", SAY)[0] == pre("mcp__crm__lookup", other)[0] == "deny"
    clock()
    assert pre("SendMessage", SAY)[0] == pre("mcp__crm__lookup", other)[0] == "runs"


@pytest.mark.parametrize("args", [SAY, {"to": "worker", "message": f"write to {EMAIL}"}], ids=["a guess", "a rule"])
def test_allow_lets_the_same_call_run_once_and_holds_a_changed_one(args, model):
    model["Ann Okafor"] = "PERSON"
    assert pre("SendMessage", args, None)[0] == "deny"
    allow()
    assert pre("SendMessage", {**args, "message": args["message"] + "!"}, None)[0] == "deny"
    assert pre("SendMessage", args, None)[0] == "deny"  # the changed call took its place
    allow()
    assert pre("SendMessage", args, None)[0] == "runs"
    assert pre("SendMessage", args, None)[0] == "deny"


@pytest.mark.parametrize("found", ["rule", "seen", "mine"])
def test_what_a_rule_or_your_list_finds_needs_your_yes(found, model, clock, monkeypatch):
    value = {"rule": EMAIL, "seen": "QX77319023", "mine": "larkspur"}[found]
    model.update({"Ann Okafor": "PERSON"})
    if found == "seen":  # and the model doesn't find it here
        handoff.vault_for("t").placeholder(value, "ACCOUNT")
    if found == "mine":
        monkeypatch.setattr(config, "load", lambda real=config.load: {**real(), "always": [("larkspur", "PERSON")]})
    args = {"to": "worker", "message": f"Ann Okafor {value}"}
    for _ in range(3):
        assert pre("SendMessage", args, None)[0] == "deny"
        clock()
    if found != "mine":
        assert pre("SendMessage", args, "auto")[0] == "ask"


@pytest.mark.parametrize("secret", [KEY, CARD, SSN, "password: Zx81-harbor-Quill"])
@pytest.mark.parametrize("mode", MODES)
def test_a_key_a_card_a_password_is_refused_every_time(secret, mode, model, clock):
    model["Ann Okafor"] = "PERSON"
    args = {"to": "worker", "message": f"Ann Okafor {secret}"}
    for _ in range(3):
        decision, why = pre("SendMessage", args, mode)
        assert decision == "deny" and "the same call again" not in why and secret not in why
        clock()
    allow()
    assert pre("SendMessage", args, mode)[0] == "deny"


@pytest.mark.parametrize("inside", [EMAIL.replace("@", "%2540"), KEY])
def test_what_a_rule_finds_inside_an_address_is_refused_every_time(inside, model, clock):
    model[page := f"https://quilt-club.net/?m={inside}"] = "URL"
    for _ in range(3):
        assert pre(CHROME + "navigate", {"url": page, "tabId": TAB}, None)[0] == "deny"
        clock()


def test_the_file_of_held_calls_has_no_value(model):
    model["Ann Okafor"] = "PERSON"
    pre("SendMessage", SAY)
    assert "Okafor" not in hookcall._held_file().read_text() and Vault(config.vault_path("t")).by_value
