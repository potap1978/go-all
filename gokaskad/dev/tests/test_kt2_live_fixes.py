# k3-select: files=lib/kaskad/migrate/ssh_auto.py,lib/kaskad/backup.py,lib/kaskad/panel/conf.py,lib/kaskad/panel/cli.py,lib/kaskad/rules/ops.py,lib/kaskad/rules/priority.py,lib/kaskad/rules/rfgate.py,lib/kaskad/rules/apply.py,lib/kaskad/gw/limits.py,lib/kaskad/gw/collect.py,lib/kaskad/gw/metrics.py,lib/kaskad/site/panel.py,lib/kaskad/site/github_src.py,lib/kaskad/site/ops.py
"""Regression tests for all 7 KT2 live 5-VPS stand findings (STAND-34-kt2.md):
  - BUG-KT2-6 [BLOCKER]: Virgin target VPS Stage 3 (import os, stderr surfacing, kaskad-panel.service install & active check)
  - BUG-KT2-1 [SERIOUS]: Custom action='direct' priority rule ⚠РФ gate (409 need:rf_consent, gateway rf_consent grant, 0 ru_guard trips)
  - BUG-KT2-4 [SERIOUS]: Open 5-minute accumulator window quota accounting, mid-window reset_quota offset parity, activity_keep=False quota bytes_only flush
  - BUG-KT2-2 [MINOR]:   GET /api/site/templates returns HTTP 409 (needs_key=True, reason='nokey') when catalog & GitHub key are absent
  - BUG-KT2-3 [MINOR]:   h5up_* monorepo (>32 MiB full zip, <32 MiB subdir) streaming 0600 temp download & subdir-only extraction
  - BUG-KT2-5 [MINOR]:   Subscription-Userinfo upload=used_rx (client upload) & download=used_tx (client download)
  - Nit:                 Inline nftables 'counter drop' on DoH/DoT (:853 and DOH4/DOH6 :443) drop rules
"""

import contextlib
import io
import json
import os
import sqlite3
import stat
import unittest
import zipfile
from unittest import mock

from kaskad import activity, backup, ghkey, paths, secrets, state, tz, util
from kaskad.errors import KaskadError
from kaskad.gw import collect, exits, limits, metrics, model, ruguard, tls as gwtls, xray
from kaskad.migrate import ssh_auto
from kaskad.panel import auth as pauth, conf as pconf
from kaskad.rules import apply as rapply, ops as rules_ops, rfgate
from kaskad.site import github_src, templates as site_tpl
from tests.fakes_gw import VLESS_A, register_dummies, write_pool
from tests.panel.panelcase import PanelCase
from tests.rules.test_w2_2a_rules import _commit_synthetic_store
from tests.test_backup import PW, BackupCase

UTC = tz.load("UTC")


