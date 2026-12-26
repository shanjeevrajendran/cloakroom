"""1.7.0 (GitHub issue 36): a file attached with @ in Claude Code reaches the model without any tool call, so it is checked
when the message is sent. The model is a stand-in; every value is made up."""
import json
import os
import time

import pytest
from conftest import strict_prompts
from test_false_alarms_162 import model  # noqa: F401  (a fixture)
from test_typed import KEY, SSN, STOPS, WARNS, ask, clock, mode  # noqa: F401  (fixtures)

from cloakroom import attached, client, hook

EMAIL = "o.vashti@quillmere.net"
TIP = "Ask Claude to read the file instead of attaching it with @: Cloakroom masks it on the way in."


@pytest.fixture
def folder(tmp_path):
    d = tmp_path / "project"
    (d / "docs").mkdir(parents=True)
    (d / "scope" / "pkg").mkdir(parents=True)
    (d / "key.env").write_text(f"A=1\nB=2\nSTRIPE={KEY}\n")
    (d / "people.txt").write_text(f"mail {EMAIL}\nand p.quill@quillmere.net\n")
    (d / "my notes.txt").write_text(f"x\n{SSN}\n")
    (d / "clean.md").write_text("hello\n")
    (d / "docs" / "a.md").write_text(f"use {KEY}\n")
    (d / "scope" / "pkg" / "index.js").write_text(f"k = '{KEY}'\n")
    (d / "photo.png").write_bytes(b"\x89PNG\r\n\x1a\n\0\0")
    (d / "tool.bin").write_bytes(b"\0\1\2" + KEY.encode())
    return d


@pytest.fixture
def send(folder, monkeypatch):
    for name in ("CLAUDE_CODE_DISABLE_FILE_MENTIONS", "AI_AGENT"):  # the suite may run inside Claude Code
        monkeypatch.delenv(name, raising=False)

    def prompt(text, session="s", **more):
        return hook.handle("prompt", {"session_id": session, "cwd": str(folder), "prompt": text, **more}) or {}
    return prompt


def test_a_key_in_the_file_stops_the_message_once(send, clock, mode):  # noqa: F811
    out = send("explain @key.env please")
    assert out["reason"] == (
        f"Not sent: @key.env holds what looks like a live Stripe key (line 3). {TIP} "
        "Send the same message again to send it as it is.\n\n"
        "Or send this safe copy. Claude sees placeholders, not the real values:\nexplain key.env please\n\n"
        "Other ways: cr! <your message> sends one message unchecked; cr: pause 10m stops checking for 10 minutes; "
        "cr: resume starts again.")
    clock(30)
    assert "decision" not in send("explain @key.env please")


@pytest.mark.parametrize("text,what", STOPS, ids=range(len(STOPS)))
def test_every_kind_that_stops_a_typed_message(text, what, send, folder, mode):  # noqa: F811
    (folder / "f.txt").write_text(f"one\n{text}\n")
    out = send("see @f.txt")
    assert out["decision"] == "block" and f"@f.txt holds what looks like {what} (line 2)" in out["reason"]
    assert "Qw7rTz91" not in out["reason"] and text.split()[-1] not in out["reason"]


@pytest.mark.parametrize("text", [w[0] for w in WARNS] + [EMAIL, "415-820-4471", "14 Branston Lane, Aldermoor"], ids=range(len(WARNS) + 3))
def test_anything_else_private_stops_the_message_once_too(text, send, clock, folder, mode):  # noqa: F811
    (folder / "f.txt").write_text(f"one\n{text}\n")
    out = send("see @f.txt")
    assert out["decision"] == "block" and out["reason"].startswith("Not sent: @f.txt holds 1 ") and TIP in out["reason"]
    assert "Send the same message again to send it as it is." in out["reason"] and text not in out["reason"]
    clock(30)
    assert send("see @f.txt") == {} and send("again @f.txt") == {}  # once for a file as it is
    (folder / "f.txt").write_text(f"changed\n{text}\n")
    assert send("again @f.txt")["decision"] == "block"


def test_the_message_for_an_email_in_a_file(send, folder):
    (folder / "a.txt").write_text(f"mario rossi {EMAIL}\n")
    assert send("@a.txt")["reason"] == (
        f"Not sent: @a.txt holds 1 email address. {TIP} Send the same message again to send it as it is.\n\n"
        "Or send this safe copy. Claude sees placeholders, not the real values:\na.txt\n\n"
        "Other ways: cr! <your message> sends one message unchecked; cr: pause 10m stops checking for 10 minutes; "
        "cr: resume starts again.")


