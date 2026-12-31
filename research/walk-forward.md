# Aurum walk-forward backtest

Protocol: `aurum-walk-forward-v1`  
Built: 2026-12-31T00:38:03Z

## Verdict

Live combined book: `disable` — Out-of-sample expectancy after costs is not positive.

Live-qualified results use the active strategy set, recalibrated gates, H1/H4 alignment and the same costs. Diagnostic aligned results ignore model and pattern gates.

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

**Combined** verdict: `disable` — Out-of-sample expectancy after costs is not positive.

- Trades: 43
- Net R: -9.3569
- Net USD: -172.4000
- Expectancy: -0.2176 R / -4.0093 USD
- Win rate: 0.2558
- Profit factor: 0.6869
- Max drawdown: 9.3621 R / 183.4931 USD
- Rough Sharpe: -3.8884
- Costs: 12.0712 USD; share of gross profit: —
- Bootstrap 95% expectancy R: -0.5761 to 0.1612

## Per strategy and symbol

| Strategy | Symbol | Trades | Net R | Net USD | Expectancy R | Win rate | Profit factor | Max DD R | Sharpe | Cost share | Verdict |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|
| Range breakout | XAUUSDm | 43 | -9.3569 | -172.4000 | -0.2176 | 0.2558 | 0.6869 | 9.3621 | -3.8884 | — | disable |
| Liquidity sweep | XAUUSDm | 0 | 0 | 0 | — | — | — | 0.0000 | — | — | watch |
| Breakout retest | XAUUSDm | 0 | 0 | 0 | — | — | — | 0.0000 | — | — | watch |
| Range breakout | BTCUSDm | 0 | 0 | 0 | — | — | — | 0.0000 | — | — | watch |
| Liquidity sweep | BTCUSDm | 0 | 0 | 0 | — | — | — | 0.0000 | — | — | watch |
| Breakout retest | BTCUSDm | 0 | 0 | 0 | — | — | — | 0.0000 | — | — | watch |

## Live qualification gates

| Strategy | Symbol | Aligned | Qualified | OOS aligned | OOS qualified | First blocks |
|---|---|---:|---:|---:|---:|---|
| Range breakout | XAUUSDm | 347 | 52 | 261 | 52 | {'history': 81, 'patterns': 149, 'costs': 65, 'qualified': 52} |
| Liquidity sweep | XAUUSDm | 173 | 9 | 135 | 9 | {'history': 81, 'patterns': 10, 'qualified': 9, 'costs': 73} |
| Breakout retest | XAUUSDm | 27 | 0 | 21 | 0 | {'history': 27} |
| Range breakout | BTCUSDm | 284 | 0 | 204 | 0 | {'history': 89, 'costs': 195} |
| Liquidity sweep | BTCUSDm | 254 | 0 | 186 | 0 | {'history': 89, 'costs': 165} |
| Breakout retest | BTCUSDm | 23 | 0 | 12 | 0 | {'history': 23} |

## Diagnostic aligned setups, gates ignored

These rows keep H1/H4 alignment and the same costs, but skip the live model and pattern filters. They are not live results.

| Strategy | Symbol | Trades | Net R | Net USD | Expectancy R | Win rate | Profit factor | Max DD R | Sharpe | Cost share | Bootstrap low | Verdict |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|
| Range breakout | XAUUSDm | 132 | 18.9146 | 396.0106 | 0.1433 | 0.4015 | 1.2750 | 11.9900 | 2.2673 | 0.1037 | -0.0781 | watch |
| Liquidity sweep | XAUUSDm | 114 | -1.8879 | -105.3352 | -0.0166 | 0.3509 | 0.9275 | 14.4955 | -0.6218 | — | -0.2523 | disable |
| Breakout retest | XAUUSDm | 19 | -0.2661 | 13.1614 | -0.0140 | 0.3684 | 1.0582 | 8.4580 | 0.3986 | 0.3469 | -0.5440 | watch |
| Range breakout | BTCUSDm | 118 | 1.3565 | 11.6093 | 0.0115 | 0.3983 | 1.0074 | 12.9610 | 0.0625 | 0.6112 | -0.2130 | watch |
| Liquidity sweep | BTCUSDm | 145 | -31.2407 | -714.7526 | -0.2155 | 0.2828 | 0.6794 | 42.7541 | -3.5495 | — | -0.4181 | disable |
| Breakout retest | BTCUSDm | 11 | -1.2954 | -32.7267 | -0.1178 | 0.3636 | 0.8011 | 5.0060 | -1.5603 | — | -0.7695 | watch |

### Live-qualified windows, gold range breakout

