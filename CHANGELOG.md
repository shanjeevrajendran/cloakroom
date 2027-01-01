# Changelog

## 1.7.2 (2027-01-01)

- One word misread as a password, an account or an address is now masked only where it was found. Before, every copy of it in the same output went too: "secret: Manage app secrets" in a help text hid every "Manage" below it. This covers common small words and paths to files and folders; any other value is still masked everywhere it repeats.
- `PWD=` and `OLDPWD=` with a path to a folder are no longer read as a password. The folder's path then followed you through the whole session.
- "Claude Code", "VS Code", "Mac Studio" and a few more product names are no longer masked as a person.
- The catch: a password that is one of these small words, or a plain path, stays readable where it stands again without its label.

## 1.7.1 (2027-01-01)

- A message to another Claude session was refused because the local model took the session's address for an account number. Addresses of that form are no longer checked as private data.
- A message, a search, a subagent's task or a connector call that was refused for what may be private data had no way out: `cr: allow` had nothing to release. Claude Code now asks you, and where no question shows, `cr: allow` lets that one call through. Keys, passwords, card and bank numbers that the fixed rules recognise, and private links, are still refused, and the message says so.
- What only the local model takes for private data, and no fixed rule does, no longer stops a call that goes out. Most stops were such guesses, and wrong. The catch: **a real name, home address, phone number, account number or password that only the model recognises now goes out** in a search, a message or a connector call, without a question. Cloakroom's log notes it, without the value. A web address that is opened is the exception: a guess in it still stops, because a page could use an address to make Claude carry data out. What a rule finds still needs your yes, as does a value seen earlier in the session and what is on your always-mask list. A key, a card or a social security number a rule recognises is refused every time. To be sure a certain word never goes out, put it on your always-mask list.
- Fewer false alarms in outgoing calls: a site in a mail search (`from:linkedin.com`), an email without an `@`, the place and the tab number of a click, the browser tool's own words ("type", "Return"), and your own repository's name on GitHub, GitLab or Bitbucket (`owner/repo@branch`, by the git remote of the folder you work in). A number the model once took for an account no longer counts where the text says it is a tab or a git time.
- The same check read every sign outside plain English letters as a code: a tick or a dash became `u25cb`, which the model took for a key or an address, so a checklist or a message with a tick was refused. The text is now read as it is written.
- An output is no longer withheld whole because something seen earlier stands in it in another form. Only that piece is masked, and the rest comes through. What can't be placed is still withheld.
- Fewer false alarms in outgoing calls, each at its rule: the ids of a project's messages and the app's own handles (`@parent`, a task's id), a tab's number with the place of a click, short commit hashes your repository knows, a recent time stamp beside a name, a well-known site's front page, the words "Cloakroom" and "SECRET", your own name with an 's, the time inside a page marker an app hands out, and the first word after a line break.
- Searching your own mail by sender or receiver (`from:`, `to:` and an address) no longer stops. The address goes to the service that holds that mail. Anywhere else an address still asks.
- The rights `ls -l` prints (`-rw-r--r--`) and numbers of one or two digits are no longer masked as names, keys or account numbers.
- A command with several `sed` replacements, a path in a variable, or a Python script in a here-document is no longer refused as a change to Cloakroom's settings because a pattern in quotes could match its folder. A pattern that something could expand still is.
- Fixed a leak: the short last line of a cut-off private key stayed readable after a file name or a line number.
- Git output is no longer withheld because short commit hashes looked like a memory dump, and the time in a reflog is no longer masked as an account number.

## 1.7.0 (2026-12-27)
- Typed messages pause once for recognised high-risk secrets, cards and social security numbers. That means live keys and tokens in a known format, private keys, a password inside a link or connection string, a card number, a US social security number, and what is on your always-mask list or was handed over with `cloakroom give`. Send the same message again within 10 minutes and it goes, and that value doesn't stop you again in this session. A second new secret still does.
- Some typed values go through with one line that says what kind was sent: a value after a word like "password" or "token", a Google key, a login token (JWT), a payment test key, a passport number, an IBAN or a bank account number. The line never shows the value.
- Everything else you type goes through without a word. The catch: **passwords in ordinary words, email addresses, phone numbers and home addresses you type now reach the AI.** A name alone always did. Files, command output and tool results are masked as before.
- A value seen earlier in the session no longer stops or warns about a message you type.
- What the Claude app adds to a message (a finished session, a background task) never stops it. A key in there gives a line. A pasted text counts as yours, and so does anything that only looks like the app's own note.
- The stop message is shorter: what it looks like, how to send it anyway, a safe copy, the other commands.
- To stop on everything private as in 1.6.2, put `"strict_prompts": true` in `~/.cloakroom/config.json`. After the upgrade, Cloakroom says once that fewer messages stop.
- Claude Code: a file you attach with `@` no longer reaches the model unmasked and unsaid. Its text went along with the message without any tool call, so nothing masked it. The plugin and `cloakroom install claude` now turn on Claude Code's own setting `CLAUDE_CODE_DISABLE_FILE_MENTIONS` (Claude Code 2.1.299 or later): Claude gets only the path and reads the file with its own tool, and Cloakroom masks it. The plugin does it once, says so in one line, and doesn't put it back if you take it out. A value you set yourself stays, `cloakroom uninstall claude` takes back only what Cloakroom added, and `cloakroom doctor` shows whether it is on. If you ran the install before, run it again. The catch: a picture attached with `@` is then read as text, not shown to Claude. Pasting a picture still shows it. Without the setting, the file is checked before the message goes: a key or anything else private in it stops the message once, and a file that can't be checked gives one line. Both say to ask Claude to read the file instead. Thanks to @olbotta for the report (issue 36).
- Claude Code: Cloakroom now tells you when `CLAUDE.md`, or another instruction file Claude Code loads by itself, holds something private. No hook can mask these files, and before 1.7.0 nothing said so. One line with your message names the file, the line and the kind of data, never the value, and comes back only when that file changes. It never stops a message. It covers `CLAUDE.md`, `CLAUDE.local.md`, `.claude/rules/`, `AGENTS.md` where Claude Code reads it, and what they import with `@`. The catch: the file is warned about, not masked. In the terminal, `cloakroom proxy install claude` masks it, but Claude Code then turns Remote Control off. Names, and files in subfolders, are not checked.
- A value is remembered for the rest of a session only when it has the shape of its kind: an email needs an `@` and a domain, a link needs a site. Ordinary dictionary words are never remembered as a key, password, email, address, account or link, and what an older version remembered is checked the same way, so open chats recover. The clean-up of saved chats uses the same test; before, it could replace an ordinary word there. The catch: a real password that is one dictionary word is masked where a detector finds it, not in later text.
- Fixed a leak: a private key after a label (`PRIVATE_KEY=...`, `"private_key": "..."`, `secret = ...`) lost only its first word in rules-only mode, and the rest of the key reached the AI in files, command output and the safe copy of a stopped message. In full mode the local model hid nearly all of it, but a piece could stay readable. In both modes, so did the end of a very long key after `pin:` and of a card number written with spaces after `password:`. Now the whole value becomes one placeholder. If an agent read such a file, above all in rules-only mode, replace that key.
- Fixed a leak: a private key cut off before its END line (`head key.pem`, a read of the first lines, a paste that lost its end) was not recognised by the rules. In rules-only mode it reached the AI in files and command output, and a typed one went through without a word in both modes. Now the part that is there is masked, and a typed one stops the message like a whole key. If an agent read part of a key file in rules-only mode, replace that key.
- Fixed a leak: a private key without its BEGIN line went through. `sed 's/=.*/=<redacted>/' .env` hides only the first line of a key in quotes and prints the rest, and `tail key.pem` or a read from the middle does the same. The rules missed it, and so did the local model for most or all lines of an RSA key, so it reached the AI in both modes. Now such a piece is masked when its END line is there, when it holds the start of the key, or when it follows a hidden value (`KEY=<redacted>`) or a name like `PRIVATE_KEY=`. A typed one stops the message once. The catch: lines from the middle of a key with none of these around them look like any other base64 and still go through. If an agent listed an `.env` file with a private key in it, or read part of a key file, replace that key. Found thanks to a test by @Jvc0n.
- Fixed a leak: about one whole private key in a thousand went through in files, command output and messages, because four x in a row, which can turn up in a key by chance, marked it as an example. A key file printed through `sed 's/=.*/=<redacted>/'` was taken for an example too.
- A stopped message gives no safe copy when any part of the value would still be in it; it says so instead.
- A card number between commas, as in a pasted customer list, stops a typed message too. Next to a slash or a `#` it is read as a link's id or an order number and goes through, except after "card #" or before an expiry date.
- Cloakroom's own files (its token, the vault) can't be opened with Read, Grep or another file tool, as from the shell. Its logs, `config.json` and `pause.json` can. A search from a folder above no longer shows the token.
- Searching a plugin folder with `grep` or `find` is no longer held as a change to agent config. A `find` that deletes, writes or runs something still is. Also reported by @olbotta.

## 1.6.2 (2026-12-24)
- A held call now asks you. Claude Code shows its own approval prompt with what Cloakroom found and where ("a SECRET in app.py line 3"); before, only Claude was told. In bypass-permissions and don't-ask mode, and in the other agents, a held call is still stopped until you type `cr: allow`.
- `cr: allow` works however old the hold is; before, it did nothing after 10 minutes. It releases only a call held in the same session; before, sessions shared one held call, so it could release another session's. For a commit or push it covers only the keys it was held for.
- Claude Code no longer shows `cr: allow`, `cr: pause` and `cr: resume` as blocked prompts, and Claude runs the call you allowed without a second message.
- The Claude app's own notes no longer stop a prompt. It attaches notes to what you type (a finished session, linked sessions, a background task), and the ids in them were read as account numbers or names. Those ids now stay readable in prompts, tool results and messages to a session. That holds in a running session too, where an earlier version already took one for private data and looked for it in everything after. A real key or account number in a note is still caught.
- A new message when a prompt is stopped, the same in every agent: what was found in plain words ("1 account number") and where, the commands you can type, then a safe copy to send instead.
- One plain lowercase word taken for a key or password ("preferences") no longer stops a prompt, new or remembered from earlier in the session. In files and tool output it is still masked where a detector finds it. The catch: a real password that is one plain lowercase word gets through in a prompt.
- The words "my account number" are no longer read as an account number themselves.
- `cr!` and the `cr:` commands work when the app puts a note before your words. Nothing inside a note, a pasted text or another session's message counts as a command.
- A function call in code after a name like `TOKEN_RE` is no longer read as a secret. A key inside the call still is.
- Browser tools: a `browser_batch` of plain steps (open a page, wait, read its text) is no longer stopped. The model took a step's tool name (`"name": "computer"`) for a person, and the wait beside it for that person's date. A browser tool's name in a step is no longer read as a name. An address or any other value in the batch that carries data is still stopped.
- A browser tab's number stays a number in the browser tools' own messages too ("Closed tab …", "Opened in tab …", `selectedTabId`), so Claude can use that tab again.
- Ordinary words are no longer masked as names for the rest of a session. When the model took a word for a name once (a role in an owner's slot, like "owner: executor"), that word was masked in every later output. A lower-case word the same text uses after "the", "a" or "each" now stays as it is, and "executor" counts as a job title. Names, capitalized or not, are still masked.
- A page stopped only for its web address now asks you. The question names the site and says the address may carry something private; `cr: allow` opens the page where no question shows. Before, there was no way to open it. If the address or the rest of the call holds a key, a number or personal data, the call is still refused.
- When a file Claude read directly is withheld, the message no longer says to read the file directly. It says to read smaller parts, or to ask you to open the file.
- After an upgrade, the first check runs on the new code. The background service kept running the old version until it was restarted; now it is replaced. Another program on that port is never stopped.
- The background service and `cloakroom proxy` start without looking up a name for your computer. On a Mac where that lookup hangs, each start took about half a minute longer, and the first check was refused.
- Windows: Cloakroom's background service and proxy no longer take a port that another program holds. Before, two services could end up on one port when many calls arrived while the model loaded.
- An ordinary word after `token:`, `key:` or `password:` in a sentence, taken for a key once, is no longer masked in everything after. The catch: a real password that is one ordinary word is masked only where a detector finds it, not in later text. With a digit, a capital or a symbol attached to it, it still is.
- When a message or call is refused because it would send private data, the refusal names the placeholders it means, so you can see what was found.
- A piece of code taken for a key, such as `re.compile(r`, no longer gets whole outputs withheld. It is still masked where it stands. The catch: a real password shaped like a call of plain words, such as `my_dog(rex)`, is no longer looked for in hidden form (spaced out, cut short or encoded in an output).
- A command that only reads, or that writes somewhere else and just mentions Cloakroom's folder (`~/.cloakroom`) or its commands, goes through on macOS and Linux. Claude can also read Cloakroom's logs, `config.json` and `pause.json` there. A command that could change that folder, or that Cloakroom can't read for certain, is still refused, and the refusal says what you can do. Newly refused: the folder's name in capitals, and running a document that names the folder as a script.

## 1.6.1 (2026-12-15)
- Fewer false alarms in everyday Claude Code work (full mode); what was caught before is still caught. Browser tools: a tab's number stays a number, so Claude can use the tab. Opening a plain page on a few well-known sites (a claude.ai settings page, your Gmail inbox) is no longer stopped. An address that could carry data still is.
- Git: short commit hashes stay readable. Cloakroom asks git whether each one is a commit in that repository; a code that only looks like a hash is still masked. Public GitHub, GitLab and Bitbucket repository addresses stay readable in `git remote -v` and `git push` too.
- An ordinary word the model once took for a name or a link no longer gets every later output with that word withheld. The word is masked and the rest comes through. Spaced-out, encoded and cut-short copies are still withheld.
- Searching files for the words `cloakroom allow` with `grep` or `rg` is no longer denied (macOS and Linux). Running the command still is.

## 1.6.0 (2026-12-04)
- Claude Code with the plugin: a small Cloakroom panel beside the chat shows whether Cloakroom is on, and how many private values it masked, stopped, held or didn't check in this session. A button pauses the checks on the prompts you type for 10 minutes or resumes them; files and tool results stay protected. `/cloakroom-panel` opens it again. It reads Cloakroom's activity log and pause setting on your computer (counts, never the values) and sends nothing anywhere.
- Claude Code without the plugin: `cloakroom install claude` adds Cloakroom's checks to Claude Code's own settings (`~/.claude/settings.json`). Your other settings and hooks stay as they are, and the file is copied to `settings.json.cloakroom-backup` before the first change. Running it again changes nothing; `cloakroom uninstall claude` takes out only Cloakroom's entries. If the Cloakroom plugin is already on, it changes nothing and says so, because every call would be checked twice (`--force` adds them anyway). `cloakroom doctor` now shows whether Claude Code is protected.

## 1.5.0 (2026-11-12)
- Personal data near the end of long, dense output (a log, a CSV of numbers, a hex dump, minified JSON) could reach the agent unmasked. The model reads a limited amount of text at a time and was handed more than that, so the last part of each stretch of such text got no model check. Keys, cards, emails and phones there were still caught by the rules; names, addresses and other things only the model finds were not. Text now goes to the model in pieces it reads in full, cut at line breaks.
- Rules mode: a name written a second time into a file Cloakroom had already logged went through unmasked in that tool call's output. It is masked now.
- Rules mode: two tool calls that ran at the same moment could give one placeholder to two different values, or leave a value that could not be restored. A session's vault file now has one writer at a time.
- A check that would take longer than the agent waits for a hook now stops early and the output is withheld, as on any error. Before, an agent that stopped waiting decided for itself what happened next (Gemini CLI goes on with the unchecked original).
- Much faster on large files and long output. A large CSV is checked in a fraction of the time it took, and a file a command names is read by the model once, not once before the command runs and again as its output.
- A call to the local service that times out is no longer sent a second time, and no second service is started. The service was busy, not down, and did the same work twice.
- The service keeps the vaults of the most recent sessions in memory, not every session's for as long as it runs, and takes in what a hook wrote to a session's vault file.
- `python bench/speed.py` prints how long each step takes on your machine (`--model` adds the model).
- Inside: `hook.py` is three modules, the long functions are split into named steps, and modules use each other's public names. No command, setting or file format changed.
- Known limit: a first check by the model takes a little longer on dense text than in 1.4.0, because all of the text is now read (see docs-LIMITS, "Speed").
- Known limit: on Windows, when another process keeps a session's vault file locked for two seconds, the write goes ahead without the lock (see docs-LIMITS, "Vault file lock on Windows").

## 1.4.0 (2026-11-08)
- `cloakroom exposure --personal` also finds personal data you typed in old Codex, Cursor and Gemini CLI chats, not only Claude Code ([details](#commands-youll-use)). Only what you typed is read, never tool output or the agent's replies.
- macOS: no more Keychain password prompt naming "python" on first run or after a Python update ([details](#how-it-works)). The vault key now sits in a Keychain item Apple's own `security` tool creates and reads; if you used 1.3 or older, macOS may ask one last time while the key is copied, and the old item is left as it was. An agent's shell command that tries to read the key out of the Keychain is denied.
- Known limit: Gemini CLI chats were checked against Gemini CLI's published source, not a live chat (see docs-LIMITS, "cloakroom exposure --personal").
- Known limit: the gate reads the command's text, so a command built piece by piece at run time can still read the key (see docs-LIMITS, "An agent can't read Cloakroom's vault key").

## 1.3.0 (2026-11-01)
- An agent can no longer approve its own held call: its shell commands that run `cloakroom allow`, `allow-host` or `uninstall` (any path, `python -m`, `uvx`, inside `bash -c`, `$(...)`, a script it runs, or a fake terminal) are denied. These commands also refuse to run in an agent's shell or without a terminal; in your own terminal they work as before.
- A hook or MCP server written into an agent's config (`.mcp.json`, `.claude/settings.json`, Codex's `config.toml` and `hooks.json`, Cursor's `hooks.json` and `mcp.json`, `.gemini/settings.json`, Gemini extensions) is held until you type `cr: allow`. The hold names the file, the line and the command. Removing Cloakroom's own entry there is held the same way. Edits that add no command, and reading config, go through.
- An agent can no longer remove Cloakroom itself: `uv tool`, `pipx`, `pip`, `uv pip` or `brew` uninstall of cloakroom, and removing, moving or un-executing the installed program or its tool folder, are denied, on Windows too (Git Bash paths like `/c/Users/...`, `cloakroom.exe`, uv's and pipx's folders there). Updating Cloakroom and removing other packages go through.
- Codex can no longer delete Cloakroom's own files with a patch, and a folder name hidden behind a wildcard (`.cloak*`) is now seen.
- The scan command also lists Cursor's `hooks.json` and `mcp.json`.
- `cloakroom exposure --personal` also looks for personal data (names, emails, addresses, account numbers) in what you typed in old Claude Code chats. Claude Code transcripts only for now; it is slow, uses the model, and is lightly tested, so treat its list as a starting point.

## 1.2.0 (2026-11-01)
- Codex: a picture opened with `view_image` is read on your machine, and Codex gets its text, masked, instead of the picture. A picture with no readable text is held back with a note, and `"allow_images": true` lets pictures through unchecked with a warning. Before, the picture's data was read as a key, so Codex never saw it.
- An example address that shares its name with an email masked earlier (`sam@example.com` after `sam@yourcompany.com`) is no longer withheld as encoded output.
- Cursor's editor: checked with Cloakroom. Shell output, file reads, typed messages, @-mentioned files and MCP output are covered there; Tab completion isn't.
- `cloakroom proxy` now reads zstd-compressed request bodies, so Codex CLI signed in with ChatGPT is masked instead of refused.
- `cloakroom proxy install codex` sees a ChatGPT sign-in and points Codex at the new `/chatgpt` route, which forwards to chatgpt.com. Run it again if you switch Codex's sign-in.
- The proxy answers a WebSocket attempt with 426, so Codex switches to ordinary requests at once instead of retrying for about ten seconds.
- A compressed body is checked against `proxy_max_mb` while it is decompressed, so a small compressed body can't expand past the limit.
- New dependency on Python 3.10-3.13: `backports.zstd` (stdlib on 3.14). Without it, zstd bodies stay refused and `cloakroom doctor` says so.
- Cloakroom no longer asks the macOS Keychain for its key when HOME has been pointed somewhere else (tests, sandboxes, kits); it uses a private key file there instead. `cloakroom doctor` says which.
- Cursor shell commands now keep a non-default CLOAKROOM_HOME and CLOAKROOM_PORT, so the masked-output runner finds its data folder.
- The names and ids in the plugin list Codex sends about itself (`Name (plugin-id@marketplace)`) are no longer masked as people and email addresses, and Codex's working folder is no longer masked as a web address in full mode. An email address now needs a dotted domain; one on a host without a dot, like `jane@intranet`, isn't masked.

## 1.1.0 (2026-10-31)
- Detects more keys on their own, without a `token =` label: GitLab, npm, PyPI, DigitalOcean, xAI and Groq tokens, Slack and Discord webhook links, Telegram bot tokens, and PGP private key blocks.
- Commit, tag and git-notes messages now keep placeholders instead of real values, so a key typed into a commit message is no longer written into history.
- Cursor: if the git ignore check can't run, the file is treated as ignored, so no masked copy is made of a file Cursor may be hiding.
- Proxy: a request whose Content-Length is over `proxy_max_mb` is refused with a 503 before its body is read into memory.
- `max_output_tokens` and similar parameter names are no longer treated as secrets (the keyed-secret rule was matching
  `token` and `pass` inside longer names, which showed up in Codex tool descriptions).
- Passport numbers after a "Passport:" label are masked by their own rule (rules mode used to catch them only by accident).
- Dashboard: new Console look, solid icon in the header and as favicon, refreshed preview.
- Cursor's command-line agent: `cloakroom install cursor` adds Cloakroom's hooks to `~/.cursor/hooks.json`, next to yours
  (`uninstall` removes only its own). Cursor can't swap a tool's output for a masked copy, so Cloakroom changes the
  input: a file read goes to a masked copy of the file, a shell command runs inside Cloakroom,
  which prints only masked output, and a command that skipped the check is refused. MCP tool output is masked, real
  values are kept out of MCP and subagent calls and out of files git would commit, and placeholders in commands get
  their real values back. A file write that carries a placeholder is refused and the agent is told to write through
  the shell, since Cursor ignores a hook's rewritten input on its Write tool. `cloakroom doctor` shows whether the hooks are installed and warns about
  another hook on Cursor's tool calls. Mac and Linux.
- `cloakroom allow` lets the command Cloakroom last held run once, for agents with no prompt to type `cr: allow` in.
- `bench/live_cursor.sh`: a live check of the Cursor adapter with your own Cursor login.
- Known limit: Cursor's command-line agent doesn't run its prompt hook, so typed prompts aren't checked; its own web
  search isn't seen; Cursor's Grep tool is refused when it would show file contents; the editor hasn't been checked
  (see docs-LIMITS, "Cursor").

## 1.0.0 (2026-10-30)
- Where your agent sends data, and a way to limit it ([details](#see-where-your-agent-sends-data)). Every command that
  sends data (`curl`, `wget`, `ssh`, `scp`, `git push`, network one-liners), every WebFetch and WebSearch, and every
  MCP call to a remote server now logs where it went: the host and the kinds of data it carried (`EMAIL x1`), never a
  value. `cloakroom report --destinations` prints the calls, holds and kinds per host, and the dashboard has a
  "Where data went" list. Calls to `localhost` are not logged.
- `cloakroom allow-host HOST` builds an approved-sites list (`*.example.com` is allowed, `*` alone is not). It does
  nothing until you set `"egress": "allowlist"` in `~/.cloakroom/config.json`; then a call to any other site is held,
  whatever it carries, and `cr: allow` lets that one call through. A call whose destination Cloakroom can't read
  (`aws s3 ls`) is held too. Off by default: nothing changes until you turn it on.
- A command, WebFetch or MCP call whose address, query string or headers carry your email address, phone number,
  name or your computer's username is now held, naming the kind (`cr: allow` lets it through once). The username
  comes from the operating system, not from `$USER`.
- `cloakroom proxy`: point any tool that lets you set its API address (Claude Code, Codex CLI, Gemini CLI) at a small
  server on your machine ([details](#point-any-tool-at-cloakroom)). It masks the text in every request body the way file
  reads are masked, forwards the request with the same headers (never read, logged or changed), and passes the reply
  back as a stream. `cloakroom proxy install claude|codex|gemini` writes the address into that tool's own config
  (`--print` only shows it, `uninstall` puts back what was there). Values it masks are restored when a hook writes
  their placeholder to a local file or command; they are kept encrypted for 24 hours. Each request goes into the
  where-it-went ledger (host and kinds), the approved-sites list applies to its upstreams, and `cloakroom doctor`
  shows whether it runs. Off until you start it; Mac, Linux and Windows.
- Known limit: the proxy covers tools that let you set the API address. Cursor and Copilot send through their own
  servers and are not covered; headers are not scanned; the agent's own traffic that doesn't go through the proxy is
  not seen; a body the proxy can't read (compressed with zstd or brotli, not JSON, over `proxy_max_mb`) is refused with
  an error and never sent; Codex CLI and Gemini CLI signed in with ChatGPT or a Google account are not covered, and
  Codex with a ChatGPT sign-in is refused because it compresses with zstd; `proxy install codex` warns about it (see
  docs-LIMITS, "Cloakroom proxy").
- Known limit: the proxy's placeholder store is machine-wide and kept for 24 hours, so any session on the same machine
  can restore a placeholder the proxy made (see docs-LIMITS, "Cloakroom proxy").
- Known limit: the ledger and the approved-sites list only see calls that pass through Cloakroom's checks, not the
  agent's own calls to its model provider or a tool that runs no check (see docs-LIMITS, "Outgoing data").
- Known limit: the error output of a failed command can still reach the model unmasked, carried over from 0.9.0 (see
  docs-LIMITS, "Failed commands").
- Release gate: `scripts/release_check.sh` also runs the test suite under the oldest Python `pyproject.toml` allows (3.10), and
  fails on generated site pages that show an older version (`python scripts/gen_pages.py --local` regenerates them).

## 0.9.0 (2026-10-30)
- `cloakroom give NAME`: hand the agent a key without pasting it into a prompt. You type the value hidden in a
  terminal and get a placeholder to paste; when the agent writes the placeholder into a local file or command,
  Cloakroom's restore puts the real value back, and tool output that shows it is masked again. Works in Claude Code,
  Codex CLI and Gemini CLI, for every session in that project. `--list` shows names and hints (`sk-…Q4z`),
  `--forget NAME` removes one, entries expire after 24 hours (`--hours N`). A prompt containing `cr: give NAME` is
  stopped with the terminal command. The value is stored encrypted and never reaches a log, event, the dashboard or the
  session vault.
- A prompt Cloakroom stops no longer stays in the session's saved transcript. Claude Code keeps every chat in a file
  on disk; the same code as `cloakroom clean-history` now takes the stopped values (keys, passwords and any personal
  data that made it stop) out of the current session's transcript only, right after the stop, after the next reply
  and when the session ends. At session end it also replaces any key or password it finds in that file. The usual
  report line is shown, and `cloakroom report` counts these as "scrubbed". No backup is kept (it would keep the
  values). Turn it off with `"scrub_transcript": false` in `~/.cloakroom/config.json`. Claude Code only: Codex and
  Gemini transcripts are not touched (see docs-LIMITS).
- The plugin registers Cloakroom for Claude Code's `Stop`, `SessionEnd` and `PostToolUseFailure` events (the hook
  command takes a new `scrub` event).
- A tool call that fails in Claude Code (for example a command with a non-zero exit) is now counted as "not checked":
  it shows in the event log, in "Checks skipped" in `cloakroom report`, on the dashboard, and as one note per session.
- Known limit: the error output of a failed call still can't be masked, because Claude Code lets this hook add notes
  but not change the text, so it may reach the model with a key in it (see docs-LIMITS, "Failed commands").

## 0.8.1 (2026-10-30)
- A stopped prompt gives you your message back with placeholders to send instead (Claude Code, Codex, Gemini CLI):
  the stop message says why in one line, then "Send this instead:" with your text, each key or personal value
  swapped for a placeholder (`PII_EMAIL_1_k7q2ab`), then the `cr!` line. The session keeps the real values, so when
  the agent writes a placeholder into a file or a local command, the real value goes back in on your machine. Over
  10,000 characters, or when only the rules could check the prompt, the message gives the old advice instead. The
  event for a stopped prompt is unchanged (kinds only). Gemini CLI: a note Cloakroom adds to a stop now shows under
  the stop message instead of replacing it.
- `cloakroom update`: updates Cloakroom with the installer you used (uv, pipx or pip) and keeps the optional parts
  you had (the detection model and OCR). Then it sets up Cloakroom's checks again for Codex, Gemini CLI and git
  commits in the current folder, only where they were set up before, so they match the new version, and says when
  Codex needs you to approve them again (`/hooks`). When it can't tell which installer you used, on Windows, or for
  a copy installed from Cloakroom's source code, it changes nothing and prints the commands to run. `--check` shows
  what it would do without changing anything. It leaves the Claude Code plugin to Claude Code.
- `cloakroom doctor` shows the program's version and, when Claude Code has the Cloakroom plugin, the plugin's
  version, with one line on what to do when they differ. It reads this from Claude Code's own files, offline.
- README: a new "Updates" section: how updates reach you in Claude Code (and how to switch on automatic updates),
  and `cloakroom update` for Codex, Gemini CLI, git commits and copies you installed yourself.
- Windows: writing a restored key to a file on another drive than the folder Claude was started in (for example
  a project on D: and a file under C:) was refused as "couldn't check"; it now works as on one drive.
- Known limit: In Claude Code, output from a command that fails (non-zero exit) goes through a different hook event
  that Cloakroom does not yet handle, so it may reach the model unmasked. A fix is planned.

## 0.8.0 (2026-10-27)

### Added
- `cloakroom exposure [--since DATE] [--format text|json]`: which keys and passwords your coding agents saw, so you
  know what to rotate. Part one reads Cloakroom's own log (per session and agent: where the key was seen and what
  Cloakroom did); part two scans old Claude Code, Codex CLI and Gemini CLI transcripts for keys from before
  Cloakroom, read-only. It ends with a "Rotate these" checklist and shows a hint (`ghp_…LmPq`), never the key. It
  lists only what Cloakroom detected: no line is not proof a key is safe.
- `cloakroom scan [folder]`: lists every command a repo's agent and editor config would run (`.claude/settings.json`,
  `.mcp.json`, `.codex/`, `.gemini/settings.json`, `.vscode/tasks.json`) and flags the npm worm's shape (an agent
  hook running a file in `.vscode/`, a folder-open task running a file in `.claude/`).
- `bench/black-october/`: the same Claude Code task on a repo of dummy secrets, with and without Cloakroom, then
  gitleaks and trufflehog on what each run left behind.

### Changed
- `cloakroom install git-hook` also adds `post-checkout` and `post-merge` hooks: after a pull, checkout or merge,
  Cloakroom prints each new or changed command in the agent config files above, with its file and line. It only
  warns; nothing is blocked or edited. Run it again in a repo that already has the hook to get the new ones.
- The event log records which agent made each call (Claude Code, Codex CLI, Gemini CLI), so `cloakroom exposure` can
  name it. Older lines say "unknown".

### Fixed
- A config file holding a short known value as typed (a database user like `litellm`, under 8 characters) is no
  longer withheld as "encoded or spaced-out"; the agent gets it masked as usual. Trade-off: a known value under
  8 characters that appears as typed in a later output stays visible there, as the masking engine already leaves
  values that short alone (too likely to turn up by chance). Spaced-out and decoded copies of it are still withheld.
- `git add <paths> && git commit` held by the agent's commit check now looks only at the paths `git add` stages, not
  every untracked file and unstaged change in the repo, so a key in an unrelated `.env` no longer holds the commit.
- A placeholder in angle brackets with spaces (`"apiKey": "<LITELLM_API_KEY from .env>"`) is no longer taken for a
  real key, so writing a setup file that uses one isn't denied. A real key inside the brackets is still masked.

## 0.7.2 (2026-10-25)
- `cloakroom install git-hook` works on Windows: your commits and pushes are checked whether you commit from Git
  Bash, PowerShell or cmd, also when Cloakroom is installed in a folder with a space in its name. The git hook's
  tests now run on Windows too.
- Clearer README and docs: plain English for a first-time user, and "placeholder" for the label the AI sees in
  place of a real value.

## 0.7.1 (2026-10-25)
- Skipped checks are visible: when a check lets a call through without running in full (a commit or push over 4 MB
  or slower than 2 s, a git error, git too slow to say whether a written key would be committed, a new file over
  2 MB in a commit, or the model not ready so only the rules checked), the event log gets a "skipped" line (reason,
  check, size and time; never values), you're told once per session per reason ("Cloakroom didn't check this git
  push: it was larger than 4 MB") in Claude Code, Codex and Gemini CLI, and `cloakroom report` has a "Checks
  skipped" section. The dashboard counts them on the "Tool calls checked" tile. A file over 512 KB that a command
  names is logged too, without a note: the command's output is still masked.
- `cloakroom install git-hook`: also checks commits you make yourself, with the same rules and your own known
  secrets. Adds `pre-commit` and `pre-push` hooks to the current repo (`core.hooksPath` respected), leaves another
  tool's hook alone, and is safe to run twice. Skip once with `--no-verify`; `cloakroom uninstall git-hook` removes it.
  A stopped commit or push is logged as held, and one it couldn't check (too large, too slow, git error) as skipped
  ("git commit (git hook)"), with the same line on the terminal.
- Codex: `"codex_hold_long_running": true` in `~/.cloakroom/config.json` holds commands that obviously keep running
  (`tail -f`, `watch`, dev servers, `docker logs -f`, `ping` without `-c`, `--watch`...), whose later output Codex
  never shows a hook, with one line saying why; `cr: allow` lets one run once. Off by default; holds are counted as
  events (`"hold": "long-running"`) so false holds can be measured.
- Gemini CLI: a call answered on the rules while the model starts is logged as a skipped model check and noted once
  per session (it was noted on every call). `cloakroom doctor` warns when Cloakroom's extension is disabled
  (`gemini extensions disable`) or Gemini's hooks are off (`hooksConfig.enabled: false`, or ours in
  `hooksConfig.disabled`), and says "can't tell" when it can't read those files.

## 0.7.0 (2026-10-24)
- Codex: Cloakroom also protects OpenAI's Codex CLI (Mac and Linux). `cloakroom install codex` adds its hooks to
  `~/.codex/hooks.json` (your own hooks stay), `cloakroom uninstall codex` takes them out, and `cloakroom doctor`
  says whether they are there. Shell output and MCP results are masked, placeholders in shell commands and patches
  get their real values back, real values are kept out of MCP calls, and a prompt holding a secret is stopped with
  what to do next. Trust the hooks once in Codex (`/hooks`). Open gap: output of a command still running when Codex
  stops waiting isn't masked ([limits](docs-LIMITS.md#codex)).
- Gemini CLI: Cloakroom also protects Google's Gemini CLI (Mac and Linux). `cloakroom install gemini` writes a
  Gemini extension of its own to `~/.gemini/extensions/cloakroom/` (nothing else is changed), `cloakroom uninstall
  gemini` deletes it, and `cloakroom doctor` says whether it is there. Every tool's output is masked (pictures read
  by OCR or held back, PDFs held back), placeholders in shell commands, `write_file` and `replace` get their real
  values back, real values are kept out of MCP and web tools, and a prompt holding a secret is stopped. The hooks
  never wait for the model to load: Gemini would let the call through on a timeout
  ([limits](docs-LIMITS.md#gemini-cli)).
- Windows: the event log is written with plain line ends, so its hash chain checks out (a log from 0.6.6 with
  Windows line ends still reads), and file names in it start with `~` for your home folder whichever slash the path
  uses, so `cloakroom report` keeps the folder class.
- Git Bash on Windows: the commit hold follows `cd /c/...` and `git -C /c/...` to the right repository.
- Fail-closed hooks: the plugin's launchers (`hook.sh` for bash and Git Bash, `hook.ps1` for PowerShell) now stop a
  tool call when the cloakroom program answers nothing or something that isn't JSON: output is withheld, the call
  is denied, a prompt still goes through with a warning (`cloakroom doctor` says what is wrong). The program answers
  `{}` on a clean pass; a program older than the plugin, still waiting for its upgrade, may answer nothing.

## 0.6.6 (2026-10-24)
- Disguised copies of known values: a secret Cloakroom has seen is also caught as an MD5, SHA-1 or SHA-256 hash, as
  hex (plain, `0x`, spaced, colon or `\x` escapes, also hex of `user:secret`), and reversed (keys and passwords of
  12+ characters). A known email is caught as its hash; a known card or account number's last 4 digits after
  "ending in", "last 4" or `****`; a known email's distinctive local part on its own. Each copy keeps its source's
  kind with its own placeholder, so restore returns the exact form, and copies never seed further copies.
- Fix: an encoded copy glued to a letter or digit (`0x...`, `%3D...`) is masked with the word around it, so restore
  finds its placeholder.

## 0.6.5 (2026-10-24)
- Bank numbers: US routing numbers (ABA checksum and a routing word or field) and bank account numbers (an account
  word or field, a CSV column of that name, a NACHA entry line, or a routing number in the same record) are masked
  as a new kind, `PII_BANK_n`. Bare digits are never matched. Known bank numbers are also looked for encoded, like
  cards and IBANs.
- Money-movement hold: a tool call that would move money (a write to a listed payment, payout or transfer API from
  a shell command or payment CLI, or an MCP tool named for it) is held with one line naming the endpoint or tool;
  `cr: allow` lets it run once and the log records both. On by default; `"money_hold": false` turns it off, and
  `"money_hosts"` / `"money_tools"` in `~/.cloakroom/config.json` extend the lists. A call that trips both this and
  the egress hold shows one hold and needs one `cr: allow`.
- Bank numbers leave the benchmarks where 0.6.2 put them (CredData, the 200 safe samples, Gretel, ai4privacy, TAB):
  counting placeholders like `Account Number: 123456789` are left alone, as for cards, and a bank word inside a git
  commit hash or a hex key is not read as a label.

## 0.6.4 (2026-10-24)
- 0.6.3 was tagged but never released (an install message set a failing exit status on Linux); its changes ship here.
- Keychain: a refused read of the vault key (you clicked Deny, or the Keychain is locked, as over SSH) is now
  remembered until `cloakroom serve` restarts or you run `cloakroom doctor --retry-key`, so macOS asks once instead
  of on every call. You see one message saying your own rules are off and how to turn them back on (built-in checks
  keep running). Installs and upgrades on a Mac now say in advance to click Always Allow.

## 0.6.2 (2026-10-24)
- Fewer false alarms: Cloakroom now leaves alone harmless text it used to mask in code and config. That covers package
  versions (`minipass-flush: ^1.0.5`), short numbers on code constants whose name has no secret word in it
  (`SYS_FUTEX_WAIT = 5323`), GPG key ids, translation and UI strings under message or label keys
  (`"incorrectPassword": "Wrong user name or password"`), variable names under a password key
  (`password: req.body.password`), AWS's documentation account and key ids, XAML resource names and ChangeLog file
  entries. On the CredData public-code set false alarms drop from 3,903 to 3,457 with the same 9,353 real secrets
  caught; holdout leaks, the 200 safe samples (20 false alarms) and the public datasets are unchanged.
  Levers and numbers: `bench/false-alarms-0.6.2/levers.md`.
- `cloakroom report` keeps the folder class when your home folder's name is masked.

## 0.6.1 (2026-10-23)
- Signed placeholders: each placeholder now ends in a short tag only your machine can make (`PII_EMAIL_1_k7q2ab`).
  Cloakroom restores a real value only for a placeholder it issued in this session. A guessed number, a wrong tag
  or a placeholder from another session stays as text, Claude is told so, and the activity log counts a refused
  restore (no values). After three in one session you see one line: "cloakroom: 3 placeholder guesses refused this
  session". This closes the route where a planted file names `PII_SECRET_1` without ever seeing it.
- Deliberate change on upgrade: placeholders from before this version (`PII_EMAIL_1`) are no longer restored. In a
  session you resume after upgrading, Claude is told the old placeholder wasn't restored and to ask you for the value
  again, and you see "cloakroom: left 1 placeholder from before 0.6.1 as text". The values that session already knew
  keep their numbers under signed placeholders. Files on disk are not touched.
- File log: when Cloakroom puts real values into a file Claude writes (Write, Edit, MultiEdit, NotebookEdit or a
  local shell command), it records where they sit: path, position, a hash of the value and of the file, kind and
  placeholder, encrypted like the vault and never the value itself. Later output from that file (Read, cat, grep,
  git diff, a test echoing it) is masked again before detection runs, in the same session (same placeholder) and in
  new ones (a new placeholder), even where detection alone would miss a name. An entry ends when the file is deleted
  or no longer holds the value there. The log keeps at most 5,000 positions or 10 MB, oldest files first, and
  is searched only for files under the session's working folder and the file being read.

## 0.6.0 (2026-10-23)
- Commit and push check: before `git commit` or `git push` runs from Claude, Cloakroom reads the staged change
  (with `-a`, paths or a `git add` in the same command, the working tree and new files too) or the commits no remote
  has yet. A key or password there (known values, your always-mask entries, encoded forms, the key rules; sample
  keys and `allow_secret_paths` excepted) holds the command like the egress hold: one line names the file and the
  placeholder or kind, and `cr: allow` lets it run once. Git errors, a change set over 4 MB or a check over two
  seconds let the command run as before.
- Interpreter one-liners that can open a connection are network commands: `python -c`, `node -e`/`-p`, `ruby -e`,
  `perl -e`, `php -r` and `deno eval` when the code mentions a socket, http, urllib, requests, fetch, net or a URL,
  and `bash -c`/`sh -c` around a network command. Real values are not restored into them and known secrets in them
  are held.
- Agent config files: a live token written into `.mcp.json`, `.claude/settings.json`, `.cursor/mcp.json` or
  `claude_desktop_config.json` inside a repo (and not git-ignored) is denied, with a note to use an environment
  reference such as `${GITHUB_TOKEN}`.
- Fewer false denies from 0.5.2: `->`, `=>` and `>=` in a shell command are no longer read as a redirect, and an edit
  that keeps a key the file already holds is allowed (only a newly added key is denied).
- Tamper-evident log: each line of the event log carries the SHA-256 of the line before it. New lines for
  `cr: pause` / `cr: resume`, `cr: allow`, `cr!`, fail-closed calls, dry runs and session start (version, mode,
  hooks). One file per month, kept `"log_months"` months (default 12), with a line when a month is deleted. Files
  from earlier versions are still read and never rewritten; the chain starts with the first new line.
- `cloakroom report [--since DATE] [--format csv|json] [--verify]`: counts per day and session by data kind and
  action, no values, no placeholder ids, paths reduced to extension and top folder, with a plain statement of what it
  covers and what it doesn't. `--verify` checks the chain and prints the head hash. The dashboard has an Export
  button for the same CSV.
- `cloakroom clean-history [--dry-run]`: finds keys and passwords in old Claude Code transcripts and the prompt
  history, counts them per project, and on your yes replaces them, keeping a backup you delete. The first run is
  always a dry run; files changed in the last 10 minutes (an open session) are skipped.

## 0.5.2 (2026-10-23)
- A key or password is no longer written into a file git would commit. When Write, Edit, MultiEdit, NotebookEdit or a
  local shell redirect (`>`, `>>`, `tee`) would put one into a file that is in a git repo and not git-ignored, the
  call is denied and Claude is told to put the value in `.env` and read it from the environment. This covers values
  Cloakroom would restore from a placeholder and keys Claude types itself. Files outside a repo, ignored files and
  `.env*`, `.envrc`, `*.pem`, `*.key`, `*.p12`, `credentials*` files are written as before; personal data (names,
  emails, phone numbers) is not checked. Fixtures and docs with sample keys: list them in `"allow_secret_paths"`.
  If git can't answer within a second, the write goes through as before.

## 0.5.1 (2026-10-21)
- Fix: a hex `CLOAKROOM_VAULT_KEY` (`openssl rand -hex 32`) is now accepted and a wrong-length key gets a clear error,
  instead of a vault write failing with ValueError. When an MCP result can't be checked, each image becomes a text
  block with the reason, in both `updatedToolOutput` and `updatedMCPToolOutput`.
- Updates itself when the plugin updates: an install made by the plugin, uv or pipx that is older than the plugin's
  release is upgraded in the background, with the same extras, and the running service restarts on the new version.
  The old version keeps protecting until the new one is in place. A newer, dev or editable install is never
  touched; an older one installed another way (Homebrew, system pip, conda) gets the upgrade steps once, at the next
  session start. `/health` now reports the version.

## 0.5.0 (2026-10-20)
- Egress hold: a shell command that would send a known secret off this machine (curl, wget, ssh, scp, rsync, nc,
  git push or remote with credentials, a literal token in an `Authorization` / `X-Api-Key` / `token=` header) is
  held. The reason names the placeholder or rule, never the value. Type `cr: allow`, then rerun the same command,
  to send it once.
- Secrets Cloakroom has seen are also caught base64-encoded (standard or URL-safe, any padding), URL-encoded or
  JSON-escaped, in prompts, tool inputs and tool output.
- MCP tools: screenshots and other images in an MCP tool's result are read by local OCR and passed on as masked
  text, like pictures read with Read; the pixels are not sent. Without OCR (no `ocr` extra, Intel Mac), or when OCR
  fails or finds no text, the image is held back with a one-line reason. `"allow_images": true` still lets
  pictures through with a warning. Claude gets the text, not the picture, and small text can be missed.
- Fewer false alarms: filler placeholders (a key or ID that is one repeated character, or cut short with `...`),
  standard and spec numbers right after RFC, ISO, IEC, IEEE, ICAO, ECMA or PEP, and the default dates 1970-01-01
  and 1900-01-01 are no longer masked. Holdout false alarms 26 to 22, leaks unchanged.
- A failed model install now shows numbered steps in Claude's message (what happened, how to retry, the log, Intel Macs), like the installer's other failure messages.

## 0.4.4 (2026-10-19)
- macOS and Linux: the plugin installs Cloakroom on a machine with nothing on it, like Windows. When neither uv nor
  pipx is there it fetches uv (with curl, else wget) before trying a virtualenv, and uv brings its own Python 3.12,
  so no system Python or `python3-venv` is needed.
- The uv fetch is pinned on every system: the uv 0.13.1 installer from astral.sh, run only when its SHA-256 matches
  the one in the plugin; on a mismatch it isn't run, the log says so, and the install falls back.
- Every install route puts `~/.local/bin` on the PATH of new terminals (`uv tool update-shell`, `pipx ensurepath`,
  or the same profile line for the virtualenv route), and logs which files it changed.
- When the install needs you, the plugin's message and `~/.cloakroom/bootstrap.log` give numbered steps for the
  cause (no curl or wget, offline, uv checksum mismatch, model download failed), each ending with restarting Claude
  Code. `bootstrap.sh --check` now also counts curl or wget as something to install with.
- Intel Mac: rules-only protection, said plainly (PyTorch and ONNX Runtime have no Intel Mac builds); the install
  uses prebuilt wheels only there, so the rules-only program installs without a compiler.

## 0.4.3 (2026-10-19)
- Windows: the plugin installs Cloakroom on a machine with nothing on it. When neither uv nor pipx is there, it
  fetches uv first, and every install route puts `cloakroom` in `%USERPROFILE%\.local\bin` and adds that folder to
  your user PATH, so `cloakroom` works in a new terminal.
- Windows: the plugin's install adds the Microsoft Visual C++ runtime (the `msvc-runtime` package), and Cloakroom
  finds it before the model libraries load, so a machine without it works, no admin rights needed. If it is still missing,
  `cloakroom doctor` says so in one line instead of printing a traceback, and the installer no longer reports full
  protection when the model can't load.
- The plugin's installs through uv use Python 3.12 on every system (a newer Python had no wheels for the model runtime).
- macOS and Linux: when the plugin installs into its own virtual environment, it links `~/.local/bin/cloakroom`,
  so the command is found like the other routes.
- `scripts/release_check.sh` runs every pre-publish check in order (versions, generated hooks, polyglot, tests, live test, bare-venv suite) and stops at the first failure; `--quick` skips the last two.
- A damaged `~/.cloakroom/rules.bin` no longer crashes every command and hook: your rules are skipped with one
  warning (as with a locked Keychain) and masking runs on the built-in rules.

## 0.4.2 (2026-10-15)
- Windows hooks start `powershell` with the same line as 0.2.3, the form the Claude plugin directory accepts
  (0.4.0 and 0.4.1 were held back by its launcher check). No behaviour change; Python code is the same as 0.4.1.

## 0.4.1 (2026-10-15)
- Masking: when one model span swallows several rule findings, the rule labels are kept, so
  `Priya Raman 415-820-4471 SSN 529-31-8846` masks as person, phone, "SSN", SSN instead of one long span. A model
  finding on the same span as a rule finding is judged by the rule's kind, so fictional 555-01xx numbers stay unmasked.
  The "Loading weights" progress bar no longer prints.
- Locked Keychain (for example over SSH): no crash. User rules are skipped with one warning, Cloakroom never mints a
  new vault.key when the OS secure store refuses access, and `cloakroom doctor` shows the real error.
- Windows hooks start `pwsh` or `powershell` by name (whichever runs the hook) instead of computing the program path.

## 0.4.0 (2026-10-14)
- Scanned PDFs and photos are now read and masked instead of held back: with the new optional `ocr` extra
  (`cloakroom[ocr]`: RapidOCR on ONNX Runtime, pdfium to render pages; models inside the wheel, no system programs,
  no network), pages without a text layer and png/jpg pictures read with Read are OCR'd locally and the text is
  masked like any file. Mixed PDFs keep their text layer for typed pages. In OCR text, any run of 10+ digits is masked
  as an account number, since OCR drops or adds spaces inside numbers. Up to 20 pages and 30 seconds per Read
  (`ocr_max_pages`, `ocr_timeout`; `"ocr": false` turns it off); the hook log notes `ocr pages=N ms=M`.
- Held back as before: encrypted PDFs, unsupported pictures, notebook figures, and any OCR failure or timeout.
  Without the extra, behaviour is exactly 0.3.0.
- The plugin's first-start install adds the `ocr` extra to stage 2 (about 100 MB more); if it fails to install,
  stage 2 is retried without it, so OCR never blocks the model.

## 0.3.0 (2026-10-14)
- Fewer false alarms on code and config: Cloakroom now leaves alone values that say they were scrubbed
  (`login_and_password_removed`, `REDACTED_TOKEN`), template values (`$t(label)`, `{{ var }}`, `${var}`), and
  variable names under a secret key that end in the secret word (`token: opts.AccessToken`,
  `secret = "NATS_SECRET"`). Literal values, quoted values and anything with digits are still masked, and the
  benchmark secrets caught before are still caught. Details: `bench/precision-2026-10/levers.md`.

## 0.2.4 (2026-10-14)
- PDFs that Claude reads with its Read tool now arrive as masked text: Cloakroom extracts the text locally (pypdf,
  pure Python, now a core dependency), normalises it and masks it like any other file. Before, the PDF went to the
  model unchecked as a document. Pictures, scanned or encrypted or damaged PDFs, notebook figures and unknown Read
  types are held back with a note (scans: run `pdftotext file -`, whose output is masked); `"allow_images": true`
  lets pictures through with a warning. Not covered: pictures returned by MCP and other non-Read tools (see LIMITS).
- Full mode: a model span that started at a key name or on `=` (`STRIPE_KEY=sk_...`) is trimmed to the value, so the
  key name is no longer dropped on write-back. Credential pairs, URLs and base64 padding stay whole.
- A crash while checking a non-text read now holds the read back instead of letting it through.

## 0.2.3 (2026-10-12)
- The plugin's hooks now run fixed scripts inside the plugin (`scripts/hook.sh`, `scripts/hook.ps1`) instead of long
  inline commands, so the Claude plugin directory can read what each hook runs. No behaviour change: the same
  lookup, the same messages when Cloakroom isn't installed yet, the same first-start install and 10-minute retry.
  The hooks no longer ask uv for its tool folder; they look in `~/.local/bin`, where uv and pipx put the program
  by default (a custom `UV_TOOL_BIN_DIR` needs `cloakroom` on your PATH).
- `cloakroom --version` prints the installed version.

## 0.2.2 (2026-10-12)
- Linux and other CPU-only machines with 8 GB: the first-start CPU model build no longer runs out of memory (it skips
  the opt-in int8 copy), and a build that is cut short can no longer leave a half model behind. In 0.2.1 such a
  machine kept withholding tool output because the half-built model failed to load. Cloakroom now uses the CPU model
  only when its tokenizer is there too.
- Ubuntu/Debian without `python3-venv` (the default install): the first-start installer says so and how to fix it
  (`sudo apt install python3-venv`, or install uv) instead of a bare "install failed".

## 0.2.1 (2026-10-12)
- Windows with Git Bash: the hooks now find Cloakroom where the installer puts it (`venv\Scripts\cloakroom.exe`)
  and start the PowerShell installer. In 0.2.0 they reported "not installed" even after the install, so every tool
  call stayed blocked for Windows users who have Git (Claude Code runs hooks in Git Bash when it is there).
- The first-start install note also appears on your first prompt of the session: Claude Code can show only one
  plugin's start-up message, so ours could be hidden behind another plugin's.

## 0.2.0 (2026-10-12)

**Install**
- The plugin installs Cloakroom itself on first start: rules-only protection within seconds, the model in the
  background, then full protection switches on by itself. It uses uv, else pipx, else a private virtualenv in
  `~/.cloakroom` (Python 3.10+), and builds the fast CPU model on machines without an Apple Silicon or NVIDIA GPU.
  A failed install is reported and retried after 10 minutes. `cloakroom export-onnx --if-no-gpu` skips on a GPU.
  The service starts as soon as the install finishes, so the first prompt doesn't wait for the model to load.
- `cloakroom doctor` looks for the program where the plugin does (PATH, uv's tool folder, ~/.local/bin,
  ~/.cloakroom/venv) instead of warning when it isn't on PATH.

**Dashboard and learning**
- `cloakroom dashboard`: a local page (127.0.0.1, one-time sign-in link) with every alert, the kinds found and the
  check time. Real values show only when you click Reveal.
- Label alerts correct, false alarm or missed. A false alarm suggests a "never mask" rule, a miss an "always mask"
  rule; you approve, dismiss or undo each one.
- Learn quietly (after 10 decisions): new rules apply by themselves only after a replay test on your past labels
  and a set of sample secrets. Rules for keys, passwords, cards and IDs always wait for you.
- Value-free activity log; labels and rules are encrypted like the vault.

**Fewer blocked prompts**
- A blocked prompt now says how to get past it: `cr!` at the start sends that prompt as it is, `cr: pause 10m`
  pauses prompt checks, `cr: resume` ends the pause. Tool output stays masked throughout, and Claude can't change
  Cloakroom's settings.
- Prompts holding only names go through (a name next to an email, phone, key or ID still blocks).
- Plain dates are no longer masked: only birth / death / age dates and dates in someone's record
  (`"mask_all_dates": true` brings back the old behaviour).
- Your own login name in a home-folder path is no longer masked (`"mask_own_username": true` to change it); other
  usernames are labelled USERNAME instead of ACCOUNT.
- File listings pass as they are: your login and its group in `ls -l`'s owner column, link counts and the
  lower-case word `claude` (the command, the `.claude` folder) are not names, and a listing whose dates repeat is
  no longer withheld as encoded output.

**Detection**
- Values under address keys, birth dates in ISO date-time and written forms, short passwords and PINs under their
  keys are caught.
- SWIFT / FIX message field tags are no longer read as account numbers; job titles such as "Support Agent" are no
  longer read as names.
- Model matches that ran across CSV rows are split back (rows no longer vanish from what Claude sees), and matches
  are widened to whole words.
- Benchmarked on public datasets for the first time: TAB court rulings recall 0.95 / precision 0.81, Gretel finance
  documents 0.85 / 0.52 (`bench/public/RESULTS.md`).

## 0.1.7 (not released on its own; included in 0.2.0)
- The plugin page's install hint installs a model (`cloakroom[model,torch]`; `[model]` alone has no model file).
- plugin.json gains author, homepage and repository.
- CSV rows no longer merge in masked output; dates are no longer cut mid-word.

## 0.1.0 - 0.1.6
First public releases: rules plus a local detection model, encrypted vault, restore for local tools, encoded-dump
checks, fail-closed hooks for bash and PowerShell, `cloakroom doctor`. See the git history for details.
