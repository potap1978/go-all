"""Backlog 3.3.7.24 item 6: the wizard's «Дополнительно» opens with the step «rules» and {} (setup.js ENTER.extras) —
and every time it wrote the step's record into the wizard's file, though nothing changed; a switch sent as it already
is went through rules.ops (state write and apply) again. Now a step that only read writes nothing: no record, no
set_blocks; a real change is saved and recorded as before; ⚠РФ always goes through set_default (its consent)."""

import unittest.mock

from kaskad import state
from kaskad.gw import model as gmodel
from kaskad.rules import ops as rops
from kaskad.setup import model, steps
from tests.setup.test_setup_rules_rf import Base


class RulesQuietTest(Base):
    def setUp(self):
        super().setUp()
        self.password()

    def recorded(self):
        return "rules" in (model.load().get("steps") or {})

    def test_reading_writes_nothing(self):
        conf = gmodel.rules_conf(state.load())
        same = {"ads": bool(conf["block_ads"]), "torrent": bool(conf["block_torrent"])}
        before = state.load()
        with unittest.mock.patch.object(rops, "set_blocks", side_effect=AssertionError("set_blocks called")) as sb:
            for body in ({}, same, {"ads": "yes"}):
                out = steps.run("rules", body, self.runner)
                self.assertEqual((out["state"], out["text"]), ("ok", ""), body)
                self.assertNotIn("unchanged", out)                       # the marker never reaches the page
                self.assertFalse(self.recorded(), body)
        self.assertEqual(sb.call_count, 0)
        self.assertEqual(gmodel.rules_conf(before), gmodel.rules_conf(state.load()))

    def test_need_input_writes_no_record(self):
        out = steps.run("rules", {"ru_direct": True}, self.runner)
        self.assertEqual(out["state"], "need_input")
        self.assertNotIn("unchanged", out)
        self.assertFalse(self.recorded())

    def test_a_change_is_saved_and_recorded(self):
        conf = gmodel.rules_conf(state.load())
        out = steps.run("rules", {"ads": not conf["block_ads"]}, self.runner)
        self.assertEqual(out["state"], "ok")
        self.assertTrue(out["text"])                                     # «Сохранено»
        self.assertEqual(bool(gmodel.rules_conf(state.load())["block_ads"]), not conf["block_ads"])
        self.assertTrue(self.recorded())
        self.assertEqual(model.load()["steps"]["rules"]["state"], "ok")
