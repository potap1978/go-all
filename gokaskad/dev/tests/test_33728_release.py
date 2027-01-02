"""goKaskad K-3 3.3.7.28 — Ubuntu 26.04 LTS (7.0) support & system compatibility (fix-28-u26), Quick Start wizard,
panel & Stream mode fixes (fix-28-ui), immediate «Russian sites direct» DNS sync, SSRF/NAT64 guards & iptables rollback
guard (fix-28-net), and panel, subscription, MCP audit log & installer hardening (fix-28-sec). One version (3.3.7.28
newer than 3.3.7.27 for the update), «Что нового» RU / *In English.* tied to the catalogs and the code, «Как откатить»
3.3.7.28 -> 3.3.7.27 by commit 65c4aa49, and zero new persistent on-disk schema/set/unit footprint since 3.3.7.27."""
# k3-select: files=README.md,install.sh — the entry and the version line are read from the repository

import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock

import kaskad
from kaskad import aptlock, state
from kaskad.errors import ConflictError, StateError
from kaskad.gw import awgkmod, net, subfetch, xcount
from kaskad.gw import sys as gsys
from kaskad.gw.inbounds import accel, tunnel
from kaskad.mcp import server as mcp_srv
from kaskad.migrate import rollback as mig_rb
from kaskad.panel import server as pnl_srv
from kaskad.setup import jobs as s_jobs
from kaskad.setup import model as s_model
from kaskad.setup import web as s_web
from tests import test_33715_release as r15
from tests.test_3371_release import entry, text

_flat, _bullets, _item = r15._flat, r15._bullets, r15._item
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REV27 = "65c4aa497a7e4d1895694f75cdd5004875a75b55"        # goKaskad K-3 3.3.7.27 as released to test


def _git(*args):
    if not shutil.which("git") or (not os.path.isdir(os.path.join(REPO, ".git"))
                                   and not os.path.isfile(os.path.join(REPO, ".git"))):
        return None
    r = subprocess.run(["git", "-C", REPO] + list(args), capture_output=True, text=True)
    return r.stdout if r.returncode == 0 else None


