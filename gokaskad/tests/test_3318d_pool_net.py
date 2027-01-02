"""3.3.7.18 Г — «Сеть» протокола (SPEC-R1 F5, просьба владельца 06.11): своя /24 у протокола внутри сети шлюза.

Смена в «Настройках протокола» (``ops.inbound_settings(net=…)``): проверки (форма, /24, частная, внутри сети шлюза, не
/24 DNS, другой протокол — его своя сеть или стандартная, что-то сервера: маршрут, адрес, нога kawgN), перенос адресов
устройств с тем же номером, ``subnet`` записи, перенаправления портов, разрыв сессий старой /24, пометки «выдать заново»
у WireGuard/AmneziaWG, «Вернуть прежние» и откат через 2 мин (F7). Установка НОВОГО протокола — случайная свободная /24
(``addr.pick_pool``; генератор ``addr.POOL_RNG`` подменяется), работающие и переустановленные — прежние; смена сети
шлюза переносит и свои /24; копия с ними — ``KASKAD-BACKUP 2``; API, CLI. Каждый тест падает без правки 3.3.7.18 Г."""

import io
import ipaddress
import json
import os
import random
import unittest
from contextlib import redirect_stdout
from unittest import mock

from kaskad import backup, state
from kaskad.errors import USAGE, ConflictError, KaskadError
from kaskad.gw import addr, model, ops, pending, reissue
from tests.fakes_gw import register_dummies
from tests.test_backup import FakeOpenssl
from tests.test_r15_net_base import NetCase

RANDOM = {"KASKAD_POOL_PICK": ""}                       # the default of a real server: a random /24


class PoolCase(NetCase):
    def dummies(self):
        return register_dummies(("wg", {"ifaces": ["kgw-wg"]}),
                                ("awg2", {"default_port": 41023, "ifaces": ["kgw-awg2"]}),
                                ("sstp", {"default_port": 4433, "proto": "tcp"}),
                                ("l2tp", {"default_port": 1701}),
                                ("ikev2", {"default_port": 500, "dynamic": True}),
                                ("openvpn", {"default_port": 1194}),
                                ("ocserv", {"default_port": 8443, "proto": "tcp"}))

    def pools(self):
        return dict((model.gw(state.load())["net"].get("pools") or {}))

    def host(self, ip):
        return int(ipaddress.IPv4Address(ip)) & 0xff


