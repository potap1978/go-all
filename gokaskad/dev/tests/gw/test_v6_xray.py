"""V6T, test 9 (SPEC-V6T §11, §5, С-4): xray and IPv6 of the devices. Off (no record, ``on`` false, another
server's ``mid``, a broken record, the loopback without IPv6) — ``render`` gives the very dict of ``_render_s1``. On —
a twin ``tproxy6-<id>`` only on ``[::1]`` and only for the TPROXY of an xray exit (never «по соединениям»), its tag in
every rule of the exit, the blocked destinations cover it (and three more ranges of gw_priv6); the rules of the exit
get new tags; a twin is a pool inbound — switching IPv6 on and adding an exit stay hot (``hot_plan``), both inbounds
of an exit come and go in one call."""

import copy
from unittest import mock

from kaskad.gw import v6net, v6x, xray
from tests.gw.s1_xray import S1Case
from tests.gw.test_v6cap import MID, ipv6_on, put


class Case(S1Case):
    def setUp(self):
        super().setUp()
        v6net.forget()
        put("/etc/machine-id", MID + "\n")
        ipv6_on()
        self.node()
        self.ids = (self.vid, self.bid)

    def with6(self, rec="on"):
        st = copy.deepcopy(self.st)
        if rec == "on":
            rec = {"on": True, "mid": v6net.mid_here()}
        if rec is not None:
            st["gateway"]["v6"] = rec
        return st

    def cfg(self, st, pool=None):
        return xray.render(st, self.sec, self.pool if pool is None else pool, (), self.dec())

    def bare(self, st, pool=None):
        return xray._render_s1(st, self.sec, self.pool if pool is None else pool, (), self.dec())

    def twins(self, cfg):
        return [i for i in cfg["inbounds"] if str(i.get("tag")).startswith(v6x.TWIN)]


class OffTest(Case):
    def test_off_is_the_same_dict(self):
        for rec in (None, {"on": False}, {"on": True, "mid": "0" * 16}, {"on": "yes"}, {"on": False, "dns6": True}):
            st = self.with6(rec)
            got, ref = self.cfg(st), self.bare(st)
            self.assertEqual(got, ref, rec)
            self.assertFalse(self.twins(got), rec)
            self.assertIs(v6x.patch(ref, st), ref)

    def test_no_ipv6_on_the_loopback(self):
        st = self.with6()
        put("/proc/sys/net/ipv6/conf/lo/disable_ipv6", "1\n")       # no [::1]: a twin would not start xray at all
        self.assertEqual(v6net.why_off(st), "lo_off")               # REV-3317-V6T-V4 З-5: IPv6 of the devices closed
        self.assertEqual(self.cfg(st), self.bare(st))
        with mock.patch.object(v6net, "on", lambda s: True):         # the twins look at lo themselves as well
            self.assertEqual(self.cfg(st), self.bare(st))

    def test_an_exit_without_its_rules_gets_no_twin(self):
        cfg = {"inbounds": [{"tag": "tproxy-e-0123456789", "listen": "127.0.0.1", "port": 12409}],
               "routing": {"rules": [{"type": "field", "inboundTag": ["tproxy-e-0123456789"], "outboundTag": "gx-x"}]}}
        self.assertIs(v6x.patch(cfg, self.with6()), cfg)


