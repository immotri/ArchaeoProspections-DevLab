@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\pythonw.exe" (
  echo Run Install_Windows.cmd first.
  pause
  exit /b 1
)
set LACUS_SOFTWARE_RENDERER=1
start "Lacus MBES Studio - Software 3D" ".venv\Scripts\pythonw.exe" "app.py"
