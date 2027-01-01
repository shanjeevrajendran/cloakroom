<div align="center">

<a href="https://cloakroom.sh">
<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/shanjeevrajendran/cloakroom/main/assets/title-card-dark.svg">
  <source media="(prefers-color-scheme: light)" srcset="https://raw.githubusercontent.com/shanjeevrajendran/cloakroom/main/assets/title-card-light.svg">
  <img src="https://raw.githubusercontent.com/shanjeevrajendran/cloakroom/main/assets/title-card-light.svg" alt="Cloakroom: your secrets stay on your machine. A coat-check ticket shows a masked API key on the part that stays on your disk and the placeholder PII_SECRET_1 on the stub the model sees." width="880">
</picture>
</a>

<h3>
  <a href="https://cloakroom.sh">cloakroom.sh</a> ·
  <a href="https://cloakroom.sh/install">Install</a> ·
  <a href="https://cloakroom.sh/how-it-works">How it works</a> ·
  <a href="https://cloakroom.sh/security">Security</a> ·
  <a href="https://cloakroom.sh/commands">Commands</a> ·
  <a href="https://cloakroom.sh/releases">Releases</a>
</h3>

<p>
  <a href="https://pypi.org/project/cloakroom/"><img src="https://img.shields.io/pypi/v/cloakroom" alt="PyPI version"></a>
  <a href="https://pypi.org/project/cloakroom/"><img src="https://img.shields.io/pypi/pyversions/cloakroom" alt="Python versions"></a>
  <a href="https://github.com/shanjeevrajendran/cloakroom/actions/workflows/test.yml"><img src="https://github.com/shanjeevrajendran/cloakroom/actions/workflows/test.yml/badge.svg" alt="Tests"></a>
  <a href="https://github.com/shanjeevrajendran/cloakroom/blob/main/LICENSE"><img src="https://img.shields.io/badge/license-Apache--2.0-blue" alt="License: Apache-2.0"></a>
</p>

**Cloakroom masks API keys, passwords and personal data on your machine before your AI coding agent sees them, and
puts the real values back in the files and commands the agent writes. Works with Claude Code, Codex, Gemini CLI and
Cursor. Free and open source.**

