"""Paper-only comparison of immediate and discounted BTC Uno Reverse entries."""
import json
from bisect import bisect_right
from pathlib import Path
from statistics import median
import MetaTrader5 as mt5
from analyzer import structure_context
from fib_replay import load
from market_observation import fib_watch
from outcome_model import MAX_HOLD, trade_outcome
from personal_strategy import summary


def market_read(bars, i, side):
    recent = bars[i-20:i+1]
    ranges = [max(b.high-b.low, abs(b.high-a.close), abs(b.low-a.close))
              for a, b in zip(recent, recent[1:])]
    normal = median(ranges[:-1])
    leg = recent[-7:]
    travel = sum(abs(b.close-a.close) for a,b in zip(leg, leg[1:]))
    efficiency = side*(leg[-1].close-leg[0].close)/travel if travel else 0.
    expansion = ranges[-1]/normal if normal else float("inf")
    return expansion, efficiency


def evaluate(bars, hours, four):
    times = [b.time+900 for b in bars]
    h1 = structure_context(hours, 3600, times)
    h4 = structure_context(four, 14400, times)
    hour_ends = [h.time+3600 for h in hours]
    policies = ("immediate", "deeper_close", "adaptive")
    split = 3*len(bars)//4
    output = {}
    seen = set()
    for label, start, end in (("earlier", 20, split), ("holdout", split, len(bars))):
        values = {p: [] for p in policies}
        busy = dict.fromkeys(policies, -1)
        chosen_wait = signals = 0
        for i in range(start, end-MAX_HOLD-4):
            side = h1[i]
            if side not in (-1, 1) or side != h4[i] or bars[i].time-bars[i-20].time != 20*900:
                continue
            b = bars[i]
            k = bisect_right(hour_ends, times[i])
            z = fib_watch(hours[max(0,k-120):k], side, b)
            if not z or not z["status"].startswith("Confirmed"):
                continue
            key = (z["origin_time"],z["end_time"])
            prev = bars[i-1]
            if key in seen or side*(b.close-(prev.high if side==1 else prev.low)) <= 0:
                continue
            seen.add(key)
            known = bisect_right(times, z["end_time"]+3*3600)
            if any((x.low <= z["origin"] if side==1 else x.high >= z["origin"]) for x in bars[known:i+1]):
                continue
            if z["end_time"]+3*3600 < bars[0].time:
                continue
            outer = z["levels"]["78.6%"]
            full = sorted((z["levels"]["50%"], outer))
            inner = sorted((z["levels"]["61.8%"], outer))
            expansion, efficiency = market_read(bars, i, side)
            wait = expansion > 1.5 or efficiency < .35
            signals += 1
            chosen_wait += wait
            for p in policies:
                if i <= busy[p]:
                    continue
                j = i
                band = full
                if p == "deeper_close" or (p=="adaptive" and wait):
                    # Commit to waiting immediately. Observe subsequent closes in order.
                    for j in range(i+1,i+5):
                        x = bars[j]
                        busy[p] = j
                        if (x.time != b.time+(j-i)*900 or h1[j]!=side or h4[j]!=side
                            or (x.low<=z["origin"] or x.high>=z["end"] if side==1
                                else x.high>=z["origin"] or x.low<=z["end"])):
                            break
                        if inner[0]<=x.close<=inner[1] and side*(b.close-x.close)>0:
                            band = [inner[0], min(inner[1], b.close)] if side==1 else [max(inner[0], b.close), inner[1]]
                            break
                    else:
                        continue
                    if band is full:
                        continue
                setup = dict(direction=side, stop=z["origin"],target=z["end"],zone=band)
                out = trade_outcome(bars,j,setup,end)
                if out:
                    busy[p] = out["exit_index"]
                    values[p].append(out["net_r"])
        output[label] = dict(confirmed=signals, adaptive_wait=chosen_wait,
                             strategies={p:summary(v) for p,v in values.items()})
    return dict(symbol="BTCUSDm",first=bars[0].time,split=bars[split].time,last=bars[-1].time,results=output)


if __name__ == "__main__":
    if not mt5.initialize() or not mt5.symbol_select("BTCUSDm",True):
        raise SystemExit(f"MT5 unavailable: {mt5.last_error()}")
    try:
        point=mt5.symbol_info("BTCUSDm").point
        frames=((mt5.TIMEFRAME_M15,175392),(mt5.TIMEFRAME_H1,43848),(mt5.TIMEFRAME_H4,11040))
        result=evaluate(*(load("BTCUSDm",frame,n,point) for frame,n in frames))
        dest=Path(__file__).resolve().parent/"private"/"fib-validation"/"btc-entry-study.json"
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.with_suffix(".tmp").write_text(json.dumps(result,indent=2))
        dest.with_suffix(".tmp").replace(dest)
    finally:
        mt5.shutdown()
