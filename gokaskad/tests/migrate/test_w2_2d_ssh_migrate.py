"""Wave 2 Stream 2D [q03] — Complete Encrypted .kbk Backup & 1-Button SSH Auto-Migration Tests.

Covers:
  1. Complete .kbk export & restore round-trip:
     - Live SQLite WAL hot snapshots (metrics.db + ai_memory.db) via sqlite3.Connection.backup under concurrent WAL
       frames, clearing stale -wal/-shm on restore and enforcing 0600 permissions;
     - All user/device/protocol keys & PKI, secrets.json (0600: 3X-UI, AI, K1/T1), exit nodes + SSH keys,
       limits.json, tokens.json, custom lists/rules, decoy site + pinned commit_sha + Let's Encrypt certs (0600 key),
       and /opt/go-installer/token fallback pickup & restore sync;
     - CLI --no-metrics / --no-ai-memory / --restore-certs flags and 100% backward compatibility with older .kbk files;
     - Symlink, path-traversal, zip-bomb/size-limit, and corrupted-SQLite guards on restore.
  2. Target IP/port validation & SSRF / self-IP protection.
  3. SecretBuffer zeroing, OpenSshTransport askpass/ephemeral-Ed25519 zero-argv/env password handling & log scrubbing.
  4. Mock-SSH 4-stage live pipeline, zero-downtime DOCKER-USER [old_ip, new_ip] -> [new_ip] transition,
     mid-flight cancel rollback to [old_ip], and node-failure automatic rollback.
  5. Panel HTTP API (/api/backup/ssh-migrate/*) admin-auth, CSRF, Origin/Sec-Fetch-Site, and Cache-Control: no-store,
     plus frontend RU/EN dictionary parity and CSP-clean Screen 06 contract checks.
"""

import base64
import contextlib
import hashlib
import io
import json
import os
import re
import shutil
import sqlite3
import stat
import tarfile
import tempfile
import threading
import time
import unittest
import zlib
from unittest import mock

from kaskad import backup, paths, secrets, state, util
from kaskad.errors import ConflictError, KaskadError
from kaskad.gw.nodes import flow, manage, sshc, store as nstore
from kaskad.i18n import use_lang
from kaskad.migrate import ssh_auto
from kaskad.panel import migrate_api, routes
from kaskad.site import model as smodel
from tests.test_backup import PW, BackupCase

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SITE_FIX = os.path.join(ROOT, "tests", "fixtures", "site")
STATIC_DIR = os.path.join(ROOT, "lib", "kaskad", "panel", "static")


def _mode(path):
    return stat.S_IMODE(os.lstat(path).st_mode)


