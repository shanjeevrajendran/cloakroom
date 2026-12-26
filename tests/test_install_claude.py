"""cloakroom install|uninstall claude: Cloakroom's hooks in Claude Code's user settings.json, without the plugin.
Every test points HOME at a temp folder (the `home` fixture), never the real ~/.claude; conftest sets
CLOAKROOM_VAULT_KEY."""
import json
import os
import shutil
import subprocess
import sys
import sysconfig
from pathlib import Path

import pytest

PROGRAM = "/opt/cloak room/bin/cloakroom"
MENTIONS = "CLAUDE_CODE_DISABLE_FILE_MENTIONS"
PLUGIN_HOOKS = Path(__file__).resolve().parent.parent / "plugin" / "hooks" / "hooks.json"
MINE = {"matcher": "Bash", "hooks": [{"type": "command", "command": "python3 ~/.claude/hooks/audit.py"}]}
SETTINGS = {"model": "opus", "env": {"FOO": "bar"}, "permissions": {"allow": ["Bash(ls:*)"]},
            "hooks": {"PreToolUse": [MINE], "Notification": [{"hooks": [{"type": "command", "command": "say hi"}]}]}}


@pytest.fixture
def home(tmp_path, monkeypatch):
    h = tmp_path / "home"
    (h / ".claude").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(h))
    monkeypatch.setenv("USERPROFILE", str(h))  # where Windows' expanduser looks
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    from cloakroom import agents
    monkeypatch.setattr(agents, "_program", lambda: PROGRAM)
    return h


def settings(home):
    return home / ".claude" / "settings.json"


def ours(data):
    from cloakroom import agents
    return [(name, g.get("matcher"), h) for name, groups in data.get("hooks", {}).items() for g in groups
            for h in g["hooks"] if agents._claude_ours(h)]


def test_install_registers_the_plugins_hooks_and_keeps_everything_else(home, capsys):
    from cloakroom import agents, cli
    settings(home).write_text(json.dumps(SETTINGS, indent=4))
    before = settings(home).read_bytes()
    assert cli.main(["install", "claude"]) == 0
    assert "hooks written to" in capsys.readouterr().out
    data = json.loads(settings(home).read_text())
    assert {k: v for k, v in data.items() if k != "hooks"} == {
        **{k: v for k, v in SETTINGS.items() if k != "hooks"}, "env": {"FOO": "bar", MENTIONS: "1"}}
    assert data["hooks"]["PreToolUse"][0] == MINE and data["hooks"]["Notification"] == SETTINGS["hooks"]["Notification"]
    assert (home / ".claude" / "settings.json.cloakroom-backup").read_bytes() == before
    # the same events, matchers, timeouts and hook arguments as the plugin's hooks.json
    plugin = {(name, g.get("matcher"), h["command"].split("hook.sh\" ")[1].split("\n")[0], h["timeout"])
              for name, groups in json.loads(PLUGIN_HOOKS.read_text())["hooks"].items() for g in groups
              for h in g["hooks"]}
    mine = {(name, m, h["command"].split(" hook ")[1].split(" ")[0], h["timeout"]) for name, m, h in ours(data)}
    assert mine == plugin and len(ours(data)) == len(plugin) == len(agents.CLAUDE_HOOKS)
    assert all(h["command"] == agents.claude_command(PROGRAM, h["command"].split(" hook ")[1].split(" ")[0])
               for _, _, h in ours(data))
    assert all("'/opt/cloak room/bin/cloakroom' hook " in h["command"] for _, _, h in ours(data))
    assert agents.claude_installed()


def test_install_twice_adds_nothing(home, capsys):
    from cloakroom import cli
    settings(home).write_text(json.dumps(SETTINGS))
    assert cli.main(["install", "claude"]) == 0
    once, backup = settings(home).read_bytes(), (home / ".claude" / "settings.json.cloakroom-backup").read_bytes()
    assert cli.main(["install", "claude"]) == 0
    assert "nothing changed" in capsys.readouterr().out
    assert settings(home).read_bytes() == once
    assert (home / ".claude" / "settings.json.cloakroom-backup").read_bytes() == backup


