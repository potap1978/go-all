"""3.3.7.26 — the backend leftovers of REV-25-release, the 3.3.7.25 stand and the hunts of 15.11 (branch fix-26-rest).
One class per item; each test fails on 40df6156 (3.3.7.25)."""

import json
import os
import re
import time
import unittest

from unittest import mock

from kaskad import errors
from kaskad.gw import dns, exit_tt, exits, net, policy as P, policy_ops as pops, ttnet, xray
from tests import test_gw_hy2 as hy2t
from tests.fakes_gw import VLESS_A, VLESS_B, awg_line, write_pool
from tests.gw import s1_xray
from tests.gw import test_s1_t10 as t10
from tests.gw import test_xray_fence_u1 as fu
from tests.serverlang import server

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CAT = os.path.join(ROOT, "lib", "kaskad", "i18n", "catalog", "%s", "gw_dns.json")
U = fu.XRAY_UID
TT_UID = 991                                           # the TT sidecar user (kaskad-ttc), another uid than xray's


def catalog(lang):
    with open(CAT % lang, encoding="utf-8") as f:
        return json.load(f)


class DnsWordsTest(unittest.TestCase):
    """REV-25 №2: «нет службы DNS для «Россия напрямую»» — the only DNS line of the gateway without «шлюза» (its EN,
    ``not_started_ru``, ``down_ru`` all say the gateway DNS); ``gone6`` the same. Every «no service» line names the
    gateway DNS, RU and EN."""

    def test_gone_lines_name_the_gateway_dns(self):
        for lang, head, word in (("ru", "нет службы DNS", "нет службы DNS шлюза"),
                                 ("en", "no service of the", "no service of the gateway DNS")):
            cat = catalog(lang)
            gone = {k: v for k, v in cat.items() if v.startswith(head)}
            self.assertEqual(sorted(gone), ["gw_dns.gone6", "gw_dns.gone_ru"], lang)
            for k, v in gone.items():
                with self.subTest(lang=lang, key=k):
                    self.assertTrue(v.startswith(word), v)
        self.assertIn("нет службы DNS шлюза для «Россия напрямую» ({units})", catalog("ru")["gw_dns.gone_ru"])


class DnsPortsReservedTest(hy2t.Hy2Case):
    """REV-25 №3: the reserved words named 5354 of kaskad-dns only. An inbound put on 5394 while nobody is «Россия
    напрямую» (kaskad-gw-dnsru not running — ``ss`` shows nothing there) made the later unit fail to bind. Every
    dnsmasq port of the gateway is refused with the dnsmasq word, nothing listening."""

    def test_an_inbound_on_a_gateway_dns_port_is_refused(self):
        self.install()
        before = self.rec()["port"]
        for port in (5354, 5364, 5374, 5384, 5394, 5395):
            with self.subTest(port=port):
                rc, doc, err = self.run_json("gw", "inbound", "port", "hy2", str(port))
                self.assertEqual(rc, errors.CONFLICT, (port, doc))
                self.assertIn("DNS шлюза (dnsmasq)", json.dumps(doc, ensure_ascii=False) + err)
        self.assertEqual(self.rec()["port"], before)
        self.assertEqual(sorted(set((dns.PORT, dns.PORT_DIRECT, dns.PORT6, dns.PORT_DIRECT6, dns.PORT_RU,
                                     dns.PORT_RU6))), [5354, 5364, 5374, 5384, 5394, 5395])
        rc, doc, err = self.run_json("gw", "inbound", "port", "hy2", "5396")            # the next one is free
        self.assertEqual(rc, 0, err)


