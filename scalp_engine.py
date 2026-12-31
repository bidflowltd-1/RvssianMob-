"""Adaptive scalp decision engine shared by the live path and the tick backtester."""
from __future__ import annotations

import time
from collections import deque

from scalp_config import CONTRACTS, MODE_PARAMS, live_enabled, mode_params
from scalp_features import TickFeatureEngine
from scalp_model import OnlineEdgeModel, choose_setup
from scalp_risk import margin_required, note_close, optional_block, size_scalp_volume


class AdaptiveScalpEngine:
    def __init__(self, mode, symbol, config, news_calendar=None):
        if mode not in MODE_PARAMS:
            raise ValueError('Unknown scalp mode.')
        self.mode = mode
        self.symbol = symbol
        self.config = config
        self.params = mode_params(mode)
        self.features = TickFeatureEngine(
            symbol,
            window_ms=self.params['feature_window_ms'],
            high_low_ms=self.params['high_low_window_ms'],
        )
        self.model = OnlineEdgeModel(
            lr=config.get('model_lr', 0.05),
            l2=config.get('model_l2', 0.01),
            decay=config.get('model_decay', 0.995),
        )
        self.news_calendar = news_calendar
        self.positions = []
        self.pending = None
        self.closed = []
        self.decisions = deque(maxlen=200)
        self.state = dict(
            open_count=0, trade_times=[], day_start_equity=40.0, day_pnl=0.0,
            loss_streak=0, cooldown_until=0, last_latency_ms=0.0, last_slippage_points=0.0,
            equity=40.0, day=None,
        )
        self.last_decision = dict(action='wait', reason='Engine starting.')
        self.latency_samples = deque(maxlen=200)
        self.spread_paid = deque(maxlen=200)

    def _news(self, time_ms):
        if not self.config.get('news_blackout', True) or self.news_calendar is None:
            return False
        return bool(self.news_calendar.in_blackout(time_ms // 1000))

    def _roll_day(self, time_ms):
        day = time_ms // 86_400_000
        if self.state['day'] != day:
            self.state['day'] = day
            self.state['day_start_equity'] = self.state['equity']
            self.state['day_pnl'] = 0.0

    def cost_price(self, features, costs):
        commission = 2.0 * float(costs['commission_per_lot_side'][self.symbol])
        contract = float(costs['contract_size'][self.symbol])
        commission_price = commission / contract if contract else 0.0
        slip = float(costs.get('slippage_fraction', 0.5)) * features['spread']
        return features['spread'] + commission_price + slip

    def decide(self, time_ms, bid, ask, costs, equity=None, free_margin=None, leverage=None):
        started = time.perf_counter()
        if equity is not None:
            self.state['equity'] = float(equity)
        self._roll_day(time_ms)
        second = time_ms // 1000
        if getattr(self, '_news_second', None) != second:
            self._news_second = second
            self._news_flag = self._news(time_ms)
        news = self._news_flag
        features = self.features.update(time_ms, bid, ask, news_blackout=news)
        if features is None:
            decision = dict(action='wait', reason='Invalid quote.', time_ms=time_ms)
            self.last_decision = decision
            return decision
        self.state['open_count'] = len(self.positions)
        if features['ticks'] < self.params['warmup_ticks']:
            decision = dict(action='wait', reason='Warming up tick features.', time_ms=time_ms,
                            features=features)
            self.last_decision = decision
            return decision
        blocked = optional_block(self.config, self.state, features, time_ms, self.mode, self.symbol)
        if blocked:
            decision = dict(action='skip', reason=blocked, time_ms=time_ms, features=features)
            self.last_decision = decision
            self.decisions.append(decision)
            return decision
        cost = self.cost_price(features, costs)
        margin = float(self.config.get('edge_margin', 0.0))
        chosen, info = choose_setup(features, self.mode, self.model, cost, margin)
        if chosen is None:
            decision = dict(action='wait', reason=info['reason'], time_ms=time_ms,
                            regime=info.get('regime'), features=features, model=info.get('best'))
            self.last_decision = decision
            return decision
        side = chosen['side']
        entry = features['ask'] if side > 0 else features['bid']
        stop_distance = max(
            features['spread'] * self.params['min_stop_spread_mult'],
            features['realized_vol'] * features['mid'] * self.params['stop_vol_mult'] * 100.0,
            features['spread'] * 2.0,
        )
        stop = entry - side * stop_distance
        target = entry + side * stop_distance * self.params['target_r']
        sizing = size_scalp_volume(
            self.symbol, self.state['equity'], self.config.get('risk_percent', 0.10),
            entry, stop, self.config,
        )
        if sizing['volume'] <= 0:
            decision = dict(action='skip', reason='Volume is below the broker minimum and fallback is off.',
                            time_ms=time_ms, features=features)
            self.last_decision = decision
            return decision
        lev = (leverage if leverage is not None
               else (self.config.get('leverage') or {}).get(self.symbol, 2000.0))
        needed = margin_required(self.symbol, sizing['volume'], entry, lev)
        if self.config.get('check_margin', True) and free_margin is not None and free_margin + 1e-12 < needed:
            decision = dict(action='skip', reason='Free margin is below the amount needed for this lot.',
                            time_ms=time_ms, features=features, margin_required=needed)
            self.last_decision = decision
            return decision
        if self.config.get('require_stop_loss', True) and not (stop > 0 and side * (entry - stop) > 0):
            decision = dict(action='skip', reason='A broker-side stop-loss could not be priced.',
                            time_ms=time_ms, features=features)
            self.last_decision = decision
            return decision
        decision = dict(
            action='enter',
            reason=chosen['reason'],
            time_ms=time_ms,
            mode=self.mode,
            symbol=self.symbol,
            side=side,
            setup=chosen['setup'],
            regime=chosen['regime'],
            predicted_net=chosen['predicted_net'],
            cost=cost,
            margin=margin,
            entry=entry,
            stop=stop,
            target=target,
            volume=sizing['volume'],
            sizing=sizing,
            hold_ms=self.params['hold_ms'],
            features=features,
            vector=chosen['vector'],
            live=live_enabled(self.config, self.mode, self.symbol),
        )
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        decision['decision_ms'] = elapsed_ms
        self.latency_samples.append(elapsed_ms)
        self.last_decision = decision
        self.decisions.append(decision)
        return decision

    def remember_open(self, position):
        self.positions.append(position)
        self.state['trade_times'].append(position['entry_time_ms'])
        self.state['open_count'] = len(self.positions)
        self.spread_paid.append(position.get('spread', 0.0))

    def remember_close(self, position, net_cash, net_move, time_ms):
        self.positions = [row for row in self.positions if row is not position and row.get('id') != position.get('id')]
        self.state['open_count'] = len(self.positions)
        self.state['equity'] += net_cash
        note_close(self.config, self.state, net_cash, time_ms)
        self.model.update(position['setup'], position['regime'], position['vector'], net_move)
        self.closed.append(position)

    def snapshot(self):
        closed = self.closed[-50:]
        nets = [row.get('net_cash', 0.0) for row in closed]
        spreads = list(self.spread_paid)
        latencies = list(self.latency_samples)
        last = self.last_decision or {}
        model = last.get('model') or last
        return dict(
            mode=self.mode,
            symbol=self.symbol,
            live=live_enabled(self.config, self.mode, self.symbol),
            paper=bool(self.config.get('paper_enabled', True)),
            open_positions=len(self.positions),
            trades=len(self.closed),
            last_decision=dict(
                action=last.get('action'),
                reason=last.get('reason'),
                setup=last.get('setup'),
                regime=last.get('regime'),
                predicted_net=last.get('predicted_net', (model or {}).get('predicted_net')),
            ),
            rolling_expectancy=(sum(nets) / len(nets)) if nets else None,
            average_spread=(sum(spreads) / len(spreads)) if spreads else None,
            average_latency_ms=(sum(latencies) / len(latencies)) if latencies else None,
            model_edge=last.get('predicted_net'),
            trade_rate_per_hour=self._trade_rate(),
        )

    def _trade_rate(self):
        if not self.state['trade_times']:
            return 0.0
        newest = self.state['trade_times'][-1]
        recent = [stamp for stamp in self.state['trade_times'] if newest - stamp <= 3_600_000]
        return float(len(recent))
