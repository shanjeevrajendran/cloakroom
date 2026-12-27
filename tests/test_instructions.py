"""1.7.0: Claude Code loads CLAUDE.md and its like by itself, with no hook that could mask them. Cloakroom says once which
line of which file holds something private, and never stops or changes a message for it. What loads was tried on Claude
Code 2.1.358. HOME is a temp folder in every test (the `home` fixture), never the real ~/.claude."""
import json
import os
import time

import pytest
from test_install_claude import home  # noqa: F401  (a fixture)

from cloakroom import attached, config, hook, instructions

KEY = "ghp_" + "a1B2c3D4e5F6g7H8i9J0k1L2m3N4o5P6q7R8"
MAIL, PHONE = "lena.brook@quillmere.net", "415-820-4471"
AS_IS = "Claude gets this file as it is, in every session."


@pytest.fixture
def work(home, monkeypatch):  # noqa: F811
    """A project in the home folder, opened in a Claude Code that also reads AGENTS.md."""
    for name in ("CLAUDE_PLUGIN_ROOT", "CLOAKROOM_DRY_RUN", "CLAUDE_CODE_DISABLE_CLAUDE_MDS", "CLAUDE_CONFIG_DIR"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("AI_AGENT", "claude-code_2-1-358_harness")
    root = home / "work" / "app"
    root.mkdir(parents=True)
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(root))
    hook.handle("scrub", {"session_id": "old"})
    hook._fewer_stops_flag().touch()
    return root


