import unittest
from types import SimpleNamespace as R
from unittest.mock import Mock,patch
from instant_demo import run,manage,MAGIC,TAG,identity,budget,EntryWait

NOW=2000000000.
ACCOUNT=(123,'Exness-Demo')
class Fake:
    ACCOUNT_TRADE_MODE_DEMO=0
    ACCOUNT_MARGIN_MODE_RETAIL_HEDGING=2
    ORDER_TYPE_BUY=0
    ORDER_TYPE_SELL=1
    TRADE_ACTION_DEAL=1
    TRADE_ACTION_SLTP=6
    ORDER_FILLING_FOK=0
    ORDER_FILLING_IOC=1
    TRADE_RETCODE_DONE=10009
    def __init__(self):
        self.a=R(login=123,server='Exness-Demo',trade_mode=0,margin_mode=2,equity=100000,balance=100000)
        self.info=R(currency_base='XAU',currency_profit='USD',trade_tick_size=.01,digits=2,point=.01,
                    volume_min=.01,volume_step=.01,volume_max=1.,trade_stops_level=1,trade_freeze_level=1,filling_mode=1)
        self.tick=R(bid=2000.,ask=2000.01,time=NOW)
        self.btc_info=R(**vars(self.info));self.btc_info.currency_base="BTC"
        self.btc_tick=R(bid=30000.,ask=30000.01,time=NOW)
        self.positions=[];self.orders=[];self.sent=[]
        self.fail=False
    def account_info(self):return self.a
    def symbol_info(self,s):return self.btc_info if s=="BTCUSDm" else self.info
    def symbol_info_tick(self,s):return self.btc_tick if s=="BTCUSDm" else self.tick
    def positions_get(self,**kw):return tuple(p for p in self.positions if not kw.get("symbol") or p.symbol==kw["symbol"])
    def orders_get(self,**kw):return tuple(p for p in self.orders if not kw.get("symbol") or p.symbol==kw["symbol"])
    def order_calc_profit(self,side,s,volume,price,stop):return -abs(price-stop)*100*volume
    def order_check(self,r):return R(retcode=0)
    def order_send(self,r):
        self.sent.append(dict(r))
        if self.fail:return None
        ticket=100+len(self.sent)
        if r['action']==self.TRADE_ACTION_SLTP:
            p=next(p for p in self.positions if p.ticket==r['position'])
            p.sl=r['sl']
        elif 'position' in r:
            self.positions=[p for p in self.positions if p.ticket!=r['position']]
        else:
            self.positions.append(R(symbol=r["symbol"],ticket=ticket,magic=r['magic'],comment=r['comment'],sl=r['sl'],tp=r['tp'],
                volume=r['volume'],price_open=r['price'],time=NOW,type=r['type']))
        return R(retcode=self.TRADE_RETCODE_DONE,order=ticket,deal=ticket)
class Adapter:
    symbol='XAUUSDm'
    def __init__(self):self.mt5=Fake()
    def day_net(self):return 0.
    def check_demo(self,account):
        a=self.mt5.a
        if a.trade_mode!=0 or (a.login,a.server)!=account:raise RuntimeError("Not matching demo")