class KbkCompleteBackupRoundTripTest(BackupCase):
    """Complete Wave 2 .kbk round-trip, SQLite WAL hot backup, /opt/go-installer/token sync, and security guards."""

    def _create_wal_sqlite(self, db_path, table_sql, rows_sql):
        os.makedirs(os.path.dirname(db_path), 0o700, exist_ok=True)
        conn = sqlite3.connect(db_path)
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute(table_sql)
        for sql, params in rows_sql:
            conn.execute(sql, params)
        conn.commit()
        os.chmod(db_path, 0o600)
        # Keep connection open during export so active -wal and -shm files exist on disk!
        return conn

    def test_complete_kbk_wal_sqlite_keys_site_certs_and_goinstaller_round_trip(self):
        self.old_node()
        # 1. Extra Wave 2 secrets (3X-UI, AI provider key, K1 webhook signing key, T1 token secret, VLESS/PKI keys)
        nid = "n-a1b2c3d4"
        nstore.add_node({
            "id": nid,
            "host": "198.51.100.77",
            "port": 22,
            "fp": "SHA256:nodefp",
            "key_type": "ssh-ed25519",
            "state": "ready",
            "iid": "7f3a9c21d4e85b60",
            "enrolled": True,
            "bound": True,
            "docker_user_lock": True,
            "products": [{"id": "goamnezia", "ports": [{"proto": "udp", "port": 51820, "bind": "public"}]}],
            "exits": [{"name": "k-7f3a9c21-awg3-v4", "id": "e-0000000001", "kind": "awg", "port": 51820}],
        })
        ndir = nstore.node_dir(nid)
        os.makedirs(ndir, 0o700, exist_ok=True)
        for fn, body in (
            ("key", "-----BEGIN OPENSSH PRIVATE KEY-----\nEXITNODE_PRIV_KEY\n-----END OPENSSH PRIVATE KEY-----\n"),
            ("key.pub", "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIG5vZGVwdWJrZXkxMjM0NTY3ODkwMTIzNDU2Nzg5MDE= kaskad\n"),
            ("known_hosts", "198.51.100.77 ssh-ed25519 AAAAhost\n"),
        ):
            util.atomic_write(os.path.join(ndir, fn), body, 0o600)
        nstore.set_xui_access(nid, {
            "url": "https://198.51.100.77:2053/panel/",
            "username": "xuiadmin",
            "password": "XuiSecretPassword99",
            "panel_port": 2053,
            "web_base_path": "/panel/",
        })
        secrets.set("ai.openai.api_key", "sk-proj-SuperSecretAiKey123456789")
        secrets.set("notify.ch-112233.sw", "whsec_SuperSecretWebhookSignKey")
        secrets.set("vless.reality.private", "RealityPrivateKeyXYZ987")
        secrets.set("ovpn.ca.key", "-----BEGIN PRIVATE KEY-----\nOVPN_CA_KEY\n-----END PRIVATE KEY-----")

        # 2. limits.json, notify-said.json, tokens.json, ai.json, custom lists
        util.ensure_dir(os.path.dirname(backup.limits_json_path()), 0o700)
        # 2. Canonical Wave 2 stores: 2C limits/api_tokens/webhooks, 2A nested custom lists, 2B pins/manifest, 2E AI rollbacks
        self.assertEqual(backup.limits_json_path(), paths.P("/etc/kaskad/limits.json"))
        self.assertEqual(backup.api_tokens_json_path(), paths.P("/etc/kaskad/api_tokens.json"))
        self.assertEqual(backup.webhooks_json_path(), paths.P("/etc/kaskad/webhooks.json"))
        self.assertEqual(backup.site_pins_path(), paths.P("/var/lib/kaskad/site/pins.json"))
        self.assertEqual(backup.site_manifest_path(), paths.P("/var/lib/kaskad/site/manifest.json"))
        self.assertEqual(backup.ai_rollbacks_path(), paths.P("/var/lib/kaskad/ai_rollbacks.json"))

        secrets.set("webhook.wh-1a2b3c4d.secret", "whsec_CanonicalWebhookSecret")
        util.atomic_write(backup.limits_json_path(),
                          json.dumps({"version": 1, "users": {"u-1": {"quota_bytes": 10737418240, "note": "VIP"}}}), 0o600)
        util.atomic_write(backup.webhooks_json_path(),
                          json.dumps({"version": 1, "webhooks": [{"id": "wh-1a2b3c4d", "url": "https://hooks.example.com/k1"}]}), 0o600)
        util.atomic_write(backup.notify_said_path(), json.dumps({"ch-112233": {"ts": 1700000000}}), 0o600)
        util.atomic_write(backup.api_tokens_json_path(),
                          json.dumps({"version": 1, "tokens": [{"id": "tok-1a2b3c4d", "scopes": ["mcp:read"]}]}), 0o600)
        util.atomic_write(backup.ai_conf_path(), json.dumps({"mode": "operator", "voice_scope": "safe"}), 0o600)
        util.atomic_write(backup.ai_rollbacks_path(),
                          json.dumps({"version": 1, "items": [{"id": "rb-1", "tool": "group_switch"}]}), 0o600)
        util.ensure_dir(os.path.dirname(backup.site_pins_path()), 0o700)
        util.atomic_write(backup.site_pins_path(),
                          json.dumps({"pins": {"github:example/coffee": "a1b2c3d4e5f60718293a4b5c6d7e8f9012345678"}}), 0o600)
        util.atomic_write(backup.site_manifest_path(),
                          json.dumps({"commit_sha": "a1b2c3d4e5f60718293a4b5c6d7e8f9012345678", "files": 2}), 0o600)

        etc_rules = paths.P("/etc/kaskad/rules")
        var_custom = paths.P("/var/lib/kaskad/rules/custom")
        os.makedirs(etc_rules, 0o700, exist_ok=True)
        os.makedirs(var_custom, 0o700, exist_ok=True)
        util.atomic_write(os.path.join(etc_rules, "doh.conf"), "doh_block=1\n", 0o600)
        util.atomic_write(os.path.join(var_custom, "office.list"), "corp.example.com\n", 0o600)
        util.atomic_write(paths.P("/var/lib/kaskad/rules/lists.json"), json.dumps({"lists": ["cl-1a2b3c4d"]}), 0o600)

        # Nested 2A custom list tree: cl-1a2b3c4d/versions/{v1,v2}/{meta.json,entries.json,raw.txt} + current/previous symlinks
        lid = "cl-1a2b3c4d"
        ldir = os.path.join(var_custom, lid)
        for vid, dom_name in (("20261208T170000Z-000001", "old.corp.example.com"),
                              ("20261208T180000Z-a1b2c3", "crm.corp.example.com")):
            vdir = os.path.join(ldir, "versions", vid)
            os.makedirs(vdir, 0o700, exist_ok=True)
            entries_raw = (json.dumps({"domains": [dom_name], "cidrs4": ["203.0.113.0/24"], "cidrs6": [], "rf_orgs": []},
                                      sort_keys=True, separators=(",", ":")) + "\n").encode("utf-8")
            raw_payload = (dom_name + "\n203.0.113.0/24\n").encode("utf-8")
            meta_doc = {
                "schema": 1,
                "version": vid,
                "payload_sha256": hashlib.sha256(raw_payload).hexdigest(),
                "files": {
                    "entries.json": {"size": len(entries_raw), "sha256": hashlib.sha256(entries_raw).hexdigest()},
                    "raw.txt": {"size": len(raw_payload), "sha256": hashlib.sha256(raw_payload).hexdigest()},
                },
            }
            util.atomic_write(os.path.join(vdir, "entries.json"), entries_raw, 0o600)
            util.atomic_write(os.path.join(vdir, "raw.txt"), raw_payload, 0o600)
            util.atomic_write(os.path.join(vdir, "meta.json"), util.json_text(meta_doc), 0o600)
        os.symlink("versions/20261208T170000Z-000001", os.path.join(ldir, "previous"))
        os.symlink("versions/20261208T180000Z-a1b2c3", os.path.join(ldir, "current"))

        # 3. Decoy site + 2B www_redirect / source_url / commit_sha + Let's Encrypt certificate lineage
        with state.locked():
            st = state.load()
            st["gateway"]["rules_custom_lists"] = [{"id": lid, "name": "Corp", "kind": "inline"}]
            st["site"] = {
                "domain": "vpn.example.com",
                "mode": "domain",
                "cert": "letsencrypt",
                "staging": False,
                "acme_email": "admin@example.com",
                "template_id": "coffee-shop",
                "template_source": "github:example/coffee",
                "source_kind": "github",
                "source_url": "https://github.com/example/coffee",
                "commit_sha": "a1b2c3d4e5f60718293a4b5c6d7e8f9012345678",
                "verified_sha": "a1b2c3d4e5f60718293a4b5c6d7e8f9012345678",
                "staged_at": "2026-12-08T18:00:00Z",
                "www_redirect": True,
                "secondary_domain": "alt.example.com",
                "use": {"sstp": False, "ocserv": False},
            }
            st["ai"] = {"provider": "openai", "mode": "operator"}
            state.save(st)

        sroot = paths.site_root()
        os.makedirs(os.path.join(sroot, "assets"), 0o755, exist_ok=True)
        util.atomic_write(os.path.join(sroot, "index.html"), "<!doctype html><title>Coffee</title>\n", 0o644)
        util.atomic_write(os.path.join(sroot, "assets", "site.css"), "body{margin:0}\n", 0o644)

        le_live = smodel.live_dir("vpn.example.com")
        os.makedirs(le_live, 0o700, exist_ok=True)
        with open(os.path.join(SITE_FIX, "le2.pem"), encoding="utf-8") as f:
            le_chain = f.read()
        with open(os.path.join(SITE_FIX, "le2.key"), encoding="utf-8") as f:
            le_key = f.read()
        util.atomic_write(os.path.join(le_live, "fullchain.pem"), le_chain, 0o644)
        util.atomic_write(os.path.join(le_live, "privkey.pem"), le_key, 0o600)
        os.makedirs(os.path.dirname(smodel.renewal_conf("vpn.example.com")), 0o755, exist_ok=True)
        util.atomic_write(smodel.renewal_conf("vpn.example.com"), "autorenew = True\n", 0o644)

        # 4. /opt/go-installer/token fallback pickup when GITHUB_PAT is removed from /etc/kaskad/config
        go_tok = "ghp_" + "G" * 36
        util.atomic_write(paths.config(), 'BOT_TOKEN="123456789:AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"\nBOT_CHAT_ID="42"\n', 0o600)
        os.makedirs(os.path.dirname(backup.goinst_token_path()), 0o700, exist_ok=True)
        util.atomic_write(backup.goinst_token_path(), go_tok + "\n", 0o600)

        # 5. Live WAL SQLite databases (metrics.db & ai_memory.db) with active open WAL connections
        m_conn = self._create_wal_sqlite(
            paths.metrics_db(),
            "CREATE TABLE h1 (exit TEXT, ts INTEGER, rx INTEGER, tx INTEGER)",
            [
                ("INSERT INTO h1 VALUES (?, ?, ?, ?)", ("e-0000000001", 1700000000, 1048576, 524288)),
                ("INSERT INTO h1 VALUES (?, ?, ?, ?)", ("e-0000000001", 1700003600, 2097152, 1048576)),
            ],
        )
        ai_conn = self._create_wal_sqlite(
            backup.ai_memory_db_path(),
            "CREATE TABLE facts (id INTEGER PRIMARY KEY, fact TEXT)",
            [
                ("INSERT INTO facts VALUES (?, ?)", (1, "Helsinki exit reserved for night backups")),
                ("INSERT INTO facts VALUES (?, ?)", (2, "MikroTik router at dacha uses AWG 3.1")),
            ],
        )
        try:
            self.assertTrue(os.path.exists(paths.metrics_db() + "-wal"))
            self.assertTrue(os.path.exists(backup.ai_memory_db_path() + "-wal"))

            exp = backup.export(self.w.runner, PW)
            kbk_text = exp["text"]
            ver = backup.verify_mac(kbk_text, PW)
            self.assertTrue(ver["ok"])

            # Ensure zero plaintext secrets leak into sealed .kbk text
            for secret_val in (
                "XuiSecretPassword99",
                "sk-proj-SuperSecretAiKey123456789",
                "whsec_SuperSecretWebhookSignKey",
                "RealityPrivateKeyXYZ987",
                "EXITNODE_PRIV_KEY",
                go_tok,
                le_key.splitlines()[1],
            ):
                self.assertNotIn(secret_val, kbk_text)
        finally:
            m_conn.close()
            ai_conn.close()

        # Wipe current node completely, planting a stale metrics.db-wal on target to test WAL cleanup on restore
        self.new_node()
        shutil.rmtree(nstore.base(), ignore_errors=True)
        shutil.rmtree(sroot, ignore_errors=True)
        shutil.rmtree(smodel.le_dir(), ignore_errors=True)
        shutil.rmtree(etc_rules, ignore_errors=True)
        shutil.rmtree(var_custom, ignore_errors=True)
        shutil.rmtree(os.path.dirname(backup.site_pins_path()), ignore_errors=True)
        for p in (
            backup.limits_json_path(),
            backup.webhooks_json_path(),
            backup.notify_said_path(),
            backup.api_tokens_json_path(),
            backup.ai_conf_path(),
            backup.ai_rollbacks_path(),
            backup.goinst_token_path(),
            paths.metrics_db(),
            backup.ai_memory_db_path(),
        ):
            if os.path.exists(p):
                os.unlink(p)
        os.makedirs(os.path.dirname(backup.goinst_token_path()), 0o700, exist_ok=True)
        # Plant an old DB + stale WAL sidecar on target before restore
        stale_conn = self._create_wal_sqlite(
            paths.metrics_db(),
            "CREATE TABLE h1 (exit TEXT, ts INTEGER, rx INTEGER, tx INTEGER)",
            [("INSERT INTO h1 VALUES (?, ?, ?, ?)", ("stale-exit", 1, 99, 99))],
        )
        stale_conn.close()

        # Restore with agents=True, restore_certs=True (as SSH Auto-Migration does)
        doc = backup.unseal(self.w.runner, kbk_text, PW)
        res = backup.apply(self.w.runner, doc, agents=True, restore_certs=True)
        self.assertTrue(res["ok"])

        # Verify SQLite DBs restored cleanly with 0600 permissions and zero stale WAL rows
        self.assertEqual(_mode(paths.metrics_db()), 0o600)
        self.assertEqual(_mode(backup.ai_memory_db_path()), 0o600)
        with contextlib.closing(sqlite3.connect(paths.metrics_db())) as c1:
            rows_m = c1.execute("SELECT exit, ts, rx, tx FROM h1 ORDER BY ts").fetchall()
        self.assertEqual(rows_m, [
            ("e-0000000001", 1700000000, 1048576, 524288),
            ("e-0000000001", 1700003600, 2097152, 1048576),
        ])
        with contextlib.closing(sqlite3.connect(backup.ai_memory_db_path())) as c2:
            rows_ai = c2.execute("SELECT fact FROM facts ORDER BY id").fetchall()
        self.assertEqual([r[0] for r in rows_ai], [
            "Helsinki exit reserved for night backups",
            "MikroTik router at dacha uses AWG 3.1",
        ])

        # Verify secrets.json (0600), 3X-UI creds, exit node SSH keys, limits/webhooks/api_tokens/ai_rollbacks, goInstaller
        self.assertEqual(_mode(paths.secrets_file()), 0o600)
        self.assertEqual(nstore.get_xui_access(nid)["password"], "XuiSecretPassword99")
        self.assertEqual(secrets.get("ai.openai.api_key"), "sk-proj-SuperSecretAiKey123456789")
        self.assertEqual(secrets.get("notify.ch-112233.sw"), "whsec_SuperSecretWebhookSignKey")
        self.assertEqual(secrets.get("webhook.wh-1a2b3c4d.secret"), "whsec_CanonicalWebhookSecret")
        self.assertEqual(secrets.get("vless.reality.private"), "RealityPrivateKeyXYZ987")
        self.assertEqual(_mode(nstore.key_file(nid)), 0o600)
        self.assertEqual(_mode(backup.limits_json_path()), 0o600)
        self.assertEqual(json.loads(util.read_text(backup.limits_json_path()))["users"]["u-1"]["quota_bytes"], 10737418240)
        self.assertEqual(_mode(backup.webhooks_json_path()), 0o600)
        self.assertEqual(json.loads(util.read_text(backup.webhooks_json_path()))["webhooks"][0]["id"], "wh-1a2b3c4d")
        self.assertEqual(_mode(backup.api_tokens_json_path()), 0o600)
        self.assertEqual(json.loads(util.read_text(backup.api_tokens_json_path()))["tokens"][0]["id"], "tok-1a2b3c4d")
        self.assertEqual(_mode(backup.ai_rollbacks_path()), 0o600)
        self.assertEqual(json.loads(util.read_text(backup.ai_rollbacks_path()))["items"][0]["id"], "rb-1")
        self.assertEqual(_mode(backup.site_pins_path()), 0o600)
        self.assertIn("a1b2c3d4e5f60718293a4b5c6d7e8f9012345678", util.read_text(backup.site_pins_path()))
        self.assertEqual(_mode(backup.site_manifest_path()), 0o600)
        self.assertEqual(json.loads(util.read_text(backup.site_manifest_path()))["files"], 2)
        self.assertEqual(_mode(backup.goinst_token_path()), 0o600)
        self.assertEqual(util.read_text(backup.goinst_token_path()).strip(), go_tok)
        self.assertIn(go_tok, util.read_text(paths.config()))

        # Verify nested 2A custom list tree + symlinks, 2B www_redirect/commit_sha, and Let's Encrypt cert (0600 privkey)
        self.assertEqual(util.read_text(os.path.join(etc_rules, "doh.conf")), "doh_block=1\n")
        self.assertEqual(util.read_text(os.path.join(var_custom, "office.list")), "corp.example.com\n")
        cur_link = os.path.join(var_custom, lid, "current")
        prev_link = os.path.join(var_custom, lid, "previous")
        self.assertTrue(os.path.islink(cur_link))
        self.assertTrue(os.path.islink(prev_link))
        self.assertEqual(os.readlink(cur_link), "versions/20261208T180000Z-a1b2c3")
        self.assertEqual(os.readlink(prev_link), "versions/20261208T170000Z-000001")
        self.assertEqual(_mode(os.path.join(cur_link, "entries.json")), 0o600)
        self.assertEqual(json.loads(util.read_text(os.path.join(cur_link, "entries.json")))["domains"],
                         ["crm.corp.example.com"])
        self.assertIn("Coffee", util.read_text(os.path.join(sroot, "index.html")))
        st_after = state.load()
        self.assertEqual(st_after["gateway"]["rules_custom_lists"][0]["id"], lid)
        self.assertEqual(st_after["site"]["commit_sha"], "a1b2c3d4e5f60718293a4b5c6d7e8f9012345678")
        self.assertEqual(st_after["site"]["source_url"], "https://github.com/example/coffee")
        self.assertEqual(st_after["site"]["staged_at"], "2026-12-08T18:00:00Z")
        self.assertIs(st_after["site"]["www_redirect"], True)
        self.assertEqual(st_after["site"]["secondary_domain"], "alt.example.com")
        self.assertEqual(_mode(os.path.join(smodel.live_dir("vpn.example.com"), "privkey.pem")), 0o600)

    def test_backward_compat_old_kbk_without_wave2_optional_files(self):
        self.old_node()
        exp = backup.export(self.w.runner, PW, include_metrics=False, include_ai_memory=False, include_certs=False)
        doc = backup.unseal(self.w.runner, exp["text"], PW)
        for k in (backup.F_METRICS_DB, backup.F_AI_MEMORY_DB, backup.F_SITE_BUNDLE, backup.F_LE_BUNDLE):
            self.assertNotIn(k, doc["files"])
        self.new_node()
        res = backup.apply(self.w.runner, doc)
        self.assertTrue(res["ok"])

    def test_b1_standalone_wave2_stores_round_trip_without_gateway_enable_or_domain(self):
        # Verify B1 artifacts round-trip even when gateway is not enabled and site.domain is unset!
        secrets.set("webhook.wh-aaaa1111.secret", "whsec_StandaloneSecret")
        util.atomic_write(backup.limits_json_path(), json.dumps({"version": 1, "users": {"u-9": {"max_ips": 3}}}), 0o600)
        util.atomic_write(backup.api_tokens_json_path(), json.dumps({"version": 1, "tokens": [{"id": "tok-9"}]}), 0o600)
        util.atomic_write(backup.webhooks_json_path(), json.dumps({"version": 1, "webhooks": [{"id": "wh-aaaa1111"}]}), 0o600)
        util.ensure_dir(os.path.dirname(backup.site_pins_path()), 0o700)
        util.atomic_write(backup.site_pins_path(), json.dumps({"pins": {"r": "1" * 40}}), 0o600)
        util.atomic_write(backup.site_manifest_path(), json.dumps({"commit_sha": "1" * 40}), 0o600)
        util.atomic_write(backup.ai_conf_path(), json.dumps({"provider": "gemini"}), 0o600)
        util.atomic_write(backup.ai_rollbacks_path(), json.dumps({"items": [{"id": "rb-standalone"}]}), 0o600)

        exp = backup.export(self.w.runner, PW)
        for p in (paths.secrets_file(), backup.limits_json_path(), backup.api_tokens_json_path(),
                  backup.webhooks_json_path(), backup.site_pins_path(), backup.site_manifest_path(),
                  backup.ai_conf_path(), backup.ai_rollbacks_path()):
            if os.path.exists(p):
                os.unlink(p)
        doc = backup.unseal(self.w.runner, exp["text"], PW)
        res = backup.apply(self.w.runner, doc)
        self.assertTrue(res["ok"])
        self.assertEqual(secrets.get("webhook.wh-aaaa1111.secret"), "whsec_StandaloneSecret")
        self.assertEqual(json.loads(util.read_text(backup.limits_json_path()))["users"]["u-9"]["max_ips"], 3)
        self.assertEqual(json.loads(util.read_text(backup.api_tokens_json_path()))["tokens"][0]["id"], "tok-9")
        self.assertEqual(json.loads(util.read_text(backup.webhooks_json_path()))["webhooks"][0]["id"], "wh-aaaa1111")
        self.assertEqual(json.loads(util.read_text(backup.site_pins_path()))["pins"]["r"], "1" * 40)
        self.assertEqual(json.loads(util.read_text(backup.site_manifest_path()))["commit_sha"], "1" * 40)
        self.assertEqual(json.loads(util.read_text(backup.ai_conf_path()))["provider"], "gemini")
        self.assertEqual(json.loads(util.read_text(backup.ai_rollbacks_path()))["items"][0]["id"], "rb-standalone")

    def test_cli_export_no_metrics_no_ai_memory_and_import_restore_certs_flags(self):
        import sys
        self.old_node()
        m_conn = self._create_wal_sqlite(
            paths.metrics_db(),
            "CREATE TABLE h1 (exit TEXT, ts INTEGER, rx INTEGER, tx INTEGER)",
            [("INSERT INTO h1 VALUES (?, ?, ?, ?)", ("e-1", 100, 10, 20))],
        )
        ai_conn = self._create_wal_sqlite(
            backup.ai_memory_db_path(),
            "CREATE TABLE facts (id INTEGER PRIMARY KEY, fact TEXT)",
            [("INSERT INTO facts VALUES (?, ?)", (1, "test fact"))],
        )
        try:
            slim_kbk = os.path.join(self.root, "slim.kbk")
            with mock.patch.object(sys, "stdin", io.StringIO(PW + "\n")):
                rc, _doc, err = self.run_json("backup", "export", "--file", slim_kbk, "--no-metrics", "--no-ai-memory")
            self.assertEqual(rc, 0, err)
            unsealed = backup.unseal(self.w.runner, util.read_text(slim_kbk), PW)
            self.assertNotIn(backup.F_METRICS_DB, unsealed["files"])
            self.assertNotIn(backup.F_AI_MEMORY_DB, unsealed["files"])

            full_kbk = os.path.join(self.root, "full.kbk")
            with mock.patch.object(sys, "stdin", io.StringIO(PW + "\n")):
                rc, _doc, err = self.run_json("backup", "export", "--file", full_kbk)
            self.assertEqual(rc, 0, err)
        finally:
            m_conn.close()
            ai_conn.close()

        self.new_node()
        with mock.patch.object(sys, "stdin", io.StringIO(PW + "\n")):
            rc, imp_doc, err = self.run_json("backup", "import", full_kbk, "--yes", "--agents", "--restore-certs")
        self.assertEqual(rc, 0, err)
        self.assertTrue(imp_doc["ok"])
        self.assertEqual(_mode(paths.metrics_db()), 0o600)
        self.assertEqual(_mode(backup.ai_memory_db_path()), 0o600)

    def test_restore_rejects_symlinks_traversal_corrupt_sqlite_and_oversized_blobs(self):
        victim = paths.P("/victim.txt")
        with open(victim, "w", encoding="utf-8") as f:
            f.write("DO_NOT_TOUCH")

        # 1. Symlink at metrics.db rejected before touching victim
        os.makedirs(os.path.dirname(paths.metrics_db()), 0o700, exist_ok=True)
        os.symlink(victim, paths.metrics_db())
        try:
            with self.assertRaises(KaskadError):
                backup.restore_sqlite_bytes("b64:" + base64.b64encode(b"SQLite format 3\x00" + b"\x00" * 100).decode(),
                                            paths.metrics_db(), backup.METRICS_DB_MAX, name="metrics.db")
            self.assertEqual(util.read_text(victim), "DO_NOT_TOUCH")
        finally:
            os.unlink(paths.metrics_db())

        # 2. Corrupted SQLite payload rejected before replacing live DB
        bad_raw = b"SQLite format 3\x00" + b"corrupt_pages" * 20
        bad_z64 = "z64:" + base64.b64encode(zlib.compress(bad_raw)).decode("ascii")
        with self.assertRaises(KaskadError):
            backup.restore_sqlite_bytes(bad_z64, paths.metrics_db(), backup.METRICS_DB_MAX, name="metrics.db")

        # 3. Decompression bomb exceeding max_bytes rejected cleanly
        bomb_z64 = "z64:" + base64.b64encode(zlib.compress(b"\x00" * 4096)).decode("ascii")
        with self.assertRaises(KaskadError):
            backup.restore_sqlite_bytes(bomb_z64, paths.metrics_db(), 1024, name="metrics.db")

        # 4. Path traversal & symlink inside F_SITE_BUNDLE tar.gz rejected
        for evil_mode in ("traversal", "symlink"):
            buf = io.BytesIO()
            with tarfile.open(fileobj=buf, mode="w:gz") as tar:
                if evil_mode == "traversal":
                    ti = tarfile.TarInfo(name="../../etc/passwd")
                    data = b"evil"
                    ti.size = len(data)
                    tar.addfile(ti, io.BytesIO(data))
                else:
                    ti = tarfile.TarInfo(name="index.html")
                    ti.type = tarfile.SYMTYPE
                    ti.linkname = "/etc/shadow"
                    tar.addfile(ti)
            b64_tar = base64.b64encode(buf.getvalue()).decode("ascii")
            with self.assertRaises(KaskadError):
                backup._site_bundle_import(b64_tar)

        # 5. Custom list current.symlink escaping versions/<vid> rejected cleanly
        bad_ctx = mock.Mock(
            exact=False,
            files={
                backup.F_VAR_RULES_CUSTOM_DIR + "cl-deadbeef/versions/v1/meta.json": '{"schema":1}',
                backup.F_VAR_RULES_CUSTOM_DIR + "cl-deadbeef/current.symlink": "../../etc\n",
            },
        )
        with self.assertRaises(KaskadError):
            backup._custom_rules_import(bad_ctx)


