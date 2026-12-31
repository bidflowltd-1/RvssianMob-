"""Optional gold-breakout exit management: partials, break-even, ATR trail.

The state machine is shared by walk-forward, paper mode and live broker
management. Broker stops stay in place; software only tightens them or
reduces size. Timed 24-bar exits still apply to whatever remains.
"""
from __future__ import annotations

from copy import deepcopy
from math import isfinite

# Pre-declared grid. Selection uses training windows only.
EXIT_VARIANTS = {
    'baseline': dict(partial_r=None, partial_fraction=0.0, be_r=None, trail_atr=None),
    'be_1r': dict(partial_r=None, partial_fraction=0.0, be_r=1.0, trail_atr=None),
    'partial_1r': dict(partial_r=1.0, partial_fraction=0.5, be_r=None, trail_atr=None),
    'trail_1_5atr': dict(partial_r=None, partial_fraction=0.0, be_r=None, trail_atr=1.5),
    'be_1r_trail': dict(partial_r=None, partial_fraction=0.0, be_r=1.0, trail_atr=1.5),
    'partial_be_trail': dict(partial_r=1.0, partial_fraction=0.5, be_r=1.0, trail_atr=1.5),
}
DEFAULT_VARIANT = 'baseline'


def variant_config(name=None, overrides=None):
    key = name or DEFAULT_VARIANT
    if key not in EXIT_VARIANTS:
        raise ValueError(f'Unknown exit variant: {key}')
    config = dict(EXIT_VARIANTS[key], name=key)
    if overrides:
        config.update(overrides)
    return config


def new_state(entry, stop, target, side, atr, volume, variant='baseline'):
    risk = abs(entry - stop)
    return dict(
        variant=variant, side=int(side), entry=float(entry), initial_stop=float(stop),
        stop=float(stop), target=float(target), atr=float(atr), risk=float(risk),
        volume=float(volume), remaining=float(volume),
        partial_done=False, be_done=False, trail_active=False,
        extreme=float(entry), realized_r=0.0, closed_volume=0.0,
    )


def _finite_positive(value):
    return isinstance(value, (int, float)) and isfinite(value) and value > 0


def favorable_r(state, price):
    if not _finite_positive(state.get('risk')):
        return 0.0
    return state['side'] * (price - state['entry']) / state['risk']


def update_extreme(state, high, low):
    if state['side'] > 0:
        state['extreme'] = max(state['extreme'], high)
    else:
        state['extreme'] = min(state['extreme'], low)
    return state


def desired_stop(state, config):
    stop = state['stop']
    side = state['side']
    entry = state['entry']
    risk = state['risk']
    extreme_r = favorable_r(state, state['extreme'])
    if config.get('be_r') is not None and extreme_r + 1e-12 >= config['be_r']:
        be = entry
        stop = max(stop, be) if side > 0 else min(stop, be)
        state['be_done'] = True
    if config.get('trail_atr') and state['atr'] > 0 and (
            config.get('be_r') is None or state['be_done'] or extreme_r >= (config.get('be_r') or 0)):
        trail = config['trail_atr'] * state['atr']
        candidate = state['extreme'] - side * trail
        # Never loosen the original stop, and never trail through the entry
        # until break-even has already been earned when a BE rule exists.
        if side > 0:
            floor = state['initial_stop']
            if config.get('be_r') is not None and not state['be_done']:
                candidate = min(candidate, entry - 1e-12) if candidate > entry else candidate
            stop = max(stop, candidate, floor)
        else:
            ceiling = state['initial_stop']
            stop = min(stop, candidate, ceiling)
        state['trail_active'] = True
    # Stops only tighten.
    if side > 0:
        stop = max(stop, state['stop'], state['initial_stop'])
    else:
        stop = min(stop, state['stop'], state['initial_stop'])
    state['stop'] = stop
    return stop


def partial_volume(state, config, volume_min=0.01, volume_step=0.01):
    if state['partial_done'] or not config.get('partial_r') or config.get('partial_fraction', 0) <= 0:
        return 0.0
    raw = state['remaining'] * float(config['partial_fraction'])
    steps = int(raw / volume_step + 1e-12)
    volume = round(steps * volume_step, 8)
    leftover = round(state['remaining'] - volume, 8)
    if volume + 1e-12 < volume_min or leftover + 1e-12 < volume_min:
        return 0.0
    return volume