class ChangeTest(PoolCase):
    def test_wg_moves_to_its_own_net(self):
        """WireGuard -> 10.77.42.0/24: the device keeps its host (.10 -> .10), ``subnet`` of the record follows, the other
        pools stay at their octets, the forward to the device moves, conntrack of the OLD /24 only, the hard mark «net»
        (the Address is in the file), the record «Вернуть прежние» with the pool. Before: «в следующем выпуске»."""
        with state.locked():
            st = state.load()
            st["forwards"] = [{"proto": "tcp", "port": 8080, "to": self.ip, "to_port": 80, "name": "", "origin": "k3",
                               "added": ""}]
            state.save(st)
        self.w.conntrack.calls[:] = []
        res = ops.inbound_settings(self.w.runner, "wg", net="10.77.42.0/24", yes=True)
        st = state.load()
        new_ip = "10.77.42.%d" % self.host(self.ip)
        self.assertEqual(self.dev(self.did)["ips"]["wg"], new_ip)
        self.assertEqual(model.inbound(st, "wg")["subnet"], "10.77.42.0/24")
        self.assertEqual(addr.subnet("wg", st), "10.77.42.0/24")
        self.assertEqual(self.pools(), {"wg": "10.77.42.0/24"})
        self.assertEqual((addr.subnet("awg2", st), addr.subnet("sstp", st)), ("10.77.3.0/24", "10.77.5.0/24"))
        self.assertEqual(st["forwards"][0]["to"], new_ip)
        self.assertIn(["-D", "-s", "10.77.1.0/24"], self.w.conntrack.calls)
        self.assertNotIn(["-D", "-s", "10.77.0.0/16"], self.w.conntrack.calls)
        marks = reissue.load()["wg"][self.did]
        self.assertEqual((marks["what"], marks["hard"]), (["net"], True))
        last = self.last()["wg"]
        self.assertEqual((last["old"], last["new"], last["pool"]), ({"net": "10.77.1.0/24"}, {"net": "10.77.42.0/24"},
                                                                    "wg"))
        self.assertEqual(res["changed"]["net"], {"old": "10.77.1.0/24", "new": "10.77.42.0/24"})
        self.assertEqual(model.validate(st), [])

    def test_plan_says_what_changes_and_asks(self):
        """«Что изменится»: what restarts, whom to give the keys again (WireGuard: hard), the devices that move; without
        ``yes`` — the plan and CONFLICT, nothing written."""
        before = state.load()
        plan = ops.inbound_settings(self.w.runner, "wg", net="10.77.42.0/24", dry=True)["plan"]
        self.assertEqual(plan["changed"]["net"]["new"], "10.77.42.0/24")
        self.assertEqual([r["word"] for r in plan["restart"]["rows"]], ["wg_net"])
        self.assertEqual([d["id"] for d in plan["reissue"]["hard"]], [self.did])
        self.assertTrue(plan["need_yes"])
        lines = " ".join(ops.plan_lines(plan))
        self.assertIn("выдайте им настройки заново", lines)
        self.assertIn("10.77.1.0/24 в 10.77.42.0/24", lines)
        with self.assertRaises(ConflictError) as cm:
            ops.inbound_settings(self.w.runner, "wg", net="10.77.42.0/24")
        self.assertEqual(cm.exception.data["need"], "yes")
        self.assertEqual(state.load(), before)

    def test_refusals_write_nothing(self):
        """The form, the size, a private range, the gateway network, the /24 of the DNS — USAGE with words; another
        protocol (its own /24 or the standard one of a protocol not installed), a route of the node (Docker), a leg kawgN
        — CONFLICT with the reason. Nothing written."""
        self.w.ip.routes["main"].append("10.77.20.0/24 dev docker0 proto kernel scope link src 10.77.20.1")
        self.w.ip.add_link("kawg7", "none", ["10.77.21.5/32"])
        before = state.load()
        for net, code, word in (("x", USAGE, "10.77.42.0/24"), ("10.77.42.5/24", USAGE, "10.77.42.0/24"),
                                ("10.77.42.0/23", USAGE, "/24"), ("10.77.0.0/24", USAGE, "DNS"),
                                ("192.168.5.0/24", USAGE, "Сеть шлюза"), ("8.8.8.0/24", USAGE, "частная"),
                                ("10.77.3.0/24", 3, "сеть Тестовый вход awg2"),
                                ("10.77.11.0/24", 3, "стандартная сеть Тестовый вход ocserv"),
                                ("10.77.20.0/24", 3, "docker0"), ("10.77.21.0/24", 3, "kawg7")):
            with self.assertRaises(KaskadError, msg=net) as cm:
                ops.inbound_settings(self.w.runner, "wg", net=net, yes=True)
            self.assertEqual(cm.exception.code, code, net)
            self.assertIn(word, str(cm.exception), net)
        self.assertEqual(state.load(), before)
        with self.assertRaises(KaskadError) as cm:                         # VLESS-like: no addresses of its own
            ops._net_pool(state.load(), "socks5")
        self.assertEqual(cm.exception.code, USAGE)

    def test_undo_brings_the_net_back(self):
        """«Вернуть прежние»: the old /24, the same hosts, ``pools`` gone (the state of before), the old /24 cut."""
        ops.inbound_settings(self.w.runner, "wg", net="10.77.42.0/24", yes=True)
        self.w.conntrack.calls[:] = []
        res = ops.inbound_settings_undo(self.w.runner, "wg", yes=True)
        st = state.load()
        self.assertEqual(self.dev(self.did)["ips"]["wg"], self.ip)
        self.assertNotIn("pools", model.gw(st)["net"])
        self.assertEqual(model.inbound(st, "wg")["subnet"], "10.77.1.0/24")
        self.assertEqual(res["undone"]["net"], {"old": "10.77.42.0/24", "new": "10.77.1.0/24"})
        self.assertIn(["-D", "-s", "10.77.42.0/24"], self.w.conntrack.calls)
        self.assertNotIn("wg", self.last())

    def test_undo_refused_when_the_old_net_is_taken(self):
        ops.inbound_settings(self.w.runner, "wg", net="10.77.42.0/24", yes=True)
        self.w.ip.routes["main"].append("10.77.1.0/24 dev docker0 proto kernel scope link src 10.77.1.1")
        with self.assertRaises(ConflictError) as cm:
            ops.inbound_settings_undo(self.w.runner, "wg", yes=True)
        self.assertEqual(cm.exception.data["why"], "net_busy")
        self.assertEqual(self.dev(self.did)["ips"]["wg"], "10.77.42.%d" % self.host(self.ip))

    def test_admin_through_the_protocol_waits_and_reverts(self):
        """The administrator connected through WireGuard (his device address): the change waits for a confirmation
        (F7); no confirmation — the timer brings the old /24 back."""
        res = ops.inbound_settings(self.w.runner, "wg", net="10.77.42.0/24", yes=True, who=self.admin())
        self.assertIsNotNone(res["pending"])
        self.assertEqual(res["plan"]["admin_hit"], "pool")
        done = pending.expire(self.w.runner, res["pending"]["token"], now=res["pending"]["deadline"] + 1)
        self.assertEqual(done["done"], "reverted")
        self.assertEqual(self.dev(self.did)["ips"]["wg"], self.ip)
        self.assertNotIn("pools", model.gw(state.load())["net"])

    def test_ppp_is_one_net_for_three(self):
        """SSTP, L2TP, PPTP share ``ppp``: the change from the window of SSTP moves the device of L2TP too, says so,
        needs no new keys (the server gives the address) and cuts the PPP sessions of the old /24 only."""
        ops.inbound_install(self.w.runner, "l2tp")
        d2 = ops.device_add(self.w.runner, self.uid, "Роутер", kind="router", platform="keenetic",
                            access=["l2tp"])["device"]["id"]
        old = self.dev(d2)["ips"]["ppp"]
        self.ppp = [("ppp0", "a", old), ("ppp1", "b", "10.77.9.10")]
        plan = ops.inbound_settings(self.w.runner, "sstp", net="10.77.55.0/24", dry=True)["plan"]
        self.assertIn("L2TP", " ".join(plan["warnings"]))
        self.assertEqual(plan["reissue"], {"hard": [], "soft": []})
        ops.inbound_settings(self.w.runner, "sstp", net="10.77.55.0/24", yes=True)
        st = state.load()
        self.assertEqual(self.dev(d2)["ips"]["ppp"], "10.77.55.%d" % self.host(old))
        self.assertEqual(model.inbound(st, "l2tp")["subnet"], "10.77.55.0/24")
        self.assertEqual(self.cut_ppp, [["ppp0", "soft"]])
        self.assertNotIn(d2, reissue.load().get("l2tp", {}))

    def test_openvpn_by_its_instance(self):
        ops.inbound_install(self.w.runner, "openvpn")
        d = ops.device_add(self.w.runner, self.uid, "Ноут", kind="laptop", platform="linux",
                           access=["openvpn"])["device"]["id"]
        ips = dict(self.dev(d)["ips"])
        with self.assertRaises(KaskadError) as cm:                         # two networks: which one
            ops.inbound_settings(self.w.runner, "openvpn", net="10.77.60.0/24", yes=True)
        self.assertEqual(cm.exception.code, USAGE)
        ops.inbound_settings(self.w.runner, "openvpn", net="10.77.60.0/24", net_proto="tcp", yes=True)
        now = self.dev(d)["ips"]
        self.assertEqual((now["ovpn_u"], now["ovpn_t"]), (ips["ovpn_u"], "10.77.60.%d" % self.host(ips["ovpn_t"])))
        self.assertEqual(self.pools(), {"ovpn_t": "10.77.60.0/24"})

    def test_random_and_default(self):
        """``--net random`` — a free /24 (the generator of addr), ``default`` — back to the octet."""
        with mock.patch.object(addr, "POOL_RNG", random.Random(3)):
            ops.inbound_settings(self.w.runner, "wg", net="random", yes=True)
        got = ipaddress.IPv4Network(self.pools()["wg"])
        self.assertTrue(got.subnet_of(ipaddress.IPv4Network("10.77.0.0/16")))
        self.assertNotIn(got, [addr.standard_net(p, state.load()) for p in addr.POOL_OCTET])
        ops.inbound_settings(self.w.runner, "wg", net="default", yes=True)
        self.assertEqual(self.pools(), {})
        self.assertEqual(self.dev(self.did)["ips"]["wg"], self.ip)


