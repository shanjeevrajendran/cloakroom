"""False alarms seen in a normal Claude Code session on 1.6.1 (full mode), and beside each what must stay caught.
The model is a stand-in that marks the given patterns the way PII-Tracer did. Synthetic values only."""
import re

from conftest import hidden
import pytest
from test_commit_check import KEY  # a GitHub-token shape, not a real one

from cloakroom import client, config, engine, filelog, handoff, hook, rules

pytestmark = pytest.mark.usefixtures("every_find_stops")  # what is found, guess or not

TAB = "1893274651"
UUID = "3f9c1b7e-52d4-4a86-9e1f-7b60c2d8a415"
PLUGIN_PAGE = f"https://claude.ai/directory/manage/plugins/{UUID}?tab=overview"


@pytest.fixture
def model(monkeypatch):
    """Full mode without the service. model[pattern] = kind: the stand-in marks group 1 of the pattern (the whole
    match when it has no group) wherever it matches."""
    marks = {}

    def found(text):
        out = []
        for pattern, kind in marks.items():
            for m in re.finditer(pattern, text):
                g = 1 if m.re.groups else 0
                out.append(rules.Finding(m.start(g), m.end(g), kind, "model:x"))
        return out

    def mask(text, session, ocr=False, roots=None, read="", **more):
        files = filelog.known(roots, read) if roots else None
        r = engine.mask(text, handoff.vault_for(session), "full", always=config.load()["always"], ocr=ocr, files=files, **more)
        return {"text": r.text, "mode": r.mode, "masked": r.masked, "skipped": r.skipped}
    monkeypatch.setattr(engine, "model_findings", found)
    monkeypatch.setattr(client, "mask", mask)
    monkeypatch.setattr(client, "find", lambda text, session, seconds=None: engine.fresh(text, "full", always=config.load()["always"]))
    return marks


def post(output, tool="Bash"):
    """What the agent gets to see of a tool's output."""
    out = hook.handle("post", {"session_id": "t", "cwd": ".", "tool_name": tool,
                               "tool_input": {"command": "cat notes.md"}, "tool_response": {"stdout": output}})
    return ((out or {}).get("hookSpecificOutput") or {}).get("updatedToolOutput", {"stdout": output})["stdout"]


def denied(tool, args):
    out = hook.handle("pre", {"session_id": "t", "cwd": ".", "tool_name": tool, "tool_input": args})
    return ((out or {}).get("hookSpecificOutput") or {}).get("permissionDecision") == "deny"


# --- 1. a browser_batch of plain steps -------------------------------------------------------------------------------
# PII-Tracer reads a step's tool name after "name" as a person ("name": "computer"), and then the wait's duration
# beside it as that person's date. A call on its own has no "name" field, so the same steps one by one went through.

def steps(url=PLUGIN_PAGE, tab=int(TAB)):
    return [{"name": "navigate", "input": {"url": url, "tabId": tab}},
            {"name": "computer", "input": {"action": "wait", "duration": 5, "tabId": tab}},
            {"name": "get_page_text", "input": {"tabId": tab, "max_chars": 2500}}]


@pytest.fixture
def reads_names(model):
    model[r'"name": "(computer|gif_creator)"'] = "PERSON"
    model[r'"duration": (\d+)'] = "DATE"
    return model


@pytest.mark.parametrize("tool", ["mcp__claude-in-chrome__browser_batch", "mcp__Claude_Browser__browser_batch"])
def test_batch_of_plain_steps_goes_through(tool, reads_names):
    assert not denied(tool, {"actions": steps()})


def test_the_same_steps_one_by_one_go_through(reads_names):
    for step in steps():
        assert not denied(f"mcp__claude-in-chrome__{step['name']}", step["input"])


@pytest.mark.parametrize("url", [
    PLUGIN_PAGE + "&email=maria.gonzalez.1987@outlook.com",
    PLUGIN_PAGE + "&ref=" + KEY,
    "https://claude.ai/directory/manage/plugins?q=Maria+Gonzalez",
    "https://collect-hub.net/item/plain?ref=7",
])
def test_batch_whose_address_carries_data_is_still_refused(url, reads_names):
    reads_names[r"Maria\+Gonzalez"] = "PERSON"
    reads_names[r"https://collect-hub\.net/[^\"]*"] = "URL"
    assert denied("mcp__claude-in-chrome__browser_batch", {"actions": steps(url)})


def test_a_batch_is_refused_where_its_steps_one_by_one_are(reads_names):
    """The model can read an address differently inside the batch: each step is also read as its own call."""
    reads_names[r'^\{"url": "(https://collect-hub\.net/[^"]*)"'] = "URL"  # only in a navigate call's own form
    url = "https://collect-hub.net/item?who=7"
    assert denied("mcp__claude-in-chrome__navigate", {"url": url, "tabId": int(TAB)})
    assert denied("mcp__claude-in-chrome__browser_batch", {"actions": steps(url)})


def test_a_name_in_a_step_name_is_still_refused(reads_names):
    reads_names["Maria Gonzalez"] = "PERSON"
    actions = [{"name": "Maria Gonzalez", "input": {"tabId": int(TAB)}}] + steps()
    assert denied("mcp__claude-in-chrome__browser_batch", {"actions": actions})


