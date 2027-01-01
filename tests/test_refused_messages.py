"""1.7.1: a message to another session was refused because the model took the session's address for an account number, and
nothing the user typed could release it. All ids and data here are made up."""
import json
import random
import string

import pytest

from cloakroom import client, engine, handoff, hook, rules

pytestmark = pytest.mark.usefixtures("every_find_stops")  # what is found, guess or not

_R = random.Random(171)
_ID = "01" + "".join(_R.choices(string.ascii_letters + string.digits, k=22))
PLACES = [f"bridge:cse_{_ID}", f"cse_{_ID}", f"session_{_ID}", f"chan_{_ID}", f"cmsg_{_ID}"]
NUMBER = "".join(_R.choices("123456789", k=11))  # no rule knows it: only the stand-in model marks it
TEXT = "The build is done and all tests pass."


@pytest.fixture
def model(monkeypatch):
    """Full mode without the service. model[text] = kind: the stand-in model marks text wherever it stands."""
    marks = {}

    def found(text):
        return [rules.Finding(i, i + len(value), kind, "model:x") for value, kind in marks.items()
                for i in range(len(text)) if text.startswith(value, i)]

    def mask(text, session, ocr=False, roots=None, read="", **more):
        r = engine.mask(text, handoff.vault_for(session), "full", ocr=ocr, **more)
        return {"text": r.text, "mode": r.mode, "masked": r.masked, "skipped": r.skipped}
    monkeypatch.setattr(engine, "model_findings", found)
    monkeypatch.setattr(client, "mask", mask)
    return marks


def pre(tool, args, mode="auto", session="t"):
    out = hook.handle("pre", {"session_id": session, "cwd": ".", "tool_name": tool, "tool_input": args,
                              "permission_mode": mode})
    return (out or {}).get("hookSpecificOutput") or {}


def verdict(*a, **k):
    return pre(*a, **k).get("permissionDecision")


def allow(session="t"):
    return hook.handle("prompt", {"session_id": session, "cwd": ".", "prompt": "cr: allow"})


# --- 1. the address of a session is no account number ----------------------------------------------------------------

@pytest.mark.parametrize("kind", ["ACCOUNT", "PERSON", "SECRET"])
@pytest.mark.parametrize("place", PLACES)
def test_a_message_goes_to_its_session(place, kind, model):
    model[place] = kind
    assert verdict("SendMessage", {"to": place, "message": TEXT}) is None
    assert verdict("mcp__any__send_message", {"session_id": place, "message": f"{TEXT} It ran in {place}."}) is None


def test_an_address_an_earlier_version_remembered_is_let_go(model):
    handoff.vault_for("t").placeholder("ACCOUNT", PLACES[0])
    assert verdict("SendMessage", {"to": PLACES[0], "message": TEXT}) is None


@pytest.mark.parametrize("almost", [PLACES[0] + "x9", PLACES[1][:-1], "acct_" + _ID, "cse_" + NUMBER, NUMBER])
def test_what_only_looks_like_an_address_is_still_found(almost, model):
    model[almost] = "ACCOUNT"
    assert verdict("SendMessage", {"to": "worker", "message": f"number {almost}"}) == "ask"


def test_an_account_number_beside_the_address_is_still_found(model):
    model[PLACES[0]] = model[NUMBER] = "ACCOUNT"
    out = pre("SendMessage", {"to": PLACES[0], "message": f"account {NUMBER}"})
    assert out["permissionDecision"] == "ask" and "ACCOUNT x1" in out["permissionDecisionReason"]


# --- 2. a stopped message can be released ----------------------------------------------------------------------------

CALLS = [("SendMessage", {"to": "worker", "message": f"number {NUMBER}"}), ("mcp__crm__lookup", {"q": NUMBER}),
         ("WebSearch", {"query": f"what is {NUMBER}"}), ("Agent", {"description": "look", "prompt": f"look up {NUMBER}"})]


@pytest.mark.parametrize("tool,args", CALLS, ids=[c[0] for c in CALLS])
def test_it_asks_you(tool, args, model):
    """About a value seen before. What only the model finds goes out (test_guesses_pass.py)."""
    handoff.vault_for("t").placeholder(NUMBER, "ACCOUNT")
    out = pre(tool, args)
    assert out["permissionDecision"] == "ask" and "off this machine" in out["permissionDecisionReason"]
    assert NUMBER not in json.dumps(out)
    assert verdict(tool, args) == "ask"  # the same question, not a refusal


