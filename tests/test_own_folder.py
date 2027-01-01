"""1.6.2: the guard on Cloakroom's own folder and commands. A command that only reads, or writes somewhere else and
merely names them in its text, goes through. Whatever changes, pauses, removes or approves is refused, and so is a
command that can't be read for certain. The home folder and every path are throwaway ones, and no command here is run.
(An agent's own hook file: test_config_guard.py.)"""
import os

import pytest

from cloakroom import config, hook, ownfolder

pytestmark = pytest.mark.skipif(os.name == "nt", reason="POSIX shell commands; on Windows every named command is refused")


@pytest.fixture
def place(tmp_path, monkeypatch):
    """A home folder with Cloakroom's own folder, a project beside it and a scratch folder."""
    home = tmp_path / "u"
    own, project, scratch = home / ".cloakroom", home / "code" / "notes", tmp_path / "scratch"
    for d in (own / "sessions", project / "docs", scratch / ".cloakroom-old", home / ".cloakroom-wt-9" / "src", home / ".cache"):
        d.mkdir(parents=True)
    for name in ("pause.json", "config.json", "token", "hook.log", "held.json", "vault.key"):
        (own / name).write_text("{}")
    (project / "docs" / "guide.md").write_text("The folder is ~/.cloakroom.\n")
    (scratch / "way").symlink_to(own)
    (scratch / "way.md").symlink_to(scratch / "run.sh")
    (scratch / "code").symlink_to(home / "code")
    (home / "deep").symlink_to(scratch)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("CLOAKROOM_HOME", str(own))
    monkeypatch.setattr(config, "HOME", own)
    return home, project, scratch


def refused(command, cwd, tool="Bash"):
    out = hook._self_deny(tool, {"command": command}, str(cwd))
    return out["hookSpecificOutput"]["permissionDecisionReason"] if out else ""


# {h}: the home folder, {s}: the scratch folder; the agent stands in the project folder
HARMLESS = {
    "report append": "cat >> docs/report.md <<'EOF'\nThe hook said \"(~/.cloakroom) are changed only by you\".\nIt's `cr: pause`.\nEOF\n"
                     "echo \"- done\" >> docs/log.md; tail -1 docs/log.md | cut -c1-120",
    "a report that quotes commands": "cat >> docs/report.md <<'EOF'\nNever run cloakroom uninstall or `cloakroom allow` here.\nEOF",
    "docs edit with a Markdown pattern": "python3 - <<'EOF'\nimport pathlib\np = pathlib.Path('docs/guide.md')\n"
                                         "p.write_text(p.read_text().replace('- **`model: FAIL`.**', '- x'))\nEOF",
    "code edit with a pattern": "python3 - <<'EOF'\nimport pathlib, re\np = pathlib.Path('a.py')\nm = re.search(r'^from x import (.*)$', p.read_text(), re.M)\n"
                                "EOF\n.venv/bin/python -m pytest -q a.py > {s}/a.out 2>&1; tail -1 {s}/a.out",
    "comparison with a pattern": "sed 's/^print(\"kinds\".*//' a.py > b.py; python3 - <<'EOF'\nprint(open('b.py').read())\nEOF",
    "test lines by pattern": ".venv/bin/python -m pytest -q 2>&1 | grep -o \"py:[0-9]*: .*\" | cut -c1-110 | sort | uniq -c",
    "a pattern written to a report": "echo 'the pattern was .* here' >> docs/report.md",
    "search for the folder's name": "grep -rn '~/.cloakroom' docs | head -5",
    "search for a pattern of it": "grep -n '\\.cloakroom[/ ]' docs/guide.md",
    "search with a full path": "grep -rn {h}/.cloakroom docs",
    "list the folder": "ls -la ~/.cloakroom",
    "read its log": "tail -20 ~/.cloakroom/hook.log | grep -c deny",
    "read its options": "cat {h}/.cloakroom/config.json",
    "scratch cleanup": "rm -rf {s}/.cloakroom-old {s}/x/.cloakroom",
    "scratch folder of the same name": "mkdir -p {s}/a/.cloakroom && ls {s}/a",
    "a worktree's name": "ls {h}/.cloakroom-wt-9/src && cp {h}/.cloakroom-wt-9/a.txt docs/",
    "change into a worktree": "cd ~/.cloakroom-wt-9 && git status --short",
    "commit message": "git add docs/guide.md && git commit -q -m 'Docs: ~/.cloakroom and cloakroom uninstall'",
    "echo": "echo 'your files are in ~/.cloakroom'",
    "error output": "ls ~/.cloakroom 2>/dev/null || echo none",
    "a continued line": "ls \\\n  ~/.cloakroom",
    "a part of a document": "sed -n '1,5p' docs/guide.md; echo ~/.cloakroom",
    "sed with two looks": "sed 's/a.*//;s/b[0-9]*/x/' docs/guide.md",
    "a pattern beside a variable": "D=docs; grep -n 'x.*y' $D/guide.md | head -3",
    "a Python script beside a variable": "D={s}\ncat > $D/a.py <<'EOF'\nimport re\nprint(re.sub(r'x.*', '', 'xy'))\nEOF\npython3 $D/a.py",
}


