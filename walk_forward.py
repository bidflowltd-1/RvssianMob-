"""Causal walk-forward evaluation of Aurum M15 pattern strategies.

Train or warm up on earlier history, then score only later unseen windows.
Models, H1/H4 confirmation and pattern memory stay strictly causal. Strategy
entry rules are reused unchanged from analyzer, outcome_model and execution.
"""
from __future__ import annotations

import argparse
import json
import math
import random
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

from analyzer import (LOOKBACK, M15, RETEST, SETUPS, Candle, retest_signals, signal,
                      structure_context)
from broker import (DEFAULT_EQUITY_DRAWDOWN_LIMIT, DEVIATION_LIMITS, TYPICAL_LOOKBACK,
                    order_deviation, typical_conditions_from_bars)
from core import validated
from execution import choose_pattern
from history_data import (SYMBOLS, load_candle_csv, load_market_file, month_range,
                          prepare_exness_history, save_market)
from outcome_model import MAX_HOLD, learn_setups
from patterns import MIN_MATCHES
from strategies import DEFAULT_ENABLED_SETUPS, DEFAULT_RULES, enabled_setups_for

PROTOCOL = 'aurum-walk-forward-v1'
ACCOUNT_CURRENCY = 'USD'

# Standard-account defaults. Commission is zero on Exness Standard; Raw Spread
# gold/BTC commissions are documented alternatives. Swap figures are USD per
# lot per night from public Standard-account quotes collected 29 Dec 2026
# (IBfxw Exness swap table). They are not measured from this repo's
# account_trades ledger, which is private and was not present.
DEFAULT_COSTS = {
    'account_type': 'standard',
    'commission_per_lot_side': {'XAUUSDm': 0.0, 'BTCUSDm': 0.0},
    'raw_spread_commission_per_lot_side': {'XAUUSDm': 3.5, 'BTCUSDm': 2.0},
    'swap_usd_per_lot_night': {
        'XAUUSDm': {'long': -47.66, 'short': 0.0},
        'BTCUSDm': {'long': -11.24, 'short': 0.0},
    },
    'triple_swap_weekday': {'XAUUSDm': 2, 'BTCUSDm': 4},  # Wednesday, Friday
    'rollover_hour_utc': 21,
    'slippage_fraction': 0.5,
    'contract_size': {'XAUUSDm': 100.0, 'BTCUSDm': 1.0},
    'point': {'XAUUSDm': 0.001, 'BTCUSDm': 0.01},
    'volume_min': {'XAUUSDm': 0.01, 'BTCUSDm': 0.01},
    'volume_step': {'XAUUSDm': 0.01, 'BTCUSDm': 0.01},
    'sources': {
        'commission': 'Exness Standard/Pro commission is zero; costs sit in the spread. Raw Spread is 3.50 USD/lot/side gold and 2.00 USD/lot/side BTC.',
        'swap': 'Public Exness Standard swap quotes, 29 Dec 2026: XAUUSD long -47.66 USD/lot/night, short 0; BTCUSD long -11.24 USD/lot/night, short 0. Triple swap Wednesday gold, Friday BTC.',
        'spread': 'First bid/ask quote of each aggregated M15 bar from Exness public ticks, matching research_retests.py.',
        'slippage': 'Half of the live ATR/spread deviation from broker.order_deviation, applied adversely on entry and on stop/timeout exits.',
        'contract': 'Exness XAUUSDm contract 100 oz, point 0.001; BTCUSDm contract 1 BTC, point 0.01; min lot 0.01.',
        'account_trades': 'No private account_trades ledger was available in this checkout, so live fills were not used to fit costs.',
    },
}

DEFAULT_ACCOUNT = {
    'equity': 10000.0,
    'risk_percent': 0.25,
    'daily_limit': 1.0,
    'max_lots': 1.0,
    'equity_drawdown_limit': DEFAULT_EQUITY_DRAWDOWN_LIMIT,
    'include_retests': False,
    'max_spread_atr': DEFAULT_RULES['max_spread_atr'],
    'symbols': ['XAUUSDm'],
    'enabled_setups': {symbol: list(names) for symbol, names in DEFAULT_ENABLED_SETUPS.items()},
}

DEFAULT_WINDOWS = {
    'train_months': 6,
    'test_months': 3,
}


def utc_datetime(stamp):
    return datetime.fromtimestamp(int(stamp), timezone.utc)


def month_key(stamp):
    return utc_datetime(stamp).strftime('%Y-%m')


def add_months(year, month, count):
    total = year * 12 + (month - 1) + count
    return total // 12, total % 12 + 1


def month_start(year, month):
    return int(datetime(year, month, 1, tzinfo=timezone.utc).timestamp())


def walk_forward_windows(first_stamp, last_stamp, train_months=6, test_months=3):
    """Expanding train window, then the next unseen test window, then roll."""
    if train_months < 1 or test_months < 1:
        raise ValueError('Train and test windows must be at least one month.')
    start = utc_datetime(first_stamp)
    year, month = start.year, start.month
    windows = []
    while True:
        train_end_year, train_end_month = add_months(year, month, train_months)
        test_end_year, test_end_month = add_months(train_end_year, train_end_month, test_months)
        train_end = month_start(train_end_year, train_end_month)
        test_end = month_start(test_end_year, test_end_month)
        if train_end >= last_stamp:
            break
        windows.append(dict(
            index=len(windows) + 1,
            train_start=max(first_stamp, month_start(year, month)),
            train_end=train_end,
            test_start=train_end,
            test_end=min(test_end, last_stamp + 1),
            label=f"{utc_datetime(train_end).strftime('%Y-%m')}..{utc_datetime(min(test_end - 1, last_stamp)).strftime('%Y-%m')}",
        ))
        year, month = add_months(year, month, test_months)
        if train_end >= last_stamp or month_start(*add_months(year, month, train_months)) >= last_stamp:
            if windows and windows[-1]['test_end'] > last_stamp:
                break
            if month_start(year, month) >= last_stamp:
                break
    # Keep only windows that contain test time after the first train block.
    return [window for window in windows if window['test_start'] < last_stamp and window['test_end'] > window['test_start']]


def in_window(stamp, start, end):
    return start <= stamp < end


def load_cost_config(path=None, overrides=None):
    costs = json.loads(json.dumps(DEFAULT_COSTS))
    if path:
        loaded = json.loads(Path(path).read_text(encoding='utf-8'))
        for key, value in loaded.items():
            if isinstance(value, dict) and isinstance(costs.get(key), dict):
                costs[key] = {**costs[key], **value}
            else:
                costs[key] = value
    if overrides:
        for key, value in overrides.items():
            if value is not None:
                costs[key] = value
    return costs


