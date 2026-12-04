"""Ubuntu 26.04 LTS compatibility & SWARM-28 Lane 4 regression tests (U26-1, U26-2, U26-4, U26-5, U26-6, U26-7, and
gw/nodes/pkg.py HTTPS redirect / NAT64 / private-IP hardening)."""

import email.message
import hashlib
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
import urllib.response
from unittest import mock

from kaskad import paths
from kaskad.gw import awgkmod, registry
from kaskad.gw.inbounds import accel, awg, tunnel
from kaskad.gw.inbounds.base import InboundError
from kaskad.gw.nodes import agent, flow, pkg, scripts
from kaskad.sysrun import FakeRunner
from tests import nodes_world as nw
from tests.helpers import RootCase
from tests.test_gw_awgkmod import Kmod, KmodCase, NEW_HDR

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if os.path.join(REPO_ROOT, "tools") not in sys.path:
    sys.path.insert(0, os.path.join(REPO_ROOT, "tools"))
import k3_live_smoke_node as smoke_node  # noqa: E402


class U26SystemdBusRetryTest(RootCase):
    """U26-1: transient PID 1 / system D-Bus disconnects during systemd daemon-reexec."""

    def test_tunnel_systemctl_retries_bus_disconnect_only(self):
        sleeps = []
        calls = []

        def handler(argv, _inp):
            calls.append(list(argv))
            if len(calls) <= 2:
                return 1, "", "Failed to connect to system scope bus via local transport: Connection refused\n"
            return 0, "active\n", ""

        r = FakeRunner()
        r.on(["systemctl"], handler)
        with mock.patch.object(tunnel, "_sleep", sleeps.append):
            self.assertTrue(tunnel.is_active(r, "kaskad-gw-awg3.service"))
        self.assertEqual(len(calls), 3)
        self.assertEqual(sleeps, [0.2, 0.4])

        # Normal unit start failure must NOT retry or sleep.
        sleeps.clear()
        calls.clear()
        r2 = FakeRunner()
        r2.on(["systemctl"], lambda a, i: (calls.append(a) or (1, "", "Job for kaskad-gw-awg3.service failed.\n")))
        with mock.patch.object(tunnel, "_sleep", sleeps.append):
            with self.assertRaises(InboundError):
                tunnel.systemctl(r2, "start", "kaskad-gw-awg3.service")
        self.assertEqual(len(calls), 1)
        self.assertEqual(sleeps, [])

    def test_awg_apply_never_demotes_kernel_inbound_on_bus_disconnect(self):
        os.makedirs(paths.P("/etc/kaskad/gw"), 0o700, exist_ok=True)
        awgkmod.save({"schema": 1, "enabled": True, "kernels": ["7.0.0-44-generic"], "failed": {}})
        ad = registry.get("awg3")
        unit_file = tunnel.unit_file(ad.unit)
        os.makedirs(os.path.dirname(unit_file), 0o755, exist_ok=True)
        with open(unit_file, "w") as f:
            f.write("[Service]\nExecStart=/sbin/ip link add dev kgw-awg3 type amneziawg\n")

        st = {"gateway": {"enabled": True, "host": "198.51.100.10",
                          "inbounds": {"awg3": {"enabled": True, "port": 51823, "subnet": "10.77.4.0/24"}}}}
        sec = {}

        # Case 1: persistent bus disconnect raises InboundError WITHOUT marking awg3 failed in awg-kmod.json.
        r = FakeRunner()
        r.on(["systemctl"], (1, "", "Failed to connect to system scope bus via local transport: Connection refused\n"))
        with mock.patch.object(tunnel, "_sleep", lambda _s: None), \
                mock.patch.object(awg.WgFamily, "apply",
                                  side_effect=InboundError("systemctl enable --no-reload --now kaskad-gw-awg3.service: "
                                                           "Failed to connect to system scope bus via local transport: "
                                                           "Connection refused")):
            with self.assertRaises(InboundError):
                ad.apply(st, sec, r)
        self.assertEqual(awgkmod.load().get("failed"), {})

        # Case 2: WgFamily.apply succeeded, then is-active hits persistent bus disconnect -> raises, not mark_failed.
        with mock.patch.object(tunnel, "_sleep", lambda _s: None), \
                mock.patch.object(awg.WgFamily, "apply", return_value={"changed": False}):
            with self.assertRaises(InboundError):
                ad.apply(st, sec, r)
        self.assertEqual(awgkmod.load().get("failed"), {})

        # Case 3: real unit failure still marks failed and switches to userspace amneziawg-go.
        r_inactive = FakeRunner()
        r_inactive.on(["systemctl", "is-active"], (3, "failed\n", ""))
        r_inactive.on(["systemctl"], (0, "", ""))
        calls = []
        with mock.patch.object(awg.WgFamily, "apply",
                               side_effect=[InboundError("Job for kaskad-gw-awg3.service failed: exit-code"),
                                            {"switched": True}]) as m_apply, \
                mock.patch.object(awgkmod, "mark_failed",
                                  side_effect=lambda rn, k, why: calls.append((k, str(why)))):
            out = ad.apply(st, sec, r_inactive)
        self.assertEqual(out, {"switched": True})
        self.assertEqual(m_apply.call_count, 2)
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][0], "awg3")


