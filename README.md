# Aurum Bot

A Windows MT5 gold trading bot controlled through a phone browser. The Windows MT5 terminal must be installed, signed in and left running. The bot uses the MetaTrader5 Python package to read completed XAU/USD H1 candles, train a directional model, detect confirmed structure breaks, and submit orders through that terminal. The model is retrained as more closed candles arrive. The admin dashboard shows connection, model scores, decisions, orders, risk controls and update controls.

## First run

Aurum supports two exact Exness symbols: `XAUUSDm` (gold) and `BTCUSDm` (Bitcoin). Run one market at a time. Launch normally for gold. To use Bitcoin, stop the running bot and run `start-windows.bat --symbol BTCUSDm` from Command Prompt in the project folder.

Each market loads its own H1 candles, scores its own model, and stores its own versions, risk settings and decision log. Gold keeps the existing files in `private/`. Bitcoin stores its files in `private/BTCUSDm/`. The daily realized loss calculation uses account deals across both markets.

1. Install 64-bit Python 3.12 alongside any newer Python version (the MetaTrader5 package currently publishes Windows wheels for Python 3.10 through 3.14), Windows MT5 and sign in to your account. Open your broker's gold symbol in Market Watch. Use a demo account while checking behavior.
2. Extract all project files to a folder on the Windows PC. Double-click **start-windows.bat**. The script creates a `.venv-mt5` virtual environment, installs the MT5 Python package, generates a random admin token at `private/admin_token.txt`, and opens the dashboard.
3. Enter the admin token in the dashboard. The bot starts disarmed and in paper mode on every restart. Review the broker account shown there. Exness can use gold symbol suffixes that vary by account. This personal setup uses `XAUUSDm` as the default Exness gold symbol. Double-clicking the batch file selects it. Check that MT5 is signed in and the chosen symbol is available.
4. For Android, follow the **Android app** steps below. The `enable-android.bat` helper creates a private HTTPS link through Tailscale while Aurum listens on its default local address.
5. When gold history is loaded, start paper mode to log decisions and hypothetical orders as new H1 candles close. Paper mode uses broker quotes and contract calculations without submitting or broker-checking orders, so MT5 Algo Trading can remain off. Live orders additionally require a trade-enabled account, MT5 Algo Trading on, and the **Allow live MT5 orders** switch. Those orders use the signed-in account, so check the account shown before enabling live mode.

Python 3.15 currently has no MetaTrader5 wheel. If you have only Python 3.15, install 64-bit Python 3.12 alongside it. The Python install manager may accept `py install 3.12`. Run `py -0p` in Command Prompt to confirm 3.12 appears. The launcher searches for installed 64-bit Python 3.10 through 3.14 and creates `.venv-mt5`, so an older `.venv` made with Python 3.15 does not interfere. If a compatible environment already exists in `.venv-mt5`, it is reused. If pip still reports no matching distribution with a supported 64-bit Python, check access to the official Python package index.

After installing an update, stop the old command window and restart the bot. The dashboard's **Code updates** pull button requires a Git clone; when running files extracted from a ZIP, replace them from the latest ZIP and restart. Check the dashboard's version display to confirm the new process loaded.\n\nThe dashboard blocks arming until a trade-enabled MT5 account and gold history are connected. If that connection fails later, the bot disarms. Restarting always disarms it.

The bot does not trade retroactively when first started. It waits for a new completed H1 candle. It trades at most once for that candle. When the MT5 account changes, it disarms automatically. The bot starts disarmed after each restart.

## Android app

Version 0.11.0 adds **Market prices** cards on Bot and Signals. A separate read-only Windows process samples the Exness MT5 quotes and positions at a target interval of 500 milliseconds. The visible app requests the latest sample every 500 milliseconds, with one request in flight at a time. Training and backtests run independently. Actual update speed depends on MT5, Windows, Tailscale and the phone connection. Backgrounded Android apps pause polling and reconnect when opened.

Prices use the symbol's broker-reported decimal precision and tick timestamp. Open-position prices and floating profit/loss also refresh through this feed, while pending orders and execution history retain their own slower snapshot. The app marks delayed feeds and old ticks. **Last closed H1 bar** continues to show a completed candle, while **Market prices** shows current bid/ask.

Version 0.10.0 has separate Bot, Trades, Signals, Learning and Settings screens. Android uses bottom navigation, while desktop uses a sidebar. The Bot screen shows execution status, controls, account exposure and the decision log.

