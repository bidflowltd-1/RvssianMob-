"""Desktop installer must ship timezone data with the packaged Windows runtime."""
import importlib.util
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent
INSTALLER = ROOT / 'installer' / 'build_installer.py'


class DesktopRuntimePackageTests(unittest.TestCase):
    def test_installer_copies_tzdata_into_the_runtime(self):
        if not INSTALLER.exists():
            self.skipTest('installer sources are not part of the packaged app')
        spec = importlib.util.spec_from_file_location('build_installer', INSTALLER)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        self.assertIn('tzdata', module.RUNTIME_PACKAGES)
        self.assertIn('MetaTrader5', module.RUNTIME_PACKAGES)
        self.assertIn('numpy', module.RUNTIME_PACKAGES)
