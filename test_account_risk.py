"""Account-wide risk, scaled slippage, commission sizing and timed exits."""
import copy
import json
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace as Row
from unittest.mock import patch

from broker import (MT5Broker, DrawdownLimit, order_deviation, reserved_open_risk,
                    expected_trade_costs, check_equity_drawdown, DEFAULT_EQUITY_DRAWDOWN_LIMIT)
from execution import manage_paper_positions, run_pattern
from strategies import DEFAULT_RULES
from test_execution import FakeMT5


def broker():
    adapter = object.__new__(MT5Broker)
    adapter.mt5 = FakeMT5()
    adapter.symbol = 'XAUUSDm'
    adapter.entry_gate = None
    adapter.real_authority = lambda status, entry: status['account'] == 123
    return adapter


class AccountRiskTests(unittest.TestCase):
    def setUp(self):
        clock = patch('time.time', return_value=10_000)
        clock.start()
        self.addCleanup(clock.stop)
        self.adapter = broker()
        self.mt = self.adapter.mt5
        self.mt.tick.time = 10_000
        self.account = (123, 'Exness-test')
        self.mt.positions_get = lambda **kwargs: [
            p for p in self.mt.positions if not kwargs.get('symbol') or getattr(p, 'symbol', kwargs.get('symbol')) == kwargs.get('symbol')]
        self.mt.orders_get = lambda **kwargs: [
            o for o in self.mt.orders if not kwargs.get('symbol') or getattr(o, 'symbol', kwargs.get('symbol')) == kwargs.get('symbol')]

    def submit(self, **options):
        settings = dict(direction=1, atr=1, risk_percent=.25, daily_limit=1, max_lots=2,
                        magic=526041, dry_run=False, expected_account=self.account,
                        sizing_mode='percent', enforce_percent_risk=True,
                        enforce_account_open_risk_cap=True, enforce_equity_drawdown_breaker=True)
        return self.adapter.execute(**dict(settings, **options))

    def gold_position(self, volume=.9, sl=99.0):
        return Row(ticket=8, identifier=1, magic=526041, comment='Aurum pattern',
                   time=1000, type=0, volume=volume, sl=sl, tp=102, price_open=100.01,
                   price_current=100.0, symbol='XAUUSDm')

    def test_open_gold_stop_risk_blocks_bitcoin_entry(self):
        self.mt.positions = [self.gold_position(volume=1.0)]
        reserved = reserved_open_risk(self.mt)
        self.assertGreaterEqual(reserved, 100)
        self.adapter.symbol = 'BTCUSDm'
        with self.assertRaisesRegex(RuntimeError, 'reserved by open positions|Minimum lot exceeds'):
            self.submit()
        self.assertFalse(self.mt.sent)

    def test_realized_loss_plus_open_stop_risk_can_exhaust_the_daily_budget(self):
        # Realized loss leaves 80 of the 100 daily budget. The open gold stop still
        # risks 80, so a Bitcoin entry must be refused even though realized P/L alone
        # would have allowed it.
        self.mt.positions = [self.gold_position(volume=.8)]
        self.mt.history_deals_get = lambda *args: [
            Row(type=1, profit=-20, swap=0, commission=0, fee=0, symbol='XAUUSDm', volume=.1)]
        self.mt.account.balance -= 20
        self.mt.account.equity -= 20
        self.adapter.symbol = 'BTCUSDm'
        with self.assertRaisesRegex(RuntimeError, 'reserved by open positions|Minimum lot exceeds'):
            self.submit()
        self.assertFalse(self.mt.sent)

    def test_equity_drawdown_blocks_entries_and_can_disarm(self):
        self.mt.account.equity = 9840  # 1.6% below the 10,000 start-of-day balance
        with self.assertRaises(DrawdownLimit) as raised:
            self.submit()
        self.assertFalse(raised.exception.disarm)
        with self.assertRaises(DrawdownLimit) as raised:
            self.submit(equity_drawdown_disarm=True)
        self.assertTrue(raised.exception.disarm)
        self.assertFalse(self.mt.sent)
        self.assertEqual(DEFAULT_EQUITY_DRAWDOWN_LIMIT, 1.5)

    def test_deviation_scales_with_atr_and_spread_and_stays_inside_bounds(self):
        quiet = order_deviation('XAUUSDm', .01, 1, .01)
        typical = order_deviation('XAUUSDm', .01, 3.92, .16)
        wide = order_deviation('XAUUSDm', .01, 20, .40)
        self.assertEqual(quiet, 10)
        self.assertGreater(typical, quiet)
        self.assertLess(typical, 80)
        self.assertEqual(wide, 80)
        self.assertEqual(order_deviation('BTCUSDm', .01, 80, 8), 40)
        btc_typical = order_deviation('BTCUSDm', .01, 302.53, 28.81)
        self.assertGreater(btc_typical, 40)
        self.assertLess(btc_typical, 1500)
        self.assertEqual(order_deviation('BTCUSDm', .01, 700, 60), 1500)
        result = self.submit(atr=4, dry_run=True)
        expected = order_deviation('XAUUSDm', .01, 4, .01)
        self.assertEqual(result['request']['deviation'], expected)
        self.assertAlmostEqual(result['request']['price'] + expected * .01, 100.01 + expected * .01)

    def test_commission_and_swap_reduce_position_size(self):
        baseline = self.submit(dry_run=True)['request']['volume']
        self.mt.history_deals_get = lambda *args: [
            Row(type=0, profit=0, swap=0, commission=-20, fee=0, symbol='XAUUSDm', volume=.10)]
        info = self.mt.symbol_info('XAUUSDm')
        info.swap_mode = 2
        info.swap_long = -5
        info.swap_short = -5
        self.mt.symbol_info = lambda symbol: info
        sized = self.submit(dry_run=True)['request']['volume']
        self.assertLess(sized, baseline)
        costs = expected_trade_costs(self.mt, 'XAUUSDm', info, True, .10)
        self.assertGreater(costs, 0)

    def test_missing_stop_on_an_open_position_blocks_new_entries(self):
        self.mt.positions = [Row(ticket=3, type=0, volume=.1, sl=0, symbol='BTCUSDm',
                                 magic=0, comment='manual')]
        with self.assertRaisesRegex(RuntimeError, 'no stop-loss'):
            self.submit()
        self.assertFalse(self.mt.sent)


