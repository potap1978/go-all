"""Offline tests for rule notifications. No bot token, network, downloads or test server."""
import json
from types import SimpleNamespace
from unittest import mock

from kaskad import state
from kaskad.bot import monitor
from kaskad.bot.lang import use_lang
from kaskad.bot.telegram import NetworkError
from kaskad.rules import custom, store
from tests.helpers import RootCase


class RuleAlertsTest(RootCase):
    def setUp(self):
        super().setUp()
        self.app = SimpleNamespace(clock=lambda: 1800000000, cfg=SimpleNamespace(chat_id=42, token=True),
                                   api=mock.Mock(), note_error=mock.Mock())
        self.row = {"id": "cl-00000001", "kind": "remote", "name": "<news> & More",
                    "url": "https://example.org/private", "auto_update": True}
        self.st = state.empty()
        self.st["gen"] = 2
        self.gw = self.st.setdefault("gateway", {})
        self.gw["inbounds"] = {"wg": {"port": 51820}}
        self.gw["rules"] = {"default": "all_exit"}
        self.gw[custom.STATE_KEY] = [self.row]
        self.gw["notify"] = {"push": {}}
        self.mon = monitor.Monitor(self.app, sync=True)

    def run_tick(self, **switches):
        self.gw["notify"]["push"].update(switches)
        state.save(self.st)
        self.mon.rf_tick()

    def texts(self):
        calls = self.app.api.send_message.call_args_list
        for call in calls:
            self.assertEqual(call.args[0], 42)
            self.assertEqual(call.args[2]["inline_keyboard"][0][0]["callback_data"], "gwl")
        return [call.args[1] for call in calls]

    def test_failures_deduplicated_recovery_and_no_private_fields(self):
        self.row["last_error"] = "malformed response https://example.org/private"
        store.save_status({"ok": False, "error": "server detail"})
        self.run_tick()
        self.mon = monitor.Monitor(self.app, sync=True)
        self.run_tick()
        text, = self.texts()
        self.assertIn("&lt;news&gt; &amp; More", text)
        self.assertIn("каталог", text)
        self.assertNotIn("private", text)
        self.assertNotIn("server detail", text)
        self.row["last_error"] = None
        store.save_status({"ok": True})
        self.run_tick()
        self.row["last_error"] = "failed again"
        self.run_tick()
        self.assertEqual(len(self.texts()), 2)
        self.assertNotIn("каталог", self.texts()[-1])

    def test_off_suppresses_and_does_not_replay_stale_alerts(self):
        self.row.update(last_error="bad", rf_orgs=["meta"], rf_pending_orgs=["meta"])
        self.run_tick(rules_rf=False, rules_list_fail=False)
        self.run_tick(rules_rf=True, rules_list_fail=True)
        self.assertEqual(self.texts(), [])
        self.row["rf_orgs"].append("fbk")
        self.run_tick()
        self.run_tick()
        text, = self.texts()
        self.assertIn("⚠РФ", text)
        self.assertNotIn("Не удалось", text)

    def test_legacy_ext_then_state_precedence_and_consent_switch(self):
        self.write("/etc/kaskad/panel/notify_ext.json", json.dumps({"push": {"rules_rf": False,
                                                                          "rules_list_fail": False}}))
        self.gw["rules"]["default"] = "ru_direct"
        self.row["last_error"] = "bad"
        self.run_tick()
        self.assertEqual(self.texts(), [])
        self.gw["rules"]["default"] = "all_exit"
        self.row["last_error"] = None
        self.run_tick()
        self.gw["rules"]["default"] = "ru_direct"
        self.row["last_error"] = "bad again"
        self.run_tick(rules_rf=True, rules_list_fail=True)
        self.assertIn("Россия напрямую", self.texts()[0])
        self.assertEqual(len(self.texts()), 2)

    def test_no_gateway_manual_sources_and_unrelated_warnings(self):
        store.save_status({"ok": False})
        self.gw.pop("inbounds")
        self.row.update(last_error="bad", rf_orgs=["meta"])
        self.run_tick()
        self.gw["inbounds"] = {"wg": {"port": 51820}}
        self.row["kind"] = "manual"
        store.save_status({"ok": True, "warnings_msg": [{"code": "rules.update.text_used"}]})
        self.run_tick()
        self.assertEqual(self.texts(), [])

    def test_invalid_org_field_and_disabled_auto_update_are_silent(self):
        self.row.update(last_error="bad", rf_orgs="meta", auto_update="false")
        self.run_tick()
        self.row.update(rf_orgs=[], auto_update=False)
        self.run_tick()
        self.assertEqual(self.texts(), [])

    def test_catalog_independent_from_remote_rf_and_retry_after_quiet(self):
        self.row.update(rf_orgs=["meta"])
        store.save_status({"ok": False})
        with mock.patch.object(monitor, "is_quiet_hours_now", return_value=True):
            self.run_tick(rules_rf=False, rules_list_fail=True)
            self.assertEqual(self.texts(), [])
        self.run_tick(rules_rf=True)
        self.run_tick()
        text, = self.texts()
        self.assertIn("каталог", text)
        self.assertNotIn("⚠РФ", text)

    def test_quiet_rechecks_critical_bypass_and_recovery(self):
        self.row.update(last_error="bad", rf_orgs=["meta"])
        with mock.patch.object(monitor, "is_quiet_hours_now", return_value=True):
            self.write("/etc/kaskad/panel/notify_ext.json", '{"quiet_hours":{"critical_bypass":false}}')
            self.run_tick()
            self.assertEqual(self.texts(), [])
            self.write("/etc/kaskad/panel/notify_ext.json", '{"quiet_hours":{"critical_bypass":true}}')
            self.run_tick()
            self.assertIn("⚠РФ", self.texts()[0])
        self.row["last_error"] = None
        self.run_tick()
        self.assertEqual(len(self.texts()), 1)

    def test_send_failure_retries_partial_catalog_failure_in_english(self):
        store.save_status({"ok": True, "warnings_msg": [{"code": "rules.update.geoip_failed"}]})
        self.app.api.send_message.side_effect = [NetworkError("sendMessage", "offline"), None]
        with use_lang("en"):
            self.run_tick()
            self.mon = monitor.Monitor(self.app, sync=True)
            self.run_tick()
            self.run_tick()
        self.assertEqual(len(self.texts()), 2)
        self.assertIn("Built-in rule catalog", self.texts()[-1])