class Kt2Bug6VirginTargetSshMigrationTest(BackupCase):
    """BUG-KT2-6 [BLOCKER]: Stage 3 import os, stderr diagnostics, and kaskad-panel.service installation on virgin target."""

    def test_remote_ipcert_imports_os_drops_state_fallback_and_installs_panel_unit(self):
        compile(ssh_auto._REMOTE_IPCERT_PY, "<_REMOTE_IPCERT_PY>", "exec")
        compile(ssh_auto._REMOTE_RESTORE_PY, "<_REMOTE_RESTORE_PY>", "exec")
        self.assertIn("import ipaddress, json, os, subprocess, sys", ssh_auto._REMOTE_IPCERT_PY)
        self.assertNotIn('os.path.isfile("/etc/kaskad/state.json")', ssh_auto._REMOTE_IPCERT_PY)
        self.assertIn("pconf.install(runner)", ssh_auto._REMOTE_IPCERT_PY)
        self.assertIn("pconf.install(runner)", ssh_auto._REMOTE_RESTORE_PY)

    def test_openssh_transport_surfaces_scrubbed_stderr_on_nonzero_exit(self):
        tr_obj = ssh_auto.OpenSshTransport("198.51.100.42", 22, "kt2stderr01")
        fake_sess = mock.Mock()
        fake_sess.once.return_value = (1, b"", "Traceback: NameError: name 'os' is not defined\n")
        tr_obj._sess = fake_sess
        try:
            with self.assertRaises(KaskadError) as ctx:
                tr_obj.sync_ip_and_tls("198.51.100.42", old_ip="203.0.113.5")
            self.assertIn("NameError", str(ctx.exception))
        finally:
            tr_obj._sess = None
            tr_obj.close()

    def test_virgin_target_restore_certs_installs_panel_service_and_preserves_auth_prefix_and_public_port(self):
        self.old_node()
        # Seed node TLS cert in secrets.json just as a source server running `panel public on` has
        sec_src = secrets.load()
        sec_src.set(gwtls.CRT, "-----BEGIN CERTIFICATE-----\nMIIB\n-----END CERTIFICATE-----\n")
        sec_src.set(gwtls.KEY, "-----BEGIN PRIVATE KEY-----\nMIIB\n-----END PRIVATE KEY-----\n")
        sec_src.save()
        secret_prefix = "app-" + ("K" * 40)
        with mock.patch.object(pauth, "SCRYPT_N", 1 << 10):
            pauth.set_password("Correct-Horse-Battery-99", login="vitalij")
        pconf.save({
            "schema": 1,
            "require_password": True,
            "public": {
                "on": True,
                "port": 44221,
                "bind": "93.184.216.34",
                "host": "93.184.216.34",
                "cert_host": "93.184.216.34",
            },
            "proxy": {"on": False, "path": secret_prefix, "domain": ""},
        })

        exp = backup.export(self.w.runner, PW, include_certs=True)
        doc = backup.unseal(self.w.runner, exp["text"], PW)
        self.assertIn(backup.F_PANEL_PASSWORD, doc["files"])

        # Standard manual backup export (include_certs=False) keeps excluding password.json by design
        exp_manual = backup.export(self.w.runner, PW, include_certs=False)
        doc_manual = backup.unseal(self.w.runner, exp_manual["text"], PW)
        self.assertNotIn(backup.F_PANEL_PASSWORD, doc_manual["files"])

        # Simulate a completely virgin target VPS: no /etc/kaskad/panel/*, no kaskad-panel.service unit!
        self.new_node()
        if os.path.exists(paths.panel_dir()):
            import shutil
            shutil.rmtree(paths.panel_dir(), ignore_errors=True)
        unit_file = paths.P("/etc/systemd/system/" + pconf.UNIT)
        if os.path.exists(unit_file):
            os.unlink(unit_file)
        self.w.sysd.units.pop(pconf.UNIT, None)

        with mock.patch.object(pconf, "detect_addresses", return_value=("198.51.100.88", "198.51.100.88")):
            res = backup.apply(self.w.runner, doc, parts=backup.PARTS, agents=True, restore_certs=True)
        self.assertTrue(res["ok"])

        # 1. kaskad-panel.service installed, enabled, and active on virgin target!
        self.assertTrue(os.path.isfile(unit_file))
        self.assertEqual(self.w.sysd.units.get(pconf.UNIT), {"enabled": True, "active": True})

        # 2. Panel password.json (0600), secret prefix, require_password, and public port preserved!
        self.assertTrue(os.path.isfile(pauth.password_path()))
        self.assertEqual(stat.S_IMODE(os.lstat(pauth.password_path()).st_mode), 0o600)
        self.assertEqual(pauth.record()["login"], "vitalij")
        cfg_after = pconf.load()
        self.assertTrue(cfg_after["require_password"])
        self.assertEqual(cfg_after["proxy"]["path"], secret_prefix)
        self.assertTrue(cfg_after["public"]["on"])
        self.assertEqual(cfg_after["public"]["port"], 44221)
        self.assertEqual(cfg_after["public"]["bind"], "198.51.100.88")