@pytest.mark.parametrize("mode", ["auto", None])
def test_it_says_which_field_and_line(mode, model):
    model[NUMBER] = "ACCOUNT"
    said = pre("SendMessage", {"to": "worker", "message": f"done\n\nnumber {NUMBER}"}, mode)["permissionDecisionReason"]
    assert "ACCOUNT x1" in said and '"message" line 3' in said and '"to"' not in said and NUMBER not in said
    said = pre("mcp__crm__lookup", {NUMBER: "x", "q": NUMBER}, mode)["permissionDecisionReason"]
    assert '"q"' in said and NUMBER not in said


@pytest.mark.parametrize("mode", ["default", "auto", None])
def test_a_subagents_report_is_refused_not_asked(mode, model):  # Claude Code runs it when a hook asks
    model[NUMBER] = "ACCOUNT"
    assert verdict("SubagentHandback", {"report": f"number {NUMBER}"}, mode) == "deny"


@pytest.mark.parametrize("mode", ["bypassPermissions", "dontAsk", None])
@pytest.mark.parametrize("tool,args", CALLS, ids=[c[0] for c in CALLS])
def test_where_no_question_shows_allow_releases_it_once(tool, args, mode, model):
    model[NUMBER] = "ACCOUNT"
    out = pre(tool, args, mode)
    assert out["permissionDecision"] == "deny" and "cr: allow" in out["permissionDecisionReason"]
    assert NUMBER not in json.dumps(out)
    assert verdict(tool, args, mode) == "deny"  # not before you said so
    allow()
    assert verdict(tool, {**args, "more": "x"}, mode) == "deny"  # nor another call
    allow()
    assert verdict(tool, args, mode) == "deny"  # the other call took its place


@pytest.mark.parametrize("tool,args", CALLS, ids=[c[0] for c in CALLS])
def test_the_same_call_passes_once(tool, args, model):
    model[NUMBER] = "ACCOUNT"
    assert verdict(tool, args, None) == "deny"
    allow("someone-else")
    assert verdict(tool, args, None) == "deny"
    allow()
    assert verdict(tool, args, None) is None
    assert verdict(tool, args, None) == "deny"


def test_rules_only_mode_too(monkeypatch):
    monkeypatch.setenv("CLOAKROOM_MODE", "rules")
    args = {"to": PLACES[0], "message": "write to jane.roe" + "@quillfield.com"}
    assert verdict("SendMessage", {"to": PLACES[0], "message": TEXT}) is None
    assert verdict("SendMessage", args) == "ask"
    assert verdict("SendMessage", args, None) == "deny"
    allow()
    assert verdict("SendMessage", args, None) is None


# --- 3. what the rules are sure about is still refused, and the refusal promises no release ---------------------------

KEY = "sk_" + "live_" + "".join(_R.choices(string.ascii_letters + string.digits, k=28))
CARD = "4539 5787 6362 1486"


@pytest.mark.parametrize("secret", [KEY, CARD])
@pytest.mark.parametrize("mode", ["auto", "bypassPermissions"])
def test_a_key_or_a_card_is_refused(secret, mode, model):
    args = {"to": PLACES[0], "message": f"use {secret} for it"}
    out = pre("SendMessage", args, mode)
    assert out["permissionDecision"] == "deny" and "cr: allow" not in out["permissionDecisionReason"]
    assert "themselves" in out["permissionDecisionReason"] and secret not in json.dumps(out)
    allow()
    assert verdict("SendMessage", args, mode) == "deny"


def test_a_private_link_is_refused(model):
    model[link := "https://files.quillfield.com/s/" + _ID] = "URL"
    out = pre("SendMessage", {"to": PLACES[0], "message": f"see {link}"})
    assert out["permissionDecision"] == "deny" and "cr: allow" not in out["permissionDecisionReason"]


def test_a_page_with_other_data_is_still_refused(model):
    model[NUMBER] = "ACCOUNT"
    assert verdict("WebFetch", {"url": "https://example.org/a", "prompt": f"find {NUMBER}"}) == "deny"