def adverse_slippage(symbol, atr, spread, costs, typical_atr=None, typical_spread=None):
    point = costs['point'][symbol]
    deviation = order_deviation(symbol, point, max(atr, point), max(spread, 0.0),
                                typical_atr, typical_spread)
    return costs['slippage_fraction'] * deviation * point, deviation


def closed_typicals(candles, index):
    start = max(0, index + 1 - TYPICAL_LOOKBACK)
    return typical_conditions_from_bars(candles[start:index + 1])


def cash_pnl(symbol, side, entry, exit_price, volume, costs):
    return side * (exit_price - entry) * volume * costs['contract_size'][symbol]


def commission_cost(symbol, volume, costs):
    return 2.0 * float(costs['commission_per_lot_side'][symbol]) * volume


def rollover_stamps(opened, closed, hour):
    start = utc_datetime(opened)
    first = datetime(start.year, start.month, start.day, hour, tzinfo=timezone.utc)
    stamp = int(first.timestamp())
    if stamp <= opened:
        stamp += 86400
    stamps = []
    while stamp < closed:
        stamps.append(stamp)
        stamp += 86400
    return stamps


def swap_cost(symbol, side, volume, opened, closed, costs):
    rates = costs['swap_usd_per_lot_night'][symbol]
    rate = rates['long'] if side > 0 else rates['short']
    if rate == 0 or closed <= opened:
        return 0.0
    triple = int(costs['triple_swap_weekday'][symbol])
    total = 0.0
    for stamp in rollover_stamps(opened, closed, int(costs['rollover_hour_utc'])):
        weekday = utc_datetime(stamp).weekday()
        nights = 3 if weekday == triple else 1
        # Weekend gold is closed; Friday 21:00 to Sunday does not add extra gold nights
        # beyond the Wednesday triple. BTC trades through the weekend, so Saturday
        # and Sunday rollovers still count.
        if symbol == 'XAUUSDm' and weekday >= 5:
            continue
        total += -rate * volume * nights if rate < 0 else 0.0
        if rate > 0:
            total -= rate * volume * nights
    return total


def size_volume(symbol, equity, risk_cash, entry, stop, side, costs, max_lots):
    contract = costs['contract_size'][symbol]
    stop_cash = abs(entry - stop) * contract
    overnight = swap_cost(symbol, side, 1.0, 0, 86400 + 1, costs)
    per_lot = stop_cash + commission_cost(symbol, 1.0, costs) + max(0.0, overnight)
    if per_lot <= 0 or risk_cash <= 0:
        return 0.0
    raw = min(max_lots, risk_cash / per_lot)
    step = costs['volume_step'][symbol]
    minimum = costs['volume_min'][symbol]
    volume = math.floor((raw + 1e-12) / step) * step
    if volume + 1e-12 < minimum:
        return 0.0
    return round(volume, 8)


def executable_entry(bar, side, slip):
    if side > 0:
        return bar.open + bar.spread + slip
    return bar.open - slip


def manage_bar(position, bar, slip):
    """Stop-first OHLC management, matching outcome_model.trade_outcome."""
    side = position['side']
    offset = bar.spread if side < 0 else 0.0
    opened = bar.open + offset
    adverse = (bar.low if side > 0 else bar.high) + offset
    favorable = (bar.high if side > 0 else bar.low) + offset
    if side * (opened - position['stop']) <= 0:
        price, reason = opened, 'stop'
    elif side * (adverse - position['stop']) <= 0:
        price, reason = position['stop'], 'stop'
    elif side * (favorable - position['target']) >= 0:
        price, reason = position['target'], 'target'
    else:
        return None
    if reason == 'stop':
        price = price - side * slip
    return price, reason


def close_timeout(position, bar, slip):
    side = position['side']
    offset = bar.spread if side < 0 else 0.0
    return bar.close + offset - side * slip, 'timeout'


def mark_price(position, bar):
    side = position['side']
    return bar.close if side > 0 else bar.close + bar.spread


def prepare_signals(frames, symbol):
    hourly, four_hourly, candles = frames['H1'], frames['H4'], frames['M15']
    if len(hourly) < 20 or len(four_hourly) < 20:
        raise ValueError(f'{symbol} needs at least 20 closed H1 and H4 candles.')
    common_start = max(hourly[19].time + 3600, four_hourly[19].time + 14400)
    candles = [bar for bar in candles if bar.time + M15 >= common_start]
    if len(candles) < 100:
        raise ValueError(f'{symbol} needs at least 100 M15 candles with H1/H4 coverage.')
    validated(candles)
    decisions = [bar.time + M15 for bar in candles[LOOKBACK:]]
    h1 = structure_context(hourly, 3600, decisions)
    h4 = structure_context(four_hourly, 14400, decisions)
    breakouts = [signal(candles[i - LOOKBACK:i], candles[i], SETUPS[0])
                 for i in range(LOOKBACK, len(candles))]
    prepared = []
    models = {}
    for name in SETUPS:
        if name == RETEST:
            candidates = list(retest_signals(candles, breakouts))
        elif name == SETUPS[0]:
            candidates = breakouts
        else:
            candidates = [signal(candles[i - LOOKBACK:i], candles[i], name)
                          for i in range(LOOKBACK, len(candles))]
        setups = []
        for j, setup in enumerate(candidates):
            direction = setup.get('direction')
            if direction and (h1[j] != direction or h4[j] != direction):
                setup = {'side': 'WAIT', 'why': 'H1 and H4 structure do not both confirm the M15 setup.'}
            setups.append(setup)
        forecasts, model = learn_setups(candles, setups, LOOKBACK, retest=name == RETEST, symbol=symbol)
        models[name] = dict(resolved=model['resolved'], scored=model['scored'],
                            brier=model['brier'], baseline_brier=model['baseline_brier'])
        rows = []
        for j, i in enumerate(range(LOOKBACK, len(candles))):
            setup = setups[j]
            forecast = forecasts[j]
            qualified = bool(setup.get('direction') in (-1, 1) and forecast.get('qualified'))
            plan = None
            if qualified:
                plan = dict(setup)
                plan['confidence'] = forecast.get('probability')
                plan['assessment'] = forecast
                plan['side'] = 'BUY' if setup['direction'] == 1 else 'SELL'
                plan['time'] = candles[i].time
            rows.append(dict(index=i, time=candles[i].time, setup=setup, forecast=forecast,
                             qualified=qualified, plan=plan, h1=h1[j], h4=h4[j],
                             aligned=bool(setup.get('direction') in (-1, 1))))
        prepared.append(dict(name=name, rows=rows))
    by_index = {name: {row['index']: row for row in item['rows']} for name, item in zip(SETUPS, prepared)}
    return dict(symbol=symbol, candles=candles, h1=h1, h4=h4, H1=hourly, H4=four_hourly,
                strategies=by_index, models=models)


