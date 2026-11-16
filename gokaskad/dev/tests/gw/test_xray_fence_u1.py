"""HUNT-security 2026-11-15 U-1: xray's routing blocks private destinations by a lookup of the name (IPOnDemand), its
«direct» (freedom, UseIPv4) looks the name up AGAIN — a rebinding name (public first, private the second time) got
through to the devices' networks and private ranges (reproduced with xray 26.3.27 locally: with its DNS cache on 13 of
9000 tries, with the cache off every try). The kernel had no fence for it: gw_out stopped xray's user only on the
loopback. Now ``net.xray_fence`` / ``xray_fence6``.

The proof is the chain itself: a small evaluator of the rule forms gw_out has (every other form is an error, so a new
rule cannot slip by unread) walks packets of xray's user, of root and replies through the drawn gw_out — without the
fence a packet to a device or to the cloud metadata passes (the policy accept), with it — dropped; the legitimate
paths (DNS to the loopback, to 10.77.0.1, to a resolver of the hoster in its LAN; the private server of an exit; the
AmneziaWG legs; replies; root) pass as before."""

import ipaddress
import re
import socket
import time
from unittest import mock

from kaskad.gw import addr, net, trace
from tests.gwcase import GwCase

XRAY_UID = 990
LOCAL = ["127.0.0.0/8", "10.77.0.1/32", "203.0.113.5/32", "::1/128", "2001:db8:5::5/128"]   # the node


def _addr_in(a, spec, sets):
    a = ipaddress.ip_address(a)
    if spec.startswith("@"):
        return any(a in ipaddress.ip_network(n) for n in sets[spec[1:]])
    if spec.startswith("{"):
        return any(a in ipaddress.ip_network(n.strip()) for n in spec.strip("{} ").split(","))
    return a in ipaddress.ip_network(spec)


CLAUSES = [
    # (regex at the head of the rest, test(packet, match, sets) -> bool)
    (r'meta mark and (0x[0-9a-f]+) == (0x[0-9a-f]+) ', lambda p, m, s: p["mark"] & int(m[1], 16) == int(m[2], 16)),
    (r'oifname != "([\w*]+)" ', lambda p, m, s: not re.fullmatch(m[1].replace("*", ".*"), p["oif"])),
    (r'meta mark (0x[0-9a-f]+) ', lambda p, m, s: p["mark"] == int(m[1], 16)),
    (r'fib daddr type local ', lambda p, m, s: _addr_in(p["daddr"], "@local", s)),
    (r'meta skuid != \{ ([\d, ]+) \} ', lambda p, m, s: p["uid"] not in [int(x) for x in m[1].split(",")]),
    (r'meta skuid != (\d+) ', lambda p, m, s: p["uid"] != int(m[1])),
    (r'meta skuid (\d+) ', lambda p, m, s: p["uid"] == int(m[1])),
    (r'ip6? daddr != (\{[^}]*\}|@\w+|[\d.:a-f/]+) ', lambda p, m, s: not _addr_in(p["daddr"], m[1], s)),
    (r'ip6? daddr (\{[^}]*\}|@\w+|[\d.:a-f/]+) ', lambda p, m, s: _addr_in(p["daddr"], m[1], s)),
    (r'ct direction (original|reply) ', lambda p, m, s: p["dir"] == m[1]),
    (r'meta l4proto \{ tcp, udp \} ', lambda p, m, s: p["l4"] in ("tcp", "udp")),
    (r'th dport != (\d+) ', lambda p, m, s: p["dport"] != int(m[1])),
    (r'tcp dport \{ ([\d, ]+) \} ', lambda p, m, s: p["l4"] == "tcp" and p["dport"] in [int(x) for x in m[1].split(",")]),
    (r'tcp dport @(\w+) ', lambda p, m, s: p["l4"] == "tcp" and p["dport"] in s[m[1]]),
]
VERDICT = re.compile(r"^(drop|reject|accept)$")


def verdict(rules, sets, pkt):
    """The verdict of a base chain with ``policy accept`` for one packet: the first rule whose every clause matches."""
    for rule in rules:
        rest, ok = rule + " ", True
        while rest.strip() and not VERDICT.match(rest.strip()):
            for rx, test in CLAUSES:
                m = re.match(rx, rest)
                if m:
                    ok = ok and test(pkt, m, sets)
                    rest = rest[m.end():]
                    break
            else:
                raise AssertionError("the evaluator does not know this rule: %r (at %r)" % (rule, rest))
        if ok:
            return rest.strip()
    return "accept"