def test_install_after_the_program_moved_replaces_ours_not_adds(home, monkeypatch):
    from cloakroom import agents
    settings(home).write_text(json.dumps(SETTINGS))
    agents.install_claude(PROGRAM)
    agents.install_claude("/usr/local/bin/cloakroom")
    data = json.loads(settings(home).read_text())
    assert len(ours(data)) == len(agents.CLAUDE_HOOKS)
    assert all("/usr/local/bin/cloakroom hook " in h["command"] for _, _, h in ours(data))


def test_uninstall_removes_only_ours(home, capsys):
    from cloakroom import agents, cli
    settings(home).write_text(json.dumps(SETTINGS))
    assert cli.main(["install", "claude"]) == 0
    # a hook of yours added to one of our groups afterwards stays
    data = json.loads(settings(home).read_text())
    extra = {"type": "command", "command": "echo cloakroom hook pre --agent claudette"}
    data["hooks"]["Stop"][0]["hooks"].append(extra)
    settings(home).write_text(json.dumps(data))
    assert cli.main(["uninstall", "claude"]) == 0
    assert "hooks removed from" in capsys.readouterr().out
    left = json.loads(settings(home).read_text())
    assert left == {**SETTINGS, "hooks": {**SETTINGS["hooks"], "Stop": [{"hooks": [extra]}]}}
    assert not agents.claude_installed()


def test_uninstall_of_a_file_that_held_only_ours_leaves_the_rest(home):
    from cloakroom import agents
    settings(home).write_text(json.dumps({"model": "opus"}))
    agents.install_claude(PROGRAM)
    agents.uninstall_claude()
    assert json.loads(settings(home).read_text()) == {"model": "opus"}


def test_install_without_a_settings_file_creates_it(home):
    from cloakroom import agents
    path, changed = agents.install_claude(PROGRAM)
    assert changed and Path(path) == settings(home) and set(json.loads(settings(home).read_text())) == {"hooks", "env"}
    assert not (home / ".claude" / "settings.json.cloakroom-backup").exists()  # there was nothing to back up


@pytest.mark.parametrize("value", ["0", "1", "true", ""])
def test_a_value_you_set_yourself_is_never_changed_or_removed(home, value, capsys):
    from cloakroom import cli
    yours = {"env": {MENTIONS: value}}
    settings(home).write_text(json.dumps(yours))
    assert cli.main(["install", "claude"]) == 0 and cli.main(["install", "claude"]) == 0
    assert json.loads(settings(home).read_text())["env"] == yours["env"]
    assert ("Files you attach with @" in capsys.readouterr().out) == (value in ("1", "true"))
    assert cli.main(["uninstall", "claude"]) == 0
    assert json.loads(settings(home).read_text()) == yours


def test_the_setting_goes_only_while_it_is_as_cloakroom_wrote_it(home):
    from cloakroom import agents
    agents.install_claude(PROGRAM)
    data = json.loads(settings(home).read_text())
    data["env"][MENTIONS] = "0"  # you changed it since
    settings(home).write_text(json.dumps(data))
    agents.install_claude(PROGRAM)
    agents.uninstall_claude()
    assert json.loads(settings(home).read_text()) == {"env": {MENTIONS: "0"}}
    settings(home).write_text(json.dumps({"env": {MENTIONS: "1"}}))  # and this one is yours: Cloakroom's was taken back
    agents.uninstall_claude()
    assert json.loads(settings(home).read_text()) == {"env": {MENTIONS: "1"}}


def test_an_older_install_gets_the_setting_when_run_again(home):
    from cloakroom import agents
    agents.install_claude(PROGRAM)
    data = json.loads(settings(home).read_text())
    del data["env"]
    settings(home).write_text(json.dumps(data))
    assert agents.install_claude(PROGRAM)[1] and json.loads(settings(home).read_text())["env"] == {MENTIONS: "1"}


def test_doctor_says_whether_attached_files_are_read_masked(home, capsys):
    from cloakroom import agents, cli
    agents.install_claude(PROGRAM)
    cli._doctor()
    assert "ok   files attached with @: Claude reads them with its own tool" in capsys.readouterr().out
    data = json.loads(settings(home).read_text())
    data["env"][MENTIONS] = "0"
    settings(home).write_text(json.dumps(data))
    cli._doctor()
    said = capsys.readouterr().out
    assert "warn  files attached with @: Claude Code adds their text itself" in said and f'"{MENTIONS}": "1"' in said


