@echo off
setlocal
cd /d "%~dp0"
set "PYTHON=.venv-mt5\Scripts\pythonw.exe"
if not exist "%PYTHON%" set "PYTHON=%USERPROFILE%\Downloads\Aurum-Bot-Windows\aurum-bot\.venv-mt5\Scripts\pythonw.exe"
"%PYTHON%" uno_forward.py

