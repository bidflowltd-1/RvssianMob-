@echo off
cd /d "%~dp0"
if not exist ".venv-mt5\Scripts\python.exe" (
  echo Start Aurum once to set up its Python environment.
  pause
  exit /b 1
)
".venv-mt5\Scripts\python.exe" btc_archive_research.py --months 60
if errorlevel 1 echo Research failed. Review the error above. Existing reports are unchanged.
pause
