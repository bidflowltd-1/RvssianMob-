@echo off
cd /d "%~dp0"
where py >nul 2>nul
if errorlevel 1 (
  echo Install Python 3.11 or 3.12 from python.org and enable the py launcher.
  pause
  exit /b 1
)
if not exist ".venv\Scripts\python.exe" (
  py -3.11 -m venv .venv
  if errorlevel 1 py -3.12 -m venv .venv
)
".venv\Scripts\python.exe" -m pip install --disable-pip-version-check -r requirements.txt
if errorlevel 1 (
  echo Python package installation failed.
  pause
  exit /b 1
)
if not exist private mkdir private
if not exist private\admin_token.txt ".venv\Scripts\python.exe" -c "import pathlib,secrets;pathlib.Path('private/admin_token.txt').write_text(secrets.token_urlsafe(32))"
echo Admin token is in private\admin_token.txt. Keep this file private.
echo Opening dashboard at http://127.0.0.1:8765
start "" http://127.0.0.1:8765
".venv\Scripts\python.exe" server.py %*
pause
