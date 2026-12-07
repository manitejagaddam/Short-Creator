@echo off
setlocal enableextensions
cd /d "%~dp0.."
if not exist "logs" mkdir "logs"
set "PYTHONUTF8=1"
python daily_runner.py --catch-up --live
set "EXIT_CODE=%ERRORLEVEL%"
exit /b %EXIT_CODE%
