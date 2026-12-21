# -*- coding: utf-8 -*-
"""Unit and dry-run tests for active WhiteVPN compatibility warning and logrotate core dep."""
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent.parent
BASH = os.environ.get("BASH5") or shutil.which("bash") or "bash"
SERVER_PY = ROOT / "admin-web" / "server.py"
ACTIONS_JSON = ROOT / "lib" / "actions.json"
FIXTURE = ROOT / "tests" / "fixtures" / "fake_action_admin.sh"

TMP_ROOT = tempfile.mkdtemp(prefix="goamnezia-whitevpn-unit-")
os.environ["GOAMNEZIA_DIR"] = os.path.join(TMP_ROOT, "goamnezia")
os.environ["GOAMNEZIA_ADMIN_DIR"] = os.path.join(TMP_ROOT, "admin")
os.environ["GOAMNEZIA_BOT_DIR"] = os.path.join(TMP_ROOT, "bot")
os.environ["GOAMNEZIA_ACTION_BIN"] = str(FIXTURE)
os.environ["GOAMNEZIA_ACTIONS_JSON"] = str(ACTIONS_JSON)
os.environ["GOAMNEZIA_AUDIT_LOG"] = os.path.join(TMP_ROOT, "audit.log")
os.environ["GOAMNEZIA_ADMIN_PORT"] = "1985"
os.environ["GOAMNEZIA_SESSION_TTL"] = "900"
os.environ["GOAMNEZIA_SESSION_GRACE"] = "60"
os.environ["GOAMNEZIA_TRUST_TUNNEL"] = "1"
os.environ.pop("GOAMNEZIA_TFA_SINK", None)
os.environ.pop("GOAMNEZIA_ADMIN_TOKEN", None)
os.makedirs(os.environ["GOAMNEZIA_DIR"], exist_ok=True)
os.makedirs(os.environ["GOAMNEZIA_ADMIN_DIR"], exist_ok=True)
os.makedirs(os.environ["GOAMNEZIA_BOT_DIR"], exist_ok=True)

_spec = importlib.util.spec_from_file_location("ga_admin_server_wv", str(SERVER_PY))
server = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(server)  # type: ignore[union-attr]


def tearDownModule():
    shutil.rmtree(TMP_ROOT, ignore_errors=True)


