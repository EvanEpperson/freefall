[CmdletBinding()]
param([switch]$DesktopShortcut)
$ErrorActionPreference = "Stop"
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$repo = (Resolve-Path (Join-Path $here "..\..")).Path
$venv = Join-Path $repo ".venv-ember"
$python = Join-Path $venv "Scripts\python.exe"
$pythonw = Join-Path $venv "Scripts\pythonw.exe"

if (-not (Test-Path $python)) {
    Write-Host "Creating Ember Glass environment in $venv ..."
    $py = Get-Command py -ErrorAction SilentlyContinue
    if ($py) { & $py.Source -3.13 -m venv $venv } else { & python -m venv $venv }
    if ($LASTEXITCODE -ne 0) { throw "Could not create the Python virtual environment." }
    & $python -m pip install --upgrade pip
    if ($LASTEXITCODE -ne 0) { throw "Could not update pip." }
    # Freefall brings the planner, gate and Windows tools; requirements adds Qt and local Whisper.
    & $python -m pip install -e $repo -r (Join-Path $here "requirements.txt")
    if ($LASTEXITCODE -ne 0) { throw "Could not install Ember Glass dependencies." }
}
if (-not (Test-Path $pythonw)) { throw "pythonw.exe was not found in $venv." }

$icon = Join-Path $here "ember_glass\assets\ember.ico"
$shell = New-Object -ComObject WScript.Shell
$startDir = [Environment]::GetFolderPath("Programs")
$linkPath = Join-Path $startDir "Freefall Ember Glass.lnk"
$shortcut = $shell.CreateShortcut($linkPath)
$shortcut.TargetPath = $pythonw
$shortcut.Arguments = "-B -m ember_glass.app"
$shortcut.WorkingDirectory = $here
$shortcut.IconLocation = "$icon,0"
$shortcut.Description = "Freefall Ember Glass - a small Windows desktop companion"
$shortcut.WindowStyle = 7
$shortcut.Save()
Write-Host "Installed Start Menu shortcut: $linkPath"
if ($DesktopShortcut) {
    $desktop = Join-Path ([Environment]::GetFolderPath("Desktop")) "Freefall Ember Glass.lnk"
    $shortcut = $shell.CreateShortcut($desktop)
    $shortcut.TargetPath = $pythonw
    $shortcut.Arguments = "-B -m ember_glass.app"
    $shortcut.WorkingDirectory = $here
    $shortcut.IconLocation = "$icon,0"
    $shortcut.Description = "Freefall Ember Glass - a small Windows desktop companion"
    $shortcut.Save()
    Write-Host "Installed desktop shortcut: $desktop"
}
Write-Host "Start it from the Start Menu or run-ember-glass.cmd in this folder."
