"""Unit tests for Wave 1 / Wave 2 Gap-A:
- [q08] Safe Xray Core status, check, update (26.3.27 -> 26.11.9+), rollback, and REALITY mihomo minClientVer guard.
- [q47 / q41(B)] WhiteVPN v0.8/v0.9 & HostGuard ground-truth detection + 4-point automatic heal_compat remediation
  (WHITEVPN_HOSTGUARD docker-proxy UDP fix, DOCKER-USER, whitevpn_allow ipset + custom.txt, IPv6 sysctl + ip6tables,
  systemd service/timer after whitevpn-firewall.service, actual SSH port UFW opening, and clean purge/unenroll).
- [q39 / q47] Exit probe targets (/etc/kaskad/probe_targets.json) get/set helpers, DoH/SSRF guard, non-DoH HTTP-204
  automatic fallback, and exits-groups.js Probe Targets dialog + nodes.js UI & i18n parity gates.
"""

import contextlib
import hashlib
import io
import json
import os
import re
import shlex
import shutil
import socket
import stat
import subprocess
import tempfile
import threading
import unittest
import zipfile
from unittest import mock

from kaskad import paths, sysrun, util
from kaskad.errors import KaskadError
from kaskad.gw import exits, xray
from kaskad.gw.inbounds import vless
from kaskad.gw.nodes import agent, flow, manage, store, web
from kaskad.i18n import use_lang
from tests import jsparts
from tests.gwcase import GwCase
from tests.test_nodes_agent import AgentCase
from tests.test_nodes_u import UCase

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
STATIC = os.path.join(ROOT, "lib", "kaskad", "panel", "static")
HAS_NODE = bool(shutil.which("node"))


def _build_xray_zip(binary_bytes, filename="xray", is_symlink=False):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zi = zipfile.ZipInfo(filename)
        mode = (0o120777 if is_symlink else 0o100755)
        zi.external_attr = mode << 16
        zf.writestr(zi, binary_bytes)
    raw = buf.getvalue()
    return raw, hashlib.sha256(raw).hexdigest()


class _FakeResp(object):
    def __init__(self, data):
        self._buf = io.BytesIO(data if isinstance(data, bytes) else data.encode("utf-8"))

    def read(self, n=-1):
        return self._buf.read(n)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class XrayCoreLifecycleAndMihomoTest(GwCase):
    """[q08]: Safe Xray core check, update, config-test, custom pin, rollback, and REALITY minClientVer guard."""

    def test_baseline_pin_and_dgst_parser(self):
        self.assertEqual(xray.XRAY_VERSION, "26.3.27")
        st = xray.core_status(self.w.runner)
        self.assertTrue(st["ok"])
        self.assertEqual(st["current_version"], "26.3.27")
        self.assertEqual(st["pinned_version"], "26.3.27")
        self.assertFalse(st["custom_active"])
        self.assertFalse(st["can_rollback"])
        self.assertTrue(st["binary_present"])

        sample_sha = "ab" * 32
        dgst = (
            "MD5= 11223344556677889900aabbccddeeff\n"
            "SHA1= 1122334455667788990011223344556677889900\n"
            "SHA2-256= " + sample_sha.upper() + "\r\n"
            "SHA2-512= " + ("cd" * 64) + "\n"
        )
        self.assertEqual(xray.parse_dgst_sha256(dgst), sample_sha)
        self.assertEqual(xray.parse_dgst_sha256(dgst.encode("utf-8")), sample_sha)
        for bad in ("", "MD5= 1234\n", "SHA2-256= short\n",
                    "SHA2-256= %s\nSHA2-256= %s\n" % ("aa" * 32, "bb" * 32)):
            with self.assertRaises(KaskadError):
                xray.parse_dgst_sha256(bad)

    def test_reality_min_client_ver_guard_for_mihomo(self):
        vl = vless.VlessInbound()
        st = {
            "gateway": {
                "enabled": True,
                "inbounds": {"vless": {"enabled": True, "port": 8443, "security": "reality",
                                       "sni": "www.microsoft.com", "dest": "www.microsoft.com:443"}},
                "devices": [],
            }
        }
        sec = {}
        vl.prepare(st, sec)

        # 1. Gateway adapter_inbounds ALWAYS injects "minClientVer": "" into server realitySettings
        with mock.patch.object(xray, "_adapters", lambda _s: [("vless", vl)]):
            ibs = xray.adapter_inbounds(st, sec)
        self.assertEqual(ibs[0]["streamSettings"]["realitySettings"]["minClientVer"], "")

        # 2. Explicit min_client_ver customization is preserved untouched
        st["gateway"]["inbounds"]["vless"]["min_client_ver"] = "1.8.0"
        with mock.patch.object(xray, "_adapters", lambda _s: [("vless", vl)]):
            ibs_custom = xray.adapter_inbounds(st, sec)
        self.assertEqual(ibs_custom[0]["streamSettings"]["realitySettings"]["minClientVer"], "1.8.0")
        st["gateway"]["inbounds"]["vless"].pop("min_client_ver")

        # 3. Direct VlessInbound.xray_inbounds also injects minClientVer when custom pin > 26.3.27 is active
        pin_doc = {"version": "26.11.9", "arch": xray.arch(), "sha256": "cd" * 32}
        util.atomic_write(xray.custom_pin_path(), util.json_text(pin_doc), 0o600)
        (ib_direct,) = vl.xray_inbounds(st, sec)
        self.assertEqual(ib_direct["streamSettings"]["realitySettings"]["minClientVer"], "")

    def test_check_update_config_guard_and_rollback_lifecycle(self):
        cur_arch = xray.arch()
        asset = xray.XRAY_RELEASE_ASSETS[cur_arch]
        new_bin = b"#!/bin/sh\n# Xray 26.11.9 fake binary\n"
        new_bin_sha = hashlib.sha256(new_bin).hexdigest()
        zip_bytes, zip_sha = _build_xray_zip(new_bin)
        dgst_bytes = ("SHA2-256= %s\n" % zip_sha).encode("ascii")

        rel_json = json.dumps({
            "tag_name": "v26.11.9",
            "published_at": "2026-11-09T12:00:00Z",
            "assets": [
                {"name": asset, "browser_download_url": "%sv26.11.9/%s" % (xray.GITHUB_DOWNLOAD_PREFIX, asset)},
                {"name": asset + ".dgst",
                 "browser_download_url": "%sv26.11.9/%s.dgst" % (xray.GITHUB_DOWNLOAD_PREFIX, asset)},
            ],
        }).encode("utf-8")

        def fake_urlopen(req, timeout=10.0):
            u = req.full_url if hasattr(req, "full_url") else str(req)
            if u == xray.GITHUB_LATEST_RELEASE_URL:
                return _FakeResp(rel_json)
            if u.endswith(".dgst"):
                return _FakeResp(dgst_bytes)
            if u.endswith(".zip"):
                return _FakeResp(zip_bytes)
            raise AssertionError("unexpected URL: %s" % u)

        chk = xray.check_latest_release(urlopen=fake_urlopen)
        self.assertTrue(chk["ok"])
        self.assertEqual(chk["latest_version"], "26.11.9")
        self.assertEqual(chk["current_version"], "26.3.27")
        self.assertTrue(chk["update_available"])
        self.assertEqual(chk["asset_name"], asset)

        # Prepare active gateway unit, /opt/kaskad/gw/xray copy, and legacy xray.json missing minClientVer
        from kaskad.gw import sys as gsys
        xray.install_binary(self.w.runner)
        os.makedirs(os.path.dirname(gsys.unit_path(xray.UNIT)), exist_ok=True)
        util.atomic_write(gsys.unit_path(xray.UNIT), "[Service]\nExecStart=/bin/true\n", 0o644)
        self.w.sysd.units[xray.UNIT] = {"active": True, "enabled": True}
        legacy_cfg = {
            "inbounds": [{
                "tag": "gw-vless", "listen": "0.0.0.0", "port": 8443, "protocol": "vless",
                "settings": {"clients": [], "decryption": "none"},
                "streamSettings": {"network": "tcp", "security": "reality",
                                   "realitySettings": {"show": False, "dest": "www.microsoft.com:443",
                                                       "xver": 0, "serverNames": ["www.microsoft.com"],
                                                       "privateKey": "priv", "shortIds": ["0102"]}},
            }],
            "outbounds": [{"protocol": "freedom", "tag": "direct"}],
        }
        os.makedirs(os.path.dirname(xray.config_path()), exist_ok=True)
        util.atomic_write(xray.config_path(), util.json_text(legacy_cfg), 0o600)

        # Handler for extracted temporary xray binary (.xray-upd-*/xray)
        test_fail = [False]

        def tmp_xray_handler(argv, _inp):
            if len(argv) >= 2 and argv[1] == "version":
                return 0, "Xray 26.11.9 (Xray, Penetrates Everything.)\n", ""
            if len(argv) >= 4 and argv[1:3] == ["run", "-test"]:
                if test_fail[0]:
                    return 23, "Failed to start: invalid test config\n", ""
                with open(argv[4], "r", encoding="utf-8") as fh:
                    tested = json.load(fh)
                rs = tested["inbounds"][0]["streamSettings"]["realitySettings"]
                if rs.get("minClientVer") != "":
                    return 23, "missing minClientVer\n", ""
                return 0, "Configuration OK.\n", ""
            return 1, "", "bad args"

        orig_run = self.w.runner.run

        def intercept_run(argv, *a, **kw):
            if argv and "/.xray-upd-" in str(argv[0]):
                rc, out, err = tmp_xray_handler(argv, None)
                return sysrun.Result(argv, rc, out, err)
            return orig_run(argv, *a, **kw)

        baseline_sha = xray.file_sha256(paths.egress_xray())

        with mock.patch.object(self.w.runner, "run", side_effect=intercept_run):
            # 1. Config rejection aborts before touching live binary
            test_fail[0] = True
            with self.assertRaises(KaskadError):
                xray.update_core(runner=self.w.runner, target_version="26.11.9", urlopen=fake_urlopen)
            self.assertEqual(xray.file_sha256(paths.egress_xray()), baseline_sha)
            self.assertFalse(os.path.exists(xray.custom_pin_path()))

            # 2. Valid update activates 26.11.9, patches legacy xray.json, writes 0600 pin & 0755 prev, restarts unit
            test_fail[0] = False
            upd = xray.update_core(runner=self.w.runner, urlopen=fake_urlopen)

        self.assertTrue(upd["ok"])
        self.assertEqual(upd["current_version"], "26.11.9")
        self.assertTrue(upd["custom_active"])
        self.assertTrue(upd["can_rollback"])
        self.assertTrue(upd["restarted"])
        self.assertEqual(upd["sha256"], new_bin_sha)
        self.assertEqual(xray.file_sha256(paths.egress_xray()), new_bin_sha)
        self.assertEqual(xray.file_sha256(xray.run_binary()), new_bin_sha)
        self.assertEqual(xray.file_sha256(xray.prev_binary_path()), baseline_sha)
        self.assertEqual(stat.S_IMODE(os.stat(xray.custom_pin_path()).st_mode), 0o600)
        self.assertTrue(xray.is_pinned(paths.egress_xray()))
        self.assertIn(new_bin_sha, xray.verify_pins()["accepted_sha256"])

        with open(xray.config_path(), "r", encoding="utf-8") as fh:
            saved_cfg = json.load(fh)
        self.assertEqual(saved_cfg["inbounds"][0]["streamSettings"]["realitySettings"]["minClientVer"], "")

        # 3. Tampered xray.prev is refused during rollback
        with open(xray.prev_binary_path(), "wb") as fh:
            fh.write(b"tampered")
        with self.assertRaises(KaskadError):
            xray.rollback_core(runner=self.w.runner)
        # Restore valid prev backup and verify clean rollback
        with open(xray.prev_binary_path(), "wb") as fh:
            from tests.fakes_gw import FAKE_XRAY
            fh.write(FAKE_XRAY)
        os.chmod(xray.prev_binary_path(), 0o755)

        rb = xray.rollback_core(runner=self.w.runner)
        self.assertTrue(rb["ok"])
        self.assertEqual(rb["current_version"], "26.3.27")
        self.assertFalse(rb["custom_active"])
        self.assertFalse(rb["can_rollback"])
        self.assertFalse(os.path.exists(xray.custom_pin_path()))
        self.assertEqual(xray.file_sha256(paths.egress_xray()), baseline_sha)
        self.assertEqual(xray.file_sha256(xray.run_binary()), baseline_sha)

    def test_update_security_guards_ssrf_digest_and_symlink(self):
        for bad_ver in ("26.11.9/../../evil", "http://127.0.0.1/x", "26.11.9\n", "٢٦.١١.٩", "../26.11.9", 123):
            with self.assertRaises(KaskadError, msg=repr(bad_ver)):
                xray.update_core(runner=self.w.runner, target_version=bad_ver,
                                 urlopen=lambda *a, **k: _FakeResp(b""))

        # Digest mismatch rejected
        zip_bytes, _ = _build_xray_zip(b"binary")
        bad_dgst = ("SHA2-256= " + ("00" * 32) + "\n").encode("ascii")
        with self.assertRaises(KaskadError):
            xray.update_core(
                runner=self.w.runner, target_version="26.11.9",
                urlopen=lambda req, timeout=10.0: _FakeResp(bad_dgst if req.full_url.endswith(".dgst") else zip_bytes),
            )

        # Symlink inside zip archive rejected
        sym_zip, sym_sha = _build_xray_zip(b"/etc/passwd", is_symlink=True)
        sym_dgst = ("SHA2-256= %s\n" % sym_sha).encode("ascii")
        with self.assertRaises(KaskadError):
            xray.update_core(
                runner=self.w.runner, target_version="26.11.9",
                urlopen=lambda req, timeout=10.0: _FakeResp(sym_dgst if req.full_url.endswith(".dgst") else sym_zip),
            )