class U26AccelModulesTest(RootCase):
    """U26-2: usr-merge /lib -> usr/lib, Ubuntu 26.04 built-in PPP modules, and dynamic HWE metas."""

    def setUp(self):
        super().setUp()
        os.makedirs(paths.P("/etc"), 0o755, exist_ok=True)
        with open(paths.P("/etc/os-release"), "w") as f:
            f.write('PRETTY_NAME="Ubuntu 26.04 LTS"\nID=ubuntu\nVERSION_ID="26.04"\n')

    def test_from_extra_resolves_usr_merged_lib_modules_path(self):
        r = FakeRunner()
        r.on(["modinfo", "-n", "l2tp_ppp"], (0, "/lib/modules/7.0.0-15-generic/kernel/net/l2tp/l2tp_ppp.ko.zst\n", ""))

        def dpkg_s(argv, _inp):
            p = argv[-1]
            if p.startswith("/lib/"):
                return 1, "", "dpkg-query: no path found matching pattern %s\n" % p
            return 0, "linux-modules-extra-7.0.0-15-generic: %s\n" % p, ""

        r.on(["dpkg-query", "-S"], dpkg_s)
        self.assertTrue(accel._from_extra(r, "l2tp_ppp"))

    def test_ubuntu_2604_no_extra_candidate_skips_broken_apt_and_reports_kernel_refusal(self):
        r = FakeRunner(binaries=("apt-cache",))
        r.on(["uname", "-r"], (0, "7.0.0-15-generic\n", ""))
        r.on(["apt-cache", "policy"], (0, "linux-modules-extra-7.0.0-15-generic:\n  Installed: (none)\n"
                                          "  Candidate: (none)\n", ""))
        # 1) Standard Ubuntu 26.04 kernel: modules live in linux-modules-7.0.0-15-generic -> []
        r.on(["modinfo", "-n"], (0, "/lib/modules/7.0.0-15-generic/kernel/net/l2tp/l2tp_ppp.ko.zst\n", ""))
        r.on(["dpkg-query", "-S"], lambda a, i: (1, "", "no path\n") if a[-1].startswith("/lib/")
             else (0, "linux-modules-7.0.0-15-generic: %s\n" % a[-1], ""))
        self.assertEqual(accel.extra_packages(r, ["l2tp"]), [])

        # 2) Custom Ubuntu 26.04 kernel missing PPP modules and no linux-modules-extra-* in APT -> [] & clean refusal.
        r2 = FakeRunner(binaries=("apt-cache",))
        r2.on(["uname", "-r"], (0, "7.0.0-15-custom\n", ""))
        r2.on(["modinfo", "-n"], (1, "", "modinfo: ERROR: Module l2tp_ppp not found.\n"))
        r2.on(["apt-cache", "policy"], (0, "N: Unable to locate package linux-modules-extra-7.0.0-15-custom\n", ""))
        r2.on(["systemctl"], (3, "inactive\n", ""))
        self.assertEqual(accel.extra_packages(r2, ["l2tp"]), [])
        ad = registry.get("l2tp")
        req = ad.requirements(r2)
        self.assertFalse(req["supported"])
        self.assertNotIn("linux-modules-extra-7.0.0-15-custom", req["packages"])
        self.assertNotIn("linux-modules-extra-7.0.0-15-custom", accel.fix_text(r2, "7.0.0-15-custom"))
        with self.assertRaises(InboundError):
            accel.install(r2, "l2tp")

    def test_ubuntu_2604_hwe_metas(self):
        installed = {"linux-image-virtual-hwe-26.04"}
        r = FakeRunner()
        r.on(["dpkg-query", "-W"], lambda a, i: (0, "install ok installed\n", "") if a[-1] in installed else (1, "", ""))
        self.assertEqual(accel.extra_meta(r, "7.0.0-44-generic"), "linux-image-extra-virtual-hwe-26.04")
        installed.add("linux-generic-hwe-26.04")
        self.assertIsNone(accel.extra_meta(r, "7.0.0-44-generic"))