class Kt2Bug1DirectPriorityRfGateAndNitCounterTest(PanelCase):
    """BUG-KT2-1 [SERIOUS] & DoH counter nit: action='direct' requires ⚠РФ consent and never trips ru_guard."""

    def setUp(self):
        super().setUp()
        _commit_synthetic_store()
        register_dummies()
        write_pool([VLESS_A])
        st = state.load()
        st["gen"] = 2
        st["engine"] = "nft"
        st.setdefault("gateway", {})["enabled"] = True
        st["gateway"]["rules"] = {"default": "all_exit", "block_ads": True, "block_torrent": False}
        st["gateway"].pop("rf_consent", None)
        st["gateway"].pop("rf_legacy", None)
        u = model.add_user(st, "Dmitry")
        d = model.add_device(st, u["id"], "DmitrySocks")
        d["access"] = ["socks5"]
        model.set_inbound(st, "socks5", {"enabled": True, "port": 1080})
        state.save(st)
        sec = secrets.load()
        sec.set("dev.%s.socks5.login" % d["id"], "dmitry1")
        sec.set("dev.%s.socks5.password" % d["id"], "secretpass1")
        sec.save()
        self.uid = u["id"]
        self.did = d["id"]

    def test_direct_priority_rule_requires_rf_consent_across_all_mutations_and_never_trips_ru_guard(self):
        # Custom list with non-rf_orgs domain (gosuslugi.ru) — exact reproduction of STAND-34-kt2.md §2.3
        cl = self.call("POST", "/api/rules/lists", {
            "name": "Gosuslugi Direct",
            "kind": "manual",
            "entries": "gosuslugi.ru\n",
        }).json()["item"]
        self.assertEqual(cl["rf_orgs"], [])

        # 1) POST /api/rules/priority/items with action='direct' WITHOUT rf_consent -> 409 need: rf_consent!
        r1 = self.call("POST", "/api/rules/priority/items", {
            "name": "Direct Gosuslugi",
            "source": "custom:" + cl["id"],
            "action": "direct",
            "enabled": True,
        })
        self.assertEqual(r1.status, 409, r1.text)
        need_data = r1.json().get("data") or {}
        self.assertEqual(need_data.get("need"), "rf_consent")
        self.assertIsNone(ruguard.tripped())

        # 2) Creating disabled or action='group:main' rule succeeds (200), then switching to enabled action='direct'
        # via PUT /api/rules/priority/items WITHOUT rf_consent -> 409 need: rf_consent!
        r_grp = self.call("POST", "/api/rules/priority/items", {
            "name": "Gosuslugi Rule",
            "source": "custom:" + cl["id"],
            "action": "group:main",
            "enabled": True,
        })
        self.assertEqual(r_grp.status, 200, r_grp.text)
        rid = r_grp.json()["item"]["id"]

        r_upd_409 = self.call("PUT", "/api/rules/priority/items/" + rid, {"action": "direct"})
        self.assertEqual(r_upd_409.status, 409)
        self.assertEqual((r_upd_409.json().get("data") or {}).get("need"), "rf_consent")

        # 3) Confirming ⚠РФ consent -> 200 OK, sets gateway rf_consent, renders Xray direct rule, 0 ru_guard trips!
        r_upd_ok = self.call("PUT", "/api/rules/priority/items/" + rid, {
            "action": "direct",
            "confirm_not_rf": True,
            "orgs": need_data["orgs"],
        })
        self.assertEqual(r_upd_ok.status, 200, r_upd_ok.text)
        st_now = state.load()
        self.assertTrue(rfgate.allowed(st_now))
        self.assertEqual(rules_ops.dry_run("gosuslugi.ru", device_id=self.did)["action"], "direct")

        pool_ex, snap = exits.current(st_now)
        dec = exits.decision(st_now, snap, pool_ex)
        cfg = xray.render(st_now, secrets.load(), pool_ex, ["203.0.113.10"], dec)
        xray.ru_guard(st_now, cfg)  # Must NOT raise or trip ru-guard.json!
        self.assertIsNone(ruguard.tripped())

        # 4) If rf_consent is stripped from state.json by hand, reorder & custom-list update refuse with 409 AND
        # xray.render fails closed with 0 ru_guard trips!
        st_strip = state.load()
        st_strip["gateway"].pop("rf_consent", None)
        st_strip["gateway"]["rules_priority"].pop("rf_consent", None)
        state.save(st_strip)

        cfg_closed = xray.render(state.load(), secrets.load(), pool_ex, ["203.0.113.10"], dec)
        xray.ru_guard(state.load(), cfg_closed)
        self.assertIsNone(ruguard.tripped())

        cur_order = [it["id"] for it in rules_ops.get_priority()["items"]]
        r_reord_409 = self.call("PUT", "/api/rules/priority", {"order": list(reversed(cur_order))})
        self.assertEqual(r_reord_409.status, 409)
        self.assertEqual((r_reord_409.json().get("data") or {}).get("need"), "rf_consent")

        r_list_409 = self.call("PUT", "/api/rules/lists/" + cl["id"], {"entries": "gosuslugi.ru\nmos.ru\n"})
        self.assertEqual(r_list_409.status, 409)
        self.assertEqual((r_list_409.json().get("data") or {}).get("need"), "rf_consent")

    def test_doh_nft_rules_include_inline_packet_counters(self):
        st = state.load()
        st["gateway"]["rules_doh"] = {"block_public": True}
        for fam in ("ip", "ip6"):
            only = rapply.nft_doh_only_rules(st, fam)
            both = rapply.nft_doh_rules(st, fam)
            self.assertEqual(only, both)
            self.assertEqual(len(only), 2)
            self.assertTrue(only[0].endswith("th dport 853 counter drop"), only[0])
            self.assertTrue(only[1].endswith("th dport 443 counter drop"), only[1])


