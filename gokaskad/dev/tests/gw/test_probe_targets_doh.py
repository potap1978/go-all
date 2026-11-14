"""No probe of reachability may aim at what «Торрент-трекеры и раздачи» drops (13.11, field report).

While the switch is on, ``rules.apply.nft_dns_guard`` drops tcp/udp to the public DoH resolvers (``DOH4``/``DOH6``) on
``DOH_PORT`` and anything on ``DOT_PORT``. A Kaskad whose exit is another Kaskad (over WireGuard/AmneziaWG: the kernel
path of the exit, gw_pre) with the switch on lost every probe of that exit — ``probe_targets.json`` had 1.1.1.1,
8.8.8.8, 9.9.9.9 and 77.88.8.8/77.88.8.1 on 443 — so every exit went red and the groups stopped.

Checked here, IPv4 and IPv6 alike: the tcp, direct, dns targets and the http URL of every role (the file itself and
``exits.probe_targets``), the default ``exits.PROBE_TARGETS``, ``exits.PROBE_URL`` (the observatory of xray) and the
online check of the wizard (``setup.steps.NET_HOSTS``). The DNS targets (:53) are allowed: the guarded exit DNATs them
to its dnsmasq, which answers.

The same class, not probes (13.11 follow-up): ``gw/probe/fetch.py`` resolves the names of the speed test, the services,
the country and «Проверить ссылку» by DoH to 1.1.1.1:443 through the exit, and TrustTunnel devices ask DoH of 1.1.1.1 /
8.8.8.8 (``tt.DNS_UPSTREAMS``). Both must survive such an exit: fetch falls back to plain DNS over TCP to 1.1.1.1:53
through the same way (``ResolverFallbackTest``), the TrustTunnel link carries a plain TCP upstream on :53
(``TrustTunnelDnsTest``).
"""

import ipaddress
import json
import os
import socket
import struct
import threading
import time
import unittest
from unittest import mock
from urllib.parse import urlsplit

from kaskad.gw import exits
from kaskad.gw.inbounds import tt
from kaskad.gw.probe import fetch, geo, speed, v6 as v6probe
from kaskad.rules import apply as rapply
from kaskad.setup import steps


def _norm(host):
    try:
        return ipaddress.ip_address(str(host).strip("[]")).compressed
    except ValueError:
        return str(host).lower()            # a name: its addresses are not known here


DOH = {_norm(a) for a in rapply.DOH4 + rapply.DOH6}


def collides(host, port):
    """True when the guard of «Торрент-трекеры и раздачи» drops a connection to ``host``:``port``."""
    port = int(port)
    return port == rapply.DOT_PORT or (port == rapply.DOH_PORT and _norm(host) in DOH)


def url_target(url):
    """(host, port) a probe URL connects to."""
    u = urlsplit(url)
    return u.hostname, u.port or {"http": 80, "https": 443}[u.scheme]


class GuardHelperTest(unittest.TestCase):
    """The check itself catches what broke on 13.11 (so a pass below means something)."""

    def test_old_targets_collide(self):
        for h, p in (("1.1.1.1", 443), ("8.8.8.8", 443), ("9.9.9.9", 443), ("77.88.8.8", 443), ("77.88.8.1", 443),
                     ("2606:4700:4700::1111", 443), ("2606:4700:4700:0:0:0:0:1111", 443), ("2620:fe::fe", 443),
                     ("104.16.123.96", 853)):
            self.assertTrue(collides(h, p), (h, p))
        self.assertTrue(collides(*url_target("https://9.9.9.9/dns-query")))
        self.assertTrue(collides(*url_target("https://[2001:4860:4860::8888]/")))

    def test_allowed(self):
        for h, p in (("1.1.1.1", 80), ("1.1.1.1", 53), ("77.88.8.8", 53), ("104.16.123.96", 443),
                     ("2606:4700:4700::1111", 80)):
            self.assertFalse(collides(h, p), (h, p))
        self.assertFalse(collides(*url_target("http://cp.cloudflare.com/generate_204")))


