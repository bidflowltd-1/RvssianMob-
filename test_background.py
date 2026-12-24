"""Check windowless startup logging without opening MT5 or changing Windows startup."""
import os
from pathlib import Path
import runpy
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch


class BackgroundTests(unittest.TestCase):
    def run_launcher(self,folder,callback):
        namespace=runpy.run_path(str(Path(__file__).with_name('run_background.pyw')))
        main=namespace['main']
        main.__globals__['__file__']=str(Path(folder)/'run_background.pyw')
        with patch.dict(sys.modules,{'server':SimpleNamespace(main=callback)}),\
             patch.dict(os.environ,{},clear=False),patch('os.chdir') as change_directory:
            main()
            change_directory.assert_called_once_with(Path(folder).resolve())

    def test_background_mode_and_output_are_captured(self):
        original=sys.stdout,sys.stderr
        def app():
            self.assertEqual(os.environ['AURUM_BACKGROUND'],'1')
            print('Background application started')
        with tempfile.TemporaryDirectory() as folder:
            self.run_launcher(folder,app)
            self.assertIn('Background application started',(Path(folder)/'private/background.log').read_text())
        self.assertEqual((sys.stdout,sys.stderr),original)

    def test_startup_errors_are_logged_and_not_swallowed(self):
        original=sys.stdout,sys.stderr
        def failed():
            raise RuntimeError('Test startup failure')
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaisesRegex(RuntimeError,'Test startup failure'):
                self.run_launcher(folder,failed)
            self.assertIn('Test startup failure',(Path(folder)/'private/background.log').read_text())
        self.assertEqual((sys.stdout,sys.stderr),original)


if __name__=='__main__':
    unittest.main()
