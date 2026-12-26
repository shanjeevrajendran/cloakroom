# Runs as the normal test user, with that user's profile loaded (prepare.ps1 starts it). Writes C:\cr\status.txt.
param([string]$Scenario = 'none')
$ErrorActionPreference = 'Continue'; $ProgressPreference = 'SilentlyContinue'
$sc = $Scenario; $ver = '1.7.0'; $old = '1.6.2'
$out = 'C:\cr\status.txt'
function S($m) { Add-Content $out ("{0} {1}" -f (Get-Date -Format s), $m) }
function New-Path { $env:Path = [Environment]::GetEnvironmentVariable('Path', 'Machine') + ';' + [Environment]::GetEnvironmentVariable('Path', 'User') }
$log = Join-Path $env:USERPROFILE '.cloakroom\bootstrap.log'
$boot = 'C:\cr\plugin\scripts\bootstrap.ps1'
function Wait-Log([string]$Good, [string]$Fail, [int]$Minutes) {  # full, failed or timeout
  $end = (Get-Date).AddMinutes($Minutes)
  while ((Get-Date) -lt $end) {
    Start-Sleep 10
    $t = if (Test-Path $log) { Get-Content $log -Raw } else { '' }
    if ("$t" -match $Good) { return 'done' }
    if ("$t" -match $Fail) { return 'failed' }
  }
  return 'timeout'
}
# this process may have got the administrator's variables: keep what a new Windows sets for a user, drop the rest
$keep = 'ALLUSERSPROFILE', 'APPDATA', 'CommonProgramFiles', 'CommonProgramFiles(x86)', 'CommonProgramW6432', 'COMPUTERNAME', 'ComSpec', 'DriverData',
  'HOMEDRIVE', 'HOMEPATH', 'LOCALAPPDATA', 'LOGONSERVER', 'NUMBER_OF_PROCESSORS', 'OS', 'Path', 'PATHEXT', 'PROCESSOR_ARCHITECTURE', 'PROCESSOR_IDENTIFIER',
  'PROCESSOR_LEVEL', 'PROCESSOR_REVISION', 'ProgramData', 'ProgramFiles', 'ProgramFiles(x86)', 'ProgramW6432', 'PSModulePath', 'PUBLIC', 'SystemDrive',
  'SystemRoot', 'TEMP', 'TMP', 'USERDOMAIN', 'USERNAME', 'USERPROFILE', 'windir'
Get-ChildItem Env: | Where-Object { $keep -notcontains $_.Name } | ForEach-Object { Remove-Item "Env:$($_.Name)" -ErrorAction SilentlyContinue }
foreach ($n in @([Environment]::GetEnvironmentVariables('User').Keys)) { if ('Path', 'TEMP', 'TMP' -notcontains $n) { [Environment]::SetEnvironmentVariable($n, $null, 'User') } }
$apps = Join-Path $env:LOCALAPPDATA 'Microsoft\WindowsApps'
[Environment]::SetEnvironmentVariable('Path', $apps, 'User'); New-Path
$env:TEMP = $env:TMP = Join-Path $env:LOCALAPPDATA 'Temp'; New-Item -ItemType Directory -Force $env:TEMP | Out-Null

