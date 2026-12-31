"""Overview risk, honest training waits, and Learning score payloads."""
import json
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import server
from walk_forward import summarize_pattern_samples


class LiveClarityTests(unittest.TestCase):
    def test_waiting_for_mt5_does_not_block_or_count_as_started(self):
        with patch.object(server, 'training_status',
                          {'status': 'queued', 'message': 'Expanded training will start when MT5 connects.'}):
            self.assertTrue(server.training_waiting_for_mt5())
            self.assertFalse(server.training_blocks_entries())

    def test_started_training_blocks_new_entries(self):
        with patch.object(server, 'training_status',
                          {'status': 'running', 'message': 'Training XAUUSDm on available H1 history.'}):
            self.assertTrue(server.training_blocks_entries())
        with patch.object(server, 'training_status',
                          {'status': 'queued', 'message': 'Training queued. Main disarmed.'}):
            self.assertTrue(server.training_blocks_entries())

    def test_overview_risk_uses_daily_budget_and_reserved_stops(self):
        now = time.time()
        snapshot = dict(connection='connected', last_error=None,
                        account=dict(connected=True, currency='USD', balance=10000, equity=10000),
                        overview_reserved=20.0, overview_risk_at=now)
        trades = dict(daily_realized=dict(captured_at=now, balance=10000, net=-10.0))
        with patch.multiple(server, snapshot=snapshot, account_trades=trades,
                            state=dict(server.DEFAULT, daily_limit=1.0)):
            report = server.overview_risk_report()
        self.assertFalse(report['delayed'])
        self.assertIsNone(report['error'])
        self.assertAlmostEqual(report['remaining'], 70.1)
        self.assertAlmostEqual(report['reserved'], 20.0)

    def test_overview_risk_marks_disconnected_history_delayed(self):
        with patch.multiple(server, snapshot=dict(connection='error', last_error='No module named MetaTrader5', account=None),
                            account_trades={'error': 'MT5 is disconnected.'}):
            report = server.overview_risk_report()
        self.assertTrue(report['delayed'])
        self.assertIn('MetaTrader5', report['error'])
        self.assertIsNone(report['remaining'])

    def test_scalp_keeps_arm_and_manages_through_training(self):
        account = (42, 'Demo')
        broker = Mock()
        broker.mt5.ACCOUNT_TRADE_MODE_DEMO = 0
        broker.mt5.account_info.return_value = Mock(trade_mode=0, login=42, server='Demo', trade_allowed=True)
        broker.mt5.terminal_info.return_value = Mock(trade_allowed=True)
        broker.mt5.positions_get.return_value = [Mock(magic=server.demo.MAGIC)]
        adapter = Mock()
        adapter.close_expired_patterns.return_value = [{'closed': 1}]
        broker.for_symbol.return_value = adapter
        arm = dict(account=account, variant='fib-balanced', at=1)
        with patch.multiple(server, broker=broker, demo_arm=arm, snapshot={},
                            training_status={'status': 'running', 'message': 'Training XAUUSDm on available H1 history.'},
                            scalp_access=Mock(return_value={'enabled': True})), \
                patch.object(server, 'log'), patch.object(server.demo, 'route') as route:
            server.process_demo(account)
            self.assertEqual(server.demo_arm, arm)
            adapter.close_expired_patterns.assert_called()
            route.assert_not_called()
            self.assertIn('New entries wait', server.snapshot['demo_status'])

    def test_instant_keeps_arm_and_manages_through_training(self):
        account = (42, 'Demo')
        state = dict(server.DEFAULT, instant_demo_ledger={'Demo:42': dict(groups=[
            dict(symbol='BTCUSDm', outstanding=True, receipts=[], status='open')], exits={}, last_flat=0)})
        arm = dict(account=account, permissions={'XAUUSDm': dict(remaining=1, at=1), 'BTCUSDm': dict(remaining=1, at=1)})
        with patch.multiple(server, state=state, instant_demo_arm=arm, instant_demo_status={},
                            legacy_recovery={}, broker=Mock(), demo_arm={}, member_lease={},
                            training_status={'status': 'running', 'message': 'Loading Exness history.'},
                            restart_required=False), \
                patch.object(server, 'premium', return_value=True), \
                patch.object(server.instant_demo, 'manage', return_value=1) as manage, \
                patch.object(server.instant_demo, 'run') as run, \
                patch.object(server, 'choose_candidate', return_value=None) as choose:
            server.process_instant(account)
            self.assertTrue(server.instant_demo_arm)
            manage.assert_called()
            run.assert_not_called()
            choose.assert_not_called()
            self.assertIn('New entries wait', server.instant_demo_status['message'])

    def test_learning_scores_split_main_and_scalp(self):
        scores = server.learning_scores()
        self.assertIn('walk_forward', scores)
        self.assertIn('scalp', scores)
        if scores['scalp']:
            self.assertIn('fibonacci', scores['scalp'])
            self.assertIn('compression', scores['scalp'])

    def test_pattern_sample_summary_keeps_thin_and_complete_apart(self):
        trades = [
            dict(pattern_sample='thin', net_r=0.4, net_cash=8, costs=1, gross_cash=9, exit_time=1_704_067_200),
            dict(pattern_sample='complete', net_r=-0.2, net_cash=-4, costs=1, gross_cash=-3, exit_time=1_704_153_600),
        ]
        samples = summarize_pattern_samples(trades, 10000)
        self.assertEqual(samples['thin']['trades'], 1)
        self.assertEqual(samples['complete']['trades'], 1)
        self.assertAlmostEqual(samples['thin']['net_r'], 0.4)
        self.assertAlmostEqual(samples['complete']['costs'], 1)


class ResearchCopyTests(unittest.TestCase):
    def test_learning_copy_and_overview_wait_are_visible(self):
        html = Path('dashboard.html').read_text(encoding='utf8')
        self.assertIn('id="lastDecision"', html)
        self.assertNotIn('<details><summary>Latest decision</summary>', html)
        self.assertIn('id="overviewRisk"', html)
        self.assertIn('id="brainStatus"', html)
        self.assertIn('thin similar-pattern sample does not veto', html)
        self.assertIn('id="entryScores"', html)


if __name__ == '__main__':
    unittest.main()
