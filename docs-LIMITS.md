# Known limits (live Claude Code tests 2026-10-09, 2026-10-12 and 2026-10-14, benchmarks through 2026-10-12)

What Cloakroom doesn't catch or can't do, as found in live tests. Each item says what happens to you; some add the
technical reason. Terms: hooks are the small checks the agent runs before (PreToolUse) and after (PostToolUse) each
action, or "tool call". "Held back" or "withheld" means the AI doesn't get that output. "Fail closed" means that when
Cloakroom can't check, the action is blocked rather than let through.

- Prompts can only be blocked, not masked (Claude Code's prompt hook, UserPromptSubmit, can't rewrite a prompt). A blocked prompt never reaches the
  model, but Claude Code keeps it in its local session records on disk. Typed messages pause once for recognised high-risk secrets, cards and social security numbers.
  The stop message says what it looks like, how to send it anyway and gives the message back with placeholders; the session
  keeps their real values, so they are restored like any other placeholder. No copy is given when the message is over
  10,000 characters or when the local service isn't answering. What that means for what you type:
  - **stops, once:** live keys and tokens in a known format, private keys, a password in a link or connection string,
    card numbers, US social security numbers (with dashes, or after the words), your always-mask list and values handed
    over with `cloakroom give`. The same value sent again within 10 minutes goes through, and stays allowed for that
    session. Only a message you send counts, not one the app or another agent sends;
  - **goes through with one line:** a value after a word like "password" or "token", a Google `AIza` key, a JWT, payment test
    keys, a passport number, an IBAN or bank account number. One line per value and session;
  - **goes through without a word:** **passwords in ordinary words, emails, phone numbers, addresses, birth dates and
    everything only the local model finds.** A name alone always went through. All of these are still masked in files and
    tool output. To be stopped for them too, set `"strict_prompts": true` in `~/.cloakroom/config.json`;
  - a card number right after a slash or a `#`, or right before a slash, goes through: there it is nearly always a link's id or
    an order number. "card #" before it, or an expiry date after it, still stops;
  - a value Cloakroom remembers from earlier in the session doesn't stop or warn when you type it;
  - notes the Claude app adds to a message never stop it; a key in one gives a line. A copy of such a note pasted at the
    very start of your message is read the same way;
  - plain dates go through; only birth / death / age dates and dates in someone's record are caught;
  - your own login name in a home-folder path is never masked (`"mask_own_username": true` to change that);
  - `cr!` at the start of a prompt sends it unchecked, `cr: pause 10m` pauses prompt checks, `cr: resume` ends the
    pause. These are typed by you and never reach Claude; tool output stays masked throughout.
- Files attached with `@` in Claude Code: Claude Code adds their text itself, with no tool call, so Cloakroom can't mask it. Since 1.7.0
  the plugin and `cloakroom install claude` turn on Claude Code's setting `CLAUDE_CODE_DISABLE_FILE_MENTIONS` (Claude Code 2.1.299 or
  later) in your user settings, unless you set it yourself; it doesn't work from a project's settings. Claude then gets only the path and reads the file with its own tool, which
  Cloakroom masks. The plugin does this once, with a line that says so; `cloakroom doctor` shows whether it is on. **Removing the
  plugin leaves the line there**, and Claude Code keeps reading those files with its tool. To take it out, run `cloakroom uninstall
  claude` before you remove the program, or delete `CLAUDE_CODE_DISABLE_FILE_MENTIONS` under `"env"` in `~/.claude/settings.json`. The side effect: a picture attached with `@` is read by Cloakroom as text, not shown to
  Claude; pasting a picture still shows it. `CLAUDE.md` and the files it imports with `@` still go unmasked (next point).
  Without the setting, or on an older Claude Code, Cloakroom reads the file first: a key or anything else private in it stops the
  message once (every time with `strict_prompts` on), and the message says to ask Claude to read the file instead, which masks it.
  Pictures, PDFs, files over 1 MB and anything after the 20th file aren't checked, and long files are checked by the rules without the
  model; a line says so when nothing else was found. A pause (`cr: pause 10m`) and `cr!` skip these files too. In a folder attached with
  `@`, only file names are sent.
- Lines from the middle of a private key, with nothing around them that says so: no BEGIN or END line, not the start of the key, no name
  like `PRIVATE_KEY=` and no hidden value (`KEY=<redacted>`) right before them. They look like any other base64, such as a certificate or
  a picture, so the rules leave them. **They go through in both modes**, in files, command output and messages you type: the local model
  misses most lines of an RSA key. Since 1.7.0 a piece with one of those signs is masked, and a key cut off at either end is.
- `CLAUDE.md` and the other instruction files in Claude Code: Claude Code puts them into every conversation by itself, and no hook can
  change them. **They are warned about, not masked.** Since 1.7.0 Cloakroom looks at them when a session starts and says once, with your
  message, which line of which file holds something private; it says so again only when that file changes. The message always goes.
  - Looked at: `CLAUDE.md`, `.claude/CLAUDE.md`, `CLAUDE.local.md` and `.claude/rules/` in the folder you started in and those above
    it, the same in `~/.claude`, `AGENTS.md` where Claude Code reads it, and what they import with `@`.
  - What counts: what a typed message is checked for, and emails, phone numbers and street addresses in a known format. Names are not
    looked for, and a password or key known only by the label before it counts from 8 characters with a digit in it.
  - Not looked at: files in subfolders, which load later, your organization's own `CLAUDE.md`, and files over 256 KB. Files you left
    out with `claudeMdExcludes` can still be named.
  - To have them masked in the terminal, run `cloakroom proxy install claude` and keep `cloakroom proxy` running. Claude Code turns
    Remote Control off while it sends through a proxy like this, and local sessions in the Claude desktop app don't use it.
