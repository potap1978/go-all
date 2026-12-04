"""Regression tests for 3.3.7.28 network, routing, SSRF, DNS gate, migrate, state & systemd fixes
(NET-1..NET-8, SEC-B1 central subfetch.expand + goAmnezia normalization, and U26-1 gw/sys.py bus retry)."""

import fcntl
import http.client
import io
import ipaddress
import os
import ssl
import urllib.request
from unittest import mock

from kaskad import errors, nft, paths, secrets, state, sysrun, util
from kaskad.errors import KaskadError
from kaskad.gw import dns, exits, net, ops, subfetch, tofu, trace, xcount, xray
from kaskad.gw import sys as gsys
from kaskad.i18n import use_lang
from kaskad.migrate import apply as apply_mod
from kaskad.migrate import rollback
from kaskad.rules import apply as rapply
from kaskad.rules import ops as rops
from kaskad.rules import source, trackers
from tests.gw.test_dns_ru import GROUPS, pid
from tests.helpers import RootCase
from tests.migrate.env import Env
from tests.test_rules_gw import RulesGwCase


class MigrateRollbackGatewayGuardTest(RootCase):
    """NET-1: ``kaskadctl migrate rollback --to-legacy --yes`` refuses while the gateway is enabled."""

    def test_net1_rollback_refuses_while_gateway_enabled(self):
        env = Env(self, "pro_213").start()
        apply_mod.run(env.runner)
        st = state.load()
        st["gateway"] = {"enabled": True}
        state.save(st)
        with self.assertRaises(errors.ConflictError) as cm:
            rollback.run(env.runner)
        self.assertEqual(cm.exception.code, errors.CONFLICT)
        self.assertIsNotNone(env.nft.table)
        self.assertEqual(state.load()["engine"], "nft")
        with use_lang("en"):
            with self.assertRaises(errors.ConflictError) as cm_en:
                rollback.run(env.runner)
            self.assertIn("gateway", str(cm_en.exception).lower())


class SsrfAndNodeSelfProbeGuardTest(RootCase):
    """NET-2: NAT64 ``64:ff9b::/96``, ``::ffff:<node_ip4>``, multicast, and ``rules/source.py`` redirects."""

    def test_net2_tofu_subfetch_trackers_and_rules_source_guards(self):
        node = (ipaddress.ip_network("93.184.216.34/32"),)
        self.assertFalse(tofu._allowed("::ffff:93.184.216.34", node))
        self.assertFalse(tofu._allowed("64:ff9b::a9fe:a9fe", ()))
        self.assertFalse(tofu._allowed("64:ff9b::7f00:1", ()))
        self.assertFalse(tofu._allowed("64:ff9b:1::1", ()))
        self.assertFalse(tofu._allowed("ff02::1", ()))
        self.assertFalse(tofu._allowed("2606:4700:4700::1111%lo", ()))
        self.assertTrue(tofu._allowed("2606:4700:4700::1111", node))

        for bad_url in ("https://[64:ff9b::a9fe:a9fe]/sub", "https://[64:ff9b::7f00:1]/sub",
                        "https://[fe80::1%25lo]/sub", "https://[2606:4700:4700::1111%lo]/sub"):
            with self.assertRaises(KaskadError) as cm:
                subfetch.check_url(bad_url)
            self.assertEqual(cm.exception.code, errors.USAGE)
        with self.assertRaises(KaskadError) as cm2:
            subfetch.check_url("https://nat64.example/sub", resolve=lambda _h: ["64:ff9b::a9fe:a9fe"])
        self.assertEqual(cm2.exception.code, errors.USAGE)

        doc = trackers.parse(b"udp://[64:ff9b::7f00:1]:6969/announce\nudp://[2606:4700:4700::1111]:6969/announce\n")
        self.assertEqual(doc["ip6"], [("2606:4700:4700::1111", 6969)])

        redir = source._Redirects([])
        req = urllib.request.Request("https://github.com/hydraponique/roscomvpn-geoip/releases/latest/download/geoip.dat")
        with self.assertRaises(source.FetchError):
            redir.redirect_request(req, None, 302, "Found", {}, "http://example.com/geoip.dat")
        with self.assertRaises(source.FetchError):
            redir.redirect_request(req, None, 302, "Found", {}, "https://169.254.169.254/latest/meta-data")
        with self.assertRaises(source.FetchError):
            redir.redirect_request(req, None, 302, "Found", {}, "https://[64:ff9b::a9fe:a9fe]/geoip.dat")
        with self.assertRaises(source.FetchError):
            redir.redirect_request(req, None, 302, "Found", {}, "https://[2606:4700:4700::1111%lo]/geoip.dat")
        with self.assertRaises(source.FetchError):
            source.Http().get("http://example.com/geoip.dat", 1024)


