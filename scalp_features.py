"""Incremental tick microstructure features. Each update is O(1) amortized."""
from __future__ import annotations

from collections import deque
from math import log, sqrt


SESSION_NAMES = (
    (0, 7, 'asia'),
    (7, 12, 'london'),
    (12, 16, 'overlap'),
    (16, 21, 'newyork'),
    (21, 24, 'late'),
)


def session_name(hour_utc):
    for start, end, name in SESSION_NAMES:
        if start <= hour_utc < end:
            return name
    return 'late'


class TickFeatureEngine:
    """Causal per-tick features. No DataFrame rebuilds."""

    __slots__ = (
        'symbol', 'window_ms', 'high_low_ms', 'spread_bins', 'spread_hist',
        'spread_ring', 'spread_sum', 'tick_times', 'mids', 'mid_times',
        'ret_sq', 'ret_sum', 'directions', 'dir_sum', 'slope_mids',
        'highs', 'lows', 'session_day', 'vwap_pv', 'vwap_n', 'last',
        'tick_count', 'news_blackout',
    )

    def __init__(self, symbol, window_ms=30_000, high_low_ms=60_000, spread_window=256):
        self.symbol = symbol
        self.window_ms = int(window_ms)
        self.high_low_ms = int(high_low_ms)
        self.spread_bins = 32
        self.spread_hist = [0] * self.spread_bins
        self.spread_ring = deque(maxlen=spread_window)
        self.spread_sum = 0.0
        self.tick_times = deque()
        self.mids = deque()
        self.mid_times = deque()
        self.ret_sq = deque()
        self.ret_sum = 0.0
        self.directions = deque()
        self.dir_sum = 0
        self.slope_mids = deque()
        self.highs = deque()
        self.lows = deque()
        self.session_day = None
        self.vwap_pv = 0.0
        self.vwap_n = 0
        self.last = None
        self.tick_count = 0
        self.news_blackout = False

    def _spread_bucket(self, spread, mid):
        scale = mid * 1e-6
        if scale < 1e-8:
            scale = 1e-8
        unit = spread / scale
        if unit <= 1.0:
            return 0
        # 1.35 ** n buckets; log is O(1) and keeps gold and bitcoin comparable.
        bucket = int(log(unit) / 0.30010459245033816)  # log(1.35)
        if bucket < 0:
            return 0
        if bucket >= self.spread_bins:
            return self.spread_bins - 1
        return bucket

    def _percentile(self, spread, mid):
        if not self.spread_ring:
            return 0.5
        bucket = self._spread_bucket(spread, mid)
        below = sum(self.spread_hist[:bucket])
        return (below + 0.5 * self.spread_hist[bucket]) / len(self.spread_ring)

    def update(self, time_ms, bid, ask, news_blackout=False):
        time_ms = int(time_ms)
        bid = float(bid)
        ask = float(ask)
        if not (bid > 0 and ask >= bid):
            return None
        mid = 0.5 * (bid + ask)
        spread = ask - bid
        day = time_ms // 86_400_000
        if self.session_day != day:
            self.session_day = day
            self.vwap_pv = 0.0
            self.vwap_n = 0
        self.vwap_pv += mid
        self.vwap_n += 1
        vwap = self.vwap_pv / self.vwap_n

        if len(self.spread_ring) == self.spread_ring.maxlen:
            old_spread, old_mid = self.spread_ring[0]
            self.spread_hist[self._spread_bucket(old_spread, old_mid)] -= 1
            self.spread_sum -= old_spread
        self.spread_ring.append((spread, mid))
        self.spread_hist[self._spread_bucket(spread, mid)] += 1
        self.spread_sum += spread

        prev_mid = self.mids[-1] if self.mids else mid
        direction = 0 if mid == prev_mid else (1 if mid > prev_mid else -1)
        ret = 0.0 if prev_mid <= 0 else (mid - prev_mid) / prev_mid

        self.tick_times.append(time_ms)
        self.mids.append(mid)
        self.mid_times.append(time_ms)
        self.ret_sq.append(ret * ret)
        self.ret_sum += ret * ret
        self.directions.append(direction)
        self.dir_sum += direction
        self.slope_mids.append(mid)

        cutoff = time_ms - self.window_ms
        while self.tick_times and self.tick_times[0] < cutoff:
            self.tick_times.popleft()
        while self.mid_times and self.mid_times[0] < cutoff:
            self.mid_times.popleft()
            self.mids.popleft()
            gone = self.ret_sq.popleft()
            self.ret_sum -= gone
            self.dir_sum -= self.directions.popleft()
            self.slope_mids.popleft()

        hl_cut = time_ms - self.high_low_ms
        while self.highs and self.highs[0][0] < hl_cut:
            self.highs.popleft()
        while self.lows and self.lows[0][0] < hl_cut:
            self.lows.popleft()
        while self.highs and self.highs[-1][1] <= mid:
            self.highs.pop()
        while self.lows and self.lows[-1][1] >= mid:
            self.lows.pop()
        self.highs.append((time_ms, mid))
        self.lows.append((time_ms, mid))

        n = len(self.tick_times)
        span_s = max((self.tick_times[-1] - self.tick_times[0]) / 1000.0, 1e-3) if n > 1 else 1.0
        velocity = n / span_s
        realized = sqrt(max(self.ret_sum, 0.0) / max(len(self.ret_sq), 1))
        imbalance = self.dir_sum / max(len(self.directions), 1)
        if len(self.slope_mids) >= 2:
            slope = (self.slope_mids[-1] - self.slope_mids[0]) / max(len(self.slope_mids) - 1, 1)
        else:
            slope = 0.0
        recent_high = self.highs[0][1]
        recent_low = self.lows[0][1]
        hour = (time_ms // 3_600_000) % 24
        features = dict(
            time_ms=time_ms,
            bid=bid,
            ask=ask,
            mid=mid,
            spread=spread,
            spread_percentile=self._percentile(spread, mid),
            tick_velocity=velocity,
            tick_intensity=float(n),
            realized_vol=realized,
            imbalance=imbalance,
            slope=slope,
            vwap=vwap,
            vwap_distance=(mid - vwap) / max(mid, 1e-12),
            recent_high=recent_high,
            recent_low=recent_low,
            high_distance=(recent_high - mid) / max(mid, 1e-12),
            low_distance=(mid - recent_low) / max(mid, 1e-12),
            hour_utc=hour,
            session=session_name(hour),
            news_blackout=bool(news_blackout),
            ticks=self.tick_count + 1,
        )
        self.tick_count += 1
        self.news_blackout = bool(news_blackout)
        self.last = features
        return features


def batch_features(ticks, symbol, window_ms=30_000, high_low_ms=60_000):
    """Reference path used only by tests: replay ticks through the same engine."""
    engine = TickFeatureEngine(symbol, window_ms=window_ms, high_low_ms=high_low_ms)
    rows = []
    for time_ms, bid, ask in ticks:
        rows.append(engine.update(time_ms, bid, ask))
    return rows
