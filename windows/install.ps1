# Batsy for Windows: install (run in PowerShell from this folder):
#   powershell -ExecutionPolicy Bypass -File install.ps1
# Makes a private Python environment here (.venv), installs what Batsy needs, adds Batsy to the Start menu, to
# Explorer's "Send to" menu, and to sign-in, then starts it. Run it again to update. -Uninstall takes it all away.
param([switch]$Uninstall)
$ErrorActionPreference = "Stop"
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$venv = Join-Path $here ".venv"
$pyw = Join-Path $venv "Scripts\pythonw.exe"
$launcher = Join-Path $here "Batsy.pyw"
$startMenu = Join-Path ([Environment]::GetFolderPath("Programs")) "Batsy.lnk"
$sendTo = Join-Path ([Environment]::GetFolderPath("SendTo")) "Batsy (the laptop).lnk"
$runKey = "HKCU:\Software\Microsoft\Windows\CurrentVersion\Run"

Get-Process pythonw -ErrorAction SilentlyContinue | Where-Object { $_.Path -eq $pyw } | Stop-Process -Force

if ($Uninstall) {
    Remove-Item $startMenu, $sendTo -ErrorAction SilentlyContinue
    Remove-ItemProperty -Path $runKey -Name "Batsy" -ErrorAction SilentlyContinue
    Write-Host "Batsy is uninstalled (settings stay in $env:APPDATA\Batsy; delete that folder too if you like)."
    exit 0
}

if (-not (Test-Path $pyw)) {
    Write-Host "Making Batsy's Python environment..."
    if (Get-Command py -ErrorAction SilentlyContinue) { & py -3 -m venv $venv }
    elseif (Get-Command python -ErrorAction SilentlyContinue) { & python -m venv $venv }
    else { throw "Python 3.10+ is needed: install it from python.org (tick 'Add to PATH') or the Microsoft Store." }
    if (-not (Test-Path $pyw)) { throw "Couldn't make the Python environment in $venv." }
}
Write-Host "Installing what Batsy needs..."
& (Join-Path $venv "Scripts\python.exe") -m pip install --upgrade pip --quiet
& (Join-Path $venv "Scripts\python.exe") -m pip install -r (Join-Path $here "requirements.txt") --quiet

$shell = New-Object -ComObject WScript.Shell
function Link($path, $arguments) {
    $l = $shell.CreateShortcut($path)
    $l.TargetPath = $pyw
    $l.Arguments = $arguments
    $l.WorkingDirectory = $here
    $l.Description = "Batsy"
    $l.Save()
}
Link $startMenu "`"$launcher`""
Link $sendTo "`"$launcher`" --send"
Set-ItemProperty -Path $runKey -Name "Batsy" -Value "`"$pyw`" `"$launcher`""

Start-Process $pyw -ArgumentList "`"$launcher`"" -WorkingDirectory $here
Write-Host ""
Write-Host "Batsy is running: the bat in the tray (click ^ by the clock if it's hidden)."
Write-Host "Ctrl+Alt+Space to ask, hold Right Ctrl to talk. Change any of it in Settings (right-click the bat)."
