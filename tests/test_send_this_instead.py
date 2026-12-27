"""A stopped prompt gives you your message back with placeholders to send instead (0.8), on all three agents.

The copy's placeholders are the session's own, so when the agent later uses one in a file, the file on disk gets the
real value. Real values never appear in the message, the logs or the events. Synthetic data only.
"""
import io
import json
import os
import re
import sys
from pathlib import Path

import pytest

from conftest import untag

EMAIL = "o.vashti@quillmere.net"
KEY = "ghp_" + "Z3kQ9mLp2Rt7Vw4Xy8Bc1Df5Gh6Jk0LmPqAa"  # a GitHub-token shape, not a real one
PROMPT = f"Mail {EMAIL} the deploy key {KEY}, thanks Claude"
EVENTS = {"claude": "UserPromptSubmit", "codex": "UserPromptSubmit", "gemini": "BeforeAgent"}
NAME = {"claude": "Claude", "codex": "Codex", "gemini": "Gemini CLI"}


def run(agent, event, data, monkeypatch, capsys, session="sti"):
    from cloakroom import hookentry
    name = EVENTS[agent] if event == "prompt" else {"claude": "PreToolUse", "codex": "PreToolUse",
                                                     "gemini": "BeforeTool"}[agent]
    body = {"session_id": session, "cwd": "/tmp", "hook_event_name": name, **data}
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(json.dumps(body).encode())))
    assert hookentry.run(event, agent) == 0
    return json.loads(capsys.readouterr().out.strip() or "null") or None


def copy_of(reason):
    return reason.split(", not the real values:\n", 1)[1].split("\n\nOther ways: ")[0]  # 1.7.0: the commands stand below it


@pytest.mark.parametrize("agent", ["claude", "codex", "gemini"])
def test_stop_message_gives_the_prompt_back_with_placeholders(agent, monkeypatch, capsys):
    out = run(agent, "prompt", {"prompt": PROMPT}, monkeypatch, capsys)
    assert out["decision"] == ("deny" if agent == "gemini" else "block")
    assert KEY not in json.dumps(out) and EMAIL not in json.dumps(out)
    assert out["reason"].startswith("Not sent: looks like a GitHub token. Send the same message again to send it as it is.\n")
    assert f"Or send this safe copy. {NAME[agent]} sees placeholders, not the real values:\n" in out["reason"]
    copy = copy_of(out["reason"])
    assert untag(copy) == "Mail PII_EMAIL_1 the deploy key PII_SECRET_1, thanks Claude"  # the copy is never renamed
    from cloakroom import config
    from cloakroom.vault import Vault
    vault = Vault(config.vault_path("sti"))
    assert {vault.lookup(p) for p in re.findall(r"PII_[A-Z]+_\d+_[a-z2-7]{6}", copy)} == {EMAIL, KEY}
    assert "in a file" not in out["reason"]  # short: the copy replaces the advice