class TargetValidationAndSsrfTest(unittest.TestCase):
    """Strict global unicast IPv4/IPv6 target validation & self-IP / SSRF rejection."""

    def test_rejects_private_loopback_linklocal_metadata_multicast_mapped_and_self_ips(self):
        self_ips = {"203.0.113.5", "2606:4700:4700::2222"}
        forbidden = (
            "",
            "   ",
            "localhost",
            "vpn.example.com",
            "127.0.0.1",
            "127.0.1.53",
            "0.0.0.0",
            "10.0.0.1",
            "10.255.255.1",
            "100.64.0.1",
            "100.100.100.200",        # Alibaba Cloud metadata
            "169.254.169.254",        # AWS / GCP / Azure / OpenStack metadata
            "169.254.0.1",
            "172.16.0.1",
            "172.31.255.254",
            "192.0.0.1",
            "192.168.0.1",
            "198.18.0.1",
            "224.0.0.1",
            "240.0.0.1",
            "255.255.255.255",
            "0177.0.0.1",             # octal loopback
            "198.51.100.42/24",       # CIDR not single host
            "[198.51.100.42]",        # brackets around IPv4
            "::",
            "::1",
            "::ffff:127.0.0.1",
            "::ffff:169.254.169.254",
            "::ffff:198.51.100.42",
            "fe80::1",
            "fe80::1%eth0",
            "fc00::1",
            "fd00:ec2::254",          # AWS IPv6 metadata
            "ff02::1",
            "2001::1",                # Teredo
            "2002:7f00:0001::1",      # 6to4 loopback
            "64:ff9b::127.0.0.1",     # NAT64
            "203.0.113.5",            # self IPv4 of current gateway
            "2606:4700:4700::2222",   # self IPv6 of current gateway
        )
        for bad in forbidden:
            with self.assertRaises(KaskadError, msg="should reject %r" % (bad,)):
                ssh_auto.validate_target_ip(bad, self_ips=self_ips)

    def test_accepts_valid_global_unicast_ipv4_ipv6_and_strict_ports(self):
        self_ips = {"203.0.113.5"}
        self.assertEqual(ssh_auto.validate_target_ip("198.51.100.42", self_ips=self_ips), "198.51.100.42")
        self.assertEqual(ssh_auto.validate_target_ip("93.184.216.34", self_ips=self_ips), "93.184.216.34")
        self.assertEqual(ssh_auto.validate_target_ip("2606:4700:4700::1111", self_ips=self_ips), "2606:4700:4700::1111")
        self.assertEqual(ssh_auto.validate_target_ip("[2606:4700:4700::1111]", self_ips=self_ips), "2606:4700:4700::1111")
        self.assertEqual(ssh_auto.validate_port(None), 22)
        self.assertEqual(ssh_auto.validate_port(2222), 2222)
        self.assertEqual(ssh_auto.validate_port("22022"), 22022)
        for bad_port in (0, -1, 65536, True, False, "+22", " 22", "22.0", "ssh"):
            with self.assertRaises(KaskadError, msg="port %r" % (bad_port,)):
                ssh_auto.validate_port(bad_port)


