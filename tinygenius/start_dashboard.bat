@echo off
setlocal enableextensions
cd /d "%~dp0.."
set "PYTHONUTF8=1"
python -m tinygenius.dashboard.server --port 8787
pause
