@echo off
cd /d "%~dp0"
py -3 app.py --mode demo --port 8765
pause
