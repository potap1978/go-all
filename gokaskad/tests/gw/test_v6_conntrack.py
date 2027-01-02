"""V6T, test 7 (SPEC-V6T §11, §4 conntrack, С-2): the twins ``-f ipv6`` of the conntrack calls while IPv6 of the devices
is on (none while off); ``flush_direct_dns`` — the flows to kaskad-gw-dnsdirect6 (5384) of a device off «напрямую», no
twin ``-f ipv6`` (the queries go by IPv4, Р-9); out of gw_aaaa — by 5374 and 5384, into it — by 5354 and 5364; a mark
that leaves gw_open6 — its connections of IPv6 forgotten."""

from unittest import mock

from kaskad import nft, state
from kaskad.gw import dns, net, v6net
from tests.gw.test_v6_offbytes import unit_direct
from tests.gw.v6t_case import V6Case


class Case(V6Case):
    def setUp(self):
        super().setUp()
        unit_direct()

    def calls(self):
        return self.w.conntrack.calls

    def v6calls(self):
        return [c for c in self.calls() if c[:3] == ["-D", "-f", "ipv6"]]

    def save(self, st):
        state.save(st)
        return state.load()


class TwinsTest(Case):
    def test_on(self):
        st = self.v6_on()
        pfx = v6net.prefix(st)
        a10 = v6net.addr6(st, "10.77.1.10")
        self.assertEqual(net.flush_marks(self.w.runner, [0x102, 0x301]), 2)       # the fake: nothing of v4, 1 per twin
        self.assertEqual(self.v6calls(), [["-D", "-f", "ipv6", "--mark", "0x4b000102/0xff00ffff"],
                                          ["-D", "-f", "ipv6", "--mark", "0x4b000301/0xff00ffff"]])
        del self.calls()[:]
        net.flush_devices(self.w.runner, ["10.77.1.10", "10.77.5.10", "junk"], 0x102)
        self.assertEqual(self.v6calls(), [["-D", "-f", "ipv6", "-s", a10, "--mark", "0x4b000102/0xff00ffff"]])
        del self.calls()[:]
        net.flush_conntrack(self.w.runner, st)
        self.assertEqual(self.v6calls(), [["-D", "-f", "ipv6", "-s", pfx]])

    def test_excluded_kind_has_no_twin(self):
        self.v6_on(off=["wg"])
        net.flush_devices(self.w.runner, ["10.77.1.10", "10.77.3.10"], 0x102)
        st = state.load()
        self.assertEqual(self.v6calls(), [["-D", "-f", "ipv6", "-s", v6net.addr6(st, "10.77.3.10"), "--mark",
                                           "0x4b000102/0xff00ffff"]])

    def test_off_none(self):
        for rec in (None, {"on": False}, {"on": True, "mid": "0123456789abcdef"}):
            st = self.scenario()
            if rec is not None:
                st["gateway"]["v6"] = dict(rec, **({} if "mid" in rec else {"mid": v6net.mid_here()}))
                st = self.save(st)
            del self.calls()[:]
            net.flush_marks(self.w.runner, [0x102])
            net.flush_devices(self.w.runner, ["10.77.1.10"], 0x102)
            net.flush_conntrack(self.w.runner, st)
            net.flush_direct_dns(self.w.runner, st, {"10.77.1.10": 0x102})
            self.assertEqual(self.v6calls(), [], rec)
            self.assertFalse([c for c in self.calls() if "5384" in c or "5374" in c], rec)

    def test_the_saved_state_is_read_once_per_change(self):
        """The twins without ``st`` read state.json — again only when the file changed."""
        st = self.v6_on()
        net.flush_marks(self.w.runner, [0x102])
        st["gateway"]["v6"]["on"] = False
        self.save(st)
        del self.calls()[:]
        net.flush_marks(self.w.runner, [0x102])
        self.assertEqual(self.v6calls(), [])


