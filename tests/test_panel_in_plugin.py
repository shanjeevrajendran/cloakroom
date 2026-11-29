"""The panel (a Claude Code mod under plugin/hooks/mod) stays in the plugin and in the plugin repo's sync."""
import json
import os
import pathlib
import shutil
import subprocess
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import gen_hooks  # noqa: E402

MOD = "./mod/register.tsx"


def test_hooks_json_loads_the_panel():
    """The panel only loads while hooks.json names it, both as generated and as committed."""
    hooks = ROOT / "plugin" / "hooks"
    for where, text in (("gen_hooks.py", gen_hooks.hooks_json()),
                        ("plugin/hooks/hooks.json", (hooks / "hooks.json").read_text(encoding="utf-8"))):
        assert MOD in json.loads(text).get("modules", []), where
    assert (hooks / MOD).is_file()


@pytest.mark.skipif(os.name == "nt" or not shutil.which("bash"), reason="needs bash and a POSIX shell")
def test_plugin_repo_sync_keeps_the_panel(tmp_path):
    src, dest = tmp_path / "src", tmp_path / "dest"
    shutil.copytree(ROOT / "plugin", src / "plugin")  # a copy, so the planted cache never touches the real plugin/
    for name in ("scripts/sync_plugin_repo.sh", "LICENSE", "NOTICE"):
        (src / name).parent.mkdir(exist_ok=True)
        shutil.copy(ROOT / name, src / name)
    cache = src / "plugin" / "hooks" / "mod" / "__pycache__"  # what test runs can leave in plugin/
    cache.mkdir(exist_ok=True)
    (cache / "left.pyc").write_bytes(b"")
    run = subprocess.run(["bash", str(src / "scripts" / "sync_plugin_repo.sh"), str(dest)],
                         capture_output=True, text=True, timeout=60)
    assert run.returncode == 0, run.stderr
    for name in ("hooks/mod/register.tsx", "hooks/mod/panel.ts", "types/index.d.ts"):
        assert (dest / name).is_file(), name
    assert "## The panel" in (dest / "README.md").read_text(encoding="utf-8").splitlines()
    assert not list(dest.rglob("__pycache__"))
