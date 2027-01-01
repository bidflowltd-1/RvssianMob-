"""Order wiring checks use a local MT5 double and never contact a trading account."""
import copy
import json
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace as Row
from unittest.mock import patch
from broker import MT5Broker, select_filling
from execution import choose_pattern,run_pattern
from strategies import DEFAULT_RULES,StrategyBook


class FakeMT5:
    DEAL_TYPE_BUY=ORDER_TYPE_BUY=0
    DEAL_TYPE_SELL=ORDER_TYPE_SELL=1
    TRADE_ACTION_DEAL=1
    ORDER_FILLING_FOK=0
    ORDER_FILLING_IOC=1
    ORDER_FILLING_RETURN=2
    TRADE_RETCODE_DONE=10009
    TRADE_RETCODE_DONE_PARTIAL=10010
    TRADE_RETCODE_PLACED=10008
    TIMEFRAME_M15=15
    TIMEFRAME_H1=60

    def __init__(self):
        self.account=Row(login=123,server='Exness-test',currency='GBP',equity=10000,balance=10000,
                         trade_allowed=True,trade_expert=True,trade_mode=2)
        self.tick=Row(bid=100,ask=100.01,time=int(time.time()))
        self.positions=[]
        self.orders=[]
        self.sent=[]
        self.on_send=lambda:None

    def account_info(self):return self.account
    def terminal_info(self):return Row(connected=True,trade_allowed=True,tradeapi_disabled=False)
    def symbol_info(self,symbol):
        return Row(digits=2,point=.01,trade_tick_size=.01,volume_step=.01,trade_stops_level=0,
                   volume_min=.01,volume_max=100,filling_mode=1,trade_exemode=2,
                   currency_profit='USD',currency_base='XAU' if symbol=='XAUUSDm' else 'BTC')
    def symbol_select(self,*args):return True
    def symbol_info_tick(self,*args):return self.tick
    def positions_get(self,**kwargs):return self.positions
    def orders_get(self,**kwargs):return self.orders
    def history_deals_get(self,*args):return []
    def order_calc_profit(self,side,symbol,volume,entry,stop):
        return (stop-entry)*volume*100*(1 if side==0 else -1)
    def order_check(self,request):return Row(retcode=0)
    def order_send(self,request):
        self.on_send()
        self.sent.append(dict(request))
        return Row(retcode=10009,order=111,deal=222,comment='done',price=request['price'])
    def copy_rates_from_pos(self,*args):
        at=int(time.time())//900*900
        return [dict(time=at-i*900) for i in range(24,0,-1)]


