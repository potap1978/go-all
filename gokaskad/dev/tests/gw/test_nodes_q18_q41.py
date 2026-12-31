"""[q18] IPv4-only exit nodes with a domain (no AAAA required) + 3X-UI access capture in 0600 secrets.json;
[q41] Opt-in DOCKER-USER UDP port protection on exit nodes + sync API for Wave 2 Auto-Migration."""

import errno
import io
import json
import os
import shutil
import stat
import subprocess
import tempfile
import unittest
from unittest import mock

from kaskad import paths, secrets as ksecrets
from kaskad.errors import KaskadError
from kaskad.gw.nodes import agent, flow, manage, result, scripts, store, web
from kaskad.i18n import tr, use_lang
from tests import nodes_world as nw
from tests.test_nodes_flow import FlowCase


def _xui_res(url="https://v4.example.test:2096/panel-ab12/", login="xuiadmin", password="S3cret-Xui-Password!",
             panel_port=2096, product="govless", status="ok"):
    return {
        "contract": 1,
        "status": status,
        "products": [{
            "id": product,
            "status": status,
            "ports": [
                {"proto": "tcp", "port": 443, "bind": "public", "role": "vless", "note": "xray"},
                {"proto": "tcp", "port": panel_port, "bind": "public", "role": "panel", "note": "x-ui"},
            ],
            "access": [{
                "kind": "panel",
                "url": url,
                "login": login,
                "password": password,
            }],
        }],
    }


def _call_agent(fn, args, payload=b""):
    """Invoke an agent.act_* handler and capture its Done exception -> (ok, code, extra)."""
    def _stdin(limit):
        return payload[:limit]
    try:
        fn(args, _stdin)
    except agent.Done as d:
        return d.ok, d.code, d.extra
    raise AssertionError("agent handler did not raise Done")


class Q18DomainIPv4OnlyTest(unittest.TestCase):
    """[q18]: Domain DNS validation accepts IPv4-only nodes without AAAA while preserving AAAA checks for IPv6."""

    def test_check_domain_dns_ipv4_only_passes_without_aaaa(self):
        calls = []

        def fake_query(name, qtype):
            calls.append((name, qtype))
            if qtype == 1:
                return ("ok", ["198.51.100.10"])
            if qtype == 28:
                return ("nodata", [])
            return ("fail", [])

        res = flow.check_domain_dns("v4.example.test", "198.51.100.10", addr6=None, query=fake_query)
        self.assertTrue(res["ok"])
        self.assertFalse(res["skipped"])
        self.assertFalse(res["v6_checked"])
        self.assertFalse(res["aaaa_foreign"])
        self.assertEqual(res["a"], ["198.51.100.10"])
        self.assertEqual(res["aaaa"], [])
        self.assertEqual(calls, [("v4.example.test", 1), ("v4.example.test", 28)])

    def test_check_domain_dns_ipv4_only_warns_foreign_aaaa_without_failing(self):
        def fake_query(_name, qtype):
            return ("ok", ["198.51.100.10"]) if qtype == 1 else ("ok", ["2001:db8::99"])

        res = flow.check_domain_dns("v4.example.test", "198.51.100.10", addr6=None, query=fake_query)
        self.assertTrue(res["ok"])
        self.assertTrue(res["aaaa_foreign"])
        self.assertEqual(res["aaaa"], ["2001:db8::99"])

    def test_check_domain_dns_ipv4_only_still_enforces_a_record(self):
        with self.assertRaises(flow.NodeError) as cm:
            flow.check_domain_dns("v4.example.test", "198.51.100.10", addr6=None,
                                  query=lambda _n, _t: ("nxdomain", []))
        self.assertEqual(cm.exception.ncode, "E_DNS_NO_RECORD")
        self.assertEqual(cm.exception.detail["type"], "A")

        with self.assertRaises(flow.NodeError) as cm:
            flow.check_domain_dns("v4.example.test", "198.51.100.10", addr6=None,
                                  query=lambda _n, t: ("ok", ["203.0.113.9"]) if t == 1 else ("nodata", []))
        self.assertEqual(cm.exception.ncode, "E_DNS_MISMATCH")
        self.assertEqual(cm.exception.detail["type"], "A")

    def test_check_domain_dns_ipv6_node_requires_matching_aaaa(self):
        # Missing AAAA on IPv6 node -> E_DNS_NO_RECORD with type=AAAA and distinct RU/EN text
        with self.assertRaises(flow.NodeError) as cm:
            flow.check_domain_dns("dual.example.test", "198.51.100.10", addr6="2001:db8::10",
                                  query=lambda _n, t: ("ok", ["198.51.100.10"]) if t == 1 else ("nodata", []))
        self.assertEqual(cm.exception.ncode, "E_DNS_NO_RECORD")
        self.assertEqual(cm.exception.detail["type"], "AAAA")
        for lang in ("ru", "en"):
            with use_lang(lang):
                msg = flow.text("E_DNS_NO_RECORD", cm.exception.detail)
                self.assertIn("AAAA", msg)
                self.assertIn("dual.example.test", msg)

        # Mismatched AAAA on IPv6 node -> E_DNS_MISMATCH
        with self.assertRaises(flow.NodeError) as cm:
            flow.check_domain_dns("dual.example.test", "198.51.100.10", addr6="2001:db8::10",
                                  query=lambda _n, t: ("ok", ["198.51.100.10"]) if t == 1 else ("ok", ["2001:db8::ff"]))
        self.assertEqual(cm.exception.ncode, "E_DNS_MISMATCH")
        self.assertEqual(cm.exception.detail["type"], "AAAA")

        # Matching non-canonical AAAA passes cleanly
        res = flow.check_domain_dns(
            "dual.example.test", "198.51.100.10", addr6="2001:db8::10",
            query=lambda _n, t: ("ok", ["198.51.100.10"]) if t == 1 else ("ok", ["2001:0db8:0000::0010"]),
        )
        self.assertTrue(res["ok"])
        self.assertTrue(res["v6_checked"])
        self.assertFalse(res["aaaa_foreign"])

    def test_web_what_opts_ipv4_only_and_docker_user_lock(self):
        facts = {"v6": ["2001:db8:10::2"], "products": {"goamnezia": None, "govless": None}}
        # Explicit addr6="none" narrows families to [4]; families=[4] works with domain and default docker_user_lock=False
        opts = web.what_opts({
            "products": ["govless"],
            "gv_mode": "pro",
            "domain": "v4.example.test",
            "addr6": "none",
            "families": [4, 6],
            "accept_terms": True,
        }, facts)
        self.assertEqual(opts["addr6"], "none")
        self.assertEqual(opts["families"], [4])
        self.assertIs(opts["docker_user_lock"], False)

        opts_v4 = web.what_opts({
            "products": ["govless"],
            "gv_mode": "pro",
            "domain": "v4.example.test",
            "families": [4],
            "accept_terms": True,
        }, facts)
        self.assertEqual(opts_v4["families"], [4])
        self.assertIsNone(opts_v4["addr6"])
        self.assertIs(opts_v4["docker_user_lock"], False)

        # Explicit docker_user_lock=True accepted; non-bool rejected
        opts_on = web.what_opts({
            "products": ["goamnezia"],
            "ga_mode": "lite",
            "families": [4],
            "docker_user_lock": True,
            "accept_terms": True,
        }, facts)
        self.assertIs(opts_on["docker_user_lock"], True)

        with self.assertRaises(KaskadError):
            web.what_opts({
                "products": ["goamnezia"],
                "ga_mode": "lite",
                "families": [4],
                "docker_user_lock": "yes",
                "accept_terms": True,
            }, facts)

    def test_result_xui_access_validation_and_hostile_rejection(self):
        got = result.xui_access(_xui_res())
        self.assertEqual(got, {
            "url": "https://v4.example.test:2096/panel-ab12/",
            "username": "xuiadmin",
            "password": "S3cret-Xui-Password!",
            "panel_port": 2096,
            "web_base_path": "/panel-ab12/",
        })
        self.assertIsNone(result.xui_access(_xui_res(product="goamnezia")))
        self.assertIsNone(result.xui_access(_xui_res(status="failed")))
        for bad in (
            _xui_res(url="javascript:alert(1)"),
            _xui_res(url="https://user:pass@v4.example.test:2096/panel/"),
            _xui_res(url="https://v4.example.test:2096/panel/<script>"),
            _xui_res(url="https://v4.example.test:2096/panel/\nX:1"),
            _xui_res(url="ftp://v4.example.test/panel/"),
            _xui_res(login="admin\x1b[31m"),
            _xui_res(login=""),
            _xui_res(password="pw\x00null"),
            _xui_res(password="pw\nnewline"),
            _xui_res(password=""),
        ):
            self.assertIsNone(result.xui_access(bad), bad)


