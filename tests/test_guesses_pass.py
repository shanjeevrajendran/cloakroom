"""1.7.1: what only the local model takes for private data no longer stops a call that goes out. The one exception is a web
address that is opened: a page could use it to make Claude carry data out. The model is a stand-in; every value is made up."""
import pytest
from test_outgoing_retry import CARD, CHROME, EMAIL, KEY, SSN, TAB, allow, model, pre  # noqa: F401

from cloakroom import config, handoff, hook

MODES = ["auto", "default", "bypassPermissions", "dontAsk", None]
NAME = "Quill " + "Vantor"
PAGE = "https://quillmere-desk.net/groups/orbit?ref=7731"
GUESSES = {"PERSON": NAME, "ADDRESS": "Tarnhof 14, Ebbelstadt", "PHONE": "64752" + "38841", "ACCOUNT": "88" + "2640917", "SECRET": "lantern",
           "PASSWORD": "Sunflower7", "URL": PAGE, "EMAIL": "quill at vantor"}


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("kind", GUESSES)
@pytest.mark.parametrize("tool", ["SendMessage", "mcp__crm__note", "WebSearch", "SubagentHandback"])
def test_a_guess_goes_out(tool, kind, mode, model):  # noqa: F811
    model[GUESSES[kind]] = kind
    assert pre(tool, {"text": f"see {GUESSES[kind]} there"}, mode)[0] == "runs"
    assert "only a guess" in hook._NOTE[0] and GUESSES[kind] not in hook._NOTE[0]  # found, and the log says so without the value


@pytest.mark.parametrize("sure", [KEY, CARD, SSN, "password: Tarnbrook-88x"])
@pytest.mark.parametrize("mode", MODES)
def test_a_guess_takes_nothing_sure_along(sure, mode, model):  # noqa: F811
    model[NAME] = "PERSON"
    args = {"text": f"{NAME} {sure}"}
    assert pre("SendMessage", args, mode)[0] == "deny"
    allow()
    assert pre("SendMessage", args, mode)[0] == "deny"


@pytest.mark.parametrize("found", ["rule", "seen", "mine"])
def test_a_rule_a_value_seen_before_and_your_list_still_stop(found, model, monkeypatch):  # noqa: F811
    value = {"rule": EMAIL, "seen": "88" + "2640917", "mine": "Tarnbrook"}[found]
    model[NAME] = "PERSON"
    if found == "seen":
        handoff.vault_for("t").placeholder(value, "ACCOUNT")
    if found == "mine":
        monkeypatch.setattr(config, "load", lambda real=config.load: {**real(), "always": [("Tarnbrook", "PERSON")]})
    assert pre("SendMessage", {"text": f"{NAME} {value}"}, None)[0] == "deny"


OPENS = [(CHROME + "navigate", {"url": PAGE, "tabId": TAB}), ("WebFetch", {"url": PAGE, "prompt": "What is it about?"}),
         (CHROME + "browser_batch", {"actions": [{"name": "navigate", "input": {"url": PAGE, "tabId": TAB}}]})]


@pytest.mark.parametrize("tool,args", OPENS, ids=["navigate", "fetch", "batch"])
@pytest.mark.parametrize("mode", MODES)
def test_a_guess_in_an_address_that_is_opened_still_stops(tool, args, mode, model):  # noqa: F811
    model[PAGE] = "URL"
    assert pre(tool, args, mode)[0] in ("ask", "deny")


def test_a_guess_beside_an_address_that_is_opened(model):  # noqa: F811
    model[NAME] = "PERSON"
    assert pre("WebFetch", {"url": "https://example.org/a", "prompt": f"find {NAME}"})[0] == "runs"
    assert pre("WebFetch", {"url": f"https://example.org/a?q={NAME}", "prompt": "look"})[0] == "deny"
