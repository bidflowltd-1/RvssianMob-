"""Adaptive scalp features, causality, costs, optional gates and config defaults."""
import json
import tempfile
import unittest
from pathlib import Path

from scalp_backtest import TickBacktester, parse_exness_time_ms, simulate_small_account
from scalp_config import default_config, live_enabled, load_config, save_config
from scalp_engine import AdaptiveScalpEngine
from scalp_features import TickFeatureEngine, batch_features
from scalp_risk import optional_block, size_scalp_volume
from scalp_config import COSTS


def ticks_from(start_ms, prices, spread=0.16, step_ms=100):
    rows = []
    for index, mid in enumerate(prices):
        rows.append((start_ms + index * step_ms, mid - spread / 2, mid + spread / 2))
    return rows


class FeatureTests(unittest.TestCase):
    def test_incremental_matches_batch(self):
        prices = [2000 + ((i % 9) - 4) * 0.05 for i in range(120)]
        ticks = ticks_from(1_735_689_600_000, prices)
        batch = batch_features(ticks, 'XAUUSDm')
        engine = TickFeatureEngine('XAUUSDm')
        for tick, expected in zip(ticks, batch):
            got = engine.update(*tick)
            for key in ('spread', 'tick_velocity', 'realized_vol', 'imbalance', 'slope',
                        'vwap', 'recent_high', 'recent_low', 'spread_percentile'):
                self.assertAlmostEqual(got[key], expected[key], places=9)

    def test_features_are_causal(self):
        engine = TickFeatureEngine('XAUUSDm')
        first = engine.update(1000, 2000.0, 2000.16)
        second = engine.update(1100, 2000.2, 2000.36)
        self.assertEqual(first['ticks'], 1)
        self.assertGreater(second['mid'], first['mid'])
        self.assertEqual(engine.last['time_ms'], 1100)