def window_for(stamp, windows):
    for window in windows:
        if in_window(stamp, window['test_start'], window['test_end']):
            return window
    return None


def bootstrap_expectancy(values, samples=2000, seed=7):
    if not values:
        return dict(samples=0, low=None, high=None, mean=None)
    rng = random.Random(seed)
    n = len(values)
    means = []
    for _ in range(samples):
        draw = [values[rng.randrange(n)] for _ in range(n)]
        means.append(sum(draw) / n)
    means.sort()
    low = means[int(0.025 * (samples - 1))]
    high = means[int(0.975 * (samples - 1))]
    return dict(samples=samples, low=low, high=high, mean=sum(values) / n)


def max_drawdown(values):
    equity = peak = drawdown = 0.0
    for value in values:
        equity += value
        peak = max(peak, equity)
        drawdown = max(drawdown, peak - equity)
    return drawdown


def rough_sharpe(daily):
    if len(daily) < 2:
        return None
    mean = sum(daily) / len(daily)
    variance = sum((value - mean) ** 2 for value in daily) / (len(daily) - 1)
    if variance <= 0:
        return None
    return mean / math.sqrt(variance) * math.sqrt(252)


def summarize_pattern_samples(trades, start_equity):
    groups = {'thin': [], 'complete': []}
    for trade in trades:
        sample = trade.get('pattern_sample')
        if sample in groups:
            groups[sample].append(trade)
    return {key: summarize_trades(rows, start_equity) for key, rows in groups.items()}


def summarize_trades(trades, start_equity):
    net_r = [trade['net_r'] for trade in trades]
    net_cash = [trade['net_cash'] for trade in trades]
    wins = [value for value in net_cash if value > 0]
    losses = [value for value in net_cash if value < 0]
    costs = sum(trade['costs'] for trade in trades)
    gross = sum(trade['gross_cash'] for trade in trades)
    daily = defaultdict(float)
    for trade in trades:
        daily[utc_datetime(trade['exit_time']).strftime('%Y-%m-%d')] += trade['net_cash']
    n = len(trades)
    return dict(
        trades=n,
        wins=len(wins),
        losses=len(losses),
        flat=n - len(wins) - len(losses),
        win_rate=(len(wins) / n) if n else None,
        net_r=sum(net_r),
        net_cash=sum(net_cash),
        expectancy_r=(sum(net_r) / n) if n else None,
        expectancy_cash=(sum(net_cash) / n) if n else None,
        profit_factor=(sum(wins) / -sum(losses)) if losses else None,
        max_drawdown_r=max_drawdown(net_r),
        max_drawdown_cash=max_drawdown(net_cash),
        sharpe=rough_sharpe(list(daily.values())),
        gross_cash=gross,
        costs=costs,
        cost_share=(costs / gross) if gross > 0 else None,
        bootstrap_expectancy_r=bootstrap_expectancy(net_r),
        start_equity=start_equity,
    )


def verdict_for(summary, min_trades=30):
    trades = summary['trades']
    expectancy = summary['expectancy_r']
    profit_factor = summary['profit_factor']
    interval = summary['bootstrap_expectancy_r']
    if trades < min_trades:
        return 'watch', 'Too few out-of-sample trades to judge a live edge.'
    if expectancy is None or expectancy <= 0 or (profit_factor is not None and profit_factor < 1):
        return 'disable', 'Out-of-sample expectancy after costs is not positive.'
    if interval['high'] is not None and interval['high'] < 0:
        return 'disable', 'Bootstrap interval for expectancy sits entirely below zero.'
    if interval['low'] is not None and interval['low'] > 0 and profit_factor and profit_factor >= 1.05:
        return 'keep', 'Out-of-sample expectancy stayed positive after costs, including the bootstrap lower bound.'
    return 'watch', 'Positive average after costs, but the sample or interval is not strong enough to keep without more evidence.'


class Book:
    def __init__(self, account, costs, account_wide=False):
        self.account = dict(account)
        self.costs = costs
        self.account_wide = account_wide
        self.equity = float(account['equity'])
        self.balance = float(account['equity'])
        self.positions = {}
        self.trades = []
        self.day = None
        self.day_start_balance = self.balance
        self.day_realized = 0.0
        self.blocked = defaultdict(int)

    def _roll_day(self, stamp):
        day = utc_datetime(stamp).strftime('%Y-%m-%d')
        if day != self.day:
            self.day = day
            self.day_start_balance = self.balance
            self.day_realized = 0.0

    def reserved_risk(self):
        reserved = 0.0
        for position in self.positions.values():
            reserved += position['reserved']
        return reserved

    def floating(self, marks):
        total = 0.0
        for symbol, position in self.positions.items():
            if symbol in marks:
                total += cash_pnl(symbol, position['side'], position['entry'], marks[symbol],
                                  position['volume'], self.costs)
        return total

    def can_enter(self, stamp, marks):
        self._roll_day(stamp)
        equity = self.balance + self.floating(marks)
        self.equity = equity
        if not self.account_wide:
            return True, equity
        drawdown = max(0.0, (self.day_start_balance - equity) / self.day_start_balance * 100)
        if drawdown + 1e-12 >= self.account['equity_drawdown_limit']:
            self.blocked['drawdown'] += 1
            return False, equity
        remaining = self.day_start_balance * self.account['daily_limit'] / 100 + self.day_realized - self.reserved_risk()
        if remaining <= 0:
            self.blocked['daily_or_reserved'] += 1
            return False, equity
        return True, equity

    def risk_budget(self, equity):
        risk = equity * self.account['risk_percent'] / 100
        if not self.account_wide:
            return risk
        remaining = self.day_start_balance * self.account['daily_limit'] / 100 + self.day_realized - self.reserved_risk()
        return min(risk, remaining)

    def open_position(self, trade):
        self.positions[trade['symbol']] = trade

    def close_position(self, symbol, exit_price, reason, exit_time, exit_index, slip_cost):
        position = self.positions.pop(symbol)
        gross = cash_pnl(symbol, position['side'], position['mid_entry'],
                         position['mid_exit'](exit_price, reason, slip_cost),
                         position['volume'], self.costs)
        commission = commission_cost(symbol, position['volume'], self.costs)
        swap = swap_cost(symbol, position['side'], position['volume'], position['entry_time'], exit_time, self.costs)
        spread_cost = position['spread_cost']
        slip_total = position['entry_slip_cash'] + abs(slip_cost) * position['volume'] * self.costs['contract_size'][symbol]
        net = cash_pnl(symbol, position['side'], position['entry'], exit_price, position['volume'], self.costs)
        net -= commission + swap
        costs = commission + swap + spread_cost + slip_total
        risk_cash = position['risk_cash'] or 1e-12
        record = dict(
            symbol=symbol, strategy=position['strategy'], side=position['side'],
            volume=position['volume'], entry=position['entry'], exit=exit_price,
            stop=position['stop'], target=position['target'], reason=reason,
            entry_time=position['entry_time'], exit_time=exit_time,
            entry_index=position['entry_index'], exit_index=exit_index,
            window=position['window'], gross_cash=gross, net_cash=net,
            net_r=net / risk_cash, commission=commission, swap=swap,
            spread_cost=spread_cost, slippage=slip_total, costs=costs,
            risk_cash=position['risk_cash'], deviation=position['deviation'],
            pattern_matches=position.get('pattern_matches'),
            pattern_sample=position.get('pattern_sample'),
        )
        self.balance += net
        self.day_realized += net
        self.equity = self.balance
        self.trades.append(record)
        return record