class RestartLineTest(s1_xray.S1Case):
    """Stand 3.3.7.25 6-1: ``gw exit-del`` of the last exit of «Основная» restarted the gateway xray (every VLESS,
    SOCKS5, Hysteria2 connection of the node dropped) without a word in kaskad.log, while ``exit-add`` said its hot
    apply. The restart is on purpose (LV8: the devices of the group go to «блок», what they have open must go — the
    API cannot cut a user's connections), so it stays; the journal says why, RU and EN. A hot apply says no restart."""

    def journal(self):
        p = self.path("/var/log/kaskad.log")
        return self.read("/var/log/kaskad.log") if os.path.exists(p) else ""

    def lines(self, since):
        return [ln for ln in self.journal()[since:].splitlines() if "GW xray: " in ln]

    def setup_node(self):
        self.node()
        for d in self.st["gateway"]["devices"]:
            d["rules"] = "all_exit"                                       # no lists: only the chains change
        xray.apply(self.st, self.sec, self.w.runner, self.pool, self.dec(), seq=1, fp="a")

    def exit_deleted(self, lang):
        """VLESS_A (line 1) deleted: its devices d1 and d3 left without an exit go to «блок» (the owner's change)."""
        with server(lang):
            self.setup_node()
            n = len(self.journal())
            write_pool([awg_line(1, name="Amsterdam"), VLESS_B])
            pool = exits.pool(self.w.runner)
            dead = self.dec(states={self.bid: "ok"}, pins={"d-00000002": self.bid},
                            steps={"d-00000001": "last_block", "d-00000003": "last_block"}, gw_all=exits.tag(self.bid))
            res = xray.apply(self.st, self.sec, self.w.runner, pool, dead, seq=2, fp="b", owner=True)
            self.assertEqual((res["changed"], res["restarted"]), (True, True))
            self.assertEqual(res["notes"], [xray.CUT_NOTE_GROUP])
            got = self.lines(n)
            self.assertEqual(len(got), 1, got)
            return got[0]

    def test_exit_deleted_group_left_without_exits_ru(self):
        self.assertIn("GW xray: перезапуск — группа осталась без выходов, её устройства перешли в «блок» — их открытые "
                      "подключения закрыты сразу", self.exit_deleted("ru"))

    def test_exit_deleted_group_left_without_exits_en(self):
        self.assertIn("GW xray: restart — a group was left without exits, its devices went to “Block” — their open "
                      "connections are closed at once", self.exit_deleted("en"))

    def test_the_last_exit_gone_says_the_base(self):
        self.setup_node()
        n = len(self.journal())
        write_pool([])
        res = xray.apply(self.st, self.sec, self.w.runner, [], s1_xray.decision(), seq=2, fp="b", owner=True)
        self.assertTrue(res["restarted"])
        got = self.lines(n)
        self.assertEqual(len(got), 1, got)
        self.assertIn("GW xray: перезапуск — изменилась основа конфига", got[0])

    def test_hot_apply_says_no_restart_and_unknown_codes_read_other(self):
        self.setup_node()
        n = len(self.journal())
        write_pool([VLESS_A, awg_line(2, name="Amsterdam")])
        pool = exits.pool(self.w.runner)
        res = xray.apply(self.st, self.sec, self.w.runner, pool,
                         self.dec(states={self.vid: "ok", self.aid: "ok"}, pins={"d-00000001": self.vid,
                                  "d-00000002": self.vid, "d-00000003": self.vid}), seq=2, fp="b", owner=True)
        self.assertEqual((res["restarted"], bool(res.get("hot"))), (False, True))
        got = self.lines(n)
        self.assertEqual(len(got), 1, got)
        self.assertIn("без перезапуска", got[0])
        with mock.patch.object(xray.util, "log_action") as log:
            xray.restart_line("nope")
            xray.restart_line(None)
        self.assertEqual([c.args[0] for c in log.call_args_list],
                         ["GW xray: перезапуск — изменения, которые без перезапуска не применить"] * 2)

    def new_binary(self, lang):
        """REV-26-rest F3: the same config, a new xray copied (the pinned version came) — a restart that said nothing."""
        with server(lang):
            self.setup_node()
            n = len(self.journal())
            real = xray._install_binary
            with mock.patch.object(xray, "_install_binary", lambda runner: (real(runner)[0], True)):
                res = xray.apply(self.st, self.sec, self.w.runner, self.pool, self.dec(), seq=2, fp="a")
            self.assertEqual((res.get("changed"), res.get("binary"), res["restarted"]), (False, True, True), res)
            return self.lines(n)

    def test_a_new_binary_says_it_ru(self):
        self.assertEqual([ln.split("GW xray: ", 1)[1] for ln in self.new_binary("ru")],
                         ["перезапуск — обновлена сама программа xray — запускается её новая версия"])

    def test_a_new_binary_says_it_en(self):
        self.assertEqual([ln.split("GW xray: ", 1)[1] for ln in self.new_binary("en")],
                         ["restart — xray itself was updated — its new version is started"])


