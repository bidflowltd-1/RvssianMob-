"""Synthetic demo history. No terminal connection or real orders."""
import unittest
from types import SimpleNamespace as Row
from unittest.mock import patch
import broker
import instant_demo as instant
import server
from test_execution import FakeMT5


class SeparateBudgets(unittest.TestCase):
    def deal(self,pid,magic,entry,value,t=10):
        return Row(type=0,entry=entry,time=t,symbol='XAUUSDm',position_id=pid,
                   magic=magic,profit=value,commission=-1,swap=0,fee=0)

    def test_manual_close_belongs_to_opening_bot(self):
        rows=[self.deal(1,instant.MAGIC,0,0),self.deal(1,0,1,-3),
              self.deal(2,0,0,-8),self.deal(3,526041,0,2),self.deal(4,526042,0,4)]
        net,by_bot,markets=broker.demo_deal_totals(rows,1,12)
        self.assertEqual(net,-10)
        self.assertEqual(by_bot,{instant.MAGIC:-5,0:-9,526041:1,526042:3})
        self.assertEqual(markets[instant.MAGIC],{'XAUUSDm':-5})

    def test_prior_day_opener_only_provides_identity(self):
        early=self.deal(1,526041,0,200,1)
        exit=self.deal(1,0,1,-2)
        self.assertEqual(broker.demo_deal_totals([exit],5,15,lambda position:[early])[1],{526041:-3})
        self.assertEqual(broker.demo_deal_totals([early,exit],11,20)[1],{})
        with self.assertRaises(RuntimeError):
            broker.demo_deal_totals([exit],5,15)
        with self.assertRaises(RuntimeError):
            broker.demo_deal_totals([early,self.deal(1,0,0,0),exit],5,15)

    def test_separate_main_scalp_and_safety(self):
        status=dict(balance=970,equity=970)
        self.assertEqual(broker.demo_cash(status,-30,-1,1,1,5,0,0),9)
        with self.assertRaisesRegex(RuntimeError,'Bot daily'):
            broker.demo_cash(status,-30,-10,1,1,5,0,0)
        with self.assertRaisesRegex(RuntimeError,'Daily loss'):
            broker.demo_cash(status,-30,-1,1,1,5,20,0)

    def test_instant_side_reservations_and_cap(self):
        inputs=dict(balance=970,equity=970,realized=-30,bot_net=-1,
                    bot_reserved=2,reserved_risk=4,account_cap=5,account_daily_limit=1,
                    minimum=.01,maximum=10,step=.01,loss_per_lot=100,
                    market_totals={'XAUUSDm':-1},own_reserved=0)
        def size():
            return instant.size_result(inputs,1,daily_risk_percent=1,gold_share=50,symbol='XAUUSDm')
        r=size()
        self.assertEqual((r['bot_remaining'],r['account_remaining'],r['market_remaining']),(7,16,4))
        inputs['reserved_risk']=21
        self.assertTrue(size()['daily_exhausted'])
        self.assertEqual(size()['budget_scope'],'Account safety')
        inputs.update(reserved_risk=2,bot_net=-10,realized=30,balance=1030)
        self.assertTrue(size()['daily_exhausted'])
        self.assertEqual(size()['budget_scope'],'Instant')

    def test_only_verified_manual_exposure_can_coexist(self):
        m=FakeMT5()
        m.ACCOUNT_TRADE_MODE_DEMO=0
        m.ACCOUNT_MARGIN_MODE_RETAIL_HEDGING=2
        m.account.trade_mode=0
        m.account.margin_mode=2
        pair=(m.account.login,m.account.server)
        adapter=object.__new__(broker.MT5Broker)
        adapter.mt5=m
        adapter.symbol='XAUUSDm'
        pos=Row(symbol=adapter.symbol,ticket=2,magic=0,reason=1,type=0,identifier=2,
                volume=.1,price_open=100,price_current=100,sl=99)
        m.positions=[pos]
        self.assertTrue(adapter.occupied(pair))
        adapter.demo_cap=lambda account:3
        self.assertFalse(adapter.occupied(pair))
        pos.sl=0
        self.assertTrue(adapter.occupied(pair))
        pos.magic=instant.MAGIC
        self.assertTrue(adapter.occupied(pair))
        m.account.trade_mode=2
        with self.assertRaises(RuntimeError):
            adapter.occupied(pair)

    def test_opt_in_only_when_flat_and_account_matched(self):
        row=dict(captured_at=100,net=-30,owners=[0,0,-1,-29],balance=970)
        trades=dict(account=7,server='Demo',updated_at=100,hedging_demo=True,total_orders=0,total_positions=0,daily_realized=row)
        snap=dict(connection='connected',account=dict(account=7,server='Demo',connected=True,is_demo=True))
        state=dict(daily_limit=1)
        body=dict(account='Demo:7',previous=None,cap=5,confirm='DEMO-5')
        with patch.multiple(server,state=state,snapshot=snap,account_trades=trades,instant_demo_arm={},demo_arm={}), \
                patch.object(server.time,'time',return_value=101),patch.object(server,'write_state'):
            for invalid in (dict(account='Demo:8'),dict(cap=4),dict(confirm='')):
                with self.assertRaises(ValueError):server.set_demo_cap(dict(body,**invalid))
            with patch.dict(trades,hedging_demo=False),self.assertRaises(ValueError):server.set_demo_cap(body)
            with patch.dict(trades,total_positions=1),self.assertRaises(ValueError):server.set_demo_cap(body)
            with patch.dict(state,armed=True),self.assertRaises(ValueError):server.set_demo_cap(body)
            with patch.object(server,'write_state',side_effect=OSError),self.assertRaises(OSError):
                server.set_demo_cap(body)
            self.assertNotIn('demo_account_caps',state)
            server.set_demo_cap(body)
            self.assertIsNone(instant.demo_cap(state,(8,'Demo')))
            check=server.instant_daily_guard((7,'Demo'),dict(daily_risk_percent=1))
            self.assertEqual((check['remaining'],check['account_remaining']),(9,20))
            self.assertFalse(check['blocked'])
            server.set_demo_cap(dict(body,previous=5,cap=None,confirm='DEMO-0'))
            self.assertIsNone(instant.demo_cap(state,(7,'Demo')))
