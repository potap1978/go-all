"""NODE-W5 (владелец 12.11): название и теги ноды выхода. Название — до 40 знаков, теги — до 5 по 20; правило имени
Kaskad (names.check: управляющие и невидимые знаки, «|» — отказ, не тихая замена), у тега нет запятой (разделитель
``--set a,b``). Пишут — меню «⋯» панели (PATCH /api/gw/nodes/<id>: вход администратора, X-Kaskad-Admin, свой Origin)
и kaskadctl (``gw exit-node rename`` / ``tag``); MCP — нет (только чтение). Видны — в строке ноды «Все выходы» (поле
node строк GET /api/gw/exits), в «Ноды выхода» (GET /api/gw/nodes), в ``gw exit-node list/show``. Что в файле нод не
проходит проверку (правка руками, копия настроек) — не показывается."""

import json
import os
import shutil
import tempfile
import unittest
from unittest import mock

from kaskad import names
from kaskad.errors import KaskadError, USAGE
from kaskad.gw.nodes import flow, store
from kaskad.i18n import use_lang
from tests.panel.panelcase import PanelCase
from tests.test_gw_ops import CliGwCase

MCP = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "lib", "kaskad", "mcp", "actions.json")


def _node(nid="n-0a0a0a0a", host="192.0.2.10", **extra):
    n = {"id": nid, "host": host, "port": 22, "state": "ready", "iid": "0" * 16, "enrolled": True, "bound": True,
         "products": [{"id": "goamnezia", "version": "1.0.14", "mode": "lite", "domain": None}],
         "exits": [{"name": "k-0a0a0a0a-awg2-v4", "id": "e-0a0a0a0a01", "family": 4, "kind": "awg"}]}
    n.update(extra)
    return n