def test_a_key_and_an_email_in_one_file_and_a_full_path(send, clock, folder):  # noqa: F811
    (folder / "f.txt").write_text(f"{KEY}\nmail {EMAIL} or p.quill@quillmere.net, call 415-820-4471\n")
    said = send(f"see @{folder}/f.txt")["reason"]
    assert "holds what looks like a live Stripe key (line 1), 2 email addresses and 1 phone number. " in said
    assert f"see {folder}/f.txt" in said and "No safe copy" not in said
    clock(30)
    assert send(f"see @{folder}/f.txt") == {}


def test_what_only_the_model_finds_stops_it_too(send, folder, model):  # noqa: F811
    from cloakroom import config
    model["Ann Okafor"] = "PERSON"
    (folder / "f.txt").write_text("by Ann Okafor\n")
    (config.private_dir() / "config.json").write_text(json.dumps({"mode": "full"}))
    os.environ["CLOAKROOM_MODE"] = "full"
    assert "@f.txt holds 1 name. " in send("see @f.txt")["reason"]


@pytest.mark.parametrize("form", ["@key.env", "see @key.env.", "(see) @key.env, and", 'use @"key.env"', "@./key.env", "@key.env?", "a\n@key.env\nb",
                                  "@{here}/key.env", "@key.env#L3", "@key.env#L2-3", "@key.env#3", "@key.env)", "@docs/../key.env",
                                  "@key.env#top", "@key.env#top.", '@"key.env#top"', "@key.env#", "@key.env#L3-x", "@key.env#a#b",
                                  "@key.env\uff0c", "@key.env\u3002", "@key.env\uff09\u3001", "@key.env\u201d", "@key.env\u2026", "@key.env#L3\uff0c",
                                  "@key.env\uff0c\u8bf7\u770b", "@key.env\u8bf7\u770b", "@key.env\u8bf7,\u770b.", "@key.env\xe9", "@key.env\U0001f600",
                                  "@key.env#L3\uff0c\u8bf7", '@"key.env"\u8bf7', *(f"@key.env{c}" for c in "-/>|=<~&%$^+\\@[{(`*:"),
                                  '<pasted_content id="7f">\n@key.env\n</pasted_content id="7f">\nwhat?'])
def test_paths_are_found_as_claude_code_finds_them(form, send, folder):
    out = send(form.replace("{here}", str(folder)))
    assert out.get("decision") == "block" and "(line 3)" in out["reason"]


def test_a_path_with_spaces_and_one_from_your_home(send, folder, monkeypatch):
    assert "@my notes.txt holds what looks like a social security number (line 2)" in send('see @"my notes.txt"')["reason"]
    monkeypatch.setenv("HOME", str(folder))
    monkeypatch.setenv("USERPROFILE", str(folder))
    assert send("see @~/key.env")["decision"] == "block"


@pytest.mark.parametrize("text", [
    "see @clean.md", "mail o.vashti@key.env", "npm i @scope/pkg", "see @docs", "see @docs/", "@nobody hi", "x@key.env", "`@key.env`",
    "@key.env#L1-2", "@key.env#L1", "@tool.bin", "@", "@ key.env", '@""', "@agent-x", "see key.env", "@key.env:3"])
def test_what_is_no_attached_file_or_holds_nothing(text, send):
    assert send(text) == {}


def test_a_name_with_a_hash_or_such_punctuation_is_tried_as_typed_first(send, folder):
    (folder / "clean.md#top").write_text(f"{KEY}\n")
    (folder / "clean.md\uff0c").write_text(f"{SSN}\n")
    (folder / "key.env#clean").write_text("hello\n")
    assert "@clean.md#top holds what looks like a live Stripe key (line 1)" in send("see @clean.md#top")["reason"]
    assert "@clean.md\uff0c holds what looks like a social security number" in send("see @clean.md\uff0c")["reason"]
    assert send("see @key.env#clean", "other") == {}


@pytest.mark.parametrize("form", ["@key.env.", "@key.env...", '@"key.env. "', "@key.env.#L3"])
def test_windows_opens_a_name_without_the_dots_and_spaces_after_it(form, send, folder, monkeypatch):
    real = attached._regular
    monkeypatch.setattr(attached, "_regular", lambda p: real(p.rstrip(". ")))
    monkeypatch.setattr(attached, "WINDOWS", True)
    reason = send(f"explain {form} please")["reason"]
    assert "holds what looks like a live Stripe key (line 3)" in reason
    assert "#" in form or "@key.env holds" in reason


def test_a_file_the_app_names_in_its_own_note_is_not_yours(send):
    from test_typed import NOTE
    assert send(NOTE % "see @key.env now" + "ok") == {}


def test_what_can_not_be_checked_is_said_once_and_never_stops(send, folder):
    (folder / "big.txt").write_text("x" * (attached.FILE_MAX + 1))
    out = send("see @photo.png and @big.txt")
    assert out == {"systemMessage": "Cloakroom: sent without being checked: @photo.png (it is a picture or a PDF), "
                                    f"@big.txt (it is larger than 1 MB). {TIP}"}
    assert send("see @photo.png") == {}