| Window | Trades | Net R | Net USD | Expectancy R | Win rate | Max DD R | Costs |
|---|---:|---:|---:|---:|---:|---:|---:|
| 2025-06..2025-08 | 1 | -0.8631 | -20.2899 | -0.8631 | 0.0000 | 0.8631 | 0.7945 |
| 2025-09..2025-11 | 5 | -1.8435 | -22.1566 | -0.3687 | 0.2000 | 1.9332 | 1.7446 |
| 2025-12..2026-02 | 6 | -3.0035 | -57.4232 | -0.5006 | 0.1667 | 4.8216 | 1.7506 |
| 2026-03..2026-05 | 6 | -0.0082 | 1.8038 | -0.0014 | 0.3333 | 1.9308 | 1.9715 |
| 2026-06..2026-08 | 13 | -1.3448 | -49.4038 | -0.1034 | 0.3077 | 4.9238 | 3.3555 |
| 2026-09..2026-11 | 12 | -2.2939 | -24.9303 | -0.1912 | 0.2500 | 4.2575 | 2.4545 |

### Diagnostic windows, gold range breakout

| Window | Trades | Net R | Net USD | Expectancy R | Win rate | Max DD R | Costs |
|---|---:|---:|---:|---:|---:|---:|---:|
| 2025-06..2025-08 | 14 | 1.8280 | 39.3356 | 0.1306 | 0.4286 | 1.9407 | 8.1839 |
| 2025-09..2025-11 | 40 | 11.9704 | 259.0384 | 0.2993 | 0.4750 | 5.6989 | 17.8928 |
| 2025-12..2026-02 | 16 | 1.7191 | 35.5661 | 0.1074 | 0.3750 | 4.8283 | 3.5651 |
| 2026-03..2026-05 | 16 | -3.4965 | -72.9046 | -0.2185 | 0.2500 | 3.8933 | 4.7730 |
| 2026-06..2026-08 | 20 | -3.6523 | -57.0115 | -0.1826 | 0.3000 | 7.2241 | 6.3826 |
| 2026-09..2026-11 | 26 | 10.5459 | 191.9868 | 0.4056 | 0.4615 | 5.0103 | 6.6095 |

## Strategy totals

### Range breakout: disable

Out-of-sample expectancy after costs is not positive.

**Range breakout** verdict: `disable` — Out-of-sample expectancy after costs is not positive.

- Trades: 43
- Net R: -9.3569
- Net USD: -172.4000
- Expectancy: -0.2176 R / -4.0093 USD
- Win rate: 0.2558
- Profit factor: 0.6869
- Max drawdown: 9.3621 R / 183.4931 USD
- Rough Sharpe: -3.8884
- Costs: 12.0712 USD; share of gross profit: —
- Bootstrap 95% expectancy R: -0.5761 to 0.1612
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

## Slippage deviation distribution

Deviation is the live `broker.order_deviation` allowance in broker points. Caps remain gold 80 and Bitcoin 1,500.

| Book | Symbol | Trades | Min | Median | P90 | Max | At cap | Cap share |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| Live combined | XAUUSDm | 43 | 33 | 35 | 57 | 61 | 0 | 0.0000 |
| Live combined | BTCUSDm | 0 | — | — | — | — | 0 | — |
| Diagnostic aligned | XAUUSDm | 265 | 31 | 34 | 52 | 80 | 1 | 0.0038 |
| Diagnostic aligned | BTCUSDm | 274 | 527 | 660 | 1117 | 1500 | 5 | 0.0182 |

## Out-of-sample windows, combined book

| Window | Trades | Net R | Net USD | Expectancy R | Win rate | Max DD R | Costs |
|---|---:|---:|---:|---:|---:|---:|---:|
| 2025-06..2025-08 | 1 | -0.8631 | -20.2899 | -0.8631 | 0.0000 | 0.8631 | 0.7945 |
| 2025-09..2025-11 | 5 | -1.8435 | -22.1566 | -0.3687 | 0.2000 | 1.9332 | 1.7446 |
| 2025-12..2026-02 | 6 | -3.0035 | -57.4232 | -0.5006 | 0.1667 | 4.8216 | 1.7506 |
| 2026-03..2026-05 | 6 | -0.0082 | 1.8038 | -0.0014 | 0.3333 | 1.9308 | 1.9715 |
| 2026-06..2026-08 | 13 | -1.3448 | -49.4038 | -0.1034 | 0.3077 | 4.9238 | 3.3555 |
| 2026-09..2026-11 | 12 | -2.2939 | -24.9303 | -0.1912 | 0.2500 | 4.2575 | 2.4545 |

## Notes

- Out-of-sample trades only. The first train window warms the causal models and is not scored.
- Online outcome models continue to learn during test windows, but only after each trade exit candle has closed.
- H1/H4 confirmation uses the last fully closed higher-timeframe bar.
- Combined results apply live account-wide reserved open risk, the 1% daily budget and the 1.5% equity drawdown breaker.
- Live pattern execution defaults to gold range breakout only. Breakout retests stay off unless a strategy revision enables them.
- Live verdicts use fully qualified entries only. Aligned-unfiltered rows ignore model and pattern gates and are diagnostic.
