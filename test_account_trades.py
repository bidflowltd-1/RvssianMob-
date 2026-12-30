import unittest
from types import SimpleNamespace as Row
from account_trades import trade_snapshot, instant_performance, label_live_positions, SCALP_MAGIC, INSTANT_MAGIC
from analyzer import Candle,rejection_report


class TradeTests(unittest.TestCase):
    def terminal(self):
        account=Row(login=123,server='Exness-Demo',currency='GBP')
        def deal(ticket,symbol,entry,magic,profit=0):
            return Row(ticket=ticket,symbol=symbol,entry=entry,magic=magic,type=1,
                       position_id=80,time=100,time_msc=100000+ticket,volume=.1,price=2000,
                       profit=profit,commission=-.5,swap=-.2,fee=-.1)
        return Row(account_info=lambda:account,terminal_info=lambda:Row(connected=True),
            positions_get=lambda:[Row(ticket=80,symbol='XAUUSDm',type=0,magic=526041,
                                     volume=.1,time=10,price_open=2000,price_current=2005,
                                     sl=1990,tp=2020,profit=5,swap=-.2)],
            orders_get=lambda:[Row(ticket=90,symbol='BTCUSDm',type=3,magic=0,volume_current=.02,
                                  time_setup=10,price_open=50000,sl=51000,tp=48000)],
            history_deals_get=lambda *args:[deal(1,'XAUUSDm',0,526041),
                deal(2,'XAUUSDm',1,526041,10),deal(3,'BTCUSDm',1,0,8),
                deal(4,'EURUSDm',1,0,1)])

    def test_real_records_mapping_costs_and_sources(self):
        report=trade_snapshot(self.terminal(),526041)
        self.assertEqual(report['currency'],'GBP')
        self.assertAlmostEqual(report['floating'],4.8)
        self.assertEqual(report['history_total'],3)
        self.assertEqual(report['deals'][0]['source'],'Manual')
        self.assertEqual(report['deals'][1]['event'],'Exit')
        self.assertAlmostEqual(report['deals'][1]['net'],9.2)
        self.assertEqual(report['orders'][0]['side'],'Sell limit')
        self.assertEqual(report['positions'][0]['source'],'Aurum Main')

    def test_pending_inventory_marks_only_verified_manual_demo_entries_independent(self):
        mt=self.terminal()
        account=mt.account_info()
        account.trade_mode=0
        account.margin_mode=2
        order=mt.orders_get()[0]
        order.reason=0
        order.state=1
        order.position_id=0
        order.position_by_id=0
        mt.orders_get=lambda:[order]
        self.assertFalse(trade_snapshot(mt,526041)['orders'][0]['blocks_aurum'])
        order.reason=3
        self.assertTrue(trade_snapshot(mt,526041)['orders'][0]['blocks_aurum'])
        order.reason=0
        account.trade_mode=2
        self.assertTrue(trade_snapshot(mt,526041)['orders'][0]['blocks_aurum'])

    def test_snapshot_and_live_labels_match(self):
        for magic, label in [(SCALP_MAGIC, 'Aurum Scalp'), (INSTANT_MAGIC, 'Aurum Instant Scalp'), (777, 'Aurum Main'),
                             (0, 'Manual'), (888, 'Other'), (None, 'Other')]:
            with self.subTest(magic=magic):
                mt = self.terminal()
                position, order = mt.positions_get()[0], mt.orders_get()[0]
                entry, exit_deal = mt.history_deals_get()[:2]
                position.magic = order.magic = entry.magic = magic
                exit_deal.magic = 0
                mt.positions_get = lambda: [position]
                mt.orders_get = lambda: [order]
                mt.history_deals_get = lambda *args: [entry, exit_deal]
                report = trade_snapshot(mt, 777)
                self.assertEqual(report['positions'][0]['source'], label)
                self.assertEqual(report['orders'][0]['source'], label)
                self.assertEqual([d['source'] for d in report['deals']], ['Manual', label])
                raw = {'positions': [{'magic': magic}]}
                live = label_live_positions(raw, 777)
                self.assertEqual(live['positions'][0]['source'], label)
                self.assertNotIn('source', raw['positions'][0])

    def test_missing_live_positions_remain_unavailable(self):
        self.assertIsNone(label_live_positions({'positions': None}, 777)['positions'])
        self.assertNotIn('positions', label_live_positions({'error': 'offline'}, 777))

    def test_failure_is_not_reported_as_empty_history(self):
        terminal=self.terminal()
        terminal.history_deals_get=lambda *args:None
        with self.assertRaises(RuntimeError):
            trade_snapshot(terminal,526041)

    def test_changed_account_is_rejected(self):
        terminal=self.terminal()
        accounts=iter([Row(login=1,server='a'),Row(login=2,server='a')])
        terminal.account_info=lambda:next(accounts)
        with self.assertRaisesRegex(RuntimeError,'account changed'):
            trade_snapshot(terminal,526041)

    def test_empty_account_is_valid(self):
        terminal=self.terminal()
        terminal.positions_get=lambda:[]
        terminal.orders_get=lambda:[]
        terminal.history_deals_get=lambda *args:[]
        report=trade_snapshot(terminal,526041)
        self.assertEqual(report['history_total'],0)
        self.assertEqual(report['floating'],0)

    def test_instant_performance_is_separate_and_includes_linked_manual_exits(self):
        def deal(pid,symbol,entry,magic,profit,when,volume=.1):
            return Row(position_id=pid,symbol=symbol,entry=entry,magic=magic,profit=profit,
                       ticket=10*pid+entry,type=entry,price=100,
                       time=when,time_msc=when*1000,volume=volume,commission=-.5,swap=0.,fee=-.1)
        rows=[
            deal(1,'XAUUSDm',0,INSTANT_MAGIC,0,10),
            deal(1,'XAUUSDm',1,0,10,20),
            deal(2,'XAUUSDm',0,INSTANT_MAGIC,0,25),
            deal(2,'XAUUSDm',1,INSTANT_MAGIC,-3,40),
            deal(3,'BTCUSDm',0,INSTANT_MAGIC,0,10),
            deal(3,'BTCUSDm',1,INSTANT_MAGIC,7,90),
            deal(4,'BTCUSDm',0,526041,0,10),
            deal(4,'BTCUSDm',1,526041,90,100),
            deal(5,'BTCUSDm',0,INSTANT_MAGIC,0,10),
            deal(5,'BTCUSDm',1,INSTANT_MAGIC,2,20,.05),
            deal(6,'BTCUSDm',0,INSTANT_MAGIC,0,10),
            deal(6,'BTCUSDm',1,INSTANT_MAGIC,2,20,.05)
        ]
        r=instant_performance(rows,[Row(symbol='BTCUSDm',ticket=99,identifier=6)])
        gold,btc=r['XAUUSDm'],r['BTCUSDm']
        self.assertEqual((gold['closed'],gold['wins'],gold['losses']), (2,1,1))
        self.assertAlmostEqual(gold['net'],4.6)
        self.assertAlmostEqual(gold['costs'],-2.4)
        self.assertAlmostEqual(gold['closed_drawdown'],4.2)
        self.assertAlmostEqual(gold['win_rate'],.5)
        self.assertEqual(btc['closed'],1)
        self.assertAlmostEqual(btc['net'],5.8)
        self.assertEqual(btc['average_hold_seconds'],80)
        self.assertEqual(btc['excluded_incomplete'],1)

    def test_instant_no_completed_history_reports_unknown_not_zero(self):
        r=instant_performance([],[])
        for s in r.values():
            self.assertEqual(s['closed'],0)
            self.assertIsNone(s['net'])
            self.assertIsNone(s['win_rate'])

    def test_exclusive_rejections_and_independent_failures(self):
        candles=[Candle(i*900,100,100.5,99.5,100,0) for i in range(80)]
        setup=dict(direction=1,zone=[99.8,100.2],stop=99,target=102)
        candidates=[dict(side='WAIT',why='none') for _ in range(60)]
        aligned=candidates.copy()
        forecasts=[{} for _ in range(60)]
        candidates[0]=setup
        aligned[0]=dict(side='WAIT',why='context')
        candidates[1]=aligned[1]=setup
        forecasts[1]=dict(blocked_by='model_quality',checks={'model_quality':False,'patterns':False})
        candidates[2]=dict(side='WAIT',rejection='entry_filter',why='weak')
        aligned[2]=candidates[2]
        report=rejection_report(candles,candidates,aligned,forecasts,20)
        self.assertEqual(report['candidates'],3)
        self.assertEqual(sum(g['setups'] for g in report['groups'].values()),3)
        self.assertEqual(report['groups']['model_quality']['resolved'],1)
        self.assertAlmostEqual(report['groups']['model_quality']['average_r'],-.02)
        self.assertEqual(report['independent_failures']['patterns'],1)
        self.assertEqual(report['groups']['entry_filter']['resolved'],0)


if __name__=='__main__':
    unittest.main()
