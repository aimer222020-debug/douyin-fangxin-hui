@echo off
setlocal
cd /d "%~dp0"
set "PYEXE=H:\anaconda3\python.exe"
if not exist "%PYEXE%" set "PYEXE=python"
"%PYEXE%" tunnel.py
if errorlevel 1 pause