class WhiteVpnDetectorTests(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory(prefix="ga-wv-")
        self.addCleanup(self.td.cleanup)
        self.tmp = Path(self.td.name)

    def _base_env(self):
        env = {k: v for k, v in os.environ.items() if not k.startswith("GOAMNEZIA_")}
        env.update(
            GOAMNEZIA_DRY_RUN="1",
            GOAMNEZIA_DIR=str(self.tmp / "ga"),
            GOAMNEZIA_LOCK_DIR=str(self.tmp / "run"),
            GOAMNEZIA_LOG_FILE=str(self.tmp / "ga.log"),
            GOAMNEZIA_AUDIT_LOG=str(self.tmp / "audit.log"),
            GOAMNEZIA_NOTIFY_DIR=str(self.tmp / "notify"),
            GOAMNEZIA_SECRET_TMPDIR=str(self.tmp / "shm"),
            GOAMNEZIA_SERVER_IP="203.0.113.10",
            GOAMNEZIA_SYSTEMD_DIR=str(self.tmp / "systemd"),
        )
        for p in ("ga", "run", "notify", "shm", "systemd"):
            (self.tmp / p).mkdir(parents=True, exist_ok=True)
        return env

    def _detect(self, **overrides):
        env = self._base_env()
        env.update(overrides)
        p = subprocess.run(
            [BASH, "-c", 'set -uo pipefail; source "$1/lib/common.sh"; ga_whitevpn_status_json', "wv", str(ROOT)],
            env=env, capture_output=True, text=True, timeout=15,
        )
        self.assertEqual(p.returncode, 0, p.stderr)
        return json.loads(p.stdout.strip())

    def _write(self, name, content):
        f = self.tmp / name
        f.write_text(content, encoding="utf-8")
        return str(f)

    def _init_config(self, env):
        ver = ""
        for ln in (ROOT / "lib" / "common.sh").read_text(encoding="utf-8").splitlines():
            if ln.startswith('GOAMNEZIA_VERSION="'):
                ver = ln.split('"')[1]
                break
        ga = Path(env["GOAMNEZIA_DIR"])
        cfg = ga / "config.json"
        cfg.write_text(json.dumps({
            "schema": 1, "version": ver, "installed": True, "mode": "lite", "lang": "ru",
            "domain": "", "server_ip": "203.0.113.10", "endpoint_host": "",
            "client_dns": ["1.1.1.1", "1.0.0.1"], "profiles": {},
        }), encoding="utf-8")
        cfg.chmod(0o600)
        usr = ga / "users.json"
        usr.write_text('{"schema": 1, "users": []}\n', encoding="utf-8")
        usr.chmod(0o600)

    def test_inactive_by_default_in_dry_run(self):
        self.assertEqual(self._detect(), {"active": False, "reasons": []})

    def test_nft_active_and_inactive_chains(self):
        fx_docker = self._write("nft_docker.txt", "table inet filter {\n  chain WHITEVPN_DOCKER {\n  }\n}\n")
        self.assertEqual(self._detect(GOAMNEZIA_WHITEVPN_NFT_FIXTURE=fx_docker), {"active": True, "reasons": ["nft"]})
        fx_dns = self._write("nft_dns.txt", "table ip nat {\n  chain WHITEVPN_DNS {\n  }\n}\n")
        self.assertEqual(self._detect(GOAMNEZIA_WHITEVPN_NFT_FIXTURE=fx_dns), {"active": True, "reasons": ["nft"]})
        # Realistic `nft list sets` output (not rule syntax).
        fx_set = self._write("nft_set.txt", "table inet whitevpn {\n\tset blocked_ips {\n\t\ttype ipv4_addr\n\t}\n}\n")
        self.assertEqual(self._detect(GOAMNEZIA_WHITEVPN_NFT_FIXTURE=fx_set), {"active": True, "reasons": ["nft"]})
        fx_noise = self._write(
            "nft_noise.txt",
            "table inet filter {\n  chain DOCKER-USER {\n  }\n  chain MY_WHITEVPN_DOCKER2 {\n  }\n  set my_blocked_ips {\n  }\n}\n",
        )
        self.assertEqual(self._detect(GOAMNEZIA_WHITEVPN_NFT_FIXTURE=fx_noise), {"active": False, "reasons": []})
        # Directory path supplied as fixture must not be passed to cat or report active.
        d = self.tmp / "nft_dir_fixture"
        d.mkdir()
        self.assertEqual(self._detect(GOAMNEZIA_WHITEVPN_NFT_FIXTURE=str(d)), {"active": False, "reasons": []})

    def test_iptables_active_and_inactive(self):
        fx_chain = self._write("ipt_chain.txt", "-N WHITEVPN_DOCKER\n-A DOCKER-USER -j WHITEVPN_DOCKER\n")
        self.assertEqual(self._detect(GOAMNEZIA_WHITEVPN_IPTABLES_FIXTURE=fx_chain), {"active": True, "reasons": ["iptables"]})
        fx_dns = self._write("ipt_dns.txt", "-N WHITEVPN_DNS\n-A PREROUTING -p udp --dport 53 -j WHITEVPN_DNS\n")
        self.assertEqual(self._detect(GOAMNEZIA_WHITEVPN_IPTABLES_FIXTURE=fx_dns), {"active": True, "reasons": ["iptables"]})
        fx_set = self._write("ipt_set.txt", "-A DOCKER-USER -s 172.29.172.0/24 -m set --match-set blocked_ips dst -j DROP\n")
        self.assertEqual(self._detect(GOAMNEZIA_WHITEVPN_IPTABLES_FIXTURE=fx_set), {"active": True, "reasons": ["iptables"]})
        fx_noise = self._write("ipt_noise.txt", "-N DOCKER-USER\n-A OUTPUT -m set --match-set blocked_ips_extra dst -j DROP\n")
        self.assertEqual(self._detect(GOAMNEZIA_WHITEVPN_IPTABLES_FIXTURE=fx_noise), {"active": False, "reasons": []})

    def test_ipset_plain_and_header_formats(self):
        fx_plain = self._write("ipset_plain.txt", "other_set\nblocked_ips\n")
        self.assertEqual(self._detect(GOAMNEZIA_WHITEVPN_IPSET_FIXTURE=fx_plain), {"active": True, "reasons": ["ipset"]})
        fx_active = self._write("ipset_hdr_on.txt", "Name: blocked_ips\nType: hash:net\nNumber of entries: 42\n")
        self.assertEqual(self._detect(GOAMNEZIA_WHITEVPN_IPSET_FIXTURE=fx_active), {"active": True, "reasons": ["ipset"]})
        fx_empty = self._write("ipset_hdr_off.txt", "Name: blocked_ips\nType: hash:net\nNumber of entries: 0\n")
        self.assertEqual(self._detect(GOAMNEZIA_WHITEVPN_IPSET_FIXTURE=fx_empty), {"active": False, "reasons": []})
        fx_other = self._write("ipset_other.txt", "Name: whitevpn_allow\nNumber of entries: 12\n")
        self.assertEqual(self._detect(GOAMNEZIA_WHITEVPN_IPSET_FIXTURE=fx_other), {"active": False, "reasons": []})

    def test_unbound_dir_and_conf(self):
        wv_dir = self.tmp / "block-traffic"
        wv_dir.mkdir()
        conf = self.tmp / "blocked-domains.conf"
        conf.write_text('local-zone: "example.invalid." always_nxdomain\n', encoding="utf-8")
        self.assertEqual(
            self._detect(
                GOAMNEZIA_WHITEVPN_DIR=str(wv_dir),
                GOAMNEZIA_WHITEVPN_UNBOUND_CONF=str(conf),
                GOAMNEZIA_WHITEVPN_UNBOUND_ACTIVE="1",
            ),
            {"active": True, "reasons": ["unbound"]},
        )
        self.assertEqual(
            self._detect(
                GOAMNEZIA_WHITEVPN_DIR=str(wv_dir),
                GOAMNEZIA_WHITEVPN_UNBOUND_CONF=str(conf),
                GOAMNEZIA_WHITEVPN_UNBOUND_ACTIVE="0",
            ),
            {"active": False, "reasons": []},
        )
        empty = self.tmp / "empty.conf"
        empty.write_text("", encoding="utf-8")
        self.assertEqual(
            self._detect(
                GOAMNEZIA_WHITEVPN_DIR=str(wv_dir),
                GOAMNEZIA_WHITEVPN_UNBOUND_CONF=str(empty),
                GOAMNEZIA_WHITEVPN_UNBOUND_ACTIVE="1",
            ),
            {"active": False, "reasons": []},
        )
        self.assertEqual(
            self._detect(
                GOAMNEZIA_WHITEVPN_DIR=str(self.tmp / "missing-dir"),
                GOAMNEZIA_WHITEVPN_UNBOUND_CONF=str(conf),
                GOAMNEZIA_WHITEVPN_UNBOUND_ACTIVE="1",
            ),
            {"active": False, "reasons": []},
        )
        # Dry-run partial override (only dir set) must stay inactive and not probe /etc/unbound.
        self.assertEqual(
            self._detect(GOAMNEZIA_WHITEVPN_DIR=str(wv_dir)),
            {"active": False, "reasons": []},
        )
        # Dry-run with dir+conf but GOAMNEZIA_WHITEVPN_UNBOUND_ACTIVE unset must stay inactive.
        self.assertEqual(
            self._detect(GOAMNEZIA_WHITEVPN_DIR=str(wv_dir), GOAMNEZIA_WHITEVPN_UNBOUND_CONF=str(conf)),
            {"active": False, "reasons": []},
        )
        # Comment/whitespace-only conf must not report active.
        comments = self._write("comments.conf", "# disabled\n   \n# local-zone: \"x.\" always_nxdomain\n")
        self.assertEqual(
            self._detect(
                GOAMNEZIA_WHITEVPN_DIR=str(wv_dir),
                GOAMNEZIA_WHITEVPN_UNBOUND_CONF=comments,
                GOAMNEZIA_WHITEVPN_UNBOUND_ACTIVE="1",
            ),
            {"active": False, "reasons": []},
        )

    def test_install_sh_status_and_quality_expose_whitevpn_non_fatally(self):
        env = self._base_env()
        self._init_config(env)
        for action in ("status", "quality"):
            p = subprocess.run(
                [BASH, str(ROOT / "install.sh"), f"--action={action}", "--json"],
                env=env, capture_output=True, text=True, timeout=30,
            )
            self.assertEqual(p.returncode, 0, p.stderr)
            d = json.loads(p.stdout.strip().splitlines()[-1])
            self.assertEqual(d["status"], "success")
            wv = d["whitevpn"] if action == "status" else d["quality"]["whitevpn"]
            self.assertEqual(wv, {"active": False, "reasons": []})

        fx_ipt = self._write("ipt_live.txt", "-N WHITEVPN_DOCKER\n")
        fx_ipset = self._write("ipset_live.txt", "blocked_ips\n")
        env_on = dict(env, GOAMNEZIA_WHITEVPN_IPTABLES_FIXTURE=fx_ipt, GOAMNEZIA_WHITEVPN_IPSET_FIXTURE=fx_ipset)
        for args, path in (
            (["--action=status", "--json"], ("whitevpn",)),
            (["--action=status", "--brief=on", "--json"], ("whitevpn",)),
            (["--action=quality", "--json"], ("quality", "whitevpn")),
        ):
            p = subprocess.run(
                [BASH, str(ROOT / "install.sh")] + args,
                env=env_on, capture_output=True, text=True, timeout=30,
            )
            self.assertEqual(p.returncode, 0, p.stderr)
            d = json.loads(p.stdout.strip().splitlines()[-1])
            self.assertEqual(d["status"], "success")
            cur = d
            for k in path:
                cur = cur[k]
            self.assertEqual(cur, {"active": True, "reasons": ["iptables", "ipset"]})

    def test_panel_payloads_whitelist_whitevpn(self):
        def call_overview(status_res):
            saved = server.run_action
            server.run_action = lambda action, params=None, who="panel", **kw: (
                status_res if action == "status" else {"status": "success", "users": []}
            )
            try:
                return server.overview_payload("tester")
            finally:
                server.run_action = saved

        o = call_overview({
            "status": "success", "mode": "lite", "profiles": [],
            "whitevpn": {"active": True, "reasons": ["iptables", "bogus", 123, "unbound"], "extra": "x"},
        })
        self.assertEqual(o["whitevpn"], {"active": True, "reasons": ["iptables", "unbound"]})
        self.assertEqual(
            call_overview({"status": "success", "mode": "lite", "profiles": [], "whitevpn": {"active": False, "reasons": []}})["whitevpn"],
            {"active": False, "reasons": []},
        )
        for bad in (None, "yes", {"active": "true", "reasons": []}, {"reasons": ["nft"]}):
            self.assertIsNone(call_overview({"status": "success", "mode": "lite", "profiles": [], "whitevpn": bad})["whitevpn"])

        saved = server.run_action
        server.run_action = lambda action, params=None, who="panel", **kw: {
            "status": "success",
            "quality": {"docker": True, "whitevpn": {"active": True, "reasons": ["nft", "bad"]}},
        }
        try:
            q = server.quality_payload("tester")
        finally:
            server.run_action = saved
        self.assertEqual(q["quality"]["whitevpn"], {"active": True, "reasons": ["nft"]})

    def test_ru_en_warning_strings_and_ui_hooks(self):
        ru_menu = (ROOT / "lib" / "lang" / "ru.d" / "menu.sh").read_text(encoding="utf-8")
        en_menu = (ROOT / "lib" / "lang" / "en.d" / "menu.sh").read_text(encoding="utf-8")
        app_js = (ROOT / "admin-web" / "static" / "app.js").read_text(encoding="utf-8")
        self.assertIn(
            'I18N[warn_whitevpn_active]="На сервере активен WhiteVPN (режим белого списка): запрещённые в РФ сайты через этот VPN блокируются (управление: blockme)"',
            ru_menu,
        )
        self.assertIn('I18N[warn_whitevpn_active]="WhiteVPN (allowlist mode) is active on this server:', en_menu)
        self.assertIn("ovAlWhitevpnT", app_js)
        self.assertIn("dgWhitevpnT", app_js)
        self.assertIn("o.whitevpn && o.whitevpn.active", app_js)
        self.assertIn("q.whitevpn && q.whitevpn.active", app_js)

        # Runtime check of _dash_whitevpn_warn and _diagnose_screen output (active vs inactive).
        env = self._base_env()
        self._init_config(env)
        fx_ipt = self._write("ipt_warn.txt", "-N WHITEVPN_DOCKER\n")
        # Load install.sh functions without entering the interactive main loop.
        src = (ROOT / "install.sh").read_text(encoding="utf-8")
        src = src.replace('\nmain "$@"\n', "\n")
        loader = self.tmp / "install_funcs.sh"
        loader.write_text(
            src.replace('LIB_DIR="$SCRIPT_DIR/lib"', f'SCRIPT_DIR="{ROOT}"; LIB_DIR="{ROOT}/lib"', 1),
            encoding="utf-8",
        )
        script = (
            'source "$1"; '
            'load_language ru >/dev/null 2>&1; '
            '_dash_whitevpn_warn; echo "---DIAG---"; _diagnose_screen'
        )
        p_off = subprocess.run([BASH, "-c", script, "ui", str(loader)], env=env, capture_output=True, text=True, timeout=30)
        self.assertEqual(p_off.returncode, 0, p_off.stderr)
        self.assertNotIn("WhiteVPN", p_off.stdout + p_off.stderr)
        env_on = dict(env, GOAMNEZIA_WHITEVPN_IPTABLES_FIXTURE=fx_ipt)
        p_on = subprocess.run([BASH, "-c", script, "ui", str(loader)], env=env_on, capture_output=True, text=True, timeout=30)
        self.assertEqual(p_on.returncode, 0, p_on.stderr)
        combined_off = p_off.stdout + p_off.stderr
        combined_on = p_on.stdout + p_on.stderr
        self.assertIn("На сервере активен WhiteVPN", combined_on)
        self.assertIn("blockme", combined_on)
        # Non-fatal: WhiteVPN must not add any ✗ problem count compared to the inactive baseline.
        self.assertIn("Итог: проблем — 2", combined_off)
        self.assertIn("Итог: проблем — 2", combined_on)

    def test_logrotate_missing_in_core_deps_reports_warn_not_crit(self):
        p = subprocess.run(
            [
                BASH, "-c",
                'set -uo pipefail; source "$1/lib/common.sh"; source "$1/lib/deps.sh"; '
                'DEPS_TABLE=("core|logrotate|func:_deps_have_logrotate|logrotate|warn|deps_why_logrotate"); '
                '_deps_logrotate_bin() { return 1; }; '
                'check_deps_present; crc=$?; printf "%s\\n" "$crc"; deps_report_json core',
                "deps-lr", str(ROOT),
            ],
            capture_output=True, text=True, timeout=15,
        )
        self.assertEqual(p.returncode, 0, p.stderr)
        lines = p.stdout.strip().splitlines()
        self.assertEqual(lines[0], "0", "missing warn dep must not block check_deps_present")
        d = json.loads(lines[1])
        self.assertTrue(d["ok"])
        self.assertEqual(d["warn"], 1)
        self.assertEqual(d["missing"], [{"name": "logrotate", "pkg": "logrotate", "severity": "warn"}])

        # A missing crit dep must still make check_deps_present return non-zero.
        p_crit = subprocess.run(
            [
                BASH, "-c",
                'set -uo pipefail; source "$1/lib/common.sh"; source "$1/lib/deps.sh"; '
                'DEPS_TABLE=("core|logrotate|func:_deps_have_logrotate|logrotate|crit|deps_why_logrotate"); '
                '_deps_logrotate_bin() { return 1; }; '
                'check_deps_present',
                "deps-crit", str(ROOT),
            ],
            capture_output=True, text=True, timeout=15,
        )
        self.assertEqual(p_crit.returncode, 1)

        p2 = subprocess.run(
            [
                BASH, "-c",
                'set -uo pipefail; source "$1/lib/common.sh"; source "$1/lib/deps.sh"; '
                'DEPS_TABLE=("core|logrotate|func:_deps_have_logrotate|logrotate|warn|deps_why_logrotate"); '
                '_deps_logrotate_bin() { printf "/usr/sbin/logrotate\\n"; }; '
                'check_deps_present && deps_report_json core',
                "deps-lr-ok", str(ROOT),
            ],
            capture_output=True, text=True, timeout=15,
        )
        self.assertEqual(p2.returncode, 0, p2.stderr)
        d2 = json.loads(p2.stdout.strip())
        self.assertTrue(d2["ok"])
        self.assertEqual(d2["missing"], [])

    def test_ops_check_m_logrotate_without_binary_keeps_budget_check(self):
        spec = importlib.util.spec_from_file_location("ga_ops_check_test", str(ROOT / "tests" / "live" / "remote" / "ops_check.py"))
        ops = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(ops)  # type: ignore[union-attr]
        events = []
        orig_emit, orig_which, orig_exists = ops.emit, ops.shutil.which, os.path.isfile
        orig_prop, orig_sh, orig_bridge, orig_glob = ops.prop, ops.sh, ops.bridge, ops.glob.glob
        try:
            ops.emit = lambda check, ok, evidence="", skip=False: events.append((check, ok, evidence))
            ops.shutil.which = lambda name: None
            os.path.isfile = lambda path: False
            ops.prop = lambda unit, *names: {"LoadState": "not-found", "ActiveState": "inactive"}
            ops.glob.glob = lambda pat: []
            ops.sh = lambda cmd, **kw: (0, "Archived and active journals take up 10.0M in the file system.", "")
            ops.bridge = lambda action, *a, **kw: {"status": "success", "areas": []}
            ops.m_logrotate()
        finally:
            ops.emit, ops.shutil.which, os.path.isfile = orig_emit, orig_which, orig_exists
            ops.prop, ops.sh, ops.bridge, ops.glob.glob = orig_prop, orig_sh, orig_bridge, orig_glob
        names = {name: ok for name, ok, _ in events}
        self.assertFalse(names["logrotate -d: configs valid"])
        self.assertTrue(names["hourly rotation unit"])
        self.assertIn("log budget and journald limits", names)


if __name__ == "__main__":
    unittest.main()