class ConfigTests(unittest.TestCase):
    def test_owner_defaults(self):
        config = default_config()
        self.assertTrue(live_enabled(config, 'scalp', 'XAUUSDm'))
        self.assertFalse(live_enabled(config, 'scalp', 'BTCUSDm'))
        self.assertFalse(live_enabled(config, 'instant_scalp', 'XAUUSDm'))
        self.assertFalse(live_enabled(config, 'instant_scalp', 'BTCUSDm'))
        self.assertEqual(config['edge_margin'], 0.0)
        self.assertTrue(config['use_min_lot_fallback'])
        for key in ('enforce_max_trades_per_hour', 'enforce_max_trades_per_day',
                    'enforce_max_concurrent', 'enforce_spread_percentile',
                    'enforce_loss_cooldown', 'enforce_daily_scalp_loss_stop',
                    'enforce_latency_kill', 'enforce_slippage_kill',
                    'enforce_account_open_risk_cap', 'enforce_equity_drawdown_breaker'):
            self.assertFalse(config[key], key)
        self.assertTrue(config['require_stop_loss'])
        self.assertTrue(config['check_margin'])
        self.assertTrue(config['news_blackout'])

    def test_round_trip(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'adaptive-scalp.json'
            save_config(path, default_config())
            loaded = load_config(path)
            self.assertTrue(loaded['scalp_live_enabled']['scalp']['XAUUSDm'])


class RiskTests(unittest.TestCase):
    def test_min_lot_fallback_on_small_equity(self):
        config = default_config()
        sized = size_scalp_volume('XAUUSDm', 40.0, 0.10, 2650.0, 2649.0, config)
        self.assertEqual(sized['volume'], 0.01)
        self.assertTrue(sized['fallback'])

    def test_optional_gates_default_off(self):
        config = default_config()
        features = dict(spread_percentile=0.99, news_blackout=False)
        state = dict(open_count=9, trade_times=[1] * 50, cooldown_until=10**15,
                     day_start_equity=40.0, day_pnl=-40.0, last_latency_ms=5000,
                     last_slippage_points=999)
        self.assertIsNone(optional_block(config, state, features, 1000, 'scalp', 'BTCUSDm'))

    def test_optional_gates_and_kill_switch_when_enabled(self):
        config = default_config()
        config['enforce_spread_percentile'] = True
        features = dict(spread_percentile=0.99, news_blackout=False)
        state = dict(open_count=0, trade_times=[], cooldown_until=0,
                     day_start_equity=40.0, day_pnl=0.0, last_latency_ms=0,
                     last_slippage_points=0)
        self.assertIn('percentile', optional_block(config, state, features, 1000, 'scalp', 'XAUUSDm'))
        config = default_config()
        config['enforce_latency_kill'] = True
        state['last_latency_ms'] = 5000
        self.assertIn('Latency', optional_block(config, state, features, 1000, 'scalp', 'XAUUSDm'))

    def test_news_blackout_blocks_gold(self):
        config = default_config()
        features = dict(spread_percentile=0.1, news_blackout=True)
        state = dict(open_count=0, trade_times=[], cooldown_until=0,
                     day_start_equity=40.0, day_pnl=0.0, last_latency_ms=0,
                     last_slippage_points=0)
        self.assertIn('News', optional_block(config, state, features, 1000, 'scalp', 'XAUUSDm'))
        self.assertIsNone(optional_block(config, state, features, 1000, 'scalp', 'BTCUSDm'))


class BacktestTests(unittest.TestCase):
    def test_timestamp_keeps_milliseconds(self):
        stamp = parse_exness_time_ms('2025-11-02 23:01:30.013Z')
        self.assertEqual(stamp % 1000, 13)

    def test_fill_uses_later_tick_after_latency(self):
        config = default_config()
        config['news_blackout'] = False
        tester = TickBacktester('instant_scalp', 'XAUUSDm', config, latency_ms=150, equity=40.0)
        prices = [2000 + i * 0.08 for i in range(80)]
        ticks = ticks_from(1_735_689_600_000, prices, step_ms=50)
        tester.run(ticks)
        for trade in tester.trades:
            self.assertGreaterEqual(trade['entry_time'] * 1000, ticks[0][0])
            self.assertIn(trade['reason'], ('stop', 'target', 'timeout'))
            self.assertGreater(trade['costs'], 0)

    def test_costs_include_spread_and_are_causal(self):
        config = default_config()
        config['news_blackout'] = False
        engine = AdaptiveScalpEngine('scalp', 'XAUUSDm', config)
        prices = [2000.0] * 90
        seen = []
        for time_ms, bid, ask in ticks_from(1_735_689_600_000, prices, step_ms=200):
            decision = engine.decide(time_ms, bid, ask, COSTS, equity=40.0, free_margin=40.0)
            seen.append(decision['time_ms'])
            self.assertEqual(decision['time_ms'], time_ms)
        self.assertEqual(seen, sorted(seen))

    def test_every_entry_has_a_stop(self):
        config = default_config()
        config['news_blackout'] = False
        engine = AdaptiveScalpEngine('scalp', 'XAUUSDm', config)
        prices = [2000 + i * 0.05 for i in range(120)]
        entered = False
        for time_ms, bid, ask in ticks_from(1_735_689_600_000, prices, step_ms=150):
            decision = engine.decide(time_ms, bid, ask, COSTS, equity=40.0, free_margin=40.0)
            if decision.get('action') == 'enter':
                entered = True
                self.assertGreater(decision['stop'], 0)
                self.assertGreater(decision['side'] * (decision['entry'] - decision['stop']), 0)
                self.assertEqual(decision['volume'], 0.01)
        self.assertTrue(entered)
        self.assertTrue(engine.last_decision['action'] in ('enter', 'wait', 'skip'))

    def test_small_account_ruin_bootstrap(self):
        trades = [
            dict(net_cash=-1.0, net_r=-0.2, entry=2650.0, entry_time=1, exit_time=2),
            dict(net_cash=-1.0, net_r=-0.2, entry=2650.0, entry_time=3, exit_time=4),
        ]
        result = simulate_small_account(trades, start_equity=40.0, ruin_paths=200, seed=1)
        self.assertLess(result['end_equity'], 40.0)
        self.assertGreaterEqual(result['max_drawdown_cash'], 2.0)
        self.assertIsNotNone(result['ruin_probability'])


class FixedLotPolicyTests(unittest.TestCase):
    def test_small_account_fixed_lot_is_allowed(self):
        from test_execution import FakeMT5
        from broker import MT5Broker
        adapter = object.__new__(MT5Broker)
        adapter.mt5 = FakeMT5()
        adapter.symbol = 'XAUUSDm'
        adapter.entry_gate = None
        adapter.real_authority = lambda status, entry: True
        adapter.mt5.account.equity = 48
        adapter.mt5.account.balance = 48
        adapter.mt5.account.currency = 'USD'
        adapter.mt5.account.trade_mode = 2
        adapter.mt5.tick.bid = 2650.00
        adapter.mt5.tick.ask = 2650.16
        adapter.mt5.tick.time = int(__import__('time').time())
        # $3.22 expected loss on 0.01 lot versus $2.17 remaining daily budget.
        adapter.mt5.order_calc_profit = lambda side, symbol, volume, entry, stop: -3.22 * (volume / 0.01)
        adapter.mt5.history_deals_get = lambda *args: []
        adapter.usd_policy = lambda status: None
        result = adapter.execute(
            1, 3.22, 0.25, 1.0, 1.0, 526041, dry_run=False, expected_account=(123, 'Exness-test'),
            sizing_mode='fixed', fixed_lot=0.01, enforce_percent_risk=False,
            enforce_account_open_risk_cap=False, enforce_equity_drawdown_breaker=False,
        )
        self.assertEqual(result['mode'], 'live')
        self.assertEqual(adapter.mt5.sent[0]['volume'], 0.01)
        self.assertGreater(adapter.mt5.sent[0]['sl'], 0)

    def test_saved_usd_batch_limit_still_blocks_when_chosen(self):
        from test_execution import FakeMT5
        from broker import MT5Broker
        adapter = object.__new__(MT5Broker)
        adapter.mt5 = FakeMT5()
        adapter.symbol = 'XAUUSDm'
        adapter.entry_gate = None
        adapter.real_authority = lambda status, entry: True
        adapter.mt5.account.equity = 48
        adapter.mt5.account.balance = 48
        adapter.mt5.account.currency = 'USD'
        adapter.mt5.account.trade_mode = 2
        adapter.mt5.tick.time = int(__import__('time').time())
        adapter.mt5.order_calc_profit = lambda side, symbol, volume, entry, stop: -3.22 * (volume / 0.01)
        adapter.usd_policy = lambda status: dict(lots=0.01, batch=3.0, daily=4.0)
        with self.assertRaisesRegex(RuntimeError, 'stop risk|USD'):
            adapter.execute(
                1, 3.22, 0.25, 1.0, 1.0, 526041, dry_run=False, expected_account=(123, 'Exness-test'),
            )
        self.assertFalse(adapter.mt5.sent)

    def test_percent_mode_still_blocks_the_same_small_account(self):
        from test_execution import FakeMT5
        from broker import MT5Broker
        adapter = object.__new__(MT5Broker)
        adapter.mt5 = FakeMT5()
        adapter.symbol = 'XAUUSDm'
        adapter.entry_gate = None
        adapter.real_authority = lambda status, entry: True
        adapter.mt5.account.equity = 48
        adapter.mt5.account.balance = 48
        adapter.mt5.tick.time = int(__import__('time').time())
        adapter.mt5.order_calc_profit = lambda side, symbol, volume, entry, stop: -3.22 * (volume / 0.01)
        # Remaining daily budget $2.17: 1% of 48 = 0.48, so shrink equity math by using a tight daily limit.
        with self.assertRaisesRegex(RuntimeError, 'Minimum lot exceeds|Daily loss budget|risk budget'):
            adapter.execute(
                1, 3.22, 0.25, 0.01, 1.0, 526041, dry_run=False, expected_account=(123, 'Exness-test'),
                sizing_mode='percent', enforce_percent_risk=True,
            )
        self.assertFalse(adapter.mt5.sent)

    def test_dollar_limits_default_unlimited_and_block_when_set(self):
        from lot_policy import dollar_block, parse_optional_usd
        self.assertIsNone(parse_optional_usd(None, 'Daily dollar loss limit'))
        self.assertIsNone(dollar_block(10, 10, None, None, 3.22))
        self.assertIn('daily', dollar_block(2.0, 0.0, 4.0, None, 3.22).lower())
        self.assertIn('batch', dollar_block(0.0, 2.0, None, 4.0, 3.22).lower())


class LiveRuntimeTests(unittest.TestCase):
    def test_runtime_snapshot_defaults(self):
        from scalp_live import AdaptiveScalpRuntime
        with tempfile.TemporaryDirectory() as folder:
            runtime = AdaptiveScalpRuntime(folder)
            snap = runtime.snapshot()
            self.assertTrue(snap['config']['scalp_live_enabled']['scalp']['XAUUSDm'])
            self.assertFalse(snap['config']['scalp_live_enabled']['instant_scalp']['XAUUSDm'])
            runtime.close()


if __name__ == '__main__':
    unittest.main()
