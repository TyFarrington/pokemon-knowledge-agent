# Installer acceptance check. Run in the Windows account you are testing, after
# installing Pokebot and opening it once. Read-only: it prints names, counts and paths, never a
# secret, and changes nothing.
#
#   powershell -ExecutionPolicy Bypass -File acceptance-check.ps1            # app closed
#   powershell -ExecutionPolicy Bypass -File acceptance-check.ps1 -Running   # app open: also network
param([switch]$Running)

$ErrorActionPreference = "Stop"
$fail = 0
function Check($ok, $what) {
  if ($ok) { Write-Host "PASS  $what" } else { Write-Host "FAIL  $what" -ForegroundColor Red; $script:fail++ }
}

$install = Join-Path $env:LOCALAPPDATA "Pokebot"
$data = Join-Path $env:APPDATA "Pokebot"
$app = Get-ChildItem $install -Directory -Filter "app-*" -ErrorAction SilentlyContinue | Sort-Object Name | Select-Object -Last 1
Write-Host "User: $env:USERNAME   Install: $install   Data: $data"

# 1. Installed per user, in this account's own folders.
Check ($null -ne $app) "installed under this user's LocalAppData ($($app.Name))"
Check (Test-Path (Join-Path $data "user.db")) "user.db created under this user's AppData"
$startMenu = Get-ChildItem (Join-Path $env:APPDATA "Microsoft\Windows\Start Menu\Programs") -Recurse -Filter "Pokebot.lnk" -ErrorAction SilentlyContinue
Check ($startMenu.Count -ge 1) "Start Menu shortcut ($($startMenu.FullName -join ', '))"
$desktop = [Environment]::GetFolderPath("Desktop")
Check (Test-Path (Join-Path $desktop "Pokebot.lnk")) "desktop shortcut in $desktop"

# 2. No credentials unless this user saved some (target names only).
$targets = (cmdkey /list) -match "pokemon-knowledge-agent" | ForEach-Object { ($_ -split "target=")[-1] }
Write-Host "      Pokebot credential entries for this user: $(if ($targets) { $targets -join ', ' } else { 'none' })"

# 3. The bundled Python runs on its own and reads this user's user.db (no Python install needed).
$py = Join-Path $app.FullName "resources\python\python.exe"
$query = @"
import sqlite3, sys
c = sqlite3.connect('file:' + sys.argv[1] + '?mode=ro', uri=True)
print('schema', c.execute('select version_num from alembic_version').fetchone()[0])
print('conversations', c.execute('select count(*) from conversations').fetchone()[0])
"@
$out = & $py -I -c $query (Join-Path $data "user.db")
Check ($LASTEXITCODE -eq 0) "bundled Python runs without any Python install: $($out -join '; ')"

# 4. No other account on this PC (for example the developer's) is named in the install or the data.
# Third-party binaries carry their own build machines' paths (runneradmin...); those aren't people here.
$skip = @($env:USERNAME, "Public", "Default", "Default User", "All Users")
$others = Get-ChildItem "$env:SystemDrive\Users" -Directory -Force -ErrorAction SilentlyContinue |
  Where-Object { $_.Name -notin $skip } | ForEach-Object { $_.Name }
$hits = @()
foreach ($root in @($install, $data)) {
  Get-ChildItem $root -Recurse -File -ErrorAction SilentlyContinue | Where-Object { $_.Length -lt 600MB } | ForEach-Object {
    try { $text = [IO.File]::ReadAllText($_.FullName, [Text.Encoding]::GetEncoding(28591)) } catch { return }  # open by the app
    foreach ($name in $others) {
      if ($text -match "(?i)Users[\/]+$([regex]::Escape($name))") { $hits += "$name in $($_.FullName)" }
    }
  }
}
Check ($hits.Count -eq 0) "no other account on this PC ($($others -join ', ')) named in install or data$(if ($hits) { ': ' + (($hits | Select-Object -First 5) -join '; ') })"

# 5. While the app is open: what it connects to (loopback is the app talking to itself).
if ($Running) {
  $procs = Get-Process pokebot, python -ErrorAction SilentlyContinue | Where-Object { $_.Path -like "$install*" }
  Check ($procs.Count -ge 2) "app and its backend are running from the install folder ($($procs.Count) processes)"
  $remote = Get-NetTCPConnection -State Established -ErrorAction SilentlyContinue |
    Where-Object { $_.OwningProcess -in $procs.Id -and $_.RemoteAddress -notin "127.0.0.1", "::1" }
  Write-Host "      external connections: $(if ($remote) { ($remote | ForEach-Object { "$($_.RemoteAddress):$($_.RemotePort)" } | Sort-Object -Unique) -join ', ' } else { 'none' })"
}

Write-Host ""
if ($fail) { Write-Host "$fail check(s) failed" -ForegroundColor Red; exit 1 } else { Write-Host "All checks passed" }