class SecretScrubbingAndEphemeralAuthTest(BackupCase):
    """Verify passwords/keys never leak to argv, env, logs, status, or repr, and are zeroed immediately."""

    def test_secret_buffer_zeroes_bytes_and_hides_repr(self):
        sb = ssh_auto.SecretBuffer("UltraSecretRootPw!2026")
        self.assertNotIn("UltraSecret", repr(sb))
        self.assertNotIn("UltraSecret", str(sb))
        self.assertEqual(sb.as_text(), "UltraSecretRootPw!2026")
        sb.wipe()
        self.assertEqual(len(sb), 0)
        self.assertEqual(sb.as_bytes(), b"")

    def test_openssh_transport_never_passes_password_in_argv_or_env_and_cleans_up(self):
        root_pw = "MyOneTimeRootPass#778899"
        pw_buf = ssh_auto.SecretBuffer(root_pw)
        seen_popen = []

        class FakeProc(object):
            def __init__(self, argv, env):
                self.argv = list(argv)
                self.env = dict(env or {})
                self.returncode = 0
                self.pid = 99999

            def communicate(self, input=b"", timeout=None):
                # Ensure password is NOT in argv, env, or stdin!
                joined_argv = " ".join(self.argv)
                joined_env = json.dumps(self.env)
                assert root_pw not in joined_argv, joined_argv
                assert root_pw not in joined_env, joined_env
                assert root_pw.encode("utf-8") not in (input or b"")
                # If askpass socket is configured, verify askpass socket works and consumes 1 prompt
                sock_p = self.env.get("KASKAD_ASKPASS_SOCK")
                if sock_p and os.path.exists(sock_p):
                    import socket
                    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                    s.connect(sock_p)
                    got = s.recv(1024)
                    s.close()
                    assert got == root_pw.encode("utf-8")
                if self.argv[-2:] == ["id", "-u"]:
                    return b"0\n", b""
                return b"", b""

        def fake_popen(argv, **kw):
            p = FakeProc(argv, kw.get("env"))
            seen_popen.append(p)
            return p

        fake_hk = {
            "type": "ssh-ed25519",
            "blob": base64.b64encode(b"\x00\x00\x00\x0bssh-ed25519\x00\x00\x00 " + b"A" * 32).decode("ascii"),
            "fp": "SHA256:fakehostfp",
            "line": "198.51.100.42 ssh-ed25519 AAAA",
        }
        pub_b64 = "AAAAC3NzaC1lZDI1NTE5AAAAIG5vZGVwdWJrZXkxMjM0NTY3ODkwMTIzNDU2Nzg5MDE="

        def fake_run(argv, **kw):
            for a in argv:
                assert root_pw not in str(a)
            if argv[0] == "ssh-keygen":
                f_idx = argv.index("-f") + 1
                kp = argv[f_idx]
                with open(kp, "w", encoding="ascii") as f:
                    f.write("PRIVATE\n")
                with open(kp + ".pub", "w", encoding="ascii") as f:
                    f.write("ssh-ed25519 %s tag\n" % pub_b64)
                return mock.Mock(returncode=0, stdout=b"", stderr=b"")
            return mock.Mock(returncode=0, stdout=b"", stderr=b"")

        # B8: pre-create /run/kaskad at 0711 and verify OpenSshTransport never clobbers it to 0700!
        os.makedirs(paths.run_dir(), 0o711, exist_ok=True)
        os.chmod(paths.run_dir(), 0o711)
        tr_obj = ssh_auto.OpenSshTransport("198.51.100.42", 22, "deadbeef1234")
        self.assertEqual(stat.S_IMODE(os.stat(paths.run_dir()).st_mode), 0o711)
        self.assertEqual(stat.S_IMODE(os.stat(paths.P("/run/kaskad/ssh-migrate")).st_mode), 0o700)
        workdir = tr_obj.workdir
        with mock.patch.object(sshc, "scan", return_value=fake_hk), \
                mock.patch.object(sshc, "askpass_ok", return_value=True), \
                mock.patch("subprocess.Popen", side_effect=fake_popen), \
                mock.patch("subprocess.run", side_effect=fake_run):
            tr_obj.bootstrap_auth(password_buf=pw_buf)
            # Password buffer MUST already be zeroed right after bootstrap_auth!
            self.assertEqual(len(pw_buf), 0)
            self.assertIsNone(tr_obj._sess._asker)
            # B2: verify Stage 1 install_k3 invokes install.sh --migrate-target with TERM=xterm & KASKAD_LANG
            sample_inst = b"#!/usr/bin/env bash\nexit 0\n"
            tr_obj.install_k3(sample_inst, hashlib.sha256(sample_inst).hexdigest(),
                              gh_token="ghp_" + "T" * 36, lang="en")
            install_cmds = [" ".join(p.argv) for p in seen_popen if "--migrate-target" in " ".join(p.argv)]
            self.assertEqual(len(install_cmds), 1)
            self.assertIn("TERM=xterm", install_cmds[0])
            self.assertIn("KASKAD_LANG=en", install_cmds[0])
            self.assertIn("KASKAD_NONINTERACTIVE=1", install_cmds[0])
            self.assertNotIn("--install", install_cmds[0])
            tr_obj.close()
        # Workdir with ephemeral Ed25519 key & known_hosts MUST be deleted on close()
        self.assertFalse(os.path.exists(workdir))
        self.assertTrue(len(seen_popen) >= 2)


