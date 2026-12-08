@echo off
cd /d "%~dp0"
".venv-mt5\Scripts\python.exe" membership\connector.py pair
if errorlevel 1 (
  pause
  exit /b 1
)
".venv-mt5\Scripts\python.exe" membership\connector.py run
if errorlevel 1 pause