class Tests(unittest.TestCase):
    def setUp(self):
        self.clock=patch('time.time',return_value=NOW)
        self.clock.start();self.addCleanup(self.clock.stop)
        self.a=Adapter();self.m=self.a.mt5;self.state={};self.save=Mock();self.log=Mock()
        self.c=dict(symbol="XAUUSDm",account=identity(ACCOUNT),stamp=NOW,direction=1,price=2000.01,distance=1.)
    def run_group(self,n=3):
        return run(self.a,ACCOUNT,self.c,NOW-1,n,self.state,self.save,self.log)
    def test_broker_python_package_missing_symbol_flags(self):
        self.assertFalse(hasattr(self.m,'SYMBOL_FILLING_FOK'))
        self.assertFalse(hasattr(self.m,'SYMBOL_FILLING_IOC'))
        self.m.info.filling_mode=2
        self.assertIn("3 individual",self.run_group())
        self.assertTrue(all(r['type_filling']==self.m.ORDER_FILLING_IOC for r in self.m.sent))
    def test_fok_is_preferred_when_both_allowed(self):
        self.m.info.filling_mode=3
        self.run_group(1)
        self.assertEqual(self.m.sent[0]['type_filling'],self.m.ORDER_FILLING_FOK)
    def test_unsupported_filling_never_sends(self):
        self.m.info.filling_mode=4
        with self.assertRaisesRegex(RuntimeError,'fill policy'):self.run_group()
        self.assertFalse(self.m.sent)
    def test_individual_protected_orders(self):
        self.assertIn("3 individual",self.run_group())
        self.assertEqual(len(self.m.positions),3)
        self.assertEqual(len({p.ticket for p in self.m.positions}),3)
        self.assertTrue(all(p.magic==MAGIC and p.sl<2000. and p.tp>2000.01 for p in self.m.positions))
        self.assertLessEqual(sum(p.volume for p in self.m.positions),.1)
        self.run_group();self.assertEqual(len(self.m.sent),3)
    def test_live_account_rejected(self):
        self.m.a.trade_mode=2
        with self.assertRaises(RuntimeError):self.run_group()
        self.assertFalse(self.m.sent)
    def test_netting_rejected(self):
        self.m.a.margin_mode=0
        with self.assertRaises(RuntimeError):self.run_group()
        self.assertFalse(self.m.sent)
    def test_switch_after_reservation(self):
        self.save.side_effect=lambda:setattr(self.m.a,'trade_mode',2)
        with self.assertRaises(RuntimeError):self.run_group()
        self.assertFalse(self.m.sent)
    def test_existing_manual_position_blocks(self):
        self.m.positions=[R(symbol="XAUUSDm",ticket=1,magic=0,comment='manual')]
        self.assertIn("existing",self.run_group())
        self.assertFalse(self.m.sent)
    def test_stale_and_spread(self):
        self.c['stamp']=NOW-30
        self.assertIn('fresh',self.run_group())
        self.c['stamp']=NOW
        self.m.tick.ask=2000.5
        with self.assertRaises(RuntimeError):self.run_group()
        self.assertFalse(self.m.sent)
    def test_ambiguous_submit_blocks_retries(self):
        self.m.fail=True
        with self.assertRaises(RuntimeError):self.run_group()
        self.assertEqual(len(self.m.sent),1)
        with self.assertRaises(RuntimeError):self.run_group()
        self.assertEqual(len(self.m.sent),1)
    def test_limited_minimum_lot(self):
        self.m.a.equity=5.
        self.assertIn('minimum lot',self.run_group())
        self.assertFalse(self.m.sent)
    def test_rate_reserves_entire_group(self):
        self.state={'instant_demo_ledger':{identity(ACCOUNT):{'groups':[dict(time=NOW-10,stamp=NOW-10,count=10,status='complete')],'exits':{},'last_flat':0}}}
        self.assertIn('limit',self.run_group())
        self.assertFalse(self.m.sent)
    def test_unknown_matching_magic_ticket_is_not_managed(self):
        self.run_group(1)
        self.m.positions.append(R(symbol="XAUUSDm",ticket=500,magic=MAGIC,comment=TAG,time=NOW-100))
        self.m.tick.time=NOW+91
        with self.assertRaises(RuntimeError):manage(self.a,ACCOUNT,self.state,self.save,self.log,NOW+91)
        self.assertEqual(len(self.m.sent),1)
    def test_timed_exit_only_owned_positions(self):
        self.run_group(2)
        self.m.positions.append(R(symbol="XAUUSDm",ticket=1,magic=0,comment='manual',time=NOW-100))
        self.m.tick.time=NOW+91
        manage(self.a,ACCOUNT,self.state,self.save,self.log,NOW+91)
        self.assertEqual([p.ticket for p in self.m.positions],[1])
        self.assertEqual(len(self.m.sent),4)
    def test_trailing_tightens_only_owned(self):
        self.run_group(1)
        old=self.m.positions[0].sl
        self.m.tick.bid=2000.30
        self.m.tick.ask=2000.31
        manage(self.a,ACCOUNT,self.state,self.save,self.log,NOW)
        self.assertGreater(self.m.positions[0].sl,old)
    def test_wrong_candidate_account(self):
        self.c['account']='different'
        self.assertIn('matching',self.run_group())
        self.assertFalse(self.m.sent)
    def btc(self):
        adapter=Adapter();adapter.mt5=self.m;adapter.symbol="BTCUSDm"
        candidate=dict(self.c,symbol="BTCUSDm",price=30000.01)
        return adapter,candidate
    def test_market_move_is_a_wait_without_submission(self):
        self.m.tick.bid=2000.2
        self.m.tick.ask=2000.21
        with self.assertRaises(EntryWait):self.run_group()
        self.assertFalse(self.m.sent)
        self.assertFalse(self.state["instant_demo_ledger"][identity(ACCOUNT)]["groups"])
    def test_preflight_price_off_is_wait_not_an_order_attempt(self):
        self.m.TRADE_RETCODE_PRICE_OFF=10021
        self.m.order_check=lambda req:R(retcode=10021)
        with self.assertRaises(EntryWait):self.run_group()
        self.assertFalse(self.m.sent)
    def test_wait_after_reservation_is_reconciled_without_submission(self):
        def move_after_reservation():
            self.m.tick.bid=2000.5
            self.m.tick.ask=2000.51
        self.save.side_effect=move_after_reservation
        with self.assertRaises(EntryWait):self.run_group()
        self.assertFalse(self.m.sent)
        g=self.state["instant_demo_ledger"][identity(ACCOUNT)]["groups"][0]
        self.assertEqual(g["status"],"complete")
        self.assertFalse(g["outstanding"])
        self.assertEqual((g["sent"],g["count"]),(0,3))
        self.assertEqual(budget(self.state["instant_demo_ledger"][identity(ACCOUNT)],NOW)[0],3)
    def test_partial_protected_group_on_market_move_does_not_retry(self):
        original=self.m.order_send
        def move_after_first(request):
            result=original(request)
            self.m.tick.bid=2000.5
            self.m.tick.ask=2000.51
            return result
        self.m.order_send=move_after_first
        self.assertIn("1/3 protected",self.run_group())
        self.assertEqual(len(self.m.sent),1)
        g=self.state["instant_demo_ledger"][identity(ACCOUNT)]["groups"][0]
        self.assertEqual(g["status"],"complete")
        self.assertTrue(g["outstanding"])
        self.assertEqual((g["sent"],len(g["tickets"]),g["count"]),(1,1,3))
        self.assertTrue(g["entry_wait"])
        self.assertIn("existing",self.run_group())
        self.assertEqual(len(self.m.sent),1)
    def test_btc_protected_group(self):
        a,c=self.btc()
        self.assertIn("BTCUSDm",run(a,ACCOUNT,c,NOW-1,3,self.state,self.save,self.log))
        self.assertTrue(all(p.symbol=="BTCUSDm" and p.sl<30000 and p.tp>30000.01 for p in self.m.positions))
        self.assertEqual(self.state["instant_demo_ledger"][identity(ACCOUNT)]["groups"][0]["symbol"],"BTCUSDm")
        self.assertIn("existing",self.run_group())
    def test_gold_blocks_btc_and_wrong_symbol_rejected(self):
        a,c=self.btc()
        self.assertIn("matching",run(a,ACCOUNT,self.c,NOW-1,3,self.state,self.save,self.log))
        self.run_group()
        self.assertIn("existing",run(a,ACCOUNT,c,NOW-1,3,self.state,self.save,self.log))
        self.assertEqual(len(self.m.sent),3)
    def test_shared_attempt_limit(self):
        a,c=self.btc()
        self.state={"instant_demo_ledger":{identity(ACCOUNT):{"groups":[dict(symbol="XAUUSDm",time=NOW-10,stamp=NOW-10,count=10,status="complete")],"exits":{},"last_flat":0}}}
        self.assertIn("limit",run(a,ACCOUNT,c,NOW-1,3,self.state,self.save,self.log))
        self.assertFalse(self.m.sent)
    def test_btc_management_does_not_clear_gold(self):
        self.run_group(1)
        a,c=self.btc()
        manage(a,ACCOUNT,self.state,self.save,self.log,NOW)
        self.assertTrue(self.state["instant_demo_ledger"][identity(ACCOUNT)]["groups"][0]["outstanding"])
    def test_btc_timed_exit_only_btc(self):
        a,c=self.btc()
        run(a,ACCOUNT,c,NOW-1,1,self.state,self.save,self.log)
        self.m.positions.append(R(symbol="XAUUSDm",ticket=1,magic=0,comment="manual"))
        self.m.btc_tick.time=NOW+91
        manage(a,ACCOUNT,self.state,self.save,self.log,NOW+91)
        self.assertEqual([p.ticket for p in self.m.positions],[1])
        self.assertEqual(self.m.sent[-1]["symbol"],"BTCUSDm")
    def test_wrong_btc_contract_rejected(self):
        a,c=self.btc()
        self.m.btc_info.currency_base="XAU"
        with self.assertRaises(RuntimeError):run(a,ACCOUNT,c,NOW-1,3,self.state,self.save,self.log)
        self.assertFalse(self.m.sent)
if __name__=='__main__':unittest.main()