1. Install Tailscale on Windows and Android, sign in to the same account, and connect both devices.
2. Start Aurum normally with `start-windows.bat`, using its default `127.0.0.1:8765` address. Keep MT5 signed in and leave the Windows computer awake.
3. Double-click `enable-android.bat` in your Aurum folder. This runs `tailscale serve --bg http://127.0.0.1:8765`. Complete any HTTPS permission setup Tailscale requests. Copy the private HTTPS address printed by Tailscale.
4. Open that address in Android Chrome and enter your existing admin token. In Chrome's menu, choose **Install app** or **Add to Home screen**. The in-app Install button appears when Chrome offers installation.

The installed web app controls the bot running on Windows. Tailscale must stay connected on both devices. Its Serve link is available within your private tailnet. Authenticated responses and trading data are never cached by the service worker. An offline launch shows connection instructions. A failed connection marks the dashboard Unreachable. Orders already running on Windows can remain active.

Official instructions are available from [Tailscale Serve](https://tailscale.com/docs/features/tailscale-serve) and [Chrome web apps on Android](https://support.google.com/chrome/answer/9658361?co=GENIE.Platform%3DAndroid&hl=en).

## Account trade details

Version 0.9.0 adds open positions, pending orders and 90 days of execution history for both supported symbols. The dashboard displays the most recent 500 executions, including entries, exits, partial fills, recorded commission, swap and fees. Each execution's net amount is shown in the account currency. These records come from the signed-in Windows MT5 terminal. Floating P/L includes each open position's profit and swap.

Filter by symbol and by Aurum versus other/manual trades. Aurum attribution uses the configured magic number. Each snapshot identifies the account and refresh time. Failed reads display an error, and snapshots older than 60 seconds are marked stale. Long history training can delay updates.

The mobile layout uses stacked cards and scrollable execution tables. Workspace navigation links directly to trading controls, account trades, learning, the analyzer, strategies and updates.

## Model and trade rules

Version 0.6.0 requests up to 43,848 closed H1 candles for the automatic trader, replacing the previous 5,000-candle limit. On startup it trains both symbols and rebuilds their M15 analysis using H1/H4 context. In Learning status, **Retrain both markets** repeats this process and disarms the bot. The report shows actual dates, sample counts, scores and the previous H1 run. MT5 and the broker may supply fewer candles than requested.

H1 model snapshots and coverage are saved in `private/training/`. Each run learns chronologically from the available history, scoring predictions before learning their outcomes. Repeating the same candles produces the same scores. More data can improve or worsen results. Increase MT5's **Max bars in chart** and load older chart history if the report shows limited coverage.

A swing high or low is confirmed only after two later H1 candles close. A close above a confirmed swing high or below a confirmed swing low creates BOS or CHoCH. Wick sweeps are recorded but do not initiate orders. Seven causal features include candle body, close location, short and medium momentum, current structure direction and recent event direction.

Online logistic regression predicts whether the close eight completed H1 bars later will be higher. Each prediction is stored in memory until its eight-bar label matures, then scored and used for training. Rebuilding from broker history on each new bar produces the same state without needing a separate model file. The bot needs at least 150 matured labels. It also requires its walk-forward Brier score to beat an up-frequency baseline before a trade is eligible. A bullish structure event requires a higher-close probability of 58% or more. A bearish event requires a higher-close probability of 42% or less. These gates can result in long periods without trades. The score is a price direction metric, not a trading performance result. When the model Brier score is above the baseline, the bot skips trading events in both paper and live modes and logs that reason.

Position size uses the broker's order profit calculation from entry to the two-ATR stop, rounded down to the broker's lot increment. Default maximum risk is 0.25% of equity per trade, with a 1% realized daily loss budget and a one-lot cap. The target is 1.5 times the stop distance. The bot skips entries if spread exceeds 10% of ATR, the minimum lot exceeds the budget, broker stops are too close, or any gold order or position already exists. The daily budget counts buy and sell deals since midnight UTC, including swap, commission and fees on those deals. Intraday floating loss affects equity-based sizing. Gaps, slippage and fees can increase realized losses.

## Market analyzer

The **Why setups were rejected** section counts the first blocking check for each candidate in the latest quarter, with separate independent failure counts for model checks after H1/H4 alignment. It compares hypothetical resolved outcomes for those groups where a replay entry and exit exist. These candidate outcomes can overlap, so their averages describe the rejected samples rather than portfolio performance. Entry-candle filter rejections have no planned trade and no hypothetical return.

Version 0.8.0 adds eight-candle pattern matching. It normalizes the open, high, low and close geometry by local candle range and setup direction, allowing similar shapes at different price levels to be compared. The dashboard draws the current shape alongside up to three historical examples with dates, distances and outcomes.

Each market and setup has a separate memory of up to 4,096 resolved patterns. A bounded approximate search checks up to 512 recent nearby candidates and chooses up to 30 close matches. Overlapping examples and examples whose outcomes touch the current eight-candle window are excluded. At least 20 matches, a historical target-hit rate of 70%, and positive average net return are required, alongside the outcome model's existing gates. The historical match rate describes those examples. The latest test reports performance on subsequent selected setups, target hits, sample size and an approximate Wilson 95% interval. No achieved 70% future accuracy is claimed.

Entry filters reject shallow breakouts, weak directional candle bodies and large rejection wicks. Sweeps require a meaningful reclaim and a close in the favorable half of the candle. These rules reduce exposure to some failed breaks but can also reject profitable trades. They require testing on your Exness history.

The admin dashboard compares M15 range breakouts and liquidity sweeps for both `BTCUSDm` and `XAUUSDm`, even when the trading bot is set to just one market. Confirmed H4 and H1 structure must agree with the M15 setup. Version 0.7.0 trains a separate target-before-stop model for each market and setup. The label is whether a 2R target is hit before the stop within 24 M15 candles. Timeouts count as no target. A fresh quote must be inside the entry zone for a BUY or SELL indication. These analyzer signals are separate from the trading bot's H1 execution strategy.

Each outcome model learns only when a simulated trade's exit candle has closed. It needs 100 resolved setups and 40 scored forecasts. Its most recent 200 scored outcomes must beat the setup's running target-hit baseline and have a positive average net result before the model can qualify a signal with at least 45% estimated target-hit probability. Input features include directional candle body, close location, momentum, spread and stop distance. These estimates require verification against new data.

Replay results include historical spread plus an assumed 0.02R allowance per completed trade. The allowance is a research assumption covering additional costs, with separate results at 0 and 0.05R. Actual Exness commission, swap and slippage have not been measured. Trade statistics cover non-overlapping selected positions within each setup. Learning can use overlapping candidate setups, whose outcomes may be correlated.

The report compares raw setups against model selection, shows four chronological periods and the latest quarter, and saves complete model summaries in `private/training/SYMBOL-outcomes.json`. Learning continues as outcomes mature during each period, so these are chronological online evaluations. Period trade statistics exclude exits beyond the period boundary. Repeating the same data is deterministic.

The analysis requests up to 175,392 M15, 43,848 H1 and 11,040 H4 candles per market, capped by the signed-in terminal's history limit. The report shows the actual test dates. Increase **Max bars in chart** in MT5 and restart MT5 and Aurum if coverage is short. The replay only uses higher timeframe bars after they close, and the model learns after its forecast targets mature. Results use recorded candle spreads and exclude commission, swap and slippage. The latest quarter is reported separately, with the model continuing to learn as labels mature.

Use the same admin dashboard on Android through your private Tailscale URL. On Windows, Microsoft Edge can install the dashboard as a desktop window from its Apps menu.

## Strategy versions

The Strategy panel shows the active version and its entry events, confidence threshold, stop distance, profit target, and spread limit. Use **Try a new version** to save a named copy with different rules. **Restore previous strategy** walks back through prior selections. **Saved versions** lets you restore any saved copy, including one you rolled back from.

Selecting any version disarms the bot and resets it to paper mode. Versions are stored in the Windows project’s `private/strategies.json` and persist across restarts and Git pulls. These versions configure the existing gold market structure algorithm. The model still has to beat its baseline before qualifying a trade.

## Updates and source

All editable Python and dashboard files are in this folder. The `private/` folder contains the admin token, settings and trade log and is excluded by `.gitignore`. If you put this source in a private GitHub repository, use a clone on the Windows PC. Future code changes pushed to that repository can be pulled from **Code updates** on the admin dashboard. Disarm first. The pull accepts only a clean fast-forward on the current branch. Restart the batch file to load the new code. Keep your saved private folder when replacing source files. GitHub is optional for running the bot.

Version 0.2.0 adds strategy versions. Verify the update in paper mode on your Windows MT5 setup.
