@echo off
cd /d "%~dp0"
REM Edit the --gnss-tcp address below for the reachable Emlid NMEA stream.
py -3 app.py --mode t265 --save-images --port 8765
pause