def _mid_exit(side, fill, reason, slip, spread):
    # Reconstruct a mid/bid reference for gross P/L.
    if side > 0:
        bid = fill + slip if reason != 'target' else fill
        return bid
    ask = fill - slip if reason != 'target' else fill
    return ask - spread


def try_enter(book, prepared, index, strategy, plan, window, costs, account):
    candles = prepared['candles']
    symbol = prepared['symbol']
    if symbol in book.positions or index + 1 >= len(candles):
        return None
    signal_bar = candles[index]
    entry_bar = candles[index + 1]
    if entry_bar.time - signal_bar.time != M15:
        book.blocked['gap'] += 1
        return None
    side = plan['direction']
    atr = plan['atr']
    if entry_bar.spread > atr * account['max_spread_atr']:
        book.blocked['spread'] += 1
        return None
    typical_atr, typical_spread = closed_typicals(candles, index)
    slip, deviation = adverse_slippage(symbol, atr, entry_bar.spread, costs, typical_atr, typical_spread)
    quote = entry_bar.open + (entry_bar.spread if side > 0 else 0.0)
    if not plan['zone'][0] <= quote <= plan['zone'][1]:
        book.blocked['zone'] += 1
        return None
    fill = executable_entry(entry_bar, side, slip)
    risk = side * (fill - plan['stop'])
    if risk <= 0 or side * (plan['target'] - fill) <= 0:
        book.blocked['levels'] += 1
        return None
    marks = {symbol: mark_price({'side': side}, entry_bar)}
    allowed, equity = book.can_enter(entry_bar.time, marks)
    if not allowed:
        return None
    budget = book.risk_budget(equity)
    volume = size_volume(symbol, equity, budget, fill, plan['stop'], side, costs, account['max_lots'])
    if volume <= 0:
        book.blocked['size'] += 1
        return None
    contract = costs['contract_size'][symbol]
    reserved = abs(fill - plan['stop']) * volume * contract
    reserved += commission_cost(symbol, volume, costs)
    reserved += max(0.0, swap_cost(symbol, side, volume, 0, 86400 + 1, costs))
    mid_entry = entry_bar.open + entry_bar.spread / 2.0
    spread_cost = (entry_bar.spread / 2.0) * volume * contract
    position = dict(
        symbol=symbol, strategy=strategy, side=side, volume=volume, entry=fill,
        stop=plan['stop'], target=plan['target'], risk_cash=reserved,
        reserved=reserved, entry_time=entry_bar.time, entry_index=index + 1,
        window=window['label'] if window else None, deviation=deviation,
        mid_entry=mid_entry, spread_cost=spread_cost,
        entry_slip_cash=slip * volume * contract, atr=atr,
        pattern_matches=((plan.get('assessment') or {}).get('pattern') or {}).get('matches'),
        pattern_sample=('thin' if (((plan.get('assessment') or {}).get('pattern') or {}).get('matches') or 0) < MIN_MATCHES
                        else 'complete') if plan.get('assessment') else None,
        mid_exit=lambda fill_price, reason, slip_px, side=side, spread=entry_bar.spread: _mid_exit(
            side, fill_price, reason, slip_px, spread),
        raw_entry=quote,
        raw_exit_price=lambda fill_price, reason: fill_price,
    )
    book.open_position(position)
    return position


def update_position(book, prepared, index, costs):
    symbol = prepared['symbol']
    position = book.positions.get(symbol)
    if not position:
        return None
    candles = prepared['candles']
    bar = candles[index]
    if index < position['entry_index']:
        return None
    typical_atr, typical_spread = closed_typicals(candles, index)
    slip, _ = adverse_slippage(symbol, position['atr'], bar.spread, costs, typical_atr, typical_spread)
    held = index - position['entry_index'] + 1
    managed = manage_bar(position, bar, slip)
    if managed:
        price, reason = managed
        return book.close_position(symbol, price, reason, bar.time + M15, index, slip if reason == 'stop' else 0.0)
    if held >= MAX_HOLD:
        price, reason = close_timeout(position, bar, slip)
        # Exit spread: sells pay the ask already via timeout helper; buys exit on bid.
        position['spread_cost'] += (bar.spread / 2.0) * position['volume'] * costs['contract_size'][symbol]
        return book.close_position(symbol, price, reason, bar.time + M15, index, slip)
    return None


def strategy_plan(prepared, name, index, include_retests=True, account=None):
    row = prepared['strategies'][name].get(index)
    if not row or not row['qualified']:
        return None
    if name == RETEST and not include_retests:
        return None
    if account is not None and name not in enabled_setups_for(account, prepared['symbol']):
        return None
    return row['plan']


