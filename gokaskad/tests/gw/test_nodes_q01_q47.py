"""[q01] 1800 MiB RAM threshold + exit-node name in E_MEM_LOW, and [q47] WhiteVPN / HostGuard conflict detector."""

import io
import json
import os
import stat
import unittest
from unittest import mock

from kaskad.gw.nodes import agent, flow, manage, store
from kaskad.i18n import use_lang
from tests import nodes_world as nw
from tests.test_nodes_u import UCase


def _make_info(mem_mb=2000, conflicts=None):
    doc = {
        "time": 1000,
        "node": {"os": "ubuntu-24.04", "arch": "amd64", "mem_mb": mem_mb, "disk_free_mb": 20000},
        "addrs": [{"if": "eth0", "family": 4, "addr": nw.HOST}],
        "listen": [],
        "reserved": [],
        "products": {"goinstaller": None, "goamnezia": None, "govless": None},
        "ufw": {"active": False, "limit22": False},
    }
    if conflicts is not None:
        doc["conflicts"] = conflicts
    return doc


class MemThresholdTest(unittest.TestCase):
    """[q01]: MEM_MIN == 1800 MiB and E_MEM_LOW identifies the exit node in RU/EN."""

    def test_mem_min_matches_goinstaller_memtotal(self):
        self.assertEqual(flow.MEM_MIN, 1800)
        for mb in (1800, 1801, 1968):
            flow.check_facts(_make_info(mem_mb=mb), 1000, host="198.51.100.42")
        # 1 GB VPS (~950 MiB) and anything below 1800 MiB must fail with host in detail
        for mb in (950, 1024, 1699, 1700, 1721, 1799):
            with self.assertRaises(flow.NodeError) as cm:
                flow.check_facts(_make_info(mem_mb=mb), 1000, host="198.51.100.42")
            err = cm.exception
            self.assertEqual(err.ncode, "E_MEM_LOW")
            self.assertEqual(err.detail["mem_mb"], mb)
            self.assertEqual(err.detail["min_mb"], 1800)
            self.assertEqual(err.detail["host"], "198.51.100.42")

    def test_mem_low_text_names_exit_node_in_ru_and_en_and_cleans_foreign_input(self):
        for lang, need_exit, need_2gb in (("ru", "ноде выхода", "2 ГБ"), ("en", "Exit node", "2 GB")):
            with use_lang(lang):
                named = flow.text("E_MEM_LOW", {"mem_mb": 950, "min_mb": 1800, "host": "198.51.100.42"})
                self.assertIn("198.51.100.42", named)
                self.assertIn(need_exit.lower(), named.lower())
                self.assertIn(need_2gb, named)
                self.assertIn("950", named)
                self.assertIn("1800", named)
                # Label name takes priority over host when present
                labeled = flow.text("E_MEM_LOW", {"mem_mb": 950, "min_mb": 1800, "host": "198.51.100.42", "name": "FI-1"})
                self.assertIn("FI-1", labeled)
                # Fallback without host/name still names the exit node (not generic server)
                unnamed = flow.text("E_MEM_LOW", {"mem_mb": 950, "min_mb": 1800})
                self.assertIn(need_exit.lower(), unnamed.lower())
                self.assertIn(need_2gb, unnamed)
        # Foreign input sanitized
        with use_lang("en"):
            dirty = flow.text("E_MEM_LOW", {"host": "<b>bad</b>\x1b[31m\u202ehost"})
            self.assertNotIn("<b>", dirty)
            self.assertNotIn("\x1b", dirty)
            self.assertNotIn("\u202e", dirty)
        # state_text injects node host/name even for records without host in detail
        with use_lang("ru"):
            n = {"id": "n-11223344", "host": "198.51.100.99", "name": "DE-exit", "state": "refused",
                 "code": "E_MEM_LOW", "detail": {"mem_mb": 950, "min_mb": 1800}}
            self.assertIn("DE-exit", flow.state_text(n))


