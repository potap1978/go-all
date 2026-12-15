"""Владелец 12.11: нода выхода — первый путь, ключ или подписка — второй. Панель: «Выходы › Ключи и подписки» —
«Ноды выхода» выше поля ключа, «Добавить ноду выхода» главной; «Все выходы» — главная «Добавить ноду выхода» и рядом
второстепенная «Добавить ключ»; пустой пул — заглушка с теми же двумя (компьютер и телефон); телефон — первая строка
действий «Ключей и подписок» — нода. В настоящем Chrome на заглушке панели (tools/k3_node_primary_check.mjs). Мастер —
tests/setup/test_setup_nodes.py (BrowserTest)."""

import functools
import json
import os
import shutil
import subprocess
import threading
import unittest

from tests import test_33715_release as r15            # the module, not its classes: the loader runs them once
from tests.test_333q_layout import ChromeServer, _Static, chrome_path

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
STATIC = os.path.join(ROOT, "lib", "kaskad", "panel", "static")
CHECK = os.path.join(ROOT, "tools", "k3_node_primary_check.mjs")
HAS_NODE = bool(shutil.which("node"))


class PhoneHeadTest(unittest.TestCase):
    """The green «+» of «Выходы» on a phone: the node window (the first way); a server without nodes — the key, as before."""

    def run_head(self, missing, telegram=False):
        from tests import jsparts
        with open(os.path.join(STATIC, "app.js"), encoding="utf-8") as f:
            app = f.read()
        src = "\n".join([
            "const PAGES = { exits: {} }, calls = [];",
            "const TELEGRAM = %s;" % json.dumps(telegram),
            "const R = { nodes: %s };" % ("{ loaded: true, missing: true }" if missing else "{ loaded: true, missing: false, data: { nodes: [] } }"),
            "const t = (k) => k;",
            "const addExitDialog = () => calls.push('key'), openNodeAdd = () => calls.push('node');",
            jsparts.const(app, "phoneExitFocus"),
            jsparts.assign(app, "PAGES.exits.phoneHead"),
            "const h = PAGES.exits.phoneHead({ tab: 'list' }); if (h.act) h.act.on();",
            "const f = PAGES.exits.phoneHead({ tab: 'list', focus: 'e-0123456789' });",
            "console.log(JSON.stringify({ ...h.act, calls, focus: f }));"])
        r = subprocess.run(["node", "-e", src], stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr.decode("utf-8", "replace")[-800:])
        return json.loads(r.stdout.decode("utf-8").strip().splitlines()[-1])

    @unittest.skipUnless(HAS_NODE, "нет node")
    def test_the_plus_opens_the_node_window(self):
        got = self.run_head(missing=False)
        self.assertEqual((got["label"], got["tip"], got["icon"], got["calls"]), ("nd.add", "nd.add", "plus", ["node"]))
        self.assertEqual(got["focus"], {"hide": True})                  # the detail of an exit — no «+», as before

    @unittest.skipUnless(HAS_NODE, "нет node")
    def test_no_nodes_on_the_server_the_key_as_before(self):
        got = self.run_head(missing=True)
        self.assertEqual((got["label"], got["tip"], got["calls"]), ("m.key", "ex.add", ["key"]))

    @unittest.skipUnless(HAS_NODE, "нет node")
    def test_telegram_cannot_open_web_only_node_or_key_editor(self):
        for missing in (True, False):
            got = self.run_head(missing, telegram=True)
            self.assertNotIn("label", got)
            self.assertEqual(got["calls"], [])
            self.assertEqual(got["focus"], {"hide": True})


class TextTest(unittest.TestCase):
    def test_the_empty_pool_leads_with_the_node(self):
        for lang in ("ru", "en"):
            d = r15._js(lang)
            text = d["ex.emptyTextNd"]
            self.assertLess(text.index(d["nd.add"]), text.index(d["ex.add"]), lang)    # the node first, the key after
            self.assertIn("goAmnezia Pro", text)
            self.assertIn("goVLESS", text)


@unittest.skipUnless(HAS_NODE and chrome_path(), "нет node или Chrome: порядок «нода — ключ» в панели не проверен (K3_CHROME=…)")
class ChromeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        srv = ChromeServer(("127.0.0.1", 0), functools.partial(_Static, directory=STATIC))
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        cls.r = {}
        try:
            for lang in ("ru", "en"):
                r = subprocess.run(["node", CHECK, "http://127.0.0.1:%d" % srv.server_address[1], chrome_path(), lang],
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=240)
                if r.returncode:
                    raise AssertionError(r.stderr.decode("utf-8", "replace")[-3000:])
                cls.r[lang] = json.loads(r.stdout.decode("utf-8").strip().splitlines()[-1])
        finally:
            srv.shutdown()
            srv.server_close()

    def test_no_errors(self):
        for lang in ("ru", "en"):
            self.assertEqual(self.r[lang]["errors"], [], lang)

    def test_the_node_is_the_primary_path(self):
        for lang in ("ru", "en"):
            d, r = r15._js(lang), self.r[lang]
            node, key = ["primary", d["nd.add"]], ["tertiary", d["ex.add"]]
            # «Ключи и подписки»: «Ноды выхода» с главной кнопкой — выше поля ключа
            self.assertEqual((r["keys"]["nodeFirst"], r["keys"]["nodeKind"]), (True, "primary"), lang)
            # «Все выходы»: главная — нода, рядом второстепенная — ключ
            self.assertEqual(r["list"], [node, key], lang)
            # пустой пул — нода первой (компьютер и телефон)
            self.assertEqual(r["empty"], [node, key], lang)
            self.assertEqual(r["emptyPhone"], [node, key], lang)
            # телефон: первая строка действий — нода
            self.assertEqual(r["phone"][:2], [d["nd.add"], d["ex.add"]], lang)
            # телефон: зелёный «+» шапки — окно «Добавить ноду выхода» (настоящее нажатие)
            self.assertEqual(r["plus"], {"aria": d["nd.add"], "win": d["nd.add"]}, lang)


if __name__ == "__main__":
    unittest.main()