The full guide, settings and FAQ live at **[cloakroom.sh](https://cloakroom.sh)**. This README is the short version.

</div>

<p align="center">
  <img src="https://raw.githubusercontent.com/shanjeevrajendran/cloakroom/main/assets/demo-clip.gif" alt="Claude Code reads .env through Cloakroom: the fake Stripe key on disk is swapped for a placeholder before Claude sees it" width="760">
  <br><sub>▶ <a href="https://www.youtube.com/shorts/U9lN4emgeE0">40-second demo</a></sub>
</p>

## Install

<a id="get-started"></a>

**Claude Code** (Mac, Windows, Linux). Inside Claude Code, one line at a time, then restart it:

```
/plugin marketplace add shanjeevrajendran/cloakroom
/plugin install cloakroom@cloakroom
```

The plugin installs the `cloakroom` program on first start. Until it is ready, the agent's file reads and commands
wait instead of passing unchecked.

Without the plugin: install the program as below, then run `cloakroom install claude` and restart Claude Code.
`cloakroom uninstall claude` takes it out again.

<a id="codex"></a><a id="gemini-cli"></a><a id="cursor"></a>

**Codex, Gemini CLI, Cursor** (Mac, Linux):

```bash
uv tool install "cloakroom[model,torch,ocr]"   # Python 3.10+
cloakroom install codex                         # or: gemini, cursor
```

Codex skips new hooks until you trust them once: start `codex`, type `/hooks`, trust each Cloakroom entry.

**Check it:** `cloakroom doctor` (every line should say ok).

**Updates:** Claude Code updates the plugin, and the plugin updates the program. Codex, Gemini CLI, Cursor, git
commits, or a `cloakroom` you installed yourself: run `cloakroom update` in a terminal.

Step-by-step guide, updates and uninstall: [cloakroom.sh/install](https://cloakroom.sh/install).

## How it works

Cloakroom runs as hooks: checks the agent calls before and after each tool call. On the way in, pattern rules plus a
small local detection model find secrets and personal data, and each value is swapped for a placeholder such as
`PII_SECRET_1` that stays the same for the session. The pairs live in an encrypted vault on your machine, its key in
the OS keystore (Keychain, Credential Manager, Secret Service). On a Mac there is no Keychain password prompt on
first run or after a Python update, and the agent can't read the key. On the way out, placeholders in writes and commands
get their real values back just before they run.

```
file or command output ──► Cloakroom (local) ──► model sees PII_PERSON_1, PII_SECRET_1
                                                         │
your disk gets the real value ◄── Cloakroom (local) ◄────┘ agent writes or runs with placeholders
```

Nothing leaves the machine except the one-time model download. If Cloakroom can't check something, it holds it
instead of letting it through. More: [cloakroom.sh/how-it-works](https://cloakroom.sh/how-it-works) ·
[docs-HOW-IT-WORKS.md](docs-HOW-IT-WORKS.md).

New in 1.4:

- **Personal data in old chats, for every agent:** `cloakroom exposure --personal` also finds personal data you typed in old Codex, Cursor and Gemini CLI chats, not only Claude Code ([details](#commands-youll-use)).
- **No Keychain password prompt on a Mac:** none on first run or after a Python update, and an agent can't read the vault key ([details](#how-it-works)).

## What works where

✓ masked · ⛔ stopped or held · ✗ not covered

| | Claude Code | Codex (CLI, app) | Gemini CLI | Cursor (editor, agent) |
|---|---|---|---|---|
| Keys, cards and social security numbers you type | ⛔ stopped once, safe copy offered | ⛔ stopped once, safe copy offered | ⛔ stopped once, safe copy offered | ⛔ editor · ✗ command-line agent |
| Names, emails, addresses and everyday-word passwords you type | ✗ go through | ✗ go through | ✗ go through | ✗ go through |
| File reads, command output, MCP results | ✓ | ✓ · ✗ long-running commands | ✓ | ✓ |
| Images and PDFs (local OCR) | ✓ | ✓ | ✓ · ⛔ PDFs held | ✓ |
| Real values put back in writes and commands | ✓ | ✓ | ✓ | ✓ shell · ⛔ placeholder writes refused |
| Keys kept out of git commits | ✓ | ✓ | ✓ | ✓ |
| Prompt injection: sending keys out, approving its own holds, switching Cloakroom off | ⛔ | ⛔ · ✗ Codex web search | ⛔ | ⛔ · ✗ Cursor web search |
| Systems | Mac, Linux, Windows | Mac, Linux | Mac, Linux | Mac, Linux |

Every gap, with the reason: [docs-LIMITS.md](docs-LIMITS.md).

## Results

On held-out test sets Cloakroom let through 0 of 1,005 personal details (the other tools tested let through 119 to
992) and 0 of 77 keys and passwords in real vendor formats. The trade-off is false alarms: it masks more harmless
text than secret-only scanners. Method and raw numbers: [bench/RESULTS.md](bench/RESULTS.md).

## Recent releases

- **1.7.2**: less harmless text is masked in what the agent reads. One word or file path misread as private is masked only
  where it was found, no longer everywhere it repeats. A folder after `PWD=` is not read as a password, and product names
  such as "VS Code" are not read as a person. The catch: a real password that is a common small word, or a plain path,
  stays readable where it stands again without its label.
- **1.7.1**: far fewer false alarms in what the agent sends: messages to other sessions, searches, checklists and browser
  clicks. What only the local model suspects no longer stops a call, except in a web address that is opened. The catch:
  a real name, address or unusual password that no rule recognises can go out. Keys, card numbers, passwords in a known
  form and your always-mask list still stop. An output is no longer withheld whole when one piece of it can be masked.
- **1.7.0**: far fewer stops while you type. Typed messages pause once for recognised high-risk secrets, cards and social security numbers. Send the
  message again and it goes. The catch: passwords in ordinary words, emails and addresses you type now go through
  (a name alone always did). `"strict_prompts": true` brings the old stops back. Files attached with `@` in Claude Code
  are checked too, and one line tells you when `CLAUDE.md` holds something private.
- **1.6.2**: a held call asks you in Claude Code's own approval prompt, and `cr: allow` works however old the hold is.
  A page stopped only for its web address can be opened with your OK. A stopped prompt says in plain words what was
  found and gives you a safe copy to send. Fewer false alarms from ordinary words, pieces of code and the Claude app's
  own notes. The catch, for a password that is one ordinary word or looks like code, is in the
  [changelog](CHANGELOG.md).
- **1.6.1**: fewer false alarms in everyday Claude Code work: a browser tab's number stays a number, short commit
  hashes and public git remote addresses stay readable, plain pages on a few well-known sites open, and an ordinary
  word the model once mistook for a name no longer gets later output withheld. What was caught before is still caught.

All releases: [cloakroom.sh/releases](https://cloakroom.sh/releases) · [CHANGELOG.md](CHANGELOG.md).

## What it isn't

- **Not a sandbox.** It stops accidental leaks and contains prompt injection; it doesn't prevent it. An agent runs
  as you, so the agent's own sandbox is the outer wall.
- **Not everything has a hook.** Cursor's Tab completion and the vendors' own server-side web search aren't seen.
- **Not a filter for what you type.** Typed messages pause once for recognised high-risk secrets, cards and social security numbers.
  Agents let a hook block a prompt but not reliably change it, so passwords in ordinary words, emails and addresses you
  type go through as they are.

<a id="ways-to-run"></a>

## Commands you'll use

| Command | What it does |
|---|---|
| `cloakroom doctor` | Health check, versions, per-check timing |
| `cloakroom dashboard` | Alerts in the browser: when it masks something harmless (a false alarm), mark it once in the dashboard and a rule stops it next time. |
| `cloakroom check FILE` · `explain FILE` · `mask FILE` | Preview what would be masked, and why |
| `cloakroom exposure` | It lists the keys and passwords your coding agents saw, so you know what to rotate. Hints only, never the key. `--personal` also finds personal data you typed in old chats with Claude Code, Codex, Cursor or Gemini CLI. |
| `cloakroom scan` | Commands a repo's agent and editor config would run |
| `cloakroom give NAME` | When the agent needs a key (a Stripe key, a database password), don't paste it into a prompt. This asks for it in a hidden prompt and gives you a placeholder to paste. |
| `cloakroom proxy` | Local masking proxy for tools that let you set their API address |
| `cloakroom allow` | Lets one held command run once. Works only in your own terminal, never the agent's shell. |
| `cloakroom update` | Update the program and set the hooks up again |

All commands: [cloakroom.sh/commands](https://cloakroom.sh/commands). Settings:
[cloakroom.sh/settings](https://cloakroom.sh/settings). Rules only, no model: `CLOAKROOM_MODE=rules`.

## Develop

```bash
git clone https://github.com/shanjeevrajendran/cloakroom && cd cloakroom
uv sync
uv run pytest -q tests      # rules mode, no model download
```

See [CONTRIBUTING.md](CONTRIBUTING.md). Found a way around it? Report it privately: [SECURITY.md](SECURITY.md).
Changes: [CHANGELOG.md](CHANGELOG.md).

## Credits

Detection model: [PII-Tracer](https://huggingface.co/perplexity-ai/PII-Tracer). The one-string hook command that runs
in both bash and PowerShell comes from [maisecrets](https://github.com/Mcpgate-de/maisecrets) (Apache-2.0).

Made by Shanjeev Rajendran · [GitHub](https://github.com/shanjeevrajendran) ·
[LinkedIn](https://www.linkedin.com/in/shanjeevrajendran) · Apache-2.0
