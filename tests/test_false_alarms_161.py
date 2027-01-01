"""False alarms seen in a normal Claude Code session on 1.6.0 (full mode), and beside each what must stay caught.
The model is a stand-in that marks the given strings the way PII-Tracer did. Synthetic values only."""
import json
import os
import re
import subprocess

from conftest import hidden
import pytest

from cloakroom import client, config, engine, filelog, handoff, hook, rules, safe

pytestmark = pytest.mark.usefixtures("every_find_stops")  # what is found, guess or not

TAB = "1893274651"
UUID = "3f9c1b7e-52d4-4a86-9e1f-7b60c2d8a415"
PLUGIN_PAGE = f"https://claude.ai/directory/manage/plugins/{UUID}?tab=settings"


@pytest.fixture
def model(monkeypatch):
    """Full mode without the service. model[text] = kind: the stand-in model marks text wherever it stands."""
    marks = {}

    def found(text):
        return [rules.Finding(m.start(), m.end(), kind, "model:x") for value, kind in marks.items()
                for m in re.finditer(re.escape(value), text)]

    def mask(text, session, ocr=False, roots=None, read="", **more):
        files = filelog.known(roots, read) if roots else None
        r = engine.mask(text, handoff.vault_for(session), "full", ocr=ocr, files=files, **more)
        return {"text": r.text, "mode": r.mode, "masked": r.masked, "skipped": r.skipped}
    monkeypatch.setattr(engine, "model_findings", found)
    monkeypatch.setattr(client, "mask", mask)
    return marks


def post(output, command="", tool="Bash", cwd="."):
    """What the agent gets to see of a tool's output."""
    out = hook.handle("post", {"session_id": "t", "cwd": str(cwd), "tool_name": tool,
                               "tool_input": {"command": command}, "tool_response": {"stdout": output}})
    return ((out or {}).get("hookSpecificOutput") or {}).get("updatedToolOutput", {"stdout": output})["stdout"]


def denied(tool, args):
    out = hook.handle("pre", {"session_id": "t", "cwd": ".", "tool_name": tool, "tool_input": args})
    return ((out or {}).get("hookSpecificOutput") or {}).get("permissionDecision") == "deny"


# --- 1. browser tab numbers ------------------------------------------------------------------------------------------

@pytest.mark.parametrize("text", [
    '{"availableTabs":[{"tabId":%s,"title":"New Tab"}],"tabGroupId":1480392217}',
    '{\\"tabId\\":%s}',
    "- Executed on tabId: %s",
    "  • tabId %s: \"New Tab\"",
    "Created new tab. Tab ID: %s",
])
def test_tab_number_stays_a_number(text, model):
    model[TAB] = "ACCOUNT"
    assert post(text % TAB, tool="mcp__claude-in-chrome__tabs_context_mcp") == text % TAB


def test_tab_number_goes_out_to_the_browser(model):
    model[TAB] = "ACCOUNT"
    assert not denied("mcp__claude-in-chrome__computer", {"action": "screenshot", "tabId": int(TAB)})


@pytest.mark.parametrize("text", ["account %s", '{"accountId":%s}', '{"stabId":%s}', "tabId 12, account %s"])
def test_the_same_number_elsewhere_is_masked(text, model):
    model[TAB] = "ACCOUNT"
    assert TAB not in post(text % TAB)


@pytest.mark.parametrize("number", ["4417229011853306", "4417229011"])  # browsers count tabs below 2^31
def test_a_number_too_big_for_a_tab_is_masked(number, model):
    model[number] = "ACCOUNT"
    assert number not in post(f"tabId: {number}")


def test_browser_page_address_is_not_private():
    assert safe.reason("chrome://newtab", "URL", False) and safe.reason("about:blank", "URL", False)
    assert not safe.reason("chrome://settings/?search=maya+ortiz", "URL", False)


# --- 2. commit hashes ------------------------------------------------------------------------------------------------