class ExecutionTests(unittest.TestCase):
    def setUp(self):
        self.mt5=FakeMT5()
        self.adapter=object.__new__(MT5Broker)
        self.adapter.mt5=self.mt5
        self.adapter.real_authority=lambda status,entry: status["account"]==123 and status["server"]=="Exness-test"
        self.adapter.symbol='XAUUSDm'
        at=int(time.time())//900*900-900
        self.signal=dict(direction=1,side='BUY',time=at,atr=1,zone=[99.5,100.5],
                         stop=99,target=102,why='Qualified setup.',
                         assessment={'qualified':True,'probability':.75,
                                     'pattern':{'qualified':True,'matches':20,'target_rate':.75}})
        self.report=dict(account=123,server='Exness-test',last=at,context={'H1':1,'H4':1},
                         strategies=[dict(name='Range breakout',signal=self.signal)])
        self.rules={**DEFAULT_RULES,'engine':'patterns','symbols':['XAUUSDm','BTCUSDm'],
                    'enabled_setups':{'XAUUSDm':['Range breakout'],'BTCUSDm':['Range breakout']}}
        self.settings=dict(armed=True,live=True,risk_percent=.25,daily_limit=1,max_lots=1,magic=526041)
        self.events=[]
        self.run=lambda:run_pattern(self.adapter,self.report,(123,'Exness-test'),self.rules,
            self.settings,lambda:self.events.append('saved'),lambda kind,detail:self.events.append(kind))

    def test_filling_flags_without_mql_symbol_enum(self):
        m=self.adapter.mt5
        from types import SimpleNamespace
        for mask,expected in ((1,0),(2,1),(3,0)):
            self.assertEqual(select_filling(m,SimpleNamespace(filling_mode=mask,trade_exemode=2)),expected)
        with self.assertRaises(RuntimeError):
            select_filling(m,SimpleNamespace(filling_mode=0,trade_exemode=2),allow_return=True)
        self.assertEqual(select_filling(m,SimpleNamespace(filling_mode=0,trade_exemode=3),allow_return=True),2)
        with self.assertRaises(RuntimeError):
            select_filling(m,SimpleNamespace(filling_mode=0,trade_exemode=3),allow_return=False)
    def test_real_and_demo_accounts_use_same_submission_path(self):
        for account_type in (0,2):
            self.settings.pop('pattern_attempts',None)
            self.mt5.account.trade_mode=account_type
            result=self.run()
            self.assertEqual(result['mode'],'live')
            self.assertEqual(self.mt5.sent[-1]['sl'],99)
            self.assertEqual(self.mt5.sent[-1]['tp'],102)
            self.assertEqual(self.mt5.sent[-1]['comment'],'Aurum pattern')
        self.assertEqual(len(self.mt5.sent),2)

    def test_intent_is_saved_before_send_and_restart_cannot_duplicate(self):
        self.mt5.on_send=lambda:self.assertEqual(self.events[:2],['saved','order_intent'])
        self.run()
        self.settings=json.loads(json.dumps(self.settings))
        self.run()
        self.assertEqual(len(self.mt5.sent),1)

    def test_disarmed_and_paper_modes_do_not_send(self):
        self.settings['armed']=False
        self.run()
        self.assertFalse(self.mt5.sent)
        self.settings.update(armed=True,live=False)
        self.assertEqual(self.run()['mode'],'paper')
        self.assertFalse(self.mt5.sent)

    def test_price_outside_zone_waits_without_consuming_attempt(self):
        self.mt5.tick.ask=101
        self.assertTrue(self.run()['blocked'])
        self.assertFalse(self.settings['pattern_attempts'])
        self.assertFalse(self.mt5.sent)
        self.mt5.tick.ask=100.01
        self.run()
        self.assertEqual(len(self.mt5.sent),1)

    def test_stale_tick_and_manual_position_block_orders(self):
        self.mt5.tick.time-=30
        self.assertTrue(self.run()['blocked'])
        self.mt5.tick.time=int(time.time())
        self.mt5.positions=[Row(ticket=7)]
        self.assertTrue(self.run()['blocked'])
        self.assertFalse(self.mt5.sent)

    def test_account_switch_during_order_check_blocks_submission(self):
        def checking(request):
            self.mt5.account.login=999
            return Row(retcode=0)
        self.mt5.order_check=checking
        self.assertTrue(self.run()['blocked'])
        self.assertFalse(self.mt5.sent)
        self.assertFalse(self.settings['pattern_attempts'])

    def test_rejected_check_or_price_departure_does_not_reserve_an_attempt(self):
        self.mt5.order_check=lambda request:Row(retcode=10019)
        self.assertTrue(self.run()['blocked'])
        self.assertFalse(self.settings['pattern_attempts'])
        def moving(request):
            self.mt5.tick.ask=102
            return Row(retcode=0)
        self.mt5.order_check=moving
        self.assertTrue(self.run()['blocked'])
        self.assertFalse(self.mt5.sent)
        self.assertFalse(self.settings['pattern_attempts'])

    def test_unaffordable_minimum_lot_is_blocked(self):
        self.settings['risk_percent']=.001
        self.settings['sizing_mode']='percent'
        self.settings['enforce_percent_risk']=True
        self.assertTrue(self.run()['blocked'])
        self.assertFalse(self.mt5.sent)

    def test_fixed_lot_allows_the_same_small_percent_budget(self):
        self.settings['risk_percent']=.001
        self.settings['sizing_mode']='fixed'
        self.settings['fixed_lot']=.01
        detail=self.run()
        self.assertFalse(detail.get('blocked'))
        self.assertEqual(self.mt5.sent[0]['volume'],.01)
        self.assertGreater(self.mt5.sent[0]['sl'],0)

    def test_failed_intent_persistence_prevents_order(self):
        def failed_save():
            raise OSError('Disk unavailable')
        detail=run_pattern(self.adapter,self.report,(123,'Exness-test'),self.rules,
                           self.settings,failed_save,lambda *args:None)
        self.assertTrue(detail['blocked'])
        self.assertFalse(self.mt5.sent)

    def test_ambiguous_send_is_not_retried(self):
        self.mt5.order_send=lambda request:None
        self.assertTrue(self.run()['blocked'])
        self.mt5.order_send=lambda request:self.fail('Ambiguous order was resubmitted')
        self.run()

    def test_conflicting_stale_and_wrong_account_reports_are_rejected(self):
        sell=copy.deepcopy(self.report['strategies'][0])
        sell['signal'].update(direction=-1,side='SELL')
        # H1/H4 mismatch blocks an otherwise flagged opposing setup.
        self.report['strategies'].append(sell)
        selected,_=choose_pattern(self.report,(123,'Exness-test'))
        self.assertEqual(selected['signal']['direction'],1)
        self.assertIsNone(choose_pattern(self.report,(999,'Exness-test'))[0])
        self.assertIsNone(choose_pattern(self.report,(123,'Exness-test'),self.report['last']+1800)[0])

    def test_retest_execution_requires_opted_in_revision_and_qualified_model(self):
        row = self.report['strategies'][0]
        row['name'] = 'Breakout retest'
        account = (123, 'Exness-test')
        self.assertIsNone(choose_pattern(self.report, account)[0])
        self.assertIs(choose_pattern(self.report, account, include_retests=True)[0], row)
        row['signal']['assessment']['qualified'] = False
        self.assertIsNone(choose_pattern(self.report, account, include_retests=True)[0])

    def test_dashboard_selection_matches_execution_and_account_scope(self):
        from server import m15_selection
        active=dict(id=2,rules=self.rules)
        account=dict(account=123,server='Exness-test',connected=True)
        now=self.report['last']+905
        def read():
            return m15_selection(self.report,'XAUUSDm',active,account,None,now)['setup']
        self.assertIsNone(read())
        self.report['timing']={'ready':True}
        self.assertEqual(read(),'Range breakout')
        self.report['strategies'][0]['name']='Breakout retest'
        self.assertIsNone(read())
        self.rules['include_retests']=True
        self.rules['enabled_setups']={'XAUUSDm':['Breakout retest'],'BTCUSDm':[]}
        self.assertEqual(read(),'Breakout retest')
        self.rules['symbols']=['BTCUSDm']
        self.assertIsNone(read())
        self.rules['symbols']=['XAUUSDm']
        account['account']=456
        self.assertIsNone(read())

    def test_only_owned_pattern_positions_are_closed_at_24_candles(self):
        at=int(time.time())//900*900
        self.mt5.positions=[Row(ticket=8,magic=526041,comment='Aurum pattern',time=at-24*900,type=0,volume=.22),
                             Row(ticket=9,magic=0,comment='manual',time=at-30*900,type=0,volume=1)]
        result=self.adapter.close_expired_patterns(526041,(123,'Exness-test'))
        self.assertEqual(len(result),1)
        self.assertEqual(self.mt5.sent[0]['position'],8)
        self.assertEqual(self.mt5.sent[0]['type'],1)
        self.assertEqual(self.mt5.sent[0]['volume'],.22)

    def test_early_positions_and_pending_exits_are_not_closed(self):
        at=int(time.time())//900*900
        p=Row(ticket=8,magic=526041,comment='Aurum pattern',time=at-23*900,type=0,volume=.22)
        self.mt5.positions=[p]
        self.assertFalse(self.adapter.close_expired_patterns(526041,(123,'Exness-test')))
        p.time=at-24*900
        self.mt5.orders=[Row(position_id=8)]
        self.assertFalse(self.adapter.close_expired_patterns(526041,(123,'Exness-test')))

    def test_strategy_revision_can_restore_previous_engine(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'strategies.json'
            book=StrategyBook(path)
            book.create('Pattern execution',self.rules)
            self.assertEqual(StrategyBook(path).active()['rules']['engine'],'patterns')
            self.assertEqual(book.rollback()['rules'].get('engine','h1'),'h1')

    def test_migration_activates_patterns_once_and_preserves_rollback(self):
        import server
        with tempfile.TemporaryDirectory() as folder:
            with patch.object(server,'DATA',Path(folder)),patch.object(server,'state',{}),\
                 patch.object(server,'STATE_FILE',None),patch.object(server,'LOG_FILE',None),\
                 patch.object(server,'strategy_book',None),patch.object(server,'snapshot',{}):
                server.load_market('XAUUSDm')
                self.assertEqual(server.strategy_book.active()['rules']['engine'],'patterns')
                self.assertFalse(server.state['armed'])
                self.assertFalse(server.state['live'])
                server.strategy_book.rollback()
                server.state.update(armed=True,live=True)
                server.write_state()
                server.load_market('XAUUSDm')
                self.assertEqual(server.strategy_book.active()['rules'].get('engine','h1'),'h1')
                self.assertFalse(server.state['armed'])
                self.assertFalse(server.state['live'])

    def test_worker_submits_qualified_plans_for_both_enabled_markets(self):
        import server
        from threading import Event
        stop=Event()
        with tempfile.TemporaryDirectory() as folder:
            saved=Path(folder)/'state.json'
            settings={**server.DEFAULT,**self.settings,'last_account':'Exness-test:123:XAUUSDm:real'}
            strategy=Row(active=lambda:dict(id=2,name='Patterns',rules=self.rules))
            self.adapter.bars=lambda **kwargs:[Row(time=int(time.time())//3600*3600-3600,close=100)]
            self.mt5.TIMEFRAME_H4=240
            self.mt5.copy_rates_from_pos=lambda *args: [dict(time=1,open=100,high=101,low=99,close=100,spread=1)]
            with patch('live_brain.calendar') as calendar, patch.object(server,'brain_snapshot',return_value={'news':{'blocks_entries':False}}), patch.multiple(server,broker=self.adapter,state=settings,strategy_book=strategy,
                 real_session={'identity':server.real_identity(self.adapter.status())},
                 snapshot={},market_reports={'XAUUSDm':self.report,'BTCUSDm':copy.deepcopy(self.report)},
                 pattern_logs={},STATE_FILE=saved,LOG_FILE=Path(folder)/'events.jsonl'),\
                 patch.object(server,'run_training'),patch.object(server,'refresh_market_reports'),\
                 patch.object(server,'refresh_account_trades'),patch.object(server,'inspect',return_value=([],{})),\
                 patch.object(server.PriorityCycle,'idle',side_effect=lambda seconds:stop.set()),\
                 patch.object(server.time,'sleep',side_effect=AssertionError('Unexpected worker failure')):
                calendar.return_value.source='cache:test'
                calendar.return_value.available=True
                calendar.return_value.fetched_at=time.time()
                calendar.return_value.in_blackout.return_value=False
                server.worker('XAUUSDm',stop=stop)
            self.assertEqual({r['symbol'] for r in self.mt5.sent},{'XAUUSDm','BTCUSDm'})
            self.assertEqual(len(json.loads(saved.read_text())['pattern_attempts']),2)
            events=[json.loads(line) for line in (Path(folder)/'events.jsonl').read_text().splitlines()]
            self.assertEqual(sum(e['kind']=='order' for e in events),2)


if __name__=='__main__':
    unittest.main()
