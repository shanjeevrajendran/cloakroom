# Runs as the machine's administrator: takes Python, uv and the Visual C++ runtime away, makes a normal user, starts
# inner.ps1 as that user and waits for it. Fails if anything is left that a clean Windows doesn't have.
param([ValidateSet('none', 'py', 'uv')][string]$Scenario = 'none', [int]$Minutes = 95)
$ErrorActionPreference = 'Stop'; $ProgressPreference = 'SilentlyContinue'
$started = Get-Date
function Say($m) { Write-Host ("{0} {1}" -f (Get-Date -Format HH:mm:ss), $m) }

# --- 1. the Visual C++ runtime: uninstalled, and what stays in the system folders renamed ---
$keys = 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\*', 'HKLM:\SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall\*'
foreach ($p in @(Get-ItemProperty $keys -ErrorAction SilentlyContinue | Where-Object { $_.DisplayName -like 'Microsoft Visual C++*Redistributable*' -and $_.QuietUninstallString })) {
  Say "uninstalling $($p.DisplayName)"
  $r = Start-Process cmd.exe -ArgumentList "/c `"$($p.QuietUninstallString) /norestart`"" -Wait -PassThru -WindowStyle Hidden
  Say "  exit $($r.ExitCode)"
}
$dlls = '^(vcruntime140|msvcp140|concrt140|vccorlib140|vcomp140).*\.dll$'   # (the _clr0400 ones stay: they belong to .NET, which every Windows has)
foreach ($folder in "$env:SystemRoot\System32", "$env:SystemRoot\SysWOW64") {
  foreach ($f in @(Get-ChildItem $folder -File | Where-Object { $_.Name -match $dlls -and $_.Name -notlike '*_clr0400*' })) {
    & takeown.exe /f $f.FullName /a | Out-Null
    & icacls.exe $f.FullName /grant '*S-1-5-32-544:F' | Out-Null
    Rename-Item $f.FullName "$($f.Name).taken-away"
    Say "renamed $($f.FullName)"
  }
}

# --- 2. Python, uv, pipx, conda: off the disk's usual places and out of the registry ---
foreach ($d in 'C:\hostedtoolcache\windows\Python', 'C:\hostedtoolcache\windows\PyPy', 'C:\Miniconda', 'C:\Program Files (x86)\pipx', 'C:\Program Files (x86)\pipx_bin', "$env:SystemRoot\py.exe", "$env:SystemRoot\pyw.exe") {
  if (Test-Path $d) { Rename-Item $d ((Split-Path $d -Leaf) + '.taken-away'); Say "renamed $d" }
}
# Linux's bash launcher (a new Windows has it only after WSL is set up), and the tool folders GitHub gives every new user
foreach ($n in 'bash.exe', 'wsl.exe') {
  $f = "$env:SystemRoot\System32\$n"
  if (Test-Path $f) {
    & takeown.exe /f $f /a | Out-Null; & icacls.exe $f /grant '*S-1-5-32-544:F' | Out-Null
    Rename-Item $f "$n.taken-away"; Say "renamed $f"
  }
}
foreach ($d in @(Get-ChildItem 'C:\Users\Default' -Directory -Force | Where-Object { $_.Name -like '.*' })) { Remove-Item -Recurse -Force $d.FullName; Say "removed $($d.FullName)" }
foreach ($k in 'HKLM:\SOFTWARE\Python', 'HKLM:\SOFTWARE\WOW6432Node\Python') {
  if (Test-Path $k) { Remove-Item -Recurse -Force $k; Say "removed $k" }
}

# --- 3. the machine's variables and PATH as a new Windows has them ---
$keep = 'ComSpec', 'DriverData', 'NUMBER_OF_PROCESSORS', 'OS', 'Path', 'PATHEXT', 'PROCESSOR_ARCHITECTURE', 'PROCESSOR_IDENTIFIER', 'PROCESSOR_LEVEL', 'PROCESSOR_REVISION', 'PSModulePath', 'TEMP', 'TMP', 'USERNAME', 'windir'
foreach ($n in @([Environment]::GetEnvironmentVariables('Machine').Keys)) {
  if ($keep -notcontains $n) { [Environment]::SetEnvironmentVariable($n, $null, 'Machine') }
}
$w = $env:SystemRoot
[Environment]::SetEnvironmentVariable('Path', "$w\system32;$w;$w\System32\Wbem;$w\System32\WindowsPowerShell\v1.0\;$w\System32\OpenSSH\", 'Machine')
[Environment]::SetEnvironmentVariable('PSModulePath', "$env:ProgramFiles\WindowsPowerShell\Modules;$w\system32\WindowsPowerShell\v1.0\Modules", 'Machine')

# --- 4. a normal user; the password lives in this process only ---
$raw = New-Object byte[] 24; (New-Object Security.Cryptography.RNGCryptoServiceProvider).GetBytes($raw)
$pw = ConvertTo-SecureString ('aA1!' + [Convert]::ToBase64String($raw)) -AsPlainText -Force
New-LocalUser -Name crtest -Password $pw -PasswordNeverExpires | Out-Null
Add-LocalGroupMember -SID 'S-1-5-32-545' -Member crtest -ErrorAction SilentlyContinue   # Users
if (@(Get-LocalGroupMember -SID 'S-1-5-32-544' | Where-Object { $_.Name -like '*\crtest' }).Count) { throw 'crtest is an administrator' }
if ($Scenario -eq 'py') {  # python.org's installer refuses here (1603: this machine had the same Python before), so its files are put in place by hand
  $src = Get-ChildItem 'C:\hostedtoolcache\windows\Python.taken-away' -Directory | Where-Object { $_.Name -like '3.12.*' } | Select-Object -First 1
  $dst = "$env:ProgramFiles\Python312"
  Copy-Item -Recurse (Join-Path $src.FullName 'x64') $dst -Exclude 'python3.exe'   # (a link to the old place)
  Remove-Item -Recurse -Force "$dst\Scripts\*"   # GitHub's copy also has pipx and links to the old place; python.org's has only pip
  & "$dst\python.exe" -m pip uninstall -y pipx 2>&1 | Out-Null
  $global:LASTEXITCODE = 0
  [Environment]::SetEnvironmentVariable('Path', "$dst\Scripts\;$dst\;" + [Environment]::GetEnvironmentVariable('Path', 'Machine'), 'Machine')
  Say "python in place: $(& "$dst\python.exe" --version)"
}
& icacls.exe C:\cr /grant 'crtest:(OI)(CI)M' | Out-Null
& icacls.exe 'C:\cr\*' /reset /T /C /Q | Out-Null   # files take the folder's rights (Python's build leaves the wheel private to the builder)
Set-Service seclogon -StartupType Manual; Start-Service seclogon   # starting a program as another user needs it

# --- 5. run the test as that user, and wait ---
$cred = New-Object System.Management.Automation.PSCredential('.\crtest', $pw)
$a = "-NoProfile -ExecutionPolicy Bypass -File C:\cr\inner.ps1 -Scenario $Scenario"
$p = Start-Process powershell.exe -Credential $cred -LoadUserProfile -WorkingDirectory C:\cr -ArgumentList $a -WindowStyle Hidden -PassThru
Say "started as crtest, process $($p.Id)"
$status = 'C:\cr\status.txt'; $seen = 0; $done = $false
while (-not $done -and ((Get-Date) - $started).TotalMinutes -lt $Minutes) {
  Start-Sleep 15
  $lines = @(if (Test-Path $status) { Get-Content $status })
  for (; $seen -lt $lines.Count; $seen++) { Write-Host $lines[$seen] }
  $done = @($lines | Where-Object { $_ -match ' ALLDONE$' }).Count -gt 0
  if (-not $done -and $p.HasExited -and -not (Get-Process -Id $p.Id -ErrorAction SilentlyContinue)) {
    Start-Sleep 5; $lines = @(if (Test-Path $status) { Get-Content $status }); $done = @($lines | Where-Object { $_ -match ' ALLDONE$' }).Count -gt 0
    break
  }
}

# --- 6. the verdict: every line that must be there is there, and no check failed ---
$bad = @()
$st = @(if (Test-Path $status) { Get-Content $status }) -join "`n"
$ck = @(if (Test-Path C:\cr\check.txt) { Get-Content C:\cr\check.txt }) -join "`n"
if (-not $done) { $bad += 'the test did not reach its end' }
if ($st -notmatch 'clean: yes') { $bad += 'the machine was not clean' }
if ($st -notmatch 'first install: done') { $bad += 'the first install did not finish with full protection' }
if ($ck -notmatch '(?m)^check end: 0 failed') { $bad += 'the checks did not all pass' }
if ($Scenario -eq 'uv' -and $st -notmatch 'upgrade 1\.6\.2 to 1\.7\.0: done') { $bad += 'the upgrade from 1.6.2 did not finish' }
if ($Scenario -eq 'uv' -and $st -notmatch 'program now: cloakroom 1\.7\.0') { $bad += 'the upgrade did not leave 1.7.0' }
if ($Scenario -eq 'uv' -and $st -notmatch 'doctor after the upgrade: exit 0') { $bad += 'doctor failed after the upgrade' }
$ck -split "`n" | Where-Object { $_ -match '^FAIL' } | ForEach-Object { Write-Host $_ }
if ($bad.Count) { $bad | ForEach-Object { Write-Host "RESULT ${Scenario}: FAIL, $_" }; exit 1 }
Write-Host "RESULT ${Scenario}: PASS on a cleaned GitHub machine"
exit 0
