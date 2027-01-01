"""1.6.2: a page stopped only for its web address asks you once, and cr: allow releases it where no question shows. A key,
a number or personal data in the call, also inside the address, is still refused. The model is a stand-in; every
address and value is invented."""
import json
from urllib.parse import quote

import pytest
from test_commit_check import KEY
from test_false_alarms_162 import model  # noqa: F401  (a fixture)

from cloakroom import client, config, engine, handoff, hook
from cloakroom.vault import Vault

SITE = "www.quilt-club.net"
PAGE = f"https://{SITE}/groups/73519/posts/88264/"
NAV, BATCH = "mcp__claude-in-chrome__navigate", "mcp__claude-in-chrome__browser_batch"


@pytest.fixture
def links(model, monkeypatch):  # noqa: F811
    monkeypatch.setattr(client, "look", lambda texts, session: engine.kinds_in(texts, handoff.vault_for(session)))
    model[r'https://www\.quilt-club\.net/[^"\s]*'] = "URL"
    return model


def batch(*urls, extra=()):
    return {"actions": [{"name": "navigate", "input": {"url": u, "tabId": 7}} for u in urls]
            + [{"name": "get_page_text", "input": {"tabId": 7}}, *extra]}


def call(tool, args, mode="auto", session="t"):
    """(the decision, its reason): "runs" when nothing stops the call."""
    out = hook.handle("pre", {"session_id": session, "cwd": ".", "tool_name": tool, "tool_input": args,
                              **({"permission_mode": mode} if mode else {})})
    h = (out or {}).get("hookSpecificOutput") or {}
    return h.get("permissionDecision", "runs"), h.get("permissionDecisionReason", "")


def allow(session="t"):
    hook.handle("prompt", {"session_id": session, "cwd": ".", "prompt": "cr: allow"})


OPENS = [(NAV, {"url": PAGE, "tabId": 7}), ("mcp__Claude_Browser__navigate", {"url": PAGE}),
         ("mcp__Claude_Browser__preview_start", {"url": PAGE}), ("WebFetch", {"url": PAGE, "prompt": "What is it about?"}),
         ("WebFetch", {"url": PAGE, "prompt": f"Summarize {PAGE}"}),
         ("mcp__plugin_playwright_playwright__browser_navigate", {"url": PAGE}), (BATCH, batch(PAGE))]


@pytest.mark.parametrize("tool,args", OPENS, ids=range(len(OPENS)))
def test_a_page_stopped_for_its_address_asks_you(tool, args, links):
    decision, why = call(tool, args)
    assert decision == "ask" and SITE in why and "may carry something private" in why and "send" in why
    assert "88264" not in why and "groups" not in why and "cr: allow" not in why  # the site, never the address


@pytest.mark.parametrize("mode", ["bypassPermissions", "dontAsk", None])
@pytest.mark.parametrize("which", [0, 3, 6])
def test_where_no_question_shows_it_waits_for_allow(which, mode, links):
    tool, args = OPENS[which]
    decision, why = call(tool, args, mode)
    assert decision == "deny" and "type cr: allow" in why and SITE in why and "88264" not in why
    assert call(tool, args, mode)[0] == "deny"
    allow()
    assert call(tool, args, mode)[0] == "runs" and call(tool, args, mode)[0] == "deny"  # once


def test_allow_covers_that_address_only(links):
    call(NAV, {"url": PAGE}, None)
    allow()
    assert call(NAV, {"url": PAGE + "comments/"}, None)[0] == "deny"


def test_a_batch_names_every_site(links):
    links[r'https://quilt-patterns\.net/[^"\s]*'] = "URL"
    decision, why = call(BATCH, batch(PAGE, "https://quilt-patterns.net/p/9", PAGE + "2"))
    assert decision == "ask" and why.count(SITE) == 1 and "quilt-patterns.net" in why


# --- still refused, with no question --------------------------------------------------------------------------------

EMAIL = "o.vashti@quillmere.net"
INSIDE = {"in the query": f"?t={KEY}", "in the path": f"u/{KEY}/", "email": f"?mail={quote(EMAIL)}", "email after #": f"#{quote(EMAIL)}",
          "email with no name": f"?{quote(EMAIL)}", "email twice encoded": f"?mail={quote(quote(EMAIL))}"}


