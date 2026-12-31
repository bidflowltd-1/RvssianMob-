"""Dashboard snapshot for news blackout, gold regime and the shadow model."""
from __future__ import annotations

import time
from pathlib import Path

from analyzer import Candle
from news_calendar import NewsCalendar
from regime_brain import MacroStore, NetReturnModel, classify_regime, feature_vector
from upgrade_defaults import (EXIT_MANAGEMENT_ENABLED, EXIT_VARIANT, NEWS_BLACKOUT_ENABLED,
                              NEWS_FLATTEN, NEWS_POST_MINUTES, NEWS_PRE_MINUTES,
                              NEWS_TIGHTEN, REGIME_GATE_THRESHOLD, REGIME_MODE)

_CALENDAR = None
_MODEL = NetReturnModel()
_MACRO = None


def calendar(cache_path):
    global _CALENDAR
    if _CALENDAR is None:
        _CALENDAR = NewsCalendar(cache_path=cache_path, pre_minutes=NEWS_PRE_MINUTES,
                                 post_minutes=NEWS_POST_MINUTES, flatten=NEWS_FLATTEN,
                                 tighten=NEWS_TIGHTEN)
    return _CALENDAR


def _candles_from_report(report):
    # Analyzer reports keep counts, not the raw series. Callers pass candles separately.
    return None


def snapshot(cache_dir, candles=None, hourly=None, four_hourly=None, now=None, side=1):
    now = time.time() if now is None else now
    cache_dir = Path(cache_dir)
    news = calendar(cache_dir / 'news_calendar_cache.json')
    try:
        news_status = news.refresh_live(now)
    except Exception as exc:
        news.available = False
        news.warning = str(exc)
        news_status = news.status(now)
    news_status['enabled'] = NEWS_BLACKOUT_ENABLED
    news_status['blocks_entries'] = bool(NEWS_BLACKOUT_ENABLED and news_status.get('active'))
    regime = dict(label='unknown', trend='unknown', volatility='unknown')
    prediction = None
    features = None
    if candles and len(candles) > 40:
        index = len(candles) - 1
        regime = classify_regime(candles, index)
        global _MACRO
        if _MACRO is None:
            _MACRO = MacroStore()
        features, regime = feature_vector(candles, index, hourly, four_hourly, _MACRO, side)
        _fit_shadow(candles, hourly, four_hourly)
        prediction = _MODEL.predict(features)
    gate = REGIME_MODE == 'gate'
    allow = True if not gate or prediction is None else prediction > REGIME_GATE_THRESHOLD
    return dict(
        news=news_status,
        regime=regime,
        model=dict(
            mode=REGIME_MODE,
            shadow=REGIME_MODE != 'gate',
            prediction_net_r=prediction,
            trained=_MODEL.trained,
            samples=_MODEL.n,
            would_allow=allow,
            threshold=REGIME_GATE_THRESHOLD,
            macro_available=bool(_MACRO and _MACRO.available),
        ),
        exits=dict(enabled=EXIT_MANAGEMENT_ENABLED, variant=EXIT_VARIANT),
        defaults=dict(news_blackout=NEWS_BLACKOUT_ENABLED, exit_variant=EXIT_VARIANT,
                      regime_mode=REGIME_MODE),
    )


def entry_block_reason(brain, symbol='XAUUSDm'):
    if symbol != 'XAUUSDm':
        return None
    news = (brain or {}).get('news') or {}
    if news.get('blocks_entries'):
        return news.get('message') or 'News blackout is active.'
    model = (brain or {}).get('model') or {}
    if model.get('mode') == 'gate' and model.get('would_allow') is False:
        return 'Regime brain predicted non-positive net return after costs.'
    return None


def _fit_shadow(candles, hourly, four_hourly):
    """Fit the shadow net-R model on matured gold breakouts only."""
    from analyzer import LOOKBACK, SETUPS, signal
    from outcome_model import trade_outcome
    if _MODEL.trained or len(candles) < LOOKBACK + 50:
        return
    rows = []
    for index in range(LOOKBACK, len(candles) - 1):
        setup = signal(candles[index - LOOKBACK:index], candles[index], SETUPS[0])
        if setup.get('direction') not in (-1, 1):
            continue
        outcome = trade_outcome(candles, index, setup, len(candles))
        if not outcome:
            continue
        features, _ = feature_vector(candles, index, hourly, four_hourly, _MACRO, setup['direction'])
        rows.append((features, outcome['net_r']))
    _MODEL.fit(rows)


def candles_from_mt5(adapter, count=800):
    bars = adapter.mt5.copy_rates_from_pos(adapter.symbol, adapter.mt5.TIMEFRAME_M15, 1, count)
    if bars is None or len(bars)==0:
        return []
    info = adapter.mt5.symbol_info(adapter.symbol)
    if not info or not info.point > 0:
        raise RuntimeError('Cannot confirm broker point size.')
    rows = []
    for bar in bars:
        rows.append(Candle(int(bar['time']), float(bar['open']), float(bar['high']),
                           float(bar['low']), float(bar['close']),
                           float(bar['spread']) * info.point))
    return rows