def apply_bar(state, bar, config, slip=0.0):
    """Manage one OHLC bar. Stop is checked before partial/target (conservative)."""
    state = deepcopy(state)
    side = state['side']
    offset = bar.spread if side < 0 else 0.0
    opened = bar.open + offset
    high = bar.high + offset
    low = bar.low + offset
    actions = []
    # Gap through the working stop.
    if side * (opened - state['stop']) <= 0:
        price = opened - side * slip
        actions.append(dict(type='close', price=price, reason='stop', volume=state['remaining']))
        state['remaining'] = 0.0
        return state, actions
    adverse = low if side > 0 else high
    favorable = high if side > 0 else low
    if side * (adverse - state['stop']) <= 0:
        price = state['stop'] - side * slip
        actions.append(dict(type='close', price=price, reason='stop', volume=state['remaining']))
        state['remaining'] = 0.0
        return state, actions
    update_extreme(state, high if side > 0 else high, low if side > 0 else low)
    # Partial uses the favorable extreme of this bar after the stop survived.
    if (not state['partial_done'] and config.get('partial_r')
            and favorable_r(state, favorable) + 1e-12 >= config['partial_r']):
        volume = partial_volume(state, config)
        if volume > 0:
            price = state['entry'] + side * config['partial_r'] * state['risk']
            actions.append(dict(type='partial', price=price, reason='partial', volume=volume))
            state['remaining'] = round(state['remaining'] - volume, 8)
            state['closed_volume'] = round(state['closed_volume'] + volume, 8)
            state['partial_done'] = True
            state['realized_r'] += config['partial_r'] * (volume / state['volume'])
    desired_stop(state, config)
    if side * (favorable - state['target']) >= 0 and state['remaining'] > 0:
        actions.append(dict(type='close', price=state['target'], reason='target', volume=state['remaining']))
        state['remaining'] = 0.0
        return state, actions
    # After tightening, the same bar may reverse into the new stop. Stay conservative.
    if state['remaining'] > 0 and side * (adverse - state['stop']) <= 0:
        price = state['stop'] - side * slip
        actions.append(dict(type='close', price=price, reason='stop', volume=state['remaining']))
        state['remaining'] = 0.0
    return state, actions


def apply_quote(state, bid, ask, config):
    """Live/paper quote management. Returns updated state and actions."""
    state = deepcopy(state)
    side = state['side']
    price = bid if side > 0 else ask
    high = ask if side > 0 else ask
    low = bid if side > 0 else bid
    actions = []
    if side * (price - state['stop']) <= 0:
        actions.append(dict(type='close', price=price, reason='stop', volume=state['remaining']))
        state['remaining'] = 0.0
        return state, actions
    update_extreme(state, high, low)
    if (not state['partial_done'] and config.get('partial_r')
            and favorable_r(state, price) + 1e-12 >= config['partial_r']):
        volume = partial_volume(state, config)
        if volume > 0:
            actions.append(dict(type='partial', price=price, reason='partial', volume=volume))
            state['remaining'] = round(state['remaining'] - volume, 8)
            state['closed_volume'] = round(state['closed_volume'] + volume, 8)
            state['partial_done'] = True
    stop = desired_stop(state, config)
    if stop != state.get('_sent_stop'):
        actions.append(dict(type='modify_stop', stop=stop, reason='tighten'))
    if side * (state['target'] - price) <= 0 and state['remaining'] > 0:
        actions.append(dict(type='close', price=price, reason='target', volume=state['remaining']))
        state['remaining'] = 0.0
    return state, actions


def persistable(state):
    keys = ('variant', 'side', 'entry', 'initial_stop', 'stop', 'target', 'atr', 'risk',
            'volume', 'remaining', 'partial_done', 'be_done', 'trail_active', 'extreme',
            'realized_r', 'closed_volume')
    return {key: state[key] for key in keys}