- Failed commands: In Claude Code, the error output of a tool call that fails (for example a command with a non-zero
  exit) goes through a different hook event, `PostToolUseFailure`, which lets a hook add notes but not change the
  text. So it can't be masked and may reach the model with a key or personal value in it. Since 0.9.0 Cloakroom
  registers that event and counts each such call as unchecked: the event log, "Checks skipped" in `cloakroom report`,
  the dashboard, and one note per session. It does not look inside the text. Keep keys out of commands that print them.
- When the local service can't check (still starting, port held by another program, model failing), tool calls
  are held back. Typed messages don't need it: the rules that stop or warn run in-process (with `strict_prompts` on, other
  messages go through with a warning that they weren't fully checked). On a cold start the first
  check waits up to 40 s for the model to load (`CLOAKROOM_STARTUP_WAIT`) instead of failing.
- Blocked prompts in Claude Code's own output: when Cloakroom blocks a prompt, Claude Code shows its block
  message followed by "Original prompt: ..." with the text you typed, on your screen and in `claude -p` JSON. That
  echo comes from Claude Code, stays local and never reaches the model. Also from Claude Code: a `claude -p` run whose
  prompt was blocked still reports `is_error: false`; check for `num_turns: 0` or the block message in scripts.
- Headless runs (`claude -p`) don't print hook messages, so "installing itself" and "masked ..." lines never show
  there; masking still happens. Check with `cloakroom dashboard` or `~/.cloakroom/hook.log`.
- Restored writes: Claude Code's local session log (`~/.claude/projects/...`) records the hook's rewritten tool
  input, so values put back into a file also appear in that log on your disk. They are not sent to the model.
- Edit: Claude Code checks `old_string` against the file before Cloakroom's before-action hook (PreToolUse) runs, so an `old_string`
  containing a placeholder fails ("string not found"). Placeholders in `new_string` are restored. Cloakroom tells
  Claude (once per session) to anchor `old_string` on placeholder-free text or use Write.
- Technical, nothing for you to do: `updatedInput` replaces the whole tool input in practice, and
  `updatedToolOutput` must keep the tool result's shape (a string for a structured result is ignored). Cloakroom
  does both; the fail-closed wrapper needs `python3` to rebuild the shape.
- Encoded output: `od`, `xxd`, `base64`, spaced-out and truncated dumps are turned back into text and checked against the
  session's known values (10-character fragments) and the detectors; any hit withholds the whole output. A plain copy of a name, address or
  link masked earlier in the session is masked, not withheld. A remembered value shaped like a call or a type made of
  plain words (`re.compile(r`, `Optional[str]`) is not looked for in these forms, because parts of it stand in most
  source files. So **a real password shaped like that, such as `my_dog(rex)`, gets through when it is spaced out, cut
  short or encoded in an output.** Files a
  Bash command names are scanned first (up to 512 KB). Arbitrary transformations (ROT13, custom ciphers, values
  computed piece by piece) are out of scope: Cloakroom stops accidental leaks, not a model determined to leak.
- One ordinary word taken for a key or password (`token: preferences`) is masked where a detector finds it, but not
  looked for in later text, unless a digit, a capital or a symbol is attached to it. So **a real password that is one
  ordinary word can be readable later in the session.** Put it on your always-mask list, or hand it over with
  `cloakroom give`, and it is masked everywhere.
- A value found after a label is masked where it was found. If it is a common small word or a path to a file or folder
  (from 1.7.2), copies of it in the same output are not masked. So **a real password that is such a word, or a plain path,
  stays readable where it stands again without its label.** On your always-mask list, or handed over with
  `cloakroom give`, it is masked everywhere.
- Short commit hashes stay readable only in the output of a command that runs git, and only when git finds that commit
  in the folder the command names (`cd`, `git -C`). With the folder in a variable, or over SSH, some are still masked.
- A browser tool may open a plain page (`https://claude.ai/settings`) on a short list of sites. The model still stops
  many ordinary addresses with an id, a project or a search in them: it can't tell them from one that carries your data.
  When the address is all it found, you are asked, and `cr: allow` opens the page where no question shows. When it also
  reads something in the address as a name, an account number or a key, the page is refused, with no way to allow it: open
  that page yourself.
- What only the model takes for private data in a message, a search, a subagent's task or a connector call goes out without
  a question (from 1.7.1): most of those finds were harmless text. So **a real name, home address, phone number, account
  number or password that no fixed rule recognises can go out.** Cloakroom's log notes it, without the value. A word on your
  always-mask list still stops. A web address that is opened is the exception, see the point above. For what a rule finds,
  such as an email address, and for a value seen earlier in the session, you are asked, and `cr: allow` releases it. A key,
  a card or a bank number that the rules recognise is refused with no way to allow it: send that yourself.
- After an upgrade the first check replaces the background service, so it can take as long as a cold start. Cloakroom
  stops only a process it can prove is its own service. If it can't, checks fail closed and the message names the
  program to quit.
- An email address needs a dotted domain (from 1.2.0): an address on a host without a dot, like `jane@intranet`, isn't
  masked, and nor is a name written next to it. This keeps the plugin ids Codex lists in its own instructions
  (`Acme Orbit (acme-orbit@curated-remote)`) from being masked as people and addresses.
