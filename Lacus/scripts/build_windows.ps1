$ErrorActionPreference = 'Stop'
if ($env:OS -ne 'Windows_NT') { throw 'Build the Windows executable on a Windows x64 machine.' }
$TaskRoot = Split-Path -Parent $PSScriptRoot
Set-Location $TaskRoot
$LacusPython = Join-Path $TaskRoot '.venv\Scripts\python.exe'
if (-not (Test-Path $LacusPython)) { & (Join-Path $PSScriptRoot 'setup_windows.ps1') }
& $LacusPython -m pytest -q
if ($LASTEXITCODE -ne 0) { throw 'Tests failed; executable was not built.' }
& $LacusPython -m PyInstaller --noconfirm --clean --onedir --windowed --name Lacus --collect-all pyqtgraph --collect-all pyproj --collect-all rasterio --collect-all laspy --collect-all reportlab --collect-all PIL --hidden-import lazrs --hidden-import OpenGL app.py
if ($LASTEXITCODE -ne 0) { throw 'Windows packaging failed.' }
& $LacusPython -m PyInstaller --noconfirm --clean --onedir --windowed --name LacusSwathChecker --collect-all pyqtgraph --collect-all pyproj --collect-all rasterio --collect-all laspy --collect-all reportlab --collect-all PIL --hidden-import lazrs --hidden-import OpenGL swath_checker.py
if ($LASTEXITCODE -ne 0) { throw 'Swath checker Windows packaging failed.' }
Write-Host 'Portable Windows build: dist\Lacus\Lacus.exe'
Write-Host 'Separate swath checker: dist\LacusSwathChecker\LacusSwathChecker.exe'
Write-Host 'Test on a clean Windows 11 machine before distributing this build.'