class InstallTest(PoolCase):
    def test_new_protocol_takes_a_random_free_net(self):
        """A new inbound: a random free /24 inside the network of the gateway (not its octet, not another pool, not the
        DNS) — the same one for the same generator; the protocols that work keep theirs."""
        st0 = state.load()
        nets, keys = ops._node_nets(self.w.runner)
        want = random.Random(7).choice(addr.free_pools(st0, "ocserv", nets, keys))
        with mock.patch.dict(os.environ, RANDOM), mock.patch.object(addr, "POOL_RNG", random.Random(7)):
            ops.inbound_install(self.w.runner, "ocserv")
        st = state.load()
        self.assertEqual(self.pools(), {"ocserv": str(want)})
        self.assertEqual(model.inbound(st, "ocserv")["subnet"], str(want))
        self.assertNotEqual(str(want), "10.77.11.0/24")
        self.assertEqual([addr.subnet(k, st) for k in ("wg", "awg2", "sstp")],
                         ["10.77.1.0/24", "10.77.3.0/24", "10.77.5.0/24"])
        nets_now = addr.pool_nets(st)
        for p, n in nets_now.items():
            if p != "ocserv":
                self.assertFalse(n.overlaps(want), p)
        self.assertFalse(want.overlaps(addr.dns_net(addr.base(st))))

    def test_route_of_the_node_is_avoided(self):
        """What the node holds is never chosen: every free /24 but one taken by a route — that one is not picked."""
        st0 = state.load()
        free = addr.free_pools(st0, "ocserv", *ops._node_nets(self.w.runner))
        for n in free[1:]:
            self.w.ip.routes["main"].append("%s dev docker0 proto kernel scope link src %s" % (n, n.network_address + 1))
        with mock.patch.dict(os.environ, RANDOM):
            ops.inbound_install(self.w.runner, "ocserv")
        self.assertEqual(self.pools(), {"ocserv": str(free[0])})

    def test_reinstall_and_shared_pool_keep_their_net(self):
        """A removed protocol comes back on its /24 (the settings given work again); L2TP joins the /24 of SSTP (one
        pool); IKEv2 (dynamic) gets one of its own."""
        with mock.patch.dict(os.environ, RANDOM), mock.patch.object(addr, "POOL_RNG", random.Random(1)):
            ops.inbound_install(self.w.runner, "ocserv")
            first = self.pools()["ocserv"]
            ops.inbound_uninstall(self.w.runner, "ocserv")
            with mock.patch.object(addr, "POOL_RNG", random.Random(99)):
                ops.inbound_install(self.w.runner, "ocserv")
            self.assertEqual(self.pools()["ocserv"], first)
            ops.inbound_install(self.w.runner, "l2tp")
            self.assertNotIn("ppp", self.pools())                         # SSTP holds the pool: it stays
            ops.inbound_install(self.w.runner, "ikev2")
        st = state.load()
        self.assertIn("ikev2", self.pools())
        self.assertEqual(model.inbound(st, "ikev2")["subnet"], self.pools()["ikev2"])

    def test_update_changes_no_net(self):
        """An update applies the state as it is: a gateway at its octets stays at them, ``pools`` never written."""
        with mock.patch.dict(os.environ, RANDOM):
            ops.apply_all(self.w.runner)
        st = state.load()
        self.assertNotIn("pools", model.gw(st)["net"])
        self.assertEqual(addr.subnet("wg", st), "10.77.1.0/24")

    def test_standard_mode_keeps_the_octet(self):
        with mock.patch.dict(os.environ, {"KASKAD_POOL_PICK": "standard"}):
            ops.inbound_install(self.w.runner, "ocserv")
        self.assertEqual(self.pools(), {})
        self.assertEqual(addr.subnet("ocserv", state.load()), "10.77.11.0/24")