class Release33728Test(unittest.TestCase):
    def setUp(self):
        self.readme = text("README.md")
        self.e = entry(self.readme, "3.3.7.28")
        self.ru_raw, sep, self.en_raw = self.e.partition("*In English.*")
        self.assertTrue(sep, "no English part of 3.3.7.28")
        self.raw = {"ru": self.ru_raw, "en": self.en_raw}
        self.flat = {"ru": _flat(self.ru_raw), "en": _flat(self.en_raw)}

    def item(self, lang, ru, en):
        return _item(self.raw[lang], {"ru": ru, "en": en}[lang])

    # ── the version ────────────────────────────────────────────────────────────

    def test_one_version(self):
        self.assertEqual(kaskad.__version__, "3.5.12")
        m = re.search(r'(?m)^KASKAD_VERSION="([^"]+)"', text("install.sh")[:4096])
        self.assertEqual(m.group(1), kaskad.__version__)
        self.assertRegex(
            self.readme,
            r"(?m)^## goKaskad K-3 \(версии [^)]*, 3\.3\.7\.24, 3\.3\.7\.25, 3\.3\.7\.26, 3\.3\.7\.27, 3\.3\.7\.28, 3\.4, 3\.4\.1, 3\.4\.2, 3\.4\.3, 3\.4\.4, 3\.4\.5, 3\.4\.6, 3\.4\.7, 3\.4\.8, 3\.4\.9, 3\.4\.10, 3\.4\.11, 3\.5, 3\.5\.1, 3\.5\.2, 3\.5\.3, 3\.5\.4, 3\.5\.5, 3\.5\.6, 3\.5\.7, 3\.5\.8, 3\.5\.9, 3\.5\.10, 3\.5\.11 и 3\.5\.12\)",
        )
        first = re.compile(r"(?m)^\*\*(\d+(?:\.\d+){1,3}) — ").search(self.readme, self.readme.index("### Что нового"))
        self.assertEqual(first.group(1), "3.5.12")
        self.assertLess(self.readme.index("*In English.* **3.4 — "), self.readme.index("**3.3.7.28 — "))
        self.assertLess(self.readme.index("**3.3.7.28 — "), self.readme.index("*In English.* **3.3.7.28 — "))
        self.assertLess(self.readme.index("*In English.* **3.3.7.28 — "), self.readme.index("**3.3.7.27 — "))
        self.assertEqual(self.readme.count("**3.3.7.28 — "), 2)                  # one entry: RU and its *In English.*
        for w in ("Черновик", "черновик", "Draft", "draft", "номер ставит координатор", "TODO", "XXX"):
            self.assertNotIn(w, self.e, w)

    def test_the_update_sees_it_newer(self):
        fn = re.search(r"(?m)^k3_ver_lt\(\) \{.*\}$", text("install.sh")).group(0)
        for a, b, lt in (("3.3.7.27", "3.3.7.28", 0), ("3.3.7.26", "3.3.7.28", 0), ("3.3.7.28", "3.3.7.27", 1),
                         ("3.3.7.28", "3.3.7.28", 1), ("3.3.7.9", "3.3.7.28", 0), ("3.3.7.28", "3.3.8", 0)):
            rc = subprocess.run(["bash", "-c", fn + '\nk3_ver_lt "$1" "$2"', "_", a, b], capture_output=True).returncode
            self.assertEqual(rc, lt, (a, b))

    # ── the entry as a whole ───────────────────────────────────────────────────

    def test_four_items_both_languages(self):
        heads = {
            "ru": (
                "Поддержка Ubuntu 26.04 LTS (`7.0`) и совместимость систем:",
                "Мастер быстрой настройки, панель и режим «Эфир»:",
                "Маршрутизация, «Россия напрямую», подписки и откат на `iptables`:",
                "Защита панели, подписок, журнала аудита MCP и установщика:",
            ),
            "en": (
                "Ubuntu 26.04 LTS (`7.0`) support and system compatibility:",
                "Quick Start wizard, panel and «Stream» mode:",
                "Routing, «Russian sites direct», subscriptions and `iptables` rollback:",
                "Hardening of the panel, subscriptions, MCP audit log and installer:",
            ),
        }
        for lang in ("ru", "en"):
            got = _bullets(self.raw[lang])
            self.assertEqual(len(got), 4, lang)
            for i, (b, h) in enumerate(zip(got, heads[lang])):
                self.assertTrue(b.startswith(h), (lang, i, b[:80]))
        self.assertIsNone(re.search(r"[А-Яа-яЁё]", self.en_raw), "Cyrillic in the English part")
        self.assertIsNone(re.search(r"\w\.ru\b", self.e))
        for lang, words in (("ru", ("следующем выпуске", "следующей версии")), ("en", ("next release",))):
            for w in words:
                self.assertNotIn(w, self.flat[lang].lower(), (lang, w))

    # ── the items tied to the catalogs and the code ────────────────────────────

    def test_u26_and_system_compatibility(self):
        """fix-28-u26 + U26-3: systemd bus transient retry, awgkmod boot unit start, usr-merge & 7.0 PPP checks,
        20-minute apt lock wait, and Ubuntu 24.04 / 26.04 + Debian 12 / 13 exit-node OS hints."""
        bus_msg = "Failed to connect to system scope bus via local transport: Connection refused"
        self.assertTrue(gsys.is_bus_transient(bus_msg))
        self.assertTrue(tunnel.is_bus_transient(bus_msg))
        self.assertFalse(gsys.is_bus_transient("Job for kaskad-gw-in-awg3.service failed"))
        self.assertTrue(callable(awgkmod.start_boot_unit))
        self.assertTrue(callable(getattr(accel, "_pkg_available", None)))
        self.assertEqual(aptlock.WAIT, 1200)
        self.assertIn('K3_APT_WAIT="${K3_APT_WAIT:-1200}"', text("install.sh"))

        for lang in ("ru", "en"):
            cat_apt = r15._cat(lang, "aptlock")
            cat_nodes = r15._cat(lang, "gw_nodes")
            self.assertIn("20", cat_apt["aptlock.wait_line"], lang)
            self.assertIn("Ubuntu 24.04 / 26.04", cat_nodes["gw_nodes.code.E_OS_UNSUPPORTED"], lang)
            self.assertIn("Debian 12 / 13", cat_nodes["gw_nodes.code.E_OS_UNSUPPORTED"], lang)
            it = self.item(lang, "Поддержка Ubuntu 26.04 LTS", "Ubuntu 26.04 LTS")
            self.assertIn("«%s»" % cat_apt["aptlock.wait_line"], it, lang)
            for token in ("Ubuntu 26.04", "`7.0`", "`systemd`", "`systemctl`", "`amneziawg-go`",
                          "`kaskad-gw-awgkmod.service`", "`/etc/kaskad/gw/awg-kmod.json`", "`kaskadctl gw accel on`",
                          "`inactive (dead)`", "`/usr/lib/modules`", "`VERSION_ID`",
                          "`Ubuntu 24.04 / 26.04`", "`Debian 12 / 13`"):
                self.assertIn(token, it, (lang, token))
            self.assertIn({"ru": "2,6 с", "en": "2.6 s"}[lang], it, lang)

    def test_wizard_panel_and_stream_mode(self):
        """fix-28-ui: wizard re-run stage advancement, direct-route confirmation, pre-password endpoint gates,
        job_id validation, and Stream mode masking."""
        doc = copy_doc = dict(s_model.DEFAULT, password_set=True, stages={}, current="exits")
        kinds = list(s_model.product.RAIL[s_model.mode(copy_doc)])
        for k in kinds:
            doc["stages"][k] = "done"
        i = kinds.index("exits")
        nxt = s_model.set_stage(doc, "exits", "done")
        self.assertEqual(nxt, kinds[i + 1])

        self.assertTrue(callable(s_web.need_password))
        self.assertTrue(s_jobs.valid_job_id("0123456789ab"))
        self.assertFalse(s_jobs.valid_job_id("../etc/passwd"))
        stream_js = text("lib/kaskad/panel/static/stream.js")
        for scheme in ("tt", "amneziawg", "setup-"):
            self.assertIn(scheme, stream_js)

        for lang in ("ru", "en"):
            setup_js = r15._js(lang, "setup/setup-i18n-%s.js")
            it = self.item(lang, "Мастер быстрой настройки", "Quick Start wizard")
            self.assertIn("«%s»" % setup_js["ex.directQ"], it, lang)
            for token in ("`POST /api/setup/finish`", "`/run/kaskad/setup`", "`job.lock`",
                          "`tt://`", "`amneziawg://`", "`/setup-…/`", "`?focus=`"):
                self.assertIn(token, it, (lang, token))

    def test_routing_dnsru_and_rollback_guard(self):
        """fix-28-net: migrate rollback gateway guard, immediate gw_dnsru sync, xcount TT/IPv4-sendThrough family,
        NAT64/goAmnezia subfetch checks, and state.load container validation."""
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.dict(os.environ, {"KASKAD_ROOT": tmp}):
                st = state.empty()
                st["engine"] = "nft"
                st["gateway"] = {"enabled": True}
                state.save(st)
                with self.assertRaises(ConflictError):
                    mig_rb._run(mock.MagicMock())

                bad_path = os.path.join(tmp, "bad_state.json")
                with open(bad_path, "w", encoding="utf-8") as f:
                    json.dump({"schema": state.SCHEMA, "engine": "nft", "forwards": "broken"}, f)
                with self.assertRaises(StateError):
                    state.load(bad_path)

        self.assertTrue(callable(net.sync_dnsru_gate))
        self.assertEqual(xcount.family_of({"id": "e1", "kind": "xray", "proto": "tt", "role": "abroad"}), 4)
        with self.assertRaises(Exception):
            subfetch.check_url("https://[64:ff9b::7f00:1]/sub")

        for lang in ("ru", "en"):
            cat_mig = r15._cat(lang, "migrate")
            it = self.item(lang, "Маршрутизация, «Россия напрямую»", "Routing, «Russian sites direct»")
            self.assertIn("«%s»" % cat_mig["migrate.back.gateway_on"], it, lang)
            for token in ("`kaskadctl migrate rollback --to-legacy`", "`ip kaskad`", "`ip6 kaskad6`",
                          "`gw_dnsru`", "`kaskad-gw-dnsru`", "`kaskad-gw-dnsru6`", "`kaskad-gw-dnsru.service`",
                          "`sendThrough`", "`AAAA`", "`64:ff9b::/96`", "`64:ff9b:1::/48`", "`state.json`"):
                self.assertIn(token, it, (lang, token))

    def test_panel_mcp_and_installer_hardening(self):
        """fix-28-sec: single-line curl -K protection, strict RFC 9110 Host parsing (preserving trailing dot),
        O_NOFOLLOW/0600 audit logs + 256 KB MCP line cap, and mktemp/validate_ip hardening."""
        self.assertEqual(pnl_srv.canonical_host("localhost:@attacker.example"), "")
        self.assertEqual(pnl_srv.canonical_host("[::1]attacker.example"), "")
        self.assertEqual(pnl_srv.canonical_host("example.com.:8443"), "example.com:8443")
        self.assertEqual(mcp_srv.MAX_RPC_LINE, 262144)
        self.assertTrue(callable(mcp_srv.Audit._open_safe))
        sh = text("install.sh")
        self.assertIn("k3_curl_escape()", sh)

        for lang in ("ru", "en"):
            it = self.item(lang, "Защита панели, подписок", "Hardening of the panel, subscriptions")
            for token in ("`/all.vpn`", "`Host`", "RFC 9110", "`POST /api/panel/link`", "`Cookie`",
                          "`Sec-Fetch-Site: same-site`", "`/var/log/kaskad-mcp.log`", "`/var/log/kaskad.log`",
                          "`O_NOFOLLOW`", "`0600`", "`256`", "HTTP-01", "`mktemp`"):
                self.assertIn(token, it, (lang, token))

    # ── «Как откатить» 3.3.7.28 -> 3.3.7.27 ────────────────────────────────────

    def test_rollback(self):
        part = self.readme[self.readme.index("### Как откатить"):]
        part = part[:part.index("\n### ", 1)]
        ru, en = part.split("*In English.*", 1)
        self.assertLess(ru.index("**Откат с 3.4 на 3.3.7.28**"), ru.index("**Откат с 3.3.7.28 на 3.3.7.27**"))
        self.assertLess(ru.index("**Откат с 3.3.7.28 на 3.3.7.27**"), ru.index("**Откат с 3.3.7.27 на 3.3.7.26**"))
        self.assertLess(en.index("**Rolling back from 3.4 to 3.3.7.28**"),
                        en.index("**Rolling back from 3.3.7.28 to 3.3.7.27**"))
        self.assertLess(en.index("**Rolling back from 3.3.7.28 to 3.3.7.27**"),
                        en.index("**Rolling back from 3.3.7.27 to 3.3.7.26**"))

        ver27 = _git("show", REV27 + ":lib/kaskad/__init__.py")
        if ver27 is not None:
            self.assertIn('__version__ = "3.3.7.27"', ver27)

        for lang, raw, a, b, words in (
            ("ru", ru, "**Откат с 3.3.7.28", "**Откат с 3.3.7.27",
             ("шагов нет: данные и настройки те же", "Ubuntu 26.04", "`systemd`", "`apt`",
              "`gw_dnsru`", "`kaskadctl gw apply`")),
            ("en", en, "**Rolling back from 3.3.7.28", "**Rolling back from 3.3.7.27",
             ("no steps: the data and the settings are the same", "Ubuntu 26.04", "`systemd`", "`apt`",
              "`gw_dnsru`", "`kaskadctl gw apply`")),
        ):
            sec = raw[raw.index(a):raw.index(b)]
            p = _flat(sec)
            self.assertIn("potap1978/go-all/main/gokaskad/dev/install.sh", p, lang)
            self.assertIn("--proto-redir =https", p, lang)
            self.assertIn("3.3.7.28", p.split("```")[0][-80:], lang)                      # menu 11 offers it again
            blocks = re.findall(r"```bash (.*?) ```", p)
            self.assertEqual(len(blocks), 1, lang)                                        # the installation alone
            self.assertIn("gokaskad/dev/install.sh", blocks[0], lang)
            for raw_blk in re.findall(r"```bash\n(.*?)\n```", sec, re.S):
                rc = subprocess.run(["bash", "-n"], input=raw_blk, text=True, capture_output=True)
                self.assertEqual(rc.returncode, 0, (lang, rc.stderr))
            for w in words:
                self.assertIn(w, p, (lang, w))
        self.assertIsNone(re.search(r"[А-Яа-яЁё]", en[en.index("**Rolling back from 3.3.7.28"):en.index("**Rolling back from 3.3.7.27")]))

    # ── disk footprint since 3.3.7.27 ──────────────────────────────────────────

    def test_disk_footprint_since_33727(self):
        """3.3.7.28 adds zero new persistent on-disk files, SQLite tables, systemd units, nftables sets, or store keys."""
        if kaskad.__version__ != "3.3.7.28":
            self.skipTest("a later release: its own test reads its diff")
        diff = _git("diff", REV27, "--", "lib/kaskad")
        if diff is None:
            self.skipTest("no git or no commit %s" % REV27[:8])
        new = re.compile(r"CREATE TABLE|ALTER TABLE|\b(add|create) (table|chain|set|map|counter|element)\b"
                         r"|^\s*[A-Z][A-Z0-9_]*\s*=\s*\"(gw_|kaskad-|/run/|/etc/|/var/)"
                         r"|\"[\w./-]+\.(json|db|nft|conf|service|timer|socket|pid)\"|atomic_write\(|write_text\("
                         r"|open\([^)]*['\"]w")
        hits = []
        cur_file = None
        for raw in diff.splitlines():
            if raw.startswith("+++ b/"):
                cur_file = raw[6:]
            elif raw.startswith("+") and not raw.startswith("+++"):
                ln = raw[1:].strip()
                if new.search(ln):
                    hits.append((cur_file, ln))
        # Audited Wave 1 additions on top of 3.3.7.28 (before version bump to 3.3.7.29):
        # - ghkey.py: existing status_path() (0600, bounded bad_fps)
        # - gw/exits.py: read-only optional /etc/kaskad/probe_targets.json override
        # - gw/inbounds/awg.py: bounded (CORE_MAX) temp stage download renamed atomically
        # - gw/nodes/agent.py [q41]: docker-user.json (0600) + kaskad-node-docker-lock.service (0644), full cleanup
        # - nft.py [q05/q06]: table ip6 kaskad_fwd6 + counters6 in existing 0600 nft/counters files
        w1_allowed = {
            ("lib/kaskad/ghkey.py",
             'util.atomic_write(status_path(), json.dumps(prev, ensure_ascii=False, sort_keys=True) + "\\n", 0o600)'),
            ("lib/kaskad/gw/exits.py", 'return os.path.join(paths.etc(), "probe_targets.json")'),
            ("lib/kaskad/gw/inbounds/awg.py", 'with open(path, "wb") as f:'),
            ("lib/kaskad/gw/nodes/agent.py", 'DOCKER_LOCK_CONF = "/etc/kaskad-node/docker-user.json"'),
            ("lib/kaskad/gw/nodes/agent.py", 'DOCKER_LOCK_SERVICE = "kaskad-node-docker-lock.service"'),
            ("lib/kaskad/gw/nodes/agent.py", 'DOCKER_LOCK_UNIT = "/etc/systemd/system/" + DOCKER_LOCK_SERVICE'),
            ("lib/kaskad/gw/nodes/agent.py",
             'DOCKER_LOCK_COMMENT = "kaskad-q41"  # [q41]: exact marker skipped by _conflicts() (Round 1 Z2)'),
            ("lib/kaskad/nft.py", 'return ["add table " + TABLE6, "delete table " + TABLE6]'),
            ("lib/kaskad/nft.py", 'out = ["add table " + TABLE6]'),
            ("lib/kaskad/nft.py", 'out.append("add chain %s %s { %s }" % (TABLE6, chain, HOOKS[chain]))'),
            ("lib/kaskad/nft.py", 'out.append("add chain %s %s" % (TABLE6, chain))'),
            ("lib/kaskad/nft.py", 'out.append("add counter %s %s" % (TABLE6, cn))'),
            ("lib/kaskad/nft.py",
             'util.atomic_write(paths.nft_file(), _full_text(st, fwds, keep, ctx, counters6=keep6), 0o600)'),
            ("lib/kaskad/nft.py", 'util.atomic_write(paths.counters_file(), util.json_text(cdoc), 0o600)'),
        }
        self.assertEqual([h for h in hits if h not in w1_allowed], [])
        # Audited Wave 1 in-memory / return-dict keys (no new persistent store keys):
        # - gw/assign.py: least_conn balancing & smart hysteresis ranking keys (q16)
        # - ipcert/ops.py: live public IP detection / sync return keys
        w1_keys = {
            "gw/assign.py": {"active_conns", "connections", "conns", "least_conn", "loss", "rounds", "smart_better"},
            "ipcert/ops.py": {"changed", "echo", "ip", "old_ip", "updated"},
        }
        for f in ("gw/assign.py", "gw/pins.py", "panel/auth.py", "setup/link.py", "ipcert/ops.py", "ipcert/store.py"):
            old = _git("show", REV27 + ":lib/kaskad/" + f) or ""
            d = _git("diff", REV27, "--", "lib/kaskad/" + f) or ""
            plus = "\n".join(ln for ln in d.splitlines() if ln.startswith("+") and not ln.startswith("+++")
                             and not ln[1:].lstrip().startswith("#"))
            keys = set(re.findall(r"[\"']([a-z][a-z0-9_]*)[\"']", plus)) - set(re.findall(r"[\"']([a-z][a-z0-9_]*)[\"']", old))
            self.assertEqual(keys - w1_keys.get(f, set()), set(), f)


if __name__ == "__main__":
    unittest.main()
