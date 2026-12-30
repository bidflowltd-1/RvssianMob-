import unittest
from unittest.mock import patch
import server


class DemoHistoryTests(unittest.TestCase):
    def setUp(self):
        self.a=dict(account=7,server='Demo',connected=True,is_demo=True)
        self.state=dict(armed=True,instant_demo_ledger={'keep':1})
        for p in (patch.object(server,'state',self.state),
                  patch.object(server,'snapshot',dict(account=self.a,connection='connected')),
                  patch.object(server,'account_trades',dict(account=7,server='Demo',updated_at=100)),
                  patch.object(server.time,'time',return_value=101)):
            p.start()
            self.addCleanup(p.stop)
        self.body=dict(account='Demo:7',source='Aurum Scalp',starts={},action='reset')

    @patch.object(server,'write_state')
    def test_restore_and_scope(self,save):
        server.update_demo_history(self.body)
        starts=self.state['demo_review_starts']['Demo:7']
        self.assertEqual(starts,{'Aurum Scalp':101000})
        with self.assertRaises(ValueError):
            server.update_demo_history(self.body)
        server.update_demo_history(dict(self.body,starts=starts,action='restore'))
        self.assertEqual(self.state['demo_review_starts']['Demo:7'],{})
        server.update_demo_history(dict(self.body,source='all'))
        self.assertEqual(set(self.state['demo_review_starts']['Demo:7']),set(server.BOT_SOURCES))
        self.assertTrue(self.state['armed'])
        self.assertEqual(self.state['instant_demo_ledger'],{'keep':1})
        self.assertEqual(save.call_count,3)

    def test_reject_invalid_and_rollback(self):
        for change in [dict(source='Manual'),dict(account='Demo:8'),dict(action='delete')]:
            with self.assertRaises(ValueError):
                server.update_demo_history(dict(self.body,**change))
        with patch.object(server,'write_state',side_effect=OSError),self.assertRaises(OSError):
            server.update_demo_history(self.body)
        self.assertNotIn('demo_review_starts',self.state)
        self.a['is_demo']=False
        with self.assertRaises(ValueError):
            server.update_demo_history(self.body)

    def test_full_review(self):
        context=dict(starts={'Aurum Main':1000})
        rows=[('Aurum Main','BTCUSDm',1000,-1),('Manual','BTCUSDm',2000,9)]
        rows+=[('Aurum Main','XAUUSDm',1001,2)]*501
        result=server.demo_history_summary(context,rows)['results']
        self.assertEqual(result,{'Aurum Main':{'XAUUSDm':dict(count=501,wins=501,losses=0,net=1002)}})
