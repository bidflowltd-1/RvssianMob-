import os
import tempfile
import unittest
from unittest.mock import Mock, patch
from types import SimpleNamespace as Obj

import server
from chart_studio import Desk, bounds, history
from test_instant_demo import NOW, ACCOUNT, Adapter, identity
from trade_review import archive


class ChartTests(unittest.TestCase):
    def setUp(self):
        self.d = Desk()
        self.key = identity(ACCOUNT)
        self.s = 'XAUUSDm'
        self.body = dict(account=self.key, symbol=self.s, action='watch', shape='level',
                         points=[[int(NOW)-120, 2000]], event='touch', side='Buy', distance=1.)
        self.submit = Mock(return_value='submitted')

    def sample(self, bid, sec, **overrides):
        t = NOW+sec
        report = dict(reader_running=True, account=ACCOUNT[0], server=ACCOUNT[1], sampled_at=t,
                      quotes={self.s:dict(time_msc=int(t*1000), bid=bid, ask=bid+.01)})
        report.update(overrides)
        self.d.cycle(ACCOUNT, report, t, self.submit)
        return self.d.items.get(self.s)

    def alert(self):
        self.d.command(ACCOUNT, self.body, NOW-3)
        self.sample(2001, -2)
        r = self.sample(2000, -1)
        self.assertEqual(r['phase'], 'alert')
        self.submit.assert_not_called()
        return dict(self.body, action='approve', id=r['id'], alert=r['alert'], confirm='DEMO')

    def test_no_implicit_approval_or_replay(self):
        action = self.alert()
        for wrong in ({'id':None}, {'alert':'old'}, {'confirm':None}, {'account':'different'}):
            with self.assertRaises(ValueError):
                self.d.command(ACCOUNT, dict(action, **wrong), NOW)
        self.d.command(ACCOUNT, action, NOW)
        with self.assertRaises(ValueError):
            self.d.command(ACCOUNT, action, NOW)
        self.submit.side_effect = RuntimeError('unknown fill')
        self.assertIn('unknown fill', self.sample(2000, 0)['message'])
        self.sample(2000, 1)
        self.submit.assert_called_once()

    def test_decline_expiry_stale_quote_gap_and_account_switch(self):
        action = self.alert()
        self.d.command(ACCOUNT, dict(action, action='cancel'), NOW)
        self.assertIsNone(self.sample(2000, 1))
        action = self.alert()
        with self.assertRaises(ValueError):
            self.d.command(ACCOUNT, action, NOW+30)
        self.assertEqual(self.sample(2000, 30)['phase'], 'done')
        for sec, price, extra in [(4,2000,{}), (0,2000.01,{}), (0,1999,{}), (0,2000,{'stale':True})]:
            self.d.command(ACCOUNT, self.alert(), NOW)
            self.assertEqual(self.sample(price, sec, **extra)['phase'], 'done')
        self.d.command(ACCOUNT, self.alert(), NOW)
        self.assertIsNone(self.sample(2000, 0, server='different'))
        self.d.command(ACCOUNT, self.body, NOW-1)
        self.sample(2001, 0)
        self.assertEqual(self.sample(2000, 8)['phase'], 'watch')
        self.submit.assert_not_called()

    def test_sell_rejection_zone_and_slope(self):
        self.body.update(side='Sell', event='rejection', shape='zone',
                         points=[[int(NOW)-100,2000], [int(NOW),2001]])
        self.d.command(ACCOUNT, self.body, NOW-1)
        for t, price in enumerate([1999,2002,1999,2000.1]):
            self.assertEqual(self.sample(price, t)['phase'], 'watch')
        self.assertEqual(self.sample(1999.98, 4)['phase'], 'alert')
        self.d.clear()
        self.body.update(shape='line', event='breakout')
        self.assertEqual(bounds(self.body, NOW+100), (2002,2002))
        self.d.command(ACCOUNT, self.body, NOW-1)
        self.sample(2002, 0)
        self.assertEqual(self.sample(2001, 1)['phase'], 'alert')

    def test_invalid_geometry(self):
        for values in [dict(distance=-1), dict(points=[[0,1]]), dict(points=[[int(NOW),float('nan')]]),
                       dict(shape='line', points=[[1,2000],[1,2001]]),dict(side='Long'),dict(event='auto')]:
            with self.assertRaises(ValueError):
                self.d.command(ACCOUNT, dict(self.body, **values), NOW)

    def test_history_ohlc_isolation(self):
        with tempfile.TemporaryDirectory() as root, patch.dict(os.environ,AURUM_DATA_DIR=root):
            bars = [Obj(time=t,open=8,high=9,low=4,close=5) for t in (60,120)]
            archive(ACCOUNT[::-1], self.s, bars)
            self.assertEqual(history(ACCOUNT, self.s, 60), [(120,8,9,4,5)])
            self.assertEqual(history((456, ACCOUNT[1]), self.s, 0), [])
            self.assertEqual(history(ACCOUNT, 'BTCUSDm', 0), [])

    def broker_cycle(self, mode=0, bid=2000, **flags):
        self.d.command(ACCOUNT, self.alert(), NOW)
        a = Adapter()
        a.mt5.a.trade_mode = mode
        a.symbol = self.s
        tick = a.mt5.symbol_info_tick(self.s)
        tick.bid, tick.ask = bid, bid+.01
        a.status = lambda:dict(connected=True, account=ACCOUNT[0], server=ACCOUNT[1], is_demo=True, trade_allowed=True)
        a.for_symbol = lambda symbol:a
        feed = Mock()
        feed.read_quotes.return_value = dict(account=ACCOUNT[0],server=ACCOUNT[1],sampled_at=NOW,reader_running=True,
            quotes={self.s:dict(time_msc=NOW*1000,bid=2000,ask=2000.01)})
        state = dict(server.DEFAULT, **flags)
        with patch('time.time',return_value=NOW), patch.multiple(server, studio=self.d,live_feed=feed,
                broker=a,state=state,premium=Mock(return_value=True),write_state=Mock(),log=Mock(),
                demo_arm={},instant_demo_arm={},restart_required=False,training_status={'status':'idle'}):
            server.service_instant_cycle()
            server.service_instant_cycle()
        return a.mt5.sent, state

    def test_broker_checks_and_protection(self):
        for flags in [dict(armed=True),dict(live=True),dict(mode=2),dict(bid=2000.01)]:
            self.assertFalse(self.broker_cycle(**flags)[0])
        orders, state = self.broker_cycle()
        self.assertEqual(len(orders), 1, self.d.items)
        self.assertEqual(orders[0]['volume'], .01)
        self.assertLess(orders[0]['sl'], orders[0]['price'])
        self.assertGreater(orders[0]['tp'], orders[0]['price'])
        group=state['instant_demo_ledger'][self.key]['groups'][0]
        self.assertIn('touch', group['studio_reason'])
        self.assertEqual(group['hold_seconds'], 90)
        self.assertFalse(state['armed'])

    def test_btc_approved_sell_and_classification(self):
        self.s = 'BTCUSDm'
        self.body.update(symbol=self.s,side='Sell',event='breakout',points=[[int(NOW)-60,2000.005]])
        from instant_cards import describe
        from instant_triangle import performance
        self.assertFalse(self.broker_cycle(bid=30000)[0])
        orders, state = self.broker_cycle()
        self.assertEqual(len(orders), 1, self.d.items)
        self.assertEqual(orders[0]['type'], 1)
        groups=state['instant_demo_ledger'][self.key]['groups']
        trade=dict(symbol=self.s,source='Aurum Instant Scalp',position_id=101,position=101,
                   ticket=101,opened=NOW,side='Sell',net=1.)
        card=describe(groups,[trade],NOW)[self.s]
        self.assertEqual(card['strategy'],'studio')
        self.assertIn('breakout',card['reason'])
        self.assertEqual(set(performance(groups,[trade])[self.s]),{'studio'})

    def test_watch_never_moves_between_accounts(self):
        self.alert()
        self.assertEqual(self.d.view((999,ACCOUNT[1])), {})
        self.assertEqual(self.d.view(ACCOUNT)[self.s]['phase'], 'alert')
        self.d.clear()
        self.assertEqual(self.d.view(ACCOUNT), {})

    def position(self, **fields):
        self.body.update(shape='position', points=[[int(NOW)-60,2000.01]],stop=1999.01,
                         target=2002.01,lots=.03,confirm_move=False)
        self.body.update(fields)

    def test_drawn_protections_and_size_are_exact_for_both_sides(self):
        self.position()
        for side,stop,target in [('Buy',1999.01,2002.01),('Sell',2001,1998)]:
            if side=='Sell':
                self.s='BTCUSDm'
                self.position(symbol=self.s,side=side,event='breakout',points=[[int(NOW)-60,2000.02]],
                              stop=stop,target=target)
            orders,state=self.broker_cycle()
            self.assertEqual(len(orders),1,self.d.items)
            order=orders[0]
            self.assertEqual((order['sl'],order['tp'],order['volume']),(stop,target,.03))
            group=state['instant_demo_ledger'][self.key]['groups'][0]
            self.assertEqual(group['studio_plan']['target'],target)
            self.assertEqual(group['hold_seconds'],90)

    def test_no_silent_resize_or_rounding(self):
        for fields,flags in [({'lots':.015},{}), ({'lots':.12},{}), ({'stop':1999.011},{}),
                             ({'lots':.04},{'max_lots':.02}), ({'target':2000.02},{}),
                             ({'stop':1000},{}), ({},{'mode':2})]:
            self.position(**fields)
            orders,_=self.broker_cycle(**flags)
            self.assertEqual(orders,[],(fields,self.d.items))

    def test_invalid_position_plans(self):
        for changes in [dict(stop=2001),dict(stop=2000.01),dict(target=1999),dict(lots=True),
                        dict(lots=1.5),dict(lots=float('inf')),dict(confirm_move='yes'),dict(side='Sell')]:
            self.position(**changes)
            with self.assertRaises(ValueError):
                self.d.command(ACCOUNT,self.body,NOW)

    def test_buy_uses_ask_check_approval_is_immutable(self):
        self.position()
        self.d.command(ACCOUNT,self.body,NOW-4)
        for sec,bid in [(-3,2000.25),(-2,2000.005)]:
            self.assertEqual(self.sample(bid,sec)['phase'],'watch')
        r=self.sample(2000,-1)
        self.assertEqual(r['phase'],'alert')
        self.assertIn('ask',r['reason'])
        self.d.command(ACCOUNT,dict(self.body,action='approve',id=r['id'],alert=r['alert'],confirm='DEMO',
                                     lots=.99,stop=123,target=9999),NOW)
        self.sample(2000,0)
        rule,candidate=self.submit.call_args.args
        self.assertEqual((rule['lots'],rule['stop'],rule['target']),(.03,1999.01,2002.01))
        self.assertEqual(candidate['distance'],1.)

    def test_confirmed_reaction_requires_momentum_structure_and_freshness(self):
        self.position(confirm_move=True)
        self.d.command(ACCOUNT,self.body,NOW-1)
        for t,bid in enumerate([2000.08,2000,2000.01,2000.03]):
            self.assertEqual(self.sample(bid,t)['phase'],'watch')
        r=self.sample(2000.04,4)
        self.assertEqual(r['phase'],'alert')
        self.assertIn('Momentum',r['reason'])
        self.submit.assert_not_called()
        self.assertEqual(self.sample(2000.3,5)['phase'],'done')
        self.d.command(ACCOUNT,self.body,NOW+6)
        self.sample(2000.05,7)
        self.sample(2000,8)
        self.sample(2000.01,9,stale=True)
        for sec in range(10,14):
            self.assertEqual(self.sample(2000+.01*(sec-9),sec)['phase'],'watch')
        self.sample(2000,14)
        for sec in range(15,28):
            r=self.sample(2000,sec)
        self.assertEqual(r['phase'],'done')
        self.assertIn('12s',r['message'])

    def test_chart_position_verification_on_live_feed(self):
        self.position()
        orders,state=self.broker_cycle()
        pos=dict(symbol=self.s,ticket=101,opened=NOW,source='Aurum Instant Scalp',side='Buy')
        report=dict(account=ACCOUNT[0],server=ACCOUNT[1],positions=[pos],sampled_at=NOW)
        with patch.multiple(server,state=state,snapshot={'connection':'connected','account':dict(
                account=ACCOUNT[0],server=ACCOUNT[1],connected=True,is_demo=True)},premium=Mock(return_value=True)):
            self.assertEqual(server.member_feed(report)['studio_holds'][self.s]['strategy'],'studio')
            pos['ticket']=999
            self.assertFalse(server.member_feed(report)['studio_holds'])

    def test_deep_history_separate_from_compact_chart_and_legacy_archive(self):
        with tempfile.TemporaryDirectory() as root, patch.dict(os.environ,AURUM_DATA_DIR=root):
            bars=[Obj(time=i*60,open=100+i,high=110+i,low=90+i,close=101+i) for i in range(1,36002)]
            archive(ACCOUNT[::-1],self.s,bars[-2400:])
            archive(ACCOUNT[::-1],self.s,bars)
            # Deep loads backfill existing short archives without expanding the normal response.
            self.assertEqual(len(history(ACCOUNT,self.s,0,deep=True)),36000)
            self.assertEqual(len(history(ACCOUNT,self.s,0)),2400)
            self.assertEqual(history((42,ACCOUNT[1]),self.s,0,deep=True),[])
            self.assertEqual(history(ACCOUNT,'BTCUSDm',0,deep=True),[])
            archive(ACCOUNT[::-1],'BTCUSDm',bars)
            result=history(ACCOUNT,'BTCUSDm',0,deep=True)
            self.assertEqual(len(result),36000)
            self.assertEqual(result[0],(120,102,112,92,103))
            self.assertEqual(result[-1][0],bars[-1].time)
            self.assertEqual(history(ACCOUNT,'BTCUSDm',bars[-2].time),result[-1:])
