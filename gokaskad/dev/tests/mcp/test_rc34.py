"""Regression checks for the K3 3.4 MCP action schema, state mutations and HTTP transport."""
import json
from unittest.mock import patch

from kaskad import state
from kaskad.ai import dispatcher
from kaskad.gw import hostmon, policy, policy_ops
from kaskad.mcp import ext, server
from kaskad.panel import ai_api
from kaskad.panel.routes import Request
from kaskad.rules import ops
from tests.mcp.test_w2_2e_ai_mcp import _SandboxTestCase


class TestMcpActions34(_SandboxTestCase):
    def setUp(self):
        super().setUp()
        self.srv, self.catalog = dispatcher.get_mcp_runtime("ru")

    def call(self, name, **args):
        tool = self.catalog.tools[name]
        clean, _, _ = self.catalog.validate_call(tool, args, "ru")
        return ext.execute_handler(tool.handler, clean)

    def test_policy_edits_apply_to_tiers_and_preserve_untouched_properties(self):
        doc = policy.default_doc()
        doc["groups"].append(policy.default_group("g-123456", name="Additional"))
        doc["new_exits_group"] = "g-123456"
        doc["exit_prefs"] = {"e-123456789a": {"mute_notify": True}}
        doc["hint_seen"] = True
        st = {"gateway": {"exit_policy": doc}}
        with patch.object(state, "load", return_value=st), patch.object(policy_ops, "pool_ids", return_value=[]), \
                patch.object(policy_ops, "pool_rows", return_value=[]), patch.object(policy_ops, "_subs", return_value={}), \
                patch.object(policy_ops.R, "current", return_value=(8, st)), \
                patch.object(policy_ops, "run", side_effect=lambda runner, mutate, *a, **k: mutate(st)):
            name = "exit_balancer_manage"
            self.assertEqual(len(self.call(name, action="show")["groups"]), 2)
            self.assertEqual(self.call(name, action="show", group="g-123456")["groups"][0]["id"], "g-123456")
            self.call(name, action="set_mode", method="best_rtt", order="manual")
            self.call(name, action="probe_economy", pace="eco")
            new = policy.load(st)
            g = policy.group(new, "main")
            self.assertTrue(g["tiers"])
            for tier in g["tiers"]:
                self.assertEqual((tier["method"], tier["order"]), ("best_rtt", "manual"))
            self.assertEqual(policy.pace_of(g), "eco")
            self.assertEqual(new["new_exits_group"], "g-123456")
            self.assertIn("e-123456789a", policy.muted_exits(st))
            with patch.object(policy_ops, "reset", return_value={}) as reset:
                ext.execute_handler(self.catalog.tools[name].handler, {"action": "set_preset", "preset": "compat", "dry": True})
                self.assertEqual(reset.call_args.kwargs["want_rev"], 8)
                self.assertTrue(reset.call_args.kwargs["dry"])

    def test_consent_requires_both_words_and_shown_orgs(self):
        name = "rules_custom_lists"
        phrase = server.phrase_texts("rules.rf.consent")[0]
        args = {"action": "refresh", "id": "cl-1"}
        with patch.object(ops, "refresh_custom_list", return_value={"ok": True}) as refresh:
            for bad in ({"rf_consent": True}, {"confirm_not_rf": phrase}, {"orgs": "meta"},
                        {"confirm_not_rf": "yes", "orgs": "meta"}):
                result = ext.execute_handler(self.catalog.tools[name].handler, dict(args, **bad))
                self.assertFalse(result["ok"])
                self.assertEqual(result["code"], ext.errors.USAGE)
            refresh.assert_not_called()
            self.call(name, confirm_not_rf=phrase, orgs="meta", **args)
            rf = refresh.call_args.kwargs["rf"]
            self.assertTrue(rf["must_show"] and rf["confirm"])
            self.assertEqual(rf["orgs"], ["meta"])

    def test_threshold_and_ip_action_roundtrip(self):
        self.call("host_nic_drops", preset="5")
        self.assertEqual(hostmon.read_nic_drops_state(state.load()), "5")
        self.assertFalse(self.call("host_nic_drops", preset="5")["changed"])
        with patch.object(ext, "_call_set_user_limits", return_value={}) as setter:
            for action in ("notify", "warn", "pause"):
                self.call("user_limits_manage", user="ivan", action="set", ip_action=action)
                self.assertEqual(setter.call_args.args[2]["ip_action"], "pause" if action == "pause" else "warn")

    def test_daily_and_monthly_budgets_are_independent(self):
        name = "ai_mode_manage"
        self.assertFalse(self.call(name, action="set_budget")["ok"])
        self.call(name, action="set_budget", daily_token_limit=12000000)
        self.call(name, action="set_budget", monthly_token_limit=42000000)
        info = self.call(name, action="status")
        self.assertEqual((info["daily_token_limit"], info["monthly_token_limit"]), (12000000, 42000000))
        self.assertEqual(self.call(name, action="set_budget", monthly_token_limit=0)["monthly_token_limit"], 0)

    def test_http_batch_shape_and_visible_count(self):
        ai_api.set_bearer_verifier(lambda _: {"ok": True, "scopes": ["mcp:read"]})
        headers = {"authorization": "Bearer fixture"}
        def req(method, data=None):
            return Request(method, "/api/v1/mcp", headers=headers, body=json.dumps(data).encode())
        msg = {"jsonrpc": "2.0", "method": "ping", "id": 1}
        for batch in ([msg], [msg, dict(msg, id=2)]):
            resp = json.loads(ai_api.mcp_http_post(req("POST", batch)).body)
            self.assertEqual([r["id"] for r in resp], [m["id"] for m in batch])
        info = json.loads(ai_api.mcp_http_get(req("GET")).body)
        tools = json.loads(ai_api.mcp_http_post(req("POST", dict(msg, method="tools/list"))).body)["result"]["tools"]
        self.assertEqual(len(tools), info["tools_count"])
        self.assertNotIn("host_nic_drops", [r["name"] for r in tools])