class ReadAndBaseTest(PoolCase):
    def test_soft_read_of_a_bad_pool(self):
        """A /24 outside the base, the DNS /24, another pool's octet — not taken: the pool at its octet, named."""
        st = {"gateway": {"net": {"base": "10.77.0.0/16", "pools": {"wg": "10.88.1.0/24", "awg1": "10.77.0.0/24",
                                                                     "awg2": "10.77.5.0/24", "awg3": "10.77.77.0/24"}}}}
        self.assertEqual(addr.rejected_pools(st), {"wg": "10.88.1.0/24", "awg1": "10.77.0.0/24",
                                                   "awg2": "10.77.5.0/24"})
        self.assertEqual(addr.own_pools(st), {"awg3": "10.77.77.0/24"})
        self.assertEqual([addr.subnet(k, st) for k in ("wg", "awg1", "awg2", "awg3")],
                         ["10.77.1.0/24", "10.77.2.0/24", "10.77.3.0/24", "10.77.77.0/24"])

    def test_gateway_network_moves_the_own_nets(self):
        """F6 × F5: «Сеть шлюза» 10.77 -> 10.78 moves the own /24 by the same shift; «Вернуть прежние» of the protocol
        after it — «changed since», nothing written outside the base."""
        ops.inbound_settings(self.w.runner, "wg", net="10.77.42.0/24", yes=True)
        ops.net_base(self.w.runner, "10.78.0.0/16", yes=True)
        st = state.load()
        self.assertEqual(self.pools(), {"wg": "10.78.42.0/24"})
        self.assertEqual(self.dev(self.did)["ips"]["wg"], "10.78.42.%d" % self.host(self.ip))
        self.assertEqual(model.inbound(st, "wg")["subnet"], "10.78.42.0/24")
        with self.assertRaises(ConflictError) as cm:
            ops.inbound_settings_undo(self.w.runner, "wg", yes=True)
        self.assertEqual(cm.exception.data["why"], "moved")
        self.assertEqual(self.pools(), {"wg": "10.78.42.0/24"})
        self.assertEqual(model.validate(state.load()), [])

    def test_enable_moves_pools_of_inbounds_installed_while_off(self):
        st = {"gateway": {"net": {"pools": {"ocserv": "10.77.200.0/24"}}, "devices": []}}
        addr.rebase(st, "10.77.0.0/16", "10.79.0.0/16")
        self.assertEqual(st["gateway"]["net"]["pools"], {"ocserv": "10.79.200.0/24"})


