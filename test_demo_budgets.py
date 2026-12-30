import unittest
from unittest.mock import patch
from types import SimpleNamespace as Row
import account_trades
import instant_demo as demo
import server
from test_instant_demo import Adapter, ACCOUNT, NOW

class DemoBudgets(unittest.TestCase):
    def test_elevated_sizing_preserves_loss_and_reservation(self):
        inputs=dict(equity=9900,balance=9900,realized=-100,minimum=.01,step=.01,
                    maximum=1,account_daily_limit=1,reserved_risk=30,loss_per_lot=100,
                    market_totals={'BTCUSDm':-100})
        self.assertEqual(demo.size_result(inputs,3)['volume'],0)
        for pct in (3,5):
            sized=demo.size_result(inputs,3,demo_budget=pct,group_risk_percent=1)
            self.assertEqual(sized['daily_remaining'],100*pct-130)
            self.assertEqual(sized['group_risk_budget'],99)
            self.assertEqual(sized['daily_allowance'],100*pct)
        split=demo.size_result(inputs,3,demo_budget=3,gold_share=50,symbol='BTCUSDm')
        self.assertEqual(split['market_remaining'],50)
        for bad in [0,True,4,5.1,'5']:
            with self.assertRaises(ValueError):demo.size_result(inputs,1,demo_budget=bad)
        with self.assertRaises(ValueError):demo.size_result(inputs,1,demo_budget=5,group_risk_percent=3)

    def test_confirmation_persistence_and_account_isolation(self):
        with patch.multiple(server,state=dict(server.DEFAULT),write_state=lambda:None):
            body=dict(count=2,demo_budget=5,btc_pause=180)
            for confirmation in [None,'DEMO-3']:
                with self.assertRaises(ValueError):
                    server.instant_settings(dict(body,confirm_budget=confirmation),ACCOUNT)
            opts=server.instant_settings(dict(body,confirm_budget='DEMO-5'),ACCOUNT)
            server.save_instant_settings(ACCOUNT,opts)
            self.assertEqual(server.state['daily_limit'],1)
            self.assertFalse(server.state['armed'])
            self.assertIsNone(server.instant_settings(dict(count=2),(234,'B'))['demo_budget'])
            with self.assertRaises(ValueError):server.instant_settings(dict(count=2),ACCOUNT)

    def test_market_cooldown_and_real_account_rejection(self):
        adapter=Adapter()
        state=dict(server.DEFAULT,instant_demo_ledger={})
        demo.mark_flat(demo.ledger(state,ACCOUNT),'BTCUSDm',NOW-15)
        def attempt(symbol):
            adapter.symbol=symbol
            c=dict(account=demo.identity(ACCOUNT),symbol=symbol,stamp=NOW,direction=1,
                   price=2000.01 if symbol=='XAUUSDm' else 30000.01,distance=1.)
            return demo.run(adapter,ACCOUNT,c,NOW-1,1,state,lambda:None,lambda *a:None,
                            now=NOW,demo_budget=3,btc_pause=60)
        with patch('time.time',return_value=NOW):
            self.assertIn('cooldown',attempt('BTCUSDm'))
            self.assertFalse(adapter.mt5.sent)
            adapter.mt5.a.trade_mode=2
            with self.assertRaises(RuntimeError):attempt('XAUUSDm')
            adapter.mt5.a.trade_mode=0
            attempt('XAUUSDm')
            self.assertEqual([r['symbol'] for r in adapter.mt5.sent],['XAUUSDm'])

    def test_cost_adjusted_statistics(self):
        deals=[]
        for i,profit in enumerate([11,-4,-4]):
            for side in [0,1]:
                deals.append(Row(symbol='BTCUSDm',entry=side,magic=demo.MAGIC,
                    position_id=i+1,ticket=2*i+side+1,type=side,price=100,time_msc=i*1000+side,time=i,volume=.01,fee=0,
                    commission=-.5,swap=0,profit=profit*side))
        r=account_trades.instant_performance(deals,[])['BTCUSDm']
        self.assertEqual((r['expectancy'],r['profit_factor'],r['loss_streak']),(0,1,2))
        self.assertEqual((r['average_win'],r['average_loss']),(10,-5))
