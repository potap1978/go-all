"""3.3.7.18 часть А (R-3318a, k3/stand/logs/T-complaint-sub-2026-11-06.md находки 2 и 3): «адрес для ключей» и «IP узла».

* ``model.client_host`` — имя в настройках устройств (домен сайта по правилу 3.3.7.17, строже: все A-записи свои,
  чужих AAAA нет, не Cloudflare, копия сертификата действует; адрес вручную — как есть); ``model.public_host`` —
  ``gateway.host`` как задан (IP узла: выдача, замки «Приём подключений», свои адреса, сертификаты узла, ipcert).
* настоящие адаптеры: WireGuard (Endpoint), VLESS Reality — домен; Hysteria2 на самоподписанном — IP; копия
  состояния с другим адресом выдачи (``ops._issue_host``) — этот адрес, не домен.
* места, где нужен IP (хотфикс 3.3.7.17 отдавал им домен): ``give.pool`` (адрес для устройств), ``mip.locks``,
  ``net.node_addresses`` (NAT: IP не на интерфейсе), ``ipcert.ops.public_ip``, ``panel.conf.detect_addresses``,
  ``api._client_addresses`` по видам.

Адреса документации: 192.0.2.0/24, 203.0.113.0/24 (узел стенда тестов), 2001:db8::/32, example.com."""

import types
import unittest
from unittest import mock

from kaskad import state, util
from kaskad.gw import give, mip, model, net, ops
from kaskad.gw.inbounds import tunnel
from kaskad.site import model as smodel
from tests.test_gw_hy2 import Hy2Case
from tests.test_gw_integration import RealAdapterCase
from tests.fakes_nft import F443, save_state
from tests.test_3317_give import doc_public

IP = "192.0.2.10"
DOM = "vpn.example.com"
INFO = {"names": [DOM]}


def dns(a=(IP,), state="ok", aaaa=(), aaaa_foreign=False, cloudflare=False, checked_at=None):
    return {"state": state, "a": list(a), "aaaa": list(aaaa), "own": [IP], "cloudflare": cloudflare,
            "aaaa_foreign": aaaa_foreign, "ready": state == "ok" and not aaaa_foreign and not cloudflare,
            "aaaa_unknown": False, "checked_at": checked_at or util.now_iso()}     # REV-3318a С3: a fresh check


def st(host=IP, auto=True, **kw):
    return {"gateway": {"host": host, "host_auto": auto},
            "site": {"domain": DOM, "mode": "domain", "cert": "letsencrypt", "dns": dns(**kw)}}


def copy_on(test, info=INFO):
    p = mock.patch.object(smodel, "active", return_value=info)
    p.start()
    test.addCleanup(p.stop)


class RuleTest(unittest.TestCase):
    def setUp(self):
        copy_on(self)

    def test_the_domain_in_the_keys_the_ip_of_the_node_stays(self):
        self.assertEqual(model.client_host(st()), DOM)
        self.assertEqual(model.public_host(st()), IP)          # 3.3.7.17 gave the domain here — every IP context broke
        self.assertEqual(tunnel.client_host(st()), DOM)
        self.assertEqual(tunnel.host(st()), IP)

    def test_every_condition_else_the_ip(self):
        for why, s in (("set by hand", st(auto=False)), ("A on another server", st(a=("198.51.100.7",))),
                       ("one A record elsewhere", st(a=(IP, "198.51.100.7"), state="partial")),
                       ("a foreign AAAA", st(aaaa=("2001:db8::99",), aaaa_foreign=True)),
                       ("behind Cloudflare", st(cloudflare=True)),
                       ("no check known", {"gateway": {"host": IP}, "site": {"domain": DOM, "dns": None}}),
                       ("an old check without the fields", {"gateway": {"host": IP},
                                                            "site": {"domain": DOM, "dns": {"a": [IP]}}}),
                       ("no site", {"gateway": {"host": IP}}),
                       ("an IPv6 host", st(host="2001:db8::10"))):
            with self.subTest(why):
                self.assertEqual(model.client_host(s), model.public_host(s))
                self.assertNotEqual(model.client_host(s), DOM)

    def test_no_valid_copy_the_ip(self):
        with mock.patch.object(smodel, "active", return_value=None):           # expired, not for the domain, none
            self.assertEqual(model.client_host(st()), IP)
        with mock.patch.object(smodel, "active", side_effect=OSError("boom")):  # never raises
            self.assertEqual(model.client_host(st()), IP)

    def test_a_name_set_by_hand_as_it_is(self):
        self.assertEqual(model.client_host(st(host="other.example.com", auto=False)), "other.example.com")
        self.assertEqual(model.client_host({"gateway": {}}), "")

    def test_the_copy_of_another_address_keeps_it(self):
        # a pinned address of the device stays itself (ops._issue_host): never the domain
        s = st()
        self.assertEqual(model.client_host(s), DOM)
        view = ops._issue_host(s, "192.0.2.20")
        self.assertEqual(model.client_host(view), "192.0.2.20")
        view = ops._issue_host(s, IP)                                          # even the address of the A record
        self.assertEqual(model.client_host(view), IP)
        self.assertIs(s["gateway"].get("host_auto"), True)                    # the state itself is not touched


