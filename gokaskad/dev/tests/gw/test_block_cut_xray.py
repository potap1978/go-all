"""LV8, decision B of the coordinator (14.11; narrowed 15.11): a user of a hot inbound of xray (SOCKS5, VLESS,
Hysteria2) a change of the OWNER takes from an exit to the last step «блок» of its group (the group emptied, its last
exit off: ``ops._apply`` -> ``apply_now``) is cut as a block by choice is — one restart of xray, said by CUT_NOTE_GROUP;
from «напрямую» (KT3-7), by the collector's fallback block, by a refresh of a subscription (``gw apply --auto``) and
for TrustTunnel (the bridge, ``whole_tags``) it stays live through the API, and the card of the device says its open
xray connections MAY live until it reconnects."""

import io
import os
import shutil
import unittest
from unittest import mock

from kaskad import cli
from kaskad.gw import collect, exits, exitsubs, ops, xray
from tests.gw.s1_xray import S1Case, chain_of
from tests.gw.test_tt_bridge import BridgeCase
from tests.test_gw_exitsubs import SubsCase, IP_URL, b64
from tests.fakes_gw import VLESS_A, VLESS_B
from tests.test_r14_nodes_ui import i18n, read, run_node
from tests import jsparts

TAGS = ["gw-socks5"]


class OwnerFailBlockTest(S1Case):
    def hot(self, old, new, **kw):
        return xray.hot_plan(old, new, TAGS, modes={"gw-socks5": None}, **kw)

    def test_hot_plan_restarts_for_the_owner_only(self):
        self.node()
        old = self.render()
        dead = self.render(self.dec(steps={"d-00000001": "last_block"}))
        self.assertEqual(chain_of(dead, "telefon-0001")[0]["outboundTag"], xray.FAIL_BLOCK)
        self.assertIsNone(self.hot(old, dead, owner=True))                 # the owner emptied its group: a restart
        self.assertTrue(xray.leaves(old, dead, TAGS, owner=True))         # … said in the answer (CUT_NOTE)
        self.assertIsNotNone(self.hot(old, dead))                          # the collector: live, no restart
        self.assertFalse(xray.leaves(old, dead, TAGS))

    def test_already_there_or_blocked_by_choice_no_second_restart(self):
        self.node()
        dead = self.render(self.dec(steps={"d-00000001": "last_block"}))
        again = self.render(self.dec(steps={"d-00000001": "last_block"}))
        self.assertEqual(xray._owner_fail(dead, again, TAGS), set())     # d1 was there (the collector put it)
        self.assertEqual(self.hot(dead, again, owner=True), self.hot(dead, again))
        self.assertFalse(xray.leaves(dead, again, TAGS, owner=True))
        self.dev("d-00000001")["route"] = {"via": "block", "fail": "block"}
        chosen = self.render()
        self.dev("d-00000001")["route"] = None
        self.assertIsNotNone(self.hot(chosen, dead, owner=True))          # cut by its block by choice already
        self.assertIsNotNone(self.hot(dead, self.render(), owner=True))   # back from «блок»: nothing to cut

    def test_apply_owner_one_restart_collector_live(self):
        self.node()
        for d in self.st["gateway"]["devices"]:
            d["rules"] = "all_exit"                                       # no lists: only the chains change
        xray.apply(self.st, self.sec, self.w.runner, self.pool, self.dec(), seq=1, fp="a")
        dead = self.dec(steps={"d-00000001": "last_block"})
        res = xray.apply(self.st, self.sec, self.w.runner, self.pool, dead, seq=2, fp="b", owner=True)
        self.assertEqual((res["changed"], res["restarted"]), (True, True))
        self.assertEqual(res["notes"], [xray.CUT_NOTE_GROUP])                      # P2: its own words (LV8)
        self.assertNotEqual(xray.CUT_NOTE_GROUP, xray.CUT_NOTE)
        again = xray.apply(self.st, self.sec, self.w.runner, self.pool, dead, seq=3, fp="b", owner=True)
        self.assertEqual((again["changed"], again["restarted"]), (False, False))     # at most one restart

    def test_collector_fallback_block_stays_live(self):
        self.node()
        for d in self.st["gateway"]["devices"]:
            d["rules"] = "all_exit"
        xray.apply(self.st, self.sec, self.w.runner, self.pool, self.dec(), seq=1, fp="a")
        dead = self.dec(steps={"d-00000001": "last_block"})
        res = xray.apply(self.st, self.sec, self.w.runner, self.pool, dead, seq=2, fp="b",
                         defer_restart=xray.STORM, skip_rejected=True)
        self.assertEqual((res["changed"], res["restarted"], res.get("deferred")), (True, False, None))
        self.assertTrue(res.get("hot"))

    def test_direct_into_an_empty_group_stays_live(self):
        """B1 (KT3-7): a device going «напрямую» routed into a group without exits (FAIL_BLOCK) by the owner — no
        restart: it had no exit to lose; before the fix ``_owner_fail`` took it and restarted xray for everyone."""
        self.node()
        self.dev("d-00000001")["route"] = {"via": "direct"}
        direct = self.render()
        self.assertEqual(chain_of(direct, "telefon-0001")[-1]["outboundTag"], "direct")
        self.dev("d-00000001")["route"] = None
        dead = self.render(self.dec(steps={"d-00000001": "last_block"}))
        self.assertEqual(chain_of(dead, "telefon-0001")[-1]["outboundTag"], xray.FAIL_BLOCK)
        self.assertEqual(xray._owner_fail(direct, dead, TAGS), set())
        self.assertIsNotNone(self.hot(direct, dead, owner=True))                    # live: no restart
        self.assertEqual(self.hot(direct, dead, owner=True), self.hot(direct, dead))
        self.assertFalse(xray.leaves(direct, dead, TAGS, owner=True))
        self.assertIsNone(xray.cut_note(direct, dead, TAGS, owner=True))
        # … from an exit into that same group: its way out taken — a restart, its own words
        old = self.render()
        self.assertTrue(str(chain_of(old, "telefon-0001")[-1]["outboundTag"]).startswith("gx-"))
        self.assertEqual(xray._owner_fail(old, dead, TAGS), {"telefon-0001"})
        self.assertIsNone(self.hot(old, dead, owner=True))
        self.assertEqual(xray.cut_note(old, dead, TAGS, owner=True), xray.CUT_NOTE_GROUP)

    def test_a_block_by_choice_keeps_its_words(self):
        self.node()
        old = self.render()
        self.dev("d-00000001")["route"] = {"via": "block", "fail": "block"}
        self.assertEqual(xray.cut_note(old, self.render(), TAGS, owner=True), xray.CUT_NOTE)

    def test_apply_now_is_the_owner_the_collector_is_not(self):
        self.node()
        with mock.patch.object(xray, "apply", return_value={}) as ap, \
                mock.patch.object(exits, "decision", return_value=self.dec()):
            xray.apply_now(self.st, self.sec, self.w.runner, self.pool)
            self.assertIs(ap.call_args.kwargs.get("owner"), True)
            xray.apply_now(self.st, self.sec, self.w.runner, self.pool, owner=False)     # Z5: ``gw apply --auto``
            self.assertIs(ap.call_args.kwargs.get("owner"), False)
        want = {"st": self.st, "pool": self.pool, "decision": self.dec(), "seq": 1, "fp": "a"}
        with mock.patch.object(xray, "apply", return_value={}) as ap:
            collect._apply_xray(self.w.runner, want, [], lambda *a: None)
        self.assertFalse(ap.call_args.kwargs.get("owner", False))