class RulesTest(unittest.TestCase):
    def setUp(self):
        self.base = tempfile.mkdtemp(prefix="k3w5-")
        self.addCleanup(shutil.rmtree, self.base, True)
        p = mock.patch.dict(os.environ, {"KASKAD_ROOT": self.base})
        p.start()
        self.addCleanup(p.stop)

    def refused(self, fn, *a, **kw):
        with self.assertRaises(KaskadError) as c:
            fn(*a, **kw)
        self.assertEqual(c.exception.code, USAGE)
        return c.exception

    def test_the_name(self):
        self.assertEqual(store.clean_name("  Хельсинки   Aeza "), "Хельсинки Aeza")
        self.assertEqual(store.clean_name("я" * 40), "я" * 40)
        self.assertEqual(self.refused(store.clean_name, "я" * 41).data["reason"], "long")
        for bad, why in (("a\x07b", "char"), ("a\nb", "char"), ("a‮b", "char"), ("a|b", "char"),
                         ("ㅤ", "invisible"), (7, "type")):
            self.assertEqual(self.refused(store.clean_name, bad).data["reason"], why, repr(bad))
        for none in (None, "", "   ", "192.0.2.10"):
            self.assertIsNone(store.clean_name(none, "192.0.2.10"), repr(none))   # the address — the default
        with use_lang("ru"):
            self.assertTrue(str(self.refused(store.clean_name, "я" * 41)).startswith("Название ноды"))
        with use_lang("en"):
            self.assertTrue(str(self.refused(store.clean_name, "я" * 41)).startswith("Exit node name"))

    def test_the_tags(self):
        self.assertEqual(store.clean_tags(["Германия", " Aeza ", "", "aeza", "стрим"]), ["Германия", "Aeza", "стрим"])
        self.assertEqual(store.clean_tags(None), [])
        self.assertEqual(store.clean_tags(["x" * 20]), ["x" * 20])
        e = self.refused(store.clean_tags, ["x" * 21])
        self.assertEqual((e.data["reason"], e.data["max"], e.data["what"]), ("long", 20, "tag"))
        self.refused(store.clean_tags, ["a,b"])
        self.refused(store.clean_tags, ["a\x00"])
        self.refused(store.clean_tags, "a,b")                     # a list, not a string
        self.refused(store.clean_tags, ["1", "2", "3", "4", "5", "6"])
        self.assertEqual(store.clean_tags(["1", "2", "3", "4", "5", "5"]), ["1", "2", "3", "4", "5"])
        with use_lang("ru"):
            self.assertTrue(str(self.refused(store.clean_tags, ["x" * 21])).startswith("Тег ноды"))
        self.assertIn("tag", names.WHAT)

    def test_set_and_reset_keep_the_rest(self):
        store.add_node(_node(exits=[{"name": "k-1", "id": "e-0a0a0a0a01", "family": 4, "kind": "awg"}]))
        n = store.set_label("n-0a0a0a0a", name="Хельсинки", tags=["FI", "Aeza"])
        self.assertEqual((n["name"], n["tags"]), ("Хельсинки", ["FI", "Aeza"]))
        n = store.set_label("n-0a0a0a0a", tags=["стрим"])            # the name stays
        self.assertEqual((n["name"], n["tags"]), ("Хельсинки", ["стрим"]))
        n = store.set_label("n-0a0a0a0a", name="", tags=[])
        self.assertNotIn("name", n)
        self.assertNotIn("tags", n)
        self.assertEqual(n["exits"][0]["name"], "k-1")
        self.assertIsNone(store.set_label("n-0b0b0b0b", name="x"))
        before = store.load()
        self.refused(store.set_label, "n-0a0a0a0a", name="ok", tags=["a,b"])  # nothing of a refused write is kept
        self.assertEqual(store.load(), before)

    def test_a_record_not_written_by_kaskad_shows_nothing_foreign(self):
        """A name or tags put into nodes.json by hand or by a copy of the settings: what does not pass is not shown."""
        for name, tags, want in (("x\x1b[31m", ["ok", "b\x00", 5, "a,b", "OK"], (None, ["ok"])),
                                 ("я" * 60, "FI", (None, [])), (["list"], None, (None, [])),
                                 ("Хельсинки", ["1", "2", "3", "4", "5", "6"], ("Хельсинки", ["1", "2", "3", "4", "5"]))):
            self.assertEqual(store.label_of(_node(name=name, tags=tags)), want, (name, tags))
        pub = flow.public(_node(name="x‮", tags=["⁦a"]), snap={})
        self.assertEqual((pub["name"], pub["tags"]), (None, []))
        pub = flow.public(_node(), snap={})                       # a record of 3.3.7.19: no fields
        self.assertEqual((pub["name"], pub["tags"]), (None, []))


class CliTest(CliGwCase):
    def setUp(self):
        super().setUp()
        store.add_node(_node())

    def test_rename_and_tag(self):
        rc, doc, err = self.run_json("gw", "exit-node", "rename", "1", "Хельсинки")
        self.assertEqual((rc, doc["node"]["name"]), (0, "Хельсинки"), err)
        rc, doc, err = self.run_json("gw", "exit-node", "tag", "192.0.2.10", "--set", "FI, Aeza,,стрим")
        self.assertEqual((rc, doc["node"]["tags"]), (0, ["FI", "Aeza", "стрим"]), err)
        rc, out, err = self.run_cli("gw", "exit-node", "list")
        self.assertEqual(rc, 0, err)
        self.assertIn("Хельсинки", out)
        self.assertIn("FI, Aeza, стрим", out)
        rc, doc, err = self.run_json("gw", "exit-node", "show", "n-0a0a0a0a")
        self.assertEqual((doc["node"]["name"], doc["node"]["tags"]), ("Хельсинки", ["FI", "Aeza", "стрим"]))
        rc, out, err = self.run_cli("gw", "exit-node", "rename", "1", "")
        self.assertEqual(rc, 0, err)
        self.assertIn("192.0.2.10", out)
        rc, out, err = self.run_cli("gw", "exit-node", "tag", "1", "--set", "")
        self.assertEqual(rc, 0, err)
        self.assertNotIn("name", store.load()["nodes"][0])
        self.assertNotIn("tags", store.load()["nodes"][0])

    def test_refusals(self):
        for argv in (("rename", "1", "я" * 41), ("rename", "1", "a\tb"), ("tag", "1", "--set", "1,2,3,4,5,6"),
                     ("tag", "1", "--set", "x" * 21), ("rename", "9", "x")):
            rc, out, err = self.run_cli("gw", "exit-node", *argv)
            self.assertNotEqual(rc, 0, argv)
        rc, out, err = self.run_cli("gw", "exit-node", "tag", "1")          # --set is required
        self.assertNotEqual(rc, 0)
        self.assertEqual(store.load()["nodes"][0].get("name"), None)

    def test_mcp_has_no_such_write(self):
        with open(MCP, encoding="utf-8") as f:
            cat = json.load(f)
        for cmd in ("gw exit-node rename", "gw exit-node tag"):
            self.assertIn(cmd, cat["hidden"])
            self.assertNotIn(cmd, json.dumps(cat["actions"]))


