"""Browser → real panel routes → synthetic node. Run with Playwright for Node in NODE_PATH."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import unittest
from unittest import mock

from tests.panel.panelcase import PanelCase
from tests.panel.test_proxy_import import book
from tests.test_333q_layout import chrome_path


class ProxyBrowserTest(PanelCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.check = Path(__file__).with_name("proxy_ui.cjs")
        if not chrome_path() or not shutil.which("node") or subprocess.run(
                ["node", "-e", "require.resolve('playwright')"], cwd=cls.check.parent, stderr=subprocess.DEVNULL).returncode:
            raise unittest.SkipTest("Set K3_CHROME and install Playwright for Node to run the proxy browser test")

    def exercise(self, lang, width):
        with mock.patch.dict(os.environ, {"KASKAD_LANG": lang}):
            self.gateway()
            proc = subprocess.run(["node", str(self.check), str(self.port), chrome_path(), lang, str(width)],
                                  input=json.dumps(book()), capture_output=True, text=True, timeout=90)
            self.assertEqual(proc.returncode, 0, proc.stderr[-1600:])
            self.assertEqual(proc.stdout.strip(), "OK")

    def test_desktop(self):
        self.exercise("ru", 1440)

    def test_phone(self):
        self.exercise("en", 360)