- Disguised copies (0.6.6) are computed from values Cloakroom already knows, so a secret it has never seen isn't
  caught in any form. Not covered: salted or keyed hashes (HMAC, bcrypt, scrypt), other hashes (SHA-512, CRC),
  base32, hex grouped in fours (`xxd` without `-p`), upper/lower case changes of a key, a name's case changes or
  initials, a card's last 4 without a cue word, an email's local part under the limit above (`jsmith`), parts of
  a key, and values shorter than 8 characters. Reversed only for keys and passwords of 12+ characters.
- PDFs (live test 2026-10-14): Claude Code sends a PDF read to the model as a document (or as page pictures with
  `pages`), which a hook can't mask in place. Cloakroom extracts the text layer locally (pypdf), masks it and gives
  Claude that text instead, so layout, pictures and charts in the PDF are not seen. Pages without a text layer are
  read by local OCR when the `ocr` extra is installed (below), else marked as held back; a PDF with no text at all
  and no OCR, an encrypted or damaged one is held back whole, with a note telling Claude to run `pdftotext file -`
  (masked like any command output) or ask you to paste the text.
- Scans and photos (OCR): with `cloakroom[ocr]`, scanned PDF pages and pictures read with Read go through RapidOCR
  on the CPU (models inside the package, never downloaded at run time; pages rendered with pdfium) and the text is
  masked. Limits: up to `ocr_max_pages` (20) scanned pages per Read, later pages stay held back; one `ocr_timeout`
  (30 s) per Read, after which the read is held back. OCR can misread or split a number, so in OCR text every run of
  10+ digits (spaces and dashes allowed) is masked as an account number; a misread name or email may still slip past
  the detectors, as it would in a typed file with a typo. Handwriting, very small print and photos at an angle read
  poorly. Encrypted PDFs are never rendered. `"ocr": false` turns it off.
- Images: without OCR, Read results that are pictures (png, jpg, gif, webp...) are held back, and figures in
  notebook outputs always are, because Cloakroom can't check pixels. Attach a picture to your own prompt to show it to Claude, or set
  `"allow_images": true` to let them through with a warning.
- MCP images: an image in an MCP tool's result (an `image` block, or an embedded `image/*` resource) is replaced by
  its OCR text, masked like any output, or held back with a one-line reason when OCR isn't there, fails, or finds
  no text. An image block Cloakroom can't decode is held back too. Claude gets text, not the picture: layout and
  anything that isn't text are lost, and small or low-contrast text can be missed. Each image counts against
  `ocr_timeout` on its own. A `resource_link` (a URI with no pixels in the result) is left as it is.
  `"allow_images": true` passes MCP images unchanged, with a warning.
- Claude Code auto-approves read-only commands such as `od`, so permissions alone can't stop a dump.
- Claude's own tool calls can't change `~/.cloakroom`, so it can't pause Cloakroom or edit its rules. Writes there are
  denied, and so is a shell command that names the folder, unless Cloakroom can read the whole command and knows it only
  reads, or writes somewhere else. Shell commands can read the logs, `config.json` and `pause.json` there; the token,
  the keys, held calls and sessions stay refused. A side effect: a harmless command that names the folder is still
  refused when it uses a variable, `$(...)`, a script or a program Cloakroom doesn't know. Claude can put such text in a
  document with its Edit or Write tool. On Windows every shell command that names the folder is refused.
- An agent can't approve its own held call or switch Cloakroom off: its shell commands that run `cloakroom allow`,
  `allow-host` or `uninstall` (in any spelling, in a script it runs, or under a fake terminal like `script`) are
  denied, and those commands refuse to run without a terminal or inside an agent's shell (Claude Code, Codex's
  sandbox, Gemini CLI, Cursor). A hook or MCP server written into an agent's config file, or a change that removes
  Cloakroom's own entry there, is held for `cr: allow` and named with the command it would run. Config edits that
  add no command, and reading config, go through. Removing Cloakroom itself is denied the same way: `uv tool`,
  `pipx`, `pip`, `uv pip` or `brew` uninstall of cloakroom, and `rm`, `mv` or `chmod` of the installed program or
  its uv or pipx tool folder. Updating it (`cloakroom update`) and removing other packages go through.
- An agent can't read Cloakroom's vault key: its shell commands that read the `cloakroom` item with macOS's
  `security` tool (also inside `bash -c`, `$(...)` or a pipe into `security -i`), dump the Keychain decrypted
  (`dump-keychain -d`), or read it through `keyring` are denied. Like the other holds, this reads the command's text,
  so a command built piece by piece at run time can get past it.
- If the cloakroom program is gone anyway (removed by hand, a broken install): Claude Code's plugin finds no program,
  holds tool calls and reinstalls Cloakroom in the background. Codex and Gemini CLI run Cloakroom's tool-call hooks
  with a fallback that exits 2, which both treat as a block. Prompts and session starts go on with a warning, so
  you're never locked out. Cursor's tool-call hooks are installed with `failClosed`, which Cursor documents as
  blocking the call when the hook fails; that a missing program counts as a failure is not confirmed live. In all
  four, prompts are not checked until the program is back.