@pytest.mark.skipif(os.name == "nt", reason="POSIX file modes")
def test_install_keeps_the_files_permissions(home):
    from cloakroom import agents
    settings(home).write_text(json.dumps(SETTINGS))
    settings(home).chmod(0o600)
    agents.install_claude(PROGRAM)
    assert settings(home).stat().st_mode & 0o777 == 0o600


@pytest.mark.parametrize("text", ["{not json", '["a", "list"]', '{"hooks": []}', ""])
def test_install_refuses_settings_it_cannot_read(home, capsys, text):
    from cloakroom import cli
    settings(home).write_text(text)
    assert cli.main(["install", "claude"]) == 1
    assert "nothing was changed" in capsys.readouterr().err
    assert settings(home).read_text() == text
    assert not (home / ".claude" / "settings.json.cloakroom-backup").exists()


def plugin(home, key, hooks):
    """Claude Code's record of an installed plugin; hooks: whether its folder has hooks/hooks.json."""
    folder = home / ".claude" / "plugins" / "cache" / key
    (folder / "hooks").mkdir(parents=True)
    if hooks:
        (folder / "hooks" / "hooks.json").write_text("{}")
    (home / ".claude" / "plugins" / "installed_plugins.json").write_text(json.dumps(
        {"version": 2, "plugins": {key: [{"scope": "user", "installPath": str(folder), "version": "1.5.0"}]}}))


def test_install_refuses_while_the_hooks_plugin_is_enabled_unless_forced(home, capsys):
    from cloakroom import agents, cli
    plugin(home, "cloakroom@cloakroom", hooks=True)
    settings(home).write_text(json.dumps({**SETTINGS, "enabledPlugins": {"cloakroom@cloakroom": True}}))
    before = settings(home).read_text()
    assert cli.main(["install", "claude"]) == 1
    err = capsys.readouterr().err
    assert "cloakroom@cloakroom" in err and "twice" in err and "--force" in err
    assert settings(home).read_text() == before and not agents.claude_installed()
    assert cli.main(["install", "claude", "--force"]) == 0
    assert agents.claude_installed()


@pytest.mark.parametrize("key,on,hooks", [
    ("cloakroom@claude-plugins-official", True, False),  # the Markdown-only plugin that runs this install
    ("cloakroom@cloakroom", False, True),  # the hooks plugin, turned off
    ("not-cloakroom@x", True, True),
])
def test_install_goes_ahead_when_no_hooks_plugin_is_on(home, capsys, key, on, hooks):
    from cloakroom import agents, cli
    plugin(home, key, hooks=hooks)
    settings(home).write_text(json.dumps({"enabledPlugins": {key: on}}))
    assert cli.main(["install", "claude"]) == 0 and agents.claude_installed()
    assert "warning" not in capsys.readouterr().err


@pytest.mark.parametrize("record", [False, True])  # no record at all; a record whose folder is gone
def test_a_plugin_whose_install_cannot_be_found_warns_and_does_not_block(home, capsys, record):
    from cloakroom import agents, cli
    if record:
        plugin(home, "cloakroom@somewhere", hooks=True)
        import shutil
        shutil.rmtree(home / ".claude" / "plugins" / "cache")
    settings(home).write_text(json.dumps({"enabledPlugins": {"cloakroom@somewhere": True}}))
    assert cli.main(["install", "claude"]) == 0 and agents.claude_installed()
    assert "warning: the cloakroom@somewhere plugin is enabled, but its install folder can't be found" \
        in capsys.readouterr().err


def test_doctor_says_whether_claude_is_protected(home, capsys):
    from cloakroom import agents, cli
    cli._doctor()
    assert "claude: not protected; to protect it: cloakroom install claude" in capsys.readouterr().out
    agents.install_claude(PROGRAM)
    cli._doctor()
    assert f"claude: Cloakroom's hooks installed ({settings(home)})" in capsys.readouterr().out


