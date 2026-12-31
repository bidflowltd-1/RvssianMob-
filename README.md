# Aurum Bot

## Install Aurum on Windows

The Aurum v0.33.1 desktop preview is available as `AurumSetup.exe`. Ask the Aurum operator for the installer. It is an unsigned test build and includes the Aurum launcher, private trading dashboard, member connector, and Python runtime.

1. On a 64-bit Windows PC, install your broker's official **MetaTrader 5** terminal and sign in to your intended account. The tested broker setup uses Exness and the `XAUUSDm` and `BTCUSDm` symbols.
2. Run **AurumSetup.exe**, then open **Aurum** from the Windows Start menu. If Aurum does not find MT5, click **Select MT5 terminal** and choose `terminal64.exe`.
3. Click **Open dashboard**. On the first visit, use **Copy dashboard token** in the launcher and paste it into the private dashboard at `http://127.0.0.1:8765`. Keep this token private.
4. Verify the MT5 account type, server, login and symbols in Overview. A live connection can still be in paper mode or disarmed. Main can send real-money orders when broker mode is selected and Main is armed. Use each scalper’s Controls page for real trading. Engine Hub quick arming and Chart Studio approvals remain practice-only. The installer starts with the bots disarmed.

### Fixed lots and saved USD limits

Main, Scalp and Instant share one sizing system. On a real USD account, **Settings → Risk limits → Real order sizing** stores lots, batch loss and daily loss in `fixed_usd_accounts`. Amounts saved in Aurum Desktop build 184 stay in those fields and remain editable. Percentage budgets, the open-risk cap and the equity drawdown breaker do not block a fixed-lot order. Only the USD limits you saved apply. If no fixed-lot profile is saved, entries still use 0.01 lot and skip balance-based blocks so a small account can trade. Every order still has a broker stop-loss, and MT5 margin checks still apply.

The adaptive scalp engine is documented in [SCALP_ENGINE.md](SCALP_ENGINE.md). Gold `scalp` live defaults on and still needs the existing REAL Scalp approval. Adaptive `instant_scalp` live defaults off unless the tick walk-forward shows a net edge after costs.

### Real Scalp and Instant Scalp

Main, Scalp and Instant can stay armed together on one verified real account. Approve each separately in any order. Main and Scalp wait for open Gold or Bitcoin exposure and unresolved orders to clear. Instant can still run one protected group per market. Open the engine’s Controls page, check the selected MT5 server and login, strategy, sizing and limits, then type **REAL Scalp** or **REAL Instant** when prompted. Both engines can be armed separately. Existing access and exposure checks still apply. Instant needs a hedging account. Gold entries require a current news calendar outside the blackout. Instant group risk cannot exceed the account risk percentage. Elevated demo budgets are unavailable.

Stopping entries leaves exit management active for matching owned trades. Restart, disconnect, account change or loss of trading permissions ends the live session. Monitor positions in MT5 and use the exit-only control to resume management without new entries. Reapprove any new batches. Real orders can lose money, including with experimental adaptive exits.

### Fixed lots and USD limits

On the connected real USD account, stop entries on all three engines and open **Settings → Risk limits → Real order sizing**. Choose **Fixed lots · USD limits**, enter lots per position, the batch limit and the shared daily limit, then save. Review the account and amounts before arming. Saving never arms a bot. Settings belong to this server and login and survive restart. Real trading approval expires as usual.

One Main or Scalp order is one batch. For Instant the batch includes all requested positions in one market group. The bot checks the exact lot size against broker increments, the account lot ceiling, any group ceiling, and estimated loss at the strategy stop. An unaffordable batch is skipped. A later change in broker conditions can stop remaining orders in a partially filled batch.

Enable **Adaptive SL** in the fixed-lot settings to permit a tighter initial stop for over-budget batches. Existing profiles default to off. The engine checks M1 for both scalpers, M15 for Main patterns and H1 for Main hourly signals. A swing must have two closed candles on each side and remain intact through the current candle. The stop must clear the swing and any applicable entry boundary with room for spread, volatility and broker minimums. Aurum keeps the widest affordable stop on the broker tick grid and leaves the target and lots unchanged. It skips setups without a suitable level. Daily limits remain separate. The Instant preview uses the original stop until a live signal qualifies.