class _MockTransport(object):
    """Controllable mock SSH transport recording every pipeline stage call."""

    events = []
    probe_facts = None
    fail_at = None
    gate_event = None
    reached_event = None
    last_instance = None

    def __init__(self, host, port, mid, log_fn=None):
        self.host = host
        self.port = port
        self.mid = mid
        self.log_fn = log_fn or (lambda _m: None)
        self.closed = False
        self.rolled_back = False
        self.received_kbk = None
        _MockTransport.last_instance = self

    def scan_host(self, timeout=8):
        _MockTransport.events.append(("scan_host", self.host, self.port))
        if _MockTransport.fail_at == "scan":
            raise KaskadError("SSH unreachable")
        return {"type": "ssh-ed25519", "blob": "AAAA", "fp": "SHA256:mockfp"}

    def bootstrap_auth(self, password_buf=None, ssh_key_buf=None):
        has_pw = bool(password_buf and len(password_buf) > 0)
        has_key = bool(ssh_key_buf and len(ssh_key_buf) > 0)
        if password_buf is not None:
            password_buf.wipe()
        if ssh_key_buf is not None:
            ssh_key_buf.wipe()
        _MockTransport.events.append(("bootstrap_auth", has_pw, has_key))
        if _MockTransport.fail_at == "auth":
            raise KaskadError("SSH auth failed")

    def probe_target(self):
        _MockTransport.events.append(("probe_target",))
        return dict(_MockTransport.probe_facts or {
            "uid": 0,
            "arch": "amd64",
            "os_id": "ubuntu",
            "os_ver": "24.04",
            "os_pretty": "Ubuntu 24.04.1 LTS",
            "mem_mb": 3950,
            "disk_free_mb": 28000,
            "dirty": False,
            "addr6": "",
        })

    def install_k3(self, installer_bytes, installer_sha256, gh_token="", lang="ru"):
        import hashlib
        assert hashlib.sha256(installer_bytes).hexdigest() == installer_sha256
        _MockTransport.events.append(("install_k3", len(installer_bytes)))
        self.log_fn("Installed goKaskad K-3 core and systemd units")
        if _MockTransport.fail_at == "install":
            raise KaskadError("apt lock busy on target")
        return {"ok": True}

    def transfer_and_restore(self, kbk_text, kbk_sha256, kbk_mac, kbk_pw_buf):
        import hashlib
        assert hashlib.sha256(kbk_text.encode("utf-8")).hexdigest() == kbk_sha256
        ver = backup.verify_mac(kbk_text, kbk_pw_buf.as_text())
        assert ver["mac"] == kbk_mac
        self.received_kbk = kbk_text
        _MockTransport.events.append(("transfer_and_restore", len(kbk_text), kbk_mac[:12]))
        if _MockTransport.fail_at == "transfer":
            raise KaskadError("HMAC verification mismatch")
        files = backup.collect(None, ("exits",))
        return {"ok": True, "parts": list(backup.PARTS), "warnings": [],
                "exits": backup.summary(files, ("exits",))["exits"]}

    def sync_ip_and_tls(self, new_ip, old_ip=""):
        _MockTransport.events.append(("sync_ip_and_tls", new_ip, old_ip))
        if _MockTransport.fail_at == "ipcert":
            raise KaskadError("panel failed to reload")
        return {"ok": True, "ip": new_ip, "host_updated": False, "cert_state": "issued"}

    def verify_target_health(self):
        _MockTransport.events.append(("verify_target_health",))
        if _MockTransport.reached_event is not None:
            _MockTransport.reached_event.set()
        if _MockTransport.gate_event is not None:
            _MockTransport.gate_event.wait(timeout=5.0)
        if _MockTransport.fail_at == "health":
            return False
        return True

    def finalize_target(self, docker_user_ips=None):
        _MockTransport.events.append(("finalize_target", docker_user_ips))

    def rollback_target(self):
        self.rolled_back = True
        _MockTransport.events.append(("rollback_target",))
        return True

    def close(self):
        self.closed = True
        _MockTransport.events.append(("close",))


