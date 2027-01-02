"""Owner 11.12: the built-in rules (ads, force, ru) are deletable — gone from the list, never appended back by
themselves — and come back from the presets of «Добавить правило» with their original settings, no duplicates."""
import unittest
from unittest import mock

from kaskad import state
from kaskad.errors import KaskadError
from kaskad.gw import model
from kaskad.rules import ops as rules_ops
from kaskad.rules import priority
from tests.gwcase import GwCase


class BuiltinDeleteRestoreTest(GwCase):

    def ids(self):
        return [x["id"] for x in priority.stored_priority_items(state.load())]

    def test_delete_and_restore_each_core_builtin(self):
        self.assertEqual(self.ids(), ["ads", "torrent", "force", "ru"])
        for rid in ("ru", "ads", "torrent", "force"):   # force after ru: no direct RU left, no consent asked
            res = rules_ops.delete_priority_item(self.w.runner, rid)
            self.assertEqual(res["deleted"], rid)
            self.assertNotIn(rid, self.ids())
            self.assertIn(rid, res["priority"]["removed_builtins"])
        self.assertEqual(self.ids(), [])                       # all four gone: not refilled with the defaults
        self.assertTrue(priority.is_customized(state.load()))
        self.assertFalse(model.rules_conf(state.load())["block_ads"])

        rules_ops.update_priority_item(self.w.runner, "ads")      # preset: original settings, enabled
        rules_ops.update_priority_item(self.w.runner, "torrent")
        rules_ops.update_priority_item(self.w.runner, "force")
        self.assertEqual(self.ids(), ["ads", "torrent", "force"])
        st = state.load()
        self.assertTrue(model.rules_conf(st)["block_ads"])
        self.assertTrue(model.rules_conf(st)["block_torrent"])
        self.assertEqual(sorted(priority.removed_builtins(st)), ["ru"])
        force = next(x for x in priority.stored_priority_items(st) if x["id"] == "force")
        self.assertEqual((force["enabled"], force["action"], force["source"]), (True, "group:main", "builtin:force"))

        # the preset again on a rule in the list: no duplicate
        rules_ops.update_priority_item(self.w.runner, "force", enabled=True)
        self.assertEqual(self.ids().count("force"), 1)

    def test_restore_ru_keeps_rf_consent_gate(self):
        rules_ops.delete_priority_item(self.w.runner, "ru")
        self.assertNotIn("ru", self.ids())
        called = []

        def gate(old, new, orgs, rf=None, require_direct_gate=False):
            called.append(require_direct_gate)
            raise KaskadError("rf", data={"need": "rf_consent"})

        with mock.patch.object(priority, "enforce_priority_rf_gate", side_effect=gate):
            with self.assertRaises(KaskadError):
                rules_ops.update_priority_item(self.w.runner, "ru", enabled=True)
        self.assertEqual(called, [True])
        self.assertNotIn("ru", self.ids())                       # refused: nothing written
        self.assertIn("ru", priority.removed_builtins(state.load()))

    def test_ads_comes_back_when_switch_turned_on_elsewhere(self):
        rules_ops.delete_priority_item(self.w.runner, "ads")
        self.assertNotIn("ads", self.ids())
        with state.transaction() as st:
            model.set_rules_conf(st, block_ads=True)
        self.assertEqual(self.ids(), ["ads", "torrent", "force", "ru"])

    def test_switch_restores_ads_before_torrents_once_and_keeps_explicit_order(self):
        rules_ops.delete_priority_item(self.w.runner, "ads")
        rules_ops.set_blocks(self.w.runner, ads=True, torrent=True)
        self.assertEqual(self.ids(), ["ads", "torrent", "force", "ru"])
        rules_ops.set_blocks(self.w.runner, ads=False)
        self.assertEqual(self.ids()[0], "ads")
        self.assertFalse(priority.stored_priority_items(state.load())[0]["enabled"])
        with state.transaction() as st:
            items = st["gateway"][priority.PRIORITY_KEY]["items"]
            items.insert(1, items.pop(0))
        rules_ops.set_blocks(self.w.runner, ads=True)
        self.assertEqual(self.ids(), ["torrent", "ads", "force", "ru"])

    def test_user_rule_still_deletes_and_unknown_is_404(self):
        with self.assertRaises(KaskadError) as cm:
            rules_ops.delete_priority_item(self.w.runner, "pr-deadbeef")
        self.assertTrue((cm.exception.data or {}).get("not_found"))
        rules_ops.delete_priority_item(self.w.runner, "ads")
        with self.assertRaises(KaskadError) as cm:
            rules_ops.delete_priority_item(self.w.runner, "ads")     # already gone
        self.assertTrue((cm.exception.data or {}).get("not_found"))

    def test_delete_force_with_ru_direct_asks_rf_consent_as_disable_does(self):
        with self.assertRaises(KaskadError) as off:
            rules_ops.update_priority_item(self.w.runner, "force", enabled=False)
        with self.assertRaises(KaskadError) as gone:
            rules_ops.delete_priority_item(self.w.runner, "force")
        self.assertTrue((off.exception.data or {}).get("need"))
        self.assertEqual((gone.exception.data or {}).get("need"), (off.exception.data or {}).get("need"))
        self.assertIn("force", self.ids())                       # refused: nothing written


if __name__ == "__main__":
    unittest.main()
