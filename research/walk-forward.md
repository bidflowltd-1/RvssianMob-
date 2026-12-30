# Aurum walk-forward backtest

Protocol: `aurum-walk-forward-v1`  
Built: 2026-12-30T12:37:00Z

## Verdict

Live combined book: `watch` — Live qualification gates produced no out-of-sample entries.

No live-qualified strategy produced an out-of-sample entry on this Exness history. The model-quality, history and cost gates blocked every aligned setup. Diagnostic aligned results below ignore those gates and are not a promotion case.

## Data

- Source: exness-public-ticks
- Range: 2024-12 to 2026-11
- XAUUSDm: 168433375 ticks, M15 47147
- BTCUSDm: 196342986 ticks, M15 69656

## Cost assumptions

- Account type: standard
- Commission per lot per side: {'XAUUSDm': 0.0, 'BTCUSDm': 0.0}
- Swap USD per lot per night: {'XAUUSDm': {'long': -47.66, 'short': 0.0}, 'BTCUSDm': {'long': -11.24, 'short': 0.0}}
- Slippage fraction of live deviation: 0.5
- Spread: First bid/ask quote of each aggregated M15 bar from Exness public ticks, matching research_retests.py.
- account_trades: No private account_trades ledger was available in this checkout, so live fills were not used to fit costs.

## Combined live book

**Combined** verdict: `watch` — Live qualification gates produced no out-of-sample entries.

- Trades: 0
- Net R: 0
- Net USD: 0
- Expectancy: — R / — USD
- Win rate: —
- Profit factor: —
- Max drawdown: 0.0000 R / 0.0000 USD
- Rough Sharpe: —
- Costs: 0 USD; share of gross profit: —
- Bootstrap 95% expectancy R: — to —

## Per strategy and symbol

| Strategy | Symbol | Trades | Net R | Net USD | Expectancy R | Win rate | Profit factor | Max DD R | Sharpe | Cost share | Verdict |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|
| Range breakout | XAUUSDm | 0 | 0 | 0 | — | — | — | 0.0000 | — | — | watch |
| Liquidity sweep | XAUUSDm | 0 | 0 | 0 | — | — | — | 0.0000 | — | — | watch |
| Breakout retest | XAUUSDm | 0 | 0 | 0 | — | — | — | 0.0000 | — | — | watch |
| Range breakout | BTCUSDm | 0 | 0 | 0 | — | — | — | 0.0000 | — | — | watch |
| Liquidity sweep | BTCUSDm | 0 | 0 | 0 | — | — | — | 0.0000 | — | — | watch |
| Breakout retest | BTCUSDm | 0 | 0 | 0 | — | — | — | 0.0000 | — | — | watch |

## Live qualification gates

| Strategy | Symbol | Aligned | Qualified | OOS aligned | OOS qualified | First blocks |
|---|---|---:|---:|---:|---:|---|
| Range breakout | XAUUSDm | 347 | 0 | 261 | 0 | {'history': 102, 'model_quality': 244, 'probability': 1} |
| Liquidity sweep | XAUUSDm | 173 | 0 | 135 | 0 | {'history': 102, 'model_quality': 26, 'costs': 45} |
| Breakout retest | XAUUSDm | 27 | 0 | 21 | 0 | {'history': 27} |
| Range breakout | BTCUSDm | 284 | 0 | 204 | 0 | {'history': 109, 'model_quality': 175} |
| Liquidity sweep | BTCUSDm | 254 | 0 | 186 | 0 | {'history': 111, 'model_quality': 143} |
| Breakout retest | BTCUSDm | 23 | 0 | 12 | 0 | {'history': 23} |

## Diagnostic aligned setups, gates ignored

These rows keep H1/H4 alignment and the same costs, but skip the live model and pattern filters. They are not live results.

| Strategy | Symbol | Trades | Net R | Net USD | Expectancy R | Win rate | Profit factor | Max DD R | Sharpe | Cost share | Bootstrap low | Verdict |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|
| Range breakout | XAUUSDm | 132 | 18.4238 | 360.5115 | 0.1396 | 0.4015 | 1.2491 | 12.1271 | 2.1233 | 0.1312 | -0.0817 | watch |
| Liquidity sweep | XAUUSDm | 114 | -2.3904 | -100.6325 | -0.0210 | 0.3509 | 0.9304 | 14.6493 | -0.5930 | — | -0.2563 | disable |
| Breakout retest | XAUUSDm | 19 | -0.3519 | -14.4320 | -0.0185 | 0.3684 | 0.9366 | 8.4766 | -0.4715 | — | -0.5471 | watch |
| Range breakout | BTCUSDm | 118 | -0.5090 | -30.6292 | -0.0043 | 0.3983 | 0.9807 | 13.5069 | -0.1677 | 0.9075 | -0.2273 | disable |
| Liquidity sweep | BTCUSDm | 145 | -34.3848 | -784.6912 | -0.2371 | 0.2828 | 0.6523 | 44.6950 | -3.9201 | — | -0.4378 | disable |
| Breakout retest | BTCUSDm | 11 | -1.5202 | -34.5668 | -0.1382 | 0.3636 | 0.7903 | 5.0377 | -1.6568 | — | -0.7830 | watch |

