"""MT5 fixtures only. No broker connection or persisted user state."""
from types import SimpleNamespace as Row
from unittest import TestCase
from concurrent.futures import ThreadPoolExecutor
from threading import get_ident
import account_trades as trades
import instant_demo as demo
import performance_lab as lab
import server
import test_instant_batch_confirmation as batches
from test_instant_demo import ACCOUNT, NOW

GOLD, BTC = 'XAUUSDm', 'BTCUSDm'


def deals(pid, net, symbol=GOLD, magic=demo.MAGIC):
    return [Row(position_id=pid, symbol=symbol, magic=magic if not i else 0, entry=i,
                ticket=pid*10+i, type=i, time=pid*10+i, time_msc=(pid*10+i)*1000,
                volume=.01, price=2000+i, commission=-.1, swap=0, fee=0,
                profit=net+.2 if i else 0) for i in (0,1)]


def batch(*ids, symbol=GOLD, **attrs):
    return dict(sent=len(ids), symbol=symbol, status='complete', outstanding=False,
                receipts=[dict(confirmed=True, position_id=p, deal=p*10, side=0,
                               volume=.01) for p in ids], **attrs)


def snapshot(rows, groups, account=ACCOUNT):
    terminal=Row(account_info=lambda:Row(login=ACCOUNT[0],server=ACCOUNT[1],currency='USD'),
                 terminal_info=lambda:Row(connected=True),positions_get=lambda:[],
                 orders_get=lambda:[],history_deals_get=lambda *args:rows)
    return trades.trade_snapshot(terminal,526041,{demo.identity(account):dict(groups=groups)})


class PerformanceLab(TestCase):
    def test_rejects_repeated_ticket_unbalanced_reopened_or_same_side_and_bad_values(self):
        a,b=deals(1,5)
        def edit(row, **kw):
            return Row(**{**vars(row),**kw})
        for bad in ([a,b,a,b],[a,edit(b,type=0)],[a,edit(b,time_msc=a.time_msc-1)],
                    [a,edit(b,price=float('nan'))],[a,edit(b,profit=float('inf'))],
                    [a,edit(b,volume=.009)],deals(0,1),[a,b,edit(a,ticket=12,time_msc=12000)]):
            with self.subTest(bad=bad):
                x=trades.instant_performance(bad,[])[GOLD]
                self.assertEqual((x['closed'],x['excluded_incomplete']),(0,1))
                self.assertIsNone(x['net'])
        self.assertEqual(trades.instant_performance([a,b],[Row(symbol=GOLD,ticket=1,identifier=0)])[GOLD]['closed'],0)
        c,d=deals(2,6)
        self.assertEqual(trades.instant_performance([a,b,c,edit(d,ticket=b.ticket)],[])[GOLD]['closed'],0)

    def test_split_batch_link_manual_exit_costs_and_payoff(self):
        rows=deals(1,2)+deals(2,-1)+deals(3,1)+deals(4,-4)+deals(5,0)
        report=snapshot(rows,[batch(1,2),batch(3),batch(4),batch(5)])
        self.assertEqual(report['instant_performance'][GOLD]['closed'],5)
        x,=report['performance_lab']['rows']
        self.assertEqual((x['count'],x['wins'],x['losses'],x['days']),(4,2,1,1))
        self.assertEqual((x['drawdown'],x['profit_factor'],x['expectancy']),(4,.5,-.5))
        self.assertAlmostEqual(x['costs'],-1)
        self.assertAlmostEqual(x['win_rate'],2/3)
        self.assertAlmostEqual(x['break_even'],.8)
        self.assertEqual(x['without_best'],-3)
        self.assertEqual(report['performance_lab']['recent'][GOLD],[1,-4,0])
        self.assertNotIn('_entry_deal',report['review']['positions'][0])

    def test_ambiguous_incomplete_and_foreign_positions_are_never_normal_signals(self):
        for groups in ([batch(1),batch(1)], [batch(1,2)], [batch(1,2),batch(2)]):
            self.assertFalse(snapshot(deals(1,1),groups)['performance_lab']['rows'])
        for attr,value in [('confirmed',False),('side',1),('deal',8),('volume',.02),('volume',float('nan')),('side',False)]:
            g=batch(1)
            g['receipts'][0][attr]=value
            out=snapshot(deals(1,1),[g])['performance_lab']
            self.assertEqual((out['rows'],out['unmatched'],out['recent'][GOLD]),([],{GOLD:1},[None]))
        self.assertEqual(snapshot(deals(1,1),[batch(1)],(ACCOUNT[0],'Else'))['performance_lab']['rows'],[])

    def test_sources_setups_and_market_isolation(self):
        rows=(deals(1,1)+deals(2,2)+deals(3,3,BTC)+deals(4,4,BTC)+deals(5,5,GOLD,526041)
              +deals(6,6,BTC,trades.SCALP_MAGIC)+deals(7,7,GOLD,0)+deals(8,8,GOLD,900))
        report=snapshot(rows,[batch(1,triangle_close=10,profile='superficial'),batch(2,studio_reason='alert'),
                              batch(3,symbol=BTC,zone_entry=True),batch(4,symbol=BTC,exit_policy=demo.ADAPTIVE_EXIT)])
        out=report['performance_lab']
        self.assertEqual({r['setup']:r['net'] for r in out['rows']},{
            'M2 triangle · Superficial':1,'Chart Studio':2,'Zone recovery · Standard · zone exits':3,
            'Normal · Standard · adaptive exit':4,'Aurum Main':5,'Aurum Scalp':6})
        self.assertIsNone(out['rows'][0]['without_best'])
        self.assertIsNone(out['rows'][0]['break_even'])
        self.assertEqual(out['recent'],{GOLD:[1,2],BTC:[3,4]})

    def test_broker_calls_stay_on_owner_and_cpu_sees_a_frozen_receipt(self):
        owner=get_ident()
        group=batch(1)
        accounts=[ACCOUNT]
        def account():
            self.assertEqual(get_ident(),owner)
            return Row(login=accounts[0][0],server=accounts[0][1],currency='USD')
        terminal=Row(account_info=account,terminal_info=lambda:Row(connected=True),
                     positions_get=lambda:[],orders_get=lambda:[],history_deals_get=lambda *args:deals(1,1))
        ledger={demo.identity(ACCOUNT):dict(groups=[group])}
        with ThreadPoolExecutor(max_workers=1) as pool:
            def compute(fn,*args):
                group['receipts'][0]['confirmed']=False
                self.assertNotEqual(pool.submit(get_ident).result(),owner)
                return pool.submit(fn,*args).result()
            result=trades.trade_snapshot(terminal,526041,ledger,compute=compute)
            self.assertEqual(result['performance_lab']['rows'][0]['net'],1)
            def switched(fn,*args):
                accounts[0]=(456,'Other')
                return compute(fn,*args)
            with self.assertRaisesRegex(RuntimeError,'account changed'):
                trades.trade_snapshot(terminal,526041,ledger,compute=switched)

    def test_bad_history_cannot_break_the_dashboard(self):
        import json
        rows=deals(1,2)
        rows[1].profit=float('nan')
        r=snapshot(rows,[batch(1)])
        self.assertEqual(r['history_invalid'],1)
        self.assertFalse(r['performance_lab']['rows'])
        json.dumps(r,allow_nan=False)

    def test_whole_window_is_used_before_display_limits(self):
        rows=[d for p in range(1,303) for d in deals(p,1 if p<=282 else -1)]
        x=snapshot(rows,[batch(p) for p in range(1,303)])
        self.assertEqual((len(x['review']['positions']),len(x['deals'])),(100,500))
        r,=x['performance_lab']['rows']
        self.assertEqual((r['count'],r['net'],r['last20'],r['drawdown']),(302,262,-20,20))


