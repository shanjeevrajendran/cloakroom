# Checks for one Windows machine, run in a new process as the test user after bootstrap.ps1 finished.
#   check.ps1 -Version 1.7.0 [-Dir C:\cr]      Dir holds plugin\ (this release's plugin folder)
# Prints one PASS or FAIL line per check to <Dir>\check.txt and exits with the number of FAILs. Made-up data only.
param([string]$Version = '1.7.0', [string]$Dir = 'C:\cr')
$ErrorActionPreference = 'Continue'; $ProgressPreference = 'SilentlyContinue'
$out = Join-Path $Dir 'check.txt'; $script:bad = 0
Set-Content $out "check start $(Get-Date -Format s) user=$env:USERNAME"
function Check([string]$Name, [bool]$Ok, [string]$Seen) {
  if (-not $Ok) { $script:bad++ }
  $word = if ($Ok) { 'PASS' } else { 'FAIL' }
  $short = ($Seen -replace '\s+', ' ').Trim(); if ($short.Length -gt 300) { $short = $short.Substring(0, 300) }
  Add-Content $out "$word  $Name  | $short"
}
# what a new terminal gets: PATH from the registry
$env:Path = [Environment]::GetEnvironmentVariable('Path', 'Machine') + ';' + [Environment]::GetEnvironmentVariable('Path', 'User')
$cr = (Get-Command cloakroom -ErrorAction SilentlyContinue).Source
Check 'cloakroom is on PATH in .local\bin' ("$cr" -like "$env:USERPROFILE\.local\bin\*") "$cr"
$v = (& cloakroom --version 2>&1 | Out-String)
Check "version is $Version" ($v.Trim() -eq "cloakroom $Version") $v
$doc = (& cloakroom doctor 2>&1 | Out-String); $docExit = $LASTEXITCODE
Set-Content (Join-Path $Dir 'doctor.txt') $doc
Check 'doctor exits 0 (full text in doctor.txt)' ($docExit -eq 0) "exit $docExit"
Check 'vault key is in the OS secure store' ($doc -match 'vault key: OS secure store') (($doc -split "`n" | Where-Object { $_ -match 'vault key' }) -join ' ')
$cm = (& cmdkey /list 2>&1 | Out-String)
Check 'Credential Manager holds a cloakroom entry' ($cm -match 'cloakroom') (($cm -split "`n" | Where-Object { $_ -match 'cloakroom' }) -join ' ')
$log = Get-Content (Join-Path $env:USERPROFILE '.cloakroom\bootstrap.log') -Raw -ErrorAction SilentlyContinue
Check 'bootstrap.log says done: full protection' ("$log" -match 'done: full protection') ("$log" -split "`n" | Select-Object -Last 3 | Out-String)
Check 'bootstrap.state is gone' (-not (Test-Path (Join-Path $env:USERPROFILE '.cloakroom\bootstrap.state'))) ''

# --- new in 1.7.0 ---
$env:AI_AGENT = 'claude-code_2-1-358_harness'   # what Claude Code sets; no Claude sign-in is used anywhere here
$cl = Join-Path $env:USERPROFILE '.claude'; $set = Join-Path $cl 'settings.json'
$utf8 = New-Object System.Text.UTF8Encoding $false
New-Item -ItemType Directory -Force $cl | Out-Null
[IO.File]::WriteAllText($set, '{"theme": "dark", "env": {"FOO": "bar"}}', $utf8)
& cloakroom install claude *> (Join-Path $Dir 'install-claude.txt')
$s = Get-Content $set -Raw | ConvertFrom-Json
Check 'install claude turns the @ setting on' ("$($s.env.CLAUDE_CODE_DISABLE_FILE_MENTIONS)" -eq '1') "$($s.env | ConvertTo-Json -Compress)"
Check 'install claude keeps the other settings' ($s.theme -eq 'dark' -and $s.env.FOO -eq 'bar') ''
Check 'install claude made a backup' (Test-Path "$set.cloakroom-backup") ''

