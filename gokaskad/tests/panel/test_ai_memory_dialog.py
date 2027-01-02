"""Keyboard containment and focus restoration in the memory inspector on the local panel mock."""
import functools
import subprocess
import threading
import unittest
from pathlib import Path

from tests.test_332f_give import HAS_NODE
from tests.test_333q_layout import ChromeServer, STATIC, _Static, chrome_path


@unittest.skipUnless(HAS_NODE and chrome_path(), "Node and Chrome required")
class MemoryDialogChromeTest(unittest.TestCase):
    def test_memory_keyboard_focus_survives_status_refreshes(self):
        check = Path(__file__).with_name("ai_memory_dialog.mjs")
        with ChromeServer(("127.0.0.1", 0), functools.partial(_Static, directory=STATIC)) as srv:
            threading.Thread(target=srv.serve_forever, daemon=True).start()
            try:
                result = subprocess.run(["node", str(check), "http://127.0.0.1:%d" % srv.server_port, chrome_path()],
                                        capture_output=True, timeout=90)
            finally:
                srv.shutdown()
        self.assertEqual(result.returncode, 0, result.stderr.decode("utf-8", "replace")[-3000:])
