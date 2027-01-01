"""Causal tick-level scalp backtester using Exness bid/ask quotes."""
from __future__ import annotations

import csv
import io
import zipfile
from calendar import timegm
from pathlib import Path

from scalp_config import COSTS, CONTRACTS, DEFAULT_LEVERAGE
from scalp_engine import AdaptiveScalpEngine
from scalp_risk import margin_required
from walk_forward import bootstrap_expectancy, max_drawdown, summarize_trades, swap_cost, utc_datetime


def parse_exness_time_ms(value):
    text = value.strip().strip('"').rstrip('Z')
    date, clock = text.split(' ')
    year, month, day = (int(part) for part in date.split('-'))
    hour, minute, second = clock.split(':')
    if '.' in second:
        whole, frac = second.split('.', 1)
        millis = int((frac + '000')[:3])
        sec = int(whole)
    else:
        millis = 0
        sec = int(float(second))
    stamp = timegm((year, month, day, int(hour), int(minute), sec, 0, 0, 0))
    return stamp * 1000 + millis


def iter_archive_ticks_ms(path, symbol):
    path = Path(path)
    with zipfile.ZipFile(path) as archive:
        names = [info for info in archive.infolist() if info.filename.lower().endswith('.csv')]
        if len(names) != 1:
            raise ValueError(f'Expected one CSV inside {path.name}')
        with archive.open(names[0]) as raw:
            header = raw.readline().decode('utf-8', 'replace')
            lowered = [cell.strip().strip('"').lower() for cell in header.split(',')]
            if 'timestamp' not in lowered or 'bid' not in lowered or 'ask' not in lowered:
                raise ValueError(f'Unexpected archive header in {path.name}')
            for raw_line in raw:
                if not raw_line or raw_line == b'\n':
                    continue
                line = raw_line.decode('utf-8', 'replace').strip()
                parts = line.split(',')
                if len(parts) < 5:
                    continue
                if parts[1].strip().strip('"') != symbol:
                    raise ValueError(f'Unexpected symbol in {path.name}')
                yield parse_exness_time_ms(parts[2]), float(parts[3]), float(parts[4])


def cash_pnl(symbol, side, entry, exit_price, volume, costs):
    return side * (exit_price - entry) * volume * costs['contract_size'][symbol]


def commission_cost(symbol, volume, costs):
    return 2.0 * float(costs['commission_per_lot_side'][symbol]) * volume


def apply_slippage(side, price, spread, costs, entry=True):
    slip = float(costs.get('slippage_fraction', 0.5)) * spread
    if entry:
        return price + side * slip
    return price - side * slip


