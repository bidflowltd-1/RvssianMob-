# Aurum Desktop 1.1 for Windows x64

Run the setup EXE once for your Windows account. It installs Aurum, a private Python runtime, NumPy, the MT5 bridge, both dashboards and the local connector. There is no command prompt or Git setup for end users. The installer is unsigned. Use a trusted build.

## Always-on PC

1. Close any previous Aurum host. Run setup and choose **Host on this PC**. Use **Check for conflicts** if an old session still owns port 8765 or 8790. The conflict check names the process and PID holding each port.
2. If your broker's MT5 is already installed, open it and sign in. Otherwise **Install MT5** offers the MetaQuotes installer. Vendor setup, Windows approval and account sign-in are separate. Use **Select MT5 terminal** if you have multiple terminals.
3. Choose **Start host**. With no terminal open, Aurum waits. Check the engine version, broker, last four digits and quote status before using the trading dashboard. Main and Scalp start disarmed. Unused Instant Demo approvals resume on the same verified demo account after a new signal. Choose Stop entries to cancel them. Use **Copy dashboard token** to sign in. Keep this token private.
4. **Member dashboard** is local with demo billing. Pair a local member using the code under MT5 connection with both engines disarmed. Pairing does not authorise live orders.
5. Minimise Aurum to keep it running. **Stop host** stops its readers, connector and dashboards. It leaves MT5 and broker positions alone. Check any positions before stopping because local management ends. If you close or change MT5, stop the host, open the intended terminal, then start again.

Optional startup waits for MT5 after Windows sign-in. It does not start MT5 or sign into Windows for you. Keep the host PC awake and signed in. Setup leaves auto-start off.

## If the browser refuses 127.0.0.1

The trading dashboard on port 8765 and member dashboard on port 8790 run on the host PC. While the desktop shows **Waiting for MT5**, both are offline. Open MT5 and sign in under the same Windows login. If the wrong installation is selected, choose **Select MT5 terminal** while waiting and confirm the running terminal64.exe. Aurum retries automatically while waiting. It never switches to a different installation without your selection. If several matching instances are running, choose the intended terminal and use **Start host** once there is one match.

Once ready, open **Trading dashboard** from the desktop window. Aurum checks the service before opening the browser. Keep the host window open or minimised. If the host exits, check **Open logs and local data** for desktop.log and **Check for conflicts** for occupied ports.

## Android or a second PC

Sign in to the same private Tailscale network on each device. The Windows app offers **Install Tailscale**. On Android, use the Tailscale app. On the host, choose **Get private phone link** and approve private sharing. If needed, complete Tailscale HTTPS approval. This uses Tailscale Serve for the trading dashboard only. The route persists until removed in Tailscale. Review existing routes if setup reports a conflict.

Open the copied HTTPS address in your phone browser or choose **Connect to another PC** on a second Windows PC. Use the host's trading token. The remote device needs no MT5. The host must remain online. Do not share the URL or token publicly.

## Repair and data

Close Aurum and run setup again. Each release goes under %LOCALAPPDATA%\Aurum\Desktop. Setup replaces recognised shortcuts and backs up matching AurumBot startup shortcuts under saved-shortcuts. Sign out and back in if an older background worker still runs.

A new PC uses the bundled GitHub 0.32.10 demo-test engine. A detected 0.33.2 installation is selected by default and uses its existing data folder. The older control centre uses private. A separate main-data directory keeps the bundled engine isolated if only 0.33.2 was installed. Check **Open logs and local data** for desktop.log and the selected data directory. Back up records before updating. Git checkouts, remote databases, credentials and trading history from other PCs are not imported.

Windows Installed apps removes managed desktop releases and shortcuts. It retains user records, token files, separate installations, MT5 and Tailscale.

## Developer verification

From a clean checkout on Windows x64, use Python 3.12 with MetaTrader5, NumPy and tzdata installed, Git and the .NET Framework 4.x compiler. The packaged runtime includes tzdata so news-calendar ZoneInfo lookups work offline on Windows. Run the build script from the same revision as the application.

    python installer/build_installer.py --repo . --out dist/Aurum-Desktop-1.1-x64.exe

The build runs both test suites, compares extracted bytes, then exercises both loopback dashboards with isolated temporary data, a missing terminal and alternate ports. It tests authentication, conflicting binds, restart, stop and control-pipe closure. For an additional compatibility check, pass the extracted release directory and an existing 0.33.2 app directory to installer/verify_desktop.py. These checks never authorise trading. Actual broker connectivity, Windows shortcut registration, Tailscale sign-in and Android access require separate checks on the target installation.


## Automatic desktop updates (1.2)
Install this release once on each PC. The desktop control centre checks published GitHub releases at startup and every six hours (automatic checks can be disabled). Use **Check and install update** in the desktop app or the authenticated trading dashboard. The app never runs git pull on your PC. It accepts only newer published Windows packages from this repository and verifies the GitHub SHA-256 digest; this is not Authenticode signing. Updates for the separate legacy engine are deferred. A running host must have other order controls disarmed, Instant Demo receipts reconciled and remaining approvals saved, training idle, research paused with no active group, and MT5 connected with fresh matching snapshots and no open positions or pending orders. If a check cannot establish those facts, it defers and retries. No forced shutdown for updates. The installer stages a separate release directory and retains the prior version, data, preferences and token; it restarts the host if previously running, preserving startup preference and Tailscale configuration. If extraction/registration fails it attempts to reopen the previous launcher. Update status appears in the desktop window. Builds on main publish a tested release; PR builds never publish. The Windows package is unsigned.