class DirectDnsTest(Case):
    def flows(self, *rows):
        self.w.conntrack.port_flows = dict(((src, "udp", str(port)), 1) for src, port in rows)

    def deleted(self):
        return sorted((c[2], c[6]) for c in self.calls() if c[:2] == ["-D", "-s"] and "--reply-port-src" in c)

    def test_rd_taken_away(self):
        """A device off «напрямую»: its flows to 5384 go (and to 5364, as before); no twin ``-f ipv6``."""
        st = self.v6_on()
        nft.apply(st, self.w.runner)
        self.flows(("10.77.1.10", 5384), ("10.77.1.11", 5384), ("10.77.1.10", 5364))
        net.flush_direct_dns(self.w.runner, st, {"10.77.1.10": 0x102, "10.77.1.11": 0x201})
        self.assertEqual(self.deleted(), [("10.77.1.10", "5364"), ("10.77.1.10", "5384")])
        self.assertIn(["-L", "-p", "udp", "--reply-port-src", "5384"], self.calls())
        self.assertEqual(self.v6calls(), [])
        self.assertFalse([c for c in self.calls() if "ipv6" in c])

    def test_aaaa_out_and_in(self):
        """dns6: a device out of gw_aaaa — its flows to 5374/5384 go; in it — its flows to 5354/5364 go."""
        st = self.v6_on(dns6=True)
        self.probes(self.fresh(self.vid))
        live6 = mock.patch.object(dns, "live6", lambda: True)            # REV-3317-V6T-V4 З-4: both run now
        live6.start()
        self.addCleanup(live6.stop)
        nft.apply(st, self.w.runner)
        self.assertEqual(self.w.nft.elements("gw_aaaa"), ["10.77.1.12"])
        self.flows(("10.77.1.12", 5374), ("10.77.1.12", 5354), ("10.77.1.12", 5364),     # inside: the old ones go
                   ("10.77.1.10", 5374), ("10.77.1.10", 5384), ("10.77.1.10", 5354))     # outside: the AAAA ones go
        net.flush_direct_dns(self.w.runner, st, {"10.77.1.10": 0x102, "10.77.1.12": 0x301})
        self.assertEqual(self.deleted(), [("10.77.1.10", "5374"), ("10.77.1.10", "5384"), ("10.77.1.12", "5354"),
                                          ("10.77.1.12", "5364")])
        self.assertEqual(self.v6calls(), [])

    def test_without_dns6_gw_aaaa_is_not_asked(self):
        """Before V5 starts the dnsmasq of AAAA (``dns6`` false) a device of gw_aaaa asks 5354/5364 as always."""
        st = self.v6_on()
        self.probes(self.fresh(self.vid))
        nft.apply(st, self.w.runner)
        self.flows(("10.77.1.12", 5354), ("10.77.1.12", 5364))
        net.flush_direct_dns(self.w.runner, st, {"10.77.1.12": 0x301})
        self.assertEqual(self.deleted(), [("10.77.1.12", "5364")])               # IPv4's own pass: not «напрямую»
        self.assertFalse([c for c in self.calls() if "5354" in c or "5374" in c])

    def test_the_collector_after_gw_aaaa_changed(self):
        """update_map that changed only the IPv6 part (the probe of the exit went old) still runs the DNS flush."""
        st = self.v6_on(dns6=True)
        self.probes(self.fresh(self.vid))
        live6 = mock.patch.object(dns, "live6", lambda: True)
        live6.start()
        self.addCleanup(live6.stop)
        nft.apply(st, self.w.runner)
        self.assertEqual(self.w.nft.elements("gw_aaaa"), ["10.77.1.12"])
        self.assertTrue(net.update_map(self.w.runner, st) in (True, False))
        self.probes(self.fresh(self.vid, age=7300))
        self.flows(("10.77.1.12", 5374))
        del self.calls()[:]
        self.assertTrue(net.update_map(self.w.runner, st))
        self.assertEqual(self.w.nft.elements("gw_aaaa"), [])
        self.assertIn(("10.77.1.12", "5374"), self.deleted())
        self.assertIn(["-D", "-f", "ipv6", "--mark", "0x4b000301/0xff00ffff"], self.calls())   # out of gw_open6