SHELLS = [s for s in ("/bin/sh", "/bin/bash", "/bin/zsh") if os.path.exists(s)]
# the shells Claude Code runs a Windows hook with: Git Bash (not the WSL launcher `bash` may find there), else
# PowerShell, run as scripts/check_polyglot.py does. Elsewhere: bash, and pwsh where installed, for the same command.
GIT_BASH = r"C:\Program Files\Git\bin\bash.exe"
WIN_SHELLS = ([[GIT_BASH, "-c"]] if os.name == "nt" and os.path.exists(GIT_BASH) else
              [["bash", "-c"]] if os.name != "nt" and shutil.which("bash") else []) + \
    [[ps, "-NoProfile", "-Command"] for ps in ("powershell", "pwsh") if shutil.which(ps)]
# (shell and its arguments, whether the command is the Windows form)
FORMS = [([sh, "-c"], False) for sh in SHELLS if os.name != "nt"] + [(sh, True) for sh in WIN_SHELLS]
FORM_IDS = [f"{os.path.basename(sh[0])}-{'windows' if w else 'posix'}" for sh, w in FORMS]


def run(shell, command, stdin):
    return subprocess.run(shell + [command], input=stdin, capture_output=True, text=True, encoding="utf-8",
                          env=dict(os.environ, PYTHONUTF8="1"), timeout=120)


def test_the_windows_form_is_the_plugins_polyglot():
    from cloakroom import agents
    cmd = agents.claude_command("C:\\Users\\Ana O'Neil\\.local\\bin\\cloakroom.exe", "pre", windows=True)
    assert cmd.startswith("set -- `# <#`\n'C:/Users/Ana O'\"'\"'Neil/.local/bin/cloakroom.exe' hook pre --agent claude || ")
    assert "\nexit\n: <<'#PS_END'\n#>\n" in cmd and cmd.endswith("\n#PS_END")
    assert "& 'C:/Users/Ana O''Neil/.local/bin/cloakroom.exe' hook pre --agent claude" in cmd
    assert agents._claude_ours({"type": "command", "command": cmd})
    assert agents.claude_command("C:\\x\\cloakroom.exe", "prompt", windows=False) == \
        "'C:\\x\\cloakroom.exe' hook prompt --agent claude"  # elsewhere: the path as it is, no polyglot


@pytest.mark.skipif(not FORMS, reason="no shell to run hook commands with")
@pytest.mark.parametrize("shell,windows", FORMS, ids=FORM_IDS)
def test_missing_program_stops_tool_calls_and_never_prompts(shell, windows, tmp_path):
    from cloakroom import agents
    gone = str(tmp_path / "no such dir" / ("cloakroom.exe" if windows else "cloakroom"))
    r = run(shell, agents.claude_command(gone, "pre", windows), "{}")
    assert json.loads(r.stdout)["hookSpecificOutput"]["permissionDecision"] == "deny", (shell, r)
    r = run(shell, agents.claude_command(gone, "post", windows), "{}")
    assert "Cloakroom is not installed" in json.loads(r.stdout)["hookSpecificOutput"]["updatedToolOutput"], (shell, r)
    r = run(shell, agents.claude_command(gone, "prompt", windows), "{}")
    assert r.stdout.strip() == ""  # a prompt is never blocked by a missing program


INSTALLED = os.path.join(sysconfig.get_path("scripts"), "cloakroom.exe" if os.name == "nt" else "cloakroom")


@pytest.mark.skipif(not FORMS or not os.path.isfile(INSTALLED), reason="needs a shell and the installed program")
@pytest.mark.parametrize("shell,windows", FORMS, ids=FORM_IDS)
def test_the_installed_command_runs_the_program(shell, windows):
    """The command as written, run by each shell Claude Code may use, reaches `cloakroom hook` and masks a key."""
    from cloakroom import agents
    key = "ghp_" + "a1B2c3D4e5F6g7H8i9J0k1L2m3N4o5P6q7R8"
    event = {"session_id": "s1", "hook_event_name": "PostToolUse", "tool_name": "Bash", "tool_use_id": "t1",
             "tool_input": {"command": "cat .env"}, "tool_response": {"stdout": f"TOKEN={key}", "stderr": ""}}
    r = run(shell, agents.claude_command(INSTALLED, "post", windows), json.dumps(event))
    assert key not in r.stdout, r
    out = json.loads(r.stdout.strip().splitlines()[-1])["hookSpecificOutput"]
    assert out["updatedToolOutput"]["stdout"].startswith("TOKEN=PII_SECRET_1_"), r
