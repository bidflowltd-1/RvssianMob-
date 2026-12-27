import os
import json
import tempfile
from types import SimpleNamespace
from pathlib import Path
from unittest import TestCase
from unittest.mock import Mock,patch
import terminal_guard as tg

class AttachmentTests(TestCase):
    def setUp(self):
        self.terminal=Path(__file__).resolve()
        self.api=Mock()
        self.handle=tg.Attachment()
        self.patch=patch.dict(os.environ,{},clear=True)
        self.patch.start()
        self.addCleanup(self.patch.stop)

    def test_missing_never_initializes(self):
        with patch.object(tg,"terminals",return_value={}):
            with self.assertRaises(RuntimeError):self.handle.connect(self.api)
        self.api.initialize.assert_not_called()

    def test_ambiguous_and_wrong_terminal(self):
        paths={120:self.terminal,121:Path("other")}
        with self.assertRaises(RuntimeError):tg.choose(paths)
        with self.assertRaises(RuntimeError):tg.choose(paths,"missing")
        self.assertEqual(tg.choose(paths,self.terminal),(120,self.terminal))

    def test_exit_between_checks(self):
        with patch.object(tg,"terminals",side_effect=[{1:self.terminal},{}]):
            with self.assertRaises(RuntimeError):self.handle.connect(self.api)
        self.api.initialize.assert_not_called()

    def test_pinned_pid_mismatch(self):
        os.environ["AURUM_MT5_PID"]="3"
        with patch.object(tg,"terminals",return_value={1:self.terminal}):
            with self.assertRaises(RuntimeError):self.handle.connect(self.api)
        self.api.initialize.assert_not_called()

    def test_worker_will_not_switch_terminals(self):
        with patch.object(tg,"terminals",return_value={1:self.terminal}):
            self.assertTrue(self.handle.connect(self.api))
        with patch.object(tg,"terminals",return_value={2:self.terminal}):
            with self.assertRaises(RuntimeError):self.handle.connect(self.api)
        self.api.initialize.assert_called_once_with(str(self.terminal),timeout=5000)

    def test_failed_link_backs_off(self):
        self.api.initialize.return_value=False
        with patch.object(tg,"terminals",return_value={1:self.terminal}):
            self.assertFalse(self.handle.connect(self.api))
            with self.assertRaises(RuntimeError):self.handle.connect(self.api)
        self.assertEqual(self.api.initialize.call_count,1)