class ConflictValidatorTest(unittest.TestCase):
    """[q47]: Strict schema validation on untrusted node conflict probes + RU/EN warnings."""

    def test_parse_conflicts_backward_compat_and_hostile_input(self):
        # Older kaskad-node omits conflicts -> None, 0 warnings
        self.assertIsNone(flow.parse_conflicts(None))
        self.assertEqual(flow.conflict_warnings(None, has_v6=True), [])
        # Non-dict / hostile shapes rejected cleanly
        for bad in ("whitevpn", ["whitevpn"], 123, True):
            self.assertIsNone(flow.parse_conflicts(bad))
        # Hostile dict: non-bool truthy values, injection strings, unknown keys ignored
        hostile = {
            "whitevpn": "yes<script>alert(1)</script>",
            "hostguard": 1,
            "docker_user_drop": ["DROP"],
            "ipv6_forwarding": 0,
            "extra": "evil" * 1000,
        }
        parsed = flow.parse_conflicts(hostile)
        self.assertEqual(parsed, {
            "whitevpn": False,
            "hostguard": False,
            "docker_user_drop": False,
            "ipv6_forwarding": None,
        })
        self.assertEqual(flow.conflict_warnings(parsed, has_v6=True), [])

    def test_conflict_warnings_combinations_and_ru_en_texts(self):
        # IPv4-only node does not warn on ipv6_forwarding=False
        c_v6off = {"whitevpn": False, "hostguard": False, "docker_user_drop": False, "ipv6_forwarding": False}
        self.assertEqual(flow.conflict_warnings(c_v6off, has_v6=False), [])
        self.assertEqual(flow.conflict_warnings(c_v6off, has_v6=True), ["ipv6_forwarding"])

        c_both = {"whitevpn": True, "hostguard": True, "docker_user_drop": True, "ipv6_forwarding": False}
        warns = flow.conflict_warnings(c_both, has_v6=True)
        self.assertEqual(warns, ["whitevpn_hostguard", "docker_user_drop", "ipv6_forwarding"])

        for lang in ("ru", "en"):
            with use_lang(lang):
                for code in flow.CONFLICT_WARNS:
                    lines = flow.conflict_texts([code])
                    self.assertEqual(len(lines), 1, (lang, code))
                    self.assertTrue(lines[0].strip(), (lang, code))
                # Unknown/untrusted warning codes dropped by conflict_texts
                self.assertEqual(flow.conflict_texts(["<script>", "unknown"]), [])


