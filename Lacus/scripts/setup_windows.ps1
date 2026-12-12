$ErrorActionPreference = 'Stop'
$TaskRoot = Split-Path -Parent $PSScriptRoot
Set-Location $TaskRoot
$LacusPython = Join-Path $TaskRoot '.venv\Scripts\python.exe'
if (-not (Test-Path $LacusPython)) {
    & py -3.12 -m venv (Join-Path $TaskRoot '.venv')
    if ($LASTEXITCODE -ne 0) { throw 'Install Python 3.12 x64 from python.org, including the py launcher, then run setup again.' }
}
& $LacusPython -m pip install --upgrade pip
if ($LASTEXITCODE -ne 0) { throw 'pip setup failed.' }
& $LacusPython -m pip install -c requirements-tested.txt -e '.[dev]'
if ($LASTEXITCODE -ne 0) { throw 'Dependency installation failed. Review the output above.' }
& $LacusPython -m pip check
if ($LASTEXITCODE -ne 0) { throw 'Installed dependencies are inconsistent. Review the output above.' }
Write-Host 'Lacus is ready. Double-click Start_Lacus.cmd to open the desktop application.'