def live_plan(prepared, index, include_retests, account=None):
    candles = prepared['candles']
    bar = candles[index]
    strategies = []
    h1 = h4 = None
    for name in SETUPS:
        row = prepared['strategies'][name].get(index)
        if not row:
            continue
        h1, h4 = row['h1'], row['h4']
        signal_row = dict(row['plan'] or {'side': 'WAIT', 'why': (row['forecast'] or {}).get('reason', 'WAIT')})
        if row['plan']:
            signal_row = dict(row['plan'])
        strategies.append(dict(name=name, signal=signal_row))
    report = dict(account=1, server='backtest', last=bar.time, context={'H1': h1, 'H4': h4},
                  strategies=strategies)
    chosen, _ = choose_pattern(report, (1, 'backtest'), now=bar.time + 900,
                               include_retests=include_retests,
                               enabled_setups=enabled_setups_for(account or DEFAULT_ACCOUNT, prepared['symbol']))
    if not chosen:
        return None, None
    return chosen['name'], chosen['signal']


def run_isolated(prepared_markets, windows, costs, account, qualified=True):
    results = {}
    start_equity = account['equity']
    for symbol, prepared in prepared_markets.items():
        for name in SETUPS:
            book = Book(account, costs, account_wide=False)
            candles = prepared['candles']
            for index in range(LOOKBACK, len(candles) - 1):
                update_position(book, prepared, index, costs)
                decision_time = candles[index].time + M15
                window = window_for(decision_time, windows)
                if window is None:
                    continue
                if symbol in book.positions:
                    continue
                if qualified:
                    plan = strategy_plan(prepared, name, index, include_retests=True, account=account)
                    strategy = name
                else:
                    row = prepared['strategies'][name].get(index)
                    plan = row['setup'] if row and row['setup'].get('direction') in (-1, 1) else None
                    strategy = name
                if plan:
                    try_enter(book, prepared, index, strategy, plan, window, costs, account)
            if candles:
                last = len(candles) - 1
                if symbol in book.positions:
                    typical_atr, typical_spread = closed_typicals(candles, last)
                    slip, _ = adverse_slippage(symbol, book.positions[symbol]['atr'], candles[last].spread, costs, typical_atr, typical_spread)
                    price, reason = close_timeout(book.positions[symbol], candles[last], slip)
                    book.close_position(symbol, price, 'end', candles[last].time + M15, last, slip)
            key = f'{name}|{symbol}'
            results[key] = dict(strategy=name, symbol=symbol, trades=book.trades,
                                summary=summarize_trades(book.trades, start_equity),
                                blocked=dict(book.blocked),
                                windows=window_breakdown(book.trades, windows, start_equity))
    return results


def run_combined(prepared_markets, windows, costs, account):
    book = Book(account, costs, account_wide=True)
    indexes = {symbol: {bar.time: i for i, bar in enumerate(prepared['candles'])}
               for symbol, prepared in prepared_markets.items()}
    timeline = sorted({bar.time for prepared in prepared_markets.values() for bar in prepared['candles']})
    for stamp in timeline:
        marks = {}
        for symbol, prepared in prepared_markets.items():
            index = indexes[symbol].get(stamp)
            if index is None:
                continue
            update_position(book, prepared, index, costs)
            marks[symbol] = mark_price(book.positions[symbol], prepared['candles'][index]) if symbol in book.positions else prepared['candles'][index].close
        book.can_enter(stamp + M15, marks)
        for symbol in SYMBOLS:
            prepared = prepared_markets.get(symbol)
            if not prepared:
                continue
            index = indexes[symbol].get(stamp)
            if index is None or index < LOOKBACK or index + 1 >= len(prepared['candles']):
                continue
            decision_time = stamp + M15
            window = window_for(decision_time, windows)
            if window is None or symbol in book.positions:
                continue
            name, plan = live_plan(prepared, index, account['include_retests'], account)
            if plan:
                try_enter(book, prepared, index, name, plan, window, costs, account)
    for symbol, prepared in prepared_markets.items():
        if symbol in book.positions and prepared['candles']:
            last = len(prepared['candles']) - 1
            typical_atr, typical_spread = closed_typicals(prepared['candles'], last)
            slip, _ = adverse_slippage(symbol, book.positions[symbol]['atr'], prepared['candles'][last].spread, costs, typical_atr, typical_spread)
            price, reason = close_timeout(book.positions[symbol], prepared['candles'][last], slip)
            book.close_position(symbol, price, 'end', prepared['candles'][last].time + M15, last, slip)
    return dict(trades=book.trades, summary=summarize_trades(book.trades, account['equity']),
                blocked=dict(book.blocked), windows=window_breakdown(book.trades, windows, account['equity']))


def percentile(values, q):
    if not values:
        return None
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, int(round((len(ordered) - 1) * q))))
    return ordered[index]


def deviation_distribution(trades):
    by_symbol = {}
    for symbol, limits in DEVIATION_LIMITS.items():
        values = [trade['deviation'] for trade in trades if trade.get('symbol') == symbol and trade.get('deviation') is not None]
        if not values:
            by_symbol[symbol] = dict(trades=0, min=None, median=None, p90=None, max=None, at_cap=0, cap_share=None,
                                     ceiling=limits['ceiling'])
            continue
        at_cap = sum(1 for value in values if value >= limits['ceiling'])
        by_symbol[symbol] = dict(
            trades=len(values), min=min(values), median=percentile(values, 0.5),
            p90=percentile(values, 0.9), max=max(values), at_cap=at_cap,
            cap_share=at_cap / len(values), ceiling=limits['ceiling'],
        )
    return by_symbol


def window_breakdown(trades, windows, start_equity):
    rows = []
    for window in windows:
        group = [trade for trade in trades if trade['window'] == window['label']]
        rows.append(dict(window=window['label'], test_start=window['test_start'],
                         test_end=window['test_end'], **summarize_trades(group, start_equity)))
    return rows


def attach_verdicts(groups):
    for item in groups.values():
        verdict, reason = verdict_for(item['summary'])
        item['verdict'] = verdict
        item['verdict_reason'] = reason
    return groups


def gate_diagnostics(prepared_markets, windows):
    report = {}
    for symbol, prepared in prepared_markets.items():
        report[symbol] = {}
        for name in SETUPS:
            aligned = qualified = oos_aligned = oos_qualified = 0
            blocks = defaultdict(int)
            for row in prepared['strategies'][name].values():
                decision = row['time'] + M15
                in_test = window_for(decision, windows) is not None
                if row['aligned']:
                    aligned += 1
                    if in_test:
                        oos_aligned += 1
                    forecast = row['forecast'] or {}
                    blocks[forecast.get('blocked_by') or ('qualified' if forecast.get('qualified') else 'other')] += 1
                if row['qualified']:
                    qualified += 1
                    if in_test:
                        oos_qualified += 1
            report[symbol][name] = dict(aligned=aligned, qualified=qualified,
                                        oos_aligned=oos_aligned, oos_qualified=oos_qualified,
                                        blocks=dict(blocks))
    return report


