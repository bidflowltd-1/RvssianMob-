"""Compare Fibonacci entry triggers on closed MT5 candles without order submission."""
import json
from bisect import bisect_right
from pathlib import Path

import MetaTrader5 as mt5

from analyzer import Candle, structure_context
from market_observation import fib_watch
from outcome_model import MAX_HOLD, trade_outcome
from personal_strategy import summary
from training import closed_rates


def load(symbol, timeframe, limit, point):
    return [Candle(int(r["time"]), float(r["open"]), float(r["high"]), float(r["low"]),
                   float(r["close"]), float(r["spread"]) * point)
            for r in closed_rates(mt5, symbol, timeframe, limit)]


def replay(candles, hourly, four_hourly, period=900, *, split_at=None, compare_reversal=False):
    if len(candles) < 100 or min(len(hourly), len(four_hourly)) < 32:
        raise ValueError("Insufficient closed history for replay.")
    max_hold = MAX_HOLD * 900 // period
    times = [bar.time + period for bar in candles]
    h1 = structure_context(hourly, 3600, times)
    h4 = structure_context(four_hourly, 14400, times)
    hour_ends = [bar.time + 3600 for bar in hourly]
    split = len(candles) * 3 // 4
    if split_at is not None:
        split = bisect_right(times, split_at)
        if not max_hold < split < len(candles) - max_hold:
            raise ValueError("Insufficient history on either side of the comparison date.")
    results = {}
    seen = set()
    dirty = set()
    for label, start, end in (("earlier", 0, split), ("holdout", split, len(candles))):
        policies = ("touch_then_next_open", "close_confirmation")
        if compare_reversal:
            policies = ("close_confirmation", "uno_reverse", "uno_h1")
        trades = {key: [] for key in policies}
        signals = dict.fromkeys(policies, 0)
        busy = dict.fromkeys(policies, -1)
        pending_h1 = None
        hourly_checks = dict(requested=0, confirmed=0)
        for i in range(start, end):
            bar, side = candles[i], h1[i]
            at = times[i]
            if pending_h1:
                frozen, due = pending_h1
                direction = frozen["direction"]
                broken = bar.low <= frozen["stop"] if direction == 1 else bar.high >= frozen["stop"]
                if broken or side != direction or h4[i] != direction or at > due:
                    pending_h1 = None
                elif at == due:
                    pending_h1 = None
                    k = bisect_right(hour_ends, at) - 1
                    if k >= 0 and hour_ends[k] == at:
                        hour = hourly[k]
                        lo, hi = frozen["zone"]
                        intact = hour.low > frozen["stop"] if direction == 1 else hour.high < frozen["stop"]
                        if intact and lo <= hour.close <= hi and direction*(hour.close-hour.open) > 0:
                            hourly_checks["confirmed"] += 1
                            if i > busy["uno_h1"] and i + max_hold < end:
                                signals["uno_h1"] += 1
                                out = trade_outcome(candles, i, frozen, end, period=period, max_hold=max_hold)
                                if out:
                                    busy["uno_h1"] = out["exit_index"]
                                    trades["uno_h1"].append(out["net_r"])
            if side not in (-1, 1):
                continue
            count = bisect_right(hour_ends, times[i])
            zone = fib_watch(hourly[max(0, count-120):count], side, bar)
            if not zone:
                continue
            origin, target = zone["origin"], zone["end"]
            key = side, zone["origin_time"], zone["end_time"]
            if zone["status"].startswith("Invalidated"):
                dirty.add(key)
                continue
            if side != h4[i] or key in dirty or zone["status"] == "Watching":
                continue
            lower, upper = sorted((zone["levels"]["50%"], zone["levels"]["78.6%"]))
            setup = dict(direction=side, stop=origin, target=target, zone=(lower, upper))
            for policy in policies:
                if policy in ("close_confirmation", "uno_reverse", "uno_h1") and not zone["status"].startswith("Confirmed"):
                    continue
                if policy in ("uno_reverse", "uno_h1"):
                    if i == 0 or bar.time - candles[i-1].time != period:
                        continue
                    trigger = candles[i-1].high if side == 1 else candles[i-1].low
                    if side * (bar.close - trigger) <= 0:
                        continue
                opportunity = policy, key
                if opportunity in seen:
                    continue
                if i + max_hold >= end:
                    continue
                seen.add(opportunity)
                if i <= busy[policy]:
                    continue
                if policy == "uno_h1":
                    if pending_h1:
                        continue
                    last_hour = hourly[count-1]
                    if side*(last_hour.close-last_hour.open) <= 0:
                        due = (at//3600 + 1)*3600
                        pending_h1 = setup, due
                        hourly_checks["requested"] += 1
                        continue
                signals[policy] += 1
                outcome = trade_outcome(candles, i, setup, end, period=period, max_hold=max_hold)
                if outcome:
                    busy[policy] = outcome["exit_index"]
                    trades[policy].append(outcome["net_r"])
        results[label] = {key: dict(signals=signals[key], **summary(trades[key])) for key in policies}
        if compare_reversal:
            results[label]["uno_h1"]["hourly_checks"] = hourly_checks
    return dict(period=period, bars=len(candles), first=candles[0].time, holdout=candles[split].time,
                last=candles[-1].time, results=results)


if __name__ == "__main__":
    if not mt5.initialize():
        raise SystemExit(f"MT5 connection failed: {mt5.last_error()}")
    destination = Path(__file__).resolve().parent / "private" / "fib-validation"
    destination.mkdir(exist_ok=True)
    try:
        for symbol in ("XAUUSDm", "BTCUSDm"):
            if not mt5.symbol_select(symbol, True):
                raise RuntimeError(f"{symbol} unavailable")
            point = mt5.symbol_info(symbol).point
            hourly = load(symbol, mt5.TIMEFRAME_H1, 43848, point)
            four_hourly = load(symbol, mt5.TIMEFRAME_H4, 11040, point)
            for label, frame, period in (("M15", mt5.TIMEFRAME_M15, 900),
                                          ("M5", mt5.TIMEFRAME_M5, 300)):
                candles = load(symbol, frame, 175392, point)
                result = replay(candles, hourly, four_hourly, period)
                path = destination / f"{symbol}-{label}-audited-replay.json"
                path.write_text(json.dumps(result, indent=2), encoding="utf-8")
                print(f"{symbol} {label}: {result}", flush=True)
    finally:
        mt5.shutdown()
