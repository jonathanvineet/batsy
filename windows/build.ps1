# Optional: one Batsy.exe (no Python needed on the PC that runs it). Run after install.ps1:
#   powershell -ExecutionPolicy Bypass -File build.ps1
$ErrorActionPreference = "Stop"
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$py = Join-Path $here ".venv\Scripts\python.exe"
& $py -m pip install pyinstaller --quiet
& $py -m PyInstaller --noconfirm --onefile --windowed --name Batsy `
    --collect-submodules winrt --collect-submodules batsywin `
    --distpath (Join-Path $here "dist") --workpath (Join-Path $here "build") (Join-Path $here "Batsy.pyw")
Write-Host "Built dist\Batsy.exe. Its Settings → 'Start Batsy when I sign in' points sign-in at the exe."