class GroupByNameTest(t10.T10Case):
    """U-20 (HUNT-user 15.11): ``kaskadctl gw group-del u4-grp`` (the name) answered «Уже удалено в другом месте —
    обновите страницу» while the group was there; only ``g-…`` worked. Every command that takes a group of exits takes
    its name too (one resolver, ``cli_policy.group_ref``); none — the words of a terminal, the code and ``data.gone`` of
    before; a name two groups share — USAGE with the ids."""

    def test_the_name_works_like_the_id(self):
        gid = self.group("u4-grp")
        pops.exit_move(self.w.runner, self.vid, gid)
        rc, doc, err = self.run_json("gw", "policy", "--group", "U4-GRP")
        self.assertEqual(rc, 0, err)
        self.assertEqual([g["id"] for g in doc["policy"]["groups"]], [gid])
        rc, doc, err = self.run_json("gw", "group-flap-standby", "u4-grp", "off", "--dry")
        self.assertEqual(rc, 0, err)
        rc, doc, err = self.run_json("gw", "exit-move", self.vid, "--group", "Основная", "--yes")
        self.assertEqual(rc, 0, err)
        self.assertEqual(P.group_of(self.pol(), self.vid)["id"], "main")
        pops.exit_move(self.w.runner, self.vid, gid)
        rc, doc, err = self.run_json("gw", "group-del", "u4-grp", "--exits-to", "Main", "--yes")
        self.assertEqual(rc, 0, err)
        self.assertIsNone(P.group(self.pol(), gid))
        self.assertEqual(P.group_of(self.pol(), self.vid)["id"], "main")
        gid = self.group("Стриминг")
        from kaskad.gw import ops, mip
        with mock.patch.object(ops, "exit_add", return_value={"ok": True, "added": [], "results": [], "warnings": [],
                                                              "text": "ok"}) as add, self.stdin("vless://x@h:1\n"):
            rc, doc, err = self.run_json("gw", "exit-add", "--group", "стриминг")
        self.assertEqual(rc, 0, err)
        self.assertEqual(add.call_args.kwargs["group"], gid)
        with mock.patch.object(mip, "set_src", return_value={"ok": True, "text": "ok"}) as src:
            self.run_json("gw", "addresses", "exit", "--group", "Стриминг", "main")
        self.assertEqual(src.call_args.kwargs["group"], gid)

    def test_none_or_two_say_it_in_the_words_of_a_terminal(self):
        for lang, want in (("ru", "Группы выходов «нет-такой» нет. Список: kaskadctl gw groups"),
                           ("en", "No group of exits “нет-такой”. List: kaskadctl gw groups")):
            with server(lang):
                rc, doc, err = self.run_json("gw", "group-del", "нет-такой", "--yes")
            self.assertEqual(rc, errors.CONFLICT, doc)                 # the code of a group gone, as before
            self.assertTrue(doc.get("gone") or (doc.get("data") or {}).get("gone"), doc)
            text = json.dumps(doc, ensure_ascii=False) + err
            self.assertIn(want, text)
            self.assertNotIn("обновите страницу", text)
            self.assertNotIn("refresh the page", text)
        a = self.group("Дубль")
        b = pops.group_add(self.w.runner, "дубль", allow_duplicate=True)["id"]
        rc, doc, err = self.run_json("gw", "group-flap-standby", "ДУБЛЬ", "on", "--dry")
        self.assertEqual(rc, errors.USAGE, doc)
        self.assertIn("%s, %s" % (a, b), json.dumps(doc, ensure_ascii=False) + err)
        rc, doc, err = self.run_json("gw", "group-flap-standby", b, "on", "--dry")     # the id — always
        self.assertEqual(rc, 0, err)
        rc, doc, err = self.run_json("gw", "group-del", a, "--reassign", "direct", "--exits-to", "main", "--dry")
        self.assertEqual(rc, 0, err)                                   # «direct» of --reassign is no group

    def test_an_id_that_is_another_groups_name_is_refused(self):
        """REV-26-rest F5: the id of one group that is the name of another — the id won without a word (``policy g-…``
        acted on the first while the owner may mean the second). Now USAGE in the words of a terminal, RU and EN; the
        other group by its id, and an id that is its own group's name (main / «Main») work as before."""
        a = self.group("Первая")
        b = self.group(a.upper())                                      # named as the id of the first
        for lang, want in (("ru", "«%s» — id одной группы выходов и имя другой (%s): укажите id другой группы или "
                                  "переименуйте её в панели" % (a, b)),
                           ("en", "“%s” is the id of one group of exits and the name of another (%s): give the other "
                                  "group’s id or rename it in the panel" % (a, b))):
            with server(lang):
                rc, doc, err = self.run_json("gw", "group-flap-standby", a, "on", "--dry")
            self.assertEqual(rc, errors.USAGE, doc)
            self.assertIn(want, json.dumps(doc, ensure_ascii=False) + err)
        rc, doc, err = self.run_json("gw", "group-flap-standby", b, "on", "--dry")
        self.assertEqual(rc, 0, err)
        rc, doc, err = self.run_json("gw", "policy", "--group", "main")
        self.assertEqual(rc, 0, err)
        self.assertEqual([g["id"] for g in doc["policy"]["groups"]], ["main"])


