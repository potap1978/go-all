"""Диктовка в браузере с тестовым аудиосигналом и заглушкой API."""

import functools
import os
import subprocess
import threading
import unittest

from kaskad.panel import miniapp
from kaskad.panel.routes import Request
from tests.test_332f_give import HAS_NODE
from tests.test_333q_layout import ChromeServer, _Static, chrome_path

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
STATIC = os.path.join(ROOT, "lib", "kaskad", "panel", "static")
CHECK = os.path.join(ROOT, "tools", "k3_dictation_check.mjs")


@unittest.skipUnless(HAS_NODE, "нужен Node")
class DictationFramesTest(unittest.TestCase):
    def test_live_chunks_budget_and_native_speech(self):
        subprocess.run(["node", os.path.join(os.path.dirname(__file__), "dictation_frames.mjs")],
                       check=True, timeout=20)


class _ChatAssets(_Static):
    def do_GET(self):
        path = self.path.split("?", 1)[0]
        if not path.startswith("/p/k3-ai/"):
            return super().do_GET()
        response = miniapp.mini_asset(Request("GET", path))
        self.send_response(response.status)
        for name, value in response.headers.items():
            if isinstance(value, str):
                self.send_header(name, value)
        self.send_header("Content-Length", str(len(response.body)))
        self.end_headers()
        self.wfile.write(response.body)


@unittest.skipUnless(HAS_NODE and chrome_path(), "нужны Node и Chrome")
class DictationChromeTest(unittest.TestCase):
    def test_preview_review_send_and_cancel(self):
        with ChromeServer(("127.0.0.1", 0), functools.partial(_ChatAssets, directory=STATIC)) as srv:
            threading.Thread(target=srv.serve_forever, daemon=True).start()
            try:
                r = subprocess.run(["node", CHECK, "http://127.0.0.1:%d" % srv.server_address[1], chrome_path()],
                                   capture_output=True, timeout=100)
            finally:
                srv.shutdown()
            self.assertEqual(r.returncode, 0, r.stderr.decode("utf-8", "replace")[-3000:])
