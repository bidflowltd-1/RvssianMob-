"""Live/paper runtime for the adaptive scalp engine. Hot path stays off dashboard I/O."""
from __future__ import annotations

import queue
import threading
import time
from pathlib import Path

from scalp_config import MAGIC, SYMBOLS, live_enabled, load_config, save_config
from scalp_engine import AdaptiveScalpEngine
from scalp_config import COSTS


class AdaptiveScalpRuntime:
    def __init__(self, data_dir, live_feed=None, broker_factory=None, news_calendar=None,
                 authority=None):
        self.data_dir = Path(data_dir)
        self.config_path = self.data_dir / 'adaptive-scalp.json'
        self.config = load_config(self.config_path)
        if not self.config_path.exists():
            save_config(self.config_path, self.config)
        self.live_feed = live_feed
        self.broker_factory = broker_factory
        self.news_calendar = news_calendar
        self.authority = authority
        self.engines = {
            (mode, symbol): AdaptiveScalpEngine(mode, symbol, self.config, news_calendar=news_calendar)
            for mode in ('scalp', 'instant_scalp') for symbol in SYMBOLS
        }
        self.log_queue = queue.Queue(maxsize=1000)
        self.stop = threading.Event()
        self.thread = None
        self.log_thread = None
        self.status = dict(running=False, message='Adaptive scalp runtime idle.')
        self.paper_positions = []
        self.last_send_ms = None

    def start(self):
        if self.thread and self.thread.is_alive():
            return
        self.stop.clear()
        self.log_thread = threading.Thread(target=self._drain_logs, name='adaptive-scalp-log', daemon=True)
        self.thread = threading.Thread(target=self._loop, name='adaptive-scalp-hot', daemon=True)
        self.log_thread.start()
        self.thread.start()
        self.status.update(running=True, message='Adaptive scalp runtime running.')

    def close(self):
        self.stop.set()
        if self.thread:
            self.thread.join(timeout=2)
        self.status.update(running=False, message='Adaptive scalp runtime stopped.')

    def reload_config(self, overlay=None):
        if overlay:
            from scalp_config import _merge
            self.config = _merge(self.config, overlay)
            save_config(self.config_path, self.config)
        else:
            self.config = load_config(self.config_path)
        for engine in self.engines.values():
            engine.config = self.config
        return self.config

    def snapshot(self):
        books = [engine.snapshot() for engine in self.engines.values()]
        return dict(
            running=bool(self.thread and self.thread.is_alive()),
            message=self.status.get('message'),
            config=dict(
                scalp_live_enabled=self.config.get('scalp_live_enabled'),
                paper_enabled=self.config.get('paper_enabled', True),
                risk_percent=self.config.get('risk_percent'),
                edge_margin=self.config.get('edge_margin'),
                use_min_lot_fallback=self.config.get('use_min_lot_fallback'),
                optional_gates={
                    key: self.config.get(key) for key in self.config
                    if key.startswith('enforce_')
                },
            ),
            books=books,
            last_send_ms=self.last_send_ms,
        )

    def _log(self, event, payload):
        try:
            self.log_queue.put_nowait((time.time(), event, payload))
        except queue.Full:
            pass

    def _drain_logs(self):
        path = self.data_dir / 'adaptive-scalp.log'
        while not self.stop.is_set() or not self.log_queue.empty():
            try:
                stamp, event, payload = self.log_queue.get(timeout=0.2)
            except queue.Empty:
                continue
            try:
                path.parent.mkdir(parents=True, exist_ok=True)
                with path.open('a', encoding='utf-8') as handle:
                    handle.write(f'{stamp:.3f} {event} {payload}\n')
            except OSError:
                pass

    def _quotes(self):
        if self.live_feed is None:
            return None
        try:
            report = self.live_feed.read_quotes()
        except Exception:
            return None
        if not report or report.get('error') or report.get('stale'):
            return None
        return report

    def _loop(self):
        while not self.stop.is_set():
            started = time.perf_counter()
            report = self._quotes()
            if report:
                now_ms = int(time.time() * 1000)
                equity = float(report.get('equity') or 40.0)
                for symbol in SYMBOLS:
                    quote = (report.get('quotes') or {}).get(symbol) or {}
                    if 'bid' not in quote or 'ask' not in quote:
                        continue
                    bid, ask = float(quote['bid']), float(quote['ask'])
                    stamp = int(quote.get('time_msc') or now_ms)
                    self._manage_paper(symbol, stamp, bid, ask)
                    for mode in ('scalp', 'instant_scalp'):
                        engine = self.engines[(mode, symbol)]
                        decision = engine.decide(stamp, bid, ask, COSTS, equity=equity, free_margin=equity)
                        if decision.get('action') != 'enter':
                            continue
                        self._execute(engine, decision, report, started)
            time.sleep(0.02)

    def _manage_paper(self, symbol, time_ms, bid, ask):
        remaining = []
        for position in self.paper_positions:
            if position['symbol'] != symbol:
                remaining.append(position)
                continue
            side = position['side']
            price = bid if side > 0 else ask
            reason = None
            if side * (price - position['stop']) <= 0:
                reason = 'stop'
            elif side * (price - position['target']) >= 0:
                reason = 'target'
            elif time_ms - position['entry_time_ms'] >= position['hold_ms']:
                reason = 'timeout'
            if reason:
                net = side * (price - position['entry']) * position['volume'] * (100.0 if symbol == 'XAUUSDm' else 1.0)
                engine = self.engines[(position['mode'], symbol)]
                engine.remember_close(position, net, side * (price - position['entry']), time_ms)
                self._log('paper_exit', dict(symbol=symbol, reason=reason, net=net))
            else:
                remaining.append(position)
        self.paper_positions = remaining

    def _execute(self, engine, decision, report, started):
        mode, symbol = decision['mode'], decision['symbol']
        live = live_enabled(self.config, mode, symbol)
        send_started = time.perf_counter()
        if not live:
            if not self.config.get('paper_enabled', True):
                return
            fill = decision['entry']
            position = dict(decision, entry=fill, entry_time_ms=decision['time_ms'], id=time.time_ns())
            engine.remember_open(position)
            self.paper_positions.append(position)
            self.last_send_ms = (time.perf_counter() - started) * 1000.0
            self._log('paper_entry', dict(mode=mode, symbol=symbol, reason=decision['reason'],
                                          latency_ms=self.last_send_ms))
            return
        if self.broker_factory is None:
            self._log('live_skip', 'No broker factory is attached.')
            return
        try:
            self._send_live(decision, report)
        except Exception as exc:
            self._log('live_error', str(exc))
        self.last_send_ms = (time.perf_counter() - send_started) * 1000.0
        engine.state['last_latency_ms'] = self.last_send_ms
        self._log('live_send', dict(mode=mode, symbol=symbol, latency_ms=self.last_send_ms,
                                    reason=decision['reason']))

    def _send_live(self, decision, report):
        from broker import select_filling
        adapter = self.broker_factory(decision['symbol'])
        mt5 = adapter.mt5
        status = adapter.status()
        if not status.get('trade_allowed'):
            raise RuntimeError('MT5 trading is not allowed.')
        if status.get('account_type') == 'real':
            if not self.authority or not self.authority(status):
                raise RuntimeError('Real adaptive scalp orders need the existing Scalp real-money approval.')
        info = mt5.symbol_info(decision['symbol'])
        tick = mt5.symbol_info_tick(decision['symbol'])
        if not info or not tick:
            raise RuntimeError('Symbol quote unavailable.')
        side = decision['side']
        price = tick.ask if side > 0 else tick.bid
        volume = decision['volume']
        if self.config.get('check_margin', True):
            margin = mt5.order_calc_margin(
                mt5.ORDER_TYPE_BUY if side > 0 else mt5.ORDER_TYPE_SELL,
                decision['symbol'], volume, price,
            )
            account = mt5.account_info()
            if margin is None or account is None or account.margin_free < margin:
                raise RuntimeError('Free margin is insufficient for the minimum scalp lot.')
        request = dict(
            action=mt5.TRADE_ACTION_DEAL,
            symbol=decision['symbol'],
            volume=float(volume),
            type=mt5.ORDER_TYPE_BUY if side > 0 else mt5.ORDER_TYPE_SELL,
            price=price,
            sl=float(decision['stop']),
            tp=float(decision['target']),
            deviation=20,
            magic=MAGIC,
            comment=f"Aurum {decision['mode']}",
            type_filling=select_filling(mt5, info, allow_return=True),
            type_time=mt5.ORDER_TIME_GTC,
        )
        if not request['sl']:
            raise RuntimeError('Refusing a scalp order without a stop-loss.')
        result = mt5.order_send(request)
        if result is None:
            raise RuntimeError(f'order_send failed: {mt5.last_error()}')
        return result