class BackupTest(PoolCase):
    def test_copy_with_own_nets_is_version_2(self):
        """A copy with own /24: «KASKAD-BACKUP 2» — an older Kaskad refuses it in words («от более новой версии») instead
        of restoring the devices outside its networks; without — «KASKAD-BACKUP 1» as before; this version reads both."""
        pw = "parol-dlya-testa-1"
        self.w.runner.binaries.add("openssl")
        self.w.runner.on(["openssl"], FakeOpenssl(self.w.runner))
        self.assertTrue(backup.export(self.w.runner, pw)["text"].startswith("KASKAD-BACKUP 1\n"))
        ops.inbound_settings(self.w.runner, "wg", net="10.77.42.0/24", yes=True)
        text2 = backup.export(self.w.runner, pw)["text"]
        self.assertTrue(text2.startswith("KASKAD-BACKUP 2\n"))
        doc = backup.unseal(self.w.runner, text2, pw)
        st = json.loads(doc["files"][backup.F_STATE])
        self.assertEqual(st["gateway"]["net"]["pools"], {"wg": "10.77.42.0/24"})
        # an older version: its MAGIC only — the line of the newer copy is its own refusal
        with mock.patch.object(backup, "MAGICS", ("KASKAD-BACKUP 1",)):
            with self.assertRaises(KaskadError) as cm:
                backup.header_of(text2)
        self.assertIn("2", str(cm.exception))

    def test_a_copy_without_the_gateway_stays_version_1(self):
        """REV-3318-post-stand П-5: the line goes by what the COPY holds — own /24 on the node, the copy of the
        forwards only (no part «gateway»): «KASKAD-BACKUP 1», an older Kaskad takes it."""
        pw = "parol-dlya-testa-1"
        self.w.runner.binaries.add("openssl")
        self.w.runner.on(["openssl"], FakeOpenssl(self.w.runner))
        ops.inbound_settings(self.w.runner, "wg", net="10.77.42.0/24", yes=True)
        self.assertTrue(addr.own_pools(state.load()))
        self.assertTrue(backup.export(self.w.runner, pw, parts=["forwards"])["text"].startswith("KASKAD-BACKUP 1\n"))
        self.assertTrue(backup.export(self.w.runner, pw, parts=["gateway"])["text"].startswith("KASKAD-BACKUP 2\n"))

    def test_preview_blocks_a_copy_whose_networks_cannot_be_taken(self):
        """The import: an own /24 this version does not take, or the network of the copy taken here — said before
        anything of this node goes."""
        g = {"enabled": True, "net": {"base": "10.77.0.0/16", "pools": {"wg": "10.99.1.0/24"}}}
        self.assertIn("10.99.1.0/24", " ".join(backup._net_blockers(self.w.runner, g)))
        self.w.ip.routes["main"].append("10.77.0.0/16 dev docker0 proto kernel scope link src 10.77.0.1")
        g = {"enabled": True, "net": {"base": "10.77.0.0/16", "pools": {"wg": "10.77.42.0/24"}}}
        self.assertIn("docker0", " ".join(backup._net_blockers(self.w.runner, g)))
        self.assertEqual(backup._net_blockers(self.w.runner, dict(g, enabled=False)), [])


