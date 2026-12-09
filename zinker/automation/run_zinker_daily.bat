@echo off
setlocal enableextensions
cd /d "%~dp0..\.."
set "PYTHONUTF8=1"

if "%~1"=="" (
    python -m zinker.runner --catch-up
) else (
    python -m zinker.runner %*
)
