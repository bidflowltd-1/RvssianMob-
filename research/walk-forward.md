# Aurum walk-forward backtest

Protocol: `aurum-walk-forward-v1`  
Built: 2026-12-31T07:10:01Z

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

- Trades: 64
- Net R: -0.5743
- Net USD: 4.1720
- Expectancy: -0.0090 R / 0.0652 USD
- Win rate: 0.3438
- Profit factor: 1.0056
- Max drawdown: 6.9696 R / 129.4962 USD
- Rough Sharpe: 0.0627
- Costs: 20.5943 USD; share of gross profit: 0.6370
- Bootstrap 95% expectancy R: -0.3199 to 0.3003

## Per strategy and symbol

| Strategy | Symbol | Trades | Net R | Net USD | Expectancy R | Win rate | Profit factor | Max DD R | Sharpe | Cost share | Verdict |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|
| Range breakout | XAUUSDm | 64 | -0.5743 | 4.1720 | -0.0090 | 0.3438 | 1.0056 | 6.9696 | 0.0627 | 0.6370 | disable |
| Liquidity sweep | XAUUSDm | 0 | 0 | 0 | — | — | — | 0.0000 | — | — | watch |
| Breakout retest | XAUUSDm | 0 | 0 | 0 | — | — | — | 0.0000 | — | — | watch |
| Range breakout | BTCUSDm | 0 | 0 | 0 | — | — | — | 0.0000 | — | — | watch |
| Liquidity sweep | BTCUSDm | 0 | 0 | 0 | — | — | — | 0.0000 | — | — | watch |
| Breakout retest | BTCUSDm | 0 | 0 | 0 | — | — | — | 0.0000 | — | — | watch |

## Live qualification gates

| Strategy | Symbol | Aligned | Qualified | OOS aligned | OOS qualified | First blocks |
|---|---|---:|---:|---:|---:|---|
| Range breakout | XAUUSDm | 347 | 113 | 261 | 108 | {'history': 81, 'qualified': 113, 'costs': 65, 'patterns': 88} |
| Liquidity sweep | XAUUSDm | 173 | 17 | 135 | 17 | {'history': 81, 'qualified': 17, 'costs': 73, 'patterns': 2} |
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
| 2025-06..2025-08 | 11 | -0.5497 | -19.2174 | -0.0500 | 0.3636 | 3.1923 | 6.2124 |
| 2025-09..2025-11 | 7 | 1.3271 | 39.2893 | 0.1896 | 0.4286 | 1.9332 | 2.9128 |
| 2025-12..2026-02 | 10 | 1.7478 | 38.1416 | 0.1748 | 0.4000 | 2.9131 | 2.3991 |
| 2026-03..2026-05 | 9 | -0.3100 | -3.8683 | -0.0344 | 0.3333 | 2.1011 | 2.7990 |
| 2026-06..2026-08 | 14 | -2.3458 | -48.3333 | -0.1676 | 0.2857 | 4.9238 | 3.6800 |
| 2026-09..2026-11 | 13 | -0.4437 | -1.8398 | -0.0341 | 0.3077 | 4.0042 | 2.5910 |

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

- Trades: 64
- Net R: -0.5743
- Net USD: 4.1720
- Expectancy: -0.0090 R / 0.0652 USD
- Win rate: 0.3438
- Profit factor: 1.0056
- Max drawdown: 6.9696 R / 129.4962 USD
- Rough Sharpe: 0.0627
- Costs: 20.5943 USD; share of gross profit: 0.6370
- Bootstrap 95% expectancy R: -0.3199 to 0.3003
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
| Live combined | XAUUSDm | 64 | 33 | 38 | 58 | 70 | 0 | 0.0000 |
| Live combined | BTCUSDm | 0 | — | — | — | — | 0 | — |
| Diagnostic aligned | XAUUSDm | 265 | 31 | 34 | 52 | 80 | 1 | 0.0038 |
| Diagnostic aligned | BTCUSDm | 274 | 527 | 660 | 1117 | 1500 | 5 | 0.0182 |

## Out-of-sample windows, combined book

| Window | Trades | Net R | Net USD | Expectancy R | Win rate | Max DD R | Costs |
|---|---:|---:|---:|---:|---:|---:|---:|
| 2025-06..2025-08 | 11 | -0.5497 | -19.2174 | -0.0500 | 0.3636 | 3.1923 | 6.2124 |
| 2025-09..2025-11 | 7 | 1.3271 | 39.2893 | 0.1896 | 0.4286 | 1.9332 | 2.9128 |
| 2025-12..2026-02 | 10 | 1.7478 | 38.1416 | 0.1748 | 0.4000 | 2.9131 | 2.3991 |
| 2026-03..2026-05 | 9 | -0.3100 | -3.8683 | -0.0344 | 0.3333 | 2.1011 | 2.7990 |
| 2026-06..2026-08 | 14 | -2.3458 | -48.3333 | -0.1676 | 0.2857 | 4.9238 | 3.6800 |
| 2026-09..2026-11 | 13 | -0.4437 | -1.8398 | -0.0341 | 0.3077 | 4.0042 | 2.5910 |

## Notes

- Out-of-sample trades only. The first train window warms the causal models and is not scored.
- Online outcome models continue to learn during test windows, but only after each trade exit candle has closed.
- H1/H4 confirmation uses the last fully closed higher-timeframe bar.
- Combined results apply live account-wide reserved open risk, the 1% daily budget and the 1.5% equity drawdown breaker.
- Live pattern execution defaults to gold range breakout only. Breakout retests stay off unless a strategy revision enables them.
- Live verdicts use fully qualified entries only. Aligned-unfiltered rows ignore model and pattern gates and are diagnostic.