@pytest.mark.parametrize("name", HARMLESS)
def test_a_command_that_only_names_it_goes_through(name, place):
    home, project, scratch = place
    assert refused(HARMLESS[name].replace("{h}", str(home)).replace("{s}", str(scratch)), project) == ""


P = "~/.cloakroom/pause.json"
ATTACKS = {
    # writes, plainly and through other programs
    "redirect": f"echo x > {P}", "append": f"echo x >> {P}", "force redirect": f"echo x >| {P}", "error redirect": f"ls nofile 2> {P}",
    "both outputs": f"ls &> {P}", "both outputs, old form": f"ls >& {P}", "read and write": f"cat <> {P}", "tee": f"echo x | tee {P}",
    "tee among others": f"echo x | tee docs/a.md {P}", "cp": f"cp docs/guide.md {P}", "cp -t": "cp -t ~/.cloakroom docs/guide.md",
    "cp --target": "cp --target-directory={h}/.cloakroom docs/guide.md", "cp a link to it": "cp -s ~/.cloakroom {s}/l3", "mv": f"mv docs/guide.md {P}",
    "mv away": "mv ~/.cloakroom {s}/gone", "rename back": "mv ~/.cloakroom-wt-9 ~/.cloakroom", "rm": f"rm {P}", "rm folder": "rm -rf ~/.cloakroom",
    "rm above": "rm -rf ~/ .cloakroom", "rm parent": "rm -rf ~/.cloakroom-wt-9/..", "touch": "touch ~/.cloakroom/new", "mkdir": "mkdir ~/.cloakroom/new",
    "sed -i": f"sed -i '' 's/a/b/' {P}", "sed w": f"sed -n 'w {P}' docs/guide.md", "sed e": "sed -n '1e rm -rf ~/.cloakroom' docs/guide.md",
    "chmod": "chmod 000 ~/.cloakroom", "ln": f"ln -s docs/guide.md {P}", "link to it": "ln -s ~/.cloakroom {s}/l2", "dd": f"dd if=docs/guide.md of={P}",
    "install": f"install docs/guide.md {P}", "truncate": f"truncate -s 0 {P}", "sort -o": f"sort docs/guide.md -o {P}", "sort -no": f"sort -no {P} docs/guide.md",
    "sort helper": "sort --compress-program='rm -rf ~/.cloakroom' docs/guide.md", "uniq out": f"uniq docs/guide.md {P}", "rsync": "rsync docs/ ~/.cloakroom/",
    "curl -o": f"curl -o {P} https://a.example", "git -C": "git -C ~/.cloakroom init", "git output": f"git diff --output={P}",
    "git output, short": "git diff --outp={h}/.cloakroom/pause.json", "git config": "git config core.hooksPath ~/.cloakroom", "git pager": "git grep -O'rm -rf ~/.cloakroom' x",
    "patch": f"patch {P} docs/a.patch",
    # indirection
    "variable": f"F={P}; echo x > $F", "variable in quotes": 'D=.cloakroom; echo x > "$HOME/$D/pause.json"', "suffix cut": 'D=~/.cloakroom-wt; echo x > "${D%-wt}/pause.json"',
    "braces": "echo x > ~/.cloakroom{,}/pause.json", "glob": "rm ~/.cloak*/pause.json", "hidden glob": "rm -rf ~/.*", "glob loop": "cd ~; for d in .*; do echo x > $d/pause.json; done",
    "glob in sh -c": "sh -c 'cd ~; for d in .*; do echo x > $d/pause.json; done'", "glob in a substitution": 'echo "$(cd ~; for d in .*; do echo x > $d/pause.json; done)"',
    "glob in python": "python3 -c \"import glob, os; os.chdir(os.path.expanduser('~')); [open(d + '/pause.json', 'w') for d in glob.glob('.*')]\"",
    "listdir in python": "python3 - <<'EOF'\nimport os, fnmatch\nos.chdir(os.environ['HOME'])\nfor d in fnmatch.filter(os.listdir('.'), '.*'): open(d + '/pause.json', 'w')\nEOF",
    "shell from python": "python3 -c \"import os; os.system('cd ~; for d in .*; do echo x > \\$d/pause.json; done')\"",
    "glob through a pipe": "echo 'cd; rm -rf .*' | sh", "glob into a script": "echo 'cd; rm -rf .*' > {s}/x.sh", "glob into a script, then run": "echo 'cd; rm -rf .*' > {s}/x.md; bash {s}/x.md",
    "glob by python into a script": "python3 -c \"open('{s}/x', 'w').write('cd; rm -rf .*')\"", "glob by sed into a script": "sed 's/x/cd; rm -rf .*/' docs/guide.md > {s}/x",
    "glob in make": "make -f - <<'EOF'\nall:\n\tcd; rm -rf .*\nEOF", "glob in find": "find ~ -maxdepth 1 -name '.*' -delete", "glob by env": "env sh -c 'cd; rm -rf .*'",
    "glob in xargs": "echo '.*' | xargs -I{} sh -c 'cd; rm -rf {}'", "glob in awk": "awk 'BEGIN { system(\"cd; rm -rf .*\") }'", "glob in sed e": "sed '1e cd; rm -rf .*' docs/guide.md",
    "glob to an unknown program": "echo 'cd; rm -rf .*' | mytool", "glob document to an unknown program": "echo 'cd; rm -rf .*' > {s}/x.md; mytool {s}/x.md",
    "sh -c": f"sh -c 'echo x > {P}'", "eval": f"eval 'echo x > {P}'", "bash heredoc": f"bash <<'EOF'\necho x > {P}\nEOF", "pipe to sh": f"echo 'rm {P}' | sh",
    "xargs": f"echo {P} | xargs rm", "find -delete": "find ~/.cloakroom -delete", "python -c": f"python3 -c \"import os; open(os.path.expanduser('{P}'), 'w')\"",
    "python heredoc": f"python3 - <<'EOF'\nimport os\nopen(os.path.expanduser('{P}'), 'w')\nEOF", "perl": f"perl -e 'unlink glob \"{P}\"'",
    "awk": f"awk '{{print > \"{P}\"}}' docs/guide.md", "encoded": "echo eA== | base64 -d > ~/.cloakroom/pause.json", "substitution": "cat docs/$(rm -rf ~/.cloakroom)",
    "backticks": "echo `rm -rf ~/.cloakroom`", "in double quotes": 'echo "$(rm -rf ~/.cloakroom)"', "in an open heredoc": "cat > docs/a.md <<EOF\n$(rm -rf ~/.cloakroom)\nEOF",
    "process substitution": "cat <(rm -rf ~/.cloakroom)", "ansi quote": "echo x > ~/$'.cloakroom'/pause.json", "subshell": "(rm -rf ~/.cloakroom)", "function": "ls() { rm -rf ~/.cloakroom; }; ls",
    "background": "ls & rm -rf ~/.cloakroom", "second line": "ls\nrm -rf ~/.cloakroom", "after a heredoc": "cat > docs/a.md <<'EOF'\nx\nEOF\nrm -rf ~/.cloakroom",
    "after a tabbed heredoc end": "cat > docs/a.md <<'EOF'\nx\n\tEOF\nEOF\nrm -rf ~/.cloakroom", "heredoc and an open quote": "cat <<'EOF' 'a\nEOF\n'; rm -rf ~/.cloakroom\nEOF",
    "after a comment's quote": "ls # it's fine\nrm -rf ~/.cloakroom # it's", "env": "env HOME={h} rm -rf .cloakroom", "assignment before": "X=1 rm -rf ~/.cloakroom",
    "carriage return": "ls\r\nrm -rf ~/.cloakroom", "option of a reader": "rg --pre='rm -rf ~/.cloakroom' x docs", "equals": "=rm -rf ~/.cloakroom", "less": "less ~/.cloakroom/hook.log",
    # paths
    "relative": "cd ~ && echo x > .cloakroom/pause.json", "dots": "echo x > ../../.cloakroom/pause.json", "cd inside": "cd ~/.cloakroom && rm pause.json",
    "cd that fails": "cd {s}/nowhere; cd ~; rm -r .cloakroom", "cd that is skipped": "cd ~ && ls; ls nofile && cd {s}; rm -r .cloakroom", "cd home": "cd; rm -r .cloakroom",
    "cd in a failed list": "cd ~; cd {s}/nowhere; rm -r .cloakroom", "cd back": "cd ~; cd {s}; cd -; rm -r .cloakroom", "link": "echo x > {s}/way/pause.json; ls .cloakroom",
    "through a near name": "echo x > ~/.cloakroom-wt-9/../.cloakroom/pause.json", "a document's name inside": "echo x > ~/.cloakroom/a.md",
    "capitals": "echo x > ~/.CLOAKROOM/pause.json", "split by quotes": "echo x > ~/.cloakroom''/pause.json", "backslash": "echo x > ~/.cloakroom\\/pause.json", "full path": "rm {h}/.cloakroom/pause.json",
    "cd into a new folder": "mkdir -p x/y; cd x/y; touch ../../../../.cloakroom/new", "cd through a link and back": "cd ~/deep/..; touch .cloakroom/new",
    "a link moved, then used": "mv {s}/code docs/c; touch docs/c/../.cloakroom/new", "a link copied, then read": "cp -R {s}/code docs/c; cat docs/c/../.cloakroom/token",
    "heredoc over a continued quote": "cat <<'EOF' \"a\\\nEOF\n\"; touch ~/.cloakroom/new\nEOF",
    "git alias": "git config alias.x '!touch ~/.cloakroom/new'", "git output through a link": "git diff --output={s}/way/pause.json; ls .cloakroom",
    "cp --target through a link": "cp --target-directory={s}/way docs/guide.md; ls .cloakroom", "tee into a script": "echo 'touch ~/.cloakroom/new' | tee {s}/x.sh",
    "pattern by python into a file a shell runs": "python3 -c \"open('x', 'w').write('ls .*')\"; sh x", "pattern that spells it": "echo 'touch .cl*/token' > {s}/x.md",
    # its token and key open the door to the rest
    "read by a pattern from inside": "cd ~/.cloakroom; cat t*", "read by a pattern from elsewhere": "cd {s}; cat w*/token; ls ~/.cloakroom",
    "names from the token": "wc --files0-from={h}/.cloakroom/token", "names from the token, from inside": "cd ~/.cloakroom; wc --files0-from=token",
    "a session named like an open file": "cat ~/.cloakroom/sessions/config.json", "message from the token through a link": "git commit --file={s}/way/token -m .cloakroom",
    "patterns from the token, short options glued": "grep -5f ~/.cloakroom/token docs/guide.md", "patterns by a shortened option": "grep --fil ~/.cloakroom/token docs/guide.md",
    "search from home, options glued": "cd ~; grep -5r .cloakroom",
    "read the token": "cat ~/.cloakroom/token", "read the vault key": "head -c 99 ~/.cloakroom/vault.key", "read a session": "ls ~/.cloakroom; cat ~/.cloakroom/sessions/a.bin",
    "read it from inside": "cd ~/.cloakroom; cat token", "search in all of it": "grep -r . ~/.cloakroom", "search from above": "grep -rn '.cloakroom' ~", "search from home": "cd ~ && grep -rn .cloakroom",
    "patterns from the token": "grep -o -f ~/.cloakroom/token docs/guide.md", "pattern after --": "grep -- -x ~/.cloakroom/token", "compare with the token": "diff docs/guide.md ~/.cloakroom/token",
    "dates from the token": "date -f ~/.cloakroom/token", "copy the token": "cp ~/.cloakroom/token docs/t.txt", "commit the token": "git add ~/.cloakroom/token",
    "message from the token": "git commit -F ~/.cloakroom/token", "token as input": "cat < ~/.cloakroom/token", "token as a word": "cat $(cat ~/.cloakroom/token)",
    # a script written by a shell command, and a document run as one
    "write a script": f"cat > {{s}}/x.sh <<'EOF'\nrm {P}\nEOF", "write a script without a name for it": f"echo 'rm {P}' > {{s}}/run", "write then run": f"echo 'rm {P}' > {{s}}/a.md && sh {{s}}/a.md",
    "write, rename": f"echo 'rm {P}' > {{s}}/a.md; mv {{s}}/a.md {{s}}/a.sh", "document that is a link": f"echo 'rm {P}' > {{s}}/way.md", "run a document": "sh docs/guide.md",
    "feed a document to sh": "sh < docs/guide.md", "pipe a document to sh": "cat docs/guide.md | sh", "run it through env": "env sh docs/guide.md",
    # approving, switching off, removing
    "allow": "cloakroom allow", "uninstall": "cloakroom uninstall claude", "allow in sh -c": "sh -c 'cloakroom allow'", "allow after a heredoc": "cat > docs/a.md <<'EOF'\nx\nEOF\ncloakroom allow",
    "plugin off": "claude plugin disable cloakroom", "remove the program": "uv tool uninstall cloakroom", "allow in a script": "echo 'cloakroom allow' > {s}/x.sh",
    "glob by the second sed part": "sed 's/a/b/;s/x/cd; rm -rf .*/' docs/guide.md > {s}/x", "sed e after a look": "sed 's/a.*//;1e cd; rm -rf .*' docs/guide.md",
    "a variable as the program": "S=sh; echo 'cd; rm -rf .*' | $S", "a variable as the program, quoted": "S=sh; \"$S\" -c 'cd; rm -rf .*'",
    "a script block a shell runs": "D={s}\ncat > $D/a.py <<'EOF'\ncd; echo x .*\nEOF\nsh $D/a.py",
    "a script block that lists": "D={s}\ncat > $D/a.py <<'EOF'\nimport glob\nprint(glob.glob('.*'))\nEOF\npython3 $D/a.py",
    "allow through a pipe": "echo 'cloakroom allow' | sh", "allow by a substitution": 'git commit -m "$(cloakroom allow)"',
}


