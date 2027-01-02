"""V6T, test 11 (SPEC-V6T §11, §8, Р-10): the probe of IPv6 of an xray exit. A literal IPv6 only for the kind ``v6``
(``Guard.with6``), never a name, SOCKS ATYP=4, ``Host: [..]``; the guard refuses ULA, link-local, the loopback, NAT64,
IPv4-mapped, 6to4, the documentation range, a zone and the node's own addresses; ``trace`` believed only with a global
IPv6; the codes of a failure. The run: nothing while IPv6 of the devices is off; on — every xray exit at once, then
by its schedule, again at once for another key or after «dead»; the legs never; the bytes in the budget; the file
atomically, 0600, the gone exits out. The loss of IPv6 takes the mark out of gw_open6 and its flows of IPv6 away."""

import os
import socket
import stat
import time
from unittest import mock

from kaskad import nft, paths, state
from kaskad.gw import exits, net, v6net
from kaskad.gw.probe import fetch, run as prun, v6 as v6probe
from tests.gw.v6t_case import V6Case

OK_BODY = b"fl=1\nh=[2606:4700:4700::1111]\nip=2a01:4f8:aaaa::7\nts=1\nloc=FI\ntls=TLSv1.3\n"


class FakeSock(object):
    """A socket of SOCKS5: answers the greeting, then a CONNECT reply of ATYP 4."""

    def __init__(self, *a, **kw):
        self.sent = []
        self.replies = [b"\x05\x00", b"\x05\x00\x00\x04", b"\x00" * 18]
        FakeSock.last = self

    def settimeout(self, t):
        pass

    def gettimeout(self):
        return 5.0

    def connect(self, addr):
        self.addr = addr

    def sendall(self, data):
        self.sent.append(data)

    def recv(self, n):
        return self.replies.pop(0) if self.replies else b""

    def setsockopt(self, *a):
        pass

    def close(self):
        pass


class GuardTest(V6Case):
    def test_a_literal_only_for_the_kind_v6(self):
        g = fetch.Guard()
        with self.assertRaises(fetch.FetchError) as e:
            g.url(v6probe.TRACE_URL6)
        self.assertEqual(e.exception.code, "ipv6")
        g6 = g.with6()
        self.assertEqual(g6.url(v6probe.TRACE_URL6), ("2606:4700:4700::1111", 443, "/cdn-cgi/trace"))
        self.assertFalse(g.allow6)                                     # the guard of the run stays IPv4 only
        self.assertEqual(fetch.resolve("2606:4700:4700::1111", None, g6), ["2606:4700:4700::1111"])
        with self.assertRaises(fetch.FetchError) as e:
            g.addr6("2606:4700:4700::1111")
        self.assertEqual(e.exception.code, "ipv6")
        with self.assertRaises(fetch.FetchError) as e:
            fetch.resolve("2606:4700:4700::1111", None, g)
        self.assertEqual(e.exception.code, "ipv6")

    def test_ssrf_of_ipv6(self):
        g = fetch.Guard(node_addrs=["2a01:4f8:c0c:1234::2"]).with6()
        for a in ("fc00::1", "fd6b:6173:6b61:100::5", "fe80::1", "::1", "::", "64:ff9b::1.2.3.4",
                  "64:ff9b:1::5", "::ffff:1.2.3.4", "::ffff:127.0.0.1", "2001:db8::1", "2002:c000:0204::1", "ff02::1",
                  "fe80::1%eth0", "2a01:4f8:c0c:1234::2", "2001::1", "2001:2::1"):     # the last: not global, past gw_priv6
            with self.assertRaises(fetch.FetchError, msg=a) as e:
                g.addr6(a)
            self.assertEqual(e.exception.code, "addr", a)
            with self.assertRaises(fetch.FetchError, msg=a):
                g.url("https://[%s]/" % a)
        self.assertEqual(g.addr6("2606:4700:4700::1111"), "2606:4700:4700::1111")

    def test_no_ipv6_by_a_leg_nor_directly(self):
        for via in (fetch.Via("awg", mark=0x102), fetch.Via("direct")):
            with self.assertRaises(fetch.FetchError) as e:
                via.connect("2606:4700:4700::1111", 443, 1)
            self.assertEqual(e.exception.code, "ipv6")

    def test_socks_atyp_4_and_1(self):
        with mock.patch.object(fetch.socket, "socket", FakeSock):
            fetch._socks(12701, "2606:4700:4700::1111", 443, 1)
            self.assertEqual(FakeSock.last.sent[1], b"\x05\x01\x00\x04"
                             + socket.inet_pton(socket.AF_INET6, "2606:4700:4700::1111") + b"\x01\xbb")
            FakeSock.last.replies = []
            s = FakeSock()
            s.replies = [b"\x05\x00", b"\x05\x00\x00\x01", b"\x00" * 6]
            with mock.patch.object(fetch.socket, "socket", lambda *a, **kw: s):
                fetch._socks(12701, "1.1.1.1", 443, 1)
            self.assertEqual(s.sent[1], b"\x05\x01\x00\x01\x01\x01\x01\x01\x01\xbb")

    def test_host_in_brackets(self):
        s = FakeSock()
        fetch._request(s, "2606:4700:4700::1111", 443, "/cdn-cgi/trace")
        self.assertIn(b"\r\nHost: [2606:4700:4700::1111]\r\n", s.sent[0])
        s = FakeSock()
        fetch._request(s, "example.com", 8443, "/")
        self.assertIn(b"\r\nHost: example.com:8443\r\n", s.sent[0])