class _StatefulNodeEnv(object):
    """Stateful fake Linux netfilter/ipset/sysctl/ufw/systemctl environment for testing WhiteVPN v0.9 remediation."""

    def __init__(self, root_dir, fallback_run=None):
        self.R = root_dir
        self.fallback_run = fallback_run
        self.tables = {
            "iptables": {
                "INPUT": ["-N INPUT", "-A INPUT -j WHITEVPN_HOSTGUARD"],
                "WHITEVPN_HOSTGUARD": [
                    "-N WHITEVPN_HOSTGUARD",
                    "-A WHITEVPN_HOSTGUARD -s 172.16.0.0/12 -j DROP",
                ],
                "DOCKER-USER": [
                    "-N DOCKER-USER",
                    "-A DOCKER-USER -s 172.29.172.0/24 -d 172.29.172.1/32 -j DROP",
                    "-A DOCKER-USER -j RETURN",
                ],
                "FORWARD": [
                    "-N FORWARD",
                    "-A FORWARD -j DROP",
                ],
            },
            "ip6tables": {
                "INPUT": ["-N INPUT", "-A INPUT -j DROP"],
                "OUTPUT": ["-N OUTPUT", "-A OUTPUT -j ACCEPT"],
                "FORWARD": ["-N FORWARD", "-A FORWARD -j DROP"],
                "DOCKER-USER": ["-N DOCKER-USER", "-A DOCKER-USER -j DROP"],
            },
        }
        self.ipsets = {
            "whitevpn_allow": set(),
            "whitevpn_doh": {"1.1.1.1", "8.8.8.8", "9.9.9.9"},
            "blocked_ips": set(),
        }
        self.ufw_active = False
        self.ufw_rules = []
        self.ufw_order = []
        self.sysctls = {}
        self.units_enabled = set()

    def run(self, argv, stdin=None, timeout=60):
        cmd = argv[0]
        if cmd in ("iptables", "ip6tables"):
            tbl = self.tables[cmd]
            op = argv[1] if len(argv) > 1 else ""
            chain = argv[2] if len(argv) > 2 else ""
            if op == "-S":
                if chain not in tbl:
                    return 1, "", "No chain"
                return 0, "\n".join(tbl[chain]) + "\n", ""
            if op == "-I":
                if chain not in tbl:
                    return 1, "", "No chain"
                pos = int(argv[3])
                if pos < 1 or pos > len(tbl[chain]):
                    return 1, "", "Index of insertion too big\n"
                rule_str = "-A %s %s" % (chain, " ".join(argv[4:]))
                tbl[chain].insert(pos, rule_str)
                return 0, "", ""
            if op == "-D":
                if chain not in tbl:
                    return 1, "", "No chain"
                target = "-A %s %s" % (chain, " ".join(argv[3:]))
                if target in tbl[chain]:
                    tbl[chain].remove(target)
                    return 0, "", ""
                return 1, "", "No matching rule"
            return 1, "", "unsupported op"
        if cmd == "ipset":
            sub = argv[1] if len(argv) > 1 else ""
            if sub == "list":
                if argv[2:3] == ["-n"]:
                    return 0, "\n".join(sorted(self.ipsets)) + "\n", ""
                name = argv[2] if len(argv) > 2 else ""
                if name in self.ipsets:
                    return 0, "Name: %s\n" % name, ""
                return 1, "", "does not exist"
            if sub == "add":
                name, ip_val = argv[2], argv[3]
                if name in self.ipsets:
                    self.ipsets[name].add(ip_val)
                    return 0, "", ""
                return 1, "", "no set"
            if sub == "del":
                name, ip_val = argv[2], argv[3]
                if name in self.ipsets:
                    self.ipsets[name].discard(ip_val)
                return 0, "", ""
            if sub == "save":
                lines = []
                for k in sorted(self.ipsets):
                    for v in sorted(self.ipsets[k]):
                        lines.append("add %s %s" % (k, v))
                return 0, "\n".join(lines) + "\n", ""
        if cmd == "sysctl" and argv[1:2] == ["-w"] and len(argv) > 2:
            k, _, v = argv[2].partition("=")
            self.sysctls[k] = v
            if k == "net.ipv6.conf.all.forwarding":
                p = os.path.join(self.R, "proc/sys/net/ipv6/conf/all/forwarding")
                os.makedirs(os.path.dirname(p), exist_ok=True)
                with open(p, "w", encoding="utf-8") as fh:
                    fh.write(v + "\n")
            return 0, "%s = %s\n" % (k, v), ""
        if cmd == "ufw":
            if argv[1:2] == ["status"]:
                st_str = "Status: active\n" if self.ufw_active else "Status: inactive\n"
                return 0, st_str, ""
            if argv[1:2] == ["allow"] and len(argv) > 2:
                self.ufw_order.append(("allow", argv[2]))
                if argv[2] not in self.ufw_rules:
                    self.ufw_rules.append(argv[2])
                return 0, "Rule added\n", ""
            if argv[1:3] == ["--force", "enable"]:
                self.ufw_order.append(("enable", ""))
                self.ufw_active = True
                return 0, "Firewall is active\n", ""
        if cmd == "systemctl":
            if argv[1:2] == ["daemon-reload"]:
                return 0, "", ""
            if argv[1:2] == ["enable"]:
                self.units_enabled.add(argv[-1])
                return 0, "", ""
            if argv[1:2] == ["disable"]:
                self.units_enabled.discard(argv[-1])
                return 0, "", ""
            if argv[1:2] == ["list-units"]:
                return 0, "whitevpn-firewall.service loaded active exited\n", ""
        if cmd == "nft":
            return 127, "", ""
        if self.fallback_run is not None:
            return self.fallback_run(argv, stdin=stdin, timeout=timeout)
        return 1, "", ""


