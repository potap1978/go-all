"""V6T, test 1 (SPEC-V6T §11): the model of ``gateway.v6``, the prefix, the derivation of the addresses (Р-2), ``avail``
and the record of another server (Зм-9) — gw/v6net.py."""

import ipaddress
from unittest import mock

from kaskad.errors import KaskadError
from kaskad.gw import addr, mtu as gwmtu, v6cap, v6net
from tests.gw.test_v6cap import MID, no_ipv6
from tests.gw.v6t_case import V6Case

PFX = "fd12:3456:789a::/48"


class _Res:
    def __init__(self, out):
        self.ok, self.out, self.err = True, out, ""


class _Runner:
    """``ip -6 -o route show table all`` / ``ip -6 -o addr show`` of a node (nothing else is asked)."""

    def __init__(self, routes, addrs):
        self.answers = {("ip", "-6", "-o", "route", "show", "table", "all"): routes,
                        ("ip", "-6", "-o", "addr", "show"): addrs}

    def run(self, argv, **kw):
        return _Res(self.answers[tuple(argv)])


class DeriveTest(V6Case):
    def test_every_pool_base_and_host(self):
        """Р-2: pool N, host H -> P:NN00::<H in decimal digits>, for every pool and base; one /64 per pool, no two
        devices on one address; H = 0 (the network of the /24) and an address of no pool — none."""
        head = PFX.split("::")[0]
        for base in ("10.77.0.0/16", "10.5.0.0/16", "172.27.0.0/16"):
            st = {"gateway": {"net": {"base": base}}}
            b = int(ipaddress.IPv4Network(base).network_address)
            seen = set()
            for pool, n in addr.POOL_OCTET.items():
                net = v6net.sub6(pool, pfx=PFX)
                self.assertEqual(str(net), str(ipaddress.IPv6Network("%s:%x00::/64" % (head, n))), pool)
                for h in range(1, 256):
                    ip4 = str(ipaddress.IPv4Address(b + (n << 8) + h))
                    got = v6net.addr6(st, ip4, PFX)
                    self.assertEqual(got, str(ipaddress.IPv6Address("%s:%x00::%d" % (head, n, h))), (base, ip4))
                    self.assertIn(ipaddress.IPv6Address(got), net)
                    seen.add(got)
                self.assertIsNone(v6net.addr6(st, str(ipaddress.IPv4Address(b + (n << 8))), PFX), pool)
            self.assertEqual(len(seen), 255 * len(addr.POOL_OCTET))
            self.assertIsNone(v6net.addr6(st, str(ipaddress.IPv4Address(b + 1)), PFX))      # the DNS of the node
            self.assertIsNone(v6net.addr6(st, "192.0.2.10", PFX))

    def test_the_base_moves_ipv4_only(self):
        """F6 «Сеть шлюза»: the same N and H on another base — the same IPv6."""
        a = v6net.addr6({"gateway": {"net": {"base": "10.77.0.0/16"}}}, "10.77.1.37", PFX)
        b = v6net.addr6({"gateway": {"net": {"base": "172.27.0.0/16"}}}, "172.27.1.37", PFX)
        self.assertEqual(a, b)
        self.assertEqual(a, "fd12:3456:789a:100::37")

    def test_node_and_ikev2_pool(self):
        self.assertEqual(v6net.node6("wg", pfx=PFX), "fd12:3456:789a:100::1/64")
        self.assertEqual(v6net.node6("ovpn_t", pfx=PFX), "fd12:3456:789a:a00::1/64")
        self.assertEqual(v6net.ikev2_pool6(pfx=PFX), "fd12:3456:789a:800::1:0/112")
        with self.assertRaises(KaskadError):
            v6net.sub6("nope", pfx=PFX)