class U26AwgKmodBootUnitTest(KmodCase):
    """U26-4 (BACKLOG #12 / M1): kaskad-gw-awgkmod.service starts AFTER awg-kmod.json exists on disk."""

    def world(self):
        return Kmod(self, kernel="7.0.0-44-generic", header=NEW_HDR)

    def test_boot_unit_started_after_state_saved_and_lock_released(self):
        started_state = []
        orig_sys = self.w.r._handlers[:]

        def sysctl(argv, _inp):
            if argv[:3] == ["systemctl", "start", awgkmod.BOOT_UNIT]:
                started_state.append((os.path.isfile(awgkmod.state_path()), awgkmod.enabled()))
                return 0, "", ""
            if argv[:2] == ["systemctl", "is-active"]:
                return (0, "active\n", "") if started_state else (3, "inactive\n", "")
            return 0, "", ""

        self.w.r._handlers = [(["systemctl"], sysctl)] + orig_sys
        out = awgkmod.install(self.w.r)
        self.assertTrue(out["ok"])
        self.assertEqual(started_state, [(True, True)])


class U26NodesHarnessAndHintsTest(unittest.TestCase):
    """U26-5, U26-6, U26-7, and Guardrail #4 (pkg.py HTTPS / NAT64 / private IP redirect checks)."""

    def test_nodeworld_isolates_host_sbin_and_tmpfs_disk_size(self):
        base = tempfile.mkdtemp(prefix="u26-nw-")
        self.addCleanup(shutil.rmtree, base, True)
        w = nw.NodeWorld(base)
        for p in w.path.split(":"):
            self.assertNotIn(p, ("/usr/sbin", "/sbin", "/usr/bin", "/bin"))
        os.unlink(w.stubs + "/useradd")
        p = subprocess_setup(w)
        self.assertEqual(p["message"], "no_useradd")
        # Default disk_free_mb is 20000 even if /tmp is small; low disk_mb triggers E_DISK_LOW.
        self.assertEqual(w.disk_free_mb(), 20000)
        w.facts(ver="26.04", disk_mb=873)
        self.assertEqual(w.disk_free_mb(), 873)
        with self.assertRaises(flow.NodeError) as cm:
            flow.check_facts({"time": 1000, "node": {"os": "ubuntu-26.04", "arch": "amd64", "mem_mb": 1962,
                                                     "disk_free_mb": w.disk_free_mb()}}, 1000)
        self.assertEqual(cm.exception.ncode, "E_DISK_LOW")

    def test_exit_node_os_hints_include_ubuntu_2604_and_debian_13(self):
        for lang in ("ru", "en"):
            with open(os.path.join(REPO_ROOT, "lib/kaskad/i18n/catalog", lang, "gw_nodes.json"), encoding="utf-8") as f:
                cat = json.load(f)
            msg = cat["gw_nodes.code.E_OS_UNSUPPORTED"]
            for sub in ("Ubuntu 24.04", "26.04", "Debian 12", "13"):
                self.assertIn(sub, msg, (lang, sub))
            with open(os.path.join(REPO_ROOT, "lib/kaskad/i18n/sh/gwexit.%s.sh" % lang), encoding="utf-8") as f:
                sh_txt = f.read()
            for sub in ("Ubuntu 24.04", "26.04", "Debian 12", "13"):
                self.assertIn(sub, sh_txt, (lang, sub))

    def test_smoke_node_failed_verdict_warns_on_non_kaskad_os_units(self):
        self.assertEqual(smoke_node.failed_verdict([]), ("PASS", "0 failed"))
        st, det = smoke_node.failed_verdict(["grub2-common.service", "systemd-networkd-wait-online.service"])
        self.assertEqual(st, "WARN")
        self.assertIn("grub2-common.service", det)
        st2, _ = smoke_node.failed_verdict(["grub2-common.service", "kaskad-dns.service"])
        self.assertEqual(st2, "FAIL")
        st3, _ = smoke_node.failed_verdict(["nginx.service"])
        self.assertEqual(st3, "FAIL")

    def test_pkg_net_blocks_non_https_private_and_nat64_urls_and_redirects(self):
        from kaskad import ghkey
        net = pkg.Net()
        for bad in ("http://github.com/o/r", "file:///etc/passwd", "https://user@github.com/o/r",
                    "https://127.0.0.1/x", "https://169.254.169.254/latest/meta-data/",
                    "https://[::ffff:127.0.0.1]/x", "https://[64:ff9b::a9fe:a9fe]/x", "https://[64:ff9b::7f00:1]/x",
                    "https://[fe80::1%25eth0]/x", "https://[fe80::1%eth0]/x"):
            with self.assertRaises(pkg.PkgError, msg=bad):
                net.get(bad)

        # Monkeypatching ghkey.open_github continues to intercept pkg.Net().get calls in tests.
        with mock.patch.object(ghkey, "open_github",
                               lambda req, timeout: urllib.response.addinfourl(
                                   io.BytesIO(b"STUB"), email.message.Message(), req.full_url, code=200)):
            self.assertEqual(net.get("https://api.github.com/repos/o/r/tarball/main"), b"STUB")

        for bad_loc in ("http://objects.example.com/x", "file:///etc/passwd", "https://169.254.169.254/x",
                        "https://[64:ff9b::a9fe:a9fe]/x", "https://evil@objects.example.com/x"):
            def https_bad(_handler, req, loc=bad_loc):
                h = email.message.Message()
                h["Location"] = loc
                r = urllib.response.addinfourl(io.BytesIO(b""), h, req.full_url, code=302)
                r.msg = "Found"
                return r

            with mock.patch("urllib.request.HTTPSHandler.https_open", https_bad):
                with self.assertRaises(pkg.PkgError, msg=bad_loc) as cm:
                    net.get("https://api.github.com/repos/o/r/tarball/main", key=nw.GH_KEY)
                self.assertEqual(cm.exception.code, "E_PKG_FETCH")

        # Relative HTTPS redirect + cross-origin HTTPS redirect strips Authorization header.
        seen_auth = []

        def https_rel(_handler, req):
            seen_auth.append((req.full_url, req.get_header("Authorization")))
            h = email.message.Message()
            if len(seen_auth) == 1:
                h["Location"] = "/repos/o/r/tarball/sha"
                r = urllib.response.addinfourl(io.BytesIO(b""), h, req.full_url, code=302)
            elif len(seen_auth) == 2:
                h["Location"] = "https://codeload.github.com/o/r/legacy.tar.gz/sha"
                r = urllib.response.addinfourl(io.BytesIO(b""), h, req.full_url, code=302)
            else:
                r = urllib.response.addinfourl(io.BytesIO(b"OK"), h, req.full_url, code=200)
            r.msg = "OK"
            return r

        with mock.patch("urllib.request.HTTPSHandler.https_open", https_rel):
            self.assertEqual(net.get("https://api.github.com/repos/o/r/tarball/main", key=nw.GH_KEY), b"OK")
        self.assertEqual(seen_auth[0][1], "token " + nw.GH_KEY)
        self.assertEqual(seen_auth[1][1], "token " + nw.GH_KEY)
        self.assertIsNone(seen_auth[2][1])


def subprocess_setup(w):
    import subprocess
    nid = "n-11223344"
    w.other_gateway(nid=nid)
    txt = scripts.setup(nid, "7f3a9c21d4e85b60", nw.PUBKEY, w.agent_source(), w.fp, 1794312600, root=w.R, path=w.path)
    p = subprocess.run(["/bin/bash", "-s"], input=txt.encode(), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                       env={"PATH": w.path, "LANG": "C"}, timeout=30)
    return json.loads(p.stdout.decode().strip().splitlines()[-1])


if __name__ == "__main__":
    unittest.main()
