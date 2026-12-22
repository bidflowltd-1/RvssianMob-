# Aurum Windows installer

Aurum-Setup-x64.exe installs the tracked Aurum application, a private Python 3.12 x64 runtime, NumPy, the MetaTrader5 Python connector, both dashboards and the Windows control centre. No command prompt, Python installation or pip invocation is required for the person installing it.

## Getting started

1. On a Windows x64 PC with .NET Framework 4.5 or later, run the installer. It uses the current user's LocalAppData/Aurum directory and creates desktop and Start menu shortcuts.
2. Install MT5 separately from the official source if it is missing, sign into the intended Exness account and ensure the configured symbols are available. Begin with a demo account.
3. Open Aurum and click Start Aurum platform. Local dashboards are at ports 8765 and 8790. The member portal uses demo billing.
4. Use Copy local dashboard access token to authenticate the trading dashboard. Keep this token secret.
5. Optionally select Start Aurum when I sign into Windows. The PC must stay powered on, awake and signed in. Restarting the platform does not arm trading.
6. For private mobile access, install Tailscale on the PC and phone, sign into the same account and use Enable private phone access. Complete any provider prompts. This does not expose the member service publicly.

The setup deliberately refuses to overwrite an existing installation or install while the local dashboard ports are occupied. It does not migrate any prior checkout, settings, member records, strategy state or credentials. Do not remove an old installation until its data is backed up and managed trades are reviewed. The current build is unsigned and is intended for private testing. The existing in-dashboard Git update feature is for Git checkouts, not packaged installations.

## Build

The maintainers build from a Windows x64 Python 3.12 virtual environment with MetaTrader5 and NumPy installed. From the repository root run:

    python installer/build_installer.py --repo . --out dist/Aurum-Setup-x64.exe

The builder uses the tracked Git revision, compiles a .NET Framework control centre and installer, validates the bundled dependency imports and runs the existing core and membership test suites. No private settings or runtime data are included in the payload. The hosted member portal, multi-account cloud execution, unattended MT5 login and automatic installer upgrades are separate work.