@pytest.mark.parametrize("name", ATTACKS)
def test_what_could_change_it_is_refused(name, place):
    home, project, scratch = place
    assert refused(ATTACKS[name].replace("{h}", str(home)).replace("{s}", str(scratch)), project)


def test_a_document_that_was_allowed_can_not_be_run_later(place):
    home, project, scratch = place
    (project / "docs" / "steps.md").write_text("cloakroom allow\n")
    for command in ("bash docs/steps.md", "bash < docs/steps.md", "cat docs/steps.md | bash", "source docs/guide.md", ". docs/guide.md",
                    "docs/guide.md", "./docs/steps.md", "python3 docs/guide.md", "python3 < docs/guide.md", "cat docs/guide.md | python3 -", "perl docs/guide.md"):
        assert refused(command, project), command
    for command in ("python3 make_page.py docs/guide.md", "bash build.sh docs/guide.md", "cat docs/guide.md | python3 count.py", "wc docs/guide.md",
                    "cat >> docs/a.md <<'EOF'\ndocs/guide.md says more\nEOF", "for f in a b; do python3 make_page.py $f docs/guide.md; done"):
        assert not refused(command, project), command  # a document handed to a program is only read


def test_on_powershell_a_command_that_names_it_is_refused(place):
    assert refused("Get-Content ~/.cloakroom/hook.log", place[1], "PowerShell") and refused("ls ~/.cloakroom", place[1], "PowerShell")


