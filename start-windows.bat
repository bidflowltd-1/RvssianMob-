@echo off
setlocal
cd /d "%~dp0"
set "VENV=.venv-mt5"
where py >nul 2>nul
if errorlevel 1 (
  echo Python launcher not found. Install 64-bit Python 3.12 with the py launcher.
  pause
  exit /b 1
)
if not exist "%VENV%\Scripts\python.exe" (
  for %%V in (3.12 3.13 3.14 3.11 3.10) do (
    if not exist "%VENV%\Scripts\python.exe" (
      py -%%V -c "import struct; assert struct.calcsize('P') == 8" >nul 2>nul
      if not errorlevel 1 py -%%V -m venv "%VENV%"
    )
  )
)
if not exist "%VENV%\Scripts\python.exe" (
  echo No supported 64-bit Python 3.10 through 3.14 was found.
  echo Python 3.15 cannot use the current MetaTrader5 package.
  echo Install Python 3.12, then run this file again.
  echo The Python install manager may support: py install 3.12
  pause
  exit /b 1
)
echo Checking the Python environment:
"%VENV%\Scripts\python.exe" -c "import sys,struct; print('Python',sys.version.split()[0],str(struct.calcsize('P')*8)+'-bit'); sys.exit(0 if struct.calcsize('P')*8==64 and (3,10)<=sys.version_info[:2]<=(3,14) else 1)"
if errorlevel 1 (
  echo The %VENV% environment uses an unsupported Python.
  echo Install 64-bit Python 3.12 and remove only %VENV%, then retry.
  pause
  exit /b 1
)
"%VENV%\Scripts\python.exe" -m pip install --disable-pip-version-check -r requirements.txt
if errorlevel 1 (
  echo Package installation failed. Check the pip error above.
  pause
  exit /b 1
)
if not exist private mkdir private
if not exist private\admin_token.txt "%VENV%\Scripts\python.exe" -c "import pathlib,secrets;pathlib.Path('private/admin_token.txt').write_text(secrets.token_urlsafe(32))"
echo Admin token is in private\admin_token.txt. Keep this file private.
echo Opening dashboard at http://127.0.0.1:8765
start "" http://127.0.0.1:8765
"%VENV%\Scripts\python.exe" server.py %*
pause