class SubfetchSocketAndHttpExceptionTest(RootCase):
    """NET-3: SSLSocket FD closed when ``wrap_socket`` detaches ``raw``, and ``HTTPException`` caught cleanly."""

    def test_net3_sslsocket_closed_and_http_exception_caught(self):
        closed_socks = []

        class FakeRaw(object):
            def __init__(self):
                self.detached = False
                self.raw_closed = False

            def detach(self):
                self.detached = True

            def close(self):
                if not self.detached:
                    self.raw_closed = True

        class FakeSSL(object):
            def __init__(self, raw):
                raw.detach()
                self.closed = False
                closed_socks.append(self)

            def getpeercert(self, binary_form=False):
                if binary_form:
                    return b"self-signed-der"
                return {"subjectAltName": (("DNS", "sub.example.org"),)}

            def makefile(self, *_a, **_kw):
                return io.BytesIO(b"HTTP/1.1 200 OK\r\nContent-Length: 9\r\n\r\nvless://x")

            def sendall(self, _data):
                pass

            def close(self):
                self.closed = True

        class FakeCtx(object):
            check_hostname = True
            verify_mode = ssl.CERT_REQUIRED

            def wrap_socket(self, raw, server_hostname=None):
                return FakeSSL(raw)

        with mock.patch("socket.create_connection", lambda *_a, **_kw: FakeRaw()), \
                mock.patch.object(subfetch, "_ctx", lambda: FakeCtx()):
            st, _loc, body = subfetch._open("https", "sub.example.org", 443, "/s", "93.184.216.34")
            self.assertEqual((st, body), (200, b"vless://x"))
            names = subfetch._ca_names("93.184.216.34", 443)
            self.assertEqual(names, ["sub.example.org"])
            ans = subfetch._get("https", "sub.example.org", 443, "/s", "93.184.216.34")
            self.assertEqual(ans.status, 200)
        self.assertEqual(len(closed_socks), 3)
        self.assertTrue(all(s.closed for s in closed_socks))

        def bad_open(*_a, **_kw):
            raise http.client.BadStatusLine("garbage")

        with self.assertRaises(KaskadError):
            subfetch.fetch("https://93.184.216.34/sub", opener=bad_open)
        with self.assertRaises(KaskadError):
            subfetch.fetch_sub("https://93.184.216.34/sub", getter=bad_open)


class CentralSubfetchExpandAndGoAmneziaTest(RulesGwCase):
    """SEC-B1 Guardrail #2: ``ops.exit_add`` expands subscriptions safely and normalizes goAmnezia URLs."""

    def test_sec_b1_exit_add_blocks_ssrf_and_normalizes_goamnezia(self):
        ran_script = []
        orig_run = self.w.runner.run

        def spy_run(argv, **kw):
            if len(argv) >= 2 and argv[1] == "--egress-add":
                ran_script.append(kw.get("input"))
            return orig_run(argv, **kw)

        self.w.runner.run = spy_run
        for payload in ("https://127.0.0.1/sub",
                        "vless://00000000-0000-0000-0000-000000000001@93.184.216.34:443#x\n"
                        "https://169.254.169.254/latest/meta-data\noutput /etc/cron.d/pwn\n#"):
            with self.assertRaises(KaskadError) as cm:
                ops.exit_add(self.w.runner, payload)
            self.assertEqual(cm.exception.code, errors.USAGE)
        self.assertEqual(ran_script, [])

        local_secret = self.path("/etc/kaskad/secrets.json")
        self.write("/etc/kaskad/secrets.json", "{}", 0o600)
        with mock.patch.object(subfetch, "fetch", lambda *_a, **_kw: local_secret + "\n"):
            with self.assertRaises(KaskadError) as cm_path:
                ops.exit_add(self.w.runner, "https://93.184.216.34/sub")
            self.assertEqual(cm_path.exception.code, errors.USAGE)
        self.assertEqual(ran_script, [])

        tok = "s-" + ("A" * 43)
        seen_paths = []

        def fake_open(scheme, host, port, path, ip):
            seen_paths.append(path)
            return 200, None, b"vpn://examplekey\n"

        for suffix in ("", "/", "/all.yaml", "/mihomo.yaml"):
            got = subfetch.expand("https://sub.example/" + tok + suffix,
                                  resolve=lambda _h: ["93.184.216.34"], opener=fake_open)
            self.assertEqual(got, "vpn://examplekey\n")
        self.assertEqual(seen_paths, ["/" + tok + "/all.vpn"] * 4)


