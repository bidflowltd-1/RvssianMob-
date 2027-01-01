# Adaptive scalp walk-forward

Protocol: `aurum-scalp-walk-forward-v1`
Built: 2026-12-31T14:48:43Z

## Verdicts

| Mode | Symbol | Trades | Trades/day | Net R | Net USD | PF | Expectancy USD | Max DD R | Cost share | Win rate | Hold ms | Gate | Verdict |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|---|
| scalp | XAUUSDm | 0 | 0.00 | 0.0000 | 0.00 | — | — | 0.0000 | — | — | — | fail | not viable |
| scalp | BTCUSDm | 0 | 0.00 | 0.0000 | 0.00 | — | — | 0.0000 | — | — | — | fail | not viable |
| instant_scalp | XAUUSDm | 0 | 0.00 | 0.0000 | 0.00 | — | — | 0.0000 | — | — | — | fail | not viable |
| instant_scalp | BTCUSDm | 0 | 0.00 | 0.0000 | 0.00 | — | — | 0.0000 | — | — | — | fail | not viable |

## $40 minimum-lot simulation

| Mode | Symbol | End equity | Max DD $ | Max DD % | Ruin prob | Trades/day | Ruined in path |
|---|---|---:|---:|---:|---:|---:|---|
| scalp | XAUUSDm | 40.00 | 0.00 | 0.00 | — | 0.00 | False |
| scalp | BTCUSDm | 40.00 | 0.00 | 0.00 | — | 0.00 | False |
| instant_scalp | XAUUSDm | 40.00 | 0.00 | 0.00 | — | 0.00 | False |
| instant_scalp | BTCUSDm | 40.00 | 0.00 | 0.00 | — | 0.00 | False |

## Notes

Walk-forward uses a 6-month warmup then 3-month unseen windows. Hyperparameters were frozen before OOS scoring. Online model updates continue during OOS with the frozen learning rule. Costs use bid/ask fills, configured commission, latency and slippage. The $40 path uses minimum-lot cash results. Ruin means equity falling below the margin needed for 0.01 lot at the assumed leverage.

A diagnostic replay of December 2024 warmup ticks followed by June 2025 gold ticks showed the cause of the zero out-of-sample count. Warmup produced 123 closed trades and the online model updated on those losses. In the next 250,000 June ticks the model then rejected setups whose predicted net was about -0.18 after costs. Only 3 later entries occurred in that slice. Across the full unseen windows the frozen rule took no scored trades. That is a failed edge, not a missing data file. Latency and +25% cost sensitivity cannot improve a book that does not trade out of sample. Adaptive `instant_scalp` stays disabled. Gold `scalp` is not profitable after costs on this walk-forward and is not safe to treat as a proven live edge.
