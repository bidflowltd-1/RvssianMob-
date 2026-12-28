import copy
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as Row
import unittest
from unittest.mock import patch
from market_clock import assess_candles
from execution import choose_pattern


class CandleClockTests(unittest.TestCase):
    def test_current_quote_and_complete_candle_are_ready(self):
        self.assertTrue(assess_candles(2700,3600,2700,3650,3651)['ready'])

    def test_moving_quote_does_not_make_old_candle_history_current(self):
        result=assess_candles(1800,2700,1800,3650,3651)
        self.assertFalse(result['ready'])
        self.assertEqual(result['code'],'history_lag')

    def test_new_history_can_be_ahead_of_analysis(self):
        result=assess_candles(1800,3600,2700,3650,3651)
        self.assertEqual(result['code'],'analysis_lag')

    def test_clock_mismatch_has_a_distinct_message(self):
        result=assess_candles(2700,3600,2700,3650,7251)
        self.assertEqual(result['code'],'clock_or_quote')
        self.assertIn('Windows clock',result['reason'])

    def test_gap_before_current_bar_is_not_a_recent_closed_candle(self):
        self.assertEqual(assess_candles(1800,3600,1800,3650,3651)['code'],'candle_gap')

    def test_future_quote_and_invalid_timestamps_are_blocked(self):
        self.assertFalse(assess_candles(2700,3600,2700,3700,3651)['ready'])
        result=assess_candles(float('nan'),3600,2700,3650,3651)
        self.assertEqual(result['code'],'invalid_time')
        self.assertNotIn('candle_age',result)

    def test_failed_gold_formatting_keeps_btc_signal_response(self):
        import server
        from unittest.mock import Mock
        handler=Mock(path='/api/analyzer')
        handler.authorized.return_value=True
        pair=dict(account=42,server='Demo')
        reports={'XAUUSDm':dict(pair,strategies=[{}]),'BTCUSDm':dict(pair,strategies=[],last=123)}
        with patch.object(server,'market_reports',reports),patch.object(server,'strategy_book',None),patch.object(server.mobile_controls,'private_owner',return_value=False):
            server.Handler.do_GET(handler)
        status,body=handler.reply.call_args.args
        self.assertEqual(status,200)
        self.assertIn('error',body['XAUUSDm'])
        self.assertEqual(body['BTCUSDm']['last'],123)

    def test_btc_failure_keeps_account_and_stage_without_tradable_data(self):
        import server
        from unittest.mock import Mock
        mt=Mock()
        mt.account_info.return_value=Row(login=42,server='Demo')
        with patch.object(server,'market_reports',{}),patch.object(server,'SUPPORTED_SYMBOLS',('BTCUSDm',)),patch.object(server,'read_candle_clock',return_value={'closed_open':1234}),patch.object(server,'main_history_rates',side_effect=RuntimeError('No candles')):
            server.refresh_market_reports(mt)
            r=server.market_reports['BTCUSDm']
            self.assertEqual((r['account'],r['server']),(42,'Demo'))
            self.assertEqual(r['failed_stage'],'M15 history')
            self.assertIn('No candles',r['error'])
            self.assertNotIn('timing',r)
            self.assertNotIn('last',r)

    def test_cache_rechecks_freshness_without_retraining_or_freezing_wait(self):
        import server
        class MT5:
            TIMEFRAME_M15=15
            TIMEFRAME_H1=60
            TIMEFRAME_H4=240
            tick=3500
            def account_info(self):return Row(login=123,server='Exness-test',trade_mode=0)
            def terminal_info(self):return Row(maxbars=100000)
            def symbol_info(self,symbol):return Row(point=.01)
            def symbol_select(self,*args):return True
            def copy_rates_from_pos(self,*args):return [{'time':2700},{'time':3600}]
            def symbol_info_tick(self,symbol):
                return Row(time=self.tick,time_msc=self.tick*1000,bid=100,ask=100.01)
        mt5=MT5()
        raw=dict(last=2700,candles=1,context={'H1':1,'H4':1},strategies=[{
            'name':'Range breakout','signal':dict(time=2700,atr=1,side='BUY',direction=1,
                zone=[99,101],stop=98,target=104,why='Qualified setup.',
                assessment={'qualified':True,'probability':.75,'pattern':{'qualified':True}})
        }])
        rows=[dict(time=2700,open=100,high=101,low=99,close=100,spread=1)]
        with TemporaryDirectory() as folder,patch.object(server,'DATA',Path(folder)),\
             patch.object(server,'market_reports',{}),patch.object(server,'closed_rates',return_value=rows),\
             patch.object(server,'main_history_rates',return_value=(rows,dict(stop='terminal_cap'))),\
             patch.object(server,'analyze',side_effect=lambda *args,symbol:copy.deepcopy(raw)) as model,\
             patch('market_clock.time.time',return_value=3651):
            server.refresh_market_reports(mt5)
            first=server.market_reports['BTCUSDm']
            self.assertFalse(first['timing']['ready'])
            sandbox=server.market_reports['XAUUSDm']['compression_trial']
            self.assertIn('Demo connected.',sandbox['status'])
            self.assertNotIn('summary',sandbox)
            self.assertIsNone(choose_pattern(first,(123,'Exness-test'))[0])
            mt5.tick=3650
            server.refresh_market_reports(mt5)
            second=server.market_reports['BTCUSDm']
            self.assertTrue(second['timing']['ready'])
            sandbox=server.market_reports['XAUUSDm']['compression_trial']
            self.assertTrue(sandbox['active'])
            self.assertEqual(sandbox['summary']['trades'],0)
            self.assertIsNotNone(choose_pattern(second,(123,'Exness-test'))[0])
            self.assertEqual(model.call_count,2)  # Once per symbol, then cached.
            self.assertEqual(second['strategies'][0]['signal']['why'],'Qualified setup.')

    def test_model_result_does_not_freeze_a_wall_clock_wait_label(self):
        import analyzer
        def bars(period,count):
            return [analyzer.Candle(i*period,100,101,99,100,0) for i in range(count)]
        def setup(history,bar,name):
            return dict(time=bar.time,atr=1,side='BUY',direction=1,zone=[99.5,100.5],
                        stop=99,target=102,why='Qualified setup.')
        def model(candles,setups,lookback,**kwargs):
            return ([{'qualified':True,'reason':'Model passed.','probability':.75,'pattern':{'qualified':True}} for _ in setups],
                    {'resolved':100})
        with patch.object(analyzer,'signal',side_effect=setup),\
             patch.object(analyzer,'structure_context',side_effect=lambda bars,period,times:[1]*len(times)),\
             patch.object(analyzer,'learn_setups',side_effect=model):
            report=analyzer.analyze(bars(900,640),bars(3600,160),bars(14400,40))
        self.assertEqual(report['strategies'][0]['signal']['side'],'BUY')
        report.update(account=123,server='Exness-test')
        self.assertIsNone(choose_pattern(report,(123,'Exness-test'))[0])


if __name__=='__main__':
    unittest.main()