class ApiCliTest(PoolCase):
    def test_api_offer_and_apply(self):
        doc = self.ok("GET", "/api/gw/inbounds/wg/net?net=10.77.3.0/24")
        self.assertEqual((doc["cur"], doc["check"]["free"]), ("10.77.1.0/24", False))
        self.assertIn("awg2", doc["check"]["why"])
        self.assertTrue(self.ok("GET", "/api/gw/inbounds/wg/net?net=10.77.42.0/24")["check"]["free"])
        self.assertIn("/24", self.ok("GET", "/api/gw/inbounds/wg/net?random=1")["net"])
        view = self.ok("GET", "/api/gw/inbounds/wg/settings")
        self.assertEqual(view["net"]["pools"][0]["cur"], "10.77.1.0/24")
        self.assertEqual(view["net"]["prefix"], "10.77.")
        dry = self.ok("PUT", "/api/gw/inbounds/wg/settings", {"net": "10.77.42.0/24", "dry": True})
        self.assertEqual(dry["plan"]["changed"]["net"]["new"], "10.77.42.0/24")
        self.ok("PUT", "/api/gw/inbounds/wg/settings", {"net": "10.77.42.0/24", "yes": True, "ver": view["ver"]})
        self.assertEqual(self.pools(), {"wg": "10.77.42.0/24"})
        self.err(400, "GET", "/api/gw/inbounds/wg/net?proto=xx")
        self.err(400, "PUT", "/api/gw/inbounds/sstp/settings", {"net": "10.77.43.0/24", "net_proto": "udp",
                                                                 "ver": "x", "dry": True})

    def test_cli_set_and_show(self):
        from kaskad import cli as kcli
        out = io.StringIO()
        with redirect_stdout(out):
            rc = kcli.main(["gw", "inbound", "set", "wg", "--net", "10.77.42.0/24", "--dry"])
        self.assertEqual(rc, 0)
        self.assertIn("сеть 10.77.1.0/24 → 10.77.42.0/24", out.getvalue())
        with redirect_stdout(io.StringIO()):
            self.assertEqual(kcli.main(["gw", "inbound", "set", "wg", "--net", "10.77.42.0/24", "--yes"]), 0)
        out = io.StringIO()
        with redirect_stdout(out):
            kcli.main(["gw", "inbound", "show", "wg"])
        self.assertIn("10.77.42.0/24 (своя; стандартная — 10.77.1.0/24)", out.getvalue())
        out = io.StringIO()                              # what the SSH menu reads (install.sh k3_gw_proto_net)
        with redirect_stdout(out):
            kcli.main(["gw", "inbound", "show", "wg", "--json"])
        net = json.loads(out.getvalue())["net"]
        self.assertEqual(net["prefix"], "10.77.")
        self.assertEqual([(p["pool"], p["proto"], p["cur"]) for p in net["pools"]], [("wg", None, "10.77.42.0/24")])


