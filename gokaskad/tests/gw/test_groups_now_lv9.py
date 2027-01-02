"""«Сейчас» of a foreign group — one answer on «Схема», the card of «Выходы › Группы» and ``kaskadctl gw groups``
(3.3.7.23, stand T-release-33723 2g, LV9).

After an outage the first level is healthy again: the collector's ``active_tier`` is back on it at once, while the
devices stay pinned on the second level until the return (10 min). «Схема» named the level of the pins; the card chip
(``nowLine``: the first level with a fit exit) and the CLI column «Сейчас» (``active_tier``) named level 1 —
«сейчас: IPv6 · AWG 2.0» next to «0 устройств» on it. Now all three take ``policy.now_tiers``: the levels with pins,
without pins the working level."""

import json
import shutil
import subprocess
import time
import unittest

from kaskad import paths, state, util
from kaskad.gw import policy as P
from tests import jsparts
from tests.gw.test_s1_t10 import T10Case
from tests.test_panel_kit_s1c import read


def two_tiers(aid, vid):
    return [dict(P.default_tier("t1", [aid]), name="IPv6 · AWG"), dict(P.default_tier("t2", [vid]), name="IPv6 · VLESS")]


class NowTiersTest(unittest.TestCase):
    TIERS = [{"id": "t1", "exits": ["a"]}, {"id": "t2", "exits": ["v"]}, {"id": "t3", "exits": ["x"]}]

    def test_pins_first_then_the_working_tier(self):
        held = {"active_tier": "t1", "pins": {"d1": {"exit": "v", "tier": "t2"}, "d2": {"exit": "v"}}}
        self.assertEqual(P.now_tiers(self.TIERS, held), ["t2"])
        self.assertEqual(P.now_tiers(self.TIERS, dict(held, pins={"d1": {"exit": "x"}, "d2": {"exit": "a"}})),
                         ["t1", "t3"])                                   # in the order of the tiers
        self.assertEqual(P.now_tiers(self.TIERS, dict(held, pins={})), ["t1"])
        self.assertEqual(P.now_tiers(self.TIERS, held, active={"d9"}), ["t1"])    # pins of inactive devices: none
        self.assertEqual(P.now_tiers(self.TIERS, held, active={"d2"}), ["t2"])
        self.assertEqual(P.now_tiers(self.TIERS, {"active_tier": "t9", "pins": {}}), [])
        self.assertEqual(P.now_tiers(self.TIERS, None), [])
        self.assertEqual(P.now_tiers(self.TIERS, {"pins": {"d1": "bad", "d2": {"exit": "gone"}}}), [])


