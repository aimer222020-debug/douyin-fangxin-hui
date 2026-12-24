@echo off
setlocal
cd /d "%~dp0"
set "PYTHONUTF8=1"
set "PYEXE=H:\anaconda3\python.exe"
if not exist "%PYEXE%" set "PYEXE=python"
"%PYEXE%" main.py --open %*
if errorlevel 1 pause