class MockSshPipelineAndRollbackTest(BackupCase):
    """End-to-end 4-stage pipeline, preflight checks, DOCKER-USER dual-allow transition, and rollback tests."""

    def setUp(self):
        super().setUp()
        self.here_ip = "203.0.113.5"
        _MockTransport.events = []
        _MockTransport.probe_facts = None
        _MockTransport.fail_at = None
        _MockTransport.gate_event = None
        _MockTransport.reached_event = None
        _MockTransport.last_instance = None
        os.makedirs(paths.bin_dir(), 0o755, exist_ok=True)
        util.atomic_write(paths.script_copy(), "#!/usr/bin/env bash\necho gokaskad\n", 0o755)
        self.mgr = ssh_auto.SshMigrationManager(transport_factory=_MockTransport)

    def _seed_source_with_3_nodes(self):
        self.old_node()
        self.ok("gw", "host", "vpn.example.com")
        with state.locked():
            st = state.load()
            st["site"] = {"domain": "vpn.example.com", "mode": "domain"}
            state.save(st)
        for idx, (host, title) in enumerate([
            ("198.51.100.11", "Helsinki"),
            ("198.51.100.12", "Vienna"),
            ("198.51.100.13", "Stockholm"),
        ], 1):
            nid = "n-0000000%d" % idx
            nstore.add_node({
                "id": nid,
                "host": host,
                "name": title,
                "port": 22,
                "state": "ready",
                "bound": True,
                "enrolled": True,
                "docker_user_lock": True,
                "products": [{"id": "goamnezia", "ports": [{"proto": "udp", "port": 51820, "bind": "public"}]}],
                "exits": [{"name": "k-node-awg3-v4", "id": "e-%d" % idx, "kind": "awg", "port": 51820}],
            })
            d = nstore.node_dir(nid)
            os.makedirs(d, 0o700, exist_ok=True)
            util.atomic_write(nstore.key_file(nid), "KEY\n", 0o600)

    def test_preflight_checks_ubuntu_root_ram_disk_and_cleanliness(self):
        # 1. Host-only preflight (no password)
        r1 = self.mgr.preflight("198.51.100.42", port=22, runner=self.w.runner, self_ips={"203.0.113.5"})
        self.assertTrue(r1["ok"])
        self.assertFalse(r1["authenticated"])
        self.assertIn(":22", r1["hint"])

        # 2. Authenticated preflight on clean Ubuntu 24.04 LTS
        r2 = self.mgr.preflight("198.51.100.42", port=22, password="OneTimeRootPassword!",
                                runner=self.w.runner, self_ips={"203.0.113.5"})
        self.assertTrue(r2["authenticated"])
        self.assertIn("Ubuntu 24.04", r2["hint"])

        # 3. Reject non-root, bad OS, low RAM, low disk, dirty target
        bad_probes = [
            {"uid": 1000, "arch": "amd64", "os_id": "ubuntu", "os_ver": "24.04", "mem_mb": 2048, "disk_free_mb": 10000, "dirty": False},
            {"uid": 0, "arch": "amd64", "os_id": "ubuntu", "os_ver": "20.04", "mem_mb": 2048, "disk_free_mb": 10000, "dirty": False},
            {"uid": 0, "arch": "arm64", "os_id": "ubuntu", "os_ver": "24.04", "mem_mb": 2048, "disk_free_mb": 10000, "dirty": False},
            {"uid": 0, "arch": "amd64", "os_id": "ubuntu", "os_ver": "24.04", "mem_mb": 512, "disk_free_mb": 10000, "dirty": False},
            {"uid": 0, "arch": "amd64", "os_id": "ubuntu", "os_ver": "24.04", "mem_mb": 2048, "disk_free_mb": 1024, "dirty": False},
            {"uid": 0, "arch": "amd64", "os_id": "ubuntu", "os_ver": "24.04", "mem_mb": 2048, "disk_free_mb": 10000, "dirty": True},
        ]
        for facts in bad_probes:
            _MockTransport.probe_facts = facts
            with self.assertRaises(KaskadError, msg=repr(facts)):
                self.mgr.preflight("198.51.100.42", port=22, password="OneTimeRootPassword!",
                                   runner=self.w.runner, self_ips={"203.0.113.5"})

    def test_full_4_stage_pipeline_dual_allow_transition_and_zero_secret_leak(self):
        hook = mock.patch("kaskad.notify.webhooks.emit", return_value=[])
        emitted = hook.start()
        self.addCleanup(hook.stop)
        self._seed_source_with_3_nodes()
        docker_calls = []

        def fake_sync_all(gw_ips):
            v4, v6 = manage.parse_gw_ips(gw_ips)
            docker_calls.append((list(v4), list(v6)))
            return {
                "ok": True,
                "synced": [{"node": "n-00000001"}, {"node": "n-00000002"}, {"node": "n-00000003"}],
                "skipped": [],
                "failed": [],
            }

        secret_pw = "RootPass_NeverLeak_9911!"
        with mock.patch.object(manage, "gw_ips_default", return_value=(["203.0.113.5"], [])), \
                mock.patch.object(manage, "sync_all_docker_user", side_effect=fake_sync_all):
            st = self.mgr.start(
                host="198.51.100.42",
                port=22,
                password=secret_pw,
                include_metrics=True,
                include_ai_memory=True,
                runner=self.w.runner,
                self_ips={"203.0.113.5"},
                _sync=True,
            )

        self.assertEqual(st["state"], "completed")
        emitted.assert_called_once_with("migration.done", {"exit_nodes": 3, "dns_check_required": mock.ANY})
        self.assertEqual([s["state"] for s in st["job"]["steps"]], ["done", "done", "done", "done"])
        self.assertIn("vpn.example.com", st["job"]["alert"])
        self.assertIn("198.51.100.42", st["job"]["alert"])
        self.assertEqual(st["job"]["nodes_done"], 3)
        self.assertTrue(st["job"]["cutover_pending"])

        # S8: Verify Stage 4 leaves dual allowlist [old_ip, new_ip] active while DNS A/AAAA still points to old_ip!
        self.assertEqual(docker_calls, [
            (["203.0.113.5", "198.51.100.42"], []),
        ])
        self.assertTrue(_MockTransport.last_instance.closed)

        # Once DNS is updated, finalize_cutover narrows DOCKER-USER to [new_ip] only
        with mock.patch.object(manage, "sync_all_docker_user", side_effect=fake_sync_all):
            fin_st = self.mgr.finalize_cutover(password="fixture")
        self.assertFalse(fin_st["job"]["cutover_pending"])
        self.assertTrue(bool(fin_st["job"]["cutover_finalized_at"]))
        self.assertEqual(docker_calls, [
            (["203.0.113.5", "198.51.100.42"], []),
            (["198.51.100.42"], []),
        ])

        # Verify zero secret leakage in status, logs, or journal
        logs_doc = self.mgr.logs(since=0)
        self.assertTrue(len(logs_doc["lines"]) >= 4)
        combined = json.dumps(st, ensure_ascii=False) + json.dumps(logs_doc, ensure_ascii=False) + self.log()
        self.assertNotIn(secret_pw, combined)

    def test_cancel_reports_unverified_target_rollback_as_failure(self):
        class FailedTransport:
            def rollback_target(self):
                return False

        self.mgr._job = {"steps": []}
        self.mgr._rollback_on_abort("nodes", FailedTransport(), False, {}, "", "cancelled", True)
        self.assertEqual(self.mgr._job["state"], "failed")
        self.assertFalse(self.mgr._job["rolled_back"])

    def test_cancel_during_stage4_rolls_back_docker_user_to_old_ip(self):
        self._seed_source_with_3_nodes()
        docker_calls = []
        entered_stage4_health = threading.Event()
        release_stage4_health = threading.Event()

        def fake_sync_all(gw_ips):
            v4, v6 = manage.parse_gw_ips(gw_ips)
            docker_calls.append(list(v4))
            if v4 == ["203.0.113.5", "198.51.100.42"]:
                # Next verify_target_health call is inside Stage 4 after dual-allow was applied!
                _MockTransport.reached_event = entered_stage4_health
                _MockTransport.gate_event = release_stage4_health
            return {
                "ok": True,
                "synced": [{"node": "n-00000001"}, {"node": "n-00000002"}, {"node": "n-00000003"}],
                "skipped": [],
                "failed": [],
            }

        with mock.patch.object(manage, "gw_ips_default", return_value=(["203.0.113.5"], [])), \
                mock.patch.object(manage, "sync_all_docker_user", side_effect=fake_sync_all):
            self.mgr.start(
                host="198.51.100.42",
                port=22,
                password="CancelTestPassword123!",
                runner=self.w.runner,
                self_ips={"203.0.113.5"},
            )
            self.assertTrue(entered_stage4_health.wait(timeout=5.0))
            # While running, concurrent second start must return 409 ConflictError
            with self.assertRaises(ConflictError):
                self.mgr.start(host="198.51.100.99", password="OtherPassword123!",
                               runner=self.w.runner, self_ips={"203.0.113.5"})
            # Trigger cancel & release gate
            threading.Timer(0.05, release_stage4_health.set).start()
            cancelled = self.mgr.cancel(wait_timeout=5.0)

        self.assertEqual(cancelled["state"], "rolled_back")
        self.assertTrue(cancelled["job"]["rolled_back"])
        # Dual-allow was applied, then cancel rolled back cleanly to ["203.0.113.5"]!
        self.assertEqual(docker_calls, [
            ["203.0.113.5", "198.51.100.42"],
            ["203.0.113.5"],
        ])
        self.assertTrue(_MockTransport.last_instance.rolled_back)
        self.assertTrue(_MockTransport.last_instance.closed)

    def test_rejected_target_is_never_disabled(self):
        self.old_node()
        _MockTransport.probe_facts = {"uid": 0, "os_id": "ubuntu", "os_ver": "24.04",
                                      "arch": "amd64", "mem_mb": 3950, "disk_free_mb": 28000, "dirty": True}
        st = self.mgr.start("198.51.100.42", password="test", runner=self.w.runner,
                            self_ips={"203.0.113.5"}, _sync=True)
        self.assertEqual(st["state"], "failed")
        self.assertNotIn("rollback_target", [x[0] for x in _MockTransport.events])
        self.assertNotIn("install_k3", [x[0] for x in _MockTransport.events])

    def test_skipped_locked_node_is_not_success_and_pending_job_is_preserved(self):
        self._seed_source_with_3_nodes()
        all_nodes = [{"node": "n-0000000%d" % i} for i in (1, 2, 3)]
        good = {"ok": True, "synced": all_nodes}
        busy = {"ok": True, "synced": all_nodes[:2], "skipped": [{"id": "n-00000003", "reason": "busy"}]}
        args = dict(host="198.51.100.42", password="test", runner=self.w.runner, self_ips={"203.0.113.5"}, _sync=True)
        with mock.patch.object(manage, "gw_ips_default", return_value=(["203.0.113.5"], [])), \
                mock.patch.object(manage, "sync_all_docker_user", side_effect=[busy, good, good, busy, good, good]):
            self.assertEqual(self.mgr.start(**args)["state"], "failed")
            self.assertTrue(self.mgr.start(**args)["job"]["cutover_pending"])
            with self.assertRaises(ssh_auto.ConflictError):
                self.mgr.start(**args)
            with self.assertRaises(KaskadError):
                self.mgr.finalize_cutover(password="fixture")
            self.assertTrue(self.mgr.status()["job"]["cutover_pending"])
            self.assertFalse(self.mgr.finalize_cutover(password="fixture")["job"]["cutover_pending"])

    def test_require_positive_remote_confirmation(self):
        for rc, body in [(0, b''), (1, b'{"ok":true}'), (0, b'{"ok":false}'), (0, b'[]'), (0, b'bad')]:
            with self.assertRaises(KaskadError):
                ssh_auto._verified_response(rc, body, "backup.mig.err.finalize_failed")
        self.assertTrue(ssh_auto._verified_response(0, b'log\n{"ok":true}', "backup.mig.err.finalize_failed")["ok"])

    def test_stage4_node_failure_automatically_rolls_back_to_old_ip(self):
        self._seed_source_with_3_nodes()
        docker_calls = []

        def fake_sync_all(gw_ips):
            v4, _v6 = manage.parse_gw_ips(gw_ips)
            docker_calls.append(list(v4))
            if v4 == ["198.51.100.42"]:
                return {"ok": False, "synced": [], "skipped": [],
                        "failed": [{"id": "n-00000003", "host": "198.51.100.13", "code": "E_SSH_CONNECT"}]}
            return {"ok": True, "synced": [{"node": "n-0000000%d" % i} for i in (1, 2, 3)], "skipped": [], "failed": []}

        with mock.patch.object(manage, "gw_ips_default", return_value=(["203.0.113.5"], [])), \
                mock.patch.object(manage, "sync_all_docker_user", side_effect=fake_sync_all):
            st = self.mgr.start(
                host="198.51.100.42",
                port=22,
                password="FailRollbackPassword123!",
                finalize_immediately=True,
                runner=self.w.runner,
                self_ips={"203.0.113.5"},
                _sync=True,
            )

        self.assertEqual(st["state"], "failed")
        self.assertTrue(st["job"]["rolled_back"])
        self.assertEqual(docker_calls, [
            ["203.0.113.5", "198.51.100.42"],
            ["198.51.100.42"],
            ["203.0.113.5"],
        ])