class UlaKeepTest(fu._Fence):
    """REV-26 U1-b: ``xray_fence6`` dropped fc00::/7 with no exception — an xray exit WRITTEN at a ULA address (an
    overlay, a hoster's ULA) broke, while IPv4 private literals are kept (``xkeep``). Now ``xkeep6``: the ULA literals of
    the xray exits, never one in the devices' /48, never link-local; names are not looked up (xray asks IPv4 for them)."""

    def pool(self):
        own = str(net.own6(self.st)[0].network_address).rstrip(":") + "::7"              # inside the devices' /48
        return [fu._x("[fd00::5]"), fu._x("fd00:0:0:1::9"), fu._x(own), fu._x("fe80::1"), fu._x("2001:db8::1"),
                fu._x("exit.lan"), {"kind": "awg", "outbound": {"settings": {"address": "fd00::77"}}}]

    def test_the_ula_literal_of_an_exit_is_kept_the_devices_never(self):
        keep = net.xray_private_servers6(self.pool(), net.own6(self.st))
        self.assertEqual(keep, ["fd00::5", "fd00:0:0:1::9"])
        six = net.rules6_out(fu.XRAY_UID, None, keep)
        self.assertIn("ip6 daddr != { fd00::5, fd00:0:0:1::9 }", six[1])
        sets = {"local": fu.LOCAL}
        own = str(net.own6(self.st)[0].network_address) + "7"
        for daddr, want in (("fd00::5", "accept"), ("fd00:0:0:1::9", "accept"), ("fd00::6", "drop"),
                            (own, "drop"), ("fe80::1", "drop"), ("2001:db8::1", "accept")):
            self.assertEqual(fu.verdict(six, sets, fu.pkt(daddr, 443)), want, daddr)
        self.assertEqual(net.rules6_out(fu.XRAY_UID)[1:], net.xray_fence6(fu.XRAY_UID))      # no st: no keep

    def test_the_plan_and_every_drawing_carry_it(self):
        with mock.patch.object(net.exits, "current", lambda st, runner=None: (self.pool(), {})):
            p = self.plan()
            self.assertEqual(p["xkeep6"], ["fd00::5", "fd00:0:0:1::9"])
            self.assertEqual(net.xray_keep6(self.st), p["xkeep6"])          # the repair of the ip6 table: the same
            drawn = net.rules6_out(fu.XRAY_UID, self.st)                     # no plan given: read from the pool
        self.assertIn("ip6 daddr != { fd00::5, fd00:0:0:1::9 }", drawn[1])
        with mock.patch.object(net.exits, "current", side_effect=RuntimeError("pool unreadable")):
            self.assertEqual(net.xray_keep6(self.st), [])                    # never raises: the fence closed


