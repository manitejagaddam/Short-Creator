@echo off
setlocal enableextensions
cd /d "%~dp0..\.."
if not exist "tinygenius\logs" mkdir "tinygenius\logs"
set "PYTHONUTF8=1"
python -m tinygenius.daily_runner --catch-up --live
set "EXIT_CODE=%ERRORLEVEL%"
exit /b %EXIT_CODE%
