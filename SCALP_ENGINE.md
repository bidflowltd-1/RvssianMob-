# Adaptive scalp engine

This engine adds tick-level `scalp` and `instant_scalp` modes beside the existing Fibonacci Scalp and Instant batch engines. It does not remove those engines.

## Defaults the owner asked for

| Switch | Default | Meaning |
|---|---|---|
| `sizing_mode` | `fixed` | Main, Scalp and Instant use a fixed lot unless you choose percent-risk sizing. |
| `fixed_lot` | `0.01` | Default lot for all three engines. |
| `max_loss_per_day_usd` | unset | Unlimited until you set a dollar amount. |
| `max_loss_per_batch_usd` | unset | Unlimited until you set a dollar amount. |
| `batch_size` | `4` | Main and adaptive scalp treat a batch as this many consecutive trades. Instant already has its own batch approvals. |
| `enforce_percent_risk` | off | Daily percent budget does not block a fixed 0.01-lot trade. |
| `enforce_account_open_risk_cap` | off | Open-risk cap does not block scalp or fixed-lot entries. |
| `enforce_equity_drawdown_breaker` | off | Drawdown breaker does not block scalp or fixed-lot entries. |
| `scalp_live_enabled.scalp.XAUUSDm` | on | Gold adaptive scalp may send live orders after the existing Scalp real-money approval. |
| `scalp_live_enabled.scalp.BTCUSDm` | off | Bitcoin adaptive scalp stays off until you enable it. |
| `scalp_live_enabled.instant_scalp.*` | off | Instant adaptive mode stays off unless walk-forward shows a net out-of-sample edge after costs. |
| `edge_margin` | `0` | Trade when predicted net edge is at least zero after costs. |
| Frequency caps, spread-percentile ceiling, loss cooldown, daily scalp percent stop, latency/slippage kill switches | off | Optional. Turn them on in `private/adaptive-scalp.json` if you want them later. |

Every order still carries a broker-side stop-loss. MT5 margin and `order_check` still apply. Paper mode still works. Main still starts disarmed.

## How to turn switches on

1. Open the dashboard Risk limits panel.
2. Leave **Fixed lot** selected and `0.01` unless you want percent-risk sizing.
3. Optionally type a daily or batch dollar loss limit. Leave the field empty for unlimited.
4. Tick a re-enable box only if you want the older percent budget, open-risk cap or drawdown breaker to block entries again.
5. Save limits.

Adaptive scalp live flags live in `private/adaptive-scalp.json` after the first start. Gold `scalp` defaults on. Real adaptive scalp orders still need the existing **REAL Scalp** approval on the Scalp Controls page.

## Research

```
python scalp_walk_forward.py --cache private/history --from 2024-12 --to 2026-11 --jobs 4 --sensitivity --out research/scalp-walk-forward
```

The backtest uses Exness public ticks, bid/ask fills, latency, slippage, commission and swap. Walk-forward windows are causal. Hyperparameters are frozen before out-of-sample scoring.
