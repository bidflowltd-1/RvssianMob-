"""Scalp sizing and optional gates. Defaults follow the live $40 owner request."""
from __future__ import annotations

from math import floor, isfinite

from scalp_config import CONTRACTS


def round_volume(volume, step, minimum):
    if not isfinite(volume) or volume <= 0:
        return 0.0
    stepped = floor((volume + 1e-12) / step) * step
    if stepped + 1e-12 < minimum:
        return 0.0
    return round(stepped, 8)


def size_scalp_volume(symbol, equity, risk_percent, entry, stop, config, volume_min=None, volume_step=None):
    """Risk-based lots, then fall back to the broker minimum when requested."""
    spec = CONTRACTS[symbol]
    minimum = float(volume_min if volume_min is not None else spec['volume_min'])
    step = float(volume_step if volume_step is not None else spec['volume_step'])
    stop_distance = abs(float(entry) - float(stop))
    risk_cash = float(equity) * float(risk_percent) / 100.0
    per_lot = stop_distance * spec['contract_size']
    raw = (risk_cash / per_lot) if per_lot > 0 else 0.0
    sized = round_volume(raw, step, minimum)
    used_fallback = False
    if config.get('sizing_mode', 'fixed') == 'fixed':
        sized = float(config.get('fixed_lot', minimum) or minimum)
        if sized < minimum:
            sized = minimum
        used_fallback = True
    elif sized <= 0 and config.get('use_min_lot_fallback', True):
        sized = minimum
        used_fallback = True
    return dict(volume=sized, raw=raw, risk_cash=risk_cash, fallback=used_fallback, minimum=minimum)


def margin_required(symbol, volume, price, leverage):
    spec = CONTRACTS[symbol]
    lev = float(leverage or 1.0)
    if lev <= 0:
        return float('inf')
    return spec['contract_size'] * float(volume) * float(price) / lev


def optional_block(config, state, features, now_ms, mode, symbol):
    """Return a skip reason when an optional gate is switched on."""
    if config.get('enforce_spread_percentile') and features['spread_percentile'] > config.get('spread_percentile_ceiling', 0.9):
        return 'Spread is above the configured percentile ceiling.'
    if config.get('enforce_max_concurrent'):
        if state['open_count'] >= int(config.get('max_concurrent', 1)):
            return 'Configured concurrent scalp position cap is reached.'
    if config.get('enforce_max_trades_per_hour'):
        hour = [stamp for stamp in state['trade_times'] if now_ms - stamp < 3_600_000]
        if len(hour) >= int(config.get('max_trades_per_hour', 30)):
            return 'Configured hourly scalp trade cap is reached.'
    if config.get('enforce_max_trades_per_day'):
        day = now_ms // 86_400_000
        today = [stamp for stamp in state['trade_times'] if stamp // 86_400_000 == day]
        if len(today) >= int(config.get('max_trades_per_day', 120)):
            return 'Configured daily scalp trade cap is reached.'
    if config.get('enforce_loss_cooldown') and state.get('cooldown_until', 0) > now_ms:
        return 'Consecutive-loss cooldown is active.'
    if config.get('enforce_daily_scalp_loss_stop'):
        limit = state['day_start_equity'] * float(config.get('daily_scalp_loss_percent', 2.0)) / 100.0
        if state['day_pnl'] <= -limit:
            return 'Daily scalp loss stop is active.'
    if config.get('enforce_latency_kill') and state.get('last_latency_ms', 0) > config.get('latency_kill_ms', 800):
        return 'Latency kill switch is active.'
    if config.get('enforce_slippage_kill'):
        ceiling = (config.get('slippage_kill_points') or {}).get(symbol, 80)
        if state.get('last_slippage_points', 0) > ceiling:
            return 'Slippage kill switch is active.'
    if config.get('news_blackout', True) and features.get('news_blackout') and symbol == 'XAUUSDm':
        return 'News blackout is active.'
    from lot_policy import dollar_block
    blocked = dollar_block(state.get('day_loss_usd', 0.0), state.get('batch_loss_usd', 0.0),
                           config.get('max_loss_per_day_usd'), config.get('max_loss_per_batch_usd'))
    if blocked:
        return blocked
    return None


def note_close(config, state, net_cash, now_ms):
    state['day_pnl'] += net_cash
    if net_cash < 0:
        state['loss_streak'] = state.get('loss_streak', 0) + 1
    else:
        state['loss_streak'] = 0
    if (config.get('enforce_loss_cooldown')
            and state['loss_streak'] >= int(config.get('loss_cooldown_count', 3))):
        state['cooldown_until'] = now_ms + int(config.get('loss_cooldown_ms', 300_000))
        state['loss_streak'] = 0