class CliNowTest(T10Case):
    def setUp(self):
        super().setUp()
        st = state.load()
        doc = P.default_doc("compat")
        doc["groups"][0]["tiers"] = two_tiers(self.aid, self.vid)
        st["gateway"]["exit_policy"] = doc
        state.save(st)

    def pins(self, pins):
        util.atomic_write(paths.pins_json(), json.dumps({"version": 1, "saved": int(time.time()), "gw_all": None,
                                                         "groups": {"main": {"pins": pins, "tier_good_since": {},
                                                                             "active_tier": "t1", "last_step": None}}}),
                          0o600)
        from kaskad import snapshot
        snapshot.forget()

    def row(self):
        rc, doc, err = self.run_json("gw", "groups")
        self.assertEqual(rc, 0, err)
        main = doc["groups"][0]
        return main, [x for x in doc["lines"] if x.startswith("Основная")][0]

    def test_the_column_names_the_level_of_the_pins(self):
        self.pins({self.did: {"exit": self.vid, "tier": "t2", "since": int(time.time()) - 60, "why": "evict"}})
        main, line = self.row()
        self.assertEqual((main["active_tier"], main["now_tiers"], main["now_label"]), ("t1", ["t2"], "IPv6 · VLESS"))
        self.assertIn("IPv6 · VLESS", line)
        self.assertNotIn("IPv6 · AWG", line)
        self.pins({})                                                    # nobody pinned: the working level
        main, line = self.row()
        self.assertEqual((main["now_tiers"], main["now_label"]), (["t1"], "IPv6 · AWG"))
        self.assertIn("IPv6 · AWG", line)

    def exit_rows(self):
        rc, doc, err = self.run_json("gw", "exits")
        self.assertEqual(rc, 0, err)
        return dict((r["id"], r) for r in doc["exits"])

    @unittest.skipUnless(shutil.which("node"), "no node")
    def test_a_paused_device_is_not_on_its_level(self):
        """Review of 2g (П3): a device paused since the last round is still pinned on level 2 in pins.json. «Схема»
        and ``gw groups`` count the active devices only; the rows of «Выходы» (``devices``, what the card chip names
        its level by) counted every pin — the chip said level 2 while the scheme said level 1."""
        self.pins({self.did: {"exit": self.vid, "tier": "t2", "since": int(time.time()) - 60, "why": "evict"}})
        self.assertEqual(self.exit_rows()[self.vid]["devices"], 1)
        st = state.load()
        for d in st["gateway"]["devices"]:
            d["enabled"] = False
        state.save(st)
        from kaskad import snapshot
        snapshot.forget()
        rows = self.exit_rows()
        self.assertEqual((rows[self.vid]["devices"], rows[self.aid]["devices"]), (0, 0))
        main, _ = self.row()
        self.assertEqual(main["now_tiers"], ["t1"])
        chip = run_now({self.aid: dict(rows[self.aid], enabled=True, pstate="ok"), self.vid: rows[self.vid]},
                       {"main": {"active_tier": "t1"}}, a=self.aid, v=self.vid)
        self.assertEqual(chip, ["ep.nowTier|IPv6 · AWG", "success"])


def run_now(rows, live, a="a", v="v"):
    """The chip of the card of «Основная» (two levels: ``a`` on t1, ``v`` on t2) by the real ``nowLine``."""
    code = jsparts.function(read("pages/exits-groups.js"), "nowLine") + r"""
const t = (k, a) => k + (a && a.n !== undefined ? "|" + a.n : "");
const U = { chip: (text, tone) => [text, tone] };
const ROWS = %s, LIVE = %s;
const K = { fmtTs: (ts) => "TS" + ts, liveMark: (k) => (k === "groups" ? LIVE : null) };
const rowOf = (id) => ROWS[id] || null;
const tierLabel = (tr, i) => tr.name || String(i + 1);
console.log(JSON.stringify(nowLine({ id: "main", fail: "block", tiers: [{ id: "t1", name: "IPv6 · AWG", exits: [%s] },
                                                                       { id: "t2", name: "IPv6 · VLESS", exits: [%s] }] })));
""" % (json.dumps(rows), json.dumps(live), json.dumps(a), json.dumps(v))
    res = subprocess.run(["node", "-e", code], stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30)
    if res.returncode != 0:
        raise AssertionError(res.stderr.decode("utf-8", "replace")[-1500:])
    return json.loads(res.stdout.decode("utf-8").strip().splitlines()[-1])


@unittest.skipUnless(shutil.which("node"), "no node")
class CardNowTest(unittest.TestCase):
    def run_now(self, rows, live):
        return run_now(rows, live)

    def test_the_chip_names_the_level_of_the_pins(self):
        ok = {"enabled": True, "pstate": "ok"}
        live = {"main": {"active_tier": "t1", "last_step": None}}
        self.assertEqual(self.run_now({"a": dict(ok, devices=0), "v": dict(ok, devices=4)}, live),
                         ["ep.nowTier|IPv6 · VLESS", "success"])
        # nobody pinned: the working level of the collector, then (no live) the first fit level — as before
        self.assertEqual(self.run_now({"a": dict(ok, devices=0), "v": dict(ok, devices=0)},
                                      {"main": {"active_tier": "t2"}}), ["ep.nowTier|IPv6 · VLESS", "success"])
        self.assertEqual(self.run_now({"a": dict(ok, devices=0), "v": dict(ok, devices=0)}, None),
                         ["ep.nowTier|IPv6 · AWG", "success"])


if __name__ == "__main__":
    unittest.main()