class MigrateApiAndFrontendContractTest(BackupCase):
    """HTTP security gates (auth, CSRF, Origin, no-store) & Screen 06 frontend RU/EN + CSP contracts."""

    def setUp(self):
        super().setUp()
        self.here_ip = "203.0.113.5"
        _MockTransport.events = []
        _MockTransport.probe_facts = None
        _MockTransport.fail_at = None
        self.orig_mgr = ssh_auto.MANAGER
        ssh_auto.MANAGER = ssh_auto.SshMigrationManager(transport_factory=_MockTransport)
        self.addCleanup(setattr, ssh_auto, "MANAGER", self.orig_mgr)
        os.makedirs(paths.bin_dir(), 0o755, exist_ok=True)
        util.atomic_write(paths.script_copy(), "#!/usr/bin/env bash\necho gokaskad\n", 0o755)

    def _req(self, method, path, body=None, session=True, csrf=True, origin="https://panel.example.com",
             sfs="same-origin", query=None):
        hdrs = {"host": "panel.example.com"}
        if origin is not None:
            hdrs["origin"] = origin
        if sfs is not None:
            hdrs["sec-fetch-site"] = sfs
        if csrf and method != "GET":
            hdrs["x-kaskad-admin"] = "1"
        raw = json.dumps(body).encode("utf-8") if body is not None else b""
        sess = {"via": "local", "ip": "127.0.0.1"} if session else None
        return routes.Request(method, path, query=query or {}, headers=hdrs, body=raw, session=sess, scheme="https")

    def test_api_enforces_admin_auth_csrf_origin_and_no_store_on_all_endpoints(self):
        endpoints = (
            ("POST", "/api/backup/ssh-migrate/preflight", {"host": "198.51.100.42"}),
            ("POST", "/api/backup/ssh-migrate/start", {"host": "198.51.100.42", "password": "RootPassword123!"}),
            ("GET", "/api/backup/ssh-migrate/status", None),
            ("GET", "/api/backup/ssh-migrate/logs", None),
            ("POST", "/api/backup/ssh-migrate/cancel", {}),
            ("POST", "/api/backup/ssh-migrate/finalize", {}),
        )
        for method, path, body in endpoints:
            # 1. Unauthenticated -> 401 + no-store
            r401 = migrate_api.dispatch(self._req(method, path, body, session=False))
            self.assertEqual(r401.status, 401, path)
            self.assertIn("no-store", r401.headers.get("Cache-Control", ""))

            # 2. Foreign Origin -> 403 + no-store
            r403_o = migrate_api.dispatch(self._req(method, path, body, origin="https://evil.example"))
            self.assertEqual(r403_o.status, 403, path)
            self.assertIn("no-store", r403_o.headers.get("Cache-Control", ""))

            # 3. Cross-site Sec-Fetch-Site -> 403 + no-store
            r403_sfs = migrate_api.dispatch(self._req(method, path, body, origin=None, sfs="cross-site"))
            self.assertEqual(r403_sfs.status, 403, path)

            # 4. Missing X-Kaskad-Admin CSRF header on POST -> 403 + no-store
            if method == "POST":
                r403_csrf = migrate_api.dispatch(self._req(method, path, body, csrf=False))
                self.assertEqual(r403_csrf.status, 403, path)

        # 5. Valid preflight -> 200 + no-store + zero password in response
        with mock.patch.object(ssh_auto, "collect_self_ips", return_value={"203.0.113.5"}):
            pf_req = self._req("POST", "/api/backup/ssh-migrate/preflight",
                               {"host": "198.51.100.42", "password": "OneTimePreflightSecret!"})
            pf_res = migrate_api.dispatch(pf_req)
            self.assertEqual(pf_res.status, 200)
            self.assertIn("no-store", pf_res.headers.get("Cache-Control", ""))
            self.assertNotIn(b"OneTimePreflightSecret!", pf_res.body)

            # Unknown request field -> 400
            bad_res = migrate_api.dispatch(self._req("POST", "/api/backup/ssh-migrate/start",
                                                     {"host": "198.51.100.42", "password": "pw", "extra": 1}))
            self.assertEqual(bad_res.status, 400)

            # Start + status + logs
            st_res = migrate_api.dispatch(self._req("POST", "/api/backup/ssh-migrate/start",
                                                    {"host": "198.51.100.42", "password": "OneTimeStartSecret!"}))
            self.assertEqual(st_res.status, 200)
            self.assertNotIn(b"OneTimeStartSecret!", st_res.body)
            ssh_auto.MANAGER.wait(timeout=10.0)

            get_st = migrate_api.dispatch(self._req("GET", "/api/backup/ssh-migrate/status", origin=None))
            self.assertEqual(get_st.status, 200)
            self.assertIn("no-store", get_st.headers.get("Cache-Control", ""))
            self.assertEqual(json.loads(get_st.body.decode("utf-8"))["state"], "completed")

            fin_res = migrate_api.dispatch(self._req("POST", "/api/backup/ssh-migrate/finalize", {}))
            self.assertEqual(fin_res.status, 200)
            self.assertIn("no-store", fin_res.headers.get("Cache-Control", ""))
            self.assertFalse(json.loads(fin_res.body.decode("utf-8"))["job"]["cutover_pending"])

            get_logs = migrate_api.dispatch(self._req("GET", "/api/backup/ssh-migrate/logs", origin=None,
                                                      query={"since": "0"}))
            self.assertEqual(get_logs.status, 200)
            self.assertNotIn(b"OneTimeStartSecret!", get_logs.body)

    def test_frontend_i18n_parity_csp_and_screen06_layout_contracts(self):
        from tests.test_i18n_web import CYR, dictionary, holes

        ru = dictionary("pages/auto-migrate-i18n-ru.js")
        en = dictionary("pages/auto-migrate-i18n-en.js")
        self.assertTrue(len(ru) >= 35)
        self.assertEqual(set(ru), set(en))
        for k in ru:
            self.assertTrue(ru[k].strip(), k)
            self.assertTrue(en[k].strip(), k)
            self.assertEqual(holes(ru[k]), holes(en[k]), k)
            self.assertIsNone(CYR.search(en[k]), "%s has Cyrillic in EN: %r" % (k, en[k]))

        with open(os.path.join(STATIC_DIR, "pages", "auto-migrate.js"), encoding="utf-8") as f:
            js_src = f.read()
        with open(os.path.join(STATIC_DIR, "auto-migrate.css"), encoding="utf-8") as f:
            css_src = f.read()

        # Zero Cyrillic in JS/CSS source and strict CSP + Z3 / B6 / S5 / P3 contracts
        self.assertIsNone(CYR.search(js_src))
        self.assertIsNone(CYR.search(css_src))
        self.assertIsNone(re.search(r"\.innerHTML\b", js_src))
        self.assertIsNone(re.search(r"\.style\b", js_src))
        self.assertIsNone(re.search(r"\beval\s*\(", js_src))
        self.assertNotIn('style="', js_src)
        self.assertNotIn("replace(/^\\/api\\//", js_src)
        self.assertIn("K.req(method, path, body)", js_src)
        self.assertIn(".w2-dlg-mig .w2-mono-pill", css_src)

        for k, v in ru.items():
            self.assertNotIn("<", v, k)
            self.assertNotIn("обход", v.lower(), k)
            if not k.startswith("fmt."):
                self.assertIsNotNone(CYR.search(v), "%s lacks Cyrillic in RU: %r" % (k, v))
            self.assertIn('"' + k + '"', js_src, "dictionary key %s unused in auto-migrate.js" % k)

        # Screen 06 mathematical viewport centering, inputmode="url", 2x2 manifest, 96x26 badges & responsive rules
        for token in ("w2-modal-backdrop", "w2-dlg-mig", 'inputmode: "url"', "w2-manifest__grid", "w2-mig-steps",
                      "w2-badge-96", "w2-btn-min176", "w2-btn-156", 'data-col-badge": "06-steps'):
            self.assertIn(token, js_src)
        for css_token in ("position: fixed;", "inset: 0;", "display: grid;", "place-items: center;",
                          "width: 96px !important;", "height: 26px !important;",
                          "@media (max-width: 1023.98px)", "@media (max-width: 600px)"):
            self.assertIn(css_token, css_src)


if __name__ == "__main__":
    unittest.main()
