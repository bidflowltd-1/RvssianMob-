"""Past-only gap-aware M15 regime classification for shadow research."""
from math import isfinite
from personal_v2 import PERIOD, regime

MIN_RECENT = 12
MAX_MISSING = 8
HISTORY_BARS = 14 * 96

def classify(bars, i):
    """Return (regime, data quality reason); never fill missing candles.
    A short recurring break is inferred from two earlier matching UTC gaps,
    not assumed to be an official exchange session. Unverified gaps remain blocked.
    """
    if i < 40:
        return "unknown", "insufficient history"
    start = i-39
    window = bars[start:i+1]
    if any(not all(isfinite(x) for x in (b.open,b.high,b.low,b.close))
           or b.high < max(b.open,b.close,b.low)
           or b.low > min(b.open,b.close,b.high) for b in window):
        return "unknown", "invalid OHLC"
    gaps = [(start+j, b.time-a.time) for j,(a,b) in enumerate(zip(window,window[1:]),1)
            if b.time-a.time != PERIOD]
    if not gaps:
        state = regime(bars,i)
        return state, "continuous" if state != "unknown" else "invalid range"
    if any(d <= 0 or d % PERIOD for _,d in gaps):
        return "unknown", "invalid timestamps"
    if sum(d//PERIOD-1 for _,d in gaps) > MAX_MISSING:
        return "unknown", "long or excessive gaps"
    if i-gaps[-1][0]+1 < MIN_RECENT:
        return "unknown", "reopening warm-up"
    for pos, delta in gaps:
        previous = bars[pos-1]
        days = set()
        lo = max(1,pos-HISTORY_BARS)
        for k in range(lo,pos):
            a,b = bars[k-1],bars[k]
            if (b.time-a.time == delta and a.time%86400 == previous.time%86400
                    and a.time//86400 < previous.time//86400
                    and previous.time-a.time <= 14*86400):
                days.add(a.time//86400)
        if len(days) < 2:
            return "unknown", "unverified historical gap"
    widths = [b.high-b.low for b in window]
    old = sum(widths[:30])/30
    if old <= 0:
        return "unknown", "invalid range"
    ratio = sum(widths[30:])/10/old
    # Exclude discontinuous price jumps from directional efficiency.
    changes = [b.close-a.close for a,b in zip(window[-20:],window[-19:])
               if b.time-a.time == PERIOD]
    travel = sum(abs(x) for x in changes)
    move = sum(changes)
    efficiency = abs(move)/travel if travel else 0.
    if ratio < .65:
        state = "compression"
    elif ratio > 1.6:
        state = "volatile"
    elif efficiency >= .50:
        state = "bullish" if move > 0 else "bearish"
    elif efficiency <= .25:
        state = "range"
    else:
        state = "transition"
    return state, "recurring short break"