- What stays possible: the agent runs as you, so one that builds Cloakroom's folder name or command at run time
  (pieces of a string, an encoded name) and fakes a terminal can still edit Cloakroom's files or approve a hold.
  A hook only sees the command's text. The wall for that is the agent's own sandbox (Codex's workspace-write mode,
  Claude Code's sandbox), which keeps `~/.cloakroom` and the agents' config folders out of reach. And a `cr: allow`
  you type without reading the hold lets the call through.
- Dates: a date the model finds is masked only near birth, death or age words (English, German, French, Spanish
  forms) or as part of someone's record (next to a name, or in a table / CSV / SQL row holding one). A birth date
  written with neither nearby is missed; `"mask_all_dates": true` masks every date instead.
- Passwords that contain `<...>` (for example `U9dX<!>N4b`) are left as is: they read as template values like
  `<your password>`.
- In files and command output, a lone first name ("Sarah") is masked, which is a common false alarm in support text;
  mark it on the dashboard to turn it into a rule.
- Vault files are encrypted with AES-GCM. The key lives in your system's password store (macOS Keychain, Windows
  Credential Manager, Linux Secret Service), or in CLOAKROOM_VAULT_KEY. When there is no password store, it goes in a
  key file only you can read (0600), and `cloakroom doctor` warns you.
- Keychain password prompt (macOS): since 1.4.0 the key is kept in a Keychain item that Apple's `security` tool
  creates and reads, so macOS doesn't ask whether "python" may use it, on first run or after a Python update. If you
  used 1.3 or older, macOS may ask one last time while Cloakroom copies the key into the new item (click Always
  Allow); the old item is left as it was. A locked Keychain (for example over SSH) still refuses, and your own rules
  turn off until you unlock it and run `cloakroom doctor --retry-key`.
- A replacement tool result must keep its structural fields (`type`, `filePath`, ...) unchanged: a result Claude
  Code can't parse is dropped and the original passes through. Cloakroom never touches those fields and withholds
  per field.
- If the plugin is installed but the `cloakroom` command isn't on PATH, each hook command (one string valid in both
  bash and PowerShell, idea from maisecrets, Apache-2.0) answers by itself: every tool call is denied before it
  runs, and prompts pass with a warning that gives the install and disable commands, so you're never locked out.
  Checked by the automatic tests (CI) for bash, Windows PowerShell 5.1 and PowerShell 7.
- Windows: run on a real Windows Server 2025 machine before v0.1 (same benchmark result as macOS, Credential Manager
  vault key); the hooks are covered by the automatic tests in bash and both PowerShells. Linux: covered by the
  automatic tests, not yet run on a real desktop.
- Speed: each tool call is checked by the local model before Claude sees the result. On Apple silicon's built-in
  graphics chip (MPS) that's about 20 ms per check; on an Apple M-series CPU about 60 ms; on a small 2-core x64 CPU (Windows test VM) about
  0.4 s per check and up to ~0.9 s for a long tool output. So on a modest laptop each tool call may gain under a
  second. `cloakroom doctor` prints your machine's time per check; `CLOAKROOM_MODE=rules` is instant but misses
  names and other personal data in ordinary text.
- Speed on dense text (since 1.5.0): a log, a CSV of numbers or a hex dump holds more for the model to read than
  prose of the same length, and all of it is now read, so a first check of such text takes a little longer than in
  1.4.0. The same text checked again right after (a file a command names, then its output) is not read twice.
- Vault file lock on Windows: a session's vault file has one writer at a time. On Windows, when another process
  keeps it locked for two seconds, the write goes ahead without the lock, as the event log's write always has.