class DnsRuGateImmediateSyncTest(RulesGwCase):
    """NET-4 (BACKLOG #14 / M4 + symmetric failure): ``gw_dnsru`` synced immediately after ``dns.apply``."""

    def setUp(self):
        super().setUp()
        self.write("/run/systemd/resolve/resolv.conf", "nameserver 77.88.8.8\n", 0o644)
        self._p = [mock.patch.object(rapply, "groups", lambda *_a, **_kw: dict(GROUPS)),
                   mock.patch.object(rapply, "kernel_clients", lambda *_a, **_kw: True),
                   mock.patch.object(rapply, "ready", lambda *_a, **_kw: True)]
        for p in self._p:
            p.start()

    def tearDown(self):
        for p in self._p:
            p.stop()
        super().tearDown()

    def test_net4_initial_apply_and_rules_apply_open_gate_and_failure_closes_gate(self):
        st = self.ru_state()
        ct = self.w.conntrack
        ct.port_flows = {("10.77.1.10", "udp", "5354"): 1, ("10.77.1.11", "udp", "5354"): 1}
        ops._apply(st, secrets.load(), self.w.runner, probe=False)
        self.assertEqual(self.w.nft.elements(net.DNSRU), ["53"])
        self.assertEqual(ct.port_flows, {("10.77.1.11", "udp", "5354"): 1})

        # Reset to closed gate and unstarted dnsru, then verify rules.ops.apply_system opens gw_dnsru immediately
        self.w.sysd.units.pop(dns.UNIT_RU, None)
        if os.path.exists(self.path("/etc/systemd/system/kaskad-gw-dnsru.service")):
            os.unlink(self.path("/etc/systemd/system/kaskad-gw-dnsru.service"))
        rops.apply_system(self.w.runner)
        self.assertEqual(self.w.nft.elements(net.DNSRU), ["53"])

        # Symmetric failure: dnsru was running before nft.apply (gate {"53"}), then restart fails -> gate closed ({})
        pid(False, 4300)
        ct.port_flows = {("10.77.1.10", "udp", "5394"): 1, ("10.77.1.11", "udp", "5354"): 1}
        with mock.patch.object(dns, "_apply_ru",
                               lambda *_a, **_kw: {"changed": True, "port": dns.PORT_RU, "error": "busy"}):
            ops._apply(state.load(), secrets.load(), self.w.runner, probe=False)
        self.assertEqual(self.w.nft.elements(net.DNSRU), [])
        self.assertEqual(ct.port_flows, {("10.77.1.11", "udp", "5354"): 1})


class XcountFamilyMismatchTest(RootCase):
    """NET-5: ``xcount.family_of`` stays 4 for TrustTunnel or IPv4 ``sendThrough`` even on AAAA-only hosts."""

    def test_net5_family_of_checks_tt_and_v4_send_through(self):
        base = {
            "id": "e-245ce61ebb",
            "kind": "xray",
            "role": "abroad",
            "proto": "vless",
            "outbound": {
                "protocol": "vless",
                "settings": {"vnext": [{"address": "v6only.example", "port": 443,
                                        "users": [{"id": "u", "flow": "xtls-rprx-vision"}]}]},
            },
        }
        with mock.patch.object(exits, "server_family", lambda _h, **_kw: 6):
            self.assertEqual(xcount.family_of(base), 6)
            tt = dict(base, proto=exits.TT_PROTO)
            self.assertEqual(xcount.family_of(tt), 4)
            inline_v4 = dict(base, outbound=dict(base["outbound"], sendThrough="198.51.100.10"))
            self.assertEqual(xcount.family_of(inline_v4), 4)
            util.ensure_dir(os.path.dirname(xray.config_path()), 0o700)
            util.atomic_write(xray.config_path(), util.json_text({
                "outbounds": [{"tag": "gx-e-245ce61ebb", "protocol": "vless", "sendThrough": "198.51.100.10"}]
            }), 0o600)
            self.assertEqual(xcount.family_of(base), 4)


class StateDamagedContainerTest(RootCase):
    """NET-6: ``state.load()`` raises ``StateError`` (never ``TypeError``) on non-container fields."""

    def test_net6_non_container_fields_raise_state_error(self):
        for broken in ({"schema": 1, "engine": "legacy", "forwards": None},
                       {"schema": 1, "engine": "legacy", "migrations": "oops"},
                       {"schema": 1, "engine": "legacy", "gateway": []}):
            util.ensure_dir(os.path.dirname(paths.state()), 0o700)
            util.atomic_write(paths.state(), util.json_text(broken), 0o600)
            with self.assertRaises(errors.StateError):
                state.load()


