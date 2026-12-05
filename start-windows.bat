@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  where py >nul 2>nul
  if not errorlevel 1 py -3 -m venv ".venv"
)
if not exist ".venv\Scripts\python.exe" (
  where python >nul 2>nul
  if not errorlevel 1 python -m venv ".venv"
)
if not exist ".venv\Scripts\python.exe" (
  echo Could not create the Python virtual environment.
  echo Installed Python versions:
  py -0p
  echo Install a supported 64-bit Python 3 release, then run this file again.
  pause
  exit /b 1
)
".venv\Scripts\python.exe" -m pip install --disable-pip-version-check -r requirements.txt
if errorlevel 1 (
  echo Python package installation failed. Check the Python version and pip error above.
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