class KeepDriftTest(fu._Fence):
    """REV-26 U1-e: ``verify`` counted the rules of gw_out only — another set of addresses the fence of xray leaves open
    (``xkeep``) with the same count went unseen. Now the live keep is compared with the plan's (IPv4) and the ULA keep
    of gw_out6 likewise (``ip6_problems``)."""

    def live_rule(self, keep):
        return net_rule_exprs(net.xray_fence(fu.XRAY_UID, keep)[1])

    def test_fence_keep_reads_the_rule(self):
        self.assertEqual(net.fence_keep(self.live_rule(["10.0.0.5", "100.64.1.2"]), "ip", U), {"10.0.0.5", "100.64.1.2"})
        self.assertEqual(net.fence_keep(self.live_rule([]), "ip", U), set())
        self.assertIsNone(net.fence_keep([{"match": {"op": "==", "left": {"meta": {"key": "skuid"}}, "right": U}}], "ip", U))
        one = [{"match": {"op": "==", "left": {"meta": {"key": "skuid"}}, "right": 990}},
               {"match": {"op": "==", "left": {"payload": {"protocol": "ip", "field": "daddr"}}, "right": "@gw_priv"}},
               {"match": {"op": "!=", "left": {"payload": {"protocol": "ip", "field": "daddr"}},
                          "right": {"prefix": {"addr": "127.0.0.0", "len": 8}}}},
               {"match": {"op": "!=", "left": {"payload": {"protocol": "ip", "field": "daddr"}}, "right": "10.0.0.5"}}]
        self.assertEqual(net.fence_keep(one, "ip", U), {"10.0.0.5"})                  # nft prints one element without braces

    def test_a_changed_keep_is_a_problem_same_count_or_not(self):
        p = self.plan(xkeep=["10.0.0.5"])
        live = {"rules": {"gw_out": [self.live_rule(["10.0.0.9"])]}}
        got = net._xkeep_drift(live, p)
        self.assertIn("10.0.0.9", got)
        self.assertIn("10.0.0.5", got)
        self.assertIsNone(net._xkeep_drift({"rules": {"gw_out": [self.live_rule(["10.0.0.5"])]}}, p))
        net._XKEEP_FAIL["exit.lan"] = time.monotonic() + 60                  # a name failing now: an extra one waits
        self.addCleanup(net._XKEEP_FAIL.clear)
        self.assertIsNone(net._xkeep_drift({"rules": {"gw_out": [self.live_rule(["10.0.0.5", "10.1.2.3"])]}}, p))
        self.assertIsNotNone(net._xkeep_drift({"rules": {"gw_out": [self.live_rule([])]}}, p))   # a missing one: always
        self.assertIsNone(net._xkeep_drift(live, dict(p, uid=None)))         # no fence wanted: the count says it

    def test_verify_says_it(self):
        p = self.plan(xkeep=["10.0.0.5"])
        with mock.patch.object(net, "plan", lambda st, *a, **kw: p):
            probs = net.verify(self.st, {"rules": {"gw_out": [self.live_rule([])]}, "chain_info": {}, "set_info": {}})
        self.assertIn("ограда xray в gw_out пропускает частные адреса пусто, а нужно 10.0.0.5", probs)

    def test_ip6_reads_and_compares_the_keep(self):
        self.assertEqual(net.fence_keep(net_rule_exprs(net.xray_fence6(U, ["fd00::5"])[0]), "ip6", U),
                         {"fd00::5"})
        self.assertEqual(net.fence_keep(net_rule_exprs(net.xray_fence6(U)[0]), "ip6", U), set())
        self.assertIsNone(net.fence_keep(net_rule_exprs(net.xray_fence6(U)[1]), "ip6", U))   # the own-IP rule

    def test_ip6_problems_after_the_pool_changed(self):
        self.w.users.uids[net.XRAY_USER] = fu.XRAY_UID
        pool = [fu._x("fd00::5")]
        with mock.patch.object(net.exits, "current", lambda st, runner=None: (list(pool), {})):
            net.apply_ip6(self.w.runner, self.st)
            live = net.read_ip6(self.w.runner)
            self.assertEqual(live.get("out_keep6"), {"fd00::5"})
            self.assertEqual([x for x in net.ip6_problems(self.st, self.w.runner) if "xray" in x], [])
            pool[:] = [fu._x("fd00::6")]                                     # the key now says another ULA server
            got = [x for x in net.ip6_problems(self.st, self.w.runner) if "ограда xray" in x]
        self.assertEqual(got, ["ограда xray в ip6 gw_out6 пропускает адреса fd00::5, а нужно fd00::6"])

    def tt_world(self, pool, xray_user=True):
        """REV-26-rest F1: a TT sidecar user (exit_tt.nft_rules «out6») next to xray — its fence has the shape of xray's
        and stands after it in gw_out6. ``pool`` — the xray exits (a list the test may change)."""
        self.w.users.uids[exit_tt.USER] = TT_UID
        if xray_user:
            self.w.users.uids[net.XRAY_USER] = U
        else:
            self.w.users.uids.pop(net.XRAY_USER, None)
        for p in (mock.patch.object(exit_tt, "_getpwnam", self.w.users.getpwnam),
                  mock.patch.object(net.exits, "current", lambda st, runner=None: (list(pool), {}))):
            p.start()
            self.addCleanup(p.stop)
        self.assertTrue(ttnet.out6_rules(self.st, {"uid": U}))               # the TT fence is in gw_out6

    def xray_lines(self):
        return [x for x in net.ip6_problems(self.st, self.w.runner) if "xray" in x]

    def test_the_fence_of_trusttunnel_is_not_the_keep_of_xray(self):
        """F1: read_ip6 took the TT fence's empty keep — a false «пусто, а нужно fd00::5» (and a repair of the ip6
        table) every round next to a ULA xray exit."""
        self.tt_world([fu._x("fd00::5")])
        net.apply_ip6(self.w.runner, self.st)
        self.assertEqual(net.read_ip6(self.w.runner)["out_keep6"], {"fd00::5"})
        self.assertEqual(self.xray_lines(), [])

    def test_a_keep_of_xray_too_open_is_seen_next_to_trusttunnel(self):
        """F1: the TT fence after xray's hid a keep of xray left open — the drift U1-e is about."""
        pool = [fu._x("fd00::5"), fu._x("fd00::6")]
        self.tt_world(pool)
        net.apply_ip6(self.w.runner, self.st)
        pool[:] = [fu._x("fd00::5")]                                         # the table keeps one more than wanted
        self.assertEqual(self.xray_lines(),
                         ["ограда xray в ip6 gw_out6 пропускает адреса fd00::5, fd00::6, а нужно fd00::5"])

    def test_no_user_of_xray_no_keep_next_to_trusttunnel(self):
        """F1: without xray's user there is no fence of it — the TT fence is never read as one."""
        self.tt_world([fu._x("fd00::5")], xray_user=False)
        net.apply_ip6(self.w.runner, self.st)
        self.assertNotIn("out_keep6", net.read_ip6(self.w.runner))
        self.assertEqual(self.xray_lines(), [])

    def test_fence_keep_takes_the_uid_of_xray_alone(self):
        with mock.patch.object(exit_tt, "uid", lambda: TT_UID):
            tt = exit_tt.nft_rules(self.st, {"uid": U})["out6"]
        rule = [r for r in tt if "ip6 daddr {" in r][0]
        self.assertEqual(net.fence_keep(net_rule_exprs(rule), "ip6", TT_UID), set())    # the shape alone matches
        self.assertIsNone(net.fence_keep(net_rule_exprs(rule), "ip6", U))
        x = net_rule_exprs(net.xray_fence6(U, ["fd00::5"])[0])
        self.assertIsNone(net.fence_keep(x, "ip6", None))                    # no user of xray: no fence of it
        self.assertIsNone(net.fence_keep(x, "ip6", TT_UID))
        self.assertIsNone(net.fence_keep(net_rule_exprs(net.xray_fence(TT_UID, ["10.0.0.5"])[1]), "ip", U))