### Diagnostic windows, gold range breakout

| Window | Trades | Net R | Net USD | Expectancy R | Win rate | Max DD R | Costs |
|---|---:|---:|---:|---:|---:|---:|---:|
| 2025-06..2025-08 | 14 | 1.7471 | 37.8531 | 0.1248 | 0.4286 | 1.9461 | 9.6664 |
| 2025-09..2025-11 | 40 | 11.7825 | 229.1888 | 0.2946 | 0.4750 | 5.7141 | 21.3558 |
| 2025-12..2026-02 | 16 | 1.6759 | 34.7746 | 0.1047 | 0.3750 | 4.8358 | 4.3566 |
| 2026-03..2026-05 | 16 | -3.5390 | -73.8316 | -0.2212 | 0.2500 | 3.8994 | 5.7000 |
| 2026-06..2026-08 | 20 | -3.7102 | -58.2655 | -0.1855 | 0.3000 | 7.2703 | 7.6366 |
| 2026-09..2026-11 | 26 | 10.4674 | 190.7923 | 0.4026 | 0.4615 | 5.0200 | 7.8040 |

## Strategy totals

### Range breakout: watch

Live qualification gates produced no out-of-sample entries.

**Range breakout** verdict: `watch` — Live qualification gates produced no out-of-sample entries.

- Trades: 0
- Net R: 0
- Net USD: 0
- Expectancy: — R / — USD
- Win rate: —
- Profit factor: —
- Max drawdown: 0.0000 R / 0.0000 USD
- Rough Sharpe: —
- Costs: 0 USD; share of gross profit: —
- Bootstrap 95% expectancy R: — to —
### Liquidity sweep: watch

Live qualification gates produced no out-of-sample entries.

**Liquidity sweep** verdict: `watch` — Live qualification gates produced no out-of-sample entries.

- Trades: 0
- Net R: 0
- Net USD: 0
- Expectancy: — R / — USD
- Win rate: —
- Profit factor: —
- Max drawdown: 0.0000 R / 0.0000 USD
- Rough Sharpe: —
- Costs: 0 USD; share of gross profit: —
- Bootstrap 95% expectancy R: — to —
### Breakout retest: watch

Live qualification gates produced no out-of-sample entries.

**Breakout retest** verdict: `watch` — Live qualification gates produced no out-of-sample entries.

- Trades: 0
- Net R: 0
- Net USD: 0
- Expectancy: — R / — USD
- Win rate: —
- Profit factor: —
- Max drawdown: 0.0000 R / 0.0000 USD
- Rough Sharpe: —
- Costs: 0 USD; share of gross profit: —
- Bootstrap 95% expectancy R: — to —

## Out-of-sample windows, combined book

| Window | Trades | Net R | Net USD | Expectancy R | Win rate | Max DD R | Costs |
|---|---:|---:|---:|---:|---:|---:|---:|
| 2025-06..2025-08 | 0 | 0 | 0 | — | — | 0.0000 | 0 |
| 2025-09..2025-11 | 0 | 0 | 0 | — | — | 0.0000 | 0 |
| 2025-12..2026-02 | 0 | 0 | 0 | — | — | 0.0000 | 0 |
| 2026-03..2026-05 | 0 | 0 | 0 | — | — | 0.0000 | 0 |
| 2026-06..2026-08 | 0 | 0 | 0 | — | — | 0.0000 | 0 |
| 2026-09..2026-11 | 0 | 0 | 0 | — | — | 0.0000 | 0 |

## Notes

- Out-of-sample trades only. The first train window warms the causal models and is not scored.
- Online outcome models continue to learn during test windows, but only after each trade exit candle has closed.
- H1/H4 confirmation uses the last fully closed higher-timeframe bar.
- Combined results apply live account-wide reserved open risk, the 1% daily budget and the 1.5% equity drawdown breaker.
- Live pattern execution leaves breakout retests off unless a strategy revision enables them.
- Live verdicts use fully qualified entries only. Aligned-unfiltered rows ignore model and pattern gates and are diagnostic.
