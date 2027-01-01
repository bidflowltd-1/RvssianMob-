"""Adaptive scalp engine defaults and config loading.

Frequency and gating limits stay in the config so they can be switched on later.
They default off. Gold `scalp` live trading defaults on. Instant scalp live
defaults stay off until a frozen walk-forward report shows a net OOS edge.
"""
from __future__ import annotations

import json
from copy import deepcopy
from pathlib import Path

MODES = ('scalp', 'instant_scalp')
SYMBOLS = ('XAUUSDm', 'BTCUSDm')
MAGIC = 526044
CONFIG_NAME = 'adaptive-scalp.json'

# Frozen before any out-of-sample scoring. Do not retune on test windows.
MODE_PARAMS = {
    'scalp': dict(
        hold_ms=180_000,
        feature_window_ms=30_000,
        high_low_window_ms=60_000,
        stop_vol_mult=2.4,
        target_r=1.15,
        min_stop_spread_mult=4.0,
        warmup_ticks=80,
    ),
    'instant_scalp': dict(
        hold_ms=20_000,
        feature_window_ms=8_000,
        high_low_window_ms=15_000,
        stop_vol_mult=1.8,
        target_r=0.90,
        min_stop_spread_mult=3.0,
        warmup_ticks=40,
    ),
}

CONTRACTS = {
    'XAUUSDm': dict(contract_size=100.0, point=0.001, volume_min=0.01, volume_step=0.01, digits=3),
    'BTCUSDm': dict(contract_size=1.0, point=0.01, volume_min=0.01, volume_step=0.01, digits=2),
}

# Standard-account defaults, matching walk_forward.DEFAULT_COSTS.
COSTS = {
    'commission_per_lot_side': {'XAUUSDm': 0.0, 'BTCUSDm': 0.0},
    'swap_usd_per_lot_night': {
        'XAUUSDm': {'long': -47.66, 'short': 0.0},
        'BTCUSDm': {'long': -11.24, 'short': 0.0},
    },
    'triple_swap_weekday': {'XAUUSDm': 2, 'BTCUSDm': 4},
    'rollover_hour_utc': 21,
    'slippage_fraction': 0.5,
    'contract_size': {'XAUUSDm': 100.0, 'BTCUSDm': 1.0},
    'point': {'XAUUSDm': 0.001, 'BTCUSDm': 0.01},
    'volume_min': {'XAUUSDm': 0.01, 'BTCUSDm': 0.01},
    'volume_step': {'XAUUSDm': 0.01, 'BTCUSDm': 0.01},
}

# Assumed Exness micro leverage for the $40 ruin study. Documented in the report.
DEFAULT_LEVERAGE = {'XAUUSDm': 2000.0, 'BTCUSDm': 2000.0}

DEFAULTS = {
    'paper_enabled': True,
    'scalp_live_enabled': {
        'scalp': {'XAUUSDm': True, 'BTCUSDm': False},
        'instant_scalp': {'XAUUSDm': False, 'BTCUSDm': False},
    },
    'risk_percent': 0.10,
    'sizing_mode': 'fixed',
    'fixed_lot': 0.01,
    'batch_size': 4,
    'max_loss_per_day_usd': None,
    'max_loss_per_batch_usd': None,
    'edge_margin': 0.0,
    'use_min_lot_fallback': True,
    'latency_ms': 150,
    'news_blackout': True,
    'require_stop_loss': True,
    'check_margin': True,
    'enforce_max_trades_per_hour': False,
    'max_trades_per_hour': 30,
    'enforce_max_trades_per_day': False,
    'max_trades_per_day': 120,
    'enforce_max_concurrent': False,
    'max_concurrent': 1,
    'enforce_spread_percentile': False,
    'spread_percentile_ceiling': 0.90,
    'enforce_loss_cooldown': False,
    'loss_cooldown_count': 3,
    'loss_cooldown_ms': 300_000,
    'enforce_daily_scalp_loss_stop': False,
    'daily_scalp_loss_percent': 2.0,
    'enforce_latency_kill': False,
    'latency_kill_ms': 800,
    'enforce_slippage_kill': False,
    'slippage_kill_points': {'XAUUSDm': 80, 'BTCUSDm': 1500},
    'enforce_account_open_risk_cap': False,
    'enforce_equity_drawdown_breaker': False,
    'model_lr': 0.05,
    'model_l2': 0.01,
    'model_decay': 0.995,
    'leverage': dict(DEFAULT_LEVERAGE),
}


def _merge(base, overlay):
    out = deepcopy(base)
    if not overlay:
        return out
    for key, value in overlay.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _merge(out[key], value)
        else:
            out[key] = value
    return out


def default_config():
    return deepcopy(DEFAULTS)


def live_enabled(config, mode, symbol):
    flags = (config or {}).get('scalp_live_enabled') or {}
    return bool((flags.get(mode) or {}).get(symbol))


def load_config(path=None):
    config = default_config()
    if path is None:
        return config
    path = Path(path)
    if not path.exists():
        return config
    payload = json.loads(path.read_text(encoding='utf-8'))
    if not isinstance(payload, dict):
        raise ValueError('Adaptive scalp config must be a JSON object.')
    return _merge(config, payload)


def save_config(path, config):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix('.tmp')
    temporary.write_text(json.dumps(config, indent=2, sort_keys=True) + '\n', encoding='utf-8')
    temporary.replace(path)


def mode_params(mode):
    if mode not in MODE_PARAMS:
        raise ValueError('Unknown scalp mode.')
    return dict(MODE_PARAMS[mode])