- First run downloads the detection model (PII-Tracer, pinned revision) from Hugging Face; offline machines need
  it cached first. The CPU path (ONNX Runtime) needs a one-time export with PyTorch installed (about 4 GB of disk;
  on Windows, PyTorch also needs the Microsoft Visual C++ Redistributable, https://aka.ms/vs/17/release/vc_redist.x64.exe);
  after that PyTorch isn't needed. A smaller, faster version of the model (the int8 export) is optional: it agrees
  with the full model on about 95% of what it finds, with a few more false alarms.
- Left unmasked on purpose (the known-safe filter): numbers reserved for fiction (555-0100..0199, 555-1212),
  toll-free and Twilio test numbers, published test cards and sandbox IDs, documentation example keys and tokens,
  reserved domains (example.com, .test), role and no-reply mailboxes, loopback/private/documentation IP ranges,
  UUIDs and hashes, `$VAR` references, redaction markers, dates over 110 years old and a short list of historical
  figures. Since 0.6.2 also: package versions (`^1.0.5`, `0.76.8`), numbers of up to 6 digits on an UPPER_SNAKE
  constant whose name has no secret word in it (KEY, TOKEN, SECRET, PASS, PWD, AUTH, PIN...), GPG key ids, AWS's
  documentation account and key ids, variable names under a password key (`password: user.password`), XAML resource
  names and ChangeLog file entries. UI text under a key that is a label or a message id (`"incorrectPassword":
  "Wrong user name or password"`) is left as is when it is two or more words with no digits; a password made of
  words under such a key (`"passwordHint": "Lantern Copper Field"`) is not masked either. A real value that happens
  to look like one of these is not masked; add exceptions with `allow`, or report the case.
- False alarms (harmless text masked by mistake): on fresh test data Cloakroom still masks some safe text (4-6 of
  40 tricky harmless samples in the last two test sets it had never seen: landmark addresses, public figures not on
  the list, office names). On public data, 81 in 100 of its masks were labelled personal data on TAB court rulings
  (precision 0.81), and 52 in 100 on Gretel finance documents (0.52); the rest are mostly number strings read as
  account or reference numbers. On the CredData public-code set it masks 3,457 harmless look-alikes (22 in 100, down from 3,903 before
  0.6.2), against maisecrets' 997. Masking safe text costs readability, never privacy. Measured and rejected fixes
  (a higher model-confidence bar, a context gate) both leaked real values, so they were not shipped.
- Commit and push check: it reads the staged change (for `git push`, the commits no remote has yet) and lets the
  command run unchecked when the added text is over 4 MB or the check takes over 2 s (a new file over 2 MB is left
  out of the scan); each such skip is logged and told to you once per session, and `cloakroom report` counts them
  under "Checks skipped". A push to a remote with no
  remote-tracking refs scans all history, and runs unchecked if that is slow. Commits made outside Claude Code
  (your own terminal, an editor, another agent) aren't checked unless the repo has the
  [git hook](#git-hook-cloakroom-install-git-hook).
- Write-time check: a key split into pieces, or one with no known pattern and not seen earlier in the session, isn't
  caught when a file is written. Repos that commit sample keys (fixtures, docs) need `"allow_secret_paths"`, or
  those writes and commits are refused or held.
- Activity log: tamper-evident, not tamper-proof. Someone who rewrites every later line can rebuild the chain, so
  keep the head hash from `cloakroom report --verify` somewhere else. A miss leaves no line, and other agents,
  machines without Cloakroom and prompts sent with `cr!` are not in it.
- `cloakroom clean-history` skips files changed in the last 10 minutes (an open session). It replaces sample keys
  too, not only real ones; the backup folder keeps the originals, and holds the values until you delete it.
- Transcript clean-up for the current session (Claude Code only, `"scrub_transcript"`, on by default): a stopped
  prompt's values are taken out of that session's own transcript file, never another file or one outside
  `~/.claude/projects`. Claude Code may write the prompt to the file after the hook runs, so the clean-up repeats after
  each reply and at session end; if Claude Code is killed before either, run `cloakroom clean-history`. Session end
  also replaces keys and passwords only (a name or address you sent with `cr!` stays). A file that keeps changing
  while it is rewritten is left as it is until the next try; a line written in the last instant between the check and
  the swap can be lost. No backup is made.
  Not covered, not tested: Codex (`transcript_path` in its hook input can be `null`, and the file is Codex's own
  session record, written while it runs, so a swap may cut off what it writes next; Codex source and docs read
  2026-10-30), Gemini CLI (its session file changed from `.json` to `.jsonl` between versions and is migrated on
  resume, so the format is not fixed), and feedback or upload bundles (made from the agent's own copy).
- `cloakroom exposure` lists only what Cloakroom detected: a key it missed leaves no line, so an empty list is not
  proof nothing leaked. The agent column starts with this release (older lines say "unknown"); a hint needs the
  session's vault, so keys Cloakroom denied or withheld show "not kept". The scan uses rules only, skips files changed
  in the last 10 minutes or over 200 MB, and dates a find by the file's last change.
- `cloakroom exposure --personal` (personal data in old chats) reads only what you typed in Claude Code, Codex,
  Cursor and Gemini CLI chats, not tool output or the agent's replies. For Cursor that is the text inside its own
  tags; for Gemini CLI, the text before an `@file` expansion. Gemini CLI chats were checked against Gemini CLI's
  published source code, not against a live chat: if a Gemini version saves chats another way, typed text may be missed.
- Signed placeholders: placeholders from before 0.6.1 (the ones with no tag at the end) are no longer restored, by design. A resumed
  session's old placeholders stay as text until you give the value again. The tag stops guessing, not a program
  that already runs as you and can read the vault key.
- File log: it holds at most 5,000 value positions or 10 MB, and drops the oldest files first; a value in a file
  dropped that way is left to detection again. It only covers files under the session's working folder and the
  file being read, files up to 4 MB, and values of 4 characters or more, matched exactly (a changed case, a part of
  the value or an encoded copy isn't matched). An edit above the value moves it, which ends the entry; values a
  notebook stores with JSON escaping (quotes, line breaks) aren't found in the file and aren't logged.
- The dashboard (`cloakroom dashboard`) is reachable only on 127.0.0.1, with a one-time sign-in link; restarting the
  service signs the browser out. The activity log keeps no values or text, but it does keep file paths (masked like
  any output) and the program name of shell commands.
- Bank numbers: a routing number needs a routing word or field within a few characters and a valid ABA checksum; an
  account number needs an account word, a CSV column of that name, a line of an ACH payment file (NACHA entry), or a routing number in the
  same record. Bare digits, numbers split across lines, non-US account formats other than IBAN, and words in other
  languages aren't caught. A routing number with the right checksum in a field Cloakroom doesn't know stays visible.
- Money-movement hold: it sees the command or tool call, not what a program does once it runs. A script or app
  (`python pay.py`, a test suite, a server Claude starts) that calls a payment API isn't held, nor is a host or MCP
  tool name not on the lists (add them with `"money_hosts"` / `"money_tools"`), a GraphQL payment API, or a URL built
  from variables. A tool call is matched by its name, so a payment tool with a plain name (`run`, `execute`) passes.

## Hand-over (`cloakroom give NAME`)

- Scope is the project: the folder with `.git` above where you ran `give`. A session started in another folder doesn't
  restore it (the placeholder stays text). Run `give` in the project, before or during the session.
- The agent has to be told the placeholder (you paste it). It restores only in local tools (Write, Edit, local
  commands, Codex `apply_patch`, Gemini `write_file` and shell). A command that could send data off the machine, web
  tools and MCP calls keep the placeholder; Codex denies those and Gemini asks.
- The real value does end up in the file or command the agent writes, as you asked. A file git would commit is
  refused as for any key. Output of a Codex command still running when Codex stops waiting isn't masked (see Codex).
- A value under 8 characters is restored but not masked again if it shows up in tool output.
- Anyone who can run commands as you on this machine can read it from the encrypted store with your vault key; it
  isn't protection against your own account being taken over. Entries expire after 24 hours; `--forget` removes one now.
- A value typed into a prompt anyway stops only if it has a key shape; a plain password, an email or a name goes through.

## Outgoing data (`cloakroom report --destinations`, approved sites)

- The where-data-went list (`cloakroom report --destinations`) and the approved-sites list cover only calls that pass through Cloakroom's checks: commands, WebFetch,
  WebSearch and MCP calls. They don't see the agent's own calls to its model provider, or any tool or agent that runs
  no Cloakroom check (see Codex and Gemini CLI for what those two check).
- The host of a command is read from its web addresses, `user@host` words, the first host-like word of `ssh`, `scp`,
  `nc` and similar, and the remote of `git push`, `fetch` and `pull`. A program that sends data without naming a host
  (`aws`, `npm publish`, `docker pull`) is logged as `(unresolved)` and, with the list on, held. A host built by the
  shell at run time (`curl "$URL"`) can't be read either.
- The header guard checks the address, query string and headers with the rules only (emails, phone numbers, names in a
  name field), not the model, so a bare name in a web address can pass. It doesn't read a request body. A
  username that is also a public handle (a repository owner in a web address) is held as well; `cr: allow` passes it.
- An MCP server that isn't in `.mcp.json` or `~/.claude.json` (a plugin or connector) is logged as `mcp:NAME`: Cloakroom
  can't tell whether it is remote. With the list on it is held until you approve that name.
- The list is global (one `allowed_hosts` for every project); Cloakroom has no per-project settings.

## Cloakroom proxy (`cloakroom proxy`)

- It covers a tool only if the tool lets you set its API address and you set it (`cloakroom proxy install NAME`). Cursor
  and Copilot are not covered: Cursor sends through its own servers, and Copilot's default path goes to GitHub's, so
  there is no address on your machine to point them at. A tool's other traffic (sign-in, telemetry, updates, a model
  provider you didn't route) doesn't pass through it and isn't seen.
- Headers are not scanned or changed. The Authorization header is your own key; a person's name or email in a custom
  header goes through.
- Replies are not masked. Cloakroom hooks restore placeholders when the agent writes them to a local file or command;
  a reply is shown as the AI company sent it.
- Only the text of a JSON body is checked. gzip, deflate and zstd bodies are decompressed first; a masked body goes on
  uncompressed. A body that isn't JSON (an upload), is compressed with brotli, is damaged zstd, or is over
  `proxy_max_mb` (16) once decompressed is refused with a 503 and a plain reason, never sent, and is counted as denied in
  `cloakroom report`. zstd needs Python 3.14 or the `backports.zstd` package (installed with Cloakroom on older Pythons);
  without either, zstd bodies are refused and `cloakroom doctor` says so. Text inside an image or a signed "thinking"
  block is not checked.
- Codex CLI with a ChatGPT sign-in is covered from 1.2.0 (tested on Codex CLI 0.166.0): `cloakroom proxy install codex`
  sees the sign-in in Codex's `auth.json` and points Codex at the proxy's `/chatgpt` route, which forwards to
  `chatgpt.com/backend-api/codex`, where Codex sends with that sign-in. If you switch Codex between ChatGPT and an API
  key, run `cloakroom proxy install codex` again; until you do, requests go to the wrong address and fail, they don't
  go around the proxy. Codex first tries a WebSocket, which the proxy doesn't carry; the proxy answers 426 and Codex
  switches to ordinary requests at once.
- Gemini CLI signed in with a Google account talks to other addresses than the API ones; `GOOGLE_GEMINI_BASE_URL`
  applies to API-key sign-in only. Tested on Gemini CLI 0.66.0: with an API key it goes through the proxy and a key is
  masked.
- While the proxy isn't running, a tool pointed at it fails (it never goes around it). `cloakroom proxy uninstall NAME`
  undoes the setting.
- A restored placeholder needs a Cloakroom hook in the agent that writes the file or command, and works for 24 hours.
- The placeholder store is machine-wide: for those 24 hours any session on the same machine, under your account, can
  restore a placeholder the proxy made, not only the session that sent it.

## Codex

Checked against Codex CLI 0.164 (hooks docs: https://developers.openai.com/codex/hooks, and its source).
Checked 2026-11-01 against Codex CLI 0.166.0 and the Codex app.

- **Open gap, background output:** a command still running when Codex stops waiting (10 seconds by default; the
  model can choose a shorter or longer wait) returns its output so far to the model, and Codex runs no after-action
  hook (PostToolUse) on it, nor on the polls that follow until the command ends. That output is not masked. The
  before-action hook (PreToolUse) only sees the command text, not the wait or whether a terminal is attached, so Cloakroom can't tell such a
  command apart beforehand. `"codex_hold_long_running": true` (off by default in 0.7.1) holds the ones that are
  obviously long-running from their text (servers, `tail -f`, watches, follows, `ping` without a count; `cr: allow`
  lets one run once); each hold is logged as a held event with `"hold": "long-running"`, so false holds can be
  counted. A slow build, a script that starts a server, or a command behind `timeout` isn't held. Avoid those over
  secrets.
- Trust: Codex runs the hooks only after you trust them once in `/hooks`, and again after they change (a reinstall
  from a different program path). Until then it skips them; `codex exec` gives no warning.
- Prompts can only be blocked, not masked, and stop for the same few things as in Claude Code (Codex's request hook only watches).
- Masked output reaches the model as a blocked tool result holding the masked text: Codex replaces a result only
  through a block (`updatedMCPToolOutput` is read but not applied yet).
- Codex hooks can't ask: a command with placeholders that could send data off the machine, or one Cloakroom
  doesn't know, is denied instead of asked about. Run it yourself if you want it.
- Pictures from `view_image` are read on your machine, as MCP images are (above): Codex gets their masked text in a
  block, never the picture. One with no readable text, or any picture without the `cloakroom[ocr]` extra, is held
  back with a note. `"allow_images": true` lets them through unchecked, with a warning.
- No hook at all: Codex's own web search (it runs on OpenAI's servers). Hooks also stop when they are turned
  off (`[features] hooks = false`) or by an admin policy.
- A missing or broken `cloakroom` program makes tool calls fail closed: they are blocked (the hook exits with code
  2 and a reason, which Codex treats as a block). Prompts and session starts go on with Codex's error message, so you are never
  locked out.
- Live check 2026-10-24: a `codex exec` run with the hooks installed but not yet trusted skipped them and printed
  no warning. Runs with trusted hooks on Codex 0.164 passed: Bash output masked, MCP tool output masked, placeholders
  in `apply_patch` restored on disk while the model saw only the placeholder, an interactive session masked, and a
  missing `cloakroom` program blocking the tool call (exit 2). The hook answers are tested against Codex's JSON shapes in
  `tests/test_codex.py`.
- Windows isn't supported yet (`cloakroom install codex` refuses there).


## Cursor

Checked against Cursor's command-line agent (`agent` 2026.10.22), Cursor's editor (3.27.22) and its hooks docs (https://cursor.com/docs/hooks).

- **A piece of a private key without its BEGIN line can go through when a command prints it in parts:** Cloakroom hands long-running output to
  the agent bit by bit, after a pause of a second or about 64 KB. Key lines whose only sign (the END line, the hidden value before them) is in
  another part are then not recognised, in rules-only mode for certain. A key with its BEGIN line is kept whole.
- **Tab completion isn't covered in the editor:** it has no hook, so Cursor's Tab model sees the open file as it is.
- **@-mentioned files in the editor** aren't sent as attachments: the agent reads them and gets the masked copy.

- **Prompts are checked in the editor but not in the command-line agent:** the command-line agent doesn't run Cursor's prompt hook (`beforeSubmitPrompt`), so a key or personal data you type there goes to Cursor as it is. In the editor a typed key, card or social security number is stopped once, with a copy with placeholders to send instead (sending it again, or `cr!`, overrides). Cursor shows no line for what goes through, so the warnings other agents give are not seen there. Put such details in a file and ask the agent to read it: Cloakroom masks it on the way in.
- **Cursor's own web search isn't seen:** it runs inside Cursor with no hook, so what the agent searches for isn't checked. Web fetch wasn't seen in testing either.
- **Pictures and PDFs:** opened as files, a picture's text is read on your machine and a PDF's text layer is used; the picture itself is not sent, and a scan without text is held back. Pictures pasted into a prompt aren't checked.
- **Cloud agents aren't covered:** Cursor runs no user-level hooks there, and no MCP hooks at all.
- **How masking works here:** Cursor can't swap a tool's output, so Cloakroom changes the input instead. A file read gets a masked copy of the file, and a command runs inside Cloakroom, which prints only masked output. The agent's transcript shows the command it wrote. Line numbers after a multi-line value such as a PEM key shift by the lines it took. Command output and error output are masked separately, so their order can shift slightly.
- **Grep:** Cursor's Grep tool is refused when it would show file contents, which can't be masked; the agent searches with a shell command, whose output is masked. Grep that lists only file names works.
- **Write and edits:** Cursor ignores a hook's rewritten input on its Write tool (checked live 2026-10-31), so Cloakroom can't put real values back there. A Write or edit that carries a placeholder is refused, and the agent is told to write the file with a shell command, where the values are restored.
- **Files Cursor keeps from the agent** (git-ignored, `.cursorignore`) get no masked copy; Cursor's own rules decide, and a read that still happens is stopped if it holds private data.
- **Commands Cloakroom would ask about are refused:** a command with placeholders that could send data off the machine, or one Cloakroom doesn't know, is stopped. Run it yourself if you want it. To let a held command through once, run `cloakroom allow` in a terminal (prompts aren't hooked, so `cr: allow` can't be typed here).
- **Commands that need a terminal** (an editor, `top`, a password prompt) don't work: their output goes through Cloakroom.
- A shell command's `cd` or `export` lasts only for that command.
- With Cursor's command sandbox on, Cloakroom may be unable to check output; it then withholds it.
- Cursor's transcripts aren't cleaned of stopped values.
- A missing or broken `cloakroom` program makes tool calls fail closed (`failClosed`); prompts and session starts go on.
- Windows isn't supported yet (`cloakroom install cursor` refuses there).


## Git hook (`cloakroom install git-hook`)

- Checks keys and passwords only (the rules and your always-mask values), in the lines a commit adds or the
  commits a push sends that no remote has yet. Personal data isn't checked, as for the agent commit hold.
- Gives up and lets the commit through after 10 seconds or on a change set over 4 MB, with a line saying it wasn't
  checked; the skip is logged (`cloakroom report`, "git commit (git hook)"), and so is a stopped commit. If the
  cloakroom program is gone, the hook says so and lets the commit through.
- One repo per install; no `--global`. A hook file another tool owns (husky, pre-commit) is left alone: add
  `cloakroom git-check commit || exit 1` to it by hand.
- Tested on Mac, Linux and Windows. On Windows, git runs the check whichever window you commit from (Git Bash, PowerShell or cmd).
- The agent config warning (`post-checkout`, `post-merge`) comes after the fact and only for changes that arrive
  through git: a config file edited by hand, by a script or by an npm install isn't compared (run `cloakroom scan`).
  It warns and never blocks. It can't stop a planted SessionStart hook that is already there when you open the agent:
  Claude Code runs a repo's SessionStart hooks at the same moment as Cloakroom's own, with no order between them.
  A `git pull --rebase` is covered through its checkout of the new upstream commits; `git clone` isn't (no hooks yet).
  The file list is fixed (Claude Code, `.mcp.json`, Codex, Gemini CLI, VS Code tasks); Cursor and other editors' config isn't read.

## Gemini CLI

Checked against Gemini CLI 0.65 (hooks docs: https://geminicli.com/docs/hooks/reference, and its source).

- **Timeouts let the call through:** Gemini treats a hook that runs past its time limit (30 s at session start,
  60 s for prompts and tool input, 120 s for tool output) as a warning and goes on with the original. Cloakroom
  doesn't wait for its model to load: until the local service is ready, checks run on the rules only (keys, cards,
  IDs; names and addresses may be missed), noted once per session and logged as a skipped check. A model check that would run past the limit
  stops before it and the output is withheld (since 1.5.0); reading many OCR pages can still
  run past it.
- Prompts can only be blocked, not masked: Gemini keeps the original prompt in the conversation and also sends it
  to the model from places no hook sees (model routing, history compression, loop checks). Pictures in a prompt
  (pasted, or `@image.png`) aren't seen by the prompt hook and go unchecked; text from `@file` is checked.
- Masked output reaches the model as a blocked tool result holding the masked text: Gemini replaces a result only
  through a deny.
- No hook sees `GEMINI.md` and other context files (they go into the system instruction), nor what Gemini's own web
  tools fetch on Google's side.
- With Gemini's AI edit correction turned on (`"disableLLMCorrection": false`; it is off by default), a `replace` that
  doesn't match sends the file and the restored strings to the model to fix the edit.
- If you set up Gemini's usage logging (OpenTelemetry export) with prompt logging, it logs tool arguments after Cloakroom restored
  them.
- The hooks don't run when the extension is off: `gemini -e` naming other extensions (or `none`),
  `/extensions disable cloakroom`, `"hooksConfig": {"enabled": false}`, `/hooks disable`, or an admin policy
  (turning extensions off, or an `allowedExtensions` list, which needs install records Cloakroom doesn't write).
- A missing or broken `cloakroom` program makes tool calls fail closed: they are blocked (the hook exits with code
  2 and a reason, which Gemini treats as a block). Prompts and session starts go on with a warning, so you are never locked out.
- Gemini gives hooks no call id, so the file log of where restored values were written isn't kept for Gemini.
- Live check 2026-10-25 on Gemini CLI 0.65.0 (API key): command output, `read_file` in a trusted folder and MCP
  tool output masked, real values restored in tool input, an interactive session masked, a prompt holding a key
  stopped, and a missing `cloakroom` program blocking the tool call. Gemini refuses to run headless in a folder you
  haven't trusted. The hook answers are also tested against Gemini's JSON shapes in `tests/test_gemini.py`.
- Windows isn't supported yet (`cloakroom install gemini` refuses there).


## Editors

Checked 2026-10-25 against the VS Code extensions of Claude Code (2.1.310), Codex (26.1021, which ships Codex
0.164) and Gemini Code Assist (2.104.0).

- **Claude Code in VS Code:** the extension runs its own copy of Claude Code with your user, project and local
  settings, so the plugin's hooks run as in the terminal. Live check: that copy, started the way the extension
  starts it, masked a fake key and a name in a file's Bash output (all four hooks ran). The JetBrains plugin runs
  `claude` in the IDE's terminal, so nothing changes there.
- **Codex in VS Code:** the extension runs its own Codex (`codex app-server`), which reads `~/.codex/hooks.json`.
  Live check: it listed all four Cloakroom hooks, each "untrusted" until you trust it. Trust them once in the
  `codex` CLI (`/hooks`). A full signed-in session in the extension wasn't run. Every Codex limit above applies,
  the background-output gap included.
- **Gemini Code Assist in VS Code:** its agent mode runs a cut-down Gemini CLI server that loads extensions without
  their hooks and doesn't read hooks from `settings.json` (read from its source). Cloakroom's checks don't run there,
  so nothing is masked. The Gemini CLI in a terminal, with or without the Gemini CLI Companion extension, runs them.
- **Cursor (editor):** checked with Cloakroom (Cursor 3.27.22): all nine hooks fire. Tab completion isn't covered. See [Cursor](#cursor).
- **Antigravity:** it has hooks of its own (`hooks.json` in `~/.gemini/config/` or `.agents/`), but Cloakroom
  doesn't install any, so it doesn't protect you there.
