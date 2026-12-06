@echo off
setlocal
cd /d "%~dp0"
set "PYTHON=.venv-mt5\Scripts\python.exe"
if not exist "%PYTHON%" set "PYTHON=%USERPROFILE%\Downloads\Aurum-Bot-Windows\aurum-bot\.venv-mt5\Scripts\python.exe"
if not exist "private" mkdir "private"
"%PYTHON%" -u research_entry_timing.py > "private\btc-entry-study.log" 2>&1