class ResolvePrivateAaaaOnlyWarningTest(RootCase):
    """NET-7 (BACKLOG #10): ``_resolve_private`` skips false ``xkeep_unresolved`` warning for AAAA-only exits."""

    def test_net7_aaaa_only_abroad_exit_logs_no_unresolved_warning(self):
        net._XKEEP_FAIL.clear()
        net._XKEEP_TOLD.clear()
        logged = []
        pool = [
            {"id": "e-1111111111", "kind": "xray", "role": "abroad", "proto": "vless",
             "outbound": {"protocol": "vless", "settings": {"vnext": [{"address": "v6only.example", "port": 443}]}}},
            {"id": "e-2222222222", "kind": "xray", "role": "abroad", "proto": "vless",
             "outbound": {"protocol": "vless", "settings": {"vnext": [{"address": "dead.example", "port": 443}]}}},
        ]
        with mock.patch.object(trace, "resolve", lambda *_a, **_kw: ([], None)), \
                mock.patch.object(exits, "server_family",
                                  lambda h, **_kw: 6 if h == "v6only.example" else None), \
                mock.patch.object(util, "log_tr", lambda key, **kw: logged.append((key, kw))):
            got = net.xray_private_servers(pool, resolve=True)
        self.assertEqual(got, [])
        self.assertEqual(logged, [("gw_net.log.xkeep_unresolved", {"name": "dead.example"})])


class UnwantedDnsRuWatchdogAndTofuLockTest(RulesGwCase):
    """NET-8: ``ops.check`` does not restart unwanted ``kaskad-gw-dnsru``; ``tofu._Locked`` closes FD on interrupt."""

    def test_net8_ops_check_skips_unwanted_dnsru_and_tofu_closes_fd(self):
        st = self.scenario(save=True)
        ops._apply(st, secrets.load(), self.w.runner, probe=False)
        self.assertFalse(dns.ru_wanted(state.load()))
        self.write("/etc/systemd/system/kaskad-gw-dnsru.service", "[Unit]\n", 0o644)
        self.w.sysd.units[dns.UNIT_RU] = {"active": False, "enabled": True}
        restarts = []
        orig_run = self.w.runner.run

        def spy_run(argv, **kw):
            if argv[:2] == ["systemctl", "restart"] and dns.UNIT_RU in argv:
                restarts.append(list(argv))
            return orig_run(argv, **kw)

        self.w.runner.run = spy_run
        chk = ops.check(state.load(), self.w.runner, repair=True)
        self.assertEqual(restarts, [])
        self.assertFalse([p for p in chk if dns.UNIT_RU in p.get("detail", "")])
        self.assertFalse(os.path.exists(self.path("/etc/systemd/system/kaskad-gw-dnsru.service")))

        # tofu._Locked FD leak on interrupt during sleep
        lp = tofu.lock_path()
        os.makedirs(os.path.dirname(lp), mode=0o711, exist_ok=True)
        holder = os.open(lp, os.O_WRONLY | os.O_CREAT, 0o600)
        try:
            fcntl.flock(holder, fcntl.LOCK_EX | fcntl.LOCK_NB)
            lk = tofu._Locked()
            with mock.patch.object(tofu.time, "sleep", side_effect=KeyboardInterrupt):
                with self.assertRaises(KeyboardInterrupt):
                    lk.__enter__()
            with self.assertRaises(OSError):
                os.fstat(lk.fd)
        finally:
            os.close(holder)


class SystemdBusDisconnectRetryTest(RootCase):
    """U26-1 Guardrail #5: ``gw/sys.py`` retries transient PID 1 bus disconnects with bounded backoff."""

    def test_u26_1_transient_bus_disconnect_retried_only_for_bus_errors(self):
        bus_err = "Failed to connect to system scope bus via local transport: Connection refused\n"
        seq = [
            sysrun.Result(["systemctl"], 1, "", bus_err),
            sysrun.Result(["systemctl"], 1, "", "Transport endpoint is not connected\n"),
            sysrun.Result(["systemctl"], 0, "active\n", ""),
        ]
        sleeps = []

        class FakeRunner(object):
            def __init__(self, items):
                self.items = list(items)
                self.calls = 0

            def run(self, _argv, **_kw):
                self.calls += 1
                return self.items.pop(0) if len(self.items) > 1 else self.items[0]

        r = FakeRunner(seq)
        with mock.patch.object(gsys, "_sleep", lambda d: sleeps.append(d), create=True):
            self.assertTrue(gsys.unit_active(r, "kaskad-gw-xray.service"))
        self.assertEqual(r.calls, 3)
        self.assertEqual(sleeps, [0.2, 0.4])

        # Real non-bus systemctl failure must fail immediately with 0 retries
        sleeps2 = []
        r2 = FakeRunner([sysrun.Result(["systemctl"], 1, "", "Job for kaskad-gw-xray.service failed.\n")])
        with mock.patch.object(gsys, "_sleep", lambda d: sleeps2.append(d), create=True):
            with self.assertRaises(KaskadError):
                gsys.systemd(r2, "start", "kaskad-gw-xray.service")
        self.assertEqual((r2.calls, sleeps2), (1, []))
