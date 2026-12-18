# One Batsy.exe: nothing else to install on the PC (no Python, no PowerShell steps).
#   powershell -ExecutionPolicy Bypass -File build.ps1
# Uses windows\.venv when install.ps1 made one, else the Python on the PATH. Output: dist\Batsy.exe
# (GitHub builds it too: .github/workflows/windows-exe.yml makes the exe on every update.)
$ErrorActionPreference = "Stop"
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$venv = Join-Path $here ".venv\Scripts\python.exe"
$py = if (Test-Path $venv) { $venv } else { "python" }
& $py -m pip install -r (Join-Path $here "requirements.txt") pyinstaller --quiet
& $py -m PyInstaller --noconfirm --onefile --windowed --name Batsy `
    --collect-submodules winrt --collect-submodules batsywin --collect-submodules comtypes `
    --collect-all pystray --hidden-import pystray._win32 --collect-all uiautomation `
    --distpath (Join-Path $here "dist") --workpath (Join-Path $here "build") (Join-Path $here "Batsy.pyw")
Write-Host "Built dist\Batsy.exe: double-click it. Its Settings -> 'Start Batsy when I sign in' points sign-in at the exe."