class WhiteVpnAutoHealAndUfwTest(AgentCase):
    """[q47 + q41(B)]: Ground-truth WhiteVPN v0.8/v0.9 4-point remediation, UFW SSH safety, and clean purge."""

    def read(self, rel):
        # k3-select: files=!* — the test agent reads its temporary root
        with open(self.R + rel, "rb") as fh:
            return fh.read()

    def test_ground_truth_whitevpn_detection_4point_heal_idempotency_and_purge(self):
        # Create ground-truth WhiteVPN v0.9 paths (/opt/block-traffic, /etc/block-ips, /usr/local/bin/blockme)
        os.makedirs(self.R + "/opt/block-traffic/whitelist", exist_ok=True)
        with open(self.R + "/opt/block-traffic/apply_firewall.sh", "w", encoding="utf-8") as fh:
            fh.write("#!/bin/sh\n")
        with open(self.R + "/opt/block-traffic/whitelist/custom.txt", "w", encoding="utf-8") as fh:
            fh.write("198.51.100.1 # admin-existing\n")
        os.makedirs(self.R + "/etc/block-ips", exist_ok=True)
        os.makedirs(self.R + "/usr/local/bin", exist_ok=True)
        open(self.R + "/usr/local/bin/blockme", "w").close()
        os.makedirs(self.R + "/proc/sys/net/ipv6/conf/all", exist_ok=True)
        with open(self.R + "/proc/sys/net/ipv6/conf/all/forwarding", "w", encoding="utf-8") as fh:
            fh.write("0\n")

        env = _StatefulNodeEnv(self.R, fallback_run=agent.run)
        with mock.patch.dict(os.environ, dict(os.environ), clear=True), \
                mock.patch.object(agent, "run", side_effect=env.run):
            cf0 = agent._conflicts()
            self.assertTrue(cf0["whitevpn"])
            self.assertTrue(cf0["hostguard"])
            self.assertTrue(cf0["docker_user_drop"])
            self.assertIs(cf0["ipv6_forwarding"], False)

            # Run heal-compat over SSH mediator with non-standard SSH port 2222, UFW opt-in, domain TLS, and RU v4/v6
            req = {
                "contract": 1,
                "ru_v4": ["203.0.113.10"],
                "ru_v6": ["2001:db8:10::1"],
                "udp_ports": [443, 51820],
                "tcp_ports": [443],
                "need_v6": True,
                "ssh_port": 2222,
                "ufw_enable": True,
                "domain_tls": True,
            }
            doc1 = self.call("heal-compat", json.dumps(req).encode("ascii"))
            self.assertTrue(doc1["ok"], doc1)
            self.assertTrue(doc1["all_healed"])
            self.assertTrue(doc1["timer"])
            for item in ("sysctl_forwarding", "ipv6_forwarding", "iptables_input",
                         "whitevpn_hostguard", "docker_user", "whitevpn_allow",
                         "ip6tables_forward", "ufw", "compat_service"):
                self.assertIn(item, doc1["fixed"])

            # Verify Point A: WHITEVPN_HOSTGUARD allows RELATED,ESTABLISHED + br+/docker0 UDP replies BEFORE 172.16/12 DROP,
            # while leaving TCP SSRF DROP intact!
            wvhg = env.tables["iptables"]["WHITEVPN_HOSTGUARD"]
            drop_idx = wvhg.index("-A WHITEVPN_HOSTGUARD -s 172.16.0.0/12 -j DROP")
            br_udp_idx = wvhg.index("-A WHITEVPN_HOSTGUARD -i br+ -p udp -m comment --comment kaskad-compat-udp -j RETURN")
            est_idx = wvhg.index(
                "-A WHITEVPN_HOSTGUARD -m conntrack --ctstate RELATED,ESTABLISHED -m comment --comment kaskad-compat -j RETURN"
            )
            self.assertLess(est_idx, drop_idx)
            self.assertLess(br_udp_idx, drop_idx)

            # Verify DOCKER-USER priority-1 RETURN rules sit BEFORE 172.29.172.0/24 DROP
            du4 = env.tables["iptables"]["DOCKER-USER"]
            du_drop_idx = du4.index("-A DOCKER-USER -s 172.29.172.0/24 -d 172.29.172.1/32 -j DROP")
            du_ru_idx = du4.index("-A DOCKER-USER -s 203.0.113.10 -m comment --comment kaskad-compat -j RETURN")
            self.assertLess(du_ru_idx, du_drop_idx)

            # Verify Idempotency: running heal-compat a second time produces identical rule counts (zero duplicates)
            snap_du4 = list(env.tables["iptables"]["DOCKER-USER"])
            snap_wvhg = list(env.tables["iptables"]["WHITEVPN_HOSTGUARD"])
            doc2 = self.call("heal-compat", json.dumps(req).encode("ascii"))
            self.assertTrue(doc2["ok"])
            self.assertEqual(env.tables["iptables"]["DOCKER-USER"], snap_du4)
            self.assertEqual(env.tables["iptables"]["WHITEVPN_HOSTGUARD"], snap_wvhg)

            # Verify Point B: whitevpn_allow ipset + custom.txt + /etc/ipset.rules
            self.assertIn("203.0.113.10", env.ipsets["whitevpn_allow"])
            wl_txt = self.read(agent.WHITEVPN_WHITELIST_CUSTOM).decode("utf-8")
            self.assertIn("198.51.100.1 # admin-existing", wl_txt)
            self.assertEqual(wl_txt.count("203.0.113.10 # kaskad-compat"), 1)
            self.assertIn("add whitevpn_allow 203.0.113.10", self.read(agent.WHITEVPN_IPSET_RULES).decode("utf-8"))

            # Verify Point C: sysctl file + live ipv6 forwarding + ip6tables FORWARD keeps trailing general DROP
            sysctl_txt = self.read(agent.COMPAT_SYSCTL).decode("utf-8")
            self.assertIn("net.ipv6.conf.all.forwarding = 1", sysctl_txt)
            self.assertEqual(self.read("/proc/sys/net/ipv6/conf/all/forwarding").decode().strip(), "1")
            fw6 = env.tables["ip6tables"]["FORWARD"]
            self.assertEqual(fw6[-1], "-A FORWARD -j DROP")
            self.assertIn("-A FORWARD -s 2001:db8:10::1 -m comment --comment kaskad-compat -j ACCEPT", fw6)

            # Verify Point D: systemd unit orders After=whitevpn-firewall.service and compat-restore works from CLI
            unit_txt = self.read(agent.COMPAT_UNIT).decode("utf-8")
            self.assertIn("whitevpn-firewall.service", unit_txt)
            self.assertIn(agent.COMPAT_TIMER, env.units_enabled)
            out_buf = io.StringIO()
            rc_rest = agent.main(["compat-restore"], environ={}, stdin=io.BytesIO(b""), stdout=out_buf)
            self.assertEqual(rc_rest, 0)
            self.assertTrue(json.loads(out_buf.getvalue())["restored"])

            # Verify Fix 3 / q41(B): UFW opened actual SSH port 2222/tcp + 80/tcp + 443/tcp + UDP ports BEFORE enable!
            self.assertEqual(env.ufw_order[0], ("allow", "2222/tcp"))
            self.assertEqual(env.ufw_order.count(("enable", "")), 1)
            enable_idx = env.ufw_order.index(("enable", ""))
            before_enable = [rule for op, rule in env.ufw_order[:enable_idx] if op == "allow"]
            self.assertNotIn("22/tcp", env.ufw_rules)
            for expected_rule in ("2222/tcp", "80/tcp", "443/tcp", "443/udp", "51820/udp"):
                self.assertIn(expected_rule, before_enable)
                self.assertIn(expected_rule, env.ufw_rules)

            # Verify Purge / unenroll removes ALL compat files, units, iptables rules, and ipset entries cleanly!
            with open(self.R + "/.user-kaskad", "w"):
                pass
            os.makedirs(self.R + "/etc/sudoers.d", exist_ok=True)
            os.makedirs(self.R + "/usr/local/sbin", exist_ok=True)
            for p in ("/etc/sudoers.d/kaskad-node", agent.NODE, agent.SELF):
                with open(self.R + p, "w", encoding="utf-8") as fh:
                    fh.write("x\n")
            un = self.call("unenroll", b'{"confirm": "unenroll"}')
            self.assertTrue(un["ok"], un)

        for gone_path in (agent.COMPAT_SYSCTL, agent.COMPAT_CONF, agent.COMPAT_SCRIPT,
                          agent.COMPAT_UNIT, agent.COMPAT_TIMER_UNIT):
            self.assertFalse(os.path.lexists(self.R + gone_path), gone_path)
        for tbl_map in env.tables.values():
            for lines in tbl_map.values():
                for ln in lines:
                    self.assertNotIn("kaskad-compat", ln)
        self.assertNotIn("203.0.113.10", env.ipsets["whitevpn_allow"])
        wl_after = self.read(agent.WHITEVPN_WHITELIST_CUSTOM).decode("utf-8")
        self.assertIn("198.51.100.1 # admin-existing", wl_after)
        self.assertNotIn("kaskad-compat", wl_after)
        self.w.fire_timers()
        self.assertEqual(self.w.leftovers(), [])