def put(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def start(session="s", **more):
    return (hook.handle("start", {"session_id": session, **more}) or {}).get("systemMessage", "")


def send(session="s", text="hello", **more):
    return hook.handle("prompt", {"session_id": session, "prompt": text, **more}) or {}


def said(session="s", text="hello", **more):
    return send(session, text, **more).get("systemMessage", "")


def named(work):
    """The files Cloakroom takes Claude Code to load, as the line would name them."""
    return {instructions._name(f.path, str(work)) for f in instructions.loaded(str(work))}


# --- the line ---

def test_one_line_with_the_first_message_then_quiet_until_the_file_changes(work):
    f = put(work / "CLAUDE.md", f"# Notes\n\nDeploy token: {KEY}\n")
    assert start() == ""  # Claude Code may show only one plugin's start line
    out = send()
    assert out == {"systemMessage": f"Cloakroom: CLAUDE.md line 3 holds what looks like a GitHub token. {AS_IS}"}
    assert said() == "" and start("t") == "" and said("t") == ""
    os.utime(f, (1, 1))
    assert said("t") == ""  # touched, not changed
    put(f, f"# Notes\n{KEY}\n")
    assert "CLAUDE.md line 2 holds" in said("t") and said("t") == ""


def test_a_clean_file_says_nothing_until_something_private_is_in_it(work):
    put(work / "CLAUDE.md", "Use uv. Write to noreply@anthropic.com or you@example.com. Tests: `pytest -q`.\n")
    assert start() == "" and said() == ""
    put(work / "CLAUDE.md", f"Ask {MAIL}\n")
    assert said() == f"Cloakroom: CLAUDE.md line 1 holds what looks like an email address. {AS_IS}"


def test_several_finds_and_files_are_one_short_line(work):
    put(work / "CLAUDE.md", f"{MAIL}\n{PHONE}\n{KEY}\nx {MAIL}\n@imp.txt\n")
    put(work / "imp.txt", f"tom.arden@quillmere.net {PHONE}\n")
    line = said()
    assert line == ("Cloakroom: CLAUDE.md holds what looks like a GitHub token (line 3), an email address (line 1) and a phone "
                    "number (line 2); imp.txt holds what looks like an email address (line 1) and a phone number (line 1). "
                    "Claude gets these files as they are, in every session.")
    for n in range(9):
        put(work / f".claude/rules/r{n}.md", f"{MAIL}\n")
    assert "\n" not in (line := said()) and "and 6 more files" in line and len(line) < 500


def test_no_value_and_no_text_is_kept_logged_or_sent_to_claude(work):
    put(work / "CLAUDE.md", f"zebra {MAIL} {PHONE}\npassword: Tr0ub4dor-93\n{KEY}\n")
    start()
    out = send()
    assert set(out) == {"systemMessage"}
    kept = b"".join(p.read_bytes() for p in config.HOME.rglob("*") if p.is_file() and work not in p.parents) + json.dumps(out).encode()
    for text in (MAIL, PHONE, KEY, "Tr0ub4dor", "zebra"):
        assert text.encode() not in kept


# --- it never stands in the way ---

def test_a_stopped_message_keeps_the_line_for_the_next(work):
    put(work / "CLAUDE.md", f"{MAIL}\n")
    out = send(text=f"use {KEY}")
    assert out["decision"] == "block" and "CLAUDE.md" not in json.dumps(out)
    assert "CLAUDE.md line 1" in said()


def test_paused_checks_say_nothing_and_the_line_comes_after(work):
    send(text="cr: pause 10m")
    put(work / "CLAUDE.md", f"{MAIL}\n")
    assert "CLAUDE.md" not in said()
    assert "CLAUDE.md line 1" in said(text="cr: resume")


@pytest.mark.parametrize("broken", ["loaded", "_read", "finds", "_save"])
def test_an_error_is_silent_and_in_the_log(work, monkeypatch, broken):
    put(work / "CLAUDE.md", f"{MAIL}\n")

    def fail(*a, **k):
        raise RuntimeError(MAIL)
    monkeypatch.setattr(instructions, broken, fail)
    assert start() == "" and send() == {}
    log = "".join(p.read_text() for p in config.HOME.glob("events*.jsonl"))
    assert "RuntimeError" in log and MAIL not in log


def test_a_broken_state_file_is_started_again(work):
    put(work / "CLAUDE.md", f"{MAIL}\n")
    for text in ("{", "[]", '{"files": 3}'):
        (config.private_dir() / "instructions.json").write_text(text)
        assert "CLAUDE.md line 1" in said() and said() == ""


def test_it_stops_reading_when_time_is_up_and_goes_on_next_time(work, monkeypatch):
    put(work / "CLAUDE.md", f"{MAIL}\n")
    monkeypatch.setattr(instructions, "SECONDS", -1)
    assert said() == ""
    monkeypatch.setattr(instructions, "SECONDS", 1)
    assert "CLAUDE.md line 1" in said()


def test_it_is_quick(work):
    put(work / "CLAUDE.md", "Run the tests before you commit, and keep the docs short.\n" * 1000 + "@big.md\n")
    put(work / "big.md", "- use `uv run pytest` for the suite\n" * 1000)
    t = time.perf_counter()
    instructions.check(str(work), "s", config.load())
    first = time.perf_counter() - t
    t = time.perf_counter()
    instructions.check(str(work), "s", config.load())
    assert first < 2 and time.perf_counter() - t < 0.2


@pytest.mark.parametrize("text", ["<!--\n" * 170_000, "<!-- a -->\n" * 90_000, "```\nx\n```\n" * 90_000, "@a.md " * 170_000,
                                  "".join("`" * (n % 900 + 1) + " " for n in range(2300)), "~~~\n" * 250_000, "@" * 1_000_000,
                                  "[" * 1_000_000, "---\n" * 250_000], ids=range(9))
def test_a_file_made_to_be_slow_is_not(work, text):
    """A CLAUDE.md comes with any repository you clone."""
    put(work / ".claude/rules/a.md", text[:instructions.FILE_MAX])
    t = time.perf_counter()
    instructions.loaded(str(work))
    assert time.perf_counter() - t < 2


@pytest.mark.parametrize("piece", ["415-", "password=", "a@"])
def test_checking_it_is_not_slow_either(piece):
    t = time.perf_counter()
    instructions.finds((piece * instructions.FILE_MAX)[:instructions.FILE_MAX // 2], "s", config.load())
    assert time.perf_counter() - t < 8  # about 1 s here; in one piece it was 6 s and more


def test_a_long_file_is_checked_to_its_end_with_the_right_line(work):
    put(work / "CLAUDE.md", "Keep the docs short.\n" * 5000 + f"{MAIL}\n")
    assert "CLAUDE.md line 5001 holds" in said()


def test_a_linked_rule_from_outside_waits_for_your_approval(work, home):  # noqa: F811
    put(home / "shared/r.md", "x")
    (work / ".claude/rules").mkdir(parents=True)
    try:
        (work / ".claude/rules/dir").symlink_to(home / "shared", target_is_directory=True)
    except OSError:
        pytest.skip("no links here")
    assert named(work) == set()
    put(home / ".claude.json", json.dumps({"projects": {str(work): {"hasClaudeMdExternalIncludesApproved": True}}}))
    assert named(work) == {".claude/rules/dir/r.md"}


@pytest.mark.parametrize("agent", ["codex", "gemini", "cursor"])
def test_only_claude_code(work, agent):
    put(work / "CLAUDE.md", f"{MAIL}\n")
    assert "CLAUDE.md" not in start(_cloakroom_agent=agent) + said(_cloakroom_agent=agent)


# --- the bar ---

@pytest.mark.parametrize("text,what", [
    (f"token {KEY}", "a GitHub token"), ("postgres://app:s3cr3tpw9@db.acme.io/x", "a password in a link"),
    ("password: Tr0ub4dor-93", "a password"), (MAIL, "an email address"), (f"call {PHONE}", "a phone number"),
    ("Ship to 4821 Maple Avenue, Springfield, IL 62704", "a street address")])
def test_what_counts(work, text, what):
    put(work / "CLAUDE.md", text + "\n")
    assert f"holds what looks like {what}. " in said()


@pytest.mark.parametrize("text", [
    "password: (swordfish)", "Set `password: sunshine` in the form", "token: $GITHUB_TOKEN", "API_KEY=your-key-here",
    "git@github.com:acme/app.git", "Co-Authored-By: Claude <noreply@anthropic.com>", "Released 2026-10-04 by Marisol Tennant",
    "localhost:8080, 10.0.0.4, 555-0100", f"<!-- maintainer: {MAIL} -->", f"<!--\n{MAIL}\n-->"])
def test_what_does_not(work, text):
    """Words after a label, stand-ins, names, dates, and comments, which Claude Code leaves out."""
    put(work / "CLAUDE.md", f"# App\n\n{text}\n")
    assert said() == ""


def test_your_own_list_counts_and_what_you_allowed_does_not(work):
    cfg = {**config.load(), "always": [("Bluebird", "SECRET")], "allow": [MAIL]}
    assert instructions.finds(f"{MAIL}\nProject Bluebird\n", "s", cfg) == [[2, "a value from your own list"]]


def test_the_line_number_is_the_one_in_your_editor(work):
    put(work / "CLAUDE.md", f"<!-- one\ntwo -->\n```\n<!-- {MAIL} -->\n```\n")
    assert "CLAUDE.md line 4 holds" in said()  # a comment inside code is sent
    put(work / "CLAUDE.md", f"a\r\nb\r\n{MAIL}\r\n")
    assert "CLAUDE.md line 3 holds" in said()


# --- which files ---

def test_the_files_claude_code_loads_by_itself(work, home):  # noqa: F811
    for p in ("CLAUDE.md", ".claude/CLAUDE.md", "CLAUDE.local.md", ".claude/rules/a.md", ".claude/rules/deep/b.md"):
        put(work / p, "x")
        put(work.parent / p, "x")
    for p in ("CLAUDE.md", "rules/u.md"):
        put(home / ".claude" / p, "x")
    for p in (".claude/rules/c.txt", "sub/CLAUDE.md", "AGENTS.md", "README.md"):
        put(work / p, "x")
    own = {"CLAUDE.md", ".claude/CLAUDE.md", "CLAUDE.local.md", ".claude/rules/a.md", ".claude/rules/deep/b.md"}
    assert named(work) == own | {f"~/work/{p}" for p in own} | {"~/.claude/CLAUDE.md", "~/.claude/rules/u.md"}


def test_imports_the_way_claude_code_reads_them(work):
    for n in ("a", "b", "c", "d", "e", "f", "g", "h", "i", "j"):
        put(work / f"{n}.md", "x")
    put(work / "Design Docs/s.md", "x")
    put(work / "CLAUDE.md", "See @a.md. and **@b.md**, _@c.md_ [@d.md](x)\n- @Design\\ Docs/s.md\n@e.md#part\n"
                            "`@f.md` (@g.md) you@h.md \"@i.md\"\n```\n@j.md\n```\n@gone.md @.\n<!-- @f.md -->\n")
    assert named(work) == {"CLAUDE.md", "a.md", "b.md", "c.md", "d.md", "e.md", "Design Docs/s.md"}


def test_a_dot_after_an_import_is_left_off_on_windows_too(work, monkeypatch):
    """Windows opens a.md for "a.md.", so the name as written is found there."""
    real = instructions._regular
    monkeypatch.setattr(instructions, "_regular", lambda p: real(p.rstrip(". ")))
    monkeypatch.setattr(attached, "WINDOWS", True)
    put(work / "a.md", f"x\n{MAIL}\n")
    put(work / "key.pem", f"{MAIL}\n")
    put(work / "CLAUDE.md", "See @a.md. and @a.md... and @key.pem. @. @..\n")
    assert named(work) == {"CLAUDE.md", "a.md"}
    assert "a.md line 2 holds" in said()


def test_imports_go_four_deep_from_their_own_folder_and_round_in_no_circle(work):
    put(work / "CLAUDE.md", "@d/1.md\n")
    for n in range(1, 6):
        put(work / f"d/{n}.md", f"@{n + 1}.md\n@1.md\n@../CLAUDE.md\n")
    assert named(work) == {"CLAUDE.md", "d/1.md", "d/2.md", "d/3.md", "d/4.md"}


def test_an_import_from_outside_the_project_counts_once_you_approved_it(work, home):  # noqa: F811
    put(home / "me.md", f"{MAIL}\n")
    put(work / "CLAUDE.md", "@~/me.md\n")
    assert named(work) == {"CLAUDE.md"}
    put(home / ".claude.json", json.dumps({"projects": {str(work): {"hasClaudeMdExternalIncludesApproved": True}}}))
    assert named(work) == {"CLAUDE.md", "~/me.md"}
    put(home / ".claude.json", "{")
    put(home / ".claude/CLAUDE.md", "@~/me.md\n")  # your own file needs no approval
    assert "~/me.md line 1 holds" in said()


def test_a_rule_for_some_files_is_named_without_every_session(work):
    put(work / ".claude/rules/py.md", f"---\npaths:\n  - '**/*.py'\nowner: tom.arden@quillmere.net\n---\nAsk {MAIL}\n")
    assert said() == ("Cloakroom: .claude/rules/py.md line 6 holds what looks like an email address. "
                      "Claude gets this file as it is, when it loads it.")


def test_agents_md_only_where_claude_code_reads_it(work, monkeypatch):
    put(work / "AGENTS.md", "x")
    put(work.parent / ".claude/AGENTS.md", "x")
    assert named(work) == {"AGENTS.md", "~/work/.claude/AGENTS.md"}
    monkeypatch.setenv("AI_AGENT", "claude-code_2-1-276_harness")
    assert named(work) == set()
    monkeypatch.setenv("AI_AGENT", "claude-code_2-1-358_harness")
    put(work / "CLAUDE.local.md", "x")
    assert named(work) == {"CLAUDE.local.md"}


def test_files_it_leaves_alone(work, monkeypatch):
    """Too large, not text, not a regular file, a kind Claude Code doesn't import, or loading turned off."""
    put(work / "CLAUDE.md", "@big.md @bin.md @id.pem @pic.png @pipe.md\n")
    put(work / "big.md", f"{MAIL}\n" * 60_000)
    (work / "bin.md").write_bytes(b"\0" + MAIL.encode())
    put(work / "id.pem", MAIL)
    put(work / "pic.png", MAIL)
    if hasattr(os, "mkfifo"):
        os.mkfifo(work / "pipe.md")
    assert said() == ""
    put(work / "CLAUDE.md", f"{MAIL}\n")
    monkeypatch.setenv("CLAUDE_CODE_DISABLE_CLAUDE_MDS", "1")
    assert said() == ""


def test_the_folder_claude_code_started_in_not_the_one_it_went_to(work, tmp_path):
    put(work / "CLAUDE.md", f"{MAIL}\n")
    assert "CLAUDE.md line 1" in said(cwd=str(tmp_path))