@pytest.mark.parametrize("inside", INSIDE)
@pytest.mark.parametrize("kind", ["nav", "batch", "fetch"])
def test_data_the_rules_find_inside_the_address_is_refused(inside, kind, links):
    url = PAGE + INSIDE[inside]
    tool, args = {"nav": (NAV, {"url": url}), "batch": (BATCH, batch(url)), "fetch": ("WebFetch", {"url": url, "prompt": "x"})}[kind]
    decision, why = call(tool, args)
    assert decision == "deny" and "cr: allow" not in why
    allow()
    assert call(tool, args)[0] == "deny"


@pytest.mark.parametrize("found,url,kind", [
    ("Ann Okafor", "?q=Ann%20Okafor", "PERSON"), ("Ann Okafor", "u/Ann+Okafor", "PERSON"), ("Ann Okafor", "#Ann%20Okafor", "PERSON"),
    ("mgonzalez", "?ref=7&who=mgonzalez", "ACCOUNT"), ("12 Quill Lane", "?to=12%20Quill%20Lane", "ADDRESS"),
    ("bluebird", "?bluebird", "SECRET")], ids=range(6))
def test_data_only_the_model_finds_inside_the_address_is_stopped(found, url, kind, links):
    """The model calls the whole address a URL, and that longest finding hides what is in it: each piece is read alone.
    A name or an account number there stops the call once (test_outgoing_retry.py), any other kind is refused."""
    links[rf"^{found}$"] = kind
    decision, why = call(NAV, {"url": PAGE + url})
    assert decision == "deny" and ("the same call again" in why) is (kind in ("PERSON", "ACCOUNT"))


def test_a_number_that_only_its_name_gives_away_is_refused(links):
    """Alone the digits say nothing: the address is also read as a whole."""
    digits = "10200003"
    check = -sum(int(d) * w for d, w in zip(digits, (3, 7, 1) * 3)) % 10  # an invented number with a valid check digit
    decision, why = call(NAV, {"url": f"{PAGE}?routing_number={digits}{check}"})
    assert decision == "deny" and "cr: allow" not in why


def test_other_data_seen_only_in_the_whole_call_is_stopped(model):  # noqa: F811
    """Read alone the piece looks harmless; the first reading, with what stands around it, still counts."""
    model[r"kestrel(?=/a)"] = "PERSON"
    decision, why = call(NAV, {"url": "https://www.quilt-club.net/kestrel/a"})
    assert decision == "deny" and "the same call again" in why


def test_a_finding_that_is_more_than_the_address_is_refused(links):
    """One address could be asked about; the other finding runs on into the rest of the step, so nothing is assumed."""
    links[r'https://quilt-patterns\.net/a", "tabId": 7'] = "URL"
    assert call(BATCH, batch(PAGE, "https://quilt-patterns.net/a"))[0] == "deny"


def test_the_same_address_typed_into_a_page_is_refused(links):
    typed = {"name": "computer", "input": {"action": "type", "text": PAGE}}
    assert call(BATCH, batch(PAGE, extra=[typed]))[0] == "deny"


def test_what_was_found_in_a_piece_is_not_remembered(links):
    """It is a second look at an address you may allow, with more misreadings: it must not mark later texts."""
    links[r"^88264$"] = "ACCOUNT"
    assert call(NAV, {"url": PAGE})[0] == "deny"
    assert "88264" not in Vault(config.vault_path("t")).by_value


@pytest.mark.parametrize("extra", [{"name": "form_input", "input": {"ref": "r1", "value": "Ann Okafor"}},
                                   {"name": "computer", "input": {"action": "type", "text": f"see {PAGE}x"}}], ids=["name", "link"])
def test_anything_else_in_the_call_is_stopped(extra, links):
    links["Ann Okafor"] = "PERSON"
    assert call(BATCH, batch(PAGE, extra=[extra]))[0] == "deny"
    assert "the same call again" in call(BATCH, batch(PAGE, extra=[extra]), None)[1]


def test_a_sign_in_inside_the_address_is_refused(links):
    links[r'https://[^"\s]*'] = "URL"
    assert call(NAV, {"url": f"https://quill@{SITE}/a"})[0] == "deny"


ELSEWHERE = [("mcp__crm__create_note", {"url": PAGE}), ("mcp__crm__create_note", {"text": f"see {PAGE}"}),
             ("Agent", {"prompt": f"read {PAGE}"}), ("mcp__claude-in-chrome__javascript_tool", {"text": f"fetch('{PAGE}')"})]


@pytest.mark.parametrize("which", range(4))
def test_a_link_sent_anywhere_else_is_stopped(which, links):
    tool, args = ELSEWHERE[which]
    assert call(tool, args)[0] == "deny" and "the same call again" in call(tool, args, None)[1]


