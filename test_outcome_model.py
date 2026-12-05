"""Regression checks for trade labels and chronological outcome learning."""
import unittest
from random import Random
from analyzer import Candle, replay, signal, SETUPS, LOOKBACK, analyze
from outcome_model import trade_outcome, learn_setups, forecast_evidence


class OutcomeTests(unittest.TestCase):
    def test_forecast_band_uses_resolved_comparable_predictions(self):
        rows=[(.49,.3,0,-1),(.50,.3,1,2),(.59,.3,0,-1),(.60,.3,1,2)]
        evidence=forecast_evidence(rows,.55)
        self.assertEqual((evidence['count'],evidence['hits']), (2,1))
        self.assertAlmostEqual(evidence['mean_probability'],.545)
        self.assertIsNone(forecast_evidence(rows,None))
        self.assertIsNone(forecast_evidence(rows,.8)['mean_probability'])
        self.assertEqual(forecast_evidence([(1.,.3,1,2)],1.)['count'],1)

    def setUp(self):
        self.candles = [Candle(i*900,100,100.5,99.5,100,0) for i in range(80)]
        self.setup = dict(direction=1, zone=[99.8,100.2], stop=99, target=102)

    def test_both_levels_hit_stop_takes_priority(self):
        self.candles[21] = Candle(21*900,100,103,98,101,0)
        result = trade_outcome(self.candles,20,self.setup,80)
        self.assertEqual(result['reason'],'stop')
        self.assertAlmostEqual(result['net_r'],-1.02)

    def test_early_target_in_incomplete_holding_window(self):
        self.candles[21] = Candle(21*900,100,103,99.5,102,0)
        result = trade_outcome(self.candles,20,self.setup,22)
        self.assertEqual(result['target_first'],1)
        self.assertAlmostEqual(result['net_r'],1.98)
        self.assertIsNone(trade_outcome(self.candles,20,self.setup,21))

    def test_timeout_is_not_target(self):
        result = trade_outcome(self.candles,20,self.setup,80)
        self.assertEqual(result['exit_index'],44)
        self.assertEqual(result['target_first'],0)
        self.assertAlmostEqual(result['net_r'],-.02)

    def test_short_trade_uses_ask_for_stop(self):
        self.candles[21] = Candle(21*900,100,100.9,99.5,100,.2)
        setup=dict(direction=-1,zone=[99.8,100.2],stop=101,target=98)
        result=trade_outcome(self.candles,20,setup,80)
        self.assertEqual(result['reason'],'stop')

    def test_gap_entry_outside_zone_is_skipped(self):
        self.candles[21] = Candle(21*900,103,104,102.5,103,0)
        self.assertIsNone(trade_outcome(self.candles,20,self.setup,80))

    def test_replay_costs_and_nonoverlapping_positions(self):
        setups=[self.setup for _ in range(60)]
        free=replay(self.candles,setups,20,80,0)
        costly=replay(self.candles,setups,20,80,.05)
        self.assertEqual(free['trades'],2)
        self.assertEqual(costly['trades'],free['trades'])
        self.assertAlmostEqual(costly['net_r'],free['net_r']-.05*free['trades'])

    def test_future_candles_do_not_change_old_forecasts(self):
        rng=Random(42)
        bars=[]
        price=100.
        for i in range(2400):
            close=price+rng.uniform(-1,1)
            bars.append(Candle(i*900,price,max(price,close)+rng.random(),
                               min(price,close)-rng.random(),close,.01))
            price=close
        setups=[signal(bars[i-20:i],bars[i],SETUPS[1]) for i in range(20,len(bars))]
        forecasts,model=learn_setups(bars,setups,20)
        earlier,_=learn_setups(bars[:1600],setups[:1580],20)
        self.assertEqual(earlier,forecasts[:1580])
        self.assertGreater(model['resolved'],100)
        self.assertEqual(sum(p['scored'] for p in model['periods']),model['scored'])
        self.assertTrue(all(0<p['probability']<1 for p in forecasts if 'probability' in p))

    def test_full_analyzer_waits_with_neutral_context(self):
        def bars(period,count):
            return [Candle(i*period,100,101,99,100,.01) for i in range(count)]
        report=analyze(bars(900,640),bars(3600,160),bars(14400,40))
        for strategy in report['strategies']:
            self.assertEqual(strategy['outcome_model']['resolved'],0)
            self.assertEqual(strategy['holdout']['trades'],0)
            self.assertEqual(len(strategy['periods']),4)


if __name__=='__main__':
    unittest.main()
