"""1.7.0: the plugin turns on Claude Code's setting that makes Claude read files attached with @ through its tools, where
Cloakroom masks them: once, never over a value of yours, and never at the cost of a session start or a check. HOME is a
temp folder in every test (the `home` fixture), never the real ~/.claude."""
import json
import os
import threading

import pytest
from test_install_claude import MENTIONS, PROGRAM, home, settings  # noqa: F401  (a fixture)

from cloakroom import agents, cli, hook

ON = "Cloakroom turned on a Claude Code setting: "
ADD = "Cloakroom couldn't change "


@pytest.fixture
def plugin(home, tmp_path, monkeypatch):  # noqa: F811
    """The plugin's hooks run in a Claude Code that knows the setting."""
    root = tmp_path / "plugin"
    (root / "hooks").mkdir(parents=True)
    (root / "hooks" / "hooks.json").write_text('{"hooks": {"UserPromptSubmit": []}}')
    monkeypatch.setenv("CLAUDE_PLUGIN_ROOT", str(root))
    monkeypatch.setenv("AI_AGENT", "claude-code_2-1-358_harness")
    monkeypatch.delenv(MENTIONS, raising=False)
    monkeypatch.delenv("CLOAKROOM_DRY_RUN", raising=False)
    hook.handle("scrub", {"session_id": "old"})  # not a new install: only this change is told
    hook._fewer_stops_flag().touch()
    return home


def start(session="s", **more):
    return (hook.handle("start", {"session_id": session, "cwd": "/", **more}) or {}).get("systemMessage", "")


def said(session="s", text="hello", **more):
    return (hook.handle("prompt", {"session_id": session, "cwd": "/", "prompt": text, **more}) or {}).get("systemMessage", "")


def env(home):  # noqa: F811
    return json.loads(settings(home).read_text()).get("env")


def test_the_first_session_turns_it_on_and_says_so_once(plugin):
    settings(plugin).write_text(json.dumps({"model": "opus", "env": {"FOO": "bar"}}))
    before = settings(plugin).read_bytes()
    assert start() == ""  # Claude Code may show only one plugin's start message: it is said with your first message
    assert json.loads(settings(plugin).read_text()) == {"model": "opus", "env": {"FOO": "bar", MENTIONS: "1"}}
    assert (plugin / ".claude" / "settings.json.cloakroom-backup").read_bytes() == before
    line = said()
    assert line.startswith(ON) and "\n" not in line and "masks them" in line and f"delete {MENTIONS}" in line
    assert said() == "" and start("t") == "" and said("t") == ""


def test_it_works_from_a_message_too_and_without_a_settings_file(plugin):
    """The very first session starts before the program is installed: its first hook can be a message."""
    assert said().startswith(ON) and env(plugin) == {MENTIONS: "1"}
    assert not (plugin / ".claude" / "settings.json.cloakroom-backup").exists()


def test_a_message_that_is_stopped_still_carries_the_line(plugin):
    from test_typed import KEY
    out = hook.handle("prompt", {"session_id": "s", "cwd": "/", "prompt": f"use {KEY}"})
    assert out["decision"] == "block" and out["systemMessage"].startswith(ON)


def test_once_you_take_the_line_out_it_stays_out(plugin):
    start()
    settings(plugin).write_text("{}")
    assert said().startswith(ON) and start("t") == "" and said("t") == "" and env(plugin) is None


@pytest.mark.parametrize("value", ["0", "1", "", 0, None])
def test_a_value_of_yours_is_never_changed(plugin, value):
    settings(plugin).write_text(text := json.dumps({"env": {MENTIONS: value}}))
    assert start() == said() == "" and settings(plugin).read_text() == text
    agents.uninstall_claude()
    assert settings(plugin).read_text() == text


def test_nor_one_from_your_shell(plugin, monkeypatch):
    monkeypatch.setenv(MENTIONS, "0")  # a line in settings.json would win over it
    assert start() == said() == "" and not settings(plugin).exists()


