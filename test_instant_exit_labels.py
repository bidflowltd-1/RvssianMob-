"""Synthetic quotes and in-memory databases only. No broker or terminal needed."""
import json
import sqlite3
import unittest
from unittest.mock import patch

from instant_scalp import Engine, SYMBOL, fit, fit_superficial, historical_weights

DAY = 86400
TODAY = 21000
START = TODAY * DAY + 600.75
KEY = 'Demo:42'


class StandardExitLabels(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.engine = Engine(self.db)
        # A fixed 1R distance makes each executable price move directly checkable.
        points = dict(vector=[0., 0., 0., 0., 0., .02], distance=1., changes=0,
                      efficiency=0., pressure=0., spread_shock=1.)
        fixed = patch('instant_scalp.features', return_value=points)
        fixed.start()
        self.addCleanup(fixed.stop)

    def tick(self, elapsed=0, bid=99.98, login=42):
        stamp = START + elapsed
        quote = dict(time_msc=round(stamp * 1000), bid=bid, ask=bid + .02)
        report = dict(sampled_at=stamp, account=login, server='Demo',
                      reader_running=True, quotes={SYMBOL: quote})
        self.engine.advance(report, stamp, False, 1)

    def exits(self):
        return dict(self.db.execute(
            'SELECT direction,result FROM standard_exits_v2 WHERE account=? AND symbol=? AND moment=?',
            (KEY, SYMBOL, START)))

    def test_early_stop_and_capped_target_survive_price_reversal(self):
        self.tick()
        self.tick(1, 98.99)
        self.assertAlmostEqual(self.exits()[1], -1.05)
        self.assertAlmostEqual(self.exits()[-1], .35)
        for elapsed in range(10, 91, 10):
            self.tick(elapsed, 100.80)
        self.assertAlmostEqual(self.exits()[1], -1.05)
        mark, = self.db.execute('SELECT result FROM observations WHERE direction=1').fetchone()
        self.assertAlmostEqual(mark, .76)
        self.assertEqual(self.db.execute('SELECT count(*) FROM batches').fetchone()[0], 0)

    def test_short_stop_uses_ask_and_unfavorable_gap_is_not_clipped(self):
        self.tick()
        self.tick(1, 101.20)
        self.assertAlmostEqual(self.exits()[-1], 99.98 - 101.22 - .04)
        self.assertAlmostEqual(self.exits()[1], .35)

    def test_trailing_exit_is_not_replaced_by_a_later_stop_or_target(self):
        self.tick()
        self.tick(1, 100.30)
        self.tick(2, 100.13)
        self.assertEqual(self.exits(), {})  # The short path is still open.
        self.tick(3, 99.50)
        self.assertAlmostEqual(self.exits()[1], .09)
        self.assertAlmostEqual(self.exits()[-1], .35)

    def test_timeout_uses_precise_start_and_current_executable_quotes(self):
        for elapsed in range(0, 90, 10):
            self.tick(elapsed)
        self.tick(89.5, 100.15)
        self.assertEqual(self.exits(), {})
        self.tick(90, 100.07)
        self.assertAlmostEqual(self.exits()[1], .03)
        self.assertAlmostEqual(self.exits()[-1], -.15)

    def test_partial_pairs_do_not_cross_a_gap_account_switch_or_restart(self):
        self.tick()
        self.tick(1, 100.50)
        self.tick(12, 99.40)
        self.tick(13, 99.90)
        self.tick(14, 98., login=43)
        self.engine = Engine(self.db)
        self.tick(15, 102., login=43)
        self.assertEqual(self.db.execute('SELECT count(*) FROM standard_exits_v2').fetchone()[0], 0)

    def test_upgrade_keeps_legacy_data_but_never_promotes_it(self):
        self.db.execute('INSERT INTO models VALUES(?,?,?,?)', (KEY, TODAY, '[-9]', 'legacy'))
        self.db.execute('INSERT INTO model_history VALUES(?,?,?,?)', (KEY, TODAY, '[-9]', 'legacy'))
        self.db.executemany('INSERT INTO observations VALUES(?,?,?,?,?)', [
            (KEY, START-2*DAY+i*120, 1, json.dumps([1., i%2]), .35 if i%2 else -1.)
            for i in range(300)])
        self.tick()
        self.assertIsNone(self.engine.model)
        self.assertIn('0/240', self.engine.evidence)
        self.assertEqual(self.engine.snapshot(False, 1)['observations'], 0)
        self.assertEqual(self.db.execute('SELECT count(*) FROM observations').fetchone()[0], 300)
        for name in ('models', 'model_history'):
            self.assertEqual(self.db.execute('SELECT weights FROM '+name).fetchone(), ('[-9]',))

    def test_fit_only_sees_eligible_paths_and_restarts_reuse_the_daily_review(self):
        self.db.executemany('INSERT INTO standard_exits_v2 VALUES(?,?,?,?,?,?)', [
            (KEY, SYMBOL, START-2*DAY+i*120, 1, '[1,1]' if i%2 else '[1,-1]', .35 if i%2 else -1.)
            for i in range(300)])
        # If any of these contaminate the scoped, embargoed query, JSON decoding fails.
        self.db.executemany('INSERT INTO standard_exits_v2 VALUES(?,?,?,?,?,?)', [
            (key, market, stamp, 1, 'invalid', 1.) for key, market, stamp in (
                (KEY, 'BTCUSDm', START-DAY), ('Demo:43', SYMBOL, START-DAY),
                (KEY, SYMBOL, TODAY*DAY-99), (KEY, SYMBOL, START-32*DAY))])
        self.tick()
        model = self.engine.model
        self.assertIsNotNone(model, self.engine.evidence)
        self.assertIn('75 held-out', self.engine.evidence)
        self.engine = Engine(self.db)
        with patch('instant_scalp.fit', side_effect=AssertionError('Unexpected same-day refit')):
            self.tick(10)
        self.assertEqual(self.engine.model, model)

    def test_historical_vetoes_respect_scope_and_never_revive_an_overridden_model(self):
        self.db.executemany('INSERT INTO model_history VALUES(?,?,?,?)',
                            [(KEY, day, '[-3]', '') for day in (1, 2)])
        self.db.executemany('INSERT INTO standard_models_v2 VALUES(?,?,?,?,?)', [
            (KEY, SYMBOL, 2, 'null', ''), (KEY, SYMBOL, 3, '[4]', ''),
            (KEY, SYMBOL, 4, '[9]', ''), (KEY, 'BTCUSDm', 3, '[-2]', ''),
            ('Demo:43', SYMBOL, 3, '[-1]', '')])
        self.assertEqual(historical_weights(self.db, KEY, SYMBOL, 1, 4), {1:[-3], 2:None, 3:[4]})

    def test_one_winner_cannot_carry_the_entry_model(self):
        rows = [(n*3600, [1., 1. if n%2 == 0 else -1.], .35 if n%2 == 0 else -1.)
                for n in range(180)]
        # Selected net +0.19R, but -0.16R without the single +0.35R.
        for n in range(180, 240):
            y = .35 if n == 180 else .01 if n%2 == 0 and n <= 228 else -.08
            rows.append((n*3600, [1., 1. if n%2 == 0 else -1.], y))
        weights, evidence = fit(rows)
        self.assertIsNone(weights)
        self.assertIn('excluding the best exit -0.160R', evidence)
        models, _ = fit_superficial([(t, x, y, y, y) for t, x, y in rows])
        self.assertIsNone(models['entry'])
