"""Private gateway DNS, including old state, fail-closed reporting and route/ACL invariants."""
import os
from unittest import mock

from kaskad import state, util
from kaskad.errors import KaskadError
from kaskad.gw import addr, dns, net, vpn_dns as tls
from kaskad.gw import sys as gsys
from kaskad.rules import ops, priority
from tests.gw.v6t_case import V6Case


class PrivateDnsTest(V6Case):
    def setUp(self):
        super().setUp()
        self.st = self.scenario()
        self.st["site"] = {"domain": "gw.example.org"}

    def test_no_implicit_upgrade_or_placeholder(self):
        self.st["gateway"]["rules_doh"] = {"server_enabled": True}
        with mock.patch.object(tls, "probe") as check:
            priority.mutate_doh(self.st, block_public=True)
            doc = priority.doh_status(self.st)
            self.assertTrue(doc["block_public"])
            self.assertFalse(doc["server_enabled"])
            self.assertFalse(doc["doh_url"] or doc["dot_url"] or doc["ports"])
            check.assert_not_called()
        self.assertNotIn(tls.CHECK_NAME, dns.conf_text(self.st, via_pool=True))
        self.assertNotIn("vpn_tls", net.plan(self.st))
        self.assertEqual(["53"], net.dnsru_elems({"dnsru": True}))
        self.assertFalse(tls.wanted({"gateway": []}))

    def test_certificate_required_only_for_private_dns(self):
        with mock.patch.object(gsys, "apt_install") as apt:
            with self.assertRaises(KaskadError):
                tls.prepare(self.st, self.w.runner)
            with mock.patch.object(tls.site, "active", return_value={"staging": True}):
                self.assertEqual(tls.ready(self.st), "certificate")
            apt.assert_not_called()
        self.st["gateway"]["enabled"] = False
        self.assertEqual(tls.ready(self.st), "gateway")

    def test_opt_in_install_no_public_service(self):
        with mock.patch.object(tls.site, "active", return_value={"valid": True}), \
                mock.patch.object(gsys, "pkg_installed", return_value=False) as pkg, \
                mock.patch.object(gsys, "unit_active", return_value=False), \
                mock.patch.object(gsys, "apt_install") as apt:
            tls.prepare(self.st, self.w.runner)
            apt.assert_called_once_with(self.w.runner, ["dnsdist"], mask=("dnsdist.service",))
            pkg.return_value = True
            tls.prepare(self.st, self.w.runner)
            self.assertEqual(apt.call_count, 1)

    def test_port_conflict_and_invalid_inputs_before_install(self):
        runner = mock.Mock()
        runner.run.return_value = mock.Mock(ok=True, out="tcp LISTEN 0 128 0.0.0.0:25364 0.0.0.0:*\n")
        with mock.patch.object(tls.site, "active", return_value={"valid": True}), \
                mock.patch.object(gsys, "apt_install") as apt:
            with self.assertRaisesRegex(KaskadError, "25364"):
                tls.prepare(self.st, runner)
            with self.assertRaises(KaskadError):
                ops.set_doh(runner, server_enabled="false")
            apt.assert_not_called()

    def test_status_separate_from_blocking_and_trust(self):
        priority.mutate_doh(self.st, server_enabled=True)
        priority.mutate_doh(self.st, block_public=False)
        self.assertTrue(tls.wanted(self.st))
        state.save(self.st)
        self.assertTrue(tls.wanted(state.load()))
        self.assertIn("host-record=" + tls.CHECK_NAME + ",10.77.0.1", dns.conf_text(self.st, via_pool=True))
        with mock.patch.object(tls.site, "active", return_value={"valid": True}), \
                mock.patch.object(tls, "probe", side_effect=[True, False, False, True]) as check:
            self.assertEqual(tls.status(self.st)["ports"], [])
            check.assert_not_called()
            gsys.write_unit(tls.UNIT, tls.unit_text(self.st))
            https = tls.status(self.st)
            self.assertEqual([443], https["ports"])
            self.assertEqual(https["doh_url"], "https://gw.example.org/dns-query")
            self.assertEqual(https["dot_url"], "")
            self.assertEqual(https["bootstrap_ip"], addr.dns_ip(self.st))
            dot = tls.status(self.st)
            self.assertEqual([853], dot["ports"])
            self.assertEqual(dot["dot_url"], "tls://gw.example.org:853")
            self.assertEqual(dot["doh_url"], "")
            self.assertEqual(dot["server_error"], "unavailable")
        self.assertFalse(tls.status(self.st)["ports"])

    def test_public_and_private_toggles_are_independent(self):
        state.save(self.st)
        for path in (tls.site.privkey_path(), tls.site.fullchain_path()):
            util.atomic_write(path, "fixture")
        with mock.patch.object(tls.site, "active", return_value={"valid": True}), \
                mock.patch.object(tls, "prepare") as prepare, mock.patch.object(tls, "probe", return_value=True):
            ops.set_doh(self.w.runner, block_public=True)
            prepare.assert_not_called()
            doc = ops.set_doh(self.w.runner, server_enabled=True)["doh"]
            prepare.assert_called_once()
            self.assertTrue(doc["block_public"] and doc["server_enabled"])
            self.assertEqual(doc["ports"], [443, 853])
            doc = ops.set_doh(self.w.runner, server_enabled=False)["doh"]
            self.assertTrue(doc["block_public"])
            self.assertFalse(doc["ports"])
            self.assertFalse(os.path.exists(gsys.unit_path(tls.UNIT)))

    def test_lifecycle_does_not_modify_site_or_plain_dns(self):
        for path in (tls.site.privkey_path(), tls.site.fullchain_path()):
            util.atomic_write(path, "fixture")
        priority.mutate_doh(self.st, server_enabled=True)
        with mock.patch.object(tls.site, "active", return_value={"valid": True}):
            dns.apply(self.st, self.w.runner, via_pool=True, direct=False)
            self.assertTrue(os.path.exists(gsys.unit_path(tls.UNIT)))
            with open(tls.config_path(), encoding="utf-8") as f:
                config = f.read()
            self.assertIn("setACL({'10.77.0.0/16'})", config)
            self.assertNotIn("0.0.0.0:", config)
            self.assertNotIn("10.77.0.1:5364", config)
            self.assertIn("addTLSLocal('10.77.0.1:15354'", config)
            self.assertIn("addDOHLocal('10.77.0.1:25354'", config)
            unit = tls.unit_text(self.st)
            self.assertIn("DynamicUser=yes", unit)
            self.assertIn("LoadCredential=key.pem:", unit)
            self.assertIn("IPAddressDeny=any", unit)
            priority.mutate_doh(self.st, server_enabled=False)
            dns.apply(self.st, self.w.runner, via_pool=True, direct=False)
            self.assertFalse(os.path.exists(gsys.unit_path(tls.UNIT)))
            self.assertFalse(os.path.exists(tls.config_path()))
            self.assertTrue(os.path.exists(gsys.unit_path(dns.UNIT)))

    def test_private_only_before_public_blocker_and_pinned_connections(self):
        st = self.v6_on(self.st, save=False, dns6=True)
        priority.mutate_doh(st, block_public=True, server_enabled=True)
        p = dict(net.plan(st), dnsru=True, rx={})
        chains = dict(net.rules(st, p))
        pre = "\n".join(chains["gw_pre"])
        self.assertLess(pre.index("25354"), pre.index("ip saddr != @gw_live drop"))
        self.assertLess(pre.index("ip saddr != @gw_live drop"), pre.index("ct reply proto-src"))
        self.assertIn("ct reply proto-src != { 25364, 15364 } drop", pre)
        self.assertEqual(net.dnsru_elems(p), ["53", "443", "853"])
        self.assertEqual(net.dnsru_elems(dict(p, dnsru=False)), [])
        nat = chains["gw_dns"]
        for proto in tls.PORTS:
            endpoint = "ip saddr @gw_live ip daddr 10.77.0.1 tcp dport %d " % proto
            targets = [s for s in nat if s.startswith(endpoint) and "dnat to" in s]
            for backend in tls.backends(True, True, True):
                self.assertTrue(any(r.endswith(":%d" % tls.port(proto, backend)) for r in targets))
        for line in nat:
            if "@gw_dnsru" in line and "@gw_live" not in line:
                self.assertIn("dport 53 ", line)
        self.assertNotIn("gw_dnsru", "\n".join(net.dns_dnat_rules(st, {})))
