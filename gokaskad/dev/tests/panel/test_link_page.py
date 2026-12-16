"""The page of the panel's one-time link in a real headless Chrome (HUNT-security 2026-11-15 S-1;
lib/kaskad/panel/linkpage.py, static/linkin.js): the GET shows the button and spends nothing, a script's click opens
nothing, a real press logs in and the page goes to the panel. Needs node and Chrome (skipped without)."""

import json
import os
import shutil
import subprocess
import unittest

from kaskad.panel import auth, server
from tests.panel.panelcase import PanelCase

CHECK = os.path.join(os.path.dirname(os.path.abspath(__file__)), "link_page_check.mjs")


@unittest.skipUnless(shutil.which("node"), "no node")
class LinkPageBrowserTest(PanelCase):
    def test_a_real_press_logs_in_a_script_click_does_not(self):
        token = auth.issue_link("test")
        r = subprocess.run(["node", CHECK, "http://127.0.0.1:%d/login?t=%s" % (self.port, token)]
                           + ([os.environ["K3_LINK_SHOT"]] if os.environ.get("K3_LINK_SHOT") else []),
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=120)
        self.assertEqual(r.returncode, 0, r.stderr.decode("utf-8", "replace")[-1500:])
        got = json.loads(r.stdout.decode("utf-8").strip().split("\n")[-1])
        if got.get("skip"):
            self.skipTest(got["skip"])
        self.assertEqual(got["errors"], [])                                    # no CSP refusal, no exception
        self.assertTrue(got["disabledBeforeScript"])
        page = got["page"]
        self.assertEqual(page["address"], "/login")                            # the token left the address bar
        self.assertEqual((page["title"], page["button"]), ("Вход в панель goKaskad K-3", "Войти"))
        self.assertTrue(page["styled"])                                        # the card of the panel's look
        self.assertFalse(page["errorShown"])
        self.assertEqual(got["options"], ["3600", "86400", "604800", "2592000", "7776000"])
        self.assertEqual(got["initial"], "3600")
        self.assertTrue(604740 < got["remaining"] <= 604800)
        self.assertEqual(got["scriptClick"], "stayed")                         # isTrusted: a script is not a person
        self.assertEqual(got["after"], "/")
        self.assertEqual(got["session"], {"auth": True, "via": "link"})        # the cookie of the press, not the tunnel
        self.assertFalse(auth.link_alive(token))                               # spent by the press
        files = dict((u.split("?")[0], s) for u, s in got["loads"])
        for name in ("/boot.js", "/tokens.css", "/components.css", "/linkin.css", "/linkin.js"):
            self.assertEqual(files.get(name), 200, (name, got["loads"]))
        self.assertIn("/login", files)                                         # the POST of the button
        self.assertEqual(server.STATIC.entries["linkin.js"][2], "text/javascript; charset=utf-8")
