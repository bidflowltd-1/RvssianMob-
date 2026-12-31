# Adaptive scalp engine

This engine adds tick-level `scalp` and `instant_scalp` modes beside the existing Fibonacci Scalp and Instant batch engines. It does not remove those engines.

## Defaults the owner asked for

| Switch | Default | Meaning |
|---|---|---|
| Real USD fixed-lot profile | saved `fixed_usd_accounts` | Lots, batch USD and daily USD from **Settings → Risk limits**. Build 184 values are preserved and editable. |
| Default lot without a saved profile | `0.01` | Used when the account has no saved fixed-lot profile. |
| Percent budget, open-risk cap, drawdown breaker | not applied to fixed lots | These balance checks do not block a fixed-lot order. |
| `scalp_live_enabled.scalp.XAUUSDm` | on | Gold adaptive scalp may send live orders after the existing Scalp real-money approval. |
| `scalp_live_enabled.scalp.BTCUSDm` | off | Bitcoin adaptive scalp stays off until you enable it. |
| `scalp_live_enabled.instant_scalp.*` | off | Instant adaptive mode stays off unless walk-forward shows a net out-of-sample edge after costs. |
| `edge_margin` | `0` | Trade when predicted net edge is at least zero after costs. |
| Frequency caps, spread-percentile ceiling, loss cooldown, daily scalp percent stop, latency/slippage kill switches | off | Optional. Turn them on in `private/adaptive-scalp.json` if you want them later. |

Every order still carries a broker-side stop-loss. MT5 margin and `order_check` still apply. Paper mode still works. Main still starts disarmed.

## How to turn switches on

1. Open **Settings → Risk limits**.
2. On a real USD account, choose **Fixed lots · USD limits**.
3. Edit lots, batch loss and daily loss. Saved build 184 amounts are already filled in.
4. Save limits. Saving does not arm a bot.

Adaptive scalp live flags live in `private/adaptive-scalp.json` after the first start. Gold `scalp` defaults on. Real adaptive scalp orders still need the existing **REAL Scalp** approval on the Scalp Controls page.

## Research

```
python scalp_walk_forward.py --cache private/history --from 2024-12 --to 2026-11 --jobs 4 --sensitivity --out research/scalp-walk-forward
```

The backtest uses Exness public ticks, bid/ask fills, latency, slippage, commission and swap. Walk-forward windows are causal. Hyperparameters are frozen before out-of-sample scoring.