class ApiTest(PanelCase):
    def setUp(self):
        super().setUp()
        store.add_node(_node())

    def patch(self, body, nid="n-0a0a0a0a", **kw):
        return self.call("PATCH", "/api/gw/nodes/%s" % nid, body, **kw)

    def test_patch_the_name_and_the_tags(self):
        r = self.patch({"name": "Хельсинки", "tags": ["FI", "Aeza"]})
        self.assertEqual(r.status, 200, r)
        self.assertEqual(r.headers.get("cache-control"), "no-store")
        self.assertEqual((r.json()["node"]["name"], r.json()["node"]["tags"]), ("Хельсинки", ["FI", "Aeza"]))
        r = self.patch({"tags": None})
        self.assertEqual((r.json()["node"]["name"], r.json()["node"]["tags"]), ("Хельсинки", []))
        row = self.call("GET", "/api/gw/nodes").json()["nodes"][0]
        self.assertEqual((row["name"], row["tags"]), ("Хельсинки", []))
        r = self.patch({"name": None})
        self.assertIsNone(r.json()["node"]["name"])

    def test_the_rows_of_all_exits_carry_the_labels(self):
        from kaskad.panel import api as papi
        store.set_label("n-0a0a0a0a", name="Хельсинки", tags=["FI"])
        rows = [{"id": "e-0a0a0a0a01", "name": "a"}]
        papi._node_marks(rows)
        self.assertEqual(rows[0]["node"], {"id": "n-0a0a0a0a", "name": "Хельсинки", "managed": True,
                                           "host": "192.0.2.10", "tags": ["FI"]})
        store.set_label("n-0a0a0a0a", name="", tags=[])
        rows = [{"id": "e-0a0a0a0a01", "name": "a"}]
        papi._node_marks(rows)
        self.assertEqual((rows[0]["node"]["name"], rows[0]["node"]["tags"]), ("192.0.2.10", []))

    def test_refusals(self):
        before = store.load()
        for body in ({}, {"name": "x", "host": "192.0.2.99"}, {"name": 5}, {"tags": "a,b"}, {"tags": [1]},
                     {"tags": ["x"] * 40}, {"name": "я" * 41}, {"name": "a\u0007"}, {"tags": ["a,b"]},
                     {"tags": ["1", "2", "3", "4", "5", "6"]}, {"tags": ["x" * 21]}):
            r = self.patch(body)
            self.assertEqual(r.status, 400, (body, r))
        self.assertEqual(self.patch({"name": "x"}, nid="n-0b0b0b0b").status, 404)
        self.assertEqual(self.patch({"name": "x"}, csrf=False).status, 403)                       # no X-Kaskad-Admin
        self.assertEqual(self.patch({"name": "x"}, headers={"Origin": "https://evil.example.com"}).status, 403)
        self.assertEqual(self.patch({"name": "x"}, tunnel=False).status, 401)                     # no login
        self.assertEqual(store.load(), before)
        r = self.patch({"name": "я" * 41}, headers={"X-Kaskad-Lang": "en"})
        self.assertIn("Exit node name", r.json()["error"])


if __name__ == "__main__":
    unittest.main()