class AgentAndFlowConflictsTest(UCase):
    """End-to-end agent probe, onboarding warnings, 1800 MiB threshold, and manage.check()."""

    def _stub_bin(self, name, body):
        p = os.path.join(self.w.stubs, name)
        with open(p, "w", encoding="utf-8") as f:
            f.write("#!/bin/sh\n" + body + "\n")
        os.chmod(p, 0o755)
        return p

    def test_onboarding_accepts_1800mb_and_refuses_1799mb_with_host(self):
        self.w.facts(mem_kb=1800 * 1024)
        res, _ui = self.add()
        self.assertEqual(self.node(res["node"])["state"], "ready")
        store.save({"schema": 1, "nodes": []})

        self.w.facts(mem_kb=1800 * 1024 - 1)
        with self.assertRaises(flow.NodeError) as cm:
            self.add()
        self.assertEqual(cm.exception.ncode, "E_MEM_LOW")
        self.assertEqual(cm.exception.detail.get("host"), nw.HOST)
        self.assertIn(nw.HOST, str(cm.exception))

    def test_agent_detects_whitevpn_hostguard_docker_user_and_ipv6_fwd_nonfatally(self):
        # Simulate WhiteVPN binary, HostGuard DOCKER-USER drop rule, and ipv6 forwarding=0
        os.makedirs(self.w.R + "/usr/local/bin", exist_ok=True)
        open(self.w.R + "/usr/local/bin/whitevpn", "w").close()
        os.makedirs(self.w.R + "/proc/sys/net/ipv6/conf/all", exist_ok=True)
        with open(self.w.R + "/proc/sys/net/ipv6/conf/all/forwarding", "w") as f:
            f.write("0\n")
        self._stub_bin("iptables", 'if [ "$1" = "-S" ] && [ "$2" = "DOCKER-USER" ]; then '
                                   'echo "-N DOCKER-USER"; '
                                   'echo "-A DOCKER-USER -j HOSTGUARD"; '
                                   'echo "-A DOCKER-USER -p udp -j DROP"; '
                                   'echo "-A DOCKER-USER -j RETURN"; exit 0; fi; exit 1')

        # Onboarding (auto/dual-stack) succeeds non-fatally and emits actionable warnings + records them on node
        res, ui = self.add(families=None)
        n = self.node(res["node"])
        self.assertEqual(n["state"], "ready")
        self.assertEqual(n.get("warnings"), ["whitevpn_hostguard", "docker_user_drop", "ipv6_forwarding"])
        said = "\n".join(ui.said)
        self.assertIn("WhiteVPN", said)
        self.assertIn("DOCKER-USER", said)
        self.assertIn("net.ipv6.conf.all.forwarding", said)
        pub = flow.public(n)
        self.assertEqual(pub["warnings"], ["whitevpn_hostguard", "docker_user_drop", "ipv6_forwarding"])
        self.assertEqual(len(pub["warning_texts"]), 3)

        # manage.check(n) sees the same conflicts non-fatally (stays ready)
        checked = manage.check(n)
        self.assertEqual(checked["state"], "ready")
        self.assertEqual(checked.get("warnings"), ["whitevpn_hostguard", "docker_user_drop", "ipv6_forwarding"])

        # After removing conflicts & enabling ipv6 forwarding, manage.check(n) clears warnings
        os.unlink(self.w.R + "/usr/local/bin/whitevpn")
        with open(self.w.R + "/proc/sys/net/ipv6/conf/all/forwarding", "w") as f:
            f.write("1\n")
        self._stub_bin("iptables", 'if [ "$1" = "-S" ] && [ "$2" = "DOCKER-USER" ]; then '
                                   'echo "-N DOCKER-USER"; echo "-A DOCKER-USER -j RETURN"; exit 0; fi; exit 1')
        healed = manage.check(checked)
        self.assertEqual(healed["state"], "ready")
        self.assertEqual(healed.get("warnings"), [])
        self.assertEqual(flow.public(healed)["warning_texts"], [])

    def test_manage_check_backward_compatible_with_old_agent_omitting_conflicts(self):
        n, _ui = self.ready()
        old_info = dict(_make_info(mem_mb=2000), ok=True, code="OK", message="", agent="1.1.0",
                        products={"goinstaller": "1.3.2", "goamnezia": "1.0.14", "govless": None})
        with mock.patch.object(flow, "agent_call", return_value=old_info):
            m = manage.check(n)
        self.assertEqual(m["state"], "ready")
        self.assertEqual(m.get("warnings"), [])

    def test_ipv4_only_node_does_not_warn_on_ipv6_forwarding_zero(self):
        self.w.facts(addr6=False)
        os.makedirs(self.w.R + "/proc/sys/net/ipv6/conf/all", exist_ok=True)
        with open(self.w.R + "/proc/sys/net/ipv6/conf/all/forwarding", "w") as f:
            f.write("0\n")
        res, _ui = self.add(families=[4])
        n = self.node(res["node"])
        self.assertEqual(n["state"], "ready")
        self.assertEqual(n.get("warnings") or [], [])
        checked = manage.check(n)
        self.assertEqual(checked.get("warnings"), [])

    def test_kt1_m2_dual_stack_vps_with_explicit_family_4_does_not_warn_ipv6_forwarding(self):
        """KT1-M2: even when global addr6 IS present on the host, explicit --family 4 emits no ipv6_forwarding warning."""
        self.w.facts(addr6=True)
        os.makedirs(self.w.R + "/proc/sys/net/ipv6/conf/all", exist_ok=True)
        with open(self.w.R + "/proc/sys/net/ipv6/conf/all/forwarding", "w") as f:
            f.write("0\n")
        res, ui = self.add(families=[4])
        n = self.node(res["node"])
        self.assertEqual(n["state"], "ready")
        self.assertIsNotNone(n.get("addr6"))
        self.assertEqual(n.get("warnings") or [], [])
        self.assertNotIn("net.ipv6.conf.all.forwarding", "\n".join(ui.said))

    def test_manage_check_ignores_interface_v6_on_ipv4_only_node(self):
        """P2: global IPv6 on the VPS interface of an IPv4-only node (addr6=None, IPv4 exits only) does not warn."""
        self.w.facts(addr6=False)
        res, _ui = self.add(families=[4])
        n = self.node(res["node"])
        self.assertIsNone(n.get("addr6"))
        # VPS later gets a global IPv6 address on eth0, forwarding=0, while Kaskad node remains IPv4-only
        self.w.facts(addr6=True)
        os.makedirs(self.w.R + "/proc/sys/net/ipv6/conf/all", exist_ok=True)
        with open(self.w.R + "/proc/sys/net/ipv6/conf/all/forwarding", "w") as f:
            f.write("0\n")
        checked = manage.check(n)
        self.assertEqual(checked["state"], "ready")
        self.assertEqual(checked.get("warnings"), [])

    def test_docker_user_skips_kaskad_comment_markers_but_flags_foreign_drops(self):
        """Z2: Kaskad's own DOCKER-USER rules (comment kaskad / kaskad-q41) do not trigger false conflict warnings."""
        self._stub_bin("iptables", 'if [ "$1" = "-S" ] && [ "$2" = "DOCKER-USER" ]; then '
                                   'echo "-N DOCKER-USER"; '
                                   'echo \'-A DOCKER-USER -p tcp --dport 8080 -m comment --comment kaskad-q41 -j DROP\'; '
                                   'echo \'-A DOCKER-USER -p udp --dport 53 -m comment --comment "kaskad" -j REJECT\'; '
                                   'echo "-A DOCKER-USER -j RETURN"; exit 0; fi; exit 1')
        res, _ui = self.add(families=[4])
        n = self.node(res["node"])
        self.assertEqual(n["state"], "ready")
        self.assertEqual(n.get("warnings") or [], [])
        checked = manage.check(n)
        self.assertEqual(checked.get("warnings"), [])

        # Foreign DROP or HostGuard-named rule is still detected
        self._stub_bin("iptables", 'if [ "$1" = "-S" ] && [ "$2" = "DOCKER-USER" ]; then '
                                   'echo "-N DOCKER-USER"; '
                                   'echo \'-A DOCKER-USER -p udp -m comment --comment "hostguard kaskad" -j DROP\'; '
                                   'echo "-A DOCKER-USER -j RETURN"; exit 0; fi; exit 1')
        checked2 = manage.check(checked)
        self.assertEqual(checked2.get("warnings"), ["hostguard", "docker_user_drop"])

    def test_flow_add_404_on_all_candidates_never_writes_bad_fps(self):
        """Z1 (flow.py): buffered 404 in flow.add never writes bad_fps if all candidates return 404."""
        from kaskad import ghkey
        from kaskad.gw.nodes import pkg
        k1 = "ghp_" + "Flow404One" * 4
        k2 = "ghp_" + "Flow404Two" * 4
        goinst = os.path.join(self.w.base, "goinst_404")
        with open(goinst, "w") as f:
            f.write(k2 + "\n")
        os.makedirs(os.path.dirname(ghkey.bot_file()), exist_ok=True)
        with open(ghkey.bot_file(), "w") as f:
            f.write("UPDATE_TOKEN=%s\n" % k1)
        tried = []

        def all_404(products, refs, key, net=None):
            tried.append(key)
            raise pkg.PkgError("E_GH_KEY", {"http": 404})

        with mock.patch.dict(os.environ, {"GOINST_TOKEN_FILE": goinst, "GH_TOKEN": "", "GITHUB_TOKEN": ""}), \
                mock.patch.object(flow, "gh_key", flow._ORIG_GH_KEY), \
                mock.patch.object(pkg, "plan", side_effect=all_404):
            with self.assertRaises(flow.NodeError) as cm:
                self.add(families=[4])
        self.assertEqual(cm.exception.ncode, "E_GH_KEY")
        self.assertEqual(tried, [k1, k2])
        self.assertEqual(ghkey._bad_fps(), set())
        self.assertFalse(os.path.exists(ghkey.status_path()))


if __name__ == "__main__":
    unittest.main()