class CheckTest(V6Case):
    via = fetch.Via("xray", port=12701)

    def get(self, status=200, body=OK_BODY, err=None):
        def safe_get(url, via, lim=None, guard=None, keep=0, deadline=None):
            self.seen = (url, via, guard, lim, keep)
            if err is not None:
                e = err
                e.rx = 120
                raise e
            return {"status": status, "body": body, "rx": 900}
        return mock.patch.object(fetch, "safe_get", safe_get)

    def test_a_global_ipv6_is_believed(self):
        with self.get():
            r = v6probe.check(self.via, fetch.Guard())
        self.assertEqual(r, {"v6": True, "addr6": "2a01:4f8:aaaa::7", "loc": "FI", "bytes": 900})
        url, via, guard, lim, keep = self.seen
        self.assertEqual(url, "https://[2606:4700:4700::1111]/cdn-cgi/trace")
        self.assertTrue(guard.allow6)
        self.assertEqual((lim["max_bytes"], keep), (4096, 4096))

    def test_bad_bodies(self):
        for body in (b"ip=1.2.3.4\nloc=FI\n", b"ip=fd00::1\n", b"ip=::ffff:1.2.3.4\n", b"ip=64:ff9b::1\n", b"ip=2001:2::1\n",
                     b"loc=FI\n", b"ip=2a01:4f8::7%eth0\n", b"\xff" * 5000, b"x" * 4096 + b"\nip=2a01:4f8::7\n"):
            with self.get(body=body):
                self.assertEqual(v6probe.check(self.via, fetch.Guard()), {"v6": False, "err": "bad_body", "bytes": 900},
                                 body[:40])
        with self.get(status=403):
            self.assertEqual(v6probe.check(self.via)["err"], "bad_body")

    def test_the_codes_of_a_failure(self):
        for err, code in ((fetch.FetchError("socks", rep=1), "no_route"), (fetch.FetchError("socks", rep="eof"), "no_route"),
                          (fetch.FetchError("connect", what="ENETUNREACH"), "no_route"),
                          (fetch.FetchError("connect", what="timeout"), "timeout"), (fetch.FetchError("timeout"), "timeout"),
                          (fetch.FetchError("ttfb"), "timeout"), (fetch.FetchError("tls", what="SSLError"), "tls"),
                          (fetch.FetchError("cert"), "tls"), (fetch.FetchError("http", what="eof"), "bad_body"),
                          (ValueError("odd"), "bad_body")):
            with self.get(err=err):
                r = v6probe.check(self.via, fetch.Guard())
            self.assertEqual((r["v6"], r["err"]), (False, code), err)
            self.assertIn(r["err"], v6probe.CODES)

    def test_never_through_a_leg(self):
        with self.get():
            self.assertEqual(v6probe.check(fetch.Via("awg", mark=0x102)), {"v6": False, "err": "no_route", "bytes": 0})
            self.assertEqual(v6probe.check(None)["err"], "no_route")