@pytest.mark.parametrize("text", ["{not json", '["a"]', '{"env": ["x"]}', ""])
def test_a_file_it_cannot_read_is_left_alone_and_it_says_what_to_add(plugin, text):
    settings(plugin).write_text(text)
    assert start() == ""
    line = said()
    assert line.startswith(ADD) and f'"{MENTIONS}": "1"' in line and "\n" not in line
    assert settings(plugin).read_text() == text and said() == "" and said("t") == ""
    assert not (plugin / ".claude" / "settings.json.cloakroom-backup").exists()
    settings(plugin).write_text("{}")  # you fixed it
    assert said("u").startswith(ON) and env(plugin) == {MENTIONS: "1"}


@pytest.mark.skipif(os.name == "nt" or not hasattr(os, "geteuid") or os.geteuid() == 0, reason="POSIX permissions")
def test_a_folder_it_cannot_write(plugin):
    settings(plugin).write_text("{}")
    (plugin / ".claude").chmod(0o500)
    try:
        assert start() == "" and said().startswith(ADD) and settings(plugin).read_text() == "{}"
    finally:
        (plugin / ".claude").chmod(0o700)


@pytest.mark.skipif(os.name == "nt", reason="links need rights on Windows")
def test_a_linked_settings_file_stays_a_link(plugin):
    real = plugin / "dotfiles.json"
    real.write_text("{}")
    settings(plugin).symlink_to(real)
    start()
    assert settings(plugin).is_symlink() and json.loads(real.read_text()) == {"env": {MENTIONS: "1"}}


@pytest.mark.parametrize("change", [
    {"AI_AGENT": "claude-code_2-1-298_harness"}, {"AI_AGENT": ""}, {"CLAUDE_PLUGIN_ROOT": ""}, {"CLOAKROOM_DRY_RUN": "1"}])
def test_not_where_it_would_do_nothing_or_is_not_the_plugin(plugin, monkeypatch, change):
    for name, value in change.items():
        monkeypatch.setenv(name, value)
    start()
    said()
    assert not settings(plugin).exists()


def test_not_for_another_agent(plugin):
    for agent in ("codex", "gemini", "cursor"):
        start(_cloakroom_agent=agent)
        said(_cloakroom_agent=agent)
    assert not settings(plugin).exists()


def test_a_failure_never_breaks_a_start_or_a_check(plugin, monkeypatch):
    from test_typed import KEY

    def broken(*a, **k):
        raise RuntimeError("boom")
    monkeypatch.setattr(agents, "_setting_note", broken)
    assert start() == said() == ""
    assert hook.handle("prompt", {"session_id": "s", "cwd": "/", "prompt": f"use {KEY}"})["decision"] == "block"


def test_two_sessions_at_once_say_it_once(plugin):
    out = []
    threads = [threading.Thread(target=lambda: out.append(agents.plugin_reads_attached(True))) for _ in range(8)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert sorted(map(bool, out)) == [False] * 7 + [True] and env(plugin) == {MENTIONS: "1"}


def test_uninstall_takes_it_out_and_the_plugin_does_not_put_it_back(plugin, capsys):
    settings(plugin).write_text(json.dumps({"model": "opus"}))
    start()
    assert cli.main(["uninstall", "claude"]) == 0
    assert "files attached with @" in capsys.readouterr().out
    assert json.loads(settings(plugin).read_text()) == {"model": "opus"}
    start("t")
    assert said("t") == "" and json.loads(settings(plugin).read_text()) == {"model": "opus"}


def test_uninstall_leaves_it_when_you_changed_it(plugin):
    start()
    settings(plugin).write_text(json.dumps({"env": {MENTIONS: "0"}}))
    agents.uninstall_claude()
    assert env(plugin) == {MENTIONS: "0"}


def test_install_after_the_plugin_keeps_it_as_cloakrooms(plugin):
    start()
    agents.install_claude(PROGRAM)
    agents.uninstall_claude()
    assert json.loads(settings(plugin).read_text()) == {}