def pkt(daddr, dport=80, uid=XRAY_UID, l4="tcp", mark=0, oif="eth0", d="original"):
    return {"daddr": daddr, "dport": dport, "uid": uid, "l4": l4, "mark": mark, "oif": oif, "dir": d}


class _Fence(GwCase):
    def setUp(self):
        super().setUp()
        self.st = self.scenario()

    def chain(self, p):
        return dict(net.rules(self.st, p))["gw_out"]

    def sets(self, p):
        return {"gw_nets": [str(addr.base(self.st))], "gw_priv": list(net.PRIVATE), "local": LOCAL,
                "gw_xports": set((p or {}).get("xray_ports") or [10851, 10852, 10854, 12699, 12701])}

    def plan(self, **kw):
        self.w.users.uids[net.XRAY_USER] = XRAY_UID
        p = dict(net.plan(self.st), **kw)
        self.assertEqual(net._uid(p), XRAY_UID)
        return p


class XrayFenceTest(_Fence):

    def test_without_the_fence_a_rebound_name_reached_devices_and_private_ranges(self):
        p = self.plan()
        sets = self.sets(p)
        old = [r for r in self.chain(p) if r not in net.xray_fence(XRAY_UID)]     # gw_out of 3.3.7.25
        new = self.chain(p)
        self.assertEqual(len(new), len(old) + 3)
        targets = [("10.77.1.10", 80),        # another device of the gateway
                   ("10.77.0.1", 22),         # the node itself by the gateway's address (sshd on 0.0.0.0)
                   ("169.254.169.254", 80),   # the metadata of a cloud
                   ("172.17.0.2", 8080),      # a container on the node
                   ("192.168.1.1", 80), ("100.64.0.1", 443), ("10.0.0.7", 3306)]   # the hoster's LAN, CGNAT
        for daddr, port in targets:
            for l4 in ("tcp", "udp"):
                self.assertEqual(verdict(old, sets, pkt(daddr, port, l4=l4)), "accept", (daddr, l4))   # U-1: open
                self.assertEqual(verdict(new, sets, pkt(daddr, port, l4=l4)), "drop", (daddr, l4))

    def test_the_legitimate_paths_stay_open(self):
        p = self.plan(xkeep=net.xray_private_servers([
            {"kind": "xray", "outbound": {"settings": {"vnext": [{"address": "10.0.0.5", "port": 443}]}}},
            {"kind": "xray", "outbound": {"settings": {"address": "100.64.1.2", "port": 8443}}},     # hysteria
            {"kind": "xray", "outbound": {"settings": {"servers": [{"address": "vpn.example.com", "port": 1}]}}},
            {"kind": "awg", "outbound": {"settings": {"address": "10.0.0.9"}}}]))
        self.assertEqual(p["xkeep"], ["10.0.0.5", "100.64.1.2"])                    # IPv4 literals of xray exits
        new, sets = self.chain(p), self.sets(p)
        ok = [pkt("127.0.0.1", 53, l4="udp"), pkt("127.0.0.53", 53),                # the node's resolver
              pkt("10.77.0.1", 53, l4="udp"),                                       # the gateway's DNS
              pkt("10.0.0.2", 53, l4="udp"), pkt("169.254.169.253", 53),            # a resolver in the hoster's LAN
              pkt("10.0.0.5", 443), pkt("100.64.1.2", 8443, l4="udp"),              # a private exit of the pool
              pkt("1.2.3.4", 443), pkt("8.8.8.8", 53, l4="udp"),                    # the internet
              pkt("1.2.3.4", 443, mark=0x101, oif="kawg1"),                         # an AmneziaWG leg
              pkt("10.77.1.10", 51000, d="reply"), pkt("127.0.0.1", 40000, d="reply"),   # replies of its listeners
              pkt("10.77.1.10", 80, uid=0), pkt("192.168.1.1", 80, uid=0)]           # root (wave-1 forwards, …)
        for x in ok:
            self.assertEqual(verdict(new, sets, x), "accept", x)
        bad = [pkt("127.0.0.1", 10852), pkt("10.0.0.9", 443), pkt("10.0.0.6", 443),   # a name's address: no exception
               pkt("1.2.3.4", 443, mark=0x101, oif="eth0")]                         # a leg's mark off its leg
        for x in bad:
            self.assertEqual(verdict(new, sets, x), "drop", x)
        self.assertEqual(verdict(new, sets, pkt("127.0.0.1", 10852, uid=1000)), "reject")     # the ports of root

    def test_ipv6_and_no_user(self):
        self.assertEqual(net.xray_fence(None), [])
        self.assertEqual(net.xray_fence(0), [])
        self.assertEqual(net.xray_fence(True), [])
        six = net.rules6_out(XRAY_UID)
        self.assertEqual(six[1:], net.xray_fence6(XRAY_UID))
        sets = {"local": LOCAL}
        for daddr, want in (("fd12:3456:789a::10", "drop"), ("fe80::1", "drop"), ("fd12:3456:789a::1", "drop"),
                            ("2001:db8::1", "accept"), ("::1", "drop")):
            self.assertEqual(verdict(six, sets, pkt(daddr, 443)), want, daddr)
        self.assertEqual(verdict(six, sets, pkt("fd12:3456:789a::1", 53, l4="udp")), "accept")
        self.assertEqual(verdict(six, sets, pkt("fd12:3456:789a::10", 443, d="reply")), "accept")