class FenceHelperTest(unittest.TestCase):
    """REV-26-rest F8: ``fakes_gw.strip_xray_fence`` (the byte-for-byte checks of old releases) takes the fence of
    xray's user alone — in a JSON listing too, where it took the TT sidecar's fences of the same ranges as well."""

    def test_the_tt_fences_stay(self):
        from tests import fakes_gw
        xr = net.xray_fence(U, ["10.0.0.5"]) + net.xray_fence6(U, ["fd00::5"])
        with mock.patch.object(exit_tt, "uid", lambda: TT_UID):
            tt = exit_tt.nft_rules({}, {"uid": U})
        tt = tt["out"] + tt["out6"]
        self.assertEqual(len(tt), 6)
        doc = {"nftables": [{"rule": {"chain": "gw_out", "handle": i + 1, "expr": net_rule_exprs(r)}}
                            for i, r in enumerate(xr + tt)]}
        got, n = fakes_gw.strip_xray_fence(doc)
        self.assertEqual(n, len(xr))
        self.assertEqual([it["rule"]["expr"] for it in got["nftables"]], [net_rule_exprs(r) for r in tt])
        self.assertEqual(fakes_gw.strip_xray_fence("\n".join(xr + tt) + "\n"), ("\n".join(tt) + "\n", len(xr)))


def net_rule_exprs(rule):
    from tests import fakes_nft
    return fakes_nft.compile_rule(rule)[0]


if __name__ == "__main__":
    unittest.main()