## Upgrade comparison, gold range breakout

All rows use the same Exness windows and costs. Unfiltered rows ignore the live model and pattern gates.

Current `main` includes PR #89, which stopped treating a thin similar-pattern sample as a hard veto. That is why the live-gated book is 64 trades / -0.57R here, not the older 43-trade / -9.36R report from before that change. Unfiltered gold breakout is unchanged at 132 trades / +18.91R.

News blackout is on by default. Smarter exits stay opt-in. The regime brain stays in shadow mode. No book clears the promotion gate: the best candidate, unfiltered plus news, still has a bootstrap lower bound of -0.06R.

| Book | Trades | Net R | Net USD | PF | Max DD R | Expectancy R | Bootstrap 95% | Cost share | Verdict |
|---|---:|---:|---:|---:|---:|---:|---|---:|---|
| (a) Unfiltered baseline | 132 | 18.9146 | 396.0106 | 1.2750 | 11.9900 | 0.1433 | -0.0781 to 0.3730 | 0.1037 | watch |
| (b) Current live gates | 64 | -0.5743 | 4.1720 | 1.0056 | 6.9696 | -0.0090 | -0.3199 to 0.3003 | 0.6370 | disable |
| (c) Unfiltered + news blackout | 130 | 20.8755 | 436.5115 | 1.3119 | 10.0291 | 0.1606 | -0.0600 to 0.3920 | 0.0941 | watch |
| (c2) Live gates + news blackout | 64 | -0.5743 | 4.1720 | 1.0056 | 6.9696 | -0.0090 | -0.3199 to 0.3003 | 0.6370 | disable |
| (d) Unfiltered + train-selected exits | 131 | 16.0412 | 339.0814 | 1.2713 | 13.6882 | 0.1225 | -0.0860 to 0.3243 | — | watch |
| (e) Unfiltered + regime gate | 80 | 8.8593 | 172.5791 | 1.1955 | 7.0728 | 0.1107 | -0.1682 to 0.3942 | 0.1535 | watch |
| (f) News + exits + regime gate | 79 | 6.9719 | 129.1179 | 1.1631 | 7.9520 | 0.0883 | -0.1885 to 0.3536 | — | watch |

### Train-window exit selection

| Variant | Trades | Net R | Expectancy R | PF | Max DD R |
|---|---:|---:|---:|---:|---:|
| baseline | 49 | -1.2991 | -0.0265 | 0.9422 | 10.2749 |
| be_1r | 51 | -9.9707 | -0.1955 | 0.5283 | 14.8952 |
| partial_1r | 49 | -0.7422 | -0.0151 | 0.9423 | 8.3285 |
| trail_1_5atr | 70 | -15.0569 | -0.2151 | 0.4020 | 17.4703 |
| be_1r_trail | 56 | -7.4222 | -0.1325 | 0.6922 | 12.0848 |
| partial_be_trail | 56 | -5.0038 | -0.0894 | 0.7895 | 10.2166 |

Train-selected variant: `partial_1r`

### Out-of-sample exit variants

| Variant | Trades | Net R | Net USD | PF | Max DD R | Expectancy R | Bootstrap low |
|---|---:|---:|---:|---:|---:|---:|---:|
| baseline | 132 | 18.9146 | 396.0106 | 1.2750 | 11.9900 | 0.1433 | -0.0781 |
| be_1r | 142 | 4.6084 | 36.6396 | 1.0287 | 17.0981 | 0.0325 | -0.1592 |
| partial_1r | 131 | 16.0412 | 339.0814 | 1.2713 | 13.6882 | 0.1225 | -0.0860 |
| trail_1_5atr | 169 | -7.8849 | -194.3616 | 0.8466 | 17.0076 | -0.0467 | -0.1797 |
| be_1r_trail | 150 | 0.6530 | -47.0411 | 0.9659 | 14.1308 | 0.0044 | -0.1740 |
| partial_be_trail | 150 | 0.2301 | -60.6057 | 0.9560 | 13.0773 | 0.0015 | -0.1631 |

### Defaults chosen from OOS results

- News blackout default: `True` — OOS net R improved without a material drawdown increase.
- Exit variant default: `baseline` — Train-selected exits did not improve OOS results enough to enable by default.
- Regime brain default: `shadow` — Regime brain stays in shadow mode because it did not beat the unfiltered baseline OOS.

### Per-window net R

| Window | (a) Unfiltered baseline | (b) Current live gates | (c) Unfiltered + news blackout | (c2) Live gates + news blackout | (d) Unfiltered + train-selected exits | (e) Unfiltered + regime gate | (f) News + exits + regime gate |
|---|---:|---:|---:|---:|---:|---:|---:|
| 2025-06..2025-08 | 1.8280 | -0.5497 | 1.8280 | -0.5497 | 1.4570 | 0.2674 | 0.0534 |
| 2025-09..2025-11 | 11.9704 | 1.3271 | 11.9704 | 1.3271 | 10.5228 | 6.3449 | 5.4086 |
| 2025-12..2026-02 | 1.7191 | 1.7478 | 1.7191 | 1.7478 | 2.7292 | 3.7062 | 5.1698 |
| 2026-03..2026-05 | -3.4965 | -0.3100 | -1.5356 | -0.3100 | -4.1874 | -3.4138 | -2.6672 |
| 2026-06..2026-08 | -3.6523 | -2.3458 | -3.6523 | -2.3458 | -4.3427 | -0.5438 | -1.6904 |
| 2026-09..2026-11 | 10.5459 | -0.4437 | 10.5459 | -0.4437 | 9.8623 | 2.4985 | 0.6977 |
