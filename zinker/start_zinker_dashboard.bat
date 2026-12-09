@echo off
setlocal enableextensions
cd /d "%~dp0.."
set "PYTHONUTF8=1"
python -m zinker.dashboard.server --port 8788
pause
