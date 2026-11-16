"""Backlog 3.3.7.24 item 5: the refusal «нода уже добавлена» (E_NODE_PRESENT) named the node by its internal id
(«… уже добавлена (n-c9a5bfac)»). Now as the record refusal E_PRODUCT_PRESENT and the panel: its name, else its
address; the id only inside the CLI's command (kaskadctl gw exit-node del …). The same for NODE-RETAKE «same» and for a
refusal recorded by 3.3.7.23 (a detail without a name — its address)."""

import unittest
import unittest.mock

from kaskad.i18n import use_lang

NID = "n-c9a5bfac"


class NodePresentWordsTest(unittest.TestCase):
    def setUp(self):
        from kaskad.gw.nodes import flow, store
        self.flow, self.store = flow, store

    def refused(self, rec, products=("govless",)):
        with unittest.mock.patch.object(self.store, "load", lambda: {"nodes": [dict(rec)]}):
            with self.assertRaises(self.flow.NodeError) as cm:
                self.flow._same_host("192.0.2.10", list(products))
        return cm.exception

    def test_named_by_name_or_address_not_by_id(self):
        base = {"id": NID, "host": "192.0.2.10", "state": "ready", "enrolled": True,
                "products": [{"id": "goamnezia", "version": "1.0.14", "mode": "lite"}]}
        for rec, shown in ((dict(base, name="Стокгольм"), "Стокгольм"), (base, "192.0.2.10")):
            e = self.refused(rec)
            self.assertEqual((e.ncode, e.record, e.detail["node"]), ("E_NODE_PRESENT", NID, NID))
            for lang, q in (("ru", "«%s»"), ("en", "“%s”")):
                with use_lang(lang):
                    said = {p: self.flow.text(e.ncode, e.detail, rec=p) for p in ("panel", "cli", True, None)}
                for p, text in said.items():
                    self.assertIn(q % shown, text, (lang, p, text))
                    self.assertEqual(NID in text, p == "cli", (lang, p, text))     # the id — only in the command
                self.assertIn("kaskadctl gw exit-node del %s" % NID, said["cli"])
            with use_lang("ru"):
                self.assertEqual(str(e), self.flow.text(e.ncode, e.detail, rec="cli"))      # the CLI prints these words

    def test_retake_same_and_an_old_record(self):
        with use_lang("ru"):
            same = self.flow.text("E_NODE_PRESENT", {"host": "192.0.2.11", "node": NID, "name": "Вена", "why": "same"})
            old = self.flow.text("E_NODE_PRESENT", {"host": "192.0.2.11", "node": NID})            # 3.3.7.23 detail
        self.assertEqual(same, "Эта нода выхода уже есть в этом goKaskad K-3 — «Вена». Нода не тронута; чтобы добавить её "
                               "заново, сначала удалите ту ноду.")
        self.assertEqual(old, "Нода выхода «192.0.2.11» уже добавлена. Второй продукт на ноду пока не ставится; чтобы "
                              "поставить заново — сначала удалите ноду.")
        with use_lang("en"):
            self.assertNotIn(NID, self.flow.text("E_NODE_PRESENT", {"host": "192.0.2.11", "node": NID, "why": "same"}))

    def test_holder_same_carries_the_name(self):
        """NODE-RETAKE: node.json of a node of this gateway under another address — its record's name in the detail."""
        rec = {"id": NID, "host": "192.0.2.11", "name": "Вена", "state": "ready", "enrolled": True}
        with unittest.mock.patch.object(self.store, "load", lambda: {"nodes": [rec]}):
            with self.assertRaises(self.flow.NodeError) as cm:
                self.flow._holder({}, {"who": {"nid": NID}}, None, "n-00000000", "iid", "192.0.2.10")
        self.assertEqual((cm.exception.ncode, cm.exception.detail.get("name")), ("E_NODE_PRESENT", "Вена"))


if __name__ == "__main__":
    unittest.main()