class OwnAddressesTest(_Fence):
    """REV-26 U1-c: the same rebinding to the node's OWN public address reached what it binds there (the panel,
    services on 0.0.0.0): output to a local address goes through lo with daddr = local — neither @gw_priv nor @gw_nets.
    Now ``fib daddr type local`` for xray's uid after the TT exceptions; DNS, replies, root and the TT sidecars stay."""

    TT = "meta skuid %d meta mark 0x2f1 ip daddr 127.0.0.1 tcp dport { 13101, 13103 } accept" % XRAY_UID

    def test_own_public_address_dropped_tt_still_accepted(self):
        with mock.patch("kaskad.gw.ttnet.before_loopback", lambda st, p: [self.TT]):
            new = self.chain(self.plan())
        sets = self.sets(None)
        old = [r for r in new if "fib daddr type local" not in r]           # gw_out before U1-c
        self.assertLess(new.index(self.TT), [i for i, r in enumerate(new) if "fib daddr" in r][0])
        for x in (pkt("203.0.113.5", 443), pkt("203.0.113.5", 22), pkt("203.0.113.5", 8080, l4="udp")):
            self.assertEqual(verdict(old, sets, x), "accept", x)            # the gap
            self.assertEqual(verdict(new, sets, x), "drop", x)
        for x in (pkt("127.0.0.1", 13101, mark=0x2f1),                      # xray -> a TT sidecar
                  pkt("203.0.113.5", 53, l4="udp"),                         # DNS on the node's own address
                  pkt("203.0.113.5", 443, d="reply"),                       # replies of its listeners
                  pkt("203.0.113.5", 443, uid=0), pkt("1.2.3.4", 443)):     # root; the internet
            self.assertEqual(verdict(new, sets, x), "accept", x)

    def test_own_ipv6_address_dropped(self):
        six = net.rules6_out(XRAY_UID)
        sets = {"local": LOCAL}
        old = [r for r in six if "fib daddr" not in r]
        self.assertEqual(verdict(old, sets, pkt("2001:db8:5::5", 443)), "accept")
        self.assertEqual(verdict(six, sets, pkt("2001:db8:5::5", 443)), "drop")
        self.assertEqual(verdict(six, sets, pkt("2001:db8:5::5", 53, l4="udp")), "accept")
        self.assertEqual(verdict(six, sets, pkt("2001:db8::1", 443)), "accept")

    def test_a_kept_name_never_opens_the_node_itself(self):
        p = self.plan(xkeep=["10.0.0.4", "10.0.0.5"])                       # 10.0.0.4: the node's own LAN address
        sets = dict(self.sets(p), local=LOCAL + ["10.0.0.4/32"])
        self.assertEqual(verdict(self.chain(p), sets, pkt("10.0.0.5", 443)), "accept")     # an exit in the LAN
        self.assertEqual(verdict(self.chain(p), sets, pkt("10.0.0.4", 22)), "drop")        # the node: no keep