class IpContextsTest(unittest.TestCase):
    """The places that need the IP of the node — under the domain rule they kept getting the domain (3.3.7.17)."""

    def setUp(self):
        copy_on(self)
        doc_public(self)

    def test_the_address_for_devices_of_the_giving_is_the_ip(self):
        el = give.pool(st(), None)["host"]
        self.assertEqual((el["ip"], el["name"], el["id"]), (IP, None, IP))
        self.assertTrue(give.is_host(st(), IP))

    def test_the_locks_of_the_list_see_the_ip(self):
        with mock.patch.object(mip, "_panel_host", return_value=("", "")):
            self.assertEqual(mip.locks(st())["host4"], {IP})

    def test_the_node_addresses_behind_nat(self):
        # NAT: the public IP is on no interface — only gateway.host brings it into «closed for the clients»
        r = types.SimpleNamespace(run=lambda argv, **kw: types.SimpleNamespace(
            ok=True, out="2: eth0    inet 10.0.0.5/24 brd 10.0.0.255 scope global eth0\n"))
        with mock.patch.object(net.ipaddress.IPv4Address, "is_global", new_callable=mock.PropertyMock,
                               return_value=True):
            self.assertIn(IP + "/32", net.node_addresses(r, st()))

    def test_the_ip_certificate_and_the_open_mode_take_the_ip(self):
        from kaskad.ipcert import ops as iops
        from kaskad.panel import conf
        with mock.patch.object(state, "load", return_value=st()), \
                mock.patch.object(conf, "load", return_value={"public": {}}):
            self.assertEqual(iops.public_ip(None), IP)
        r = types.SimpleNamespace(run=lambda argv, **kw: types.SimpleNamespace(
            ok=True, out="1.1.1.1 via 10.0.0.1 dev eth0 src 10.0.0.5 uid 0\n"))
        with mock.patch.object(state, "load", return_value=st()):
            self.assertEqual(conf.detect_addresses(r), ("10.0.0.5", IP))


class ClientAddressesTest(unittest.TestCase):
    def test_by_kind(self):
        from kaskad.panel import api
        s = st()
        s["gateway"]["inbounds"] = dict((k, {"enabled": True}) for k in ("wg", "awg3", "ikev2", "hy2", "sstp"))
        copy_on(self)
        with mock.patch.object(smodel, "use_for", return_value=None):
            got = api._client_addresses(s)
        rows = dict((r["host"], sorted(r["kinds"])) for r in got["hosts"])
        self.assertEqual(rows, {IP: ["hy2", "ikev2", "sstp"], DOM: ["awg3", "wg"]})
        self.assertEqual(got["ip"], IP)


def site_on(host="203.0.113.10"):
    with state.locked():
        s = state.load()
        s["site"] = {"domain": DOM, "mode": "domain", "cert": "letsencrypt",
                     "dns": dict(dns(a=(host,)), own=[host])}
        state.save(s)


class RealWgTest(RealAdapterCase):
    def world(self):
        save_state([F443])
        self.ok("gw", "enable")
        rc, _, err = self.run_json("gw", "inbound", "install", "wg")
        self.assertEqual(rc, 0, err)
        self.ok("gw", "user", "add", "Мама")
        rc, doc, err = self.run_json("gw", "device", "add", "Мама", "Ноутбук", "--platform", "linux", "--access", "wg")
        self.assertEqual(rc, 0, err)
        return doc["device"]["id"]

    def body(self, did):
        rc, doc, err = self.run_json("gw", "issue", did, "--inbound", "wg")
        self.assertEqual(rc, 0, err)
        return doc["items"][0]["body"]

    def test_endpoint_is_the_domain_with_a_valid_copy(self):
        did = self.world()
        self.assertIn("Endpoint = 203.0.113.10:51820", self.body(did))       # no site: as 3.3.7.16
        site_on()
        self.assertIn("Endpoint = 203.0.113.10:51820", self.body(did))       # no copy: the IP
        copy_on(self)
        self.assertIn("Endpoint = %s:51820" % DOM, self.body(did))           # finding 2: the keys carry the domain
        self.assertEqual(model.public_host(state.load()), "203.0.113.10")
        self.ok("gw", "host", "other.example.org")                           # by hand: as it is
        self.assertIn("Endpoint = other.example.org:51820", self.body(did))


class RealLinksTest(Hy2Case):
    def test_vless_reality_on_the_domain_hysteria2_self_signed_on_the_ip(self):
        self.install()
        rc, _, err = self.run_json("gw", "inbound", "install", "vless")
        self.assertEqual(rc, 0, err)
        d = self.add_device(access="vless,hy2")
        site_on()
        copy_on(self)
        rc, doc, err = self.run_json("gw", "issue", d["id"], "--inbound", "vless")
        self.assertEqual(rc, 0, err)
        link = [i for i in doc["items"] if i["format"] == "link"][0]["body"]
        self.assertIn("@%s:" % DOM, link)
        hy, _ = self.link(d["id"])
        self.assertIn("@203.0.113.10:", hy)                                   # its certificate is for the IP
        self.assertNotIn(DOM, hy)


if __name__ == "__main__":
    unittest.main()
