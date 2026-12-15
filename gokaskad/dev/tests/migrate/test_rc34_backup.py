"""Offline regression cases for the RC-34 backup and migration audit."""
import base64
import contextlib
import io
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
from unittest import mock

from kaskad import backup, paths, secrets, state, util
from kaskad.errors import ConflictError, KaskadError
from kaskad.gw import sys as gsys
from kaskad.gw.nodes import manage, store
from kaskad.migrate import rollback, ssh_auto
from kaskad.panel import api, auth, conf, routes, userpage
from kaskad.site import model as smodel
from tests.fakes_gw import install_parser, write_ru_pool, VLESS_A
from tests.fakes_nft import save_state
from tests.migrate.test_w2_2d_ssh_migrate import _MockTransport
from tests.test_backup import BackupCase, PW


def _db(path, value=None):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with contextlib.closing(sqlite3.connect(path)) as db:
        if value is not None:
            db.execute("CREATE TABLE IF NOT EXISTS sample (value)")
            db.execute("DELETE FROM sample")
            db.execute("INSERT INTO sample VALUES (?)", (value,))
            db.commit()
        return db.execute("SELECT value FROM sample").fetchone()[0]


class BackupAudit(BackupCase):
    def setUp(self):
        super().setUp()
        save_state([])
        self.runner = self.w.runner

    def test_no_actions_do_not_write_tokens_or_history(self):
        tok = Path(backup.api_tokens_json_path())
        tok.write_text('{"tokens":[{}]}')
        ai = backup.ai_memory_db_path()
        _db(ai, "incoming")
        doc = backup.payload(self.runner, ("mcp",))
        tok.unlink()
        _db(ai, "local")
        with mock.patch.object(backup, "take_snapshot") as snapshot:
            res = backup.apply(self.runner, doc, agents=False)
            snapshot.assert_not_called()
        self.assertEqual(res["parts"], [])
        self.assertFalse(tok.exists())
        self.assertEqual(_db(ai), "local")

    def test_undo_returns_databases_and_removes_new_credentials(self):
        tok = Path(backup.api_tokens_json_path())
        tok.write_text('{"tokens":[{}]}')
        ai = backup.ai_memory_db_path()
        metrics = Path(paths.metrics_db())
        _db(ai, "incoming")
        _db(metrics, "imported metrics")
        secrets.set("ai.oauth.example", "incoming")
        doc = backup.payload(self.runner, ("gateway",))
        tok.unlink()
        metrics.unlink()
        _db(ai, "local")
        secrets.delete("ai.oauth.example")
        pv = backup.preview(self.runner, doc)
        self.assertIn("API", pv["parts"][0]["text"])
        self.assertIn("OAuth", pv["parts"][0]["text"])
        res = backup.apply(self.runner, doc)
        self.assertTrue(tok.exists())
        self.assertEqual(_db(ai), "incoming")
        self.assertEqual(_db(metrics), "imported metrics")
        self.assertIn(backup.F_AI_MEMORY_DB, backup.read_snapshot(res["backup"])["files"])
        backup.undo(self.runner, path=res["backup"])
        self.assertFalse(tok.exists())
        self.assertFalse(metrics.exists())
        self.assertEqual(_db(ai), "local")
        self.assertNotIn("ai.oauth.example", secrets.load())

    def test_failure_after_last_stage_restores_password_panel_and_missing_token(self):
        tok = Path(backup.api_tokens_json_path())
        tok.write_text('{"tokens":[{}]}')
        util.atomic_write(auth.password_path(), '{"sample":"incoming"}')
        doc = backup.payload(self.runner, ("panel",))
        tok.unlink()
        util.atomic_write(auth.password_path(), '{"sample":"original"}')
        with mock.patch.object(backup, "_finalize_panel_restore", side_effect=[OSError("disk"), None]):
            with self.assertRaises(KaskadError) as err:
                backup.apply(self.runner, doc, restore_certs=True)
        self.assertIn("Вернул как было", str(err.exception))
        self.assertFalse(tok.exists())
        self.assertFalse(Path(conf.config_path()).exists())
        self.assertEqual(Path(auth.password_path()).read_text(), '{"sample":"original"}')

    def test_incomplete_rollback_is_never_reported_as_success(self):
        doc = backup.payload(self.runner, ("panel",))
        with mock.patch.object(backup, "_finalize_panel_restore", side_effect=[OSError("disk"), None]), \
                mock.patch.object(backup, "_restore_originals", side_effect=OSError("disk")):
            with self.assertRaises(KaskadError) as err:
                backup.apply(self.runner, doc)
        self.assertNotIn("Вернул как было", str(err.exception))

    def test_site_promotion_failure_and_undo_preserve_bytes_and_cert_links(self):
        root = Path(paths.site_root())
        root.mkdir(parents=True)
        index = root / "index.html"
        index.write_text("incoming")
        bundle = backup._site_bundle_export()
        index.write_text("local")
        rename = os.rename

        def fail_stage(src, dst):
            if ".kaskad-site-restore-" in str(src):
                raise OSError("promote")
            rename(src, dst)

        with mock.patch("os.rename", fail_stage), self.assertRaises(OSError):
            backup._site_bundle_import(bundle)
        self.assertEqual(index.read_text(), "local")
        domain = "vpn.example.com"
        live = Path(smodel.live_dir(domain))
        live.mkdir(parents=True)
        key = live / "privkey.pem"
        key.symlink_to("example.pem")
        doc = {"files": {backup.F_STATE: json.dumps({"site": {"domain": domain}}),
                         backup.F_LE_BUNDLE: "{}", backup.F_SITE_BUNDLE: bundle}}
        path = backup.take_snapshot(self.runner, ("site",), incoming=doc, restore_certs=True)
        key.unlink()
        key.write_text("new")
        backup._site_bundle_import(bundle)
        self.assertEqual(index.read_text(), "incoming")
        backup.undo(self.runner, path=path)
        self.assertEqual(index.read_text(), "local")
        self.assertEqual(os.readlink(key), "example.pem")

    def test_cli_closed_and_blank_stdin_refuse_export_plain_requires_flag(self):
        target = Path(self.root) / "out.kbk"
        with mock.patch.dict(os.environ, {backup.PASS_ENV: ""}):
            for data in ("", "\n"):
                with mock.patch("sys.stdin", io.StringIO(data)):
                    rc, _, _ = self.run_json("backup", "export", "--file", str(target))
                    self.assertNotEqual(rc, 0)
                    self.assertFalse(target.exists())
            with mock.patch("sys.stdin", io.StringIO("")):
                rc, _, _ = self.run_json("backup", "export", "--file", str(target), "--no-password")
                self.assertEqual(rc, 0)
                self.assertEqual(backup.header_of(target.read_text())[0]["cipher"], "none")
            with mock.patch("sys.stdin", io.StringIO(PW + "\n")):
                rc, _, _ = self.run_json("backup", "export", "--file", str(target))
                self.assertEqual(rc, 0)
                self.assertEqual(backup.header_of(target.read_text())[0]["cipher"], "aes-256-cbc")

    def test_nodes_and_ru_pool_independently_trigger_restore(self):
        nid = "n-a1b2c3d4"
        store.add_node({"id": nid, "host": "192.0.2.12", "state": "ready", "bound": True})
        Path(store.node_dir(nid)).mkdir(exist_ok=True)
        Path(store.key_file(nid)).write_text("fixture")
        doc = backup.payload(self.runner, ("exits",))
        shutil.rmtree(store.base())
        with mock.patch.object(backup, "_nodes_import", return_value=0):
            with self.assertRaises(KaskadError):
                backup.apply(self.runner, doc)
        res = backup.apply(self.runner, doc)
        self.assertEqual(store.load()["nodes"][0]["id"], nid)
        self.assertEqual(Path(store.key_file(nid)).read_text(), "fixture")
        backup.undo(self.runner, path=res["backup"])
        self.assertFalse(store.exists())
        self.assertFalse(Path(store.key_file(nid)).exists())
        install_parser()
        write_ru_pool([VLESS_A])
        doc = backup.payload(self.runner, ("exits",))
        write_ru_pool([])
        self.assertEqual(backup.apply(self.runner, doc)["parts"], ["exits"])
        self.assertEqual(Path(paths.egress_up_ru()).read_text().strip(), VLESS_A)

    def test_export_limits_and_ai_exclusion_in_ui(self):
        secrets.set("ai.oauth.test", "fixture")
        secrets.set("mcp.tokens", [{"id": "incoming"}])
        _db(backup.ai_memory_db_path(), "do not copy")
        util.atomic_write(backup.ai_conf_path(), '{"settings":"fixture"}')
        util.atomic_write(backup.api_tokens_json_path(), '{"tokens":[{}]}')
        body = {"password": "", "parts": ["gateway"], "include_ai": False, "include_api_tokens": False}
        request = lambda: routes.Request("POST", "/", body=json.dumps(body).encode())
        with mock.patch.object(backup, "AI_MEMORY_DB_MAX", 4096):
            out = json.loads(api.backup_export(request()).body)
            doc = backup.unseal(self.runner, out["file"])
            values = json.loads(doc["files"][backup.F_SECRETS])["values"]
            self.assertNotIn("ai.oauth.test", values)
            self.assertNotIn("mcp.tokens", values)
            for rel in (backup.F_AI_CONF, backup.F_AI_MEMORY_DB, backup.F_API_TOKENS):
                self.assertNotIn(rel, doc["files"])
            self.assertTrue(backup.preview(self.runner, doc)["ok"])
            self.assertTrue(backup.apply(self.runner, doc)["ok"])
        with mock.patch.object(backup, "FILE_MAX", 256):
            with self.assertRaises(routes.HttpError):
                api.backup_export(request())
            out = Path(self.root) / "too-big.kbk"
            with self.assertRaises(KaskadError):
                backup.export(self.runner, PW, path=str(out))
            self.assertFalse(out.exists())
        del body["password"]
        with self.assertRaises(routes.HttpError):
            api.backup_export(request())

    def test_gateway_without_tokens_preserves_both_local_stores(self):
        self.ok("gw", "user", "add", "Fixture")
        tok = Path(backup.api_tokens_json_path())
        tok.write_text('{"tokens":[{"id":"incoming"}]}')
        secrets.set("mcp.tokens", [{"id": "incoming"}])
        secrets.set("ai.key.test", "incoming")
        doc = backup.payload(self.runner, ("gateway",), include_api_tokens=False)
        values = json.loads(doc["files"][backup.F_SECRETS])["values"]
        self.assertNotIn("mcp.tokens", values)
        self.assertNotIn(backup.F_API_TOKENS, doc["files"])
        self.assertEqual(values["ai.key.test"], "incoming")
        tok.write_text('{"tokens":[{"id":"local"}]}')
        secrets.set("mcp.tokens", [{"id": "local"}])
        secrets.set("ai.key.test", "local")
        self.assertNotIn("API", backup.preview(self.runner, doc)["parts"][0]["text"])
        res = backup.apply(self.runner, doc)
        self.assertEqual(res["parts"], ["gateway"])
        self.assertEqual(secrets.get("ai.key.test"), "incoming")
        self.assertEqual(secrets.get("mcp.tokens"), [{"id": "local"}])
        self.assertEqual(json.loads(tok.read_text()), {"tokens": [{"id": "local"}]})
        backup.undo(self.runner, path=res["backup"])
        self.assertEqual(secrets.get("ai.key.test"), "local")
        self.assertEqual(secrets.get("mcp.tokens"), [{"id": "local"}])

    def test_mcp_fallback_without_api_file_is_previewed_imported_and_undone(self):
        secrets.set("mcp.tokens", [{"id": "incoming"}])
        secrets.set("ai.key.test", "incoming")
        doc = backup.payload(self.runner, ("gateway",), include_ai=False)
        self.assertNotIn(backup.F_API_TOKENS, doc["files"])
        secrets.set("mcp.tokens", [{"id": "local"}])
        secrets.set("ai.key.test", "local")
        self.assertIn("API", backup.preview(self.runner, doc)["parts"][0]["text"])
        res = backup.apply(self.runner, doc)
        self.assertEqual(secrets.get("mcp.tokens"), [{"id": "incoming"}])
        self.assertEqual(secrets.get("ai.key.test"), "local")
        backup.undo(self.runner, path=res["backup"])
        self.assertEqual(secrets.get("mcp.tokens"), [{"id": "local"}])

    def test_legacy_gateway_without_ai_or_mcp_keeps_local_credentials(self):
        self.ok("gw", "user", "add", "Fixture")
        doc = backup.payload(self.runner, ("gateway",))
        self.assertNotIn("exclude_ai", doc["manifest"])
        util.atomic_write(backup.ai_conf_path(), '{"settings":"local"}')
        local = {"ai.key.test": "local", "ai.oauth.test": "local", "mcp.tokens": [{"id": "local"}]}
        for key, value in local.items():
            secrets.set(key, value)
        secrets.set("dev.old.password", "obsolete")
        res = backup.apply(self.runner, doc)
        self.assertEqual(res["parts"], ["gateway"])
        for key, value in local.items():
            self.assertEqual(secrets.get(key), value)
        self.assertNotIn("dev.old.password", secrets.load())
        self.assertEqual(json.loads(Path(backup.ai_conf_path()).read_text()), {"settings": "local"})

    def test_gateway_does_not_attach_local_ai_keys_to_imported_settings(self):
        self.ok("gw", "user", "add", "Fixture")
        util.atomic_write(backup.ai_conf_path(), '{"settings":"incoming"}')
        doc = backup.payload(self.runner, ("gateway",))
        util.atomic_write(backup.ai_conf_path(), '{"settings":"local"}')
        secrets.set("ai.key.test", "local")
        res = backup.apply(self.runner, doc)
        self.assertNotIn("ai.key.test", secrets.load())
        backup.undo(self.runner, path=res["backup"])
        self.assertEqual(secrets.get("ai.key.test"), "local")

    def test_legacy_check_refuses_ipv6_before_any_changes(self):
        fwd = state.normalize_forward({"proto": "tcp", "port": 444, "to": "2001:db8::1", "to_port": 445})
        save_state([fwd])
        with self.assertRaises(ConflictError):
            rollback.legacy_lines([fwd], "eth0", {}, {})
        with mock.patch.object(rollback.scan_mod, "collect") as scan:
            with self.assertRaises(ConflictError):
                rollback.run(self.runner)
            rc, doc, err = self.run_json("migrate", "rollback", "--to-legacy", "--check")
            self.assertNotEqual(rc, 0)
            self.assertIn("2001:db8::1", str(doc) + err)
            scan.assert_not_called()
        self.assertEqual(state.load()["engine"], "nft")