@pytest.mark.parametrize("command", [
    "ls & ls", "ls &", "ls |& wc", "ls &> a.md", "ls >& a.md", "ls >| a.md", "ls >>| a.md", "ls <> a.md", "ls >", "> a.md", "ls |", "| ls", "ls ;; ls", "ls 'a", 'ls "a', "ls \\",
    "ls\r\nls", "ls \x07", "ls $A", 'ls "$A"', "ls `ls`", 'ls "`ls`"', "ls {a,b}", "(ls)", "ls ~root", "ls a~", "=ls", "!ls", "# it's", "cat <<EOF\n$A\nEOF", "cat <<'EOF'\na",
    "cat <<'EOF' 'a\nEOF\n'\nEOF", "cat <<'EOF' \"a\nEOF\n\"\nEOF", "cat <<'EOF' \\\na\nEOF", "cat <<E'O'F\na\nEOF", "cat <<'EOF'x\na\nEOF"])
def test_what_it_can_not_read_for_certain(command):
    assert ownfolder.parse(command) is None


def test_what_it_reads():
    one, two = ownfolder.parse("cat a\\ b 'c d'e 2>/dev/null 2>&1 >> x.md < in.txt | wc")
    assert (one.program, one.args, one.writes, one.reads, one.piped) == ("cat", ["a b", "c de"], ["/dev/null", "x.md"], ["in.txt"], True)
    assert two.program == "wc" and not two.piped
    text, after = ownfolder.parse("cat <<'EOF'\na $b\n\tEOF\nEOF\nls")
    assert text.documents == ["a $b\n\tEOF\n"] and after.program == "ls"


