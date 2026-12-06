"""Closed-candle market observation for Aurum's paper analyzer."""

from bisect import bisect_right
from statistics import median


def fib_watch(hourly, direction, bar):
    """Use the latest adjacent opposite confirmed H1 pivots as a watch zone."""
    if not direction:
        return None
    pivots = []
    for i in range(2, len(hourly) - 2):
        candle = hourly[i]
        neighbors = hourly[i - 2:i] + hourly[i + 1:i + 3]
        high = all(candle.high > other.high for other in neighbors)
        low = all(candle.low < other.low for other in neighbors)
        if high != low:
            pivots.append((1 if high else -1, candle.high if high else candle.low, candle.time))
    if len(pivots) < 2 or (pivots[-2][0], pivots[-1][0]) != (-direction, direction):
        return None
    origin, end = pivots[-2][1], pivots[-1][1]
    distance = end - origin
    if distance * direction <= 0:
        return None
    levels = {"50%": end - .5 * distance, "61.8%": end - .618 * distance,
              "78.6%": end - .786 * distance, "100%": origin}
    lower, upper = sorted((levels["50%"], levels["78.6%"]))
    if (bar.low <= origin if direction == 1 else bar.high >= origin):
        status = "Invalidated: candle touched 100%"
    elif lower <= bar.close <= upper:
        status = "Confirmed: candle closed inside 50%-78.6%"
    elif bar.low <= upper and bar.high >= lower:
        status = "Waiting: candle touched the band but closed outside"
    else:
        status = "Watching"
    return dict(levels=levels, origin=origin, end=end, direction=direction, status=status,
                origin_time=pivots[-2][2], end_time=pivots[-1][2])


def observe(candles, hourly, h1, h4, personal, strategies):
    bar = candles[-1]
    at = bar.time + 900
    hour_count = bisect_right(hourly, at - 3600, key=lambda candle: candle.time)
    aligned = h1 if h1 in (-1, 1) and h1 == h4 else None
    previous = candles[-21:-1]
    recent = candles[-20:]
    range_typical = median(c.high - c.low for c in recent)
    candidates = sorted((item for item in personal["latest"] if item["qualifies"]),
                        key=lambda item: (item["mean_r"], item["probability"]), reverse=True)
    return dict(
        time=at, h1=h1, h4=h4, close=bar.close,
        range_high=max(c.high for c in previous),
        range_low=min(c.low for c in previous),
        candle_range=bar.high - bar.low, median_range=range_typical,
        spread=bar.spread, median_spread=median(c.spread for c in recent),
        missing_recent_bars=sum(
            max(0, (right.time - left.time) // 900 - 1)
            for left, right in zip(recent, recent[1:])
        ),
        candidates=[dict(setup=item["name"], reason=item["signal"]["why"])
                    for item in strategies],
        decision="Qualified in shadow" if candidates else "Wait",
        reason=("Highest estimated net return among qualified Personal setups."
                if candidates else "H1 and H4 lack directional agreement." if not aligned
                else "No Personal setup passed the closed-candle and historical evidence checks."),
        selected=candidates[0] if candidates else None,
        fib=fib_watch(hourly[max(0, hour_count - 120):hour_count], aligned, bar),
    )