class PrefixTest(V6Case):
    def test_default_is_the_prefix_of_the_capture(self):
        st = self.scenario()
        self.assertEqual(v6net.prefix(st), v6cap.prefix())
        self.assertEqual(v6net.prefix(self.v6_on()), v6cap.prefix())
        self.assertEqual(v6net.prefix(self.v6_on(prefix=PFX)), PFX)
        st = self.v6_on(prefix=PFX)
        self.assertEqual(v6net.addr6(st, "10.77.1.10"), "fd12:3456:789a:100::10")

    def test_bad_prefixes(self):
        for bad in ("fd12:3456::/32", "fd12:3456:789a::/64", "fd12:3456:789a:1::/48", "2001:db8:1::/48",
                    "fc00:1:2::/48", "::/48", "garbage", "", 5, None, ["fd12:3456:789a::/48"]):
            with self.assertRaises(KaskadError, msg=repr(bad)) as e:
                v6net.parse_prefix(bad)
            self.assertEqual(e.exception.code, v6net.USAGE)
            self.assertIn("/48", str(e.exception))
        self.assertEqual(v6net.parse_prefix(" FD12:3456:789A::/48 "), PFX)

    def test_a_bad_prefix_in_the_record_keeps_the_default(self):
        st = self.v6_on(prefix="2001:db8:1::/48")
        c = v6net.conf(st)
        self.assertTrue(c["bad"])
        self.assertEqual(c["prefix"], v6cap.prefix())
        self.assertEqual(v6net.why_off(st), "bad")

    def test_taken(self):
        r = _Runner("fd12:3456:789a:5::/64 dev docker0 proto kernel metric 256 pref medium\n"
                    "default via fe80::1 dev eth0 proto ra metric 1024\n"
                    "fe80::/64 dev eth0 proto kernel metric 256\n"
                    "unreachable fd77::/16 dev lo table 200\n"
                    "fd12:3456:789a:100::/64 dev kgw-wg proto kernel metric 256\n"
                    "local fd55::1 dev eth0 table local proto kernel\n",
                    "2: eth0    inet6 2a01:4f8::2/64 scope global \\       valid_lft forever\n"
                    "5: tun9    inet6 fd99:1:2::5/64 scope global \\       valid_lft forever\n"
                    "3: kgw-wg    inet6 fd00:7::1/64 scope global\n")
        nets = v6net.node_networks6(r)
        got = sorted(str(n) for n, _ in nets)
        self.assertEqual(got, ["2a01:4f8::/64", "fd12:3456:789a:5::/64", "fd55::1/128", "fd99:1:2::/64"])
        with self.assertRaises(KaskadError) as e:
            v6net.check_prefix(r, PFX)
        self.assertIn("docker0", str(e.exception))
        self.assertEqual(e.exception.code, v6net.USAGE)
        with self.assertRaises(KaskadError):
            v6net.check_prefix(r, "fd99:1:2::/48")      # the /64 of tun9 inside it
        self.assertEqual(v6net.check_prefix(r, "fd12:3456:7000::/48"), "fd12:3456:7000::/48")
        self.assertEqual(v6net.check_prefix(r, "fd77:1:2::/48"), "fd77:1:2::/48")   # table 200 — the gateway's own


class AvailTest(V6Case):
    def test_on(self):
        st = self.v6_on()
        self.assertEqual(v6net.avail(), {"ok": True})
        self.assertIsNone(v6net.why_off(st))
        self.assertTrue(v6net.on(st))
        self.assertEqual(v6net.kinds_on(st), ["wg", "awg2"])

    def test_no_ipv6(self):
        st = self.v6_on()
        for how, code in (("kernel", "kernel_off"), ("noproc", "kernel_off"), ("all", "sys_off"),
                          ("default", "sys_off")):
            no_ipv6(how)
            self.assertEqual(v6net.why_off(st), code, how)
            self.assertFalse(v6net.on(st))
            self.assertEqual(v6net.kinds_on(st), [])

    def test_the_external_interface_without_ipv6(self):
        """disable_ipv6=1 on the interface of the default route (eth1 of ``ipv6_on``) — sys_off; on another one — no."""
        st = self.v6_on()
        self.addresses(rows=[])
        self.assertTrue(v6net.on(st))
        from tests.gw.v6t_case import write_json
        write_json("/var/lib/kaskad/gw/addresses.json", {"v": 1, "at": 0, "addrs": [], "addresses6": [],
                                                         "route6": {"dev": "eth1", "via": "fe80::1", "src": ""},
                                                         "route": {"dev": "eth0"}})
        self.assertEqual(v6net.why_off(st), "sys_off")

    def test_mtu_below_1280(self):
        """Зм-2: WireGuard/AmneziaWG with a server MTU of 1250 — no IPv6 for that protocol (``low`` 1232 is not it)."""
        st = self.v6_on()
        with mock.patch.object(gwmtu, "server_for", lambda s, kind: 1250 if kind == "wg" else 1420):
            self.assertEqual(v6net.kind_why(st, "wg"), "mtu")
            self.assertIsNone(v6net.kind_why(st, "awg2"))
            self.assertEqual(v6net.kinds_on(st), ["awg2"])
            self.assertEqual(v6net.kinds(st)["wg"]["why"], "mtu")
        with mock.patch.object(gwmtu, "server_for", lambda s, kind: 1280):
            self.assertEqual(v6net.kinds_on(st), ["wg", "awg2"])

    def test_excluded_and_ppp(self):
        st = self.v6_on(off=["awg2"])
        self.assertEqual(v6net.kinds_on(st), ["wg"])
        self.assertEqual(v6net.kind_why(st, "awg2"), "kind_off")
        self.assertEqual(v6net.kind_why(st, "l2tp"), "ppp")
        self.assertIsNone(v6net.kind_why(st, "vless"))


