@echo off
setlocal enableextensions
cd /d "%~dp0"
set "PYTHONUTF8=1"
python stickman/dashboard/server.py --port 8788
pause
