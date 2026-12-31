"""No terminal or orders. Exercise Main's request and broker boundaries."""
import unittest
from unittest.mock import patch
from types import SimpleNamespace

import server
from broker import MT5Broker


class MainAuthorityTests(unittest.TestCase):
    def setUp(self):
        self.account = dict(server='Server', account=42, account_type='real', currency='GBP',
                            connected=True, trade_allowed=True)
        self.settings = dict(armed=False, live=True, risk_percent=.25, daily_limit=1,
                             max_lots=.1, equity_drawdown_limit=1.5, equity_drawdown_disarm=False)
        self.body = dict(armed=True, expected_main=['Server', 42, 'real', True],
                         real_review=['GBP', .25, 1, .1, 1.5, False])

    def test_review(self):
        server.validate_main_request(self.body, self.settings, self.account, 1)
        for body, settings, account, age in [
            ({'armed': True}, {}, {}, 1),
            ({**self.body, 'live': True}, {}, {}, 1),
            ({**self.body, 'max_lots': 1}, {}, {}, 1),
            (self.body, {}, {}, 16),
            (self.body, {}, {'server': 'Other'}, 1),
            (self.body, {}, {'account': 43}, 1),
            (self.body, {}, {'trade_allowed': False}, 1),
            (self.body, {}, {'currency': 'USD'}, 1),
            (self.body, {'max_lots': .2}, {}, 1),
            (self.body, {'armed': True}, {}, 1),
            ({'risk_percent': 1}, {'armed': True}, {}, 1),
            ({'live': True}, {'armed': True, 'live': False}, {}, 1),
        ]:
            with self.subTest(body=body, settings=settings, account=account, age=age):
                with self.assertRaises(ValueError):
                    server.validate_main_request(body, self.settings | settings, self.account | account, age)

    def test_disarm_and_paper(self):
        server.validate_main_request({'armed': False}, self.settings, {}, 100)
        server.validate_main_request({'armed': True}, self.settings | {'live': False}, self.account, 1)

    def test_authority_scope(self):
        broker = object.__new__(MT5Broker)
        broker.real_authority = server.real_authority
        with patch.object(server, 'real_session', {}), patch.object(server, 'state', self.settings):
            with self.assertRaises(RuntimeError):
                broker.verify_real_authority(self.account)
            server.real_session['identity'] = server.real_identity(self.account)
            broker.verify_real_authority(self.account)
            with self.assertRaises(RuntimeError):
                broker.verify_real_authority(self.account, entry=True)
            self.settings['armed'] = True
            broker.verify_real_authority(self.account, entry=True)
            for changed in [{'server': 'B'}, {'account': 9}, {'connected': False}, {'trade_allowed': False}]:
                with self.assertRaises(RuntimeError):
                    broker.verify_real_authority(self.account | changed)
            server.real_session.clear()
            with self.assertRaises(RuntimeError):
                broker.verify_real_authority(self.account, entry=True)

    def test_permissions(self):
        broker = object.__new__(MT5Broker)
        broker.symbol = 'XAUUSDm'
        a = SimpleNamespace(login=42, server='Server', trade_mode=2, currency='GBP', balance=1.,
                            equity=1., trade_allowed=True, trade_expert=True)
        t = SimpleNamespace(connected=True, trade_allowed=True, tradeapi_disabled=False)
        broker.mt5 = SimpleNamespace(account_info=lambda: a, terminal_info=lambda: t,
                                     symbol_info=lambda symbol: SimpleNamespace(digits=2))
        with patch('terminal_guard.verify_process'), patch('terminal_guard.verify_current'):
            self.assertTrue(broker.status()['trade_allowed'])
            a.trade_expert = False
            self.assertFalse(broker.status()['trade_allowed'])
            a.trade_expert = True
            t.tradeapi_disabled = True
            self.assertFalse(broker.status()['trade_allowed'])
            del t.tradeapi_disabled
            self.assertFalse(broker.status()['trade_allowed'])

    def test_mt5_structured_rates(self):
        import numpy as np
        from broker import typical_conditions_from_bars
        from live_brain import candles_from_mt5
        bars = np.array([(1, 100, 101, 99, 100, 500, 4, 0)] * 3,
                        dtype=[('time','i8'),('open','f8'),('high','f8'),('low','f8'),
                               ('close','f8'),('tick_volume','i8'),('spread','i4'),('real_volume','i8')])
        terminal = SimpleNamespace(TIMEFRAME_M15=15, copy_rates_from_pos=lambda *args: bars,
                                   symbol_info=lambda symbol: SimpleNamespace(point=.01))
        self.assertEqual(typical_conditions_from_bars(bars), (2, 4))
        candles = candles_from_mt5(SimpleNamespace(symbol='XAUUSDm', mt5=terminal))
        self.assertEqual(len(candles), 3)
        self.assertAlmostEqual(candles[0].spread, .04)

    def test_gold_calendar_blocks(self):
        adapter = SimpleNamespace(symbol='XAUUSDm', status=lambda: self.account)
        with patch.object(server, 'real_session', {'identity':server.real_identity(self.account)}), \
                patch.object(server, 'NEWS_BLACKOUT_ENABLED', True), patch('live_brain.calendar') as calendar:
            import time
            news = calendar.return_value
            news.available = True
            news.source = 'stale-cache'
            news.fetched_at = time.time() - 86400
            news.in_blackout.return_value = False
            with self.assertRaisesRegex(RuntimeError, 'current news calendar'):
                server.hub_gate(adapter, (42,'Server'), 526041, 'check')
            news.source = 'cache:test'
            news.fetched_at = time.time()
            news.in_blackout.return_value = True
            with self.assertRaisesRegex(RuntimeError, 'news calendar'):
                server.hub_gate(adapter, (42,'Server'), 526041, 'check')
            calendar.return_value.refresh_live.side_effect = RuntimeError('Calendar failed')
            with self.assertRaisesRegex(RuntimeError, 'Calendar failed'):
                server.hub_gate(adapter, (42,'Server'), 526041, 'limit', 1)

    def test_main_settings_handler(self):
        import time
        replies = []
        h = SimpleNamespace(path='/api/settings', require_session=lambda: True, headers={},
                            reply=lambda code, data: replies.append((code, data)))
        def post(body, expected):
            h.json_body = lambda: body
            server.Handler.do_POST(h)
            self.assertEqual(replies[-1][0], expected, replies[-1])
        snapshot = dict(connection='connected', account=self.account, bars=500, main_checked_at=time.monotonic())
        with patch.multiple(server, state=self.settings | {'live':False}, snapshot=snapshot,
                            real_session={}, training_status={'status':'idle'}, member_lease={},
                            instant_demo_arm={}, demo_arm={}), patch.object(server,'write_state'), \
                patch.object(server,'log'), patch.object(server.mobile_controls,'desktop',return_value=True):
            post({'live':True,'armed':True}, 400)
            post({'live':True,'expected_main':['Server',42,'real',False]}, 200)
            self.assertFalse(server.real_authority(self.account))
            post({'armed':True}, 400)
            post(self.body, 200)
            self.assertTrue(server.real_authority(self.account, True))
            post({'armed':False}, 200)
            self.assertFalse(server.real_authority(self.account, True))
            self.assertTrue(server.real_authority(self.account))
