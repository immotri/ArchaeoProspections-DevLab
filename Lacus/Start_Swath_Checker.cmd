@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\pythonw.exe" (
  echo Run Install_Windows.cmd once to install the shared Python environment.
  pause
  exit /b 1
)
start "Lacus Swath Geometry Checker" ".venv\Scripts\pythonw.exe" "swath_checker.py"
