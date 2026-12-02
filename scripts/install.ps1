<#
.SYNOPSIS
  Install PLC Command Center (poller + dashboard) on Windows 10/11 or Windows Server.

.DESCRIPTION
  Creates a Python venv, installs requirements.txt, creates .env (asks for the dashboard password),
  creates the database, runs the import check and unit tests, then registers two services that start
  at boot and restart if they stop:
    PLCCC-Poller  app\plccc_poller.py   (reads the PLCs, sends alarms: web push + Telegram)
    PLCCC-Web     app\plccc_web.py      (dashboard on port 8085)
  Service manager: NSSM (https://nssm.cc) when nssm.exe is on PATH or given with -NssmPath (recommended),
  otherwise Windows Task Scheduler (runs as SYSTEM at startup and is re-checked every 5 minutes).
  iMessage is macOS-only, so it is switched off automatically on Windows. Use Web Push and/or Telegram.

  Run from an elevated PowerShell (Run as Administrator):
    powershell -ExecutionPolicy Bypass -File scripts\install.ps1
  Options:
    -NoService            set up venv/.env/database/tests only, register nothing
    -ServiceMode nssm|task|auto (default auto)
    -NssmPath C:\tools\nssm.exe
    -Python "C:\Path\To\python.exe"   (default: the py launcher, newest Python 3)
    -OpenFirewall         allow inbound TCP on the dashboard port (Private/Domain networks only)
    -SkipTests
    -Uninstall            stop and remove the services/tasks (files and data are kept)
#>
[CmdletBinding()]
param(
  [switch]$NoService,
  [ValidateSet('auto', 'nssm', 'task')][string]$ServiceMode = 'auto',
  [string]$NssmPath = '',
  [string]$Python = '',
  [switch]$OpenFirewall,
  [switch]$SkipTests,
  [switch]$Uninstall
)
# Continue (not Stop): Windows PowerShell 5.1 turns any stderr line from python/pip into a fatal error under Stop.
# Every native call checks $LASTEXITCODE instead, and the cmdlets that must not fail use -ErrorAction Stop.
$ErrorActionPreference = 'Continue'
$ProjectDir = Split-Path -Parent $PSScriptRoot
$Venv = Join-Path $ProjectDir 'venv'
$VPY = Join-Path $Venv 'Scripts\python.exe'
$Services = @(
  @{ Name = 'PLCCC-Poller'; Script = 'app\plccc_poller.py'; Log = 'plccc_poller'; Display = 'PLC Command Center - Poller';
     Desc = 'Polls the PLCs and sends alarms (web push, Telegram).' },
  @{ Name = 'PLCCC-Web'; Script = 'app\plccc_web.py'; Log = 'plccc_web'; Display = 'PLC Command Center - Dashboard';
     Desc = 'PLC Command Center web dashboard.' }
)
$Utf8NoBom = New-Object System.Text.UTF8Encoding $false

function Say($m) { Write-Host "==> $m" -ForegroundColor Cyan }
function Warn($m) { Write-Host "!! $m" -ForegroundColor Yellow }
function Fail($m) { Write-Host "!! $m" -ForegroundColor Red; exit 1 }
function Test-Admin {
  $p = New-Object Security.Principal.WindowsPrincipal([Security.Principal.WindowsIdentity]::GetCurrent())
  return $p.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
}
function Find-Nssm {
  if ($NssmPath) { if (Test-Path $NssmPath) { return (Resolve-Path $NssmPath).Path } else { Fail "nssm not found at $NssmPath" } }
  $c = Get-Command nssm.exe -ErrorAction SilentlyContinue
  if ($c) { return $c.Source }
  return $null
}
function Get-EnvValue($key) {
  $f = Join-Path $ProjectDir '.env'
  if (-not (Test-Path $f)) { return '' }
  $line = Get-Content $f | Where-Object { $_ -match "^\s*(export\s+)?$key=" } | Select-Object -Last 1
  if (-not $line) { return '' }
  return ($line -replace "^\s*(export\s+)?$key=", '').Trim().Trim('"').Trim("'")
}
function Remove-PlcccServices($nssm) {
  foreach ($s in $Services) {
    $svc = Get-Service -Name $s.Name -ErrorAction SilentlyContinue
    if ($svc) {
      Say "Removing service $($s.Name)"
      if ($svc.Status -ne 'Stopped') { Stop-Service -Name $s.Name -Force -ErrorAction SilentlyContinue; Start-Sleep -Seconds 2 }
      if ($nssm) { & $nssm remove $s.Name confirm | Out-Null } else { & sc.exe delete $s.Name | Out-Null }
    }
    $t = Get-ScheduledTask -TaskName $s.Name -ErrorAction SilentlyContinue
    if ($t) {
      Say "Removing scheduled task $($s.Name)"
      Stop-ScheduledTask -TaskName $s.Name -ErrorAction SilentlyContinue
      Unregister-ScheduledTask -TaskName $s.Name -Confirm:$false
    }
  }
  # a task-started python keeps running after the task is removed: stop ours
  Get-CimInstance Win32_Process -Filter "Name='python.exe'" -ErrorAction SilentlyContinue |
    Where-Object { $_.CommandLine -and $_.CommandLine -like "*$ProjectDir*" -and ($_.CommandLine -like '*plccc_poller.py*' -or $_.CommandLine -like '*plccc_web.py*') } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
}

Say "Project: $ProjectDir"
$needAdmin = $Uninstall -or -not $NoService
if ($needAdmin -and -not (Test-Admin)) { Fail 'Run this from PowerShell opened with "Run as Administrator" (or use -NoService).' }

if ($Uninstall) {
  Remove-PlcccServices (Find-Nssm)
  Say 'Services removed. Your data (data\), .env and logs are untouched.'
  exit 0
}

# ── 1. Python + venv ─────────────────────────────────────────────────────────
if (-not (Test-Path $VPY)) {
  $base = $null
  if ($Python) { $base = @($Python) }
  elseif (Get-Command py.exe -ErrorAction SilentlyContinue) { $base = @('py.exe', '-3') }
  elseif (Get-Command python.exe -ErrorAction SilentlyContinue) { $base = @('python.exe') }
  else { Fail 'Python 3.9+ not found. Install it from https://www.python.org/downloads/windows/ (tick "Add python.exe to PATH" and the py launcher), then re-run.' }
  $exe = $base[0]; $pre = @(); if ($base.Count -gt 1) { $pre = $base[1..($base.Count - 1)] }
  $ver = & $exe @pre -c "import sys; print('%d.%d' % sys.version_info[:2])"
  if ($LASTEXITCODE -ne 0 -or -not $ver) { Fail "Could not run Python ($($base -join ' ')). The Microsoft Store alias does not count: install Python from python.org." }
  $mj, $mn = $ver.Split('.') | ForEach-Object { [int]$_ }
  if ($mj -lt 3 -or ($mj -eq 3 -and $mn -lt 9)) { Fail "Python $ver is too old (need 3.9+; 3.12 recommended)." }
  Say "Creating venv with Python $ver"
  & $exe @pre -m venv $Venv
  if ($LASTEXITCODE -ne 0) { Fail 'venv creation failed' }
}
Say 'Installing requirements (first run takes a few minutes)'
& $VPY -m pip install -q --upgrade pip
& $VPY -m pip install -q -r (Join-Path $ProjectDir 'requirements.txt')
if ($LASTEXITCODE -ne 0) { Fail 'pip install failed (see the messages above)' }

# ── 2. .env, data, database ──────────────────────────────────────────────────
New-Item -ItemType Directory -Force -Path (Join-Path $ProjectDir 'data'), (Join-Path $ProjectDir 'logs') | Out-Null
$envFile = Join-Path $ProjectDir '.env'
if (-not (Test-Path $envFile)) {
  Copy-Item (Join-Path $ProjectDir '.env.example') $envFile -ErrorAction Stop
  Say 'Created .env from .env.example'
}
$pw = Get-EnvValue 'DASHBOARD_PASSWORD'
if (-not $pw -or $pw -like '*replace-with*') {
  Say 'Choose a dashboard password (needed to change settings and to turn on push alerts).'
  while ($true) {
    $s1 = Read-Host '    Password' -AsSecureString; $s2 = Read-Host '    Again   ' -AsSecureString
    $p1 = [Runtime.InteropServices.Marshal]::PtrToStringBSTR([Runtime.InteropServices.Marshal]::SecureStringToBSTR($s1))
    $p2 = [Runtime.InteropServices.Marshal]::PtrToStringBSTR([Runtime.InteropServices.Marshal]::SecureStringToBSTR($s2))
    if ($p1.Contains("'")) { Write-Host "    Please don't use the ' character - try again."; continue }
    if ($p1 -and $p1 -eq $p2) { break }
    Write-Host "    Passwords were empty or didn't match - try again."
  }
  $lines = @(Get-Content $envFile | Where-Object { $_ -notmatch '^\s*(export\s+)?DASHBOARD_PASSWORD=' })
  $lines += "DASHBOARD_PASSWORD='$p1'"
  [IO.File]::WriteAllLines($envFile, $lines, $Utf8NoBom)
  Remove-Variable p1, p2, s1, s2
  Say 'Saved to .env'
}
if ((Get-EnvValue 'PLCCC_DRY_RUN') -eq '1') { Fail '.env has PLCCC_DRY_RUN=1 - the service would NOT send alarms. Remove that line first.' }
# .env holds secrets: only Administrators, SYSTEM (the services) and you may read it
& icacls.exe $envFile /inheritance:r /grant:r "*S-1-5-32-544:(F)" "*S-1-5-18:(R)" "$($env:USERDOMAIN)\$($env:USERNAME):(M)" | Out-Null
$cfg = Join-Path $ProjectDir 'data\pump_config.json'
if (-not (Test-Path $cfg)) { Copy-Item (Join-Path $ProjectDir 'data\pump_config.example.json') $cfg }
$env:PYTHONPATH = "$ProjectDir\app;$ProjectDir"
if (-not (Test-Path (Join-Path $ProjectDir 'data\pump_data.db'))) {
  Say 'Fresh install: creating an empty database (add your PLCs on the dashboard''s Devices tab)'
  Push-Location $ProjectDir; & $VPY -c 'from plccc import web; web.init_db()'; Pop-Location
  if ($LASTEXITCODE -ne 0) { Fail 'database creation failed' }
}

# ── 3. import check + unit tests (temp DB, dry-run: nothing is sent) ─────────
& $VPY (Join-Path $ProjectDir 'scripts\check_imports.py')
if ($LASTEXITCODE -ne 0) { Fail 'import check failed' }
if (-not $SkipTests) {
  Say 'Unit tests'
  Push-Location $ProjectDir
  $out = & $VPY -m unittest discover -s tests -t . 2>&1
  $code = $LASTEXITCODE
  Pop-Location
  if ($code -ne 0) {
    $out | Select-Object -Last 40 | Out-Host
    Warn 'Some unit tests failed (see above). The suite is developed on macOS/Linux, so a Windows-only test quirk is possible.'
    $ans = Read-Host '    Install anyway? (y/N)'
    if ($ans -notmatch '^[yY]') { Fail 'Not installing. Re-run with -SkipTests to skip the tests.' }
  }
  $out | Select-Object -Last 3 | Out-Host
}

if ($NoService) { Say 'Set up only (no services). Start by hand: venv\Scripts\python.exe app\plccc_web.py  and  app\plccc_poller.py'; exit 0 }

# ── 4. services ──────────────────────────────────────────────────────────────
$port = Get-EnvValue 'DASHBOARD_PORT'; if (-not $port) { $port = '8085' }
$nssm = Find-Nssm
if ($ServiceMode -eq 'nssm' -and -not $nssm) { Fail 'NSSM requested but nssm.exe not found. Download it from https://nssm.cc and pass -NssmPath.' }
$mode = if ($ServiceMode -eq 'auto') { if ($nssm) { 'nssm' } else { 'task' } } else { $ServiceMode }
Remove-PlcccServices $nssm
$logs = Join-Path $ProjectDir 'logs'
foreach ($s in $Services) {
  # relative paths (the working directory is the project) so a folder name with spaces needs no quoting
  $svcArgs = "-u $($s.Script) --log-file logs\$($s.Log).log"
  if ($mode -eq 'nssm') {
    Say "Installing service $($s.Name) (NSSM)"
    & $nssm install $s.Name $VPY | Out-Null
    & $nssm set $s.Name AppParameters $svcArgs | Out-Null
    & $nssm set $s.Name AppDirectory $ProjectDir | Out-Null
    & $nssm set $s.Name DisplayName $s.Display | Out-Null
    & $nssm set $s.Name Description $s.Desc | Out-Null
    & $nssm set $s.Name Start SERVICE_AUTO_START | Out-Null
    & $nssm set $s.Name AppExit Default Restart | Out-Null
    & $nssm set $s.Name AppRestartDelay 10000 | Out-Null
    & $nssm set $s.Name AppStopMethodConsole 20000 | Out-Null
    & $nssm set $s.Name AppStdout (Join-Path $logs ($s.Log + '.stdout.log')) | Out-Null
    & $nssm set $s.Name AppStderr (Join-Path $logs ($s.Log + '.error.log')) | Out-Null
    & $nssm set $s.Name AppEnvironmentExtra "PYTHONUNBUFFERED=1" | Out-Null
    & $nssm start $s.Name | Out-Null
  } else {
    Say "Registering scheduled task $($s.Name) (runs as SYSTEM at startup)"
    $action = New-ScheduledTaskAction -Execute $VPY -Argument $svcArgs -WorkingDirectory $ProjectDir
    $t1 = New-ScheduledTaskTrigger -AtStartup
    # re-check every 5 minutes: if the process died, Task Scheduler starts it again (IgnoreNew = never two copies)
    $t2 = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) -RepetitionInterval (New-TimeSpan -Minutes 5)
    $set = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable `
      -MultipleInstances IgnoreNew -ExecutionTimeLimit ([TimeSpan]::Zero) -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1)
    $principal = New-ScheduledTaskPrincipal -UserId 'SYSTEM' -LogonType ServiceAccount -RunLevel Highest
    Register-ScheduledTask -TaskName $s.Name -Description $s.Desc -Action $action -Trigger @($t1, $t2) -Settings $set -Principal $principal -ErrorAction Stop | Out-Null
    Start-ScheduledTask -TaskName $s.Name
  }
}
if ($OpenFirewall) {
  $rule = "PLC Command Center (TCP $port)"
  if (-not (Get-NetFirewallRule -DisplayName $rule -ErrorAction SilentlyContinue)) {
    New-NetFirewallRule -DisplayName $rule -Direction Inbound -Protocol TCP -LocalPort $port -Action Allow -Profile Private, Domain | Out-Null
    Say "Firewall: allowed inbound TCP $port on Private/Domain networks"
  }
}

# ── 5. verify ────────────────────────────────────────────────────────────────
Say "Verifying (up to 120 s): dashboard on :$port and poller heartbeat"
$ok = $false; $last = ''
for ($i = 0; $i -lt 24; $i++) {
  Start-Sleep -Seconds 5
  try {
    $h = Invoke-RestMethod -Uri "http://127.0.0.1:$port/healthz" -TimeoutSec 5
    $last = ($h | ConvertTo-Json -Compress)
    if ($h.ok -and $h.poller_alive) { $ok = $true; break }
  } catch { $last = $_.Exception.Message }
}
if ($ok) {
  Say "PLC Command Center is running: http://$($env:COMPUTERNAME):$port   ($mode)"
  Write-Host '    Logs:      ' (Join-Path $logs 'plccc_poller.log')
  Write-Host '    Next:      put HTTPS in front (Cloudflare tunnel, docs\SETUP.md) - push alerts need https.'
  Write-Host '    Then open the https address on your phone > Settings > Push notifications > Turn on alerts.'
} else {
  Warn "Verification failed (last /healthz answer: $last)"
  Warn "Check $logs\plccc_poller.error.log and $logs\plccc_web.error.log"
  exit 1
}