class PanelJsTest(unittest.TestCase):
    """The window in node (the pure parts of app.js): the groups of the block «Сеть» from the answer of the server, the
    body of the request (one network per application, OpenVPN — ``net_proto``), «Вернуть прежние: сеть …», the diff and
    «Скачать мои новые настройки» with the network; the IPv4 field goes into the block «Сеть» of pages/v6.js."""

    def test_body_and_words(self):
        from tests import jsparts
        from tests.test_r15_view import CONSTS, STUBS, read, run_node
        js = read("app.js")
        funcs = ("psMtuCheck", "psPortVal", "psNetGroups", "psNetVal", "psBody", "psUndoWhat", "psDiff", "psIssueBody")
        parts = "\n".join([STUBS % read("i18n-ru.js")] + [jsparts.const(js, n) for n in CONSTS] +
                          [jsparts.function(js, n) for n in funcs])
        out = run_node(parts + r"""
const view = { net: { prefix: "10.77.", shared: [], pools: [
  { pool: "ovpn_u", proto: "udp", cur: "10.77.9.0/24", std: "10.77.9.0/24", own: false, octet: 9 },
  { pool: "ovpn_t", proto: "tcp", cur: "10.77.60.0/24", std: "10.77.10.0/24", own: true, octet: 60 }] } };
const gs = psNetGroups(view).map((g) => Object.assign(g, { sel: "cur", oct: "", chk: null, rnd: null }));
const at = (i, o) => gs.map((g, j) => (j === i ? Object.assign({}, g, o) : g));
const b = (nets) => psBody({ groups: [], mtu: null, tls: null, nets });
console.log(JSON.stringify({ groups: gs.map((g) => [g.key, g.cap, g.prefix, g.cur]), none: b(gs), own: b(at(0, { sel: "own", oct: "42" })),
  bad: b(at(0, { sel: "own", oct: "256" })), empty: b(at(0, { sel: "own", oct: "" })), busy: b(at(1, { sel: "own", oct: "42", chk: { bad: true } })),
  cur: b(at(0, { sel: "own", oct: "9" })), rnd: b(at(1, { sel: "rnd", rnd: "10.77.77.0/24" })), noNet: psNetGroups({ net: null }),
  undo: psUndoWhat({ port: { old: 1194 }, net: { old: "10.77.1.0/24", new: "10.77.42.0/24" } }),
  diff: psDiff({ net: { old: "10.77.1.0/24", new: "10.77.42.0/24" } }),
  issue: psIssueBody({ kind: "openvpn", changed: { net: { old: "10.77.10.0/24", new: "10.77.42.0/24", proto: "tcp" } } }) }));
""")
        self.assertEqual(out["groups"], [["ovpn_u", "UDP", "10.77.", "10.77.9.0/24"], ["ovpn_t", "TCP", "10.77.", "10.77.60.0/24"]])
        self.assertEqual((out["none"]["n"], out["none"]["body"]), (0, {}))
        self.assertEqual(out["own"]["body"], {"net": "10.77.42.0/24", "net_proto": "udp"})
        self.assertEqual((out["bad"]["bad"], out["empty"]["empty"], out["busy"]["bad"]), (True, True, True))
        # T-3318-recheck Н-5: пустая «Своя» сеть — флаг сети, не порта (подпись «Впишите третье число своей сети»)
        self.assertEqual((out["empty"]["emptyNet"], out["empty"]["emptyPort"]), (True, False))
        self.assertEqual((out["own"]["emptyNet"], out["own"]["empty"]), (False, False))
        self.assertEqual((out["cur"]["n"], out["cur"]["bad"]), (0, False))
        self.assertEqual(out["rnd"]["body"], {"net": "10.77.77.0/24", "net_proto": "tcp"})
        self.assertEqual(out["noNet"], [])
        self.assertEqual(out["undo"], "порт 1194, сеть 10.77.1.0/24")
        self.assertEqual(out["diff"], "сеть 10.77.1.0/24 → 10.77.42.0/24")
        self.assertEqual(out["issue"], {"net": "10.77.42.0/24", "net_proto": "tcp"})

    def test_the_field_goes_into_the_block_of_v6(self):
        from tests.test_r15_view import read
        js, v6 = read("app.js"), read("pages/v6.js")
        self.assertIn("pt.ps(h, kind, netEd)", js)
        self.assertIn("netBlk, v6Blk", js)
        self.assertIn("function ps(host, kind, net)", v6)
        self.assertIn("net._home.hidden = true", v6)
        for lang in ("ru", "en"):
            words = read("i18n-%s.js" % lang)
            for k in ("ps.netKept", "ps.netRnd", "ps.netOwn", "ps.netDKeys", "ps.netD", "ps.wNet", "ps.dNet"):
                self.assertIn('"%s":' % k, words, (lang, k))


if __name__ == "__main__":
    unittest.main()
