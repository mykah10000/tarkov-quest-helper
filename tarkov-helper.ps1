<#
.SYNOPSIS
  Start Tarkov Quest Helper. Sets up the Python environment on first run.

.EXAMPLE
  .\tarkov-helper.ps1              # start the app (no console window)
  .\tarkov-helper.ps1 -Shortcut    # also put a "Tarkov Quest Helper" shortcut on your desktop
  .\tarkov-helper.ps1 -Setup       # reinstall / update dependencies, then start
  .\tarkov-helper.ps1 -Console     # run attached to this console (see errors, Ctrl+C to quit)
#>
param(
    [switch]$Setup,
    [switch]$Shortcut,
    [switch]$Console
)
$ErrorActionPreference = "Stop"
$root = $PSScriptRoot
$venvPy = Join-Path $root ".venv\Scripts\python.exe"
$guiExe = Join-Path $root ".venv\Scripts\tarkov-helper-gui.exe"

function Find-Python {
    foreach ($v in "3.13", "3.12", "3.11") {
        try { & py "-$v" -c "import sys" 2>$null; if ($LASTEXITCODE -eq 0) { return @("py", "-$v") } } catch {}
    }
    if (Get-Command python -ErrorAction SilentlyContinue) { return @("python") }
    throw "Python 3.11-3.13 not found. Install Python 3.13 from https://www.python.org/downloads/ and run this again."
}

if (-not (Test-Path $venvPy)) {
    Write-Host "First run: creating the Python environment (takes a minute)..."
    $py = Find-Python
    & $py[0] $py[1..($py.Length - 1)] -m venv (Join-Path $root ".venv")
    $Setup = $true
}
if ($Setup -or -not (Test-Path $guiExe)) {
    Write-Host "Installing dependencies..."
    & $venvPy -m pip install --upgrade pip --quiet
    & $venvPy -m pip install -e $root --quiet
    if ($LASTEXITCODE -ne 0) { throw "pip install failed" }
}

if ($Shortcut) {
    $desktop = [Environment]::GetFolderPath("Desktop")
    $lnk = (New-Object -ComObject WScript.Shell).CreateShortcut((Join-Path $desktop "Tarkov Quest Helper.lnk"))
    $lnk.TargetPath = $guiExe
    $lnk.WorkingDirectory = $root
    $lnk.Description = "Escape from Tarkov quest router"
    $lnk.Save()
    Write-Host "Desktop shortcut created."
}

if ($Console) {
    & $venvPy -m tarkov_helper gui
} else {
    Start-Process -FilePath $guiExe -WorkingDirectory $root
}