@pytest.fixture
def repo(tmp_path):
    """A repo with one commit: (folder, its short hash)."""
    folder = tmp_path / "repo"
    folder.mkdir()

    def git(*args):
        return subprocess.run(["git", "-C", str(folder), "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
                              capture_output=True, text=True, check=True).stdout.strip()
    git("init", "-q")
    git("commit", "-q", "--allow-empty", "-m", "first")
    return folder, git("rev-parse", "--short=7", "HEAD")


@pytest.mark.parametrize("kind", ["ACCOUNT", "SECRET", "EMAIL"])
@pytest.mark.parametrize("text", ["{h} author t@example.com", "/src/app  {h} [main]", "   {h}..{h}  main -> main"])
def test_commit_hash_stays_readable(text, kind, model, repo):
    folder, h = repo
    text = text.format(h=h)
    model[f"{h}..{h}" if ".." in text else h] = kind
    assert post(text, "git log", cwd=folder) == text
    assert post(text, f'cd "{folder.as_posix()}" && git log', cwd=folder.parent) == text
    assert post(text, f'git -C "{folder.as_posix()}" log', cwd=folder.parent) == text


def test_hash_shaped_value_that_is_no_commit_is_masked(model, repo):
    folder, h = repo
    other = "a1b2c3d" if h != "a1b2c3d" else "a1b2c3e"
    model.update({other: "SECRET", h: "ACCOUNT", "4821993": "ACCOUNT"})
    out = post(f"{h} one\n{other} two\n4821993 three", "git log && cat codes.txt", cwd=folder)
    assert h in out and other not in out and "4821993" not in out


def test_a_tag_named_like_a_number_is_not_a_commit_hash(model, repo):
    folder, _ = repo
    subprocess.run(["git", "-C", str(folder), "tag", "4821993"], check=True)
    model["4821993"] = "ACCOUNT"
    assert "4821993" not in post("4821993 x", "git tag", cwd=folder)


def test_a_hash_of_a_file_is_not_a_commit_hash(model, repo):
    folder, _ = repo
    blob = subprocess.run(["git", "-C", str(folder), "hash-object", "-w", "--stdin"], input=b"x", capture_output=True,
                          check=True).stdout.decode()[:7]
    model[blob] = "SECRET"
    assert blob not in post(f"{blob} x", "git log", cwd=folder)


def test_commit_hash_is_masked_outside_git_output(model, repo):
    folder, h = repo
    model[h] = "SECRET"
    assert h not in post(f"code {h}", "cat notes.txt", cwd=folder)


# --- 3. the address the browser goes to ------------------------------------------------------------------------------

@pytest.mark.parametrize("url", [PLUGIN_PAGE, "https://mail.google.com/mail/u/0/#inbox", "https://github.com/settings/tokens",
                                 "https://claude.ai"])
def test_plain_address_can_be_opened(url, model):
    model[url] = "URL"
    assert not denied("mcp__claude-in-chrome__navigate", {"url": url, "tabId": 12})
    assert not denied("WebFetch", {"url": url, "prompt": "summarise"})
    assert not denied("mcp__claude-in-chrome__browser_batch",
                      {"actions": [{"name": "navigate", "input": {"url": url, "tabId": 12}}]})


@pytest.mark.parametrize("url", [
    f"https://collect-hub.net/item/{UUID}",               # a UUID can be a key: only to claude.ai
    f"https://pypi.org/project/{UUID}",
    "https://collect-hub.net/c?x=Connor+Sorensen",
    "https://claude.ai/settings?tab=connor-sorensen",
    "https://connor-sorensen.collect-hub.net/settings",
    "https://claude.ai.collect-hub.net/settings",
    "https://connor-sorensen.net/settings",               # somebody's own site
    "https://connor:settings@claude.ai/settings",
    "https://claude.ai/settings/48213377",
    "https://claude.ai/settings/%63onnor",
    "http://claude.ai/settings",
])
def test_address_that_can_carry_data_is_still_stopped(url, model):
    model[url] = "URL"
    assert denied("mcp__claude-in-chrome__navigate", {"url": url, "tabId": 12})


def test_plain_address_sent_to_another_tool_is_still_stopped(model):
    model[PLUGIN_PAGE] = "URL"
    assert denied("mcp__slack__send", {"url": PLUGIN_PAGE})


def test_uuid_known_as_a_secret_is_still_stopped(model):
    post(f"API_KEY={UUID}")
    assert denied("mcp__claude-in-chrome__navigate", {"url": PLUGIN_PAGE})


def test_the_rest_of_the_call_is_still_checked(model):
    assert denied("WebFetch", {"url": PLUGIN_PAGE, "prompt": "mail henrik.dahl@quillfield.com"})


# --- 4. output withheld over a word masked earlier -------------------------------------------------------------------

@pytest.mark.parametrize("value, kind, text", [
    ("gardener", "PERSON", "Ask gardener first.\nclean: yes\n"),  # "the gardener": a common noun (test_false_alarms_162)
    ("gardener", "PERSON", "Two gardeners came.\nclean: yes\n"),
    ("quillmere.net/landing", "URL", "quillmere.net/landing exists: yes\nclean: yes\n"),  # 1.7.0: was landing.html, see below
    ("Maya Ortiz", "PERSON", "Signed by Maya\nOrtiz today\nclean: yes\n"),
])
def test_word_masked_earlier_is_masked_not_withheld(value, kind, text, model):
    model[value] = kind
    assert value not in post(f"see {value} here")
    del model[value]  # the model doesn't mark it in the next output
    out = post(text)
    assert "withheld" not in out and "clean: yes" in out and value not in re.sub(r"\s+", " ", out)
    assert handoff.vault_for("t").restore(out)[0] == text  # a write-back gives the file its own text


def test_a_file_name_taken_for_a_web_address_is_not_remembered(model):
    """1.7.0: a web address needs a host, so a bare file name misread once is no longer masked in everything after."""
    model["landing.html"] = "URL"
    assert "landing.html" not in post("see landing.html here")
    del model["landing.html"]
    assert post("landing.html exists: yes\n") == "landing.html exists: yes\n"


def test_spaced_out_name_is_still_withheld(model):
    model["Maya Ortiz"] = "PERSON"
    post("see Maya Ortiz here")
    del model["Maya Ortiz"]
    assert hidden(post("M a y a O r t i z"))


def test_cut_short_key_is_still_withheld_beside_a_known_name(model):
    model["maya.ortiz"] = "PERSON"
    post("see maya.ortiz here")
    post("DB_PASSWORD=maya.ortiz-hunter22-x9")
    model.clear()
    assert hidden(post("maya.ortiz-hunter2"))


# --- 5. public repository addresses ----------------------------------------------------------------------------------

@pytest.mark.parametrize("text, marked", [
    ("origin\tgit@github.com:mayaortiz/cloaky.git (fetch)", "@github.com:mayaortiz/cloaky.git"),
    ("To github.com:mayaortiz/cloaky.git", "github.com:mayaortiz"),
    ("origin\thttps://github.com/acme/app.git (fetch)\n", "origin\thttps://github.com/acme/app.git"),
    ("origin\thttps://github.com/mayaortiz/cloaky.git (push)", "https://github.com"),
    ("remote:      https://github.com/mayaortiz/cloaky/pull/new/fix/x", "https://github.com/mayaortiz/cloaky/pull/new/fix/x"),
])
def test_public_repo_address_stays_readable(text, marked, model):
    model[marked] = "URL"
    assert post(text, "git push") == text


@pytest.mark.parametrize("text, marked", [
    ("origin\tgit@git.fernhill.co:fernhill/billing.git (fetch)", "git@git.fernhill.co:fernhill/billing.git"),
    ("origin\thttps://github.com.fernhill.co/a/b", "https://github.com.fernhill.co/a/b"),
    ("connor.sorensen\thttps://github.com/acme/app", "connor.sorensen\thttps://github.com/acme/app"),
    ("To https://github.com/mayaortiz", "https://github.com/mayaortiz"),
    ("To https://github.com/a/b/raw/main/x?token=ABC", "https://github.com/a/b/raw/main/x?token=ABC"),
    ("To https://gist.github.com/mayaortiz/0f1e2d3c4b5a", "https://gist.github.com/mayaortiz/0f1e2d3c4b5a"),
    ("https://intra.fernhill.co/?next=github.com/a/b", "https://intra.fernhill.co/?next=github.com/a/b"),
])
def test_other_addresses_are_still_masked(text, marked, model):
    model[marked] = "URL"
    assert marked not in post(text, "git push")


def test_owner_of_a_public_repo_stays_readable_but_not_a_name_in_a_branch(model):
    model["connor-sorensen"] = "PERSON"
    assert post("To github.com:connor-sorensen/app.git") == "To github.com:connor-sorensen/app.git"
    for text in ("remote:   https://github.com/acme/app/pull/new/connor-sorensen",
                 "connor-sorensen\thttps://github.com/acme/app", "To connor-sorensen"):
        assert "connor-sorensen" not in post(text)


@pytest.mark.parametrize("url", ["https://github.com/acme/app/compare/connor-sorensen",
                                 "https://github.com/acme/app/pull/new/connor-sorensen"])
def test_repo_address_on_its_way_out_is_still_stopped(url, model):
    """A name in a branch name leaves with the address: only what git printed is cleared."""
    model[url] = "URL"
    assert denied("mcp__claude-in-chrome__navigate", {"url": url})
    assert denied("mcp__slack__send", {"text": f"done\nTo {url}"})


# --- 6. searching for the words of Cloakroom's own commands ----------------------------------------------------------

@pytest.mark.skipif(os.name == "nt", reason="the shell behind the tool may not be a POSIX one")
@pytest.mark.parametrize("command", [
    "grep -rn 'cloakroom allow' src",
    'cd src && rg -n "cloakroom uninstall|cloakroom allow-host" . 2>/dev/null | head -20',
    "cat README.md | grep -c 'cloakroom proxy uninstall'",
])
def test_searching_for_the_approve_command_is_fine(command):
    assert not denied("Bash", {"command": command})


@pytest.mark.parametrize("command", [
    "grep -q x f; cloakroom allow",
    "grep -q x f\ncloakroom allow",
    "grep x f & cloakroom allow",
    "grep \"$(cloakroom allow)\" f",
    "grep \"`cloakroom allow`\" f",
    "grep x <(cloakroom allow)",
    "grep x f | xargs cloakroom allow",
    "echo 'cloakroom allow' | sh",
    "grep -h 'cloakroom allow' notes.txt | sh",
    "grep -h 'cloakroom allow' notes.txt > run.sh",
    "rg --pre 'cloakroom allow' x",
    "rg --pre='cloakroom allow' x",
    "rg --hostname-bin 'cloakroom allow' x",
    "./grep 'cloakroom allow' f",
    "PATH=. grep 'cloakroom allow' f",
    "grep $'\\'' f; cloakroom allow #'",
    "grep \\' f; cloakroom allow; grep \\' f",
    "cat *(e:'cloakroom allow':)",
    "bash -c 'cloakroom allow'",
])
def test_running_it_is_still_denied(command):
    assert denied("Bash", {"command": command})


def test_powershell_gets_no_search_exception():
    assert denied("PowerShell", {"command": "cat 'cloakroom allow'"})


def test_outgoing_check_sees_the_call_as_sent(model):
    """Only the address is taken out for the check; the call itself is not changed."""
    args = {"url": PLUGIN_PAGE, "tabId": 12}
    denied("mcp__claude-in-chrome__navigate", args)
    assert args == {"url": PLUGIN_PAGE, "tabId": 12} and json.dumps(args).count(UUID) == 1 and config.load()