@pytest.mark.skipif(os.name == "nt" or not hasattr(os, "mkfifo") or os.geteuid() == 0, reason="POSIX files")
def test_a_pipe_a_locked_file_and_a_link(send, folder):
    os.mkfifo(folder / "pipe")
    assert send("see @pipe") == {}  # not opened: it would wait for ever
    (folder / "locked.txt").write_text(KEY)
    (folder / "locked.txt").chmod(0)
    assert "it can't be read" in send("see @locked.txt")["systemMessage"]
    (folder / "link").symlink_to(folder / "key.env")
    assert send("see @link")["decision"] == "block"


def test_your_words_and_a_file_together(send):
    said = send(f"my number is {SSN}, see @key.env")["reason"]
    assert said.startswith("Not sent: looks like a social security number, and @key.env holds what looks like a live Stripe key (line 3). ")
    assert SSN not in said and "see key.env" in said


def test_with_strict_prompts_a_file_stops_it_every_time(send, clock):
    strict_prompts()
    out = send("see @key.env")
    assert out["decision"] == "block" and "put cr! in front" in out["reason"]
    for _ in range(3):
        out = send("see @people.txt")
        assert out["decision"] == "block" and "@people.txt holds 2 email addresses. " in out["reason"]
        assert "put cr! in front" in out["reason"] and "same message again" not in out["reason"]
        clock(30)
    assert "decision" not in send("cr! see @people.txt")
    both = send(f"mail {EMAIL} about @key.env")["reason"]
    assert both.startswith(hook.STOPPED) and "Also @key.env holds" in both


def test_cr_and_pause_skip_the_files_too(send):
    assert "decision" not in send("cr! see @key.env")
    send("cr: pause 10m")
    assert "decision" not in send("see @key.env")


def test_only_claude_code_attaches_files_this_way(send, monkeypatch, capsys, folder):
    for agent in ("codex", "gemini"):
        assert ask(agent, f"see @{folder}/key.env", monkeypatch, capsys)[0] == "passes"


@pytest.mark.parametrize("value,agent,read_masked", [
    ("1", "claude-code_2-1-358_harness", True), ("1", "claude-code_2-1-299_harness", True), ("1", "claude-code_2-2-0_agent", True),
    ("true", "claude-code_3-0-0_harness", True), (" Yes ", "claude-code_2-1-358_harness", True), ("on", "claude-code_2-1-358_harness", True),
    ("1", "claude-code_2-1-298_harness", False), ("1", "claude-code_2-0-400_harness", False), ("1", "", False), ("1", "other_9-9-9", False),
    ("1", "claude-code_x", False), ("0", "claude-code_2-1-358_harness", False), ("", "claude-code_2-1-358_harness", False),
    ("2", "claude-code_2-1-358_harness", False), (None, "claude-code_2-1-358_harness", False)])
def test_with_claude_codes_setting_on_the_file_is_read_masked(value, agent, read_masked, send, monkeypatch):
    """Claude Code then sends the path alone. Older versions don't know the setting; one that can't be told counts as older."""
    monkeypatch.setenv("AI_AGENT", agent)
    if value is not None:
        monkeypatch.setenv("CLAUDE_CODE_DISABLE_FILE_MENTIONS", value)
    for text in ("see @key.env", "see @people.txt"):
        out = send(text)
        assert out == {} if read_masked else out["decision"] == "block"


def test_a_slow_model_leaves_the_rules(send, folder, monkeypatch, model):  # noqa: F811
    monkeypatch.setenv("CLOAKROOM_MODE", "full")

    def slow(*a, **k):
        raise client.Unavailable(client.SLOW)
    monkeypatch.setattr(client, "find", slow)
    assert "2 email addresses" in send("see @people.txt")["reason"] and send("see @key.env")["decision"] == "block"
    assert "only its known formats were: the local model didn't answer in time" in send("see @clean.md")["systemMessage"]
    (folder / "long.md").write_text("hello there\n" * 10000)
    assert "too long for the local model" in send("see @long.md")["systemMessage"]


def test_many_and_long_files_are_quick(send, folder):
    for i in range(30):
        (folder / f"n{i}.txt").write_text("some words here\n" * 6000)
    began = time.time()
    out = send(" ".join(f"@n{i}.txt" for i in range(30)))
    assert time.time() - began < 8 and "only the first 20 files" in out["systemMessage"]
    began = time.time()
    send("@" * 100000)
    send("@a " * 30000)
    assert time.time() - began < 5


def test_nothing_of_the_file_is_kept(send):
    from pathlib import Path
    from cloakroom import config
    send("see @key.env")
    send("see @people.txt")
    kept = b"".join(f.read_bytes() for f in Path(config.HOME).rglob("*") if f.is_file())
    assert KEY.encode() not in kept and EMAIL.encode() not in kept