class Q18EndToEndFlowAndSecretsTest(FlowCase):
    """[q18] End-to-end onboarding on IPv4-only node with domain (no AAAA) + 0600 3X-UI secret storage."""

    def test_ipv4_only_govless_domain_no_aaaa_and_0600_xui_secret_storage(self):
        # Exit node has ONLY IPv4 (no IPv6 address at all)
        self.w.facts(addr6=None)
        dns_calls = []

        def fake_dns(name, qtype):
            dns_calls.append((name, qtype))
            return ("ok", [nw.HOST]) if qtype == 1 else ("nodata", [])

        with mock.patch.object(flow.HOOKS, "dns_query", side_effect=fake_dns):
            res, _ui = self.add(
                products=["govless"],
                gv_mode="pro",
                domain="v4.example.test",
                families=[4],
                addr6=None,
            )
        nid = res["node"]
        n = self.node(nid)
        self.assertEqual(n["state"], "ready", (res, n))
        self.assertIsNone(n["addr6"])
        self.assertEqual(n["addr4"], nw.HOST)
        self.assertIn(("v4.example.test", 1), dns_calls)

        # 3X-UI access stored strictly in 0600 secrets.json
        sec_path = paths.secrets_file()
        self.assertTrue(os.path.exists(sec_path))
        mode = stat.S_IMODE(os.stat(sec_path).st_mode)
        self.assertEqual(mode, 0o600, oct(mode))

        creds = store.get_xui_access(nid)
        self.assertIsNotNone(creds)
        self.assertEqual(creds["username"], "u-fake")
        self.assertTrue(creds["password"].startswith("Pw-fake-"))
        self.assertTrue(creds["url"].startswith("https://v4.example.test:"))
        self.assertEqual(creds["web_base_path"], "/p-fake/")
        self.assertEqual(creds["panel_port"], n["xui_panel_port"])

        # Public view exposes ONLY non-secret metadata
        pub = flow.public(n)
        self.assertIs(pub["has_xui_access"], True)
        self.assertEqual(pub["xui_panel_port"], creds["panel_port"])
        self.assertIs(pub["docker_user_lock"], False)
        pw = creds["password"]
        self.assertNotIn(pw, json.dumps(pub))

        # Secret password must NEVER appear in nodes.json, task files, or anything under /etc/kaskad/nodes
        with open(store.nodes_file(), encoding="utf-8") as f:
            self.assertNotIn(pw, f.read())
        for root_dir, _dirs, files in os.walk(store.base()):
            for fn in files:
                with open(os.path.join(root_dir, fn), encoding="utf-8", errors="ignore") as f:
                    self.assertNotIn(pw, f.read(), fn)

        # Dropping the node removes its 3X-UI secret from secrets.json
        store.drop_node(nid)
        self.assertIsNone(store.get_xui_access(nid))
        self.assertIs(store.has_xui_access(nid), False)

    def test_ipv4_only_ignores_false_aaaa_refusal_from_installer_check(self):
        # Exit node has ONLY IPv4; goInstaller check spuriously returns E_DNS_NO_RECORD type=AAAA
        self.w.facts(addr6=None)
        self.w.set_scenario(check="E_DNS_NO_RECORD", detail={"domain": "v4.example.test", "type": "AAAA"})

        def fake_dns(_name, qtype):
            return ("ok", [nw.HOST]) if qtype == 1 else ("nodata", [])

        with mock.patch.object(flow.HOOKS, "dns_query", side_effect=fake_dns):
            res, _ui = self.add(
                products=["govless"],
                gv_mode="pro",
                domain="v4.example.test",
                families=[4],
                addr6=None,
            )
        n = self.node(res["node"])
        self.assertEqual(n["state"], "ready", (res, n))
        self.assertIsNone(n["addr6"])

    def test_ipv6_node_still_fails_on_missing_aaaa_during_add(self):
        # Dual-stack node choosing IPv6 MUST fail when AAAA is missing
        def fake_dns(_name, qtype):
            return ("ok", [nw.HOST]) if qtype == 1 else ("nodata", [])

        with mock.patch.object(flow.HOOKS, "dns_query", side_effect=fake_dns):
            with self.assertRaises(flow.NodeError) as cm:
                self.add(
                    products=["govless"],
                    gv_mode="pro",
                    domain="dual.example.test",
                    families=[4, 6],
                )
        self.assertEqual(cm.exception.ncode, "E_DNS_NO_RECORD")
        self.assertEqual(cm.exception.detail["type"], "AAAA")

    def test_has_xui_access_does_not_create_secrets_file(self):
        self.assertFalse(os.path.exists(paths.secrets_file()))
        self.assertIs(store.has_xui_access("n-deadbeef"), False)
        self.assertIsNone(store.get_xui_access("n-deadbeef"))
        self.assertFalse(os.path.exists(paths.secrets_file()))

    def test_p1_bad_xui_creds_error_and_secrets_stat_cache(self):
        # P1: invalid creds raise gw_nodes.err.bad_xui_creds (not gw_nodes.err.bad_id)
        for lang in ("ru", "en"):
            with use_lang(lang):
                with self.assertRaises(KaskadError) as cm:
                    store.set_xui_access("n-aabbcc11", {"url": "javascript:alert(1)"})
                self.assertEqual(str(cm.exception), tr("gw_nodes.err.bad_xui_creds"))
                self.assertNotEqual(str(cm.exception), tr("gw_nodes.err.bad_id"))

        # P1: repeated flow.public() / store.has_xui_access() parses secrets.json only ONCE while unchanged
        creds = {
            "url": "https://v4.example.test:2096/panel/",
            "username": "xuiadmin",
            "password": "Secret-Password-123",
            "panel_port": 2096,
            "web_base_path": "/panel/",
        }
        store.set_xui_access("n-aabbcc11", creds)
        store.set_xui_access("n-aabbcc22", creds)
        n1 = {"id": "n-aabbcc11", "host": "198.51.100.11", "port": 22, "state": "ready", "has_xui_access": True}
        n2 = {"id": "n-aabbcc22", "host": "198.51.100.22", "port": 22, "state": "ready", "has_xui_access": True}
        n3 = {"id": "n-aabbcc33", "host": "198.51.100.33", "port": 22, "state": "ready", "has_xui_access": True}
        with mock.patch.object(ksecrets, "load", wraps=ksecrets.load) as m_load:
            self.assertTrue(flow.public(n1)["has_xui_access"])
            self.assertTrue(flow.public(n2)["has_xui_access"])
            self.assertFalse(flow.public(n3)["has_xui_access"])
            self.assertTrue(flow.public(n1)["has_xui_access"])
            self.assertEqual(m_load.call_count, 1)