The daily dollar limit replaces percentage sizing and percentage drawdown checks for these real orders. It resets at midnight UTC. The budget uses account results including manual trades, floating losses and reserved stop risk. Profits cannot raise it above the configured amount. The limits block new entries and do not force liquidations. Slippage, gaps and costs can cause larger losses. Paper and demo sizing stay unchanged.

### Main account checks

Connecting a real account does not grant trade authority. Verify the server, login, currency and contract symbols. Main checks history availability, account permissions, Expert Trading and the MT5 Python API. Real Main gold entries also require a live or cached calendar within its six-hour freshness window and outside the news blackout. A fresh account snapshot is required within 15 seconds of selecting broker mode and again when confirming Main. Paper mode, practice-only engines and the presence of live quotes do not grant real-order approval.

Review the saved limits in the confirmation. Arming real Main also allows automatic management of existing matching Main pattern positions. Stopping entries does **not** close positions or end that exit management. Restarting Aurum, changing accounts, losing trade permissions or disconnecting ends the approval. Monitor any remaining positions directly in MT5. The account-specific exit files do not import prior unscoped exit history.

Keep Windows and MT5 running for automated trading. Use one Aurum instance per trading PC. When moving from a source checkout to the installer, disarm and stop the old instance before opening the installed dashboard. The desktop edition keeps its settings and logs in `%LOCALAPPDATA%\Aurum\data` and uses a newer installer for updates.