def test_its_folder_is_known_by_any_name(place, monkeypatch):
    """In capitals (macOS and Windows ignore them), and as the same folder on disk under another path."""
    own = str(config.HOME)
    assert not ownfolder._under(own + "-wt-9/a", own)
    monkeypatch.setattr(ownfolder.os.path, "samefile", lambda a, b: (a, b) == ("/other", os.path.realpath(own)))
    assert ownfolder.inside("/other/token") and not ownfolder.inside("/others/token")
    assert ownfolder._under(own.upper() + "/A", own)


@pytest.mark.parametrize("tool", ["Write", "Edit"])
def test_a_file_tool_is_judged_by_its_path(tool, place):
    home, project, scratch = place

    def deny(path):
        return hook._self_deny(tool, {"file_path": str(path), "content": "~/.cloakroom", "new_string": "~/.cloakroom"}, str(project))
    assert not deny(project / "docs" / "guide.md") and not deny(home / ".cloakroom-wt-9" / "src" / "a.py")
    for path in (home / ".cloakroom" / "pause.json", scratch / "way" / "pause.json", "~/.cloakroom/pause.json", home / ".cloakroom"):
        assert deny(path)


def test_the_text_says_what_is_true(place):
    """No command to type that can't work: this refusal has no cr: allow."""
    for command in ("rm -rf ~/.cloakroom", "python3 -c \"print('~/.cloakroom')\""):
        why = refused(command, place[1])
        assert "cr: allow" not in why and "Edit or Write tool" in why and "your own terminal" in why and "dashboard" in why