def build_report(prepared_markets, costs, account, windows_cfg, data_meta):
    first = min(prepared['candles'][0].time for prepared in prepared_markets.values())
    last = max(prepared['candles'][-1].time for prepared in prepared_markets.values())
    windows = walk_forward_windows(first, last, windows_cfg['train_months'], windows_cfg['test_months'])
    if not windows:
        raise ValueError('Not enough history for a train window plus one test window.')
    isolated = attach_verdicts(run_isolated(prepared_markets, windows, costs, account, qualified=True))
    for item in isolated.values():
        if item['summary']['trades'] == 0:
            item['verdict_reason'] = 'Live qualification gates produced no out-of-sample entries.'
    aligned = attach_verdicts(run_isolated(prepared_markets, windows, costs, account, qualified=False))
    combined = run_combined(prepared_markets, windows, costs, account)
    verdict, reason = verdict_for(combined['summary'])
    if combined['summary']['trades'] == 0:
        reason = 'Live qualification gates produced no out-of-sample entries.'
    combined['verdict'] = verdict
    combined['verdict_reason'] = reason
    per_strategy = {}
    aligned_strategy = {}
    for name in SETUPS:
        trades = []
        aligned_trades = []
        for symbol in prepared_markets:
            trades.extend(isolated[f'{name}|{symbol}']['trades'])
            aligned_trades.extend(aligned[f'{name}|{symbol}']['trades'])
        summary = summarize_trades(trades, account['equity'])
        verdict, reason = verdict_for(summary)
        if summary['trades'] == 0:
            reason = 'Live qualification gates produced no out-of-sample entries.'
        per_strategy[name] = dict(summary=summary, verdict=verdict, verdict_reason=reason,
                                  windows=window_breakdown(trades, windows, account['equity']))
        aligned_summary = summarize_trades(aligned_trades, account['equity'])
        aligned_verdict, aligned_reason = verdict_for(aligned_summary)
        aligned_strategy[name] = dict(summary=aligned_summary, verdict=aligned_verdict,
                                      verdict_reason=aligned_reason,
                                      windows=window_breakdown(aligned_trades, windows, account['equity']))
    return dict(
        protocol=PROTOCOL,
        built_at=datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'),
        data=data_meta,
        costs=costs,
        account=account,
        windows=windows,
        models={symbol: prepared['models'] for symbol, prepared in prepared_markets.items()},
        gates=gate_diagnostics(prepared_markets, windows),
        isolated= {key: {k: v for k, v in item.items() if k != 'trades'} | {'trade_count': len(item['trades'])}
                   for key, item in isolated.items()},
        isolated_trades={key: item['trades'] for key, item in isolated.items()},
        aligned_unfiltered={key: {k: v for k, v in item.items() if k != 'trades'} | {'trade_count': len(item['trades'])}
                            for key, item in aligned.items()},
        aligned_trades={key: item['trades'] for key, item in aligned.items()},
        per_strategy=per_strategy,
        aligned_strategy=aligned_strategy,
        combined={k: v for k, v in combined.items() if k != 'trades'} | {'trade_count': len(combined['trades'])},
        combined_trades=combined['trades'],
        pattern_samples=summarize_pattern_samples(combined['trades'], account['equity']),
        deviation=deviation_distribution(combined['trades'] or [trade for item in aligned.values() for trade in item['trades']]),
        live_deviation=deviation_distribution(combined['trades']),
        diagnostic_deviation=deviation_distribution([trade for item in aligned.values() for trade in item['trades']]),
        notes=[
            'Out-of-sample trades only. The first train window warms the causal models and is not scored.',
            'Online outcome models continue to learn during test windows, but only after each trade exit candle has closed.',
            'H1/H4 confirmation uses the last fully closed higher-timeframe bar.',
            'Combined results apply live account-wide reserved open risk, the 1% daily budget and the 1.5% equity drawdown breaker.',
            'Live pattern execution defaults to gold range breakout only. Breakout retests stay off unless a strategy revision enables them.',
            'Live verdicts use fully qualified entries only. Aligned-unfiltered rows ignore model and pattern gates and are diagnostic.',
        ],
    )