class ManageHealAndWebOptsTest(UCase):
    """End-to-end manage.heal_node_compat + flow.add auto-heal + web.facts_of / what_opts validation."""

    def test_manage_heal_node_compat_clears_warnings_and_passes_ru_ips_and_ports(self):
        n, _ui = self.ready()
        store.update_node(n["id"], port=2222, warnings=["whitevpn_hostguard", "docker_user_drop", "ipv6_forwarding"])
        captured = []

        def fake_call(sess, action, words, stdin_bytes):
            captured.append((action, json.loads(stdin_bytes.decode("ascii"))))
            return {
                "ok": True, "code": "OK", "message": "",
                "fixed": ["sysctl_forwarding", "ipv6_forwarding", "whitevpn_hostguard", "docker_user", "ufw"],
                "sysctl": agent.COMPAT_SYSCTL, "timer": True, "all_healed": True,
                "ufw": {"active": True, "ssh_port": 2222, "tcp_ports": [443], "udp_ports": [443]},
            }

        with mock.patch.object(manage, "_call", side_effect=fake_call):
            res = manage.heal_node_compat(n["id"], gw_ips=["198.51.100.55", "2001:db8:55::1"], ufw_enable=True)
        self.assertTrue(res["ok"])
        self.assertIn("whitevpn_hostguard", res["fixed"])
        self.assertEqual(captured[0][0], "heal-compat")
        sent = captured[0][1]
        self.assertEqual(sent["ssh_port"], 2222)
        self.assertEqual(sent["ru_v4"], ["198.51.100.55"])
        self.assertEqual(sent["ru_v6"], ["2001:db8:55::1"])
        self.assertTrue(sent["ufw_enable"])
        updated = self.node(n["id"])
        self.assertEqual(updated["warnings"], [])
        self.assertTrue(updated["compat_healed"])
        self.assertTrue(updated["ufw_enabled"])

    def test_web_facts_conflicts_ufw_enable_and_kaskad_v6_false_default_v4(self):
        info = {
            "node": {"os": "ubuntu-24.04", "arch": "amd64", "mem_mb": 2048, "disk_free_mb": 20000},
            "addrs": [{"family": 4, "addr": "192.0.2.40"}, {"family": 6, "addr": "2001:db8::40"}],
            "products": {"goinstaller": None, "goamnezia": None, "govless": None},
            "ufw": {"active": False, "limit22": False},
            "conflicts": {"whitevpn": True, "hostguard": True, "docker_user_drop": True, "ipv6_forwarding": False},
        }
        with use_lang("en"):
            facts = web.facts_of(info)
        self.assertEqual([c["code"] for c in facts["conflicts"]],
                         ["whitevpn_hostguard", "docker_user_drop", "ipv6_forwarding"])
        self.assertTrue(all(c["text"] and "<" not in c["text"] for c in facts["conflicts"]))

        # When kaskad_v6 is False, omitted families defaults to [4] instead of [4, 6]
        facts_no_k6 = dict(facts, kaskad_v6=False)
        opts = web.what_opts({
            "products": ["goamnezia"], "ga_mode": "lite", "accept_terms": True,
            "ufw_enable": True, "auto_compat": True,
        }, facts_no_k6)
        self.assertEqual(opts["families"], [4])
        self.assertTrue(opts["ufw_enable"])
        self.assertTrue(opts["auto_compat"])


class ProbeTargetsAndNonDohFallbackTest(unittest.TestCase):
    """[q39 + q47]: get_probe_targets / set_probe_targets validation & non-DoH HTTP-204 fallback."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="k3-gap-a-q39-")
        self._old_root = os.environ.get("KASKAD_ROOT")
        os.environ["KASKAD_ROOT"] = self.tmp
        os.makedirs(paths.etc(), exist_ok=True)
        exits._TARGETS.clear()
        exits._TARGETS_SIG[0] = None

    def tearDown(self):
        if self._old_root is None:
            os.environ.pop("KASKAD_ROOT", None)
        else:
            os.environ["KASKAD_ROOT"] = self._old_root
        exits._TARGETS.clear()
        exits._TARGETS_SIG[0] = None
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_get_set_reset_and_doh_ssrf_guards(self):
        init = exits.get_probe_targets()
        self.assertFalse(init["custom"])
        self.assertEqual(init["path"], "/etc/kaskad/probe_targets.json")
        self.assertIn("http://connectivitycheck.gstatic.com/generate_204", init["defaults"])

        saved = exits.set_probe_targets([
            "http://connectivitycheck.gstatic.com/generate_204",
            "https://www.gstatic.com/generate_204",
        ])
        self.assertTrue(saved["custom"])
        self.assertEqual(saved["targets"], [
            "http://connectivitycheck.gstatic.com/generate_204",
            "https://www.gstatic.com/generate_204",
        ])
        self.assertEqual(exits.probe_targets("abroad")["http"], "http://connectivitycheck.gstatic.com/generate_204")

        # Reject > 8 URLs, SSRF private/NAT64 IPs, and public/WhiteVPN DoH resolvers
        with self.assertRaises(KaskadError):
            exits.set_probe_targets(["http://example%d.com/204" % i for i in range(9)])
        for bad_url in (
            "http://127.0.0.1/generate_204",
            "http://169.254.169.254/latest",
            "http://10.0.0.1/204",
            "http://[64:ff9b::1.1.1.1]/204",
            "https://1.1.1.1/generate_204",
            "https://8.8.8.8/generate_204",
            "https://9.9.9.9/generate_204",
            "https://94.140.14.14/204",
            "https://dns.google/resolve",
            "https://cloudflare-dns.com/dns-query",
            "https://any.example.com/dns-query",
            "http://example.com:853/204",
            "ftp://example.com/204",
        ):
            with self.assertRaises(KaskadError, msg=bad_url):
                exits.set_probe_targets([bad_url])

        # Reset via empty list restores built-in defaults and removes file
        rst = exits.set_probe_targets([])
        self.assertFalse(rst["custom"])
        self.assertEqual(rst["targets"], list(exits.DEFAULT_PROBE_URLS))
        self.assertFalse(os.path.exists(exits.probe_targets_override_path()))

    def test_http_probe_automatic_non_doh_fallback(self):
        # Start a local ephemeral HTTP-204 server acting as non-DoH fallback endpoint
        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.bind(("127.0.0.1", 0))
        srv.listen(4)
        port = srv.getsockname()[1]

        def serve():
            try:
                conn, _ = srv.accept()
                with conn:
                    conn.recv(512)
                    conn.sendall(b"HTTP/1.1 204 No Content\r\nContent-Length: 0\r\n\r\n")
            except OSError:
                pass

        t = threading.Thread(target=serve, daemon=True)
        t.start()
        self.addCleanup(srv.close)

        orig_getaddrinfo = socket.getaddrinfo

        def fake_gai(host, p, *a, **kw):
            if host == "gstatic-fallback.example.test":
                return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", port))]
            if host == "blocked-primary.example.test":
                raise socket.gaierror("blocked")
            return orig_getaddrinfo(host, p, *a, **kw)

        leg_mark = exits.AWG_MARK_BASE + 1
        with mock.patch.object(exits, "_mark", lambda _s, _m: None), \
                mock.patch.object(exits.socket, "getaddrinfo", side_effect=fake_gai):
            # Primary DoH URL (https://1.1.1.1/dns-query) + failed host automatically fall back to non-DoH 204 endpoint!
            got = exits.http_probe(
                [leg_mark],
                url="https://1.1.1.1/dns-query",
                timeout=2.0,
                fallbacks=["http://blocked-primary.example.test/204", "http://gstatic-fallback.example.test/generate_204"],
            )
        self.assertIsNotNone(got[leg_mark])
        self.assertGreaterEqual(got[leg_mark], 1)

    def test_s7_https_http_probe_and_xray_observatory_primary_probe_url(self):
        exits.set_probe_targets(["https://www.gstatic.com/generate_204"])
        self.addCleanup(lambda: exits.set_probe_targets([]))
        self.assertEqual(exits.primary_probe_url(), "https://www.gstatic.com/generate_204")

        usable = [{
            "id": "e-1111111111", "kind": "xray", "role": "abroad", "tag": "gx-e-1111111111",
            "mark": 0x301, "outbound": {"protocol": "vless", "settings": {"vnext": [{"address": "vpn.example.org"}]}},
        }]
        self.assertIn("www.gstatic.com", xray.local_names(usable))
        self.assertNotIn("cp.cloudflare.com", xray.local_names(usable))

        from kaskad import state
        st = state.empty()
        dec = exits.decision(st, pool_exits=usable, alive={"e-1111111111"})
        cfg = xray.render(st, {}, usable, [], dec)
        self.assertEqual(cfg["observatory"]["probeURL"], "https://www.gstatic.com/generate_204")

        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.bind(("127.0.0.1", 0))
        srv.listen(4)
        local_port = srv.getsockname()[1]

        def serve():
            try:
                conn, _ = srv.accept()
                with conn:
                    conn.recv(512)
                    conn.sendall(b"HTTP/1.1 204 No Content\r\nContent-Length: 0\r\n\r\n")
            except OSError:
                pass

        th = threading.Thread(target=serve, daemon=True)
        th.start()
        self.addCleanup(srv.close)

        wrapped_hosts = []

        class _FakeSslCtx(object):
            @staticmethod
            def wrap_socket(sock, server_hostname=None):
                wrapped_hosts.append(server_hostname)
                return sock

        orig_gai = socket.getaddrinfo
        probed_ports = []

        def fake_gai(host, port, *a, **kw):
            if host == "https-probe.example.com":
                probed_ports.append(port)
                return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", local_port))]
            return orig_gai(host, port, *a, **kw)

        leg_mark = exits.AWG_MARK_BASE + 2
        with mock.patch.object(exits, "_mark", lambda _s, _m: None), \
                mock.patch.object(exits.socket, "getaddrinfo", side_effect=fake_gai), \
                mock.patch.object(exits.ssl, "create_default_context", return_value=_FakeSslCtx()):
            got = exits.http_probe([leg_mark], url="https://https-probe.example.com/generate_204", timeout=2.0)
        self.assertGreaterEqual(got[leg_mark], 1)
        self.assertEqual(probed_ports, [443])
        self.assertEqual(wrapped_hosts, ["https-probe.example.com"])


def _read_static(rel):
    with open(os.path.join(STATIC, rel), encoding="utf-8") as fh:
        return fh.read()


def _parse_i18n_dict(rel):
    text = _read_static(rel)
    return dict((k, json.loads('"%s"' % v))
                for k, v in re.findall(r'(?m)^\s*"([^"]+)":\s*"((?:[^"\\]|\\.)*)"', text))


def _strip_js_comments(src):
    return re.sub(r"//[^\n]*|/\*[\s\S]*?\*/", "", src)


class PanelJsUiAndStaticGatesTest(unittest.TestCase):
    """Static CSP / Cyrillic / RU-EN parity gates + Node behavioral tests for nodes.js and exits-groups.js."""

    EDITED_JS = (
        "pages/nodes.js",
        "pages/nodes-i18n-ru.js",
        "pages/nodes-i18n-en.js",
        "pages/exits-groups.js",
        "pages/exits-groups-i18n-ru.js",
        "pages/exits-groups-i18n-en.js",
    )

    def test_csp_cyrillic_and_i18n_placeholder_parity_gates(self):
        ph_re = re.compile(r"\{[a-zA-Z0-9_]+\}")
        for rel in self.EDITED_JS:
            src = _read_static(rel)
            self.assertNotIn("<style", src.lower(), rel)
            self.assertIsNone(re.search(r'\bstyle\s*=\s*["\']', src), rel)
            self.assertNotIn("innerHTML", src, rel)
            if rel.endswith("-en.js"):
                code_only = _strip_js_comments(src)
                self.assertIsNone(re.search(r"[А-Яа-яЁё]", code_only), "Cyrillic found in %s" % rel)
            elif not rel.endswith("-ru.js"):
                code_only = _strip_js_comments(src)
                self.assertIsNone(re.search(r"[А-Яа-яЁё]", code_only), "Raw Cyrillic in code of %s" % rel)

        for pair in (("pages/nodes-i18n-ru.js", "pages/nodes-i18n-en.js"),
                     ("pages/exits-groups-i18n-ru.js", "pages/exits-groups-i18n-en.js")):
            ru = _parse_i18n_dict(pair[0])
            en = _parse_i18n_dict(pair[1])
            self.assertEqual(set(ru.keys()), set(en.keys()), pair)
            for k in ru:
                self.assertEqual(set(ph_re.findall(ru[k])), set(ph_re.findall(en[k])), (pair[0], k))

    @unittest.skipUnless(HAS_NODE, "node not installed")
    def test_nodes_js_auto_compat_ufw_enable_and_kaskad_v6_default_v4(self):
        src = _read_static("pages/nodes.js")
        c = lambda n: jsparts.const(src, n)
        f = lambda n: jsparts.function(src, n)
        parts = "\n".join([
            c("FINAL"), c("JOKES"), c("TITLE"), c("CMD"), c("PICKS"), c("PICK_FIRST"),
            c("freePick"), c("freeProducts"), c("GA_MODE"), c("GV_MODE"), c("fresh"),
            c("lastLine"), c("codeOf"), c("refusal"), c("NODE_SETTLE_MS"), c("xState"),
            f("exitsOf"), c("settled"), c("stillChecking"), f("ringOf"), f("nExits"),
            c("v6Planned"), f("factsLine"), c("groupsOf"), c("famsOf"), f("summary"),
            c("pickName"), c("pickOf"), c("takingOf"), f("domainField"), f("tune"),
            f("step2"), f("whatValue"),
        ])
        script = """
