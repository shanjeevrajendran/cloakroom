import base64
import importlib

import pytest


@pytest.fixture(autouse=True)
def isolated_home(tmp_path, monkeypatch):
    """Every test gets its own CLOAKROOM_HOME, rules mode, and an environment vault key (never the OS store)."""
    monkeypatch.setenv("CLOAKROOM_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("CLOAKROOM_MODE", "rules")
    monkeypatch.setenv("CLOAKROOM_PORT", "1")  # never the service of a real install: a test can stop what runs there
    monkeypatch.setenv("CLOAKROOM_VAULT_KEY", base64.b64encode(b"k" * 32).decode())
    # the tests stand in for your own terminal: no agent marker, a terminal (test_injection_replay checks the refusal)
    from cloakroom import cli
    for marker in cli.AGENT_MARKERS:
        monkeypatch.delenv(marker, raising=False)
    monkeypatch.setattr(cli, "_has_tty", lambda: True)
    from cloakroom import config, crypto
    importlib.reload(config)
    crypto._KEY = None
    from cloakroom import hookcall  # one hook call is one process; here the tests share it
    hookcall._CALLER.update(session="", asks=False)
    del hookcall._ASKS[:], hookcall._PASSED[:]
    # never the real macOS Keychain: tests that need /usr/bin/security put a fake in place of these two
    monkeypatch.setattr(crypto, "_mac_tool", lambda: False)
    monkeypatch.setattr(crypto, "_security", _no_keychain)
    yield


def strict_prompts():
    """Turn strict_prompts on for this test: typed messages stop on everything private, as they did in 1.6.2."""
    import json
    from cloakroom import config
    (config.private_dir() / "config.json").write_text(json.dumps({"strict_prompts": True}))


@pytest.fixture(params=[False, True], ids=["default", "strict"])
def strict(request, isolated_home):
    """The test runs twice, as Cloakroom is installed and with strict_prompts on; which one it is."""
    if request.param:
        strict_prompts()
    return request.param


def _no_keychain(*a, **k):
    raise AssertionError("a test reached /usr/bin/security; fake crypto._security instead")


def tag(text, session="default"):
    """A test's PII_KIND_n as the session issued it (PII_KIND_n_<tag>): only issued placeholders are restored."""
    import re
    from cloakroom import config
    from cloakroom.vault import Vault
    names = {p.rsplit("_", 1)[0]: p for p in Vault(config.vault_path(session)).by_placeholder}
    return re.sub(r"\bPII_[A-Z]+_\d+\b", lambda m: names.get(m.group(), m.group()), text)


def untag(text):
    """Output with the tags taken off, to compare with PII_KIND_n."""
    import re
    return re.sub(r"\b(PII_[A-Z]+_\d+)_[a-z2-7]{6}\b", r"\1", text)


def hidden(output):
    """Nothing private is left readable where it stood: the piece is masked, or the output is withheld when it can't be placed.
    That no piece of the value stays is tested in test_masked_in_place.py."""
    import re
    return "withheld" in output or re.search(r"\bPII_[A-Z]+_\d+_[a-z2-7]{6}\b", output) is not None


@pytest.fixture
def every_find_stops(monkeypatch):
    """A guess of the local model goes out (test_guesses_pass.py), so a call that runs says nothing about what was found in
    it. Tests of what is found turn that off: here a guess stops a call like any other find."""
    from cloakroom import hook
    monkeypatch.setattr(hook, "_only_a_guess", lambda *_: False)