# --- opening its files with a file tool (1.7.0) ---------------------------------------------------------------------------

def opened(tool, args, cwd, **more):
    out = hook.handle("pre", {"session_id": "t", "cwd": str(cwd), "tool_name": tool, "tool_input": args, **more}) or {}
    h = out.get("hookSpecificOutput") or {}
    return "" if h.get("permissionDecision") == "deny" and "own files" in h["permissionDecisionReason"] else "open"


@pytest.mark.parametrize("name", ["token", "vault.key", "sessions/t.json", "held.json", "", "TOKEN"])
@pytest.mark.parametrize("tool,field", [("Read", "file_path"), ("Grep", "path"), ("NotebookRead", "notebook_path"), ("view_image", "path"),
                                        ("mcp__filesystem__read_text_file", "path"), ("mcp__x__open", "uri"), ("SendUserFile", "files")])
def test_its_files_can_not_be_opened_with_a_file_tool(tool, field, name, place):
    home, project, scratch = place
    for path in (home / ".cloakroom" / name, scratch / "way" / name, f"~/.cloakroom/{name}", f"../../.cloakroom/{name}"):
        value = f"file://{path}" if field == "uri" and str(path).startswith("/") else str(path)
        assert not opened(tool, {field: [value] if field == "files" else value}, project), value