class RecordTest(V6Case):
    def test_another_server(self):
        """Зм-9: a .kbk of another server (its ``mid``) or a record without ``mid`` — off, «restored»."""
        for mid in ("0123456789abcdef", None):
            st = self.v6_on(mid=mid)
            self.assertEqual(v6net.why_off(st), "restored", mid)
            self.assertFalse(v6net.on(st))
            p = {"elems": {"10.77.1.10": 0x201}}
            self.assertIsNone(v6net.plan6(st, p))
            self.assertNotIn(v6net.KEY, p)
        self.assertEqual(v6net.mid_here(), v6net.mid_here())
        self.assertNotIn(MID, v6net.mid_here())

    def test_no_machine_id(self):
        """Without machine-id there is no ``mid`` to compare: never on (the record cannot be told from a copy) — and the
        reason says so, not «a backup was restored» (REV-3317-V6T-V1 З-2)."""
        from tests.gw.test_v6cap import put
        st = self.v6_on()
        put("/etc/machine-id", "")
        self.assertIsNone(v6net.mid_here())
        self.assertEqual(v6net.why_off(self.v6_on(mid=None)), "no_mid")
        self.assertEqual(v6net.why_off(st), "no_mid")
        self.assertFalse(v6net.on(st))
        self.assertIn("machine-id", v6net.reason("no_mid"))
        self.assertNotEqual(v6net.reason("no_mid"), v6net.reason("restored"))
        put("/etc/machine-id", MID + "\n")                    # with machine-id: no mid in the record — a copy
        self.assertEqual(v6net.why_off(self.v6_on(mid=None)), "restored")

    def test_bad_records(self):
        for rec in ([], "on", {"on": "yes"}, {"on": 1}, {"on": True, "off": "wg"}, {"on": True, "off": ["wg", 5]},
                    {"on": True, "sticky": ["wg"]}, {"on": True, "dns6": 1}, {"on": True, "mid": "XYZ"}):
            st = self.scenario()
            st["gateway"]["v6"] = rec if not isinstance(rec, dict) else dict(rec, **({} if "mid" in rec else
                                                                                  {"mid": v6net.mid_here()}))
            self.assertEqual(v6net.why_off(st), "bad", rec)
            self.assertFalse(v6net.on(st))

    def test_sticky_survives_a_bad_record(self):
        st = self.scenario()
        st["gateway"]["v6"] = {"on": "yes", "sticky": ["openvpn"], "prefix": PFX}
        c = v6net.conf(st)
        self.assertEqual((c["bad"], c["sticky"], c["prefix"]), (True, ["openvpn"], PFX))

    def test_off_and_missing(self):
        st = self.scenario()
        self.assertEqual(v6net.why_off(st), "off")
        st = self.v6_on(on=False)
        self.assertEqual(v6net.why_off(st), "off")
        self.assertEqual(v6net.conf(st)["on"], False)


class TextsTest(V6Case):
    def test_every_reason_has_its_text(self):
        """The codes of GET (V5: ``tr("gw_v6." + code)``) and the texts of the code — in both catalogs, nothing else."""
        import json
        import os
        import re
        base = os.path.join(os.path.dirname(v6net.__file__), "..", "i18n", "catalog")
        cat = {}
        for lang in ("ru", "en"):
            with open(os.path.join(base, lang, "gw_v6.json"), encoding="utf-8") as f:
                cat[lang] = json.load(f)
        self.assertEqual(sorted(cat["ru"]), sorted(cat["en"]))
        used = set()
        for name in ("v6net.py", "cli_v6.py", "v6_panel.py"):                # V5: the CLI of «gw v6» has its texts too
            with open(os.path.join(os.path.dirname(v6net.__file__), name), encoding="utf-8") as f:
                used |= set(re.findall(r'"(gw_v6\.[a-z_.0-9]+)"', f.read()))
        used = set(k for k in used if not k.endswith("."))                     # «"gw_v6.step." + step»
        want = used | set("gw_v6." + c for c in v6net.CODES) | set("gw_v6.step." + s for s in v6net.STEPS)
        self.assertEqual(sorted(cat["ru"]), sorted(want))
        for k in want:
            self.assertTrue(cat["ru"][k].strip() and cat["en"][k].strip(), k)

    def test_reason(self):
        kw = {"name": "Вена", "mtu": 1250, "net": "fd12:3456:789a::/48", "who": "docker0"}
        for code in v6net.CODES:
            text = v6net.reason(code, **kw)
            self.assertTrue(text and "gw_v6." not in text and "{" not in text, (code, text))
        self.assertIn("1250", v6net.reason("mtu", mtu=1250))
        self.assertEqual(v6net.reason("nope"), "nope")