def render_markdown(report):
    lines = [
        '# Aurum walk-forward backtest',
        '',
        f"Protocol: `{report['protocol']}`  ",
        f"Built: {report['built_at']}",
        '',
        '## Verdict',
        '',
        f"Live combined book: `{report['combined']['verdict']}` — {report['combined']['verdict_reason']}",
        '',
        ('No live-qualified strategy produced an out-of-sample entry on this Exness history. Diagnostic aligned results below ignore those gates and are not a promotion case.'
         if report['combined']['summary']['trades'] == 0 else
         'Live-qualified results use the active strategy set, recalibrated gates, H1/H4 alignment and the same costs. Diagnostic aligned results ignore model and pattern gates.'),
        '',
        '## Data',
        '',
    ]
    data = report['data']
    lines.append(f"- Source: {data.get('source')}")
    lines.append(f"- Range: {data.get('first_month')} to {data.get('last_month')}")
    for symbol, meta in (data.get('markets') or {}).items():
        lines.append(f"- {symbol}: {meta.get('ticks', '?')} ticks, M15 {meta.get('candles', {}).get('M15', '?')}")
    lines += ['', '## Cost assumptions', '']
    costs = report['costs']
    lines.append(f"- Account type: {costs['account_type']}")
    lines.append(f"- Commission per lot per side: {costs['commission_per_lot_side']}")
    lines.append(f"- Swap USD per lot per night: {costs['swap_usd_per_lot_night']}")
    lines.append(f"- Slippage fraction of live deviation: {costs['slippage_fraction']}")
    lines.append(f"- Spread: {costs['sources']['spread']}")
    lines.append(f"- account_trades: {costs['sources']['account_trades']}")
    lines += ['', '## Combined live book', '']
    lines += _summary_table('Combined', report['combined'])
    samples = report.get('pattern_samples') or {}
    if samples:
        lines += ['', '## Main pattern samples', '',
                  'Thin-sample entries have fewer than 20 similar-pattern matches. Complete-pattern entries have 20 or more. Both use the same costs and risk limits.',
                  '',
                  '| Sample | Trades | Net R | Net USD | Expectancy R | Win rate | Costs |',
                  '|---|---:|---:|---:|---:|---:|---:|']
        for key, label in (('thin', 'Thin sample'), ('complete', 'Complete pattern')):
            summary = samples.get(key) or {}
            lines.append('| {label} | {trades} | {net_r} | {net_cash} | {expectancy_r} | {win_rate} | {costs} |'.format(
                label=label, **{k: _fmt(summary.get(k)) for k in ('trades', 'net_r', 'net_cash', 'expectancy_r', 'win_rate', 'costs')}))
    lines += ['', '## Per strategy and symbol', '']
    lines.append('| Strategy | Symbol | Trades | Net R | Net USD | Expectancy R | Win rate | Profit factor | Max DD R | Sharpe | Cost share | Verdict |')
    lines.append('|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|')
    for key, item in report['isolated'].items():
        summary = item['summary']
        lines.append('| {strategy} | {symbol} | {trades} | {net_r} | {net_cash} | {expectancy_r} | {win_rate} | {profit_factor} | {max_drawdown_r} | {sharpe} | {cost_share} | {verdict} |'.format(
            strategy=item['strategy'], symbol=item['symbol'], verdict=item['verdict'],
            **{k: _fmt(summary.get(k)) for k in ('trades', 'net_r', 'net_cash', 'expectancy_r', 'win_rate',
                                                 'profit_factor', 'max_drawdown_r', 'sharpe', 'cost_share')}))
    lines += ['', '## Live qualification gates', '']
    lines.append('| Strategy | Symbol | Aligned | Qualified | OOS aligned | OOS qualified | First blocks |')
    lines.append('|---|---|---:|---:|---:|---:|---|')
    for symbol, groups in (report.get('gates') or {}).items():
        for name, row in groups.items():
            lines.append(f"| {name} | {symbol} | {row['aligned']} | {row['qualified']} | {row['oos_aligned']} | {row['oos_qualified']} | {row['blocks']} |")
    lines += ['', '## Diagnostic aligned setups, gates ignored', '']
    lines.append('These rows keep H1/H4 alignment and the same costs, but skip the live model and pattern filters. They are not live results.')
    lines.append('')
    lines.append('| Strategy | Symbol | Trades | Net R | Net USD | Expectancy R | Win rate | Profit factor | Max DD R | Sharpe | Cost share | Bootstrap low | Verdict |')
    lines.append('|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|')
    for key, item in (report.get('aligned_unfiltered') or {}).items():
        summary = item['summary']
        lines.append('| {strategy} | {symbol} | {trades} | {net_r} | {net_cash} | {expectancy_r} | {win_rate} | {profit_factor} | {max_drawdown_r} | {sharpe} | {cost_share} | {boot} | {verdict} |'.format(
            strategy=item['strategy'], symbol=item['symbol'], verdict=item['verdict'],
            boot=_fmt((summary.get('bootstrap_expectancy_r') or {}).get('low')),
            **{k: _fmt(summary.get(k)) for k in ('trades', 'net_r', 'net_cash', 'expectancy_r', 'win_rate',
                                                 'profit_factor', 'max_drawdown_r', 'sharpe', 'cost_share')}))
    lines += ['', '### Live-qualified windows, gold range breakout', '']
    live_gold = (report.get('isolated') or {}).get('Range breakout|XAUUSDm') or {}
    lines.append('| Window | Trades | Net R | Net USD | Expectancy R | Win rate | Max DD R | Costs |')
    lines.append('|---|---:|---:|---:|---:|---:|---:|---:|')
    for row in live_gold.get('windows') or []:
        lines.append(f"| {row['window']} | {row['trades']} | {_fmt(row['net_r'])} | {_fmt(row['net_cash'])} | {_fmt(row['expectancy_r'])} | {_fmt(row['win_rate'])} | {_fmt(row['max_drawdown_r'])} | {_fmt(row['costs'])} |")
    lines += ['', '### Diagnostic windows, gold range breakout', '']
    gold = (report.get('aligned_unfiltered') or {}).get('Range breakout|XAUUSDm') or {}
    lines.append('| Window | Trades | Net R | Net USD | Expectancy R | Win rate | Max DD R | Costs |')
    lines.append('|---|---:|---:|---:|---:|---:|---:|---:|')
    for row in gold.get('windows') or []:
        lines.append(f"| {row['window']} | {row['trades']} | {_fmt(row['net_r'])} | {_fmt(row['net_cash'])} | {_fmt(row['expectancy_r'])} | {_fmt(row['win_rate'])} | {_fmt(row['max_drawdown_r'])} | {_fmt(row['costs'])} |")
    lines += ['', '## Strategy totals', '']
    for name, item in report['per_strategy'].items():
        lines.append(f"### {name}: {item['verdict']}")
        lines.append('')
        lines.append(item['verdict_reason'])
        lines.append('')
        lines += _summary_table(name, item)
    lines += ['', '## Slippage deviation distribution', '']
    lines.append('Deviation is the live `broker.order_deviation` allowance in broker points. Caps remain gold 80 and Bitcoin 1,500.')
    lines.append('')
    lines.append('| Book | Symbol | Trades | Min | Median | P90 | Max | At cap | Cap share |')
    lines.append('|---|---|---:|---:|---:|---:|---:|---:|---:|')
    for book_name, key in (('Live combined', 'live_deviation'), ('Diagnostic aligned', 'diagnostic_deviation')):
        for symbol, row in (report.get(key) or {}).items():
            lines.append(f"| {book_name} | {symbol} | {row['trades']} | {_fmt(row['min'])} | {_fmt(row['median'])} | {_fmt(row['p90'])} | {_fmt(row['max'])} | {row['at_cap']} | {_fmt(row['cap_share'])} |")
    lines += ['', '## Out-of-sample windows, combined book', '']
    lines.append('| Window | Trades | Net R | Net USD | Expectancy R | Win rate | Max DD R | Costs |')
    lines.append('|---|---:|---:|---:|---:|---:|---:|---:|')
    for row in report['combined']['windows']:
        lines.append(f"| {row['window']} | {row['trades']} | {_fmt(row['net_r'])} | {_fmt(row['net_cash'])} | {_fmt(row['expectancy_r'])} | {_fmt(row['win_rate'])} | {_fmt(row['max_drawdown_r'])} | {_fmt(row['costs'])} |")
    lines += ['', '## Notes', '']
    for note in report['notes']:
        lines.append(f'- {note}')
    lines.append('')
    return '\n'.join(lines)