class Kt2Bug4And5QuotaOpenWindowAndUserinfoTest(PanelCase):
    """BUG-KT2-4 [SERIOUS] & BUG-KT2-5 [MINOR]: open 5m window quota accounting, activity_keep=False, Subscription-Userinfo."""

    def setUp(self):
        super().setUp()
        st = state.load()
        st["engine"] = "nft"
        st.setdefault("gateway", {})["enabled"] = True
        u = model.add_user(st, "QuotaUser")
        d = model.add_device(st, u["id"], "QuotaWG")
        d["access"] = ["wg"]
        d["ips"] = {"wg": "10.77.0.2"}
        state.save(st)
        self.uid = u["id"]
        self.did = d["id"]

    def test_open_5m_window_counted_in_usage_cutoff_userinfo_and_mid_window_reset_without_bleed(self):
        now = 1765240050  # mid 5-minute bucket (bucket = 1765239900)
        bucket = (now // 300) * 300
        p_start, _ = limits.period_bounds("month", 1, now=now, z=UTC)

        # 1) Write 400 KB closed bucket at bucket - 300 into metrics.db
        w = metrics.open_writer()
        try:
            w.write_dev({"ts": bucket - 300, "rounds": 30, "secs": 300,
                         "rows": {self.did: [300, 120, 100000, 300000]}}, UTC)
        finally:
            w.close()

        # Configure 1 MB quota (1,000,000 B)
        limits.set_user_limits(self.uid, {"quota_bytes": 1000000, "period": "month", "reset_day": 1}, now=now, z=UTC)

        # 2) Simulate 700 KB in the OPEN 5-minute window (rx=50,000 client upload, tx=650,000 client download)
        os.makedirs(paths.gw_run_dir(), 0o700, exist_ok=True)
        util.atomic_write(paths.live_json(), json.dumps({
            "activity_ts": bucket - 300,
            "activity_open": {
                "w": bucket,
                "at": now - 5,
                "secs": 145,
                "cur": {self.did: [145, 90, 50000, 650000]},
            },
        }), 0o600)

        # Total = 400,000 (closed) + 700,000 (open) = 1,100,000 >= 1,000,000 -> immediate cutoff without 5m lag!
        st_doc = limits.user_status(self.uid, now=now, z=UTC)
        self.assertEqual(st_doc["used_rx"], 150000)
        self.assertEqual(st_doc["used_tx"], 950000)
        self.assertEqual(st_doc["used_bytes"], 1100000)
        self.assertTrue(st_doc["quota_exceeded"])

        # BUG-KT2-5: Subscription-Userinfo maps server rx (150,000) -> upload and server tx (950,000) -> download!
        hdr = limits.subscription_userinfo(self.uid, now=now, z=UTC)
        self.assertEqual(hdr, "upload=150000; download=950000; total=1000000; expire=0")

        ev_res = limits.evaluate_all(now=now, z=UTC, notify_fn=lambda *_a: None)
        self.assertIn(self.uid, ev_res["paused"])

        # 3) Reset quota MID-WINDOW (while 700 KB is still in open bucket!) -> usage drops to 0 immediately
        rst = limits.reset_quota(self.uid, now=now + 5, z=UTC, resume=True)
        self.assertEqual(rst["used_bytes"], 0)
        self.assertEqual(rst["offset_bytes"], 1100000)

        # 4) 2.5 minutes later, that exact 5-minute bucket closes (with +20 KB post-reset traffic: rx=55,000, tx=665,000)
        # and flushes into metrics.db, advancing live.json to bucket + 300 (empty):
        # Verify NO double-count and NO pre-reset bleed-over (used_bytes == 20,000, NOT 720,000)!
        w = metrics.open_writer()
        try:
            w.write_dev({"ts": bucket, "rounds": 30, "secs": 300,
                         "rows": {self.did: [300, 180, 55000, 665000]}}, UTC)
        finally:
            w.close()
        util.atomic_write(paths.live_json(), json.dumps({
            "activity_ts": bucket,
            "activity_open": {"w": bucket + 300, "at": bucket + 305, "secs": 5, "cur": {}},
        }), 0o600)

        after_flush = limits.user_status(self.uid, now=bucket + 310, z=UTC)
        self.assertEqual(after_flush["used_rx"], 5000)
        self.assertEqual(after_flush["used_tx"], 15000)
        self.assertEqual(after_flush["used_bytes"], 20000)

    def test_quotas_continue_accounting_to_dev_d1_without_online_timestamps_when_activity_keep_is_false(self):
        t0 = 1765240200  # start of 5-minute bucket
        st = state.load()
        st.setdefault("gateway", {})["activity"] = {"keep": False}
        state.save(st)
        self.assertFalse(model.activity_keep(state.load()))

        limits.set_user_limits(self.uid, {"quota_bytes": 500000, "period": "month", "reset_day": 1}, now=t0, z=UTC)
        self.assertTrue(limits.has_active_quotas())

        collect.MEM.act = None
        with mock.patch("kaskad.gw.hostprobe.clock", return_value={"synced": True}):
            # Round 1: baseline session counters (ACT-4)
            collect._activity_round(state.load(), [
                {"device": self.did, "kind": "wg", "ip": "198.51.100.10", "rx": 1000, "tx": 2000}
            ], now=t0 + 10)
            # Round 2 (same open 5m window): +120,000 rx, +450,000 tx = 570,000 B (> 500,000 quota!)
            collect._activity_round(state.load(), [
                {"device": self.did, "kind": "wg", "ip": "198.51.100.10", "rx": 121000, "tx": 452000}
            ], now=t0 + 20)
            self.assertIsNone(collect.LIVE.activity_open)  # No cardiogram exposure when activity_keep is off!

            # Even BEFORE the 5m flush, open-window activity.json enables immediate quota detection!
            mid_st = limits.user_status(self.uid, now=t0 + 25, z=UTC)
            self.assertEqual(mid_st["used_bytes"], 570000)
            self.assertTrue(mid_st["quota_exceeded"])

            # Round 3 (crosses 5m boundary -> flushes bytes_only=True into dev_d1 only!)
            collect._activity_round(state.load(), [
                {"device": self.did, "kind": "wg", "ip": "198.51.100.10", "rx": 121000, "tx": 452000}
            ], now=t0 + 310)

        with contextlib.closing(sqlite3.connect(paths.metrics_db())) as conn:
            d1_rows = conn.execute("SELECT on_s, act_s, rx, tx FROM dev_d1 WHERE dev = ?", (self.did,)).fetchall()
            m5_count = conn.execute("SELECT COUNT(*) FROM dev_m5").fetchone()[0]
            h1_count = conn.execute("SELECT COUNT(*) FROM dev_h1").fetchone()[0]
            node_count = conn.execute("SELECT COUNT(*) FROM dev_node").fetchone()[0]
        self.assertEqual(d1_rows, [(0, 0, 120000, 450000)])
        self.assertEqual((m5_count, h1_count, node_count), (0, 0, 0))

        post_st = limits.user_status(self.uid, now=t0 + 315, z=UTC)
        self.assertEqual(post_st["used_bytes"], 570000)
        self.assertTrue(post_st["quota_exceeded"])


class Kt2Bug2And3SiteTemplates409AndMonorepoSubdirTest(PanelCase):
    """BUG-KT2-2 [MINOR] & BUG-KT2-3 [MINOR]: 409 nokey on GET /api/site/templates & >32 MiB h5up_* monorepo subdir staging."""

    def test_get_site_templates_without_catalog_or_github_key_returns_409_needs_key(self):
        cat_p = site_tpl.catalog_path()
        if os.path.exists(cat_p):
            os.unlink(cat_p)
        with mock.patch.object(site_tpl, "_repo_roots", return_value=()), \
                mock.patch.object(ghkey, "current", return_value=("", None)):
            resp = self.call("GET", "/api/site/templates")
        self.assertEqual(resp.status, 409, resp.text)
        body = resp.json()
        self.assertFalse(body["ok"])
        self.assertIs(body["needs_key"], True)
        self.assertEqual(body["reason"], "nokey")
        self.assertEqual((body.get("data") or {}).get("needs_key"), True)
        self.assertEqual((body.get("data") or {}).get("reason"), "nokey")

    def test_monorepo_archive_over_32mb_extracts_target_subdir_only_and_deletes_temp_zip(self):
        sha = "a" * 40
        # Build a >32 MiB compressed .zip (~33.5 MiB) using an incompressible random blob in a sibling directory,
        # while the target subdir 'html5up-aerial' is < 2 KB!
        big_sibling = os.urandom(33 * 1024 * 1024 + 512 * 1024)
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_STORED) as zf:
            zf.writestr("html5up-" + sha + "/other-heavy-template/video.bin", big_sibling)
            zf.writestr(
                "html5up-" + sha + "/html5up-aerial/index.html",
                "<!doctype html><html><head><link rel=\"stylesheet\" href=\"assets/main.css\"></head>"
                "<body><h1>Aerial Studio</h1></body></html>\n",
            )
            zf.writestr("html5up-" + sha + "/html5up-aerial/assets/main.css", "body { background: #111; color: #eee; }\n")
        monorepo_zip = buf.getvalue()
        self.assertGreater(len(monorepo_zip), github_src.MAX_ARCHIVE_BYTES)

        class _StreamResp(object):
            def __init__(self, payload):
                self._buf = io.BytesIO(payload)
                self.headers = {"Content-Length": str(len(payload))}

            def read(self, n=-1):
                return self._buf.read(n)

            def __enter__(self):
                return self

            def __exit__(self, *_a):
                return False

        # 1) Without subdir (single-repo mode), >32 MiB archive is STILL rejected with reason='too_big'!
        with mock.patch.object(github_src, "_open_archive", return_value=_StreamResp(monorepo_zip)):
            with self.assertRaises(KaskadError) as cm_single:
                github_src.stage_github(self.w.runner, "https://github.com/html5up/monorepo", commit_sha=sha, sparse_path="")
            self.assertEqual(cm_single.exception.data.get("reason"), "too_big")

        # 2) With subdir ('html5up-aerial', as h5up_aerial passes via sparse_path), >32 MiB monorepo zip streams to a
        # 0600 temp file, extracts ONLY html5up-aerial (< 2 KB <= 32 MiB unpacked), deletes temp zip, and succeeds!
        fake_rec = ("h5up_aerial", "Aerial", "portfolio", "html5up", "CC BY 3.0", "", "Clean studio",
                    "https://github.com/html5up/monorepo", "html5up-aerial")
        with mock.patch.object(site_tpl, "index_fresh", return_value=True), \
                mock.patch.object(site_tpl, "_record", return_value=fake_rec), \
                mock.patch.object(github_src, "_open_archive", return_value=_StreamResp(monorepo_zip)):
            resp = self.call("POST", "/api/site/staging/github", {
                "template_id": "h5up_aerial",
                "commit_sha": sha,
            })
        self.assertEqual(resp.status, 200, resp.text)
        st_meta = resp.json()["staging"]
        self.assertEqual(st_meta["template_id"], "h5up_aerial")
        self.assertEqual(st_meta["file_count"], 2)
        self.assertLess(st_meta["extracted_bytes"], 4096)
        self.assertTrue(st_meta["scan"]["ok"])

        # Sibling 33.5 MiB blob was NEVER extracted, and temporary .staging-dl.* archive was deleted!
        staged_site = github_src.staging_site_dir()
        self.assertTrue(os.path.isfile(os.path.join(staged_site, "index.html")))
        self.assertFalse(os.path.exists(os.path.join(staged_site, "other-heavy-template")))
        parent_dir = os.path.dirname(github_src.staging_dir())
        leftover_dl = [n for n in os.listdir(parent_dir) if n.startswith(".staging-dl.")]
        self.assertEqual(leftover_dl, [])

        # 3) Security bounds on extracted subdir: unpacked subdir > MAX_UNPACKED_BYTES OR symlink inside subdir rejected!
        with mock.patch.object(github_src, "MAX_UNPACKED_BYTES", 64), \
                mock.patch.object(site_tpl, "index_fresh", return_value=True), \
                mock.patch.object(site_tpl, "_record", return_value=fake_rec), \
                mock.patch.object(github_src, "_open_archive", return_value=_StreamResp(monorepo_zip)):
            too_big_sub = self.call("POST", "/api/site/staging/github", {
                "template_id": "h5up_aerial",
                "commit_sha": sha,
            })
        self.assertEqual(too_big_sub.status, 400, too_big_sub.text)
        self.assertEqual((too_big_sub.json().get("data") or {}).get("reason"), "too_big")

        sym_buf = io.BytesIO()
        with zipfile.ZipFile(sym_buf, "w") as zf:
            zi = zipfile.ZipInfo("html5up-" + sha + "/html5up-aerial/evil_link")
            zi.create_system = 3
            zi.external_attr = (stat.S_IFLNK | 0o777) << 16
            zf.writestr(zi, "/etc/shadow")
        with self.assertRaises(KaskadError) as cm_sym:
            github_src.extract_zip_subdir(sym_buf.getvalue(), os.path.join(parent_dir, "sym-out"), "html5up-aerial")
        self.assertEqual(cm_sym.exception.data.get("detail"), "symlink")


