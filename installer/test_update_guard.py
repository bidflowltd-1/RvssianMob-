import unittest
from types import SimpleNamespace
from update_guard import blocker

class UpdateGuardTests(unittest.TestCase):
    def setUp(self):
        self.now = 100
        identity = dict(account=123, server="demo")
        self.feed = dict(identity, reader_running=True, stale=False, positions=[])
        self.server = SimpleNamespace(state={}, demo_arm={}, member_lease={},
            training_status={"status":"completed"}, snapshot=dict(connection="connected", account=dict(identity,connected=True)),
            live_feed=SimpleNamespace(read=lambda:self.feed), account_trades=dict(identity, updated_at=98,
                positions=[],orders=[],total_positions=0,total_orders=0))
    def test_safe(self):
        self.assertIsNone(blocker(self.server,self.now))

    def test_persisted_demo_approvals_allow_only_verified_flat_update(self):
        self.server.instant_demo_arm=dict(account=(123,'demo'),persistent=True)
        self.assertIsNotNone(blocker(self.server,self.now))
        self.server.snapshot['account'].update(is_demo=True,trade_allowed=True)
        self.assertIsNone(blocker(self.server,self.now))
        self.server.instant_demo_arm['resume_pending']=True
        self.assertIsNotNone(blocker(self.server,self.now))
        self.server.instant_demo_arm.pop('resume_pending')
        for group in [dict(outstanding=True),dict(pending_send={'child':1}),dict(status='awaiting_confirmation')]:
            self.server.state['instant_demo_ledger']={'demo:123':dict(groups=[group])}
            self.assertIsNotNone(blocker(self.server,self.now))
    def test_armed(self):
        for key in ("armed","live"):
            self.server.state[key]=True
            self.assertIsNotNone(blocker(self.server,self.now))
            self.server.state.clear()
    def test_orders(self):
        self.server.account_trades["total_orders"]=1
        self.assertIsNotNone(blocker(self.server,self.now))
    def test_stale(self):
        self.feed["stale"]=True
        self.assertIsNotNone(blocker(self.server,self.now))
    def test_missing_connection(self):
        self.server.snapshot["connection"]="disconnected"
        self.assertIsNotNone(blocker(self.server,self.now))
    def test_open_research(self):
        self.server.instant_observer=SimpleNamespace(read=lambda:dict(enabled=False,batch={"id":1}))
        self.assertIsNotNone(blocker(self.server,self.now))
    def test_other_symbol(self):
        self.server.account_trades["total_positions"]=1
        self.assertIsNotNone(blocker(self.server,self.now))
    def test_account_changed(self):
        self.feed["account"]=456
        self.assertIsNotNone(blocker(self.server,self.now))
    def test_training(self):
        self.server.training_status["status"]="running"
        self.assertIsNotNone(blocker(self.server,self.now))

    def test_instant_demo_arm_and_unreconciled_batch(self):
        self.server.instant_demo_arm={'account': (123,'demo')}
        self.assertIsNotNone(blocker(self.server,self.now))
        self.server.instant_demo_arm={}
        self.server.state['instant_demo_ledger']={'demo:123':{'groups':[{'outstanding':True}]}}
        self.assertIsNotNone(blocker(self.server,self.now))
        self.server.state['instant_demo_ledger']['demo:123']['groups'][0]['outstanding']=False
        self.assertIsNone(blocker(self.server,self.now))