class ProbeTargetsTest(unittest.TestCase):
    def setUp(self):
        self._saved = dict(exits._TARGETS)
        exits._TARGETS.clear()

    def tearDown(self):
        exits._TARGETS.clear()
        exits._TARGETS.update(self._saved)

    def assertFree(self, what, pairs):
        pairs = [tuple(x) for x in pairs]
        self.assertTrue(pairs, what)
        bad = [p for p in pairs if collides(*p)]
        self.assertEqual(bad, [], "%s aims at what nft_dns_guard drops: %s" % (what, bad))

    def test_the_file(self):
        with open(os.path.join(os.path.dirname(exits.__file__), "probe_targets.json"), encoding="utf-8") as f:
            doc = json.load(f)
        roles = [r for r, v in doc.items() if isinstance(v, dict) and "tcp" in v]
        self.assertEqual(sorted(roles), sorted(exits.ROLES))
        for r in roles:
            for k in ("tcp", "direct", "dns"):
                self.assertFree("%s.%s" % (r, k), doc[r][k])
            if doc[r].get("http"):
                self.assertFree("%s.http" % r, [url_target(doc[r]["http"])])

    def test_as_read(self):
        for r in exits.ROLES:
            tg = exits.probe_targets(r)
            for k in ("tcp", "direct", "dns"):
                self.assertFree("probe_targets(%s).%s" % (r, k), tg[k])
            if tg["http"]:
                self.assertFree("probe_targets(%s).http" % r, [url_target(tg["http"])])

    def test_defaults_and_observatory(self):
        self.assertFree("exits.PROBE_TARGETS", exits.PROBE_TARGETS)
        self.assertFree("exits.PROBE_URL", [url_target(exits.PROBE_URL)])

    def test_wizard_online(self):
        self.assertFree("setup.steps.NET_HOSTS", steps.NET_HOSTS)


# A target the guard would drop, allowed on purpose — with the reason. Nothing else may be here.
ALLOWED = {
    # v6.TRACE_URL6: the certificate of 1.1.1.1 carries this IP SAN, no other IPv6 literal of a trace does. It goes only
    # through an xray exit (run.do_v6 skips other kinds, Via.connect refuses IPv6 for a leg and the direct path), and
    # nft_dns_guard sits in the prerouting of device traffic (gw/net.py gw_pre, gw/v6net.py): the far Kaskad's xray
    # opens this connection itself (output), the guard never sees it.
    ("2606:4700:4700::1111", 443): "v6 trace: xray exits only; the guard is prerouting",
}


class ProbeUrlsTest(unittest.TestCase):
    """The URLs of gw/probe itself: the country, the speed test, the IPv6 of an xray exit."""

    def test_free_or_allowed_with_a_reason(self):
        for what, url in (("geo.TRACE_URL", geo.TRACE_URL), ("speed.DEFAULT_URL", speed.DEFAULT_URL % 1),
                          ("speed.UP_URL", speed.UP_URL), ("v6.TRACE_URL6", v6probe.TRACE_URL6)):
            h, p = url_target(url)
            if collides(h, p):
                self.assertIn((_norm(h), p), ALLOWED, "%s aims at what nft_dns_guard drops: %s" % (what, url))

    def test_the_allowed_still_collide_and_never_take_a_kernel_way(self):
        h, p = url_target(v6probe.TRACE_URL6)
        self.assertEqual(set(ALLOWED), {(_norm(h), p)})     # an entry that no longer collides or is unused — drop it
        self.assertTrue(collides(h, p))
        for via in (fetch.Via("awg", mark=0x102), fetch.Via("direct")):
            with self.assertRaises(fetch.FetchError) as cm:
                via.connect(h, p, 1.0)
            self.assertEqual(cm.exception.code, "ipv6", via)


# ── the resolver of gw/probe/fetch.py behind such an exit ──────────────────

def dns_answer(query, ips, rcode=0, qid=None):
    """A DNS answer to ``query`` (its question copied): A records ``ips`` of the asked name."""
    rid = struct.unpack("!H", query[:2])[0] if qid is None else qid
    end = query.index(b"\x00", 12) + 5                  # the question: the name, its type and class
    out = struct.pack("!HHHHHH", rid, 0x8180 | rcode, 1, len(ips), 0, 0) + query[12:end]
    for a in ips:
        out += b"\xc0\x0c" + struct.pack("!HHIH", 1, 1, 60, 4) + socket.inet_aton(a)
    return out