class TickBacktester:
    def __init__(self, mode, symbol, config, costs=None, latency_ms=150, news_calendar=None,
                 equity=10000.0, leverage=None, account_guards=None):
        self.mode = mode
        self.symbol = symbol
        self.config = config
        self.costs = dict(costs or COSTS)
        self.latency_ms = int(latency_ms)
        self.engine = AdaptiveScalpEngine(mode, symbol, config, news_calendar=news_calendar)
        self.equity = float(equity)
        self.start_equity = float(equity)
        self.leverage = float(leverage if leverage is not None else DEFAULT_LEVERAGE[symbol])
        self.account_guards = account_guards or {}
        self.pending = None
        self.trades = []
        self.equity_path = [self.equity]
        self.next_id = 1
        self.used_margin = 0.0

    def _free_margin(self, price):
        used = 0.0
        for position in self.engine.positions:
            used += margin_required(self.symbol, position['volume'], price, self.leverage)
        self.used_margin = used
        return self.equity - used

    def _fill_entry(self, decision, time_ms, bid, ask):
        side = decision['side']
        spread = ask - bid
        raw = ask if side > 0 else bid
        price = apply_slippage(side, raw, spread, self.costs, entry=True)
        volume = decision['volume']
        needed = margin_required(self.symbol, volume, price, self.leverage)
        if self.config.get('check_margin', True) and self._free_margin(price) + 1e-12 < needed:
            return None
        stop = decision['stop']
        target = decision['target']
        # Keep the stop on the correct side of the actual fill.
        if side * (price - stop) <= 0:
            distance = abs(decision['entry'] - decision['stop'])
            stop = price - side * distance
            target = price + side * distance * (abs(decision['target'] - decision['entry']) / max(distance, 1e-12))
        position = dict(
            id=self.next_id,
            side=side,
            volume=volume,
            entry=price,
            stop=stop,
            target=target,
            entry_time_ms=time_ms,
            decision_time_ms=decision['time_ms'],
            hold_ms=decision['hold_ms'],
            setup=decision['setup'],
            regime=decision['regime'],
            vector=decision['vector'],
            spread=spread,
            reason=decision['reason'],
            predicted_net=decision['predicted_net'],
        )
        self.next_id += 1
        self.engine.remember_open(position)
        return position

    def _close(self, position, time_ms, bid, ask, reason):
        side = position['side']
        spread = ask - bid
        raw = bid if side > 0 else ask
        price = apply_slippage(side, raw, spread, self.costs, entry=False)
        if reason == 'stop':
            price = position['stop'] - side * float(self.costs.get('slippage_fraction', 0.5)) * spread
        gross = cash_pnl(self.symbol, side, position['entry'], price, position['volume'], self.costs)
        commission = commission_cost(self.symbol, position['volume'], self.costs)
        swap = swap_cost(self.symbol, side, position['volume'],
                         position['entry_time_ms'] // 1000, time_ms // 1000, self.costs)
        spread_cost = position['spread'] * position['volume'] * self.costs['contract_size'][self.symbol]
        slip_cost = abs(price - raw) * position['volume'] * self.costs['contract_size'][self.symbol]
        costs = commission + swap + spread_cost + slip_cost
        net = gross - commission - swap
        risk = abs(position['entry'] - position['stop']) * position['volume'] * self.costs['contract_size'][self.symbol]
        trade = dict(
            symbol=self.symbol,
            mode=self.mode,
            setup=position['setup'],
            regime=position['regime'],
            side=side,
            volume=position['volume'],
            entry=position['entry'],
            exit=price,
            entry_time=position['entry_time_ms'] // 1000,
            exit_time=time_ms // 1000,
            hold_ms=time_ms - position['entry_time_ms'],
            reason=reason,
            gross_cash=gross,
            net_cash=net,
            costs=costs,
            spread_paid=position['spread'],
            net_r=(net / risk) if risk > 0 else 0.0,
            decision_reason=position['reason'],
        )
        net_move = side * (price - position['entry']) - position['spread']
        self.engine.remember_close(position, net, net_move, time_ms)
        self.equity += net
        self.equity_path.append(self.equity)
        self.trades.append(trade)
        return trade

    def on_tick(self, time_ms, bid, ask, score=True):
        if not (bid > 0 and ask >= bid):
            return
        # Manage open positions on the executable quote first.
        still_open = []
        for position in list(self.engine.positions):
            side = position['side']
            exit_price = bid if side > 0 else ask
            reason = None
            if side * (exit_price - position['stop']) <= 0:
                reason = 'stop'
            elif side * (exit_price - position['target']) >= 0:
                reason = 'target'
            elif time_ms - position['entry_time_ms'] >= position['hold_ms']:
                reason = 'timeout'
            if reason:
                trade = self._close(position, time_ms, bid, ask, reason)
                if not score:
                    trade['warmup'] = True
            else:
                still_open.append(position)
        if self.pending and time_ms >= self.pending['time_ms'] + self.latency_ms:
            self._fill_entry(self.pending, time_ms, bid, ask)
            self.pending = None
        free = self._free_margin(0.5 * (bid + ask))
        decision = self.engine.decide(
            time_ms, bid, ask, self.costs, equity=self.equity,
            free_margin=free, leverage=self.leverage,
        )
        if decision.get('action') == 'enter' and self.pending is None:
            if self.config.get('enforce_account_open_risk_cap') and self.account_guards.get('open_risk_block'):
                return
            if self.config.get('enforce_equity_drawdown_breaker') and self.account_guards.get('drawdown_block'):
                return
            self.pending = decision

    def run(self, ticks, score_from_ms=None, score_to_ms=None):
        for time_ms, bid, ask in ticks:
            score = True
            if score_from_ms is not None and time_ms < score_from_ms:
                score = False
            if score_to_ms is not None and time_ms >= score_to_ms:
                break
            self.on_tick(time_ms, bid, ask, score=score)
        scored = [trade for trade in self.trades if not trade.get('warmup')]
        if score_from_ms is not None:
            scored = [trade for trade in scored if trade['entry_time'] * 1000 >= score_from_ms]
        return scored


def summarize_scalp(trades, start_equity, days):
    summary = summarize_trades(trades, start_equity)
    holds = [trade['hold_ms'] for trade in trades]
    summary['average_hold_ms'] = (sum(holds) / len(holds)) if holds else None
    summary['trades_per_day'] = (len(trades) / days) if days else None
    summary['average_spread'] = (
        sum(trade['spread_paid'] for trade in trades) / len(trades) if trades else None
    )
    return summary


def simulate_small_account(trades, start_equity=40.0, symbol='XAUUSDm', leverage=None, ruin_paths=2000, seed=7):
    """Replay OOS trades at the recorded min-lot cash results on a $40 account."""
    import random
    leverage = float(leverage if leverage is not None else DEFAULT_LEVERAGE[symbol])
    equity = float(start_equity)
    path = [equity]
    ruined = False
    ruin_trade = None
    for index, trade in enumerate(trades):
        # Scale cash to the trade's own volume; the walk-forward already sizes min lot on $40.
        equity += trade['net_cash']
        path.append(equity)
        price = trade['entry']
        needed = margin_required(symbol, CONTRACTS[symbol]['volume_min'], price, leverage)
        if equity < needed:
            ruined = True
            ruin_trade = index + 1
            break
    peak = start_equity
    max_dd = 0.0
    for value in path:
        peak = max(peak, value)
        max_dd = max(max_dd, peak - value)
    pnls = [trade['net_cash'] for trade in trades]
    rng = random.Random(seed)
    ruin_hits = 0
    if pnls:
        for _ in range(ruin_paths):
            cash = float(start_equity)
            dead = False
            for _step in range(len(pnls)):
                cash += pnls[rng.randrange(len(pnls))]
                price = trades[0]['entry']
                needed = margin_required(symbol, CONTRACTS[symbol]['volume_min'], price, leverage)
                if cash < needed:
                    dead = True
                    break
            ruin_hits += int(dead)
    days = 1.0
    if trades:
        days = max((trades[-1]['exit_time'] - trades[0]['entry_time']) / 86400.0, 1.0)
    return dict(
        start_equity=start_equity,
        end_equity=path[-1],
        equity_path_points=len(path),
        min_equity=min(path),
        max_drawdown_cash=max_dd,
        max_drawdown_percent=(max_dd / start_equity * 100.0) if start_equity else None,
        ruined=ruined,
        ruin_trade=ruin_trade,
        ruin_probability=(ruin_hits / ruin_paths) if pnls else None,
        leverage=leverage,
        trades=len(trades),
        trades_per_day=(len(trades) / days) if trades else 0.0,
        bootstrap_expectancy_cash=bootstrap_expectancy(pnls) if pnls else dict(low=None, high=None, mean=None),
        max_drawdown_r=max_drawdown([trade['net_r'] for trade in trades]) if trades else 0.0,
    )