const arr = (v) => (Array.isArray(v) ? v : []);
const isObj = (v) => v !== null && typeof v === "object" && !Array.isArray(v);
const t = (k, v) => k + (v ? JSON.stringify(v) : "");
const H = { tn: (k, n) => k + ":" + n, exits: () => [], fmtDur: (s) => s + "s", groups: () => [] };
const U = {
  chip: (text, tone) => ({ chip: text, tone }),
  list: (items) => ({ list: items }),
  p: (x) => ({ p: x }),
  al: (tone, a, b) => ({ al: [tone, a, b] }),
  btn: (l, kind, act) => ({ btn: l, act, setAttribute() {} }),
  radio: (items) => ({ radio: items }),
  check: (items) => ({ check: items }),
  kv: (x) => ({ kv: x }),
  field: (l, x) => ({ field: l, x }),
  input: () => ({ input: 1 }),
  select: () => ({ select: 1 }),
  seg: () => ({ seg: 1 }),
};
const el = (tag, a, ...kids) => ({ tag, a, kids });
const lab = (text) => ({ lab: text });
const draw = () => {};
const change = () => {}, again = () => {}, what = () => {}, cancel = () => {};
""" + parts + """
const W = fresh({ more: false, err: "", seq: 0 });
W.st = {
  step: "what", phase: "what",
  facts: {
    os: "Ubuntu 24.04", mem_mb: 2048,
    v4: ["192.0.2.40"], v6: ["2001:db8::40"],
    kaskad_v6: false,
    products: { goinstaller: null, goamnezia: null, govless: null },
    ufw: { active: false, limit22: false },
    conflicts: [{ code: "whitevpn_hostguard", text: "WhiteVPN + HostGuard" }, { code: "docker_user_drop", text: "DOCKER-USER" }],
  },
};
const body1 = [];
const foot1 = step2(W, body1);
const al1 = body1.find((x) => x && x.al);
const chk1 = body1.find((x) => x && x.check && x.check[0] && x.check[0].title === "nw.autoCompatCheck");
const famsDef = famsOf(W.choice, W.st.facts);
const goDef = foot1[1].btn;

// Toggle auto_compat off, enable ufw_enable in tune()
chk1.check[0].pick(false);
const tuneBody = [];
tune(W, tuneBody, W.st.facts, true, true, () => {}, false);
const shCheck = tuneBody.find((x) => x && x.check);
const ufwItem = shCheck.check.find((x) => x.title === "nw.ufwEnable");
ufwItem.pick(true);
const sumText = summary(W.choice, W.st.facts);
const payload = whatValue(W.choice);
console.log(JSON.stringify({ al1: al1.al, autoOnInit: chk1.check[0].on, famsDef, goDef, sumText, payload }));
"""
        res = subprocess.run(["node", "-"], input=script.encode("utf-8"), stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30)
        self.assertEqual(res.returncode, 0, res.stderr.decode("utf-8", "replace"))
        out = json.loads(res.stdout.decode("utf-8").strip().splitlines()[-1])
        self.assertEqual(out["al1"][0], "success")
        self.assertEqual(out["al1"][1], "nw.autoCompatTitle")
        self.assertTrue(out["autoOnInit"])
        self.assertEqual(out["famsDef"], [4, 6])
        self.assertEqual(out["goDef"], "nw.go:4")
        self.assertIn("nw.ufwSum", out["sumText"])
        self.assertTrue(out["payload"]["ufw_enable"])
        self.assertIs(out["payload"]["auto_compat"], False)

    @unittest.skipUnless(HAS_NODE, "node not installed")
    def test_exits_groups_probe_targets_dialog_get_save_and_reset(self):
        i18n_ru = _read_static("pages/exits-groups-i18n-ru.js")
        eg_js = _read_static("pages/exits-groups.js")
        script = """