class TimedExitManagementTests(unittest.TestCase):
    def setUp(self):
        self.adapter = broker()
        self.mt = self.adapter.mt5
        self.account = (123, 'Exness-test')
        self.mt.positions_get = lambda **kwargs: [
            p for p in self.mt.positions if not kwargs.get('symbol') or getattr(p, 'symbol', None) == kwargs.get('symbol')]
        at = int(time.time()) // 900 * 900
        self.expired = Row(ticket=8, identifier=123, magic=526041, comment='Aurum pattern',
                           time=at - 24 * 900, type=0, volume=.22, sl=99, tp=102,
                           price_open=100.01, symbol='XAUUSDm')

    def test_real_exit_requires_session_after_restart(self):
        self.check_worker_exit(False)

    def test_real_exit_remains_authorized_after_stopping_entries(self):
        self.check_worker_exit(True)

    def check_worker_exit(self, authorized):
        import server
        from threading import Event
        stop = Event()
        self.mt.positions = [self.expired]
        with tempfile.TemporaryDirectory() as folder:
            saved = Path(folder) / 'state.json'
            settings = {**server.DEFAULT, 'armed': False, 'live': False,
                        'last_account': 'Exness-test:123:XAUUSDm', 'magic': 526041}
            strategy = Row(active=lambda: dict(id=2, name='Patterns',
                                               rules={**DEFAULT_RULES, 'engine': 'patterns',
                                                      'symbols': ['XAUUSDm']}))
            self.adapter.bars = lambda **kwargs: [Row(time=int(time.time()) // 3600 * 3600 - 3600, close=100)]
            report = dict(account=123, server='Exness-test', last=int(time.time()) // 900 * 900 - 900,
                          context={'H1': 1, 'H4': 1}, strategies=[])
            session = {'identity': server.real_identity(self.adapter.status())} if authorized else {}
            with patch.multiple(server, broker=self.adapter, state=settings, strategy_book=strategy, real_session=session,
                                snapshot={}, market_reports={'XAUUSDm': report},
                                pattern_logs={}, STATE_FILE=saved, LOG_FILE=Path(folder) / 'events.jsonl'), \
                    patch.object(server, 'run_training'), patch.object(server, 'refresh_market_reports'), \
                    patch.object(server, 'refresh_account_trades'), patch.object(server, 'inspect', return_value=([], {})), \
                    patch.object(server.PriorityCycle, 'idle', side_effect=lambda seconds: stop.set()), \
                    patch.object(server.time, 'sleep', side_effect=AssertionError('Unexpected worker failure')):
                server.worker('XAUUSDm', stop=stop)
            if not authorized:
                self.assertFalse(self.mt.sent)
                return
            self.assertEqual(self.mt.sent[0]['position'], 8)
            self.assertEqual(self.mt.sent[0]['comment'], 'Aurum pattern timeout')
            self.assertFalse(settings['armed'])
            self.assertFalse(settings['live'])

    def test_paper_timed_exit_uses_persisted_state_without_broker_orders(self):
        at = int(time.time()) // 900 * 900
        settings = dict(paper_positions=[dict(
            symbol='XAUUSDm', direction=1, volume=.22, entry=100.01, sl=99, tp=102,
            time=at - 24 * 900, magic=526041, comment='Aurum pattern',
            account=123, server='Exness-test')])
        events = []
        closed = manage_paper_positions(self.adapter, settings, self.account,
                                        lambda: events.append('saved'),
                                        lambda kind, detail: events.append(kind))
        self.assertEqual(len(closed), 1)
        self.assertEqual(closed[0]['reason'], '24 completed M15 candles elapsed.')
        self.assertEqual(settings['paper_positions'], [])
        self.assertFalse(self.mt.sent)
        self.assertIn('saved', events)
        self.assertIn('exit', events)

    def test_paper_fill_is_persisted_for_later_management(self):
        at = int(time.time()) // 900 * 900 - 900
        signal = dict(direction=1, side='BUY', time=at, atr=1, zone=[99.5, 100.5],
                      stop=99, target=102, why='Qualified setup.',
                      assessment={'qualified': True, 'probability': .75,
                                  'pattern': {'qualified': True, 'matches': 20, 'target_rate': .75}})
        report = dict(account=123, server='Exness-test', last=at, context={'H1': 1, 'H4': 1},
                      strategies=[dict(name='Range breakout', signal=signal)])
        settings = dict(armed=True, live=False, risk_percent=.25, daily_limit=1, max_lots=1, magic=526041,
                        sizing_mode='percent', enforce_percent_risk=True,
                        enforce_account_open_risk_cap=True, enforce_equity_drawdown_breaker=True)
        detail = run_pattern(self.adapter, report, self.account,
                             {**DEFAULT_RULES, 'engine': 'patterns', 'symbols': ['XAUUSDm']},
                             settings, lambda: None, lambda *args: None)
        self.assertEqual(detail['mode'], 'paper')
        self.assertEqual(len(settings['paper_positions']), 1)
        self.assertEqual(settings['paper_positions'][0]['symbol'], 'XAUUSDm')
        self.assertFalse(self.mt.sent)

    def test_settings_accept_drawdown_limits_and_keep_restart_disarmed(self):
        import server
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'state.json'
            with patch.object(server, 'DATA', Path(folder)), patch.object(server, 'state', dict(server.DEFAULT)), \
                    patch.object(server, 'STATE_FILE', path), patch.object(server, 'LOG_FILE', Path(folder) / 'events.jsonl'), \
                    patch.object(server, 'strategy_book', None), patch.object(server, 'snapshot', {}):
                server.state.update(armed=True, live=True, paper_positions=[{'symbol': 'XAUUSDm'}],
                                    equity_drawdown_limit=2.0, equity_drawdown_disarm=True)
                server.write_state()
                server.load_market('XAUUSDm')
                self.assertFalse(server.state['armed'])
                self.assertFalse(server.state['live'])
                self.assertEqual(server.state['paper_positions'], [{'symbol': 'XAUUSDm'}])
                self.assertEqual(server.state['equity_drawdown_limit'], 2.0)
                saved = json.loads(path.read_text())
                self.assertFalse(saved['armed'])
                self.assertEqual(saved['paper_positions'][0]['symbol'], 'XAUUSDm')


if __name__ == '__main__':
    unittest.main()