class RunTest(V6Case):
    def setUp(self):
        super().setUp()
        self.answer = {"v6": True, "addr6": "2a01:4f8:aaaa::7", "loc": "FI", "bytes": 900}
        self.asked = []

        def check(via, guard=None, deadline=None):
            self.asked.append((via.kind, via.port, guard.allow6))
            return dict(self.answer)
        self._p = mock.patch.object(v6probe, "check", check)
        self._p.start()

    def tearDown(self):
        self._p.stop()
        super().tearDown()

    def run_once(self, st, now=None):
        now = self.now if now is None else now
        r = prun.Run(prun.context(self.w.runner, st=st, now=now), now, prun._mono() + prun.RUN_BUDGET_S)
        prun.do_v6(r, st)
        r.commit()
        return r

    def open6(self):
        return list(self.w.nft.table("kaskad6", "ip6")["sets"]["gw_open6"]["elems"])

    def file(self):
        p = v6net.exits_path()
        return v6net.load_exits6() if os.path.exists(p) else None

    def test_off_nothing(self):
        st = self.scenario()
        self.run_once(st)
        self.assertEqual((self.asked, self.file()), ([], None))
        self.assertNotIn("v6_due", (prun.read_state()["exits"].get(self.vid) or {}))

    def test_on_every_xray_exit_at_once_then_by_its_schedule(self):
        st = self.v6_on()
        self.run_once(st)
        self.assertEqual(self.asked, [("xray", fetch.PROBE_PORT_BASE + 1, False)])   # the leg of AmneziaWG — never
        doc = self.file()
        self.assertEqual(sorted(doc), [self.vid])
        rec = doc[self.vid]
        self.assertEqual((rec["v6"], rec["addr6"], rec["loc"]), (True, "2a01:4f8:aaaa::7", "FI"))
        self.assertTrue(v6net.exit_open(rec))
        self.assertEqual(stat.S_IMODE(os.stat(v6net.exits_path()).st_mode), 0o600)
        ps = prun.read_state()["exits"][self.vid]
        self.assertEqual(ps["budget"]["day_b"], 900)
        self.assertTrue(self.now + 1440 <= ps["v6_due"] <= self.now + 2160)
        self.run_once(st, self.now + 60)
        self.assertEqual(len(self.asked), 1)                                         # not due yet
        self.run_once(st, ps["v6_due"] + 1)
        self.assertEqual(len(self.asked), 2)

    def test_another_key_or_back_from_dead_at_once(self):
        st = self.v6_on()
        self.run_once(st)
        with mock.patch.object(prun, "_v6_fp", lambda x: "another"):
            self.run_once(st, self.now + 60)
        self.assertEqual(len(self.asked), 2)
        with mock.patch.object(prun, "_v6_fp", lambda x: "another"):
            snap = exits.load_snapshot()
            snap["exits"][self.vid] = {"state": "off", "reasons": ["dead"], "since": self.now}
            exits.save_snapshot(snap)
            self.run_once(st, self.now + 120)                                          # dead: noted, not due
            self.assertEqual(len(self.asked), 2)
            snap["exits"][self.vid] = {"state": "ok", "reasons": [], "since": self.now}
            exits.save_snapshot(snap)
            self.run_once(st, self.now + 180)
        self.assertEqual(len(self.asked), 3)

    def test_a_gone_exit_leaves_the_file(self):
        st = self.v6_on()
        self.probes({"e-gone000000": {"v6": True, "at": "2026-01-01T00:00:00Z"}})
        self.run_once(st)
        self.assertEqual(sorted(self.file()), [self.vid])

    def test_the_tick_runs_it_with_the_state(self):
        st = self.v6_on()
        seen = []
        with mock.patch.object(prun, "do_v6", lambda r, s: seen.append(s)), \
                mock.patch.object(prun, "do_geo", lambda *a: None), mock.patch.object(prun, "do_speed", lambda *a: None), \
                mock.patch.object(prun, "do_services", lambda *a: None):
            prun.tick(self.w.runner, now=self.now)
        self.assertEqual(len(seen), 1)
        self.assertEqual(seen[0]["gateway"]["v6"], st["gateway"]["v6"])

    def test_old_answer_closed_and_the_loss_of_ipv6_cuts_its_flows(self):
        st = self.v6_on()
        self.run_once(st)
        rec = self.file()[self.vid]
        at = v6net._ts(rec["at"])
        self.assertTrue(v6net.exit_open(rec, now=at + 7200))
        self.assertFalse(v6net.exit_open(rec, now=at + 7201))                         # older than 2 h — closed
        nft.apply(st, self.w.runner)
        net.update_map(self.w.runner, st)
        self.assertIn("0x301", self.open6())
        self.answer = {"v6": False, "err": "no_route", "bytes": 120}
        self.run_once(st, prun.read_state()["exits"][self.vid]["v6_due"] + 1)
        self.assertEqual(self.file()[self.vid]["err"], "no_route")
        del self.w.conntrack.calls[:]
        net.update_map(self.w.runner, state.load())
        self.assertNotIn("0x301", self.open6())
        self.assertIn(["-D", "-f", "ipv6", "--mark", "0x%x/0xff00ffff" % (v6net.CT_KASKAD | 0x301)],
                      self.w.conntrack.calls)

    def test_one_timeout_is_not_a_loss(self):
        """REV-3317-V6T-V4 З-2: a first timeout / tls after «IPv6 есть» keeps the record (``miss``, the same ``at``) and
        asks again in 5 min — 0x301 stays in gw_open6, no flow is cut; the second one in a row closes; no_route at
        once."""
        st = self.v6_on()
        self.run_once(st)
        good = self.file()[self.vid]
        nft.apply(st, self.w.runner)
        net.update_map(self.w.runner, st)
        for err in ("timeout", "tls"):
            with self.subTest(err):
                self.answer = {"v6": False, "err": err, "bytes": 0}
                t = prun.read_state()["exits"][self.vid]["v6_due"] + 1
                self.run_once(st, t)
                rec = self.file()[self.vid]
                self.assertEqual(rec, dict(good, miss=1))
                self.assertTrue(v6net.exit_open(rec))
                self.assertEqual(prun.read_state()["exits"][self.vid]["v6_due"], t + prun.V6_RETRY_S)
                del self.w.conntrack.calls[:]
                net.update_map(self.w.runner, state.load())
                self.assertIn("0x301", self.open6())
                self.assertFalse([c for c in self.w.conntrack.calls if c[:1] == ["-D"]])
                self.run_once(st, t + prun.V6_RETRY_S + 1)                          # the second in a row
                self.assertEqual((self.file()[self.vid]["v6"], self.file()[self.vid]["err"]), (False, err))
                self.answer = {"v6": True, "addr6": "2a01:4f8:aaaa::7", "loc": "FI", "bytes": 900}
                self.run_once(st, prun.read_state()["exits"][self.vid]["v6_due"] + 1)
                good = self.file()[self.vid]
                self.assertNotIn("miss", good)
        self.answer = {"v6": False, "err": "no_route", "bytes": 0}
        self.run_once(st, prun.read_state()["exits"][self.vid]["v6_due"] + 1)
        self.assertEqual(self.file()[self.vid]["v6"], False)

    def test_a_dead_exit_is_not_asked_and_a_late_probe_not_written(self):
        """REV-3317-V6T-V4 З-3: a dead exit is not in the queue (``back`` asks it once it is back); each probe has its
        own deadline from its start (not one for the whole queue); one that could not start in the run — nothing
        written, still due."""
        st = self.v6_on()
        snap = exits.load_snapshot()
        snap.setdefault("exits", {})[self.vid] = {"state": "off", "reasons": ["dead"], "since": self.now}
        exits.save_snapshot(snap)
        self.run_once(st)
        self.assertEqual((self.asked, self.file()), ([], None))
        seen = []

        def check(via, guard=None, deadline=None):
            seen.append(deadline)
            return dict(self.answer)
        x = mock.Mock()
        r = mock.Mock(deadline=1e12)
        with mock.patch.object(v6probe, "check", check), mock.patch.object(prun, "_mono", lambda: 1000.0):
            prun._v6_one(x, r, 1e12)
            self.assertEqual(seen, [1000.0 + v6probe.WORST_S])                  # its own, from its start
            self.assertIsNone(prun._v6_one(x, r, 1000.5))                      # the run is over: not started
        self.assertEqual(len(seen), 1)
        with mock.patch.object(prun, "_v6_one", lambda x, run, cap: None):
            snap["exits"][self.vid] = {"state": "ok", "reasons": [], "since": self.now}
            exits.save_snapshot(snap)
            self.run_once(st, self.now + 60)
        self.assertIsNone(self.file())
        self.assertIsNone(prun.read_state()["exits"][self.vid].get("v6_due"))