class TrustTunnelExceptionTest(BridgeCase):
    """Z4 (decided 15.11): the bridge of TrustTunnel (a whole tag) is no reason for the owner's restart — its users
    were not cut before LV8 either; README says so, the card names TrustTunnel."""

    def test_a_tt_device_left_without_an_exit_restarts_nothing(self):
        self.tt_node(socks=False)
        for d in self.st["gateway"]["devices"]:
            d["rules"] = "all_exit"
        tags, whole = xray.hot_tags(self.st, self.sec), xray.whole_tags()
        self.assertEqual(whole, ("gw-tt",))
        old = self.render()
        dead = self.render(self.dec(steps={"d-00000001": "last_block"}))
        tt = [r for r in dead["routing"]["rules"] if r.get("user") == ["telefon-0001"] and "gw-tt" in r["inboundTag"]
              and "domain" not in r and "ip" not in r]
        self.assertEqual([r.get("outboundTag") for r in tt], [xray.FAIL_BLOCK])    # the TT user is on «блок» now
        self.assertEqual(xray._owner_fail(old, dead, tags), {"telefon-0001"})       # the bridge counted alone …
        plan = xray.hot_plan(old, dead, tags, modes=xray.add_modes(self.st, self.sec), whole=whole, owner=True)
        self.assertIsNotNone(plan)                                                  # … never by the hot path: live
        self.assertFalse(xray.leaves(old, dead, tags, owner=True, whole=whole))
        self.assertIsNone(xray.cut_note(old, dead, tags, owner=True, whole=whole))

    def test_apply_owner_keeps_tt_live(self):
        self.tt_node(socks=False)
        for d in self.st["gateway"]["devices"]:
            d["rules"] = "all_exit"
        xray.apply(self.st, self.sec, self.w.runner, self.pool, self.dec(), seq=1, fp="a")
        dead = self.dec(steps={"d-00000001": "last_block"})
        res = xray.apply(self.st, self.sec, self.w.runner, self.pool, dead, seq=2, fp="b", owner=True)
        self.assertEqual((res["changed"], res["restarted"]), (True, False))
        self.assertNotIn("notes", res)