class RecoveryTests(TestCase):
    setUp = AttachmentTests.setUp
    def enable_recovery(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.identity = Path(folder.name)/"identity.json"
        os.environ.update(AURUM_MT5_PATH=str(self.terminal), AURUM_MT5_PID="1",
                          AURUM_MT5_RECOVERY_IDENTITY=str(self.identity))
        self.api.account_info.return_value = SimpleNamespace(
            login=123, server="Exness-test", trade_mode=0, margin_mode=2)
        self.api.terminal_info.return_value = SimpleNamespace(connected=True)
        self.running = {1:self.terminal}
        a=patch.object(tg,"terminals",side_effect=lambda:dict(self.running))
        b=patch.object(tg,"process_running",side_effect=lambda pid:pid in self.running)
        a.start(); b.start()
        self.addCleanup(a.stop); self.addCleanup(b.stop)

    def test_same_path_same_account_recovers_all_processes(self):
        self.enable_recovery()
        reader=tg.Attachment()
        self.assertTrue(reader.connect(self.api))
        self.assertFalse(self.identity.exists())  # read-only workers cannot establish binding
        self.assertTrue(self.handle.connect(self.api,register=True))
        self.assertEqual(json.loads(self.identity.read_text()),[123,"Exness-test",0,2])
        self.running={2:self.terminal}
        with self.assertRaisesRegex(RuntimeError,"process stopped"):
            self.handle.verify_current(self.api.account_info(),self.api.terminal_info())
        self.assertTrue(self.handle.connect(self.api,register=True))
        self.assertTrue(reader.connect(self.api))
        self.assertEqual(self.handle.session[0],2)
        self.assertEqual(reader.session[0],2)
        # A supervised replacement reader inherits the same identity file.
        self.assertTrue(tg.Attachment().connect(self.api))
        self.handle.verify_current(self.api.account_info(),self.api.terminal_info())

    def test_changed_account_or_mode_rejects_recovery(self):
        for field,value in (("login",456),("server","other"),("trade_mode",2),("margin_mode",0)):
            with self.subTest(field=field):
                self.handle=tg.Attachment()
                self.enable_recovery()
                self.assertTrue(self.handle.connect(self.api,register=True))
                self.running={2:self.terminal}
                setattr(self.api.account_info.return_value,field,value)
                with self.assertRaisesRegex(RuntimeError,"account changed"):
                    self.handle.connect(self.api,register=True)
                self.api.shutdown.assert_called()
                self.assertEqual(self.handle.session[0],1)
                self.assertEqual(json.loads(self.identity.read_text()),[123,"Exness-test",0,2])

    def test_pid_changed_before_original_verified_never_initializes(self):
        self.enable_recovery()
        self.running={2:self.terminal}
        with self.assertRaisesRegex(RuntimeError,"MT5 changed"):
            self.handle.connect(self.api,register=True)
        self.api.initialize.assert_not_called()

    def test_closed_or_other_terminal_never_initializes(self):
        self.enable_recovery()
        self.assertTrue(self.handle.connect(self.api,register=True))
        self.api.initialize.reset_mock()
        for paths in ({},{2:Path("other.exe")},{2:self.terminal,3:self.terminal}):
            self.running=paths
            with self.assertRaises(RuntimeError):
                self.handle.connect(self.api,register=True)
        self.api.initialize.assert_not_called()

    def test_disconnect_and_recover_same_process(self):
        self.enable_recovery()
        self.assertTrue(self.handle.connect(self.api,register=True))
        self.api.terminal_info.return_value.connected=False
        with self.assertRaisesRegex(RuntimeError,"disconnected"):
            self.handle.verify_current(self.api.account_info(),self.api.terminal_info())
        self.api.terminal_info.return_value.connected=True
        self.assertTrue(self.handle.connect(self.api,register=True))

    def test_same_process_account_switch_is_blocked(self):
        self.enable_recovery()
        self.assertTrue(self.handle.connect(self.api,register=True))
        self.api.account_info.return_value.login=999
        with self.assertRaisesRegex(RuntimeError,"account changed"):
            self.handle.verify_current(self.api.account_info(),self.api.terminal_info())

    def test_bad_recovery_file_fails_closed(self):
        self.enable_recovery()
        self.identity.write_text("not json")
        with self.assertRaisesRegex(RuntimeError,"identity cannot be read"):
            self.handle.connect(self.api,register=True)
        self.api.initialize.assert_not_called()

    def test_broker_worker_disarms_without_erasing_unreconciled_ledger(self):
        import server
        from threading import Event
        from copy import deepcopy
        stop=Event()
        ledger={"Exness-test:123":{"groups":[{"outstanding":[12345]}]}}
        state={**server.DEFAULT,"armed":True,"live":True,"instant_demo_ledger":deepcopy(ledger)}
        broker=Mock()
        broker.status.side_effect=RuntimeError("MT5 process stopped; waiting to reconnect to the same terminal.")
        with patch.multiple(server,broker=broker,state=state,snapshot={},
                 demo_arm={"account":"demo"},instant_demo_arm={"account":"demo"},
                 instant_demo_status={"open":1},market_reports={},account_trades={},
                 live_feed=None,history_status={},training_status={"status":"waiting"},
                 signal_journal=Mock()), patch.object(server,"write_state"), patch.object(server,"log"), \
                 patch.object(server.time,"sleep",side_effect=lambda _:stop.set()):
            server.worker("XAUUSDm",stop=stop)
            self.assertFalse(server.state["armed"])
            self.assertFalse(server.state["live"])
            self.assertFalse(server.demo_arm)
            self.assertFalse(server.instant_demo_arm)
            self.assertEqual(server.snapshot["connection"],"error")
            self.assertEqual(server.state["instant_demo_ledger"],ledger)
            broker.close.assert_called_once()
            server.signal_journal.disarm.assert_called_once()
