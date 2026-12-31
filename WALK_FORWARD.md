# Walk-forward backtest

This research tool asks whether Aurum's M15 range-breakout, liquidity-sweep and breakout-retest strategies have an edge after realistic costs. It does not change live entries, arming, or risk limits.

## What it evaluates

- Signals come from the existing `analyzer` rules, H1/H4 confirmed-swing context, online target-before-stop models and historical pattern matching.
- Each decision uses only candles that have already closed. Higher-timeframe confirmation waits for the H1 or H4 bar to finish. Model labels and pattern matches enter memory only after the simulated exit candle closes.
- The first months are a train/warmup window and are not scored. Later months are unseen test windows. The split then rolls forward.
- Isolated books score each strategy and symbol on its own. The combined book trades gold and Bitcoin together under the live account-wide reserved-risk cap, 1% daily budget and 1.5% equity-drawdown breaker.
- Live pattern execution defaults to gold range breakout only. Bitcoin setups, gold liquidity sweeps and retests stay in the code and can be re-enabled per symbol. Isolated diagnostic rows still score every setup.
- Combined live trades are also split into thin-sample entries (fewer than 20 similar-pattern matches) and complete-pattern entries (20 or more). Both use the same costs and risk limits.
- History is ready after 40 resolved setups and 40 scored forecasts. If the online model has not beaten its baseline, entries use the baseline probability. Pattern matches must beat that same causal baseline rather than a fixed 70% gold / 55% Bitcoin cutoff.

## How to run

Public Exness monthly ticks, no account login:

```
python walk_forward.py --download --from 2024-12 --to 2026-11 --cache private/history --out research/walk-forward
```

Reuse a cache of aggregated candles:

```
python walk_forward.py --cache private/history --out research/walk-forward
```

Windows MT5 export, after saving M15, H1 and H4 candles with `time,open,high,low,close,spread` columns:

```
python walk_forward.py --candles XAUUSDm:M15:gold-m15.csv --candles XAUUSDm:H1:gold-h1.csv --candles XAUUSDm:H4:gold-h4.csv --candles BTCUSDm:M15:btc-m15.csv --candles BTCUSDm:H1:btc-h1.csv --candles BTCUSDm:H4:btc-h4.csv --out research/walk-forward
```

Raw Spread commission instead of Standard:

```
python walk_forward.py --cache private/history --account-type raw --out research/walk-forward
```

Outputs are `research/walk-forward.json` and `research/walk-forward.md`.

## Cost defaults

These defaults are configurable with `--costs path.json` or `--slippage-fraction`.

| Item | Default | Source |
|---|---|---|
| Commission, Standard | 0 per lot per side on both symbols | Exness Standard/Pro puts cost in the spread |
| Commission, Raw | 3.50 gold / 2.00 BTC per lot per side | Published Exness Raw Spread schedule |
| Gold swap | long -47.66 USD/lot/night, short 0, triple Wednesday | Public Exness Standard quotes, 29 Dec 2026 |
| Bitcoin swap | long -11.24 USD/lot/night, short 0, triple Friday | Public Exness Standard quotes, 29 Dec 2026 |
| Spread | First bid/ask of each M15 bar | Exness public ticks, same convention as `research_retests.py` |
| Slippage | 50% of live `broker.order_deviation` | Deviation scales with ATR and spread relative to typical conditions; gold stays inside 10–80 points and Bitcoin inside 40–1,500 |
| Contracts | Gold 100 oz, point 0.001; BTC 1 BTC, point 0.01; min lot 0.01 | Exness MT5 symbol specs |

No `account_trades` ledger was present in this checkout, so costs were not fitted to a private fill history. Replace the defaults with measured commission and swap from your own account when you have them.

Swap is charged only when a position is still open at the 21:00 UTC rollover. Gold weekend nights are skipped. Bitcoin weekend nights are counted.

## Promotion gate

A strategy change should be enabled live only after frozen walk-forward results pass configurable thresholds:

```
python walk_forward.py --check-promotion research/walk-forward.json
```

Default thresholds: at least 30 out-of-sample trades, positive expectancy, profit factor at least 1.05, max drawdown at most 25R, bootstrap 95% lower bound above 0, cost share at most 60% of gross profit, and at least half of scored windows positive. Override them in a JSON file and pass those values to `forward_validation.evaluate_promotion`.

This gate is opt-in. Default dashboard activation is unchanged. `forward_validation.py` still records the existing prospective scorecard; the new helper only reads a frozen report.

## Upgrade comparison

```
python walk_forward.py --cache private/history --from 2024-12 --to 2026-11 --compare-upgrades --out research/walk-forward
```

`--compare-upgrades` scores the unfiltered gold breakout baseline, the current live gates, news blackout, a pre-declared six-variant exit grid, and the regime brain. Exit selection uses the first training window only. Every variant is still reported out of sample. News blackout uses scheduled release times from `data/usd_gold_events.csv` (see `data/CALENDAR_PROVENANCE.md`). The dollar index and real-yield features use lagged FRED `DTWEXBGS` and `DFII10` observations.

Live defaults turn a piece on only when it improves out-of-sample net R and does not raise max drawdown by more than 2R. Otherwise news and exits stay opt-in and the regime model stays in shadow mode.

If the live calendar cannot be fetched, Aurum blocks new gold entries during weekday 08:00–09:15 and 13:30–15:00 America/New_York and shows that fail-safe on the dashboard.

## Reading the verdicts

- **keep**: enough out-of-sample trades, positive expectancy after costs, and a bootstrap interval that stays above zero.
- **watch**: too few trades, or a positive average that is not robust.
- **disable**: enough trades and non-positive expectancy after costs, or a bootstrap interval entirely below zero.

A keep verdict is still not a promise of future profit. Recheck costs on the live account before arming.
