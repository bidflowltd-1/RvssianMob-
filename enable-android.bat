@echo off
setlocal
set "TAILSCALE_EXE="
where tailscale >nul 2>nul
if not errorlevel 1 set "TAILSCALE_EXE=tailscale"
if not defined TAILSCALE_EXE if exist "%ProgramFiles%\Tailscale\tailscale.exe" set "TAILSCALE_EXE=%ProgramFiles%\Tailscale\tailscale.exe"
if not defined TAILSCALE_EXE (
  echo Install Tailscale on Windows and Android and sign in to the same account.
  echo Then run this file again.
  pause
  exit /b 1
)
echo Keep Aurum and MT5 running on this computer.
echo Setting up a private HTTPS link through Tailscale.
echo Follow any HTTPS permission link printed below.
"%TAILSCALE_EXE%" serve --bg http://127.0.0.1:8765
if errorlevel 1 (
  echo Setup did not complete. Check that Tailscale is connected and follow the message above.
  pause
  exit /b 1
)
"%TAILSCALE_EXE%" serve status
echo Open the HTTPS address above in Android Chrome while Tailscale is connected.
echo In Chrome, choose Install app or Add to Home screen.
pause
