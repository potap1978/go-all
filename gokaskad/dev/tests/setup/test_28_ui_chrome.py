"""3.3.7.28 headless Chrome regression tests for Quick Start wizard & web panel UI:
- UI-1: re-running Quick Start advances cleanly on «Дальше» even when all later stages are already marked done/skipped;
- UI-3: choosing «Напрямую» when client devices exist opens confirmation modal (default focus on Cancel) before changing route;
- UI-8: switching viewport 390 -> 1440 with immediate hash navigation updates dataset.device, sidebar, and version without reload;
- UI-9: crafted ?focus= URL hashes with quotes/brackets/backslashes never throw SyntaxError in querySelector;
- UI-11: stale RELOAD.exits poll response does not overwrite a newer route mutation."""

import json
import os
import subprocess
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CHECK = os.path.join(ROOT, "tests", "setup", "ui28_check.mjs")


class Ui28ChromeTest(unittest.TestCase):
    def test_wizard_rerun_direct_confirm_poll_race_layout_switch_and_focus_escape(self):
        from tests.test_qs333_layout import _server, browser_missing
        why = browser_missing()
        if why:
            self.skipTest(why)
        r = subprocess.run(["node", CHECK, _server()], stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=180)
        out = r.stdout.decode("utf-8", "replace").strip().splitlines()
        self.assertEqual(r.returncode, 0, r.stderr.decode("utf-8", "replace")[-800:])
        self.assertTrue(out, r.stderr.decode("utf-8", "replace")[-800:])
        got = json.loads(out[-1])
        if got.get("skip"):
            self.skipTest(got["skip"])
        self.assertEqual(got["errors"], [], got)
        self.assertEqual(got["modalInfo"], {
            "open": True,
            "focus": "direct-no",
            "hasDevice": True,
            "routeBefore": "pool",
        })
        self.assertEqual(got["afterCancel"], "pool")
        self.assertEqual(got["pollRace"], "direct")
        self.assertEqual(got["afterNext"], "domain")
        self.assertEqual(got["layoutSwitch"], {"device": "desktop", "hasSide": True, "hasVer": True})


if __name__ == "__main__":
    unittest.main()