class Kt2R2AndReleaseAuditRegressionsTest(PanelCase):
    """Z-REL-1 ([q27] muted exit events) and BUG-KT2-R2-1 (virgin Ubuntu 26.04 port-443 ss /proc race during _site_back)."""

    def test_z_rel_1_muted_exit_push_false_skips_webhooks_and_autopilot(self):
        from kaskad.ai import autopilot, store as ai_store
        from kaskad.notify import webhooks

        util.ensure_dir(os.path.dirname(webhooks.webhooks_path()), 0o700)
        util.atomic_write(webhooks.webhooks_path(), "[]\n", 0o600)
        ai_store.set_api_key("gemini", "AIzaSyAutopilotMuteTestKey1234567890")
        ai_store.save_config({"provider": "gemini", "mode": "autopilot"})

        wh_seen = []
        ap_seen = []
        with mock.patch.object(webhooks, "emit", side_effect=lambda ev, p: wh_seen.append((ev, p))), \
                mock.patch.object(autopilot, "enqueue_collector_events", side_effect=lambda evs, **kw: ap_seen.extend(evs)):
            # Muted [q27] exit has push=False -> 0 webhooks, 0 autopilot events
            collect._dispatch_published_events([
                {"kind": "exit_dead", "exit": "e-muted", "push": False, "args": {"name": "Muted-FI"}},
                {"kind": "exit_recovered", "exit": "e-muted", "push": False, "args": {"name": "Muted-FI"}},
            ])
            self.assertEqual(wh_seen, [])
            self.assertEqual(ap_seen, [])

            # Unmuted exit (push=True or omitted) still dispatches both
            collect._dispatch_published_events([
                {"kind": "exit_dead", "exit": "e-live", "push": True, "args": {"name": "Live-NL"}},
            ])
            self.assertEqual(len(wh_seen), 1)
            self.assertEqual(wh_seen[0][0], "exit.down")
            self.assertEqual(len(ap_seen), 1)
            self.assertEqual(ap_seen[0]["exit_id"], "e-live")

    def test_bug_kt2_r2_1_port443_reprobes_unnamed_xray_socket_and_site_back_retries(self):
        from kaskad.errors import ConflictError
        from kaskad.site import ops as sops

        st = state.empty()
        st["site"] = {"domain": "cover.example.com", "mode": "domain", "cert": "letsencrypt"}
        st["gateway"] = {
            "enabled": True,
            "inbounds": {
                "vless": {"enabled": True, "port": 443, "security": "reality"},
                "hy2": {"enabled": True, "port": 443},
            },
        }
        state.save(st)

        # 1) Simulate ss -Hltnup /proc startup race: probe 1 shows unnamed LISTEN *:443 (procs=[]),
        #    probe 2 resolves users:(("xray",pid=4242,fd=7)) -> port443(..., for_vless=True) must return free=True!
        ss_calls = {"n": 0}

        def fake_ss(_argv, _inp=None):
            ss_calls["n"] += 1
            if ss_calls["n"] == 1:
                return (0, "tcp   LISTEN 0      4096               *:443              *:*\n", "")
            return (0, 'tcp   LISTEN 0      4096               *:443              *:*    users:(("xray",pid=4242,fd=7))\n', "")

        from kaskad import sysrun

        r = sysrun.FakeRunner(binaries=("ss",))
        r.on(["ss"], fake_ss)
        p443 = sops.port443(st, r, for_vless=True)
        self.assertTrue(p443["free"], p443)
        self.assertIsNone(p443["who"])
        self.assertEqual(ss_calls["n"], 2)

        # 2) Simulate _site_back hitting transient tls_impossible/busy_443 on attempt 1 right after _finish
        #    restarted kaskad-gw-xray, then succeeding cleanly on attempt 2!
        import types

        ctx = types.SimpleNamespace(
            runner=r,
            state={"gateway": st["gateway"]},
            warnings=[],
            moved=[],
            log=lambda _m: None,
        )
        mode_attempts = []

        def fake_mode(_runner, val, yes=False, keep_site=False):
            mode_attempts.append((val, yes, keep_site))
            if len(mode_attempts) == 1:
                raise ConflictError("443 busy", data={"need": "tls_impossible", "reason": "busy_443"})
            cur = state.load()
            cur["site"]["mode"] = "site"
            state.save(cur)
            return {"ok": True, "warnings": []}

        fake_live = {"staging": False, "not_after": "2027-03-01T00:00:00Z", "names": ["cover.example.com"]}
        with mock.patch.object(sops, "_live", return_value=fake_live), \
                mock.patch.object(sops.certinfo, "expired", return_value=False), \
                mock.patch.object(sops.certinfo, "covers", return_value=True), \
                mock.patch.object(sops, "_finish", return_value=None), \
                mock.patch.object(sops, "mode", side_effect=fake_mode):
            backup._site_back(ctx, "cover.example.com", {"domain": "cover.example.com", "mode": "site", "staging": False})

        self.assertEqual(mode_attempts, [("site", True, False), ("site", True, False)])
        self.assertEqual(state.load()["site"]["mode"], "site")
        self.assertEqual(ctx.warnings, [])


if __name__ == "__main__":
    unittest.main()
