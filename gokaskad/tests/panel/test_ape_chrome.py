"""Контекстная помощь в панели с заглушкой API, без сетевого доступа к видео."""

import functools
import os
import subprocess
import threading
import unittest

from tests.test_332f_give import HAS_NODE
from tests.test_333q_layout import ChromeServer, _Static, chrome_path

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
STATIC = os.path.join(ROOT, "lib", "kaskad", "panel", "static")
CHECK = os.path.join(ROOT, "tools", "k3_ape_check.mjs")


@unittest.skipUnless(HAS_NODE and chrome_path(), "нужны Node и Chrome")
class ApeChromeTest(unittest.TestCase):
    def test_context_catalog_and_playback(self):
        with ChromeServer(("127.0.0.1", 0), functools.partial(_Static, directory=STATIC)) as srv:
            threading.Thread(target=srv.serve_forever, daemon=True).start()
            try:
                r = subprocess.run(["node", CHECK, "http://127.0.0.1:%d" % srv.server_address[1], chrome_path()],
                                   capture_output=True, timeout=100)
            finally:
                srv.shutdown()
            self.assertEqual(r.returncode, 0, r.stderr.decode("utf-8", "replace")[-3000:])