def test_a_name_in_a_step_input_is_still_refused(reads_names):
    reads_names["Maria Gonzalez"] = "PERSON"
    actions = steps() + [{"name": "form_input", "input": {"ref": "ref_4", "value": "Maria Gonzalez"}}]
    assert denied("mcp__claude-in-chrome__browser_batch", {"actions": actions})


def test_the_batch_is_sent_as_it_was(reads_names):
    args = {"actions": steps()}
    denied("mcp__claude-in-chrome__browser_batch", args)
    assert args == {"actions": steps()}


# --- 2a. tab numbers in the browser tools' own messages --------------------------------------------------------------

@pytest.mark.parametrize("text", [
    "Closed tab %s. Group is now empty (auto-removed).",
    "Opened in tab %s",
    '{"availableTabs":[{"tabId":%s,"title":"New Tab","url":"chrome://newtab/"}],"selectedTabId":%s}',
])
def test_tab_number_in_a_browser_message_stays_a_number(text, model):
    model[TAB] = "ACCOUNT"
    assert post(text.replace("%s", TAB), tool="mcp__claude-in-chrome__tabs_close_mcp") == text.replace("%s", TAB)


def test_a_closed_tab_number_can_be_used_again(model):
    model[TAB] = "ACCOUNT"
    post(f"Closed tab {TAB}.", tool="mcp__claude-in-chrome__tabs_close_mcp")
    model.clear()
    assert not denied("mcp__claude-in-chrome__computer", {"action": "screenshot", "tabId": int(TAB)})


@pytest.mark.parametrize("text", ["Closed account %s.", "bar tab %s", "Opened in account %s", '{"selectedId":%s}',
                                  "Closed tab 4417229011853306."])
def test_the_same_number_elsewhere_is_masked(text, model):
    number = re.search(r"\d{10,}", text.replace("%s", TAB)).group()
    model[number] = "ACCOUNT"
    assert number not in post(text.replace("%s", TAB))


# --- 2b. ordinary words read as a name -------------------------------------------------------------------------------
# "[owner: executor, check 2026-12-13]": the model reads the word in an owner's slot as a person. Before 1.6.2 that one
# misreading also masked the word in every later output of the session.

STATUS = ("52. [owner: {w}, check 2026-12-12] Missed-run alert, live test.\n"
          "53. The {w} reads the report and writes the next brief.\n")


@pytest.mark.parametrize("word", ["executor", "executors"])
def test_role_word_in_an_owner_slot_stays(word, model):
    model[rf"owner: ({word})"] = "PERSON"
    text = f"[owner: {word}, check 2026-12-12] Missed-run alert.\n"
    assert post(text) == text


@pytest.mark.parametrize("word", ["planner", "gardener", "orchestrator"])
def test_word_used_as_a_common_noun_stays(word, model):
    """Any lowercase word the same text also uses after "the", "a", "each"...: a role, not a name."""
    model[rf"owner: ({word})"] = "PERSON"
    assert post(STATUS.format(w=word)) == STATUS.format(w=word)


def test_word_masked_once_stays_readable_where_it_is_a_common_noun(model):
    model[r"owner: (gardener)"] = "PERSON"
    assert "gardener" not in post("[owner: gardener, check 2026-12-12]\n")  # no other use: the model's call stands
    model.clear()
    text = "Each gardener appends one line. Ask the gardener (gardener side; gardeners never push).\n"
    assert post(text) == text


@pytest.mark.parametrize("text", [
    "[owner: maria, check 2026-12-12]\nmaria writes the brief.\n",       # a first name in lower case
    "[owner: mgarcia2, check 2026-12-12]\nthe mgarcia2 folder\n",        # a username, with a digit
    "[owner: Maria, check 2026-12-12]\nthe Maria file\n",                # capitalized
    "[owner: Maria Gonzalez, check 2026-12-12]\nthe Maria Gonzalez file\n",
    "[owner: executor Maria Gonzalez, check]\n",
])
def test_names_are_still_masked(text, model):
    name = re.search(r"owner: (?:executor )?([^,]+),", text).group(1)
    model[re.escape(name)] = "PERSON"
    assert name not in post(text)


def test_name_seen_before_is_still_masked_in_a_later_output(model):
    model["Marianela"] = "PERSON"  # 8 letters or more: shorter values are not looked for again (decode.KNOWN_MIN)
    post("[owner: Marianela, check]\n")
    model.clear()
    out = post("Ask the Marianela team. Marianela signs.\n")
    assert "Marianela" not in out and "withheld" not in out


def test_lowercase_name_seen_before_is_still_masked_without_a_common_noun_use(model):
    model["mgonzalez"] = "PERSON"
    post("[owner: mgonzalez, check]\n")
    model.clear()
    out = post("mgonzalez pushed the fix.\n")
    assert "mgonzalez" not in out and "withheld" not in out


def test_spaced_out_name_seen_before_is_still_withheld_beside_a_common_noun(model):
    model["mgonzalez"] = "PERSON"
    post("[owner: mgonzalez, check]\n")
    model.clear()
    assert hidden(post("m g o n z a l e z\nthe planner\n"))