@pytest.mark.parametrize("agent", ["claude", "codex", "gemini"])
def test_too_long_falls_back_to_the_advice(agent, monkeypatch, capsys):
    from cloakroom import hook
    out = run(agent, "prompt", {"prompt": PROMPT + " " + "lorem ipsum " * (hook.COPY_MAX // 12)}, monkeypatch, capsys)
    assert "safe copy. " + NAME[agent] not in out["reason"] and KEY not in out["reason"] and EMAIL not in out["reason"]
    assert f"\nToo long for a safe copy. Put the private part in a file and ask {NAME[agent]} to read it" in out["reason"]
    assert "cr!" in out["reason"]


def test_just_under_the_limit_still_gets_a_copy(monkeypatch, capsys):
    from cloakroom import hook
    filler = "x " * ((hook.COPY_MAX - 200) // 2)
    out = run("claude", "prompt", {"prompt": PROMPT + " " + filler}, monkeypatch, capsys)
    assert "Or send this safe copy" in out["reason"] and len(copy_of(out["reason"])) <= hook.COPY_MAX


def test_no_copy_when_a_value_was_not_swapped(monkeypatch, capsys):
    """A copy is only given when every value found became a placeholder in it: never the real text."""
    from cloakroom import client
    monkeypatch.setattr(client, "mask", lambda text, session, **k: {
        "text": text, "masked": [["PII_EMAIL_1_aaaaaa", "EMAIL", "email"]], "skipped": []})
    from conftest import strict_prompts
    strict_prompts()  # 1.7.0: an email stops a message only with this on
    out = run("claude", "prompt", {"prompt": f"mail {EMAIL}"}, monkeypatch, capsys)
    assert out["decision"] == "block" and EMAIL not in out["reason"] and "Or send" not in out["reason"]


def test_service_down_gives_the_advice_without_a_copy(monkeypatch, capsys):
    from cloakroom import client, hook

    def down(*a, **k):
        raise client.Unavailable("down")
    monkeypatch.setattr(client, "mask", down)
    out = run("claude", "prompt", {"prompt": PROMPT}, monkeypatch, capsys)
    assert out["decision"] == "block" and hook.FILE_TIP in out["reason"] and "Or send" not in out["reason"] and KEY not in out["reason"]


def test_gemini_keeps_the_copy_when_there_is_a_system_message(monkeypatch, capsys):
    """Gemini shows a stop's systemMessage instead of its reason: the note goes under the copy instead."""
    from cloakroom import agents, hook
    out = agents.gemini_answer("prompt", {"decision": "block", "systemMessage": "cloakroom: a note",
                                          "reason": f"{hook.STOPPED}\nFound: x.\n\n{hook.COPY_HEAD}hi PII_EMAIL_1_aaaaaa"})
    assert "systemMessage" not in out and out["reason"].endswith("\n\ncloakroom: a note")
    assert copy_of(out["reason"].rsplit("\n\n", 1)[0]) == "hi PII_EMAIL_1_aaaaaa"


@pytest.mark.parametrize("agent,tool,args", [
    ("claude", "Write", lambda path, text: {"file_path": path, "content": text}),
    ("gemini", "write_file", lambda path, text: {"file_path": path, "content": text}),
])
@pytest.mark.parametrize("other_drive", [False, True])  # True: Windows with the file on another drive than cwd
def test_resent_copy_is_restored_in_the_file_the_agent_writes(agent, tool, args, other_drive, tmp_path, monkeypatch,
                                                              capsys):
    stopped = run(agent, "prompt", {"prompt": PROMPT}, monkeypatch, capsys)
    copy = copy_of(stopped["reason"])
    assert run(agent, "prompt", {"prompt": copy}, monkeypatch, capsys) is None  # the copy goes through as it is
    secret = re.search(r"PII_SECRET_1_[a-z2-7]{6}", copy).group()
    path = str(tmp_path / ".env")
    def no_relative_path(*a, **k):
        raise ValueError("path is on mount 'C:', start on mount 'D:'")
    with monkeypatch.context() as m:
        if other_drive:
            m.setattr(os.path, "relpath", no_relative_path)
        out = run(agent, "pre", {"tool_name": tool, "tool_input": args(path, f"DEPLOY_KEY={secret}\n")}, monkeypatch,
                  capsys)
    h = out["hookSpecificOutput"]
    written = (h.get("updatedInput") or h.get("tool_input"))["content"]
    Path(path).write_text(written)  # what the agent's own tool does with the input Cloakroom gave back
    assert Path(path).read_text() == f"DEPLOY_KEY={KEY}\n"


def test_no_real_value_in_logs_or_events(monkeypatch, capsys):
    from cloakroom import config, events
    for agent in ("claude", "codex", "gemini"):
        run(agent, "prompt", {"prompt": PROMPT}, monkeypatch, capsys)
    stops = [e for e in events.read() if e.get("event") == "prompt"]
    assert len(stops) == 3 and all(e["action"] == "block" and e["kinds"] for e in stops)
    for f in Path(config.HOME).rglob("*"):
        if f.is_file():
            data = f.read_bytes()
            assert KEY.encode() not in data and EMAIL.encode() not in data, f.name
