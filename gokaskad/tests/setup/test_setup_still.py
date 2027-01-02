"""STILL (3.3.7.22, the owner's video: the root password in «Добавить ноду выхода» emptied itself while typed, the
caret and the window jumped). The session poll of the window answers every ≤ 4 s with the same state (the server's
wait_change; the mock: 0.7 s) and the window built itself anew on each answer (pages/nodes.js draw): a new empty
password field. The wizard rebuilt the whole page on each poll of its stage (setup.js draw: exits every 10 s).

Now a frame that shows the same keeps the nodes on screen — in a real Chrome on the mocks (tests/setup/still_check.mjs):
every stage of the wizard after poll cycles with nothing new — nothing replaced, no layout shift, scroll and focus kept;
the window over the wizard and in the panel — the address, the root password (shown or not) and a port of step 2 typed
across the polls stay in the same focused field, nothing in the window replaced, the window does not move. Skipped
without node 22+ / Chrome. The check fails on the code before the fix (password: every key lost; stages: the whole
page replaced on each frame).

Round 2 (review of 53fcec1d): the frame is compared with the last frame built too, not only with the screen — «Режим
стрима» masks the address on screen, an extension tags a field, «Скопировать» ticks: not a new frame (the panel with the
stream mode on, the copy tick); a DNS list typed with a trailing space (the state keeps it trimmed) stays as typed;
«Пробросы» keep digits only — a letter typed into the kept field goes away in place; «Показать» does not outlive the
session (a new session asks the root password hidden); nothing else of the panel replaced (but the exits page and the
node chip of the header — their own polls, backlog). Each of these fails on 53fcec1d (nothing else replaced — in the
pass with the stream mode)."""

import json
import os
import subprocess
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CHECK = os.path.join(ROOT, "tests", "setup", "still_check.mjs")


class StillTest(unittest.TestCase):

    def test_a_frame_of_the_same_state_keeps_the_page_and_the_window(self):
        from tests.test_qs333_layout import _server, browser_missing
        why = browser_missing()
        if why:
            self.skipTest(why)
        r = subprocess.run(["node", CHECK, _server()], stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=400)
        out = r.stdout.decode("utf-8", "replace").strip().splitlines()
        self.assertTrue(out, r.stderr.decode("utf-8", "replace")[-800:])
        got = json.loads(out[-1])
        if got.get("skip"):
            self.skipTest(got["skip"])
        self.assertEqual(got["errors"], [])
        self.assertGreaterEqual(len(got["stages"]), 8, got["stages"])
        for kind, s in got["stages"].items():
            self.assertEqual((s["rem"], s["cls"], s["scroll"], s["focus"]), (0, 0, True, True), (kind, s))
        fw = got["forward"]                                               # «Пробросы»: digits only — the letter goes, in place
        self.assertEqual((fw["screen"], fw["state"], fw["same"], fw["focus"], fw["caret"]), ("8443", "8443", True, True, 4), fw)
        for where in ("wizard", "panel", "stream"):
            w = got[where]
            for field in ("addr", "pw", "show") + (("port",) if where == "wizard" else ()):
                f = w[field]
                # what is typed stays, the same field keeps focus, nothing in the window replaced, it does not move
                self.assertEqual((f["lost"], f["blur"], f["swapped"], f["moved"], f["dlg"]), (0, 0, 0, 0, 0), (where, field, f))
            self.assertEqual((w["fp"]["dlg"], w["fp"]["moved"]), (0, False), (where, w["fp"]))
            # «Показать»: shown, the 15 + 3 typed keys; «Режим стрима»: no «Показать», the field stays hidden (stand r23 §5c)
            self.assertEqual((w["eye"], w["shown"]), (False, "password:18") if where == "stream" else (True, "text:18"), where)
            if where != "wizard":                                         # the panel: nothing else replaced (but the exits page
                for field in ("addr", "fp", "pw", "show"):                # and the node chip — their own polls; a toast going)
                    f = w[field]
                    self.assertEqual(f["rem"] - f["xt"] - f["hdr"], 0, (where, field, f))
            if where != "stream":                                         # «Скопировать» ticks: the window stays
                self.assertEqual((w["copy"].get("done"), w["copy"].get("same"), w["copy"].get("dlg")), (True, True, 0), (where, w["copy"]))
        st = got["stream"]                                                # the stream mode was on, the address masked on screen
        self.assertEqual((st["on"], st["masked"]), (True, True), st)
        self.assertEqual(got["panel"]["again"], "password:Показать")      # a new session: the root password hidden
        wz = got["wizard"]                                                # the wizard: the whole page still
        self.assertTrue(wz["sent"], wz)                                   # «Дальше» took the typed password (no «Введите пароль root»)
        for field in ("addr", "fp", "pw", "port"):
            self.assertEqual((wz[field]["rem"], wz[field]["cls"]), (0, 0), (field, wz[field]))
        dns = wz["dns"]                                                   # «9.9.9.9, »: the state took «9.9.9.9,» — kept as typed
        self.assertEqual((dns["value"], dns["same"], dns["focus"], dns["dlg"]), ("9.9.9.9, ", True, True, 0), dns)


if __name__ == "__main__":
    unittest.main()
