@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\pythonw.exe" (
  echo Run Install_Windows.cmd first. Python 3.12 x64 is required for setup.
  pause
  exit /b 1
)
start "Lacus MBES Studio" ".venv\Scripts\pythonw.exe" "app.py"