def _fmt(value):
    if value is None:
        return '—'
    if isinstance(value, float):
        return f'{value:.4f}'
    return str(value)


def _summary_table(title, item):
    summary = item['summary']
    interval = summary['bootstrap_expectancy_r']
    return [
        f"**{title}** verdict: `{item['verdict']}` — {item['verdict_reason']}",
        '',
        f"- Trades: {summary['trades']}",
        f"- Net R: {_fmt(summary['net_r'])}",
        f"- Net USD: {_fmt(summary['net_cash'])}",
        f"- Expectancy: {_fmt(summary['expectancy_r'])} R / {_fmt(summary['expectancy_cash'])} USD",
        f"- Win rate: {_fmt(summary['win_rate'])}",
        f"- Profit factor: {_fmt(summary['profit_factor'])}",
        f"- Max drawdown: {_fmt(summary['max_drawdown_r'])} R / {_fmt(summary['max_drawdown_cash'])} USD",
        f"- Rough Sharpe: {_fmt(summary['sharpe'])}",
        f"- Costs: {_fmt(summary['costs'])} USD; share of gross profit: {_fmt(summary['cost_share'])}",
        f"- Bootstrap 95% expectancy R: {_fmt(interval.get('low'))} to {_fmt(interval.get('high'))}",
    ]


def load_prepared(cache=None, candle_files=None, first=None, last=None, download=False):
    prepared = {}
    meta = dict(source=None, markets={})
    if cache and first and last:
        markets = prepare_exness_history(cache, first, last, download=download)
        meta.update(source='exness-public-ticks', first_month=first, last_month=last)
        for symbol, (_, frames, market_meta) in markets.items():
            prepared[symbol] = prepare_signals(frames, symbol)
            meta['markets'][symbol] = market_meta
        return prepared, meta
    if candle_files:
        meta['source'] = 'candle-csv'
        grouped = defaultdict(dict)
        for spec in candle_files:
            symbol, frame, path = spec.split(':', 2)
            grouped[symbol][frame] = load_candle_csv(path)
        for symbol, frames in grouped.items():
            if set(frames) != {'M15', 'H1', 'H4'}:
                raise ValueError(f'{symbol} needs M15, H1 and H4 candle files.')
            prepared[symbol] = prepare_signals(frames, symbol)
            meta['markets'][symbol] = dict(candles={name: len(bars) for name, bars in frames.items()})
        return prepared, meta
    if cache:
        candle_dir = Path(cache) / 'candles'
        files = sorted(candle_dir.glob('*.json'))
        if not files:
            raise FileNotFoundError('No cached candle files found.')
        meta['source'] = 'cached-candles'
        for path in files:
            symbol, frames, market_meta = load_market_file(path)
            prepared[symbol] = prepare_signals(frames, symbol)
            meta['markets'][symbol] = market_meta
            meta.setdefault('first_month', market_meta.get('first_month'))
            meta.setdefault('last_month', market_meta.get('last_month'))
        return prepared, meta
    raise ValueError('Provide --download/--cache with months, --candles files, or a cache of aggregated candles.')


def write_outputs(report, out_prefix):
    out_prefix = Path(out_prefix)
    out_prefix.parent.mkdir(parents=True, exist_ok=True)
    slim = dict(report)
    # Keep trade lists; they are the audit trail for the summary.
    json_path = Path(str(out_prefix) + '.json')
    md_path = Path(str(out_prefix) + '.md')
    json_path.write_text(json.dumps(slim, indent=2, allow_nan=False) + '\n', encoding='utf-8')
    md_path.write_text(render_markdown(report), encoding='utf-8')
    return json_path, md_path


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--cache', type=Path, default=Path('private/history'))
    parser.add_argument('--from', dest='first', default='2024-12')
    parser.add_argument('--to', dest='last', default='2026-11')
    parser.add_argument('--download', action='store_true')
    parser.add_argument('--candles', action='append', default=[],
                        help='SYMBOL:FRAME:path for MT5 candle exports, FRAME is M15, H1 or H4')
    parser.add_argument('--costs', type=Path)
    parser.add_argument('--account-type', choices=('standard', 'raw'))
    parser.add_argument('--slippage-fraction', type=float)
    parser.add_argument('--equity', type=float, default=DEFAULT_ACCOUNT['equity'])
    parser.add_argument('--include-retests', action='store_true')
    parser.add_argument('--train-months', type=int, default=DEFAULT_WINDOWS['train_months'])
    parser.add_argument('--test-months', type=int, default=DEFAULT_WINDOWS['test_months'])
    parser.add_argument('--out', type=Path, default=Path('research/walk-forward'))
    parser.add_argument('--check-promotion', type=Path,
                        help='Read a frozen walk-forward JSON and print the promotion gate result')
    parser.add_argument('--compare-upgrades', action='store_true',
                        help='Also score news blackout, exit variants and the regime brain')
    args = parser.parse_args(argv)
    if args.check_promotion:
        from forward_validation import evaluate_promotion
        report = json.loads(args.check_promotion.read_text(encoding='utf-8'))
        decision = evaluate_promotion(report)
        print(json.dumps(decision, indent=2, allow_nan=False))
        return 0 if decision['passed'] else 2
    costs = load_cost_config(args.costs)
    if args.account_type == 'raw':
        costs['account_type'] = 'raw'
        costs['commission_per_lot_side'] = dict(costs['raw_spread_commission_per_lot_side'])
    if args.slippage_fraction is not None:
        costs['slippage_fraction'] = args.slippage_fraction
    account = dict(DEFAULT_ACCOUNT, equity=args.equity, include_retests=args.include_retests)
    prepared, meta = load_prepared(args.cache, args.candles or None, args.first, args.last, args.download)
    report = build_report(prepared, costs, account,
                          dict(train_months=args.train_months, test_months=args.test_months), meta)
    if args.compare_upgrades:
        from upgrade_eval import compare_upgrades, render_upgrade_markdown
        upgrades = compare_upgrades(prepared, report['windows'], costs, account)
        report['upgrades'] = upgrades
        json_path, md_path = write_outputs(report, args.out)
        md_path.write_text(md_path.read_text(encoding='utf-8') + '\n' + render_upgrade_markdown(upgrades),
                           encoding='utf-8')
    else:
        json_path, md_path = write_outputs(report, args.out)
    print(md_path)
    print(json_path)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