class _FakeIptables(object):
    """In-memory iptables/ip6tables + iptables-restore --noflush emulator supporting DOCKER-USER & KASKAD-Q41."""

    def __init__(self, has_v4=True, has_v6=True, fail_on=None):
        self.tables = {}
        if has_v4:
            self.tables["iptables"] = {"DOCKER-USER": ["-N DOCKER-USER", "-A DOCKER-USER -j RETURN"]}
        if has_v6:
            self.tables["ip6tables"] = {"DOCKER-USER": ["-N DOCKER-USER", "-A DOCKER-USER -j RETURN"]}
        self.fail_on = fail_on
        self.calls = []
        self.systemctl = []
        self.timeline = []  # snapshots of (cmd, du_has_jump, q41_has_drop) after every iptables op

    def _record_snap(self, fam_cmd):
        t = self.tables.get(fam_cmd) or {}
        du = t.get("DOCKER-USER") or []
        q41 = t.get(agent.DOCKER_LOCK_CHAIN) or []
        has_jump = any("-j " + agent.DOCKER_LOCK_CHAIN in ln for ln in du)
        has_drop = any("-j DROP" in ln for ln in q41)
        self.timeline.append((fam_cmd, has_jump, has_drop, list(du), list(q41)))

    def run(self, argv, stdin=None, **_kw):
        cmd = argv[0]
        args = list(argv[1:])
        self.calls.append((list(argv), stdin))
        if cmd == "systemctl":
            self.systemctl.append(list(args))
            if self.fail_on and self.fail_on(cmd, args):
                return 1, "", "systemctl error\n"
            return 0, "", ""
        if self.fail_on and self.fail_on(cmd, args):
            return 1, "", "simulated iptables error\n"
        if cmd in ("iptables-restore", "ip6tables-restore"):
            fam_cmd = "iptables" if cmd == "iptables-restore" else "ip6tables"
            if fam_cmd not in self.tables or args != ["--noflush"]:
                return 1, "", "bad restore call\n"
            text = (stdin or b"").decode("ascii")
            staging = dict((k, list(v)) for k, v in self.tables[fam_cmd].items())
            in_filter = False
            committed = False
            for raw in text.splitlines():
                ln = raw.strip()
                if not ln or ln.startswith("#"):
                    continue
                if ln == "*filter":
                    in_filter = True
                elif ln == "COMMIT":
                    committed = True
                    break
                elif in_filter and ln.startswith(":"):
                    ch = ln[1:].split()[0]
                    staging.setdefault(ch, ["-N " + ch])
                elif in_filter and ln.startswith("-F "):
                    ch = ln.split()[1]
                    staging[ch] = ["-N " + ch]
                elif in_filter and ln.startswith("-A "):
                    ch = ln.split()[1]
                    staging.setdefault(ch, ["-N " + ch]).append(ln)
                else:
                    return 2, "", "unexpected restore line: %r\n" % (ln,)
            if not committed:
                return 2, "", "missing COMMIT\n"
            self.tables[fam_cmd] = staging
            self._record_snap(fam_cmd)
            return 0, "", ""
        if cmd not in self.tables:
            return 1, "", "iptables: No chain/target/match by that name.\n"
        t = self.tables[cmd]
        if len(args) == 2 and args[0] == "-S":
            ch = args[1]
            if ch not in t:
                return 1, "", "iptables: No chain/target/match by that name.\n"
            return 0, "\n".join(t[ch]) + "\n", ""
        if len(args) >= 3 and args[0] == "-I":
            ch, pos = args[1], int(args[2])
            if ch not in t:
                return 1, "", "iptables: No chain\n"
            t[ch].insert(pos, "-A %s %s" % (ch, " ".join(args[3:])))
            self._record_snap(cmd)
            return 0, "", ""
        if len(args) >= 2 and args[0] == "-D":
            ch = args[1]
            rule = "-A %s %s" % (ch, " ".join(args[2:]))
            if ch in t and rule in t[ch]:
                t[ch].remove(rule)
                self._record_snap(cmd)
                return 0, "", ""
            return 1, "", "iptables: Bad rule\n"
        if len(args) == 2 and args[0] == "-F":
            ch = args[1]
            if ch not in t:
                return 1, "", "iptables: No chain\n"
            t[ch] = ["-N " + ch]
            self._record_snap(cmd)
            return 0, "", ""
        if len(args) == 2 and args[0] == "-X":
            ch = args[1]
            if ch not in t or len(t[ch]) > 1:
                return 1, "", "iptables: Cannot delete chain\n"
            del t[ch]
            self._record_snap(cmd)
            return 0, "", ""
        return 2, "", "unexpected args: %r\n" % (args,)