globalThis.window = globalThis;
globalThis.CSS = { escape: (s) => String(s) };
window.addEventListener = () => {};
window.removeEventListener = () => {};
function mkEl(tag, attrs, ...kids) {
  const node = {
    tagName: String(tag).toUpperCase(),
    attributes: {},
    dataset: {},
    classList: { add() {}, remove() {}, toggle() {}, contains() { return false; } },
    children: [],
    childNodes: [],
    value: "",
    disabled: false,
    hidden: false,
    _listeners: {},
    setAttribute(k, v) { this.attributes[k] = String(v); },
    getAttribute(k) { return Object.prototype.hasOwnProperty.call(this.attributes, k) ? this.attributes[k] : null; },
    addEventListener(ev, fn) { (this._listeners[ev] = this._listeners[ev] || []).push(fn); },
    dispatch(ev) { (this._listeners[ev] || []).forEach((fn) => fn({ preventDefault() {}, stopPropagation() {} })); },
    click() { if (!this.disabled) this.dispatch("click"); },
    append(...items) {
      items.flat().filter((x) => x !== null && x !== undefined && x !== false).forEach((x) => {
        const c = typeof x === "string" ? { tagName: "#TEXT", text: x, children: [], childNodes: [], attributes: {} } : x;
        this.children.push(c);
        this.childNodes.push(c);
      });
    },
    replaceChildren(...items) { this.children = []; this.childNodes = []; this.append(...items); },
    querySelector(sel) {
      const m = /^\\[([a-z0-9_-]+)(?:="([^"]*)")?\\]$/i.exec(sel);
      const match = (n) => {
        if (!n || !n.attributes) return false;
        if (m) return m[2] === undefined ? n.getAttribute(m[1]) !== null : n.getAttribute(m[1]) === m[2];
        return false;
      };
      const walk = (n) => {
        if (match(n)) return n;
        for (const c of (n.children || [])) { const got = walk(c); if (got) return got; }
        return null;
      };
      return walk(this);
    },
    get textContent() {
      const parts = [];
      if (this.text) parts.push(String(this.text));
      (this.children || []).forEach((c) => { const t = c.textContent; if (t) parts.push(t); });
      return parts.join(" ");
    },
  };
  if (attrs && typeof attrs === "object") {
    Object.keys(attrs).forEach((k) => {
      if (attrs[k] === null || attrs[k] === undefined) return;
      if (k === "text") node.text = String(attrs[k]);
      else node.setAttribute(k, attrs[k]);
    });
  }
  node.append(...kids);
  return node;
}
globalThis.document = {
  createElementNS: (_ns, tag) => mkEl(tag, {}),
  createTextNode: (s) => ({ tagName: "#TEXT", text: String(s), children: [], childNodes: [], attributes: {}, textContent: String(s) }),
};
const PARTS = {};
const DLG = [];
const CALLS = [];
let stored = ["http://cp.cloudflare.com/generate_204", "http://connectivitycheck.gstatic.com/generate_204"];
""" + i18n_ru + """
const DICT = (window.KASKAD_I18N_ADD && window.KASKAD_I18N_ADD["exits-groups"]) || window.KASKAD_I18N_EXITS_GROUPS_RU || {};
const tFn = (k) => DICT[k] || k;
window.KaskadPanel = {
  el: mkEl,
  t: tFn,
  lang: "ru",
  R: { policy: { loaded: true, data: { rev: "r1", policy: { groups: [] } } }, exits: { loaded: true, data: { rows: [] } } },
  Kit: { dirtyKeys: () => [], rebaseModel: () => ({ mode: "clean", draft: {} }), impactLines: () => [] },
  Tpl: { head: (o) => mkEl("div", { text: o.title }), state: () => mkEl("div", {}) },
  icon: (name) => mkEl("span", { "data-icon": name }),
  toast: () => {},
  part: (id, obj) => { PARTS[id] = obj; },
  api: async (method, path, body) => {
    CALLS.push({ method, path, body: body || null });
    if (method === "GET" && path === "/api/gw/exits/probe-targets") {
      return { ok: true, custom: true, targets: stored.slice(), defaults: stored.slice(), path: "/etc/kaskad/probe_targets.json" };
    }
    if (method === "POST" && path === "/api/gw/exits/probe-targets") {
      if (body && body.reset) {
        stored = ["http://cp.cloudflare.com/generate_204"];
        return { ok: true, custom: false, targets: stored.slice(), defaults: stored.slice(), path: "/etc/kaskad/probe_targets.json" };
      }
      stored = (body && body.targets) || [];
      return { ok: true, custom: true, targets: stored.slice(), defaults: stored.slice(), path: "/etc/kaskad/probe_targets.json" };
    }
    return {};
  },
  openDialog: (o) => {
    const body = mkEl("div", { class: "dlg-body" }, ...(o.blocks || []));
    const foot = mkEl("div", { class: "dlg-foot" });
    const dlg = { body, foot, closed: false, close() { this.closed = true; }, setFoot(btns) { foot.replaceChildren(...btns); } };
    DLG.push(dlg);
    return dlg;
  },
  U: {
    skel: () => mkEl("div", { text: "loading" }),
    p: (txt) => mkEl("p", { text: txt }),
    chip: (txt, tone) => mkEl("span", { "data-tone": tone || "", text: txt }),
    al: (tone, title, txt) => mkEl("div", { "data-al": tone, text: [title, txt].filter(Boolean).join(" ") }),
    field: (label, inp, o) => mkEl("label", {}, mkEl("span", { text: label }), inp, o && o.hint ? mkEl("span", { text: o.hint }) : null),
    input: (o) => { const n = mkEl(o.tag || "input", {}); n.value = o.value || ""; n.disabled = !!o.dis; return n; },
    btn: (label, kind, onClick) => { const b = mkEl("button", { text: label }); if (onClick) b.addEventListener("click", onClick); return b; },
  },
};
""" + eg_js + """
const settle = () => new Promise((r) => setTimeout(r, 20));
(async () => {
  const part = PARTS["exits-groups"];
  part.openProbeTargets();
  await settle();
  const dlg = DLG[DLG.length - 1];
  const ta1 = dlg.body.querySelector("[data-probe-input]");
  const initVal = ta1.value;

  ta1.value = ["http://a1.test/204","http://a2.test/204","http://a3.test/204","http://a4.test/204",
    "http://a5.test/204","http://a6.test/204","http://a7.test/204","http://a8.test/204","http://a9.test/204"].join("\\n");
  ta1.dispatch("input");
  dlg.foot.querySelector("[data-probe-save]").click();
  await settle();
  const maxErr = dlg.body.textContent;

  const ta2 = dlg.body.querySelector("[data-probe-input]");
  ta2.value = "https://www.gstatic.com/generate_204\\nhttp://connectivitycheck.gstatic.com/generate_204";
  ta2.dispatch("input");
  dlg.foot.querySelector("[data-probe-save]").click();
  await settle();

  part.openProbeTargets();
  await settle();
  const dlg2 = DLG[DLG.length - 1];
  dlg2.foot.querySelector("[data-probe-reset]").click();
  await settle();
  console.log(JSON.stringify({ initVal, maxErr, calls: CALLS }));
})();
"""
        res = subprocess.run(["node", "-"], input=script.encode("utf-8"), stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30)
        self.assertEqual(res.returncode, 0, res.stderr.decode("utf-8", "replace"))
        out = json.loads(res.stdout.decode("utf-8").strip().splitlines()[-1])
        self.assertIn("http://connectivitycheck.gstatic.com/generate_204", out["initVal"])
        self.assertIn("8", out["maxErr"])
        methods_paths = [(c["method"], c["path"]) for c in out["calls"]]
        self.assertEqual(methods_paths, [
            ("GET", "/api/gw/exits/probe-targets"),
            ("POST", "/api/gw/exits/probe-targets"),
            ("GET", "/api/gw/exits/probe-targets"),
            ("POST", "/api/gw/exits/probe-targets"),
        ])
        self.assertEqual(out["calls"][1]["body"]["targets"], [
            "https://www.gstatic.com/generate_204",
            "http://connectivitycheck.gstatic.com/generate_204",
        ])
        self.assertIs(out["calls"][3]["body"]["reset"], True)


class ReviewerFindingsClosureTest(GwCase):
    """Regression coverage for single-pass reviewer findings B-1, B-2, S-2.3, S-2.5, S-4, S-5, S-6, S-7."""

    def _build_domestic_and_foreign_state(self, ru_fail="block", ru_alive=True):
        from kaskad import state
        from kaskad.gw import model
        st = state.empty()
        e_ab = "e-1111111111"
        e_ru = "e-2222222222"
        st["gateway"]["exit_policy"] = {
            "groups": [
                {
                    "id": "main",
                    "name": "Main",
                    "role": "abroad",
                    "fail": "block",
                    "tiers": [{"id": "t-main", "exits": [e_ab], "method": "best_rtt"}],
                },
                {
                    "id": "g-dom",
                    "name": "Дом РФ",
                    "role": "ru",
                    "fail": ru_fail,
                    "tiers": [{"id": "t-ru", "exits": [e_ru], "method": "best_rtt"}],
                },
            ]
        }
        u = model.add_user(st, "Alice", route={"via": model.ALL_RU_GROUP, "fail": "block"})
        dev = {
            "id": "d-11223344",
            "user": u["id"],
            "name": "Phone",
            "kind": "phone",
            "platform": "ios",
            "route": None,
            "enabled": True,
            "added": "2026-10-01T10:00:00Z",
            "login": "alice-phone",
            "ips": {"awg2": "10.66.0.2"},
            "access": ["awg2", "vless"],
        }
        st["gateway"]["devices"].append(dev)
        dec = {
            "version": 1,
            "policy": st["gateway"]["exit_policy"],
            "groups": {"main": {}, "g-dom": {}},
            "states": {e_ab: "ok", e_ru: ("ok" if ru_alive else "dead")},
            "rows": {
                e_ab: {"id": e_ab, "kind": "xray", "role": "abroad", "mark": 0x301, "tag": "gx-" + e_ab},
                e_ru: {"id": e_ru, "kind": "xray", "role": "ru", "mark": 0x3c9, "tag": "gr-" + e_ru},
            },
        }
        return st, dev, dec, e_ab, e_ru

    def test_b1_all_ru_group_routes_via_domestic_group_and_never_foreign_main(self):
        from kaskad import state
        from kaskad.gw import model
        from kaskad.rules import custom, priority

        st, dev, dec, e_ab, e_ru = self._build_domestic_and_foreign_state(ru_fail="block", ru_alive=True)

        # 1. exits.target / now_of / fail_of / route_view resolve to domestic g-dom & gr-* (never foreign main / gx-*)
        t_live = exits.target(st, dev, dec)
        self.assertEqual(t_live["group"], "g-dom")
        self.assertEqual(t_live["exit"], e_ru)
        self.assertEqual(t_live["step"], "exit")
        self.assertEqual(t_live["mark"], 0x3c9)
        self.assertEqual(t_live["xray"], {"outboundTag": "gr-" + e_ru})

        now_live = exits.now_of(st, dev, None, decision=dec)
        self.assertEqual(now_live["group"], "g-dom")
        self.assertEqual(now_live["exit"], e_ru)
        self.assertEqual(now_live["target"], "exit:" + e_ru)
        self.assertEqual(exits.fail_of(st, {"via": "all_ru_group", "fail": "block"}, dec), "block")
        rv = exits.route_view(st, {"via": "all_ru_group", "fail": "block"}, st["gateway"]["exit_policy"])
        self.assertEqual(rv["fail_eff"], "block")
        self.assertEqual(rv["group_name"], "Дом РФ")

        # 2. Failover when domestic exit is dead obeys domestic group fail ("block" vs "direct"), never foreign main!
        st_dead_blk, dev_blk, dec_dead_blk, _, _ = self._build_domestic_and_foreign_state(
            ru_fail="block", ru_alive=False)
        t_dead_blk = exits.target(st_dead_blk, dev_blk, dec_dead_blk)
        self.assertEqual(t_dead_blk["group"], "g-dom")
        self.assertEqual(t_dead_blk["step"], "last_block")
        self.assertEqual(t_dead_blk["mark"], exits.MARK_BLOCK)
        self.assertEqual(t_dead_blk["xray"], {"outboundTag": exits.FAIL_BLOCK})
        self.assertNotEqual(t_dead_blk["exit"], e_ab)

        st_dead_dir, dev_dir, dec_dead_dir, _, _ = self._build_domestic_and_foreign_state(
            ru_fail="direct", ru_alive=False)
        t_dead_dir = exits.target(st_dead_dir, dev_dir, dec_dead_dir)
        self.assertEqual(t_dead_dir["step"], "last_direct")
        self.assertEqual(t_dead_dir["mark"], exits.MARK_DIRECT)
        self.assertEqual(t_dead_dir["xray"], {"outboundTag": "direct"})

        # 3. resolve_kernel_action_target & compile_xray_priority_rules for action == "all_ru_group"
        kt_live = priority.resolve_kernel_action_target(st, "all_ru_group", decision=dec)
        self.assertEqual(kt_live["mark"], 0x3c9)
        self.assertEqual(kt_live["verdict"], "meta mark set 0x3c9 return")
        self.assertEqual(kt_live["effective_action"], "all_ru_group")

        # Without a domestic group, priority rule action "all_ru_group" fails closed to block (never foreign main)
        st_no_ru = state.empty()
        kt_no_ru = priority.resolve_kernel_action_target(st_no_ru, "all_ru_group", decision=dec)
        self.assertEqual(kt_no_ru["effective_action"], "block")
        self.assertEqual(kt_no_ru["mark"], exits.MARK_BLOCK)
        self.assertEqual(kt_no_ru["verdict"], "drop")

        # Custom list + priority rule compiled for Xray -> outboundTag == "gr-<eid>" when alive, "block" when dead
        lid = "cl-12345678"
        prep = custom.prepare_payload("manual", entries=["sberbank.ru"])
        custom.commit_list_version(lid, prep["parsed"])
        cl = custom.build_record(lid, "Home Bank", prep)
        st["gateway"][custom.STATE_KEY] = [cl]
        st["gateway"][priority.PRIORITY_KEY] = {
            "items": [{
                "id": "pr-aabbccdd",
                "builtin": False,
                "name": "Banks via Home",
                "enabled": True,
                "source": "custom:" + cl["id"],
                "action": "all_ru_group",
                "who": "all",
                "schedule": None,
            }]
        }

        def fake_target(route, _dev=None):
            return {"outboundTag": "gx-" + e_ab}

        fake_target.decision = dec
        fake_target.known = {"gx-" + e_ab, "gr-" + e_ru}
        xrules = priority.compile_xray_priority_rules(
            st, fake_target, ["gw-vless"], [("alice-phone", dev)], ok=False, man={}
        )
        bank_rules = [r for r in xrules if r.get("domain") == ["domain:sberbank.ru"]]
        self.assertEqual(len(bank_rules), 1)
        self.assertEqual(bank_rules[0]["outboundTag"], "gr-" + e_ru)

        # Dead domestic exit -> priority rule Xray outboundTag falls back to "block" (never foreign gx-*)
        fake_target.decision = dec_dead_blk
        xrules_dead = priority.compile_xray_priority_rules(
            st, fake_target, ["gw-vless"], [("alice-phone", dev)], ok=False, man={}
        )
        bank_dead = [r for r in xrules_dead if r.get("domain") == ["domain:sberbank.ru"]]
        self.assertEqual(bank_dead[0]["outboundTag"], "block")

        # S-2.3 & S-2.5: i18n catalog label for all_ru_group + NOTIFY_PUSH switches & hold_delay_min
        with use_lang("ru"):
            self.assertEqual(priority.action_label(st, "all_ru_group"), "Всё через внутреннюю группу («Дом РФ»)")
        with use_lang("en"):
            self.assertEqual(priority.action_label(st, "all_ru_group"), "Through domestic group («Дом РФ»)")
        for sw in ("rules_list_fail", "rules_rf", "user_quota", "user_expire"):
            self.assertIs(model.NOTIFY_PUSH.get(sw), True, sw)
        st["gateway"]["notify"] = {"hold_delay_min": 45}
        self.assertEqual(model.notify(st)["hold_delay_min"], 45)

    def test_b2_schedule_friday_overnight_atomic_out_of_window_add_and_collect_transition(self):
        from kaskad import state, tz
        from kaskad.gw import collect, model
        from kaskad.rules import custom, ops as rules_ops, priority

        z = tz.zone()
        # 1. Overnight weekday check: Friday (days=[5]), 23:00-07:00
        # 2026-12-11 is Friday (isoweekday=5), 2026-12-12 is Saturday (6), 2026-12-14 is Monday (1)
        fri_sched = {"days": [5], "start": "23:00", "end": "07:00"}
        fri_0130 = tz.to_utc(2026, 12, 11, 1, 30, z)
        fri_2330 = tz.to_utc(2026, 12, 11, 23, 30, z)
        sat_0130 = tz.to_utc(2026, 12, 12, 1, 30, z)
        mon_0130 = tz.to_utc(2026, 12, 14, 1, 30, z)

        self.assertFalse(priority.is_schedule_active(fri_sched, now_dt=fri_0130))
        self.assertTrue(priority.is_schedule_active(fri_sched, now_dt=fri_2330))
        self.assertTrue(priority.is_schedule_active(fri_sched, now_dt=sat_0130))
        self.assertFalse(priority.is_schedule_active(fri_sched, now_dt=mon_0130))

        # Sunday (days=[7]) 23:00-07:00 wraparound into Monday 01:30
        sun_sched = {"days": [7], "start": "23:00", "end": "07:00"}
        sun_0130 = tz.to_utc(2026, 12, 13, 1, 30, z)
        self.assertFalse(priority.is_schedule_active(sun_sched, now_dt=sun_0130))
        self.assertTrue(priority.is_schedule_active(sun_sched, now_dt=mon_0130))

        # 2. Out-of-window add_priority_item inside single _change transaction NEVER compiles into active dataplane
        lid = "cl-87654321"
        prep = custom.prepare_payload("manual", entries=["work-only.example.com"])
        custom.commit_list_version(lid, prep["parsed"])
        cl = custom.build_record(lid, "Work Block", prep)
        with state.transaction() as st_init:
            st_init["engine"] = "nft"
            model.gw(st_init)["enabled"] = True
            st_init["gateway"][custom.STATE_KEY] = [cl]

        work_sched = {"days": [1, 2, 3, 4, 5], "start": "09:00", "end": "18:00"}
        out_of_win_ts = tz.to_utc(2026, 12, 11, 21, 30, z)   # Friday 21:30 (outside 09:00-18:00)
        in_win_ts = tz.to_utc(2026, 12, 11, 10, 15, z)       # Friday 10:15 (inside 09:00-18:00)
        after_win_ts = tz.to_utc(2026, 12, 11, 18, 5, z)     # Friday 18:05 (after 18:00 end)

        compiled_snapshots = []

        def spy_change(runner, mutate, rf=None):
            with state.transaction() as st_tx:
                ret = mutate(st_tx, {})
                kp = priority.compile_kernel_priority(st_tx)
                compiled_snapshots.append(kp)
            return ret, {"applied": True}

        with mock.patch("time.time", return_value=out_of_win_ts), \
                mock.patch.object(rules_ops, "_change", side_effect=spy_change):
            added = rules_ops.add_priority_item(
                self.w.runner,
                name="Daytime Block",
                source_val="custom:" + cl["id"],
                action="block",
                schedule=work_sched,
            )
        rid = added["item"]["id"]
        self.assertEqual(added["item"]["schedule"], work_sched)
        self.assertFalse(added["item"]["schedule_active"])
        # At the exact moment _change committed/applied, the out-of-window rule was NOT compiled into kernel sets/dnsmasq
        self.assertEqual(len(compiled_snapshots), 1)
        self.assertEqual(compiled_snapshots[0]["dnsmasq_nftsets"], [])

        # Schedule-only update via update_priority_item works without clobbering other fields
        new_sched = {"days": [1, 2, 3, 4, 5], "start": "09:30", "end": "17:30"}
        with mock.patch("time.time", return_value=out_of_win_ts), \
                mock.patch.object(rules_ops, "_change", side_effect=spy_change):
            upd_res = rules_ops.update_priority_item(self.w.runner, rid, schedule=new_sched)
        self.assertEqual(upd_res["item"]["schedule"], new_sched)
        self.assertEqual(upd_res["item"]["raw_name"], "Daytime Block")

        # 3. Periodic collector schedule transition triggers rules.ops.apply(runner, probe=False) across start and end
        collect.MEM.reset()
        st_cur = state.load()
        apply_calls = []

        def fake_rules_apply(runner=None, probe=False, **kw):
            apply_calls.append((runner, probe))
            return {"applied": True, "warnings": []}

        with mock.patch.object(rules_ops, "apply", side_effect=fake_rules_apply):
            # Still out of window (21:30): signature matches -> no apply
            with mock.patch.object(collect, "_now", return_value=out_of_win_ts):
                self.assertFalse(collect._priority_schedule_round(st_cur, self.w.runner))
            self.assertEqual(len(apply_calls), 0)

            # Transition across start (10:15): False -> True triggers rules.ops.apply(runner, probe=False)
            with mock.patch.object(collect, "_now", return_value=in_win_ts):
                self.assertTrue(collect._priority_schedule_round(st_cur, self.w.runner))
            self.assertEqual(apply_calls, [(self.w.runner, False)])

            # Steady inside window (10:15): no redundant apply
            with mock.patch.object(collect, "_now", return_value=in_win_ts):
                self.assertFalse(collect._priority_schedule_round(st_cur, self.w.runner))
            self.assertEqual(len(apply_calls), 1)

            # Transition across end (18:05): True -> False triggers rules.ops.apply(runner, probe=False)
            with mock.patch.object(collect, "_now", return_value=after_win_ts):
                self.assertTrue(collect._priority_schedule_round(st_cur, self.w.runner))
            self.assertEqual(len(apply_calls), 2)

    def test_s4_multistep_xray_rollback_preserves_custom_pin_and_mtime(self):
        cur_arch = xray.arch()
        asset = xray.XRAY_RELEASE_ASSETS[cur_arch]
        v1_bin = b"#!/bin/sh\n# Xray 26.9.1 fake binary\n"
        v1_sha = hashlib.sha256(v1_bin).hexdigest()
        v1_zip, v1_zsha = _build_xray_zip(v1_bin)
        v1_dgst = ("SHA2-256= %s\n" % v1_zsha).encode("ascii")

        v2_bin = b"#!/bin/sh\n# Xray 26.11.9 fake binary v2\n"
        v2_sha = hashlib.sha256(v2_bin).hexdigest()
        v2_zip, v2_zsha = _build_xray_zip(v2_bin)
        v2_dgst = ("SHA2-256= %s\n" % v2_zsha).encode("ascii")

        def fake_urlopen(req, timeout=10.0):
            u = req.full_url if hasattr(req, "full_url") else str(req)
            if "/v26.9.1/" in u:
                return _FakeResp(v1_dgst if u.endswith(".dgst") else v1_zip)
            if "/v26.11.9/" in u:
                return _FakeResp(v2_dgst if u.endswith(".dgst") else v2_zip)
            raise AssertionError("unexpected URL: %s" % u)

        active_ver = ["26.9.1"]
        orig_run = self.w.runner.run

        def intercept_run(argv, *a, **kw):
            if argv and "/.xray-upd-" in str(argv[0]):
                if len(argv) >= 2 and argv[1] == "version":
                    return sysrun.Result(argv, 0, "Xray %s\n" % active_ver[0], "")
                if len(argv) >= 4 and argv[1:3] == ["run", "-test"]:
                    return sysrun.Result(argv, 0, "Configuration OK.\n", "")
            return orig_run(argv, *a, **kw)

        xray.install_binary(self.w.runner)
        with mock.patch.object(self.w.runner, "run", side_effect=intercept_run):
            active_ver[0] = "26.9.1"
            u1 = xray.update_core(runner=self.w.runner, target_version="26.9.1", urlopen=fake_urlopen)
            self.assertEqual(u1["current_version"], "26.9.1")
            # _sync_run_binary_from synced mtime -> _install_binary reports copied == False
            self.assertEqual(xray._install_binary(self.w.runner), (xray.run_binary(), False))

            active_ver[0] = "26.11.9"
            u2 = xray.update_core(runner=self.w.runner, target_version="26.11.9", urlopen=fake_urlopen)
            self.assertEqual(u2["current_version"], "26.11.9")
            self.assertEqual(u2["previous_version"], "26.9.1")
            self.assertEqual(u2["sha256"], v2_sha)

        # Rollback v2 -> v1 must keep xray-pin.json (0o600) pinned to v1!
        rb = xray.rollback_core(runner=self.w.runner)
        self.assertTrue(rb["ok"])
        self.assertEqual(rb["current_version"], "26.9.1")
        self.assertTrue(rb["custom_active"])
        self.assertFalse(rb["can_rollback"])
        self.assertTrue(os.path.isfile(xray.custom_pin_path()))
        self.assertEqual(stat.S_IMODE(os.stat(xray.custom_pin_path()).st_mode), 0o600)
        cp = xray.load_custom_pin(cur_arch)
        self.assertIsNotNone(cp)
        self.assertEqual(cp["version"], "26.9.1")
        self.assertEqual(cp["sha256"], v1_sha)
        self.assertEqual(cp["prev_version"], "")
        self.assertEqual(cp["prev_sha256"], "")
        self.assertTrue(xray.is_pinned(paths.egress_xray()))
        self.assertEqual(xray._install_binary(self.w.runner), (xray.run_binary(), False))

    def test_s5_passwordless_kbk_export_verify_unseal_import_and_notify_ext(self):
        from kaskad import backup

        util.ensure_dir(paths.panel_dir(), 0o700)
        ne_doc = {"hold_delay_min": 15, "push": {"user_quota": False}, "quiet_hours": {"enabled": True}}
        util.atomic_write(backup.notify_ext_path(), json.dumps(ne_doc, sort_keys=True) + "\n", 0o600)

        exp = backup.export(self.w.runner, "")
        self.assertTrue(exp["ok"])
        hdr, _hline, _body, _sig = backup.header_of(exp["text"])
        self.assertEqual(hdr["cipher"], "none")
        self.assertEqual(hdr["kdf"], "none")
        self.assertRegex(hdr["sha256"], r"^[0-9a-f]{64}$")

        vm = backup.verify_mac(exp["text"])
        self.assertTrue(vm["ok"])
        self.assertEqual(vm["cipher"], "none")

        # Tampered body is rejected by verify_mac and unseal
        lines = exp["text"].splitlines()
        lines[2] = ("A" if lines[2][0] != "A" else "B") + lines[2][1:]
        tampered = "\n".join(lines) + "\n"
        with self.assertRaises(KaskadError):
            backup.verify_mac(tampered)
        with self.assertRaises(KaskadError):
            backup.unseal(self.w.runner, tampered)

        unsealed = backup.unseal(self.w.runner, exp["text"])
        self.assertIn(backup.F_NOTIFY_EXT, unsealed["files"])
        pv = backup.preview(self.w.runner, exp["text"])
        self.assertTrue(pv["ok"])

        os.unlink(backup.notify_ext_path())
        self.assertFalse(os.path.exists(backup.notify_ext_path()))
        imp = backup.import_backup(self.w.runner, exp["text"])
        self.assertTrue(imp["ok"])
        self.assertTrue(os.path.isfile(backup.notify_ext_path()))
        self.assertEqual(json.loads(util.read_text(backup.notify_ext_path())), ne_doc)

    def test_s6_ghkey_status_without_pat_includes_ssh_and_remember_preserves_ssh(self):
        from kaskad import ghkey

        util.ensure_dir(paths.panel_dir(), 0o700)
        pem = "-----BEGIN OPENSSH PRIVATE KEY-----\nb3BlbnNzaC1rZXktdjEAAAAABG5vbmU=\n-----END OPENSSH PRIVATE KEY-----\n"
        deploy_p = os.path.join(paths.panel_dir(), "github_deploy_key")
        util.atomic_write(deploy_p, pem, 0o600)
        ssh_meta = {"tier": "gokaskad", "ok": True, "at": "2026-12-10T10:00:00Z"}
        util.atomic_write(ghkey.status_path(), json.dumps({"schema": 1, "ssh": ssh_meta}) + "\n", 0o600)

        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("GH_TOKEN", None)
            os.environ.pop("GITHUB_TOKEN", None)
            st_no_pat = ghkey.status()
            self.assertFalse(st_no_pat["set"])
            self.assertIn("ssh", st_no_pat)
            self.assertEqual(st_no_pat["ssh"]["preferred_tier"], "gokaskad")
            self.assertEqual(st_no_pat["ssh"]["active_tier"], "gokaskad")

            # remember() preserves prev["ssh"] inside github.json
            fake_pat = "ghp_" + ("A1b2C3d4" * 5)
            ghkey.remember(fake_pat, {"ok": True})
            saved = json.loads(util.read_text(ghkey.status_path()))
            self.assertEqual(saved.get("ssh"), ssh_meta)


class EmptyDockerUserWithLockAndCalmStringsTest(AgentCase):
    """[S-8]: heal_compat clamps insertion position on empty ip6tables DOCKER-USER when docker_lock_on is True."""

    def test_s8_heal_compat_with_docker_lock_on_empty_ip6tables_docker_user_and_i18n(self):
        from kaskad.i18n import tr

        os.makedirs(self.R + os.path.dirname(agent.DOCKER_LOCK_CONF), exist_ok=True)
        with open(self.R + agent.DOCKER_LOCK_CONF, "w", encoding="utf-8") as fh:
            fh.write('{"enabled": true}\n')
        os.makedirs(self.R + "/proc/sys/net/ipv6/conf/all", exist_ok=True)
        with open(self.R + "/proc/sys/net/ipv6/conf/all/forwarding", "w", encoding="utf-8") as fh:
            fh.write("1\n")

        env = _StatefulNodeEnv(self.R, fallback_run=agent.run)
        # IPv4 DOCKER-USER has KASKAD-Q41 jump at pos 1, while IPv6 DOCKER-USER is completely empty!
        env.tables["iptables"]["DOCKER-USER"] = ["-N DOCKER-USER", "-A DOCKER-USER -j KASKAD-Q41"]
        env.tables["ip6tables"]["DOCKER-USER"] = ["-N DOCKER-USER"]

        req = {
            "contract": 1,
            "ru_v4": ["203.0.113.10"],
            "ru_v6": ["2001:db8:10::1"],
            "udp_ports": [443],
            "tcp_ports": [443],
            "need_v6": True,
        }
        with mock.patch.dict(os.environ, dict(os.environ), clear=True), \
                mock.patch.object(agent, "run", side_effect=env.run):
            doc = self.call("heal-compat", json.dumps(req).encode("ascii"))

        self.assertTrue(doc["ok"], doc)
        self.assertTrue(doc["all_healed"], doc)
        self.assertIn("docker_user", doc["fixed"])
        # IPv4 DOCKER-USER keeps KASKAD-Q41 at pos 1 and inserts compat rules at pos 2
        self.assertEqual(env.tables["iptables"]["DOCKER-USER"][1], "-A DOCKER-USER -j KASKAD-Q41")
        # Empty IPv6 DOCKER-USER clamped pos=2 -> pos=1 without "Index of insertion too big"
        self.assertGreater(len(env.tables["ip6tables"]["DOCKER-USER"]), 1)
        self.assertIn("kaskad-compat", env.tables["ip6tables"]["DOCKER-USER"][1])

        ru_wv = tr("gw_nodes.ui.conflict_whitevpn", "ru")
        en_wv = tr("gw_nodes.ui.conflict_whitevpn", "en")
        self.assertIn("автоматически", ru_wv)
        self.assertNotIn("удалите WhiteVPN", ru_wv)
        self.assertIn("automatically", en_wv)
        self.assertNotIn("remove WhiteVPN", en_wv)


if __name__ == "__main__":
    unittest.main()