# hook events the way Claude Code sends them without Git Bash: JSON on stdin of hook.ps1
$env:CLAUDE_PLUGIN_ROOT = Join-Path $Dir 'plugin'; $OutputEncoding = $utf8
function Hook([string]$Event, $Data) {
  $j = $Data | ConvertTo-Json -Compress -Depth 6
  return ($j | powershell -NoProfile -ExecutionPolicy Bypass -File (Join-Path $env:CLAUDE_PLUGIN_ROOT 'scripts\hook.ps1') $Event 2>&1 | Out-String)
}
$proj = Join-Path $Dir 'proj'; New-Item -ItemType Directory -Force $proj | Out-Null
$mail = 'o.vashti' + '@' + 'quillmere.net'
[IO.File]::WriteAllText((Join-Path $proj 'CLAUDE.md'), "# Notes`nContact $mail`n", $utf8)
$a = Hook 'prompt' @{ session_id = 'gate1'; cwd = $proj; prompt = 'hello there' }
Check 'CLAUDE.md warning names the file, not the value' ($a -match 'CLAUDE\.md' -and $a -notmatch 'vashti') $a
$b = Hook 'prompt' @{ session_id = 'gate1'; cwd = $proj; prompt = 'hello again' }
Check 'the warning comes only once' ($b -notmatch 'CLAUDE\.md') $b
$m = Hook 'post' @{ session_id = 'gate1'; cwd = $proj; tool_name = 'Bash'; tool_input = @{ command = 'type x' }; tool_response = @{ stdout = "mail $mail" } }
Check 'an email in command output is masked' ($m -match 'PII_EMAIL_' -and $m -notmatch 'vashti') $m
# the plugin alone: its first hook turns the @ setting on, in a settings folder of its own here
$env:CLAUDE_CONFIG_DIR = Join-Path $Dir 'plugin-home'; New-Item -ItemType Directory -Force $env:CLAUDE_CONFIG_DIR | Out-Null
$ps = Join-Path $env:CLAUDE_CONFIG_DIR 'settings.json'; [IO.File]::WriteAllText($ps, '{"theme": "dark"}', $utf8)
$null = Hook 'start' @{ session_id = 'gate2'; cwd = $proj; hook_event_name = 'SessionStart'; source = 'startup' }
$n = Hook 'prompt' @{ session_id = 'gate2'; cwd = $proj; prompt = 'hello there' }   # the line about it comes with a message
$t = Get-Content $ps -Raw | ConvertFrom-Json
Check 'the plugin turns the @ setting on by itself and says so' ("$($t.env.CLAUDE_CODE_DISABLE_FILE_MENTIONS)" -eq '1' -and $t.theme -eq 'dark' -and $n -match 'CLAUDE_CODE_DISABLE_FILE_MENTIONS') $n
Remove-Item Env:CLAUDE_CONFIG_DIR
# a private key cut off before its END line; made here, belongs to nothing
$rnd = New-Object byte[] 192; (New-Object Security.Cryptography.RNGCryptoServiceProvider).GetBytes($rnd)
$b64 = [Convert]::ToBase64String($rnd); $rows = @(0..3 | ForEach-Object { $b64.Substring($_ * 64, 64) })
$cut = ('-----BEGIN RSA ' + 'PRIVATE KEY-----') + "`n" + ($rows -join "`n") + "`n"
$keep = $env:CLOAKROOM_MODE, $env:CLOAKROOM_PORT
foreach ($mode in 'full', 'rules') {
  if ($mode -eq 'rules') { $env:CLOAKROOM_MODE = 'rules'; $env:CLOAKROOM_PORT = '1' }  # port 1: not the running service
  $k = Hook 'post' @{ session_id = "gate-$mode"; cwd = $proj; tool_name = 'Bash'; tool_input = @{ command = 'type key' }; tool_response = @{ stdout = $cut } }
  $left = @($rows | Where-Object { $k.Contains($_.Substring(0, 20)) }).Count
  Check "a cut-off private key is masked ($mode)" ($left -eq 0 -and $k -match 'PII_') "$left of 4 key lines readable"
}
$env:CLOAKROOM_MODE, $env:CLOAKROOM_PORT = $keep
# the command itself refuses without a person at a terminal, so this calls the function behind it
$py = Join-Path (& uv tool dir 2>$null | Select-Object -First 1) 'cloakroom\Scripts\python.exe'
if (-not (Test-Path $py)) { $py = Join-Path $env:USERPROFILE 'AppData\Roaming\uv\tools\cloakroom\Scripts\python.exe' }
& $py -c 'from cloakroom import agents; agents.uninstall_claude()' *> (Join-Path $Dir 'uninstall-claude.txt')
$s = Get-Content $set -Raw | ConvertFrom-Json
Check 'uninstall claude takes the setting out again' (-not $s.env.CLAUDE_CODE_DISABLE_FILE_MENTIONS -and $s.env.FOO -eq 'bar') "$($s | ConvertTo-Json -Compress -Depth 4)"
Add-Content $out "check end: $script:bad failed"
exit $script:bad