class DnsVia(object):
    """A way through an exit whose :53 answers (the dnsmasq of a guarded Kaskad): ``connect`` records where it goes
    and returns one end of a socket pair; a thread answers the DNS query over TCP on the other end."""

    kind = "awg"

    def __init__(self, ips, rcode=0, qid=None, silent=False):
        self.ips, self.rcode, self.qid, self.silent = ips, rcode, qid, silent
        self.calls = []
        self.queries = []

    def connect(self, ip, port, timeout, deadline=None):
        self.calls.append((ip, port))
        a, b = socket.socketpair()
        threading.Thread(target=self._serve, args=(b,), daemon=True).start()
        a.settimeout(timeout)
        return a

    def _serve(self, s):
        try:
            n = struct.unpack("!H", s.recv(2))[0]
            q = b""
            while len(q) < n:
                q += s.recv(n - len(q))
            self.queries.append(q)
            if self.silent:
                s.recv(1)                                   # no answer: waits until the asking side gives up
                return
            ans = dns_answer(q, self.ips, self.rcode, self.qid)
            s.sendall(struct.pack("!H", len(ans)) + ans)
        finally:
            s.close()


class FakeTls(object):
    """The TLS socket of a fake target: one HTTP answer, then EOF."""

    def __init__(self, data):
        self.data, self.sent = data, b""

    def sendall(self, b):
        self.sent += b

    def settimeout(self, t):
        pass

    def recv_into(self, buf, n=0):
        n = min(n or len(buf), len(self.data))
        buf[:n], self.data = self.data[:n], self.data[n:]
        return n

    def setsockopt(self, *a):
        pass

    def close(self):
        pass


