import os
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