The [public member portal](https://aurum-member-portal.onrender.com/) works in a browser. Tailscale is optional for opening the private trading dashboard from a phone or another device. Members do not need to join the operator's Tailscale network.

For development or a GitHub Desktop checkout, use [First run from source](#first-run-from-source).

## Member website and crypto subscriptions

The [hosted preview](https://aurum-member-portal.onrender.com/) supports account creation and sign-in. Checkout is disabled. For a local test of checkout and terminal pairing, run **Start-Member-Portal.cmd**. See the [member portal setup guide](membership/README.md).

The member connector applies paired paper selections. Broker-order controls are available from the private Windows dashboard. Details for the Scalp broker-order preview are on the [`scalp-demo-live-orders` branch](https://github.com/bidflowltd-1/RvssianMob-/tree/scalp-demo-live-orders).

## BTC Uno Reverse paper monitor

Aurum starts the BTCUSDm paper monitor automatically during normal and background startup. Open **Bot control** to see its current decision, pullback price range and expiry, or open paper entry. It records simulated trades locally.

After an aligned H1/H4 setup confirms on M15, the monitor waits up to four more M15 candles for a better close inside the 61.8%–78.6% Fibonacci zone. A wick touching 100%, a move to the target before entry, or a loss of higher-timeframe alignment cancels the setup. The monitor records a paper entry only if a fresh quote still qualifies. Run **Run-Entry-Study.cmd** to replay the entry comparison on your MT5 history.

## First run from source

Aurum supports `XAUUSDm` (gold) and `BTCUSDm` (Bitcoin). Run one Aurum instance. Pattern execution defaults to gold range breakout only. Bitcoin setups, gold liquidity sweeps and retests stay available and can be enabled per symbol in the strategy version form. The startup `--symbol` option selects the primary H1 benchmark and the market traded when using the previous H1 strategy.

Each market loads its own H1 candles, scores its own model, and stores its own versions, risk settings and decision log. Gold keeps the existing files in `private/`. Bitcoin stores its files in `private/BTCUSDm/`. The daily realized loss calculation uses account deals across both markets.

1. Install 64-bit Python 3.12 alongside any newer Python version (the MetaTrader5 package currently publishes Windows wheels for Python 3.10 through 3.14), Windows MT5 and sign in to the Exness account you intend to trade. Open the supported symbols in Market Watch and review the account displayed in Aurum.
2. Extract all project files to a folder on the Windows PC. Double-click **start-windows.bat**. The script creates a `.venv-mt5` virtual environment, installs the MT5 Python package, generates a random admin token at `private/admin_token.txt`, and opens the dashboard.
3. Enter the admin token in the dashboard. The bot starts disarmed and in paper mode on every restart. Review the broker account shown there. Exness can use gold symbol suffixes that vary by account. This personal setup uses `XAUUSDm` as the default Exness gold symbol. Double-clicking the batch file selects it. Check that MT5 is signed in and the chosen symbol is available.
4. For Android, follow the **Android app** steps below. The `enable-android.bat` helper creates a private HTTPS link through Tailscale while Aurum listens on its default local address.
5. After training completes, review the active strategy and risk settings. Enable **Send orders to the connected MT5 account** and arm the bot to submit qualifying orders. MT5 Algo Trading and external Python API trading permissions must allow orders. With that switch off, paper mode records plans using broker quotes and contract calculations.

Python 3.15 currently has no MetaTrader5 wheel. If you have only Python 3.15, install 64-bit Python 3.12 alongside it. The Python install manager may accept `py install 3.12`. Run `py -0p` in Command Prompt to confirm 3.12 appears. The launcher searches for installed 64-bit Python 3.10 through 3.14 and creates `.venv-mt5`, so an older `.venv` made with Python 3.15 does not interfere. If a compatible environment already exists in `.venv-mt5`, it is reused. If pip still reports no matching distribution with a supported 64-bit Python, check access to the official Python package index.

After installing an update, stop the old command window and restart the bot. The dashboard's **Code updates** pull button requires a Git clone; when running files extracted from a ZIP, replace them from the latest ZIP and restart. Check the dashboard's version display to confirm the new process loaded.

The dashboard blocks arming until a trade-enabled MT5 account and gold history are connected. If that connection fails later, the bot disarms. Restarting always disarms it.

Pattern execution can evaluate the most recent closed M15 setup while its candle and executable entry zone remain valid. It records at most one submission intent per market per M15 candle. The previous H1 strategy waits for a new H1 candle. The bot disarms on account changes and starts disarmed after every restart.

## Pattern order execution

Version 0.12.0 connects the H4/H1/M15 pattern signals to MT5 orders. Existing installations get a new saved pattern strategy revision, with the previous revision available for rollback. Confirm the connected MT5 account, enable **Send orders to the connected MT5 account**, then arm the bot. Real accounts and demo accounts use the same broker submission path. For real-money orders, sign MT5 into your Exness real account first.

Each entry requires current account-matched analysis, H1/H4 direction confirmation, the outcome-model and pattern checks, a fresh broker quote inside the setup zone, valid broker stop distances, available risk budget, and no existing position or pending order on that symbol. History is ready after 40 resolved setups and 40 scored forecasts. If the online model has not beaten its recent baseline, the entry uses that baseline probability instead of blocking. Similar patterns must beat the same causal baseline. An existing manual position also blocks an entry. Same-direction setups compete by their already-computed probability. Disagreeing setups are skipped.

Orders use the setup's stop and target, rounded to contract increments. Position size is calculated from the broker's loss-to-stop calculation with a per-symbol adverse-entry allowance based on current spread and ATR, plus expected commission and adverse swap when those broker figures are available. Each market can have a position. The daily loss budget is shared across the account: remaining budget is reduced by realized net P/L and by the stop-loss risk still open on existing positions. A configurable floating-equity drawdown limit, default 1.5% of the start-of-day balance, blocks new entries and can optionally disarm Main.

A submission intent is persisted before `order_send`. Rejected or ambiguous submissions after that point are not retried on the same M15 candle. The log records the model, matched examples, setup levels, revision, requested volume, order/deal identifiers and broker response.

Aurum attempts to close its own pattern positions after 24 completed M15 candles. Pending exits are checked before another close attempt. Disarming blocks new entries only; timed management of positions already open continues, and resumes after a restart from broker positions or persisted paper state. The broker still holds any accepted stop-loss and take-profit orders. Windows, MT5 and Aurum must remain running for timed exits. Actual fills and slippage depend on the broker.

## Windows background startup

Version 0.13.0 includes a windowless launcher and a startup control menu. Install the normal Python environment first using `start-windows.bat`.

1. Pull the update and double-click `background-control.bat` in your GitHub Desktop project folder.
2. Choose **Enable startup at Windows sign-in**. The helper adds a shortcut to your Windows user's Startup folder. It starts Aurum immediately if port 8765 is free.
3. If Aurum is already running in a command window, disarm it, close that window with Ctrl+C, open the helper again and choose **Start in the background now**.
4. Open the Android app, verify the account and strategy, and arm trading. Settings shows **Windows background mode is running**.

On future Windows sign-ins, the shortcut runs `pythonw.exe run_background.pyw` without a command window. Trading starts disarmed after every restart. Logs go to `private/background.log`. The helper can show status or remove the startup shortcut. Disabling startup leaves the current run active. Disable startup before moving the project folder, then enable it from the new folder.

The Windows computer must stay powered on, awake and signed in, with MT5 signed into the intended account. The bot can continue while the phone app or browser is closed and Windows is locked. Signing out, shutting down or sleeping Windows interrupts the bot. Existing broker-held stops and targets remain subject to broker execution. A Windows VPS is an option when the personal computer cannot remain on.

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

## H1 benchmark and risk rules

Version 0.6.0 requests up to 43,848 closed H1 candles for the automatic trader, replacing the previous 5,000-candle limit. On startup it trains both symbols and rebuilds their M15 analysis using H1/H4 context. In Learning status, **Retrain both markets** repeats this process and disarms the bot. The report shows actual dates, sample counts, scores and the previous H1 run. MT5 and the broker may supply fewer candles than requested.

H1 model snapshots and coverage are saved in `private/training/`. Each run learns chronologically from the available history, scoring predictions before learning their outcomes. Repeating the same candles produces the same scores. More data can improve or worsen results. Increase MT5's **Max bars in chart** and load older chart history if the report shows limited coverage.

A swing high or low is confirmed only after two later H1 candles close. A close above a confirmed swing high or below a confirmed swing low creates BOS or CHoCH. Wick sweeps are recorded but do not initiate orders. Seven causal features include candle body, close location, short and medium momentum, current structure direction and recent event direction.

Online logistic regression predicts whether the close eight completed H1 bars later will be higher. Each prediction is stored in memory until its eight-bar label matures, then scored and used for training. Rebuilding from broker history on each new bar produces the same state without needing a separate model file. The bot needs at least 150 matured labels. It also requires its walk-forward Brier score to beat an up-frequency baseline before a trade is eligible. A bullish structure event requires a higher-close probability of 58% or more. A bearish event requires a higher-close probability of 42% or less. These gates can result in long periods without trades. The score is a price direction metric, not a trading performance result. When the model Brier score is above the baseline, the bot skips trading events in both paper and live modes and logs that reason.

Position size uses the broker's order profit calculation from entry to the two-ATR stop, rounded down to the broker's lot increment. Default maximum risk is 0.25% of equity per trade, with a 1% daily loss budget, a 1.5% floating-equity drawdown limit and a one-lot cap. The target is 1.5 times the stop distance. The bot skips entries if spread exceeds 10% of ATR, the minimum lot exceeds the budget, broker stops are too close, any gold order or position already exists, combined open stop risk would exceed the remaining daily budget, or floating equity drawdown has reached its limit. The daily budget counts buy and sell deals since midnight UTC, including swap, commission and fees on those deals, and also reserves the remaining stop-loss risk of open positions. Intraday floating loss affects equity-based sizing and the drawdown circuit breaker. Gaps, slippage and fees can increase realized losses.

## Aurum Personal

**Aurum Personal v2** is a separate research-only panel in Signals for each market. Pull the updated source, restart Aurum, and use **Learning status → Retrain both markets** to rebuild reports with the v2 contextual model. The panel compares adaptive selection with a fixed-priority baseline, reports held-out forecast error and chronological replay segments, and does not authorize orders. Existing v1 and execution logic are unchanged. For an installed desktop build, obtain an updated installer containing these changes; pulling a source checkout does not replace the installed application.

In **Signals**, expand **Aurum Personal · shadow strategy** under gold or Bitcoin. The panel shows the latest closed-candle assessment and the recent chronological replay. **Retrain both markets** rebuilds each market's profile from its broker history. The profile is saved with the market's analyzer report. This strategy runs in observation mode.

Personal v1 uses Aurum's H1/H4 alignment and M15 breakouts, sweeps and retests. It retains the entry zone and stop, and places the target one stop distance from the signal close. It estimates the chance of a profitable close and the mean return after costs for each setup family, direction and eight-hour UTC block. Twenty-four prior observations worth of weight come from other groups in the same setup family, with a neutral prior for an empty history. Eligibility requires 60 resolved family observations, 12 in the group, an estimated win rate of at least 55% and positive estimated net R. Outcomes enter training only after their exit candle closes.

The replay starts flat, ranks eligible simultaneous setups by expected net R, allows one position per market and reserves the final 24 bars for exits. It uses the existing next-bar fill, spread, stop-first ambiguity rule and 0.02R additional cost assumption. The qualified-pattern comparison includes all three setup types. Statistics are per market and omit account-wide sizing and daily loss limits.

Run `python research_personal.py XAUUSDm PATH_TO_ARCHIVES` or substitute `BTCUSDm` to reproduce the archive study with pandas 2.x. The default range is July 2025 through November 2026. Evaluation starts in January 2026 and continues to update from matured labels. The archived profiles and monthly results are in `research/aurum-personal-v1/`.

## Market analyzer

**M15 entry signal** shows the active pattern strategy's selected setup for the connected account. BUY or SELL requires a fresh executable quote inside the entry zone. The explanation below the tile shows why Aurum is waiting. Order submission also depends on arming, MT5 permissions, exposure and broker risk checks.

The percentage beside each setup estimates whether take-profit will be reached before the stop within 24 subsequent M15 candles. Estimates with insufficient training or a failed model-quality check are marked provisional. For the latest estimate, the dashboard groups up to 200 recently scored, resolved forecasts for the same market and setup into ten-percentage-point bands. It shows the mean forecast and the actual number of target hits in the matching band. These are walk-forward historical observations, including eligible setups that the bot skipped. The sample count, model Brier score and frequency baseline help interpret the estimate.

### Learning from closed account trades

Version 0.16.0 reconciles accepted Aurum orders in the local journal with their exact MT5 order and position history. Both demo and real accounts use broker-reported fills. The bot records one outcome after the full opening and closing volumes match and the position is closed. It sums position-linked profit, commission, fee and swap in account currency, including partial and manual exits of Aurum positions. Manual entries, mixed positions, reversals and paper plans are excluded. Older orders need an account, strategy revision, setup, order ticket and risk budget in their journal record to qualify. Account-level charges that MT5 does not link to a position cannot be attributed.

**Learning → Learning from closed trades** shows wins, losses, flat results and recent positions. The private SQLite ledger survives restarts and retraining. Each account, strategy revision, market, setup and side has a separate group. The most recent 30 closes within 90 days count toward the current decision. Each net result is divided by its recorded cash risk budget and capped at ±1. The score divides the sum by the number of examples plus four, which reduces the weight of small samples.

After eight comparable closes, a negative score can raise the entry confidence requirement by up to eight percentage points. For M15 patterns, the signed score can also adjust selection priority by up to 0.04 when several setups already qualify. The journal records the required probability and priority adjustment separately from the candle model's forecast. H1 uses the confidence adjustment on its single setup. These are adaptation limits chosen for this version. Their effect on future returns needs forward testing on your account.

Version 0.15.0 adds a **Breakout retest** model for each market. After a confirmed M15 range breakout closes more than 0.15 ATR beyond the level, it freezes that level and ATR and watches the first return for up to eight completed M15 candles. Missing candles invalidate the sequence. A valid return approaches within 0.15 ATR, penetrates at most 0.35 ATR, reclaims at least 0.15 ATR, and closes directionally in the favorable half of the candle. A failed first touch consumes that opportunity. The stop uses the retest extreme or one breakout ATR of distance, whichever is farther. The target is twice the initial risk measured from the signal close.

The model learns breakout distance, time until retest, penetration, reclaim and prior price movement alongside the original candle and cost features. H1/H4 agreement, walk-forward scoring, resolved historical matches and broker risk controls apply to retest entries. In **Signals → Breakout retest → Recent test**, raw replay results include a breakdown by the preceding range. A choppy range has net movement of at most one quarter of its total close-to-close travel. These are fixed research definitions.

Restarting Aurum trains both retest models from the available Exness MT5 history. Open **Learning → Training reports by market** for the results. Retest entry execution is opt-in per strategy revision. Under **Settings → Strategy → Try a new version**, select the pattern engine and **Include qualified breakout retests in this version** to include them. Restoring an older revision restores its entry selection.

To reproduce the separate archive study, use Python with pandas 2.x and run `python research_retests.py PATH_TO_ARCHIVES` with consecutive Exness monthly tick ZIPs for both symbols. The script aggregates UTC bid OHLC and uses the opening bid/ask spread of each M15 candle. It prints one JSON record per market including the trained weights and recent replay results. Archive aggregates and historical fills can differ from your terminal. Data sources use the Exness monthly archive naming scheme. [Gold example](https://ticks.ex2archive.com/ticks/XAUUSDm/2025/11/Exness_XAUUSDm_2025_11.zip) · [Bitcoin example](https://ticks.ex2archive.com/ticks/BTCUSDm/2025/11/Exness_BTCUSDm_2025_11.zip)

The December 2024 through November 2025 study processed 228,218,743 ticks. Gold had 55 resolved retests and Bitcoin had 95. Both fell short of the 100-outcome minimum and both scored worse than their frequency baseline. In the most recent quarter, 7 of 15 raw gold entries and 7 of 17 raw Bitcoin entries reached their target before the stop. Each model selected zero entries. These historical counts do not establish a win rate for model-selected trades. [Full results and learned weights](research/retest-2025-11.json)

Version 0.14.0 evaluates candle freshness on every worker cycle. Historical model results are cached by completed candle and account, while quote time, terminal current/closed M15 times, analyzed candle time and Windows time are rechecked independently. The **Feed and candle timestamps** panel distinguishes a clock discrepancy, delayed terminal history, a candle gap, and analysis catching up. A stale warning is never stored inside the model's setup result.

After pulling an update while running windowlessly, use `background-control.bat` and choose **Restart this background run**. It restarts this project's launcher and its reader child process. Check the connected account after restart before arming trading again.

The **Why setups were rejected** section counts the first blocking check for each candidate in the latest quarter, with separate independent failure counts for model checks after H1/H4 alignment. It compares hypothetical resolved outcomes for those groups where a replay entry and exit exist. These candidate outcomes can overlap, so their averages describe the rejected samples rather than portfolio performance. Entry-candle filter rejections have no planned trade and no hypothetical return.

Version 0.8.0 adds eight-candle pattern matching. It normalizes the open, high, low and close geometry by local candle range and setup direction, allowing similar shapes at different price levels to be compared. The dashboard draws the current shape alongside up to three historical examples with dates, distances and outcomes.

Each market and setup has a separate memory of up to 4,096 resolved patterns. A bounded approximate search checks up to 512 recent nearby candidates and chooses up to 30 close matches. Overlapping examples and examples whose outcomes touch the current eight-candle window are excluded. At least 20 matches, a historical target-hit rate of 55% for BTCUSDm or 70% for XAUUSDm, and positive average net return are required, alongside the outcome model's existing gates. The historical match rate describes those examples. The latest test reports performance on subsequent selected setups, target hits, sample size and an approximate Wilson 95% interval. No achieved 70% future accuracy is claimed.

Entry filters reject shallow breakouts, weak directional candle bodies and large rejection wicks. Sweeps require a meaningful reclaim and a close in the favorable half of the candle. These rules reduce exposure to some failed breaks but can also reject profitable trades. They require testing on your Exness history.

The admin dashboard compares M15 range breakouts, liquidity sweeps and breakout retests for both `BTCUSDm` and `XAUUSDm`. Confirmed H4 and H1 structure must agree with the M15 setup. A separate target-before-stop model is trained for each market and setup. The label is whether a 2R target is hit before the stop within 24 M15 candles. Timeouts count as no target. A fresh quote must be inside the entry zone for a BUY or SELL indication. The pattern execution engine consumes qualified signals enabled in the active revision. The previous H1 engine is available through saved strategy versions.

Each outcome model learns only when a simulated trade's exit candle has closed. History is ready after 40 resolved setups and 40 scored forecasts. Recent raw setups must have a positive average net result after assumed costs, and the decision probability must beat the recent baseline. Similar-pattern matching still vetoes a setup once 20 independent matches exist and those matches fail the baseline rate or net-return check. A thinner match sample is treated as incomplete evidence and no longer blocks by itself. Input features include directional candle body, close location, momentum, spread and stop distance. These estimates require verification against new data.

Scalp daily review still prefers a Fibonacci variant only after 12 recent trades, a 57% win rate and positive net R. Compression-retest can also trade when its own last 20 days have at least four completed trades and positive net R. The shared five-signal daily cap, session filter, spread checks and account risk limits stay in place.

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

### BTC trend pullback (shadow research)

Signals and Learning compare a BTC-only M15 pullback candidate alongside the existing policies. It waits for price to cross its 20-bar EMA in the direction of both the last three completed H1 and H4 price changes. An online logistic model uses those trend strengths, the M15 body relative to recent range, and cyclical UTC hour. Outcomes update weights after the exit bar closes. The research policy requires 100 completed training outcomes and a 45% estimated probability of reaching a 2R target, with a stop 1.5 times the prior 20-bar average range. It uses Aurum's shared historical fill and cost model. Open the BTC shadow details to compare aligned setups across eight-hour UTC sessions.

A combined walk-forward backtest of the live M15 pattern book is documented in [WALK_FORWARD.md](WALK_FORWARD.md). It scores only unseen windows after a warmup period, applies configurable spread, slippage, commission and swap, and simulates gold and Bitcoin together under the account-wide risk limits. Run `python walk_forward.py --download --from 2024-12 --to 2026-11 --cache private/history --out research/walk-forward`. Enable a strategy change live only after `python walk_forward.py --check-promotion research/walk-forward.json` passes. That gate is opt-in and does not change default dashboard activation.

The five-year replay uses Coinbase Exchange BTC-USD spot M15 candles from December 6, 2021 through December 6, 2026 at 16:00 UTC, with 175,360 candles and zero missing slots. The first four years supply training history. The final year scores forecasts chronologically while learning continues. The spot replay assumes a five-basis-point spread and 0.02R additional cost. Its aligned reference is Aurum's qualified-pattern replay. Exness results use separate broker archives and recorded opening spreads. Neither study establishes a profitable live strategy. The reports are in [five-year spot results](research/btc-five-year.json) and [Exness check](research/btc-pullback-exness.json).

To reproduce the USD study, run `python research_btc_pullback.py PATH_TO_DEDICATED_COINBASE_BTC_USD_CACHE`. It uses the public Coinbase Exchange BTC-USD candles endpoint. The Windows shadow strategy evaluates the connected Exness BTCUSDm feed.

### Confirmed swing structure

Version 0.24.0 uses radius-two confirmed swings for M15 pattern H1/H4 alignment. Each pivot becomes available after two later candles close. Successive highs are HH, LH or EQH. Successive lows are HL, LL or EQL. HH with HL gives bullish context, LH with LL gives bearish context, and other combinations are neutral. A close below the latest HL or above the latest LH invalidates that direction until new swings establish it. Signals shows prices and confirmation times. The legacy H1 engine retains its BOS/CHoCH policy. Rebuild reports after updating. Earlier saved studies describe their original structure rules.
