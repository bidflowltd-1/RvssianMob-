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