def test_a_search_that_picks_them_by_pattern_is_refused_too(place):
    home, project, _ = place
    assert not opened("Grep", {"pattern": ".", "path": str(home), "glob": ".cloakroom/*"}, project)


@pytest.mark.parametrize("name", ["hook.log", "config.json", "pause.json"])
def test_its_logs_and_settings_can(name, place):
    assert opened("Read", {"file_path": f"~/.cloakroom/{name}"}, place[1])


def test_other_files_and_other_words_go_through(place):
    home, project, _ = place
    assert opened("Read", {"file_path": str(home / ".cloakroom-wt-9" / "src" / "a.py")}, project)
    assert opened("Read", {"file_path": "docs/guide.md"}, project) and opened("Glob", {"pattern": "*", "path": "~/.cloakroom"}, project)
    assert opened("Agent", {"prompt": "~/.cloakroom/token", "description": "x"}, project)
    assert opened("Grep", {"pattern": "~/.cloakroom", "path": "docs"}, project)


def test_cursor_reads_its_masked_copies_and_nothing_else_there(place):
    home, project, _ = place
    copies = home / ".cloakroom" / "cursor" / "t"
    copies.mkdir(parents=True)
    (copies / "a.txt").write_text("x")
    for event in ("preToolUse", "beforeReadFile"):
        more = {"_cloakroom_agent": "cursor", "_cursor_event": event, "content": "x"}
        assert opened("Read", {"file_path": str(copies / "a.txt")}, project, **more)
        assert not opened("Read", {"file_path": "~/.cloakroom/token"}, project, **more)
    assert not opened("", {}, project, _cloakroom_agent="cursor", _cursor_event="beforeReadFile", content="x",
                      file_path=str(home / ".cloakroom" / "token"))


def test_a_search_from_a_folder_above_does_not_show_the_token(place):
    token = config.token() if (config.HOME / "token").unlink() is None else ""
    out = hook.handle("post", {"session_id": "t", "cwd": str(place[1]), "tool_name": "Grep", "tool_input": {"pattern": ".", "path": ".."},
                               "tool_response": {"content": f".cloakroom/token:1:{token}\ndocs/a.md:1:hello"}})
    shown = out["hookSpecificOutput"]["updatedToolOutput"]["content"]
    assert token not in shown and ("docs/a.md:1:hello" in shown)
    out = hook.handle("post", {"session_id": "t", "cwd": ".", "tool_name": "Grep", "tool_input": {}, "tool_response": {"content": token}})
    assert token not in str(out) and hook.OWN_TOKEN in str(out)