class AutoApplyTest(SubsCase):
    """Z5: a refresh of a subscription is no change of the owner — its ``gw apply`` (install.sh k3_gw_pool_changed,
    under the environment the refresh gave the script) is ``--auto``: ``apply_now(owner=False)``."""

    def test_refresh_says_auto_add_and_delete_do_not(self):
        self.add(IP_URL, b64([VLESS_A, VLESS_B]))
        self.feed.bodies[IP_URL] = b64([VLESS_B])
        self.refresh()
        self.add("https://sub.example.com/x", b64([VLESS_A]))
        envs = [(a[1], e.get(ops.AUTO_ENV)) for a, e in self.w.runner.envs if a[1:2] == ["--egress-replace"]]
        self.assertEqual(envs, [("--egress-replace", None), ("--egress-replace", "1"), ("--egress-replace", None)])
        exitsubs.delete(self.w.runner, "sub.example.com")
        self.assertIsNone([e for a, e in self.w.runner.envs if a[1:2] == ["--egress-replace"]][-1].get(ops.AUTO_ENV))

    def test_ru_file_too(self):
        exitsubs.write_pool(self.w.runner, "ru", [], [], set(), auto=True)
        got = [e for a, e in self.w.runner.envs if a[1:2] == ["--egress-ru-apply"]]
        self.assertEqual(got[-1].get(ops.AUTO_ENV), "1")

    def test_gw_apply_auto_flag_and_environment(self):
        seen = []
        with mock.patch.object(ops, "apply_all", lambda runner, owner=True: seen.append(owner) or {"warnings": []}), \
                mock.patch("sys.stdout", io.StringIO()):
            self.assertEqual(cli.main(["gw", "apply", "--json"]), 0)
            self.assertEqual(cli.main(["gw", "apply", "--auto", "--json"]), 0)
            with mock.patch.dict(os.environ, {ops.AUTO_ENV: "1"}):
                self.assertEqual(cli.main(["gw", "apply", "--json"]), 0)
        self.assertEqual(seen, [True, False, False])


@unittest.skipUnless(shutil.which("node"), "no node")
class CardNoteTest(unittest.TestCase):
    """The card of a device (and of its user) on the collector's «блок»: its open connections of xray live on."""

    def run_lang(self, rel):
        d = i18n(rel)
        return run_node("const DICT = %s;\n" % __import__("json").dumps(d, ensure_ascii=False) + """
const t = (k, v) => String(k in DICT ? DICT[k] : k).replace(/\\{(\\w+)\\}/g, (m, x) => (v && v[x] !== undefined ? String(v[x]) : m));
const S = { liveOk: true }, DASH = "—";
const routeGroups = () => [{ id: "main", label: "Основная" }];
const routeGroupLabel = (g) => (g ? g.label : "");
const fmtTs = () => "12:00";
const arr = (v) => (Array.isArray(v) ? v : []), R = { exits: { loaded: false } };
%s
const dev = (access) => ({ enabled: true, access, net: { group: "main", step: "last_block", since: 1 } });
const why = (access) => netMarks(dev(access), true)[0].why;
console.log(JSON.stringify({ vless: why(["wg", "vless", "socks5"]), wg: why(["wg"]), none: why(undefined),
  tt: why(["tt"]) }));
""" % (jsparts.function(read("app.js"), "netMarks") + "\n" + jsparts.function(read("app.js"), "groupDownSince")))

    def test_ru_and_en(self):
        ru = self.run_lang("i18n-ru.js")
        self.assertTrue(ru["vless"].endswith(" Открытые соединения VLESS/SOCKS5 могут дожить до переподключения."), ru)
        self.assertTrue(ru["tt"].endswith(" Открытые соединения TrustTunnel могут дожить до переподключения."), ru)
        self.assertNotIn("Открытые соединения", ru["wg"])
        self.assertEqual(ru["none"], ru["wg"])
        en = self.run_lang("i18n-en.js")
        self.assertTrue(en["vless"].endswith(" Open VLESS/SOCKS5 connections may live on until the app reconnects."), en)
        self.assertTrue(en["tt"].endswith(" Open TrustTunnel connections may live on until the app reconnects."), en)
        self.assertNotIn("Open ", en["wg"])