class ResolverFallbackTest(unittest.TestCase):
    """DoH to 1.1.1.1:443 dropped (the guard of the exit) -> plain DNS over TCP to 1.1.1.1:53, the same way."""

    def setUp(self):
        self.opened = []

    def open_tls(self, doh_ok=None, target=b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\nok"):
        def fake(via, ip, port, host, lim):
            self.opened.append((ip, port, host))
            if (ip, port) == (fetch.DOH_IP, 443):
                if doh_ok is None:
                    raise fetch.FetchError("connect", what="timeout")       # nft_dns_guard: the SYN is dropped
                body = json.dumps(doh_ok).encode()
                return FakeTls(b"HTTP/1.1 200 OK\r\nContent-Length: %d\r\n\r\n" % len(body) + body), 1.0
            return FakeTls(target), 1.0
        return mock.patch.object(fetch, "open_tls", fake)

    def test_dropped_doh_falls_back_to_plain_dns_over_tcp_through_the_same_way(self):
        via = DnsVia(["104.16.123.96", "104.16.124.96"])
        with self.open_tls():
            got = fetch.resolve("speed.example.com", via, fetch.Guard())
        self.assertEqual(got, ["104.16.123.96", "104.16.124.96"])
        self.assertEqual(self.opened, [(fetch.DOH_IP, 443, fetch.DOH_IP)])   # DoH first, as before
        self.assertEqual(via.calls, [("1.1.1.1", 53)])                         # then :53 by TCP, through ``via``
        self.assertIn(b"\x05speed\x07example\x03com\x00\x00\x01\x00\x01", via.queries[0])     # «A speed.example.com»
        self.assertFalse(collides(*via.calls[0]))

    def test_the_answer_of_the_fallback_passes_the_same_guard(self):
        for bad in ("10.0.0.1", "127.0.0.1", "169.254.169.254", "45.67.0.9"):
            via = DnsVia(["8.8.4.4", bad])
            with self.open_tls(), self.assertRaises(fetch.FetchError) as cm:
                fetch.resolve("a.example.com", via, fetch.Guard(gw_nets=["45.67.0.0/24"]))
            self.assertEqual(cm.exception.code, "addr", bad)

    def test_a_foreign_id_nxdomain_or_no_a_is_a_failure(self):
        for via, what in ((DnsVia(["8.8.4.4"], qid=0), "answer"), (DnsVia([], rcode=3), "rcode 3"),
                          (DnsVia([], rcode=2), "rcode 2"), (DnsVia([]), "no A")):
            with self.open_tls(), self.assertRaises(fetch.FetchError) as cm:
                fetch.resolve("a.example.com", via, fetch.Guard())
            self.assertEqual((cm.exception.code, cm.exception.args_.get("what")), ("dns", what))

    def test_a_silent_fallback_is_cut_by_its_time(self):
        via = DnsVia(["8.8.4.4"], silent=True)
        lim = fetch.limits(ttfb_s=0.5)
        t0 = time.monotonic()
        with self.open_tls(), self.assertRaises(fetch.FetchError) as cm:
            fetch.resolve("a.example.com", via, fetch.Guard(), lim)
        self.assertEqual((cm.exception.code, cm.exception.args_.get("what")), ("dns", "timeout"))
        self.assertLess(time.monotonic() - t0, 3.0)
        self.assertTrue(via.dns53)                                             # the next name of this way asks :53 at once

    def test_an_answer_of_doh_is_final(self):
        via = DnsVia(["8.8.4.4"])
        with self.open_tls(doh_ok={"Status": 3}), self.assertRaises(fetch.FetchError) as cm:
            fetch.resolve("nx.example.com", via, fetch.Guard())
        self.assertEqual(cm.exception.args_.get("what"), "rcode 3")
        with self.open_tls(doh_ok={"Status": 0, "Answer": [{"type": 1, "data": "8.8.8.8"}]}):
            self.assertEqual(fetch.resolve("a.example.com", via, fetch.Guard()), ["8.8.8.8"])
        self.assertEqual(via.calls, [])                                        # DoH worked: :53 never asked

    def test_safe_get_through_such_an_exit_and_doh_once_per_request(self):
        via = DnsVia(["104.16.123.96"])
        redirect = b"HTTP/1.1 302 Found\r\nLocation: https://b.example.com/x\r\nContent-Length: 0\r\n\r\n"
        answers = [redirect, b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\nok"]

        def fake(v, ip, port, host, lim):
            self.opened.append((ip, port, host))
            if (ip, port) == (fetch.DOH_IP, 443):
                raise fetch.FetchError("connect", what="timeout")
            return FakeTls(answers.pop(0)), 1.0
        with mock.patch.object(fetch, "open_tls", fake):
            r = fetch.safe_get("https://a.example.com/", via, fetch.limits(), fetch.Guard())
        self.assertEqual((r["status"], r["ip"], r["redirects"]), (200, "104.16.123.96", 1))
        # DoH tried once; the second hop asked :53 at once; the target was reached by the checked IP with its name
        self.assertEqual(self.opened, [(fetch.DOH_IP, 443, fetch.DOH_IP), ("104.16.123.96", 443, "a.example.com"),
                                       ("104.16.123.96", 443, "b.example.com")])
        self.assertEqual(via.calls, [("1.1.1.1", 53), ("1.1.1.1", 53)])
        self.assertGreater(r["rx"], 0)

    def test_doh_once_per_probe_run_two_requests_one_way(self):
        def doh_opens():
            return len([o for o in self.opened if (o[0], o[1]) == (fetch.DOH_IP, 443)])
        via = DnsVia(["104.16.123.96"])                     # a run builds the way of an exit once (run.Exit)
        with self.open_tls():
            for u in ("https://a.example.com/", "https://b.example.com/"):
                self.assertEqual(fetch.safe_get(u, via, fetch.limits(), fetch.Guard())["status"], 200)
        self.assertEqual(doh_opens(), 1)                                       # the second request: :53 at once
        self.assertEqual(via.calls, [("1.1.1.1", 53), ("1.1.1.1", 53)])
        # the next run has new ways: DoH is tried again (the flag never sticks to the class)
        a, b = fetch.Via("awg", mark=0x102), fetch.Via("awg", mark=0x102)
        a.dns53 = True
        self.assertFalse(b.dns53)
        self.assertFalse(fetch.Via("xray", port=12701).dns53)
        via2 = DnsVia(["104.16.123.96"])
        with self.open_tls():
            fetch.safe_get("https://a.example.com/", via2, fetch.limits(), fetch.Guard())
        self.assertEqual(doh_opens(), 2)


class TrustTunnelDnsTest(unittest.TestCase):
    """The DNS of a TrustTunnel device behind such an exit: a plain TCP upstream on :53 the guard lets by."""

    def test_a_plain_tcp_upstream_after_the_doh_of_the_same_resolver(self):
        ups = list(tt.DNS_UPSTREAMS)
        self.assertEqual(ups[0], "https://1.1.1.1/dns-query")                 # Р-6: DoH stays first
        plain = [u for u in ups if u.startswith("tcp://")]
        self.assertTrue(plain, "no plain upstream: every DNS of a TT device is dropped behind a guarded exit")
        for u in ups:
            p = urlsplit(u)
            port = p.port or {"https": 443, "tcp": 53}[p.scheme]
            self.assertEqual(collides(p.hostname, port), p.scheme == "https", u)
        # DnsLibs asks the upstreams in parallel (RTT-weighted random, no ordered failover): presence, not position
        self.assertIn("tcp://1.1.1.1:53", ups)


if __name__ == "__main__":
    unittest.main()
