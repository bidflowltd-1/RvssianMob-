# Aurum Bot

A Windows MT5 gold trading bot controlled through a phone browser. The Windows MT5 terminal must be installed, signed in and left running. The bot uses the MetaTrader5 Python package to read completed XAU/USD H1 candles, train a directional model, detect confirmed structure breaks, and submit orders through that terminal. The model is retrained as more closed candles arrive. The admin dashboard shows connection, model scores, decisions, orders, risk controls and update controls.

## First run

1. Install 64-bit Python 3.12 alongside any newer Python version (the MetaTrader5 package currently publishes Windows wheels for Python 3.10 through 3.14), Windows MT5 and sign in to your account. Open your broker's gold symbol in Market Watch. Use a demo account while checking behavior.
2. Extract all project files to a folder on the Windows PC. Double-click **start-windows.bat**. The script creates a `.venv-mt5` virtual environment, installs the MT5 Python package, generates a random admin token at `private/admin_token.txt`, and opens the dashboard.
3. Enter the admin token in the dashboard. The bot starts disarmed and in paper mode on every restart. Review the broker account shown there. The bot finds a single USD-quoted gold symbol automatically when the broker uses a suffix. If it finds multiple choices, read the names in the dashboard error, check the exact name in MT5 Market Watch, close the bot, then start the batch file from Command Prompt with `start-windows.bat --symbol XAUUSD.a` using your exact symbol. Check that MT5 is signed in if no gold symbols appear.
4. To view the admin dashboard from Android, install Tailscale on the Windows PC and Android phone, join both devices to your private tailnet, and start the bot with `start-windows.bat --host WINDOWS_TAILSCALE_IP`. Open `http://WINDOWS_TAILSCALE_IP:8765` on Android. Allow this private connection in Windows Firewall if prompted. Keep the admin token private. The dashboard uses HTTP inside your private Tailscale connection.
5. When the model has sufficient history, arm the bot in paper mode. The log shows eligible orders. Live orders additionally require the **Allow live MT5 orders** switch. Those orders use the signed-in account, so check the account shown before enabling live mode.

Python 3.15 currently has no MetaTrader5 wheel. If you have only Python 3.15, install 64-bit Python 3.12 alongside it. The Python install manager may accept `py install 3.12`. Run `py -0p` in Command Prompt to confirm 3.12 appears. The launcher searches for installed 64-bit Python 3.10 through 3.14 and creates `.venv-mt5`, so an older `.venv` made with Python 3.15 does not interfere. If a compatible environment already exists in `.venv-mt5`, it is reused. If pip still reports no matching distribution with a supported 64-bit Python, check access to the official Python package index.

The dashboard blocks arming until a trade-enabled MT5 account and gold history are connected. If that connection fails later, the bot disarms. Restarting always disarms it.

The bot does not trade retroactively when first started. It waits for a new completed H1 candle. It trades at most once for that candle. When the MT5 account changes, it disarms automatically. The bot starts disarmed after each restart.

## Model and trade rules

A swing high or low is confirmed only after two later H1 candles close. A close above a confirmed swing high or below a confirmed swing low creates BOS or CHoCH. Wick sweeps are recorded but do not initiate orders. Seven causal features include candle body, close location, short and medium momentum, current structure direction and recent event direction.

Online logistic regression predicts whether the close eight completed H1 bars later will be higher. Each prediction is stored in memory until its eight-bar label matures, then scored and used for training. Rebuilding from broker history on each new bar produces the same state without needing a separate model file. The bot needs at least 150 matured labels. It also requires its walk-forward Brier score to beat an up-frequency baseline before a trade is eligible. A bullish structure event requires a higher-close probability of 58% or more. A bearish event requires a higher-close probability of 42% or less. These gates can result in long periods without trades. The score is a price direction metric, not a trading performance result.

Position size uses the broker's order profit calculation from entry to the two-ATR stop, rounded down to the broker's lot increment. Default maximum risk is 0.25% of equity per trade, with a 1% realized daily loss budget and a one-lot cap. The target is 1.5 times the stop distance. The bot skips entries if spread exceeds 10% of ATR, the minimum lot exceeds the budget, broker stops are too close, or any gold order or position already exists. The daily budget counts buy and sell deals since midnight UTC, including swap, commission and fees on those deals. Intraday floating loss affects equity-based sizing. Gaps, slippage and fees can increase realized losses.

## Updates and source

All editable Python and dashboard files are in this folder. The `private/` folder contains the admin token, settings and trade log and is excluded by `.gitignore`. If you put this source in a private GitHub repository, use a clone on the Windows PC. Future code changes pushed to that repository can be pulled from **Code updates** on the admin dashboard. Disarm first. The pull accepts only a clean fast-forward on the current branch. Restart the batch file to load the new code. Keep your saved private folder when replacing source files. GitHub is optional for running the bot.

Version 0.1.0 has been tested with simulated MT5 responses. It has not been compiled or run against your Windows MT5 terminal, broker contract, fills or live account. Review paper decisions and demo fills on your broker before considering live mode.
