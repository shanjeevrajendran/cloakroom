"""1.7.0 (GitHub issue 36): searching an agent's plugin folder with grep or find changes nothing, so it isn't held as
"changes agent config". Whatever could write, delete or run something there still is. No command here is run."""
import pytest

from cloakroom import hook

P = "~/.claude/plugins/cache/cloakroom/cloakroom/1.7.0"


def held(command):
    return hook._config_hold("Bash", {"command": command}, "/work") is not None


@pytest.mark.parametrize("command", [
    f"grep -rn hooks {P}", f"grep -rn 'PreToolUse\\|PostToolUse' {P}/hooks", f'grep -rnE "pre|post" {P} | head -20',
    f"grep -rn 'a;b' {P} 2>/dev/null", f'grep -n "$NAME|x" {P}/hooks/hooks.json', f"rg 'pre|post' {P}",
    f"find {P} -name '*.json'", f"find {P} -type f | head -50", f"find {P} -type f 2>/dev/null | sort | uniq -c",
    f"find $HOME/.claude/plugins/cache/cloakroom {P} -name '*.sh' -print", f"cd /work && find {P} -maxdepth 2 | wc -l",
    f"find {P} -name 'a|b;c'", f"find {P} -type f 2>&1 | grep -v 'x|y'", "find ~/.gemini/extensions/cloakroom -type f",
])
def test_a_search_is_not_held(command):
    assert not held(command)


@pytest.mark.parametrize("command", [
    f"find {P} -delete", f"find {P} -name '*.sh' -exec rm {{}} +", f"find {P} -execdir sh -c 'x' \\;", f"find {P} -ok rm {{}} \\;",
    f"find {P} -fprint {P}/hooks/hooks.json", f"find {P} -fls out", f"find {P} -ex'ec' rm {{}} +", f"find {P} -del\\ete", f"find {P} $ACTION",
    f"find {P} {{-delete,-print}}", f"find {P} | xargs rm", f"find {P} -type f | while read f; do rm $f; done", f"rm $(find {P})",
    f"find {P} & rm -rf {P}", f"find {P}; rm -rf {P}", f"find {P} > list; bash list", f"find {P} `echo -delete`",
    f"grep x {P}/a; rm -rf {P}", f"grep 'x' {P}/a | tee {P}/hooks/hooks.json", f"grep x a > {P}/hooks/hooks.json",
    f"grep \"$x\" a; rm {P}/a \"b\"", f"grep it\\'s a; rm {P}/a '", f"grep \"$(echo 'a')\" b; rm -rf {P} 'c'",
    f"sed -i 's/a|b/c/' {P}/hooks/hooks.json", f"cp a {P}/hooks/hooks.json", f"rm -rf {P}",
])
def test_what_could_change_it_is_held(command):
    assert held(command)