class LossPause(TestCase):
    def setUp(self):
        self.fx=batches.BatchTests()
        self.fx.setUp()
        self.addCleanup(self.fx.doCleanups)
        self.fx.arm['loss_brake']=True
        self.flat=NOW-10
        self.book=demo.ledger(self.fx.state,ACCOUNT)
        demo.mark_flat(self.book,GOLD,self.flat)
        server.account_trades.update(account=ACCOUNT[0],server=ACCOUNT[1],positions_updated_at=NOW-1,
                                    performance_lab=dict(recent={GOLD:[-2,-1,-3],BTC:[]}))

    def test_loss_pause_keeps_market_approval_and_expires_cleanly(self):
        self.fx.candidate(NOW)
        self.fx.cycle(NOW)
        self.assertFalse(self.fx.adapter.mt5.sent)
        self.assertEqual(self.fx.arm['permissions'][GOLD]['remaining'],1)
        self.assertIn('3 losing batches',server.instant_demo_status['message'])
        self.assertIn(BTC+' · Waiting for a fresh',server.instant_demo_status['message'])
        end=self.flat+lab.BRAKE_SECONDS
        self.fx.candidate(end)
        self.fx.adapter.mt5.tick.time=end
        self.fx.cycle(end)
        self.assertEqual(len(self.fx.adapter.mt5.sent),2)

    def test_wait_for_matching_fresh_post_close_report_only_while_needed(self):
        r=server.account_trades
        for delta in [dict(server='Other'),dict(account=9),dict(positions_updated_at=self.flat-1),
                      dict(error='disconnected'),dict(performance_lab=None),
                      dict(performance_lab=dict(recent={GOLD:[None,-1,-1]}))]:
            self.assertIn('waiting',lab.brake_reason(ACCOUNT,GOLD,self.flat,dict(r,**delta),NOW))
        self.assertIn('waiting',lab.brake_reason(ACCOUNT,GOLD,self.flat,r,NOW+21))
        for values in ([None,0,-1],[-1,-1],[-1,3,-1]):
            r['performance_lab']['recent'][GOLD]=values
            self.assertFalse(lab.brake_reason(ACCOUNT,GOLD,self.flat,r,NOW))

    def test_opt_in_scope_and_pre_upgrade_approvals(self):
        self.fx.arm.pop('loss_brake')
        self.fx.persistent_session()
        self.assertFalse(server.instant_status()['loss_brake'])
        self.assertNotIn('loss_brake',server.state['instant_demo_resume']['options'])
        self.fx.arm.clear()
        server.load_batches()
        self.assertTrue(self.fx.arm['resume_pending'])
        for bad in (1,'true',None):
            with self.assertRaises(ValueError):
                server.instant_settings(dict(count=2,btc_count=1,loss_brake=bad),ACCOUNT)
        options=server.instant_settings(dict(count=2,btc_count=1,loss_brake=True),ACCOUNT)
        server.save_instant_settings(ACCOUNT,options)
        self.assertTrue(server.instant_settings(dict(count=2,btc_count=1),ACCOUNT)['loss_brake'])
        self.assertFalse(server.instant_settings(dict(count=2),(123,'Other')).get('loss_brake'))
        self.fx.arm.update(options)
        server.save_batches()
        self.fx.arm.clear()
        server.load_batches()
        self.assertTrue(self.fx.arm['loss_brake'])