class Q41AgentDockerUserLockTest(unittest.TestCase):
    """[q41] (B1, Z7, S2): KASKAD-Q41 subchain rules, atomic swap, reboot persistence, Z2 compat, rollback."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="q41-agent-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        os.makedirs(self.tmp + "/etc/kaskad-node", 0o755, exist_ok=True)
        os.makedirs(self.tmp + "/etc/systemd/system", 0o755, exist_ok=True)
        os.makedirs(self.tmp + "/run/systemd/system", 0o755, exist_ok=True)
        p_root = mock.patch.object(agent, "ROOT", self.tmp)
        p_uid = mock.patch.object(agent, "OWNER_UID", os.getuid())
        p_root.start()
        p_uid.start()
        self.addCleanup(p_uid.stop)
        self.addCleanup(p_root.stop)

    def test_actions_arity_version_handlers_and_policy_include_docker_user_lock_and_restore(self):
        self.assertEqual(agent.AGENT_VERSION, "1.7.0")
        for act in ("docker-user-lock", "docker-user-restore"):
            self.assertIn(act, agent.ACTIONS)
            self.assertEqual(agent.ARITY[act], 0)
            self.assertIn(act, agent.HANDLERS)
        pol = json.loads(scripts.policy_json())
        self.assertIn("docker-user-lock", pol["actions"])
        self.assertIn("docker-user-restore", pol["actions"])

    def test_b1_rules_no_established_bypass_egress_safe_and_port_remapping(self):
        # B1: verify IPv4 and IPv6 KASKAD-Q41 subchain rules
        v4 = agent._docker_user_want([443], ["203.0.113.10"], fam=4)
        v6 = agent._docker_user_want([443], ["2001:db8::10"], fam=6)

        for rules in (v4, v6):
            # (a) NO unconditional ESTABLISHED,RELATED RETURN anywhere (active unauthorized UDP sessions cut off)
            self.assertFalse(any("ESTABLISHED" in tok for r in rules for tok in r), rules)
            # (b) Container egress on docker+, br-+, amn+, podman+, cni+ always RETURNed first so outbound QUIC/443 never hits DROP
            self.assertEqual(rules[:5], [
                ["-i", "docker+", "-j", "RETURN"],
                ["-i", "br-+", "-j", "RETURN"],
                ["-i", "amn+", "-j", "RETURN"],
                ["-i", "podman+", "-j", "RETURN"],
                ["-i", "cni+", "-j", "RETURN"],
            ])
            # (c) Ends with -j RETURN
            self.assertEqual(rules[-1], ["-j", "RETURN"])

        # IPv4: DNAT + ORIGINAL + ctorigdstport handles port remapping (-p 443:51820/udp) & never drops egress
        self.assertEqual(v4[5], [
            "-p", "udp", "-m", "conntrack", "--ctstate", "DNAT", "--ctdir", "ORIGINAL", "--ctorigdstport", "443",
            "-s", "203.0.113.10", "-m", "comment", "--comment", "kaskad-q41", "-j", "RETURN",
        ])
        self.assertEqual(v4[6], [
            "-p", "udp", "-m", "conntrack", "--ctstate", "DNAT", "--ctdir", "ORIGINAL", "--ctorigdstport", "443",
            "-m", "comment", "--comment", "kaskad-q41", "-j", "DROP",
        ])
        # IPv6: ORIGINAL + ctorigdstport handles routed & DNATed IPv6 + remapped ports, safe for egress replies
        self.assertEqual(v6[5], [
            "-p", "udp", "-m", "conntrack", "--ctdir", "ORIGINAL", "--ctorigdstport", "443",
            "-s", "2001:db8::10", "-m", "comment", "--comment", "kaskad-q41", "-j", "RETURN",
        ])
        self.assertEqual(v6[6], [
            "-p", "udp", "-m", "conntrack", "--ctdir", "ORIGINAL", "--ctorigdstport", "443",
            "-m", "comment", "--comment", "kaskad-q41", "-j", "DROP",
        ])

    def test_kt1_s2_amn_bridge_and_sysfs_custom_bridge_exempted_with_ipv6_routed_protection(self):
        # Populate /sys/class/net with eth0 (not a bridge), amn0 (covered by amn+), custombr0 (bridge), and -badbr (unsafe)
        for rel in ("eth0", "amn0/bridge", "custombr0/bridge", "-badbr/bridge"):
            os.makedirs(self.tmp + "/sys/class/net/" + rel, 0o755, exist_ok=True)

        v4 = agent._docker_user_want([443], ["203.0.113.10"], fam=4)
        v6 = agent._docker_user_want([443], ["2001:db8::10"], fam=6)

        for fam, rules in ((4, v4), (6, v6)):
            drop_idx = next(i for i, r in enumerate(rules) if r[-1] == "DROP")
            head = rules[:drop_idx]
            self.assertIn(["-i", "amn+", "-j", "RETURN"], head, fam)
            self.assertIn(["-i", "custombr0", "-j", "RETURN"], head, fam)
            # Duplicate amn0 (already matched by amn+), non-bridge eth0, and flag-like -badbr are excluded
            self.assertNotIn(["-i", "amn0", "-j", "RETURN"], rules)
            self.assertNotIn(["-i", "eth0", "-j", "RETURN"], rules)
            self.assertFalse(any("-badbr" in r for r in rules))

        # CRITICAL: IPv6 DROP rule MUST NOT carry --ctstate DNAT so routed (non-NAT) Docker IPv6 remains protected
        v6_drops = [r for r in v6 if r[-1] == "DROP"]
        self.assertEqual(len(v6_drops), 1)
        self.assertNotIn("DNAT", v6_drops[0])
        self.assertIn("--ctorigdstport", v6_drops[0])

    def test_z7_atomic_subchain_swap_zero_gap_z2_compat_and_disable(self):
        ipt = _FakeIptables()
        ipt.tables["iptables"]["DOCKER-USER"].insert(1, "-A DOCKER-USER -p tcp --dport 22 -j ACCEPT")
        # Seed a legacy direct rule in DOCKER-USER to verify migration removes it AFTER jump is active
        ipt.tables["iptables"]["DOCKER-USER"].insert(
            1, "-A DOCKER-USER -p udp --dport 443 -m comment --comment kaskad-q41 -j DROP"
        )

        with mock.patch.object(agent, "run", side_effect=ipt.run):
            payload = json.dumps({
                "contract": 1,
                "enabled": True,
                "ports": [51820, 443, 51820],
                "allow_v4": ["203.0.113.5"],
                "allow_v6": ["2001:db8::5"],
            }).encode()
            ok, code, out = _call_agent(agent.act_docker_user_lock, [], payload)
            self.assertTrue(ok, (code, out))
            self.assertTrue(out["enabled"])
            self.assertEqual(out["applied_v4"], 10)  # 5 bridge + 2*(allow+drop) + final RETURN
            self.assertEqual(out["applied_v6"], 10)

            # DOCKER-USER has ONLY ONE kaskad-q41 jump at pos 1; SSH & RETURN untouched; legacy rule cleaned
            self.assertEqual(ipt.tables["iptables"]["DOCKER-USER"], [
                "-N DOCKER-USER",
                "-A DOCKER-USER -m comment --comment kaskad-q41 -j KASKAD-Q41",
                "-A DOCKER-USER -p tcp --dport 22 -j ACCEPT",
                "-A DOCKER-USER -j RETURN",
            ])
            self.assertEqual(ipt.tables["ip6tables"]["DOCKER-USER"], [
                "-N DOCKER-USER",
                "-A DOCKER-USER -m comment --comment kaskad-q41 -j KASKAD-Q41",
                "-A DOCKER-USER -j RETURN",
            ])

            # Verify Round 1 Z2 compatibility: _conflicts() reports docker_user_drop: False
            c = agent._conflicts()
            self.assertIs(c["docker_user_drop"], False)

            # Z7: Auto-Migration IP update MUST keep DOCKER-USER jump in place and KASKAD-Q41 populated with ZERO gap
            ipt.timeline.clear()
            ipt.calls.clear()
            migrated = json.dumps({
                "contract": 1,
                "enabled": True,
                "ports": [443, 51820],
                "allow_v4": ["198.51.100.77"],
                "allow_v6": ["2001:db8::77"],
            }).encode()
            ok3, code3, _ = _call_agent(agent.act_docker_user_lock, [], migrated)
            self.assertTrue(ok3, code3)
            # Zero -D/-I calls on DOCKER-USER during update (jump stayed active continuously!)
            du_muts = [argv for argv, _ in ipt.calls if len(argv) >= 3 and argv[1] in ("-D", "-I") and argv[2] == "DOCKER-USER"]
            self.assertEqual(du_muts, [], du_muts)
            # At EVERY single snapshot in the timeline, jump AND DROP were present simultaneously (ZERO unprotected gap)
            self.assertTrue(ipt.timeline)
            for fam_cmd, has_jump, has_drop, _du, _q41 in ipt.timeline:
                self.assertTrue(has_jump and has_drop, (fam_cmd, has_jump, has_drop))
            self.assertIn("198.51.100.77", "\n".join(ipt.tables["iptables"]["KASKAD-Q41"]))
            self.assertNotIn("203.0.113.5", "\n".join(ipt.tables["iptables"]["KASKAD-Q41"]))
            self.assertIn("2001:db8::77", "\n".join(ipt.tables["ip6tables"]["KASKAD-Q41"]))
            self.assertNotIn("2001:db8::5", "\n".join(ipt.tables["ip6tables"]["KASKAD-Q41"]))

            # Disable removes DOCKER-USER jump, flushes & deletes KASKAD-Q41, removes conf & unit
            ok4, code4, out4 = _call_agent(agent.act_docker_user_lock, [],
                                           json.dumps({"contract": 1, "enabled": False}).encode())
            self.assertTrue(ok4, code4)
            self.assertEqual(out4["removed"], 2)
            self.assertNotIn("KASKAD-Q41", ipt.tables["iptables"])
            self.assertNotIn("KASKAD-Q41", ipt.tables["ip6tables"])
            self.assertEqual(ipt.tables["iptables"]["DOCKER-USER"], [
                "-N DOCKER-USER",
                "-A DOCKER-USER -p tcp --dport 22 -j ACCEPT",
                "-A DOCKER-USER -j RETURN",
            ])
            self.assertFalse(os.path.exists(agent.P(agent.DOCKER_LOCK_CONF)))
            self.assertFalse(os.path.exists(agent.P(agent.DOCKER_LOCK_UNIT)))
            self.assertIn(["disable", "--now", agent.DOCKER_LOCK_SERVICE], ipt.systemctl)
            self.assertIn(["reset-failed", agent.DOCKER_LOCK_SERVICE], ipt.systemctl)

    def test_s2_reboot_persistence_restore_and_permissions_guard(self):
        ipt = _FakeIptables()
        with mock.patch.object(agent, "run", side_effect=ipt.run):
            payload = json.dumps({
                "contract": 1,
                "enabled": True,
                "ports": [443],
                "allow_v4": ["203.0.113.5"],
                "allow_v6": [],
                "lock_v6_empty": True,
            }).encode()
            ok, code, _ = _call_agent(agent.act_docker_user_lock, [], payload)
            self.assertTrue(ok, code)

            # Config file written atomically with mode 0600 + systemd unit installed & enabled
            conf_path = agent.P(agent.DOCKER_LOCK_CONF)
            unit_path = agent.P(agent.DOCKER_LOCK_UNIT)
            self.assertTrue(os.path.isfile(conf_path))
            self.assertEqual(stat.S_IMODE(os.stat(conf_path).st_mode), 0o600)
            self.assertTrue(os.path.isfile(unit_path))
            with open(unit_path, encoding="utf-8") as f:
                unit_text = f.read()
            self.assertIn("After=docker.service network-online.target", unit_text)
            self.assertIn("ExecStart=/usr/local/sbin/kaskad-node docker-user-restore", unit_text)
            self.assertIn(["daemon-reload"], ipt.systemctl)
            self.assertIn(["enable", agent.DOCKER_LOCK_SERVICE], ipt.systemctl)

            # Remember applied chains, then simulate exit-node reboot (chains reset to clean DOCKER-USER)
            want_v4_du = list(ipt.tables["iptables"]["DOCKER-USER"])
            want_v4_q41 = list(ipt.tables["iptables"]["KASKAD-Q41"])
            want_v6_du = list(ipt.tables["ip6tables"]["DOCKER-USER"])
            want_v6_q41 = list(ipt.tables["ip6tables"]["KASKAD-Q41"])
            # lock_v6_empty=True installed IPv6 DROP rule on port 443
            self.assertTrue(any("-j DROP" in ln and "--ctorigdstport 443" in ln for ln in want_v6_q41))

            ipt.tables["iptables"] = {"DOCKER-USER": ["-N DOCKER-USER", "-A DOCKER-USER -j RETURN"]}
            ipt.tables["ip6tables"] = {"DOCKER-USER": ["-N DOCKER-USER", "-A DOCKER-USER -j RETURN"]}

            # Invoke boot CLI via agent.main(["docker-user-restore"]) as root (restore process env afterwards)
            buf = io.StringIO()
            with mock.patch.dict(os.environ, {}, clear=False), \
                 mock.patch.object(agent, "_is_root", return_value=True):
                rc = agent.main(["docker-user-restore"], environ={}, stdin=io.BytesIO(b""), stdout=buf)
            self.assertEqual(rc, 0, buf.getvalue())
            doc = json.loads(buf.getvalue())
            self.assertTrue(doc["ok"])
            self.assertTrue(doc["restored"])
            self.assertEqual(ipt.tables["iptables"]["DOCKER-USER"], want_v4_du)
            self.assertEqual(ipt.tables["iptables"]["KASKAD-Q41"], want_v4_q41)
            self.assertEqual(ipt.tables["ip6tables"]["DOCKER-USER"], want_v6_du)
            self.assertEqual(ipt.tables["ip6tables"]["KASKAD-Q41"], want_v6_q41)

            # Security check: world-readable docker-user.json is refused with E_POLICY
            os.chmod(conf_path, 0o644)
            ok_bad, code_bad, _ = _call_agent(agent.act_docker_user_restore, [], b"")
            self.assertFalse(ok_bad)
            self.assertEqual(code_bad, "E_POLICY")

    def test_rollback_on_partial_ip6tables_failure_checks_return_codes(self):
        # Case 1: ip6tables-restore fails -> iptables rolled back cleanly, rollback_ok=True
        ipt = _FakeIptables(fail_on=lambda cmd, _args: cmd == "ip6tables-restore")
        before_v4 = dict((k, list(v)) for k, v in ipt.tables["iptables"].items())
        before_v6 = dict((k, list(v)) for k, v in ipt.tables["ip6tables"].items())

        with mock.patch.object(agent, "run", side_effect=ipt.run):
            payload = json.dumps({
                "contract": 1, "enabled": True, "ports": [51820],
                "allow_v4": ["203.0.113.5"], "allow_v6": ["2001:db8::5"],
            }).encode()
            ok, code, extra = _call_agent(agent.act_docker_user_lock, [], payload)
            self.assertFalse(ok)
            self.assertEqual(code, "E_IPTABLES_FAILED")
            self.assertIs(extra["detail"]["rollback_ok"], True)
            self.assertEqual(ipt.tables["iptables"], before_v4)
            self.assertEqual(ipt.tables["ip6tables"], before_v6)
            self.assertFalse(os.path.exists(agent.P(agent.DOCKER_LOCK_CONF)))

        # Case 2: rollback command itself fails -> rollback_ok=False reported honestly
        ipt2 = _FakeIptables(fail_on=lambda cmd, args: cmd == "ip6tables-restore" or (cmd == "iptables" and args[:1] == ["-X"]))
        with mock.patch.object(agent, "run", side_effect=ipt2.run):
            ok2, code2, extra2 = _call_agent(agent.act_docker_user_lock, [], payload)
            self.assertFalse(ok2)
            self.assertEqual(code2, "E_IPTABLES_FAILED")
            self.assertIs(extra2["detail"]["rollback_ok"], False)

    def test_rejects_bad_inputs_and_missing_docker_user_chain(self):
        ipt = _FakeIptables(has_v4=False, has_v6=False)
        with mock.patch.object(agent, "run", side_effect=ipt.run):
            ok, code, _ = _call_agent(agent.act_docker_user_lock, [], json.dumps({
                "contract": 1, "enabled": True, "ports": [51820], "allow_v4": ["203.0.113.5"],
            }).encode())
            self.assertFalse(ok)
            self.assertEqual(code, "E_NO_DOCKER_USER")

        for bad_payload in (
            {"contract": 1, "enabled": True, "ports": [51820], "allow_v4": ["127.0.0.1"]},
            {"contract": 1, "enabled": True, "ports": [51820], "allow_v4": ["10.0.0.1"]},
            {"contract": 1, "enabled": True, "ports": [51820], "allow_v4": ["0.0.0.0/0"]},
            {"contract": 1, "enabled": True, "ports": [51820], "allow_v6": ["::/0"]},
            {"contract": 1, "enabled": True, "ports": [51820], "allow_v4": ["203.0.113.0/16"]},
            {"contract": 1, "enabled": True, "ports": [51820], "allow_v4": ["203.0.113.5; rm -rf /"]},
            {"contract": 1, "enabled": True, "ports": [], "allow_v4": ["203.0.113.5"]},
            {"contract": 1, "enabled": True, "ports": [0], "allow_v4": ["203.0.113.5"]},
            {"contract": 1, "enabled": True, "ports": [70000], "allow_v4": ["203.0.113.5"]},
            {"contract": 1, "enabled": True, "ports": ["51820;id"], "allow_v4": ["203.0.113.5"]},
            {"contract": 1, "enabled": "yes", "ports": [51820], "allow_v4": ["203.0.113.5"]},
            {"contract": 2, "enabled": True, "ports": [51820], "allow_v4": ["203.0.113.5"]},
            {"contract": 1, "enabled": True, "ports": [51820], "allow_v4": ["203.0.113.5"], "evil": 1},
        ):
            with mock.patch.object(agent, "run", side_effect=_FakeIptables().run):
                ok, code, _ = _call_agent(agent.act_docker_user_lock, [], json.dumps(bad_payload).encode())
                self.assertFalse(ok, bad_payload)
                self.assertEqual(code, "E_BAD_REQUEST", (bad_payload, code))

    def test_unenroll_clears_kaskad_q41_subchain_and_persistence(self):
        ipt = _FakeIptables()
        with mock.patch.object(agent, "run", side_effect=ipt.run):
            ok_on, _, _ = _call_agent(agent.act_docker_user_lock, [], json.dumps({
                "contract": 1, "enabled": True, "ports": [51820],
                "allow_v4": ["203.0.113.5"], "allow_v6": ["2001:db8::5"],
            }).encode())
            self.assertTrue(ok_on)
            self.assertTrue(os.path.isfile(agent.P(agent.DOCKER_LOCK_CONF)))
            self.assertTrue(os.path.isfile(agent.P(agent.DOCKER_LOCK_UNIT)))

        def run_all(argv, **kw):
            if argv[0] in ("iptables", "ip6tables", "iptables-restore", "ip6tables-restore", "systemctl"):
                return ipt.run(argv, **kw)
            return 0, "", ""

        with mock.patch.object(agent, "run", side_effect=run_all), \
             mock.patch.object(agent, "_unlink_ak"), \
             mock.patch.object(agent, "_drop_root_setup"):
            ok, code, _ = _call_agent(agent.act_unenroll, [], b'{"confirm":"unenroll"}')
            self.assertTrue(ok, code)
            self.assertEqual(ipt.tables["iptables"]["DOCKER-USER"], ["-N DOCKER-USER", "-A DOCKER-USER -j RETURN"])
            self.assertNotIn("KASKAD-Q41", ipt.tables["iptables"])
            self.assertNotIn("KASKAD-Q41", ipt.tables["ip6tables"])
            self.assertFalse(os.path.exists(agent.P(agent.DOCKER_LOCK_CONF)))
            self.assertFalse(os.path.exists(agent.P(agent.DOCKER_LOCK_UNIT)))
            self.assertIn(["disable", "--now", agent.DOCKER_LOCK_SERVICE], ipt.systemctl)
            self.assertIn(["reset-failed", agent.DOCKER_LOCK_SERVICE], ipt.systemctl)


class Q41ManageSyncApiTest(FlowCase):
    """[q41]: manage.set_docker_user_lock / sync_docker_user / sync_all_docker_user + S2 fixes."""

    def _seed_node(self, nid, exits, docker_user_lock=False, state="ready", enrolled=True, bound=True, addr6=None):
        rec = {
            "id": nid,
            "host": "198.51.100.%d" % int(nid[-2:], 16),
            "port": 22,
            "addr4": "198.51.100.%d" % int(nid[-2:], 16),
            "addr6": addr6,
            "state": state,
            "enrolled": enrolled,
            "bound": bound,
            "name": "Node-" + nid[-2:],
            "products": [{"id": "goamnezia", "mode": "lite", "version": "1.0.14"}],
            "exits": exits,
            "docker_user_lock": docker_user_lock,
            "updated": 1000,
        }
        store.add_node(rec)
        if enrolled:
            os.makedirs(store.node_dir(nid), exist_ok=True)
            with open(store.key_file(nid), "w") as f:
                f.write("dummy-key\n")
        return rec

    def _fake_sess(self):
        s = mock.MagicMock()
        s.close = mock.MagicMock()
        return s

    def test_s2_dual_stack_ipv4_only_sets_lock_v6_empty_and_old_agent_error(self):
        # Dual-stack VPS (addr6 present!) onboarded IPv4-only (only family=4 exit)
        self._seed_node("n-00000031", [{"id": "e-1", "kind": "awg", "port": 443, "family": 4}],
                        addr6="2001:db8:10::2")
        # Dual-stack VPS WITH an actual IPv6 exit (family=6)
        self._seed_node("n-00000032", [
            {"id": "e-1", "kind": "awg", "port": 443, "family": 4},
            {"id": "e-2", "kind": "awg", "port": 443, "family": 6},
        ], addr6="2001:db8:10::3")

        sent = []

        def fake_agent_call(_sess, action, words=(), stdin=b""):
            body = json.loads(stdin.decode("utf-8")) if stdin else {}
            sent.append((action, body))
            return {"ok": True, "enabled": True, "applied_v4": 5, "applied_v6": 4, "removed": 0}

        with mock.patch.object(flow, "kaskad_session", side_effect=lambda _n: self._fake_sess()), \
             mock.patch.object(flow, "agent_call", side_effect=fake_agent_call):
            manage.set_docker_user_lock("n-00000031", True, gw_ips=["203.0.113.10"])
            self.assertIs(sent[-1][1]["lock_v6_empty"], True)

            manage.set_docker_user_lock("n-00000032", True, gw_ips=["203.0.113.10"])
            self.assertIs(sent[-1][1]["lock_v6_empty"], False)

        # Pre-3.4 exit node returning E_NOT_ALLOWED -> clear RU/EN E_DOCKER_LOCK_OLD message
        with mock.patch.object(flow, "kaskad_session", side_effect=lambda _n: self._fake_sess()), \
             mock.patch.object(flow, "agent_call",
                               return_value={"ok": False, "code": "E_NOT_ALLOWED", "message": "not in the policy"}):
            with self.assertRaises(flow.NodeError) as cm:
                manage.set_docker_user_lock("n-00000031", True, gw_ips=["203.0.113.10"])
            self.assertEqual(cm.exception.ncode, "E_DOCKER_LOCK_OLD")
            for lang, needle in (("ru", "1.3.0"), ("en", "1.3.0")):
                with use_lang(lang):
                    msg = flow.text(cm.exception.ncode)
                    self.assertIn(needle, msg)
                    self.assertIn("DOCKER-USER", msg)

    def test_set_and_sync_docker_user_lock_and_tcp_only_refusal(self):
        awg_exits = [{"id": "e-1", "kind": "awg", "port": 51820, "family": 4}]
        vless_exits = [{"id": "e-2", "kind": "vless", "port": 443, "family": 4}]
        self._seed_node("n-00000011", awg_exits)
        self._seed_node("n-00000012", vless_exits)

        # Default docker_user_lock is False
        self.assertIs(flow.public(store.must(store.load(), "n-00000011"))["docker_user_lock"], False)

        sent = []

        def fake_agent_call(_sess, action, words=(), stdin=b""):
            if action == "info":
                return {"ok": True, "node": {}, "addrs": [], "listen": [], "reserved": [], "products": {}}
            body = json.loads(stdin.decode("utf-8")) if stdin else {}
            sent.append((action, body))
            return {"ok": True, "enabled": body.get("enabled"), "applied_v4": 3, "applied_v6": 3, "removed": 0}

        with mock.patch.object(flow, "kaskad_session", side_effect=lambda _n: self._fake_sess()), \
             mock.patch.object(flow, "agent_call", side_effect=fake_agent_call):
            res_on = manage.set_docker_user_lock("n-00000011", True, gw_ips=["203.0.113.5", "2001:db8::5"])
            self.assertTrue(res_on["enabled"])
            self.assertEqual(res_on["ports"], [51820])
            self.assertEqual(res_on["v4"], ["203.0.113.5"])
            self.assertEqual(res_on["v6"], ["2001:db8::5"])
            self.assertTrue(store.must(store.load(), "n-00000011")["docker_user_lock"])
            self.assertEqual(sent[-1], ("docker-user-lock", {
                "contract": 1, "enabled": True, "ports": [51820],
                "allow_v4": ["203.0.113.5"], "allow_v6": ["2001:db8::5"], "lock_v6_empty": False,
            }))

            # Sync with new gateway IP (migration)
            res_sync = manage.sync_docker_user("n-00000011", gw_ips=["198.51.100.88"])
            self.assertTrue(res_sync["enabled"])
            self.assertEqual(sent[-1][1]["allow_v4"], ["198.51.100.88"])
            self.assertEqual(sent[-1][1]["allow_v6"], [])

            # Turn off
            res_off = manage.set_docker_user_lock("n-00000011", False)
            self.assertFalse(res_off["enabled"])
            self.assertFalse(store.must(store.load(), "n-00000011")["docker_user_lock"])
            self.assertEqual(sent[-1][1], {"contract": 1, "enabled": False})

            # TCP-only VLESS node has no UDP ports -> E_NO_UDP_PORTS
            with self.assertRaises(flow.NodeError) as cm:
                manage.set_docker_user_lock("n-00000012", True, gw_ips=["203.0.113.5"])
            self.assertEqual(cm.exception.ncode, "E_NO_UDP_PORTS")

    def test_sync_all_docker_user_for_wave2_auto_migration(self):
        ex = [{"id": "e-1", "kind": "awg", "port": 51820, "family": 4}]
        self._seed_node("n-00000021", ex, docker_user_lock=True, state="ready")
        self._seed_node("n-00000022", ex, docker_user_lock=True, state="ready")
        self._seed_node("n-00000023", ex, docker_user_lock=False, state="ready")
        self._seed_node("n-00000024", ex, docker_user_lock=True, state="installing")

        def fake_sess(n):
            s = self._fake_sess()
            s.nid = n["id"]
            return s

        def fake_agent_call(sess, action, words=(), stdin=b""):
            if sess.nid == "n-00000022":
                raise flow.NodeError("E_SSH_UNREACHABLE")
            return {"ok": True, "enabled": True, "applied_v4": 3, "applied_v6": 3, "removed": 0}

        with mock.patch.object(flow, "kaskad_session", side_effect=fake_sess), \
             mock.patch.object(flow, "agent_call", side_effect=fake_agent_call):
            # Empty or invalid gw_ips rejected upfront
            with self.assertRaises(flow.NodeError) as cm:
                manage.sync_all_docker_user([])
            self.assertEqual(cm.exception.ncode, "E_NO_GW_IPS")
            with self.assertRaises(KaskadError):
                manage.sync_all_docker_user(["127.0.0.1"])

            # Partial failure: n-21 succeeds, n-22 fails without aborting, n-23 & n-24 skipped
            out = manage.sync_all_docker_user(["198.51.100.88", "2001:db8::88"])
            self.assertFalse(out["ok"])
            self.assertEqual([x["node"] for x in out["synced"]], ["n-00000021"])
            self.assertEqual([x["id"] for x in out["failed"]], ["n-00000022"])
            self.assertEqual(out["failed"][0]["code"], "E_SSH_UNREACHABLE")
            skip_map = dict((x["id"], x["reason"]) for x in out["skipped"])
            self.assertEqual(skip_map, {"n-00000023": "disabled", "n-00000024": "busy"})

        # All-success case
        with mock.patch.object(flow, "kaskad_session", side_effect=fake_sess), \
             mock.patch.object(flow, "agent_call",
                               return_value={"ok": True, "enabled": True, "applied_v4": 3, "applied_v6": 0, "removed": 0}):
            out_ok = manage.sync_all_docker_user(["198.51.100.88"])
            self.assertTrue(out_ok["ok"])
            self.assertEqual(sorted(x["node"] for x in out_ok["synced"]), ["n-00000021", "n-00000022"])


if __name__ == "__main__":
    unittest.main()
