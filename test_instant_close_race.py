"""Order-management races on a hedging demo account."""
import unittest
from types import SimpleNamespace as Row
import test_instant_batch_confirmation as batches
from test_instant_demo import NOW, ACCOUNT, MAGIC
import server

class CloseRace(unittest.TestCase):
    setUp=batches.BatchTests.setUp
    both=batches.BatchTests.both
    candidate=batches.BatchTests.candidate
    cycle=batches.BatchTests.cycle

    def bitcoin(self):
        self.arm['count']=1
        m=self.both(NOW)
        del self.observer.read.return_value['candidates']['XAUUSDm']
        self.cycle(NOW)
        self.assertEqual([p.symbol for p in m.positions],['BTCUSDm'])
        return m

    def close(self,m):
        p=m.positions.pop()
        m.deals.append(Row(ticket=222,order=222,position_id=p.identifier,symbol=p.symbol,
                           magic=MAGIC,entry=1,volume=p.volume,type=1,price=p.tp))

    def assert_gold(self,m):
        self.assertTrue(self.arm,server.instant_demo_status)
        self.assertEqual([p.symbol for p in m.positions],['XAUUSDm'])
        self.assertEqual(len(m.sent),2)
        self.assertEqual(server.instant_status()['batch_markets']['BTCUSDm']['phase'],'awaiting_approval')

    def test_regular_close(self):
        m=self.bitcoin()
        self.close(m)
        self.both(NOW+1)
        self.cycle(NOW+1)
        self.assert_gold(m)

    def test_close_during_trail_preflight(self):
        m=self.bitcoin()
        self.both(NOW+1)
        m.btc_tick.bid+=.3
        m.btc_tick.ask+=.3
        def check(request):
            if request.get('position'):self.close(m)
            return Row(retcode=0)
        m.order_check=check
        self.cycle(NOW+1)
        self.assert_gold(m)

    def test_close_during_timeout_send(self):
        m=self.bitcoin()
        self.both(NOW+91)
        send=m.order_send
        m.TRADE_RETCODE_POSITION_CLOSED=10036
        def race(request):
            if request.get('position'):
                self.close(m)
                return Row(retcode=m.TRADE_RETCODE_POSITION_CLOSED,deal=0)
            return send(request)
        m.order_send=race
        self.cycle(NOW+91)
        self.assert_gold(m)

    def delayed(self):
        m=self.bitcoin()
        self.both(NOW+91)
        def check(request):
            if request.get('position'):
                self.close(m)
                self.exit=m.deals.pop()
                return Row(retcode=10036)
            return Row(retcode=0)
        m.order_check=check
        self.cycle(NOW+91)
        self.assertTrue(self.arm)
        self.assertEqual(server.instant_status()['closing_markets'],['BTCUSDm'])
        self.assertEqual(len(m.sent),1)
        return m

    def test_history_lag_keeps_approvals_and_does_not_replay_old_signal(self):
        self.arm['permissions']['BTCUSDm']['remaining']=5
        m=self.delayed()
        self.cycle(NOW+92)
        self.assertEqual(self.arm['permissions']['BTCUSDm']['remaining'],4)
        self.assertEqual(self.arm['permissions']['XAUUSDm']['remaining'],1)
        m.deals.append(self.exit)
        self.cycle(NOW+96)
        self.assertEqual(len(m.sent),1)
        self.both(NOW+97)
        self.cycle(NOW+97)
        self.assertEqual([p.symbol for p in m.positions],['XAUUSDm'])
        self.assertEqual(self.arm['permissions']['BTCUSDm']['remaining'],4)

    def test_partial_exit_never_proves_flat(self):
        m=self.delayed()
        self.exit.volume/=2
        m.deals.append(self.exit)
        self.cycle(NOW+92)
        self.assertTrue(self.arm)
        self.cycle(NOW+212)
        self.assertFalse(self.arm)
        self.assertIn('closure unverified',server.instant_demo_status['stop_reason'])
        self.assertEqual(len(m.sent),1)

    def test_ambiguous_send_still_disarms(self):
        m=self.bitcoin()
        self.both(NOW+91)
        m.order_send=lambda request:None
        self.cycle(NOW+91)
        self.assertFalse(self.arm)
        self.assertIn('uncertain',server.instant_demo_status['stop_reason'])

    def test_unrelated_inventory_change_still_disarms(self):
        m=self.bitcoin()
        self.both(NOW+91)
        def check(request):
            m.positions[0].magic=0
            return Row(retcode=0)
        m.order_check=check
        self.cycle(NOW+91)
        self.assertFalse(self.arm)
        self.assertEqual(len(m.sent),1)

    def test_multiple_bitcoin_children_close_while_managing(self):
        m=self.both(NOW)
        del self.observer.read.return_value['candidates']['XAUUSDm']
        self.cycle(NOW)
        self.both(NOW+91)
        def check(request):
            if request.get('position'):
                if m.positions and m.positions[-1].symbol=='BTCUSDm':
                    self.close(m)
                    self.close(m)
                return Row(retcode=10036)
            return Row(retcode=0)
        m.order_check=check
        self.cycle(NOW+91)
        self.assertTrue(self.arm)
        self.assertEqual([p.symbol for p in m.positions],['XAUUSDm']*2)
        self.assertEqual(server.instant_status()['closing_markets'],[])