S "start as $env:USERNAME, profile $env:USERPROFILE, scenario $sc"
$left = @()
if ($env:USERNAME -ne 'crtest' -or $env:USERPROFILE -notlike '*\crtest*') { $left += 'not the test user' }
if (([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) { $left += 'administrator' }
foreach ($n in 'python', 'python3', 'py', 'uv', 'uvx', 'pipx', 'pip', 'conda', 'cloakroom', 'bash', 'git') {
  $c = (Get-Command $n -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1).Source
  if ($c -and $c -notlike "$apps\*") { $left += $c }   # (Windows' own "get Python from the Store" stubs are there)
}
foreach ($n in 'vcruntime140.dll', 'vcruntime140_1.dll', 'msvcp140.dll') {
  foreach ($d in @($env:Path -split ';' | Where-Object { $_ })) { if (Test-Path (Join-Path $d $n)) { $left += (Join-Path $d $n) } }
}
foreach ($k in 'HKLM:\SOFTWARE\Python', 'HKCU:\SOFTWARE\Python') { if (Test-Path $k) { $left += $k } }
foreach ($d in '.local', '.cargo', '.cloakroom', '.claude') { if (Test-Path (Join-Path $env:USERPROFILE $d)) { $left += "~\$d" } }
if ($left.Count) { S "clean: NO, still here: $($left -join ', ')"; S 'ALLDONE'; exit 1 }
S 'clean: yes'
if ($sc -eq 'py') {
  $p = Start-Process 'C:\cr\python-installer.exe' -ArgumentList '/quiet InstallAllUsers=0 InstallLauncherAllUsers=0 PrependPath=1 Include_launcher=1' -PassThru   # (the launcher for all users asks for an administrator)
  $null = $p.Handle
  if (-not $p.WaitForExit(600000)) { S 'the Python installer did not finish in 10 minutes'; S 'ALLDONE'; exit 1 }
  New-Path; S "python installer exit $($p.ExitCode): $(& python --version 2>&1)"
}
if ($sc -eq 'uv') {
  powershell -NoProfile -ExecutionPolicy Bypass -c "irm https://astral.sh/uv/install.ps1 | iex" 2>&1 | Out-Null
  New-Path; S "uv: $(& uv --version 2>&1)"
}
$whl = "file:///C:/cr/cloakroom-$ver-py3-none-any.whl"
$env:CLOAKROOM_SPEC_RULES = "cloakroom @ $whl"
$env:CLOAKROOM_SPEC_FULL = "cloakroom[model,torch,ocr] @ $whl"
$env:CLOAKROOM_SPEC_NO_OCR = "cloakroom[model,torch] @ $whl"
# never -Wait on bootstrap.ps1: it starts `cloakroom serve`, which doesn't exit
Start-Process powershell -ArgumentList "-NoProfile -ExecutionPolicy Bypass -File $boot" -WindowStyle Hidden
S "first install: $(Wait-Log 'done: full protection' 'stage [12] failed|install failed' 45)"
Start-Process powershell -ArgumentList "-NoProfile -ExecutionPolicy Bypass -File C:\cr\check.ps1 -Version $ver" -Wait -WindowStyle Hidden
S 'checks finished (check.txt)'

if ($sc -eq 'uv') {  # people who have the last release: what an upgrade does, with and without the new release on PyPI
  New-Path; $H = Join-Path $env:USERPROFILE '.cloakroom'
  function Old-Install {
    Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -match 'cloakroom.*\sserve"?\s*$' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }
    Start-Sleep 5
    & uv tool uninstall cloakroom 2>&1 | Out-Null
    & uv tool install --python 3.12 --with msvc-runtime "cloakroom[model,torch,ocr]==$old" 2>&1 | Out-Null
    Remove-Item -Force $log, (Join-Path $H 'bootstrap.state'), (Join-Path $H 'bootstrap.reason') -ErrorAction SilentlyContinue
    [IO.File]::WriteAllText((Join-Path $H 'upgrade.stamp'), $old)
    S "old version in place: $(& cloakroom --version 2>&1)"
  }
  Old-Install
  # a version PyPI doesn't have stands in for "the plugin is out, the release isn't"
  $env:CLOAKROOM_SPEC_UPGRADE = 'cloakroom[model,torch,ocr]==999.0.0'
  Start-Process powershell -ArgumentList "-NoProfile -ExecutionPolicy Bypass -File $boot -Upgrade" -WindowStyle Hidden
  S "upgrade, release missing on PyPI: $(Wait-Log 'done:' 'upgrade to .* failed|upgrade failed|upgrade postponed' 10)"
  $left = (& cloakroom --version 2>&1 | Out-String).Trim(); S "program left afterwards: $left"
  Old-Install
  $env:CLOAKROOM_SPEC_UPGRADE = "cloakroom[model,torch,ocr] @ $whl"
  Start-Process powershell -ArgumentList "-NoProfile -ExecutionPolicy Bypass -File $boot -Upgrade" -WindowStyle Hidden
  S "upgrade $old to ${ver}: $(Wait-Log 'done:' 'upgrade to .* failed|upgrade failed|upgrade postponed' 20)"
  S "program now: $((& cloakroom --version 2>&1 | Out-String).Trim())"
  $global:LASTEXITCODE = 99
  & cloakroom doctor *> C:\cr\doctor-after-upgrade.txt; S "doctor after the upgrade: exit $LASTEXITCODE"
}
S 'ALLDONE'