def _gai(answers):
    def fake(host, port, family=0, type=0, proto=0, flags=0):
        got = answers[host]
        if isinstance(got, BaseException):
            raise got
        if got == "hang":
            time.sleep(1.0)
            raise socket.gaierror(-3, "timeout")
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (a, 0)) for a in got]
    return fake


def _x(host):
    return {"kind": "xray", "outbound": {"settings": {"vnext": [{"address": host, "port": 443}]}}}


class ResolvedNamesTest(GwCase):
    """REV-26 U1-a: an xray exit given by a NAME in the hoster's LAN (10.x, 172.16.x, CGNAT) worked before U-1 and is
    dropped by its fence (only literals were kept). Now the names are looked up on a full draw (bounded), the private
    answers kept; a failure keeps the fence as it was and is said once in the journal."""

    def setUp(self):
        super().setUp()
        trace._dns_cache.clear()
        net._XKEEP_FAIL.clear()
        net._XKEEP_TOLD.clear()
        self.addCleanup(trace._dns_cache.clear)
        self.addCleanup(net._XKEEP_FAIL.clear)
        self.addCleanup(net._XKEEP_TOLD.clear)

    def test_a_private_answer_of_a_pool_name_is_kept(self):
        answers = {"exit.lan": ["10.1.2.3"], "pub.example.com": ["8.8.8.8"], "lo.example.com": ["127.0.0.1"],
                   "cg.example.com": ["100.64.9.9", "1.1.1.1"]}
        pool = [_x("exit.lan"), _x("pub.example.com"), _x("lo.example.com"), _x("cg.example.com"), _x("10.0.0.5"),
                _x("[fd00::5]"), {"kind": "awg", "outbound": {"settings": {"address": "exit.lan"}}}]
        with mock.patch("socket.getaddrinfo", _gai(answers)):
            self.assertEqual(net.xray_private_servers(pool, resolve=True), ["10.0.0.5", "10.1.2.3", "100.64.9.9"])
        with mock.patch("socket.getaddrinfo", side_effect=AssertionError("no lookup on a map update")):
            self.assertEqual(net.xray_private_servers(pool), ["10.0.0.5"])

    def test_the_plan_keeps_it_and_the_fence_leaves_it_open(self):
        st = self.scenario()
        with mock.patch.object(net.exits, "current", lambda st, runner=None: ([_x("exit.lan")], {})):
            with mock.patch("socket.getaddrinfo", side_effect=AssertionError("no xray user: no fence, no lookup")):
                self.assertEqual(net.plan(st)["xkeep"], [])
            self.w.users.uids[net.XRAY_USER] = XRAY_UID
            with mock.patch("socket.getaddrinfo", _gai({"exit.lan": ["10.1.2.3"]})):
                p = net.plan(st)
        self.assertEqual(p["xkeep"], ["10.1.2.3"])
        self.assertIn("ip daddr != { 10.1.2.3 }", net.xray_fence(XRAY_UID, p["xkeep"])[1])

    def test_a_failure_keeps_the_fence_and_is_told_once(self):
        told = []
        with mock.patch.object(net.util, "log_tr", lambda key, **kw: told.append((key, kw))), \
                mock.patch("socket.getaddrinfo", _gai({"bad.lan": socket.gaierror(-2, "nx")})):
            for _ in range(3):
                self.assertEqual(net.xray_private_servers([_x("bad.lan")], resolve=True), [])
                net._XKEEP_FAIL.clear()                                     # asked again: still one journal line
        self.assertEqual(told, [("gw_net.log.xkeep_unresolved", {"name": "bad.lan"})])

    def test_a_hanging_resolver_is_bounded(self):
        with mock.patch.object(net, "XKEEP_RESOLVE_S", 0.2), mock.patch.object(net, "XKEEP_BUDGET_S", 0.3), \
                mock.patch.object(net.util, "log_tr", lambda key, **kw: None), \
                mock.patch("socket.getaddrinfo", _gai({"a.lan": "hang", "b.lan": "hang", "c.lan": "hang"})):
            t = time.monotonic()
            self.assertEqual(net.xray_private_servers([_x("a.lan"), _x("b.lan"), _x("c.lan")], resolve=True), [])
            self.assertLess(time.monotonic() - t, 0.8)
            t = time.monotonic()                                            # the failures are remembered
            self.assertEqual(net.xray_private_servers([_x("a.lan")], resolve=True), [])
            self.assertLess(time.monotonic() - t, 0.1)