class SshAudit(BackupCase):
    def setUp(self):
        super().setUp()
        save_state([])
        self.runner = self.w.runner
        self.manager = ssh_auto.SshMigrationManager(_MockTransport)
        for key in ("fail_at", "probe_facts", "gate_event", "reached_event"):
            setattr(_MockTransport, key, None)
        _MockTransport.events = []
        util.atomic_write(paths.script_copy(), "# inert installer fixture", 0o700)
        self.args = dict(host="198.51.100.42", password="fixture-login", runner=self.runner,
                         self_ips={"203.0.113.5"}, _sync=True)
        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(mock.patch.object(manage, "gw_ips_default", return_value=(["203.0.113.5"], [])))
        stack.enter_context(mock.patch("kaskad.notify.webhooks.emit_lifecycle"))

    def test_os_gate_precedes_install(self):
        _MockTransport.probe_facts = dict(uid=0, arch="amd64", os_id="ubuntu", os_ver="22.04",
                                          mem_mb=2048, disk_free_mb=4096)
        result = self.manager.start(**self.args)
        self.assertEqual(result["state"], "failed")
        self.assertIn("24.04", result["job"]["error"])
        self.assertNotIn("install_k3", [e[0] for e in _MockTransport.events])
        for ver in ("24.04", "26.04"):
            self.assertTrue(ssh_auto.validate_probe_facts(dict(_MockTransport.probe_facts, os_ver=ver))["clean"])

    def test_failed_key_switch_cleans_up_through_original_session(self):
        first, second = mock.Mock(), mock.Mock()
        first.call.return_value = (0, b"")
        first.once.return_value = (0, b"", "")
        second.call.return_value = (1, b"")
        transport = ssh_auto.OpenSshTransport("198.51.100.42", 22, "fixture")
        self.addCleanup(transport.close)
        transport.host_key = {"type": "fixture"}
        with mock.patch.object(transport, "_gen_ephemeral_key", return_value="fixture"), \
                mock.patch.object(ssh_auto.sshc, "Session", side_effect=[first, second]):
            with self.assertRaises(KaskadError):
                transport.bootstrap_auth(password_buf=ssh_auto.SecretBuffer("fixture"))
        first.once.assert_called_once()
        self.assertIn(transport.key_tag, first.once.call_args[0][0])
        first.close.assert_called_once()
        second.close.assert_called_once()

    def test_installed_target_is_not_claimed_as_clean_after_service_stop(self):
        transport = ssh_auto.OpenSshTransport("198.51.100.42", 22, "fixture")
        self.addCleanup(transport.close)
        transport._sess = mock.Mock()
        transport._sess.once.return_value = (0, b"", "")
        self.manager._job = {"state": "running", "steps": []}
        self.manager._rollback_on_abort("transfer", transport, False, {}, "", "failed", True)
        script = transport._sess.once.call_args[0][0][-1]
        self.assertIn("kaskad-panel.service", script)
        self.assertIn("backup undo", script)
        self.assertFalse(self.manager._job["rolled_back"])
        self.assertIn(ssh_auto.tr("backup.mig.alert.leftovers"), self.manager._job["alert"])

    def test_bot_paused_before_start_on_target_and_resumed_on_failure(self):
        unit = "kaskad-bot.service"
        util.atomic_write(paths.config(), 'BOT_TOKEN="fixture"\n')
        gsys.write_unit(unit, "[Install]\nWantedBy=multi-user.target\n")
        gsys.systemd(self.runner, "enable", unit)
        gsys.systemd(self.runner, "start", unit)

        def fail(**kwargs):
            self.assertFalse(gsys.unit_active(self.runner, unit))
            self.assertFalse(gsys.unit_enabled(self.runner, unit))
            raise KaskadError("target bot failed")

        with mock.patch.object(_MockTransport, "finalize_target", side_effect=fail) as finalize:
            result = self.manager.start(**self.args)
        finalize.assert_called_once()
        self.assertEqual(result["state"], "failed")
        self.assertTrue(gsys.unit_active(self.runner, unit))
        self.assertTrue(gsys.unit_enabled(self.runner, unit))
        gsys.systemd(self.runner, "stop", unit)
        doc = backup.payload(self.runner, ("bot",))
        os.unlink(gsys.unit_path(unit))
        backup.apply(self.runner, doc, restore_certs=True)
        self.assertTrue(os.path.exists(gsys.unit_path(unit)))
        self.assertFalse(gsys.unit_active(self.runner, unit))

    def test_target_bot_only_starts_with_token(self):
        for token, expected in (("", []), ("fixture", ["enable", "start", "is-active"])):
            util.atomic_write(paths.config(), 'BOT_TOKEN="%s"\n' % token)
            with mock.patch.object(sys, "stdin", io.StringIO("{}")), mock.patch.object(sys, "path", list(sys.path)), \
                    mock.patch.object(subprocess, "run") as run, contextlib.redirect_stdout(io.StringIO()):
                exec(ssh_auto._REMOTE_FINALIZE_PY, {})
            self.assertEqual([c[0][0][1] for c in run.call_args_list], expected)

    def test_wizard_rejects_missing_exit_files_on_target(self):
        store.add_node({"id": "n-00000001", "host": "198.51.100.11", "bound": True})
        with mock.patch.object(_MockTransport, "transfer_and_restore",
                               return_value={"ok": True, "parts": ["exits"], "exits": {"nodes": 0}}):
            result = self.manager.start(**self.args)
        self.assertEqual(result["state"], "failed")
        self.assertNotIn("finalize_target", [e[0] for e in _MockTransport.events])

    def test_continue_after_restart_rechecks_health_and_writes_both_lists(self):
        nid = "n-00000001"
        store.add_node({"id": nid, "host": "198.51.100.11", "bound": True, "state": "ready", "docker_user_lock": True})
        util.atomic_write(store.key_file(nid), "fixture", 0o600)
        synced = {"ok": True, "synced": [{"node": nid}]}
        with mock.patch.object(manage, "sync_all_docker_user", return_value=synced) as sync:
            first = self.manager.start(**self.args)
            self.assertTrue(first["job"]["cutover_pending"])
            progress = Path(self.manager._progress_path())
            self.assertNotIn("fixture-login", progress.read_text())
            self.assertEqual(progress.stat().st_mode & 0o777, 0o600)
            fresh = ssh_auto.SshMigrationManager(_MockTransport)
            self.assertTrue(fresh.status()["job"]["cutover_pending"])
            with self.assertRaises(KaskadError):
                fresh.finalize_cutover()
            with mock.patch.object(_MockTransport, "scan_host", return_value={"fp": "changed"}), \
                    mock.patch.object(_MockTransport, "bootstrap_auth") as auth_call:
                with self.assertRaises(KaskadError):
                    fresh.finalize_cutover(password="fixture")
                auth_call.assert_not_called()
            _MockTransport.fail_at = "health"
            with self.assertRaises(KaskadError):
                fresh.finalize_cutover(password="fixture")
            self.assertEqual(sync.call_count, 1)
            _MockTransport.fail_at = None
            result = fresh.finalize_cutover(password="fixture")
            self.assertFalse(result["job"]["cutover_pending"])
            expected = {"v4": [self.args["host"]], "v6": []}
            self.assertEqual(sync.call_args[0][0], expected)
            self.assertIn(("finalize_target", expected), _MockTransport.events)
            again = ssh_auto.SshMigrationManager(_MockTransport)
            self.assertFalse(again.finalize_cutover()["job"]["cutover_pending"])
            self.assertEqual(sync.call_count, 2)

    def test_subscription_http_response_required_even_when_panel_unit_active(self):
        token = userpage.new_token()
        user = "u-abcdef01"
        with mock.patch.object(gsys, "unit_active", return_value=True), \
                mock.patch.object(userpage, "_stored_sub_tokens", return_value={user: token}), \
                mock.patch.object(ssh_auto.http.client, "HTTPConnection") as http:
            response = http.return_value.getresponse.return_value
            response.status = 200
            response.getheader.return_value = "text/plain; charset=utf-8"
            response.read.return_value = base64.b64encode(b"fixture")
            wanted = ssh_auto._required_health()
            self.assertEqual(wanted["user"], user)
            self.assertNotIn(token, json.dumps(wanted))
            self.assertTrue(ssh_auto._target_ready(wanted))
            response.status = 503
            self.assertFalse(ssh_auto._target_ready(wanted))
            response.status = 200
            response.read.return_value = b""
            self.assertFalse(ssh_auto._target_ready(wanted))