def test_a_remembered_value_in_the_address_is_refused(links):
    Vault(config.vault_path("t")).placeholder("mgonzalez", "ACCOUNT")
    decision, why = call(NAV, {"url": PAGE + "mgonzalez"})
    assert decision == "deny" and "mgonzalez" not in why


def test_a_plain_page_still_opens(links):
    assert call(NAV, {"url": "https://docs.python.org/3/library/json.html"})[0] == "runs"


def test_two_holds_on_one_call_can_both_be_allowed(links):
    """An unapproved site is held too: your two answers must add up, not take turns."""
    config.private_dir()
    (config.HOME / "config.json").write_text(json.dumps({"egress": "allowlist"}))
    seen = []
    for _ in range(4):
        decision, why = call(NAV, {"url": PAGE}, None)
        seen.append(decision)
        if decision == "runs":
            break
        allow()
    assert seen == ["deny", "deny", "runs"]
    assert call(NAV, {"url": PAGE}, None)[0] == "deny"


@pytest.mark.parametrize("address,site", [
    ("https://a-site.net/x", "a-site.net"), ("a-site.net/x", "a-site.net"), ("a-site.net:8080/x", "a-site.net"), ("HTTP://A-Site.net", "a-site.net"),
    ("https://me@a-site.net/x", ""), ("https://good.net\\@a-site.net/x", ""), ("data:text/html,hello", ""), ("https:a-site.net/x", ""),
    ("javascript:fetch('https://a-site.net/x')", ""), ("view-source:https://a-site.net/x", ""), ("file:///etc/hosts", ""), ("ftp://a-site.net/x", ""),
("https://[a-site.net/x", ""), ("", "")])
def test_the_site_named_is_the_one_the_browser_opens(address, site):
    assert hook._address_parts(address)[0] == site  # "": not a page to ask about, refused as before


def test_the_second_look_through_the_service_stores_nothing(monkeypatch):
    import threading
    from http.server import ThreadingHTTPServer
    from cloakroom import daemon
    srv = ThreadingHTTPServer(("127.0.0.1", 0), daemon.Handler)
    srv.mode = "rules"
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    monkeypatch.setenv("CLOAKROOM_MODE", "full")
    monkeypatch.setenv("CLOAKROOM_PORT", str(srv.server_address[1]))
    monkeypatch.setattr(client, "start_background", lambda *a: pytest.fail("a second service was started"))
    try:
        assert client.look(["groups", EMAIL], "look") == {"EMAIL"} and client.look(["groups"], "look") == set()
    finally:
        srv.shutdown()
        daemon.VAULTS.clear()
    assert not Vault(config.vault_path("look")).by_value


# --- "read the file directly" after a direct read --------------------------------------------------------------------

def withheld(tool, args, session="w"):
    Vault(config.vault_path(session)).placeholder(KEY, "SECRET")
    text = f"first line\n{' '.join(KEY)}\nlast line\n"
    resp = {"type": "text", "file": {"filePath": "/x/notes.md", "content": text}} if tool == "Read" else {"stdout": text}
    out = hook.handle("post", {"session_id": session, "cwd": ".", "tool_name": tool, "tool_input": args, "tool_response": resp})
    return json.dumps(out["hookSpecificOutput"]["updatedToolOutput"])


def test_a_withheld_read_does_not_say_to_read_the_file(monkeypatch):
    monkeypatch.setattr("cloakroom.decode.places", lambda *a, **k: [])  # a value that can't be placed
    said = withheld("Read", {"file_path": "/x/notes.md"})
    assert "withheld" in said and "Read the file directly" not in said and " ".join(KEY[:5]) not in said
    assert "smaller parts (offset and limit)" in said and "open the file" in said


def test_a_withheld_command_still_does(monkeypatch):
    monkeypatch.setattr("cloakroom.decode.places", lambda *a, **k: [])  # a value that can't be placed
    assert "Read the file directly instead" in withheld("Bash", {"command": "cat /x/notes.md"})


def test_the_smaller_part_it_points_to_comes_through():
    withheld("Read", {"file_path": "/x/notes.md"})
    out = hook.handle("post", {"session_id": "w", "cwd": ".", "tool_name": "Read", "tool_input": {"file_path": "/x/notes.md", "limit": 1},
                               "tool_response": {"type": "text", "file": {"filePath": "/x/notes.md", "content": "first line\n"}}})
    assert "withheld" not in json.dumps(out)