class OnTest(Case):
    def test_twins_only_on_the_loopback_and_only_of_the_exits(self):
        cfg = self.cfg(self.with6())
        tw = self.twins(cfg)
        self.assertEqual(sorted(t["tag"] for t in tw), sorted(v6x.TWIN + e for e in self.ids))
        tags = [i.get("tag") for i in cfg["inbounds"]]
        self.assertNotIn("tproxy6-in", tags)
        for t in tw:
            v4 = next(i for i in cfg["inbounds"] if i.get("tag") == "tproxy-" + t["tag"][len(v6x.TWIN):])
            self.assertEqual(t["listen"], "::1")
            self.assertEqual(dict(t, tag=v4["tag"], listen=v4["listen"]), v4)          # the same port and settings
            self.assertEqual(tags.index(t["tag"]), tags.index(v4["tag"]) + 1)
        self.assertEqual([i for i in cfg["inbounds"] if ":" in str(i.get("listen"))], tw)     # nothing on «::»

    def test_every_rule_of_an_exit_names_its_twin(self):
        cfg = self.cfg(self.with6())
        rules = cfg["routing"]["rules"]
        for eid in self.ids:
            v4, six = "tproxy-" + eid, v6x.TWIN + eid
            mine = [r for r in rules if v4 in (r.get("inboundTag") or [])]
            self.assertEqual(len(mine), 3, eid)
            for r in mine:
                self.assertIn(six, r["inboundTag"])
            self.assertEqual([r for r in rules if six in (r.get("inboundTag") or [])], mine)
            block = [r for r in mine if r.get("ip")]
            self.assertEqual(len(block), 1)
            self.assertEqual(block[0]["outboundTag"], "block")
            self.assertTrue(set(xray.blocked_ips(())) | set(v6x.EXTRA_BLOCK6) <= set(block[0]["ip"]))
            self.assertEqual(mine[-1]["outboundTag"], next(o["tag"] for o in cfg["outbounds"] if o["tag"].endswith(eid)))
        self.assertFalse([r for r in rules if "tproxy-in" in (r.get("inboundTag") or [])
                          and any(str(t).startswith(v6x.TWIN) for t in r["inboundTag"])])

    def test_the_rules_of_an_exit_get_new_tags(self):
        off, on = self.cfg(self.with6(None)), self.cfg(self.with6())
        px = lambda c: [r for r in c["routing"]["rules"] if str(r.get("ruleTag", "")).startswith(xray.PX_PREFIX)]  # noqa: E731
        self.assertEqual(len(px(off)), len(px(on)))
        self.assertFalse(set(r["ruleTag"] for r in px(off)) & set(r["ruleTag"] for r in px(on)))
        for eid in self.ids:
            mine = [r for r in px(on) if r["ruleTag"].startswith(xray.PX_PREFIX + eid + "-")]
            bare = [dict((k, v) for k, v in r.items() if k != "ruleTag") for r in mine]
            self.assertEqual([r["ruleTag"] for r in mine], xray._rule_tags(xray.PX_PREFIX, eid, bare))

    def test_direct_and_the_dns_of_xray_stay(self):
        off, on = self.cfg(self.with6(None)), self.cfg(self.with6())
        self.assertEqual(on["dns"], off["dns"])
        self.assertEqual([o for o in on["outbounds"] if o["tag"] == "direct"],
                         [o for o in off["outbounds"] if o["tag"] == "direct"])
        self.assertEqual(on["outbounds"], off["outbounds"])


class HotTest(Case):
    def tags(self, st):
        return xray.hot_tags(st, self.sec)

    def test_a_twin_is_a_pool_inbound(self):
        self.assertEqual(v6x.TWIN, "tproxy6-")
        self.assertTrue(xray._pool_in({"tag": "tproxy6-e-0123456789"}))
        self.assertFalse(xray._pool_in({"tag": "tproxy-in"}))
        on = self.cfg(self.with6())
        self.assertEqual(xray._base(on, self.tags(self.st)), xray._base(self.cfg(self.with6(None)), self.tags(self.st)))

    def test_switching_on_is_hot(self):
        st = self.with6()
        off, on = self.cfg(self.with6(None)), self.cfg(st)
        plan = xray.hot_plan(off, on, self.tags(st))
        self.assertIsNotNone(plan)
        self.assertEqual(sorted(i["tag"] for i in plan["add_inbounds"]), sorted(v6x.TWIN + e for e in self.ids))
        self.assertEqual(plan["rm_inbounds"], [])
        old_px = sorted(r["ruleTag"] for r in off["routing"]["rules"] if r.get("ruleTag", "").startswith("px-"))
        self.assertEqual(plan["rm_rules"], old_px)
        self.assertEqual(len(plan["add_rules"]), len(old_px))
        back = xray.hot_plan(on, off, self.tags(st))
        self.assertIsNotNone(back)
        self.assertEqual(sorted(back["rm_inbounds"]), sorted(v6x.TWIN + e for e in self.ids))

    def test_an_exit_added_and_removed_hot_with_its_twin(self):
        st = self.with6()
        pool_a = [e for e in self.pool if e["id"] != self.bid]
        a, ab = self.cfg(st, pool_a), self.cfg(st)
        plan = xray.hot_plan(a, ab, self.tags(st))
        self.assertIsNotNone(plan)                                       # no restart: the twin is not in the base
        added = [i["tag"] for i in plan["add_inbounds"]]
        self.assertIn("tproxy-" + self.bid, added)
        self.assertIn(v6x.TWIN + self.bid, added)                        # one ``adi`` with its exit
        self.assertTrue(all(v6x.TWIN + self.bid in r["inboundTag"] for r in plan["add_rules"]
                            if "tproxy-" + self.bid in r.get("inboundTag", [])))
        self.assertEqual(plan["rm_inbounds"], [])
        calls = []
        xray._hot_calls(plan, "127.0.0.1:10854", lambda doc: doc, lambda argv: calls.append(argv) or True)
        adi = [c for c in calls if c[0] == "adi"]
        self.assertEqual(len(adi), 1)
        self.assertIn(v6x.TWIN + self.bid, [i["tag"] for i in adi[0][2]["inbounds"]])
        gone = xray.hot_plan(ab, a, self.tags(st))
        self.assertIsNotNone(gone)
        self.assertIn(v6x.TWIN + self.bid, gone["rm_inbounds"])
        self.assertIn("tproxy-" + self.bid, gone["rm_inbounds"])
