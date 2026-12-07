@echo off
setlocal enableextensions
cd /d "%~dp0"
set "PYTHONUTF8=1"
python dashboard/server.py --port 8787
pause
