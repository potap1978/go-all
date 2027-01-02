"""Local provider tool flow. A private task can request Pro, never consent to DNS."""
import json
from unittest.mock import patch

from kaskad.ai import dispatcher, providers, store
from kaskad.exit_providers import exit_tasks, pilot
from tests.mcp import test_ai_exit_provider as provider_tests
from tests.mcp.test_w2_2e_ai_mcp import _SandboxTestCase

DOMAIN = "k3-test.example.com"
ARGS = dict(action="create_exit", provider="adminvps", product="govless", count=1, domain=DOMAIN)


class TestProviderPro(_SandboxTestCase):
    def setUp(self):
        super().setUp()
        store.set_api_key("gemini", "fake-key")

    def chat(self, *calls, prompt="Prepare the requested Pro exit"):
        turns = [provider_tests.tool_turn(*calls), {"text": "Check the private task.", "usage": {"total_tokens": 7}}]
        with patch.object(providers, "chat_completion", side_effect=turns) as chat, \
                patch.object(dispatcher, "create_confirmation_ticket", side_effect=AssertionError("MCP approval")), \
                patch.object(dispatcher, "_invoke_mcp_tool", side_effect=AssertionError("unexpected MCP")):
            result = dispatcher.chat_turn(prompt, channel="telegram:77", lang="en")
        self.messages = chat.call_args_list[-1].args[0]
        self.schema = next(t["inputSchema"] for t in chat.call_args_list[0].kwargs["tools"]
                           if t["name"] == provider_tests.TOOL)
        return result

    def test_subdomain_proposal_becomes_a_private_task_without_leaking_into_status(self):
        result = self.chat(ARGS)
        self.assertTrue(result["ok"])
        self.assertEqual(set(self.schema["properties"]["mode"]["enum"]), {"lite", "pro"})
        self.assertNotIn("dns_consent", self.schema["properties"])
        self.assertNotIn("mode", dispatcher._provider_schema(True)["inputSchema"]["properties"])
        key = result["exit_task"]
        job = exit_tasks.get(key)
        self.assertEqual((job["domain"], job["mode"], job["state"]), (DOMAIN, "pro", "ready"))
        self.assertNotIn("approval_id", job)
        self.assertNotIn(DOMAIN, json.dumps(self.messages))
        self.assertNotIn(DOMAIN, json.dumps(result))
        self.assertNotIn(DOMAIN, json.dumps(store.load_config()["last_step"]))
        status = dispatcher._invoke_provider(dict(action="exit_status", job_id=key), "en")
        self.assertTrue(status["ok"])
        self.assertEqual(status["data"]["job"]["mode"], "pro")
        self.assertNotIn(DOMAIN, json.dumps(status))
        self.assertNotIn("host", status["data"]["job"])

    def test_reject_an_implicit_downgrade_in_the_same_turn(self):
        invalid = dict(action="create_exit", provider="adminvps", mode="pro")
        lite = dict(invalid, mode="lite")
        with patch.object(pilot, "prepare") as prepare:
            result = self.chat(invalid, lite)
            self.assertNotIn("exit_task", result)
            self.assertTrue(all(t["blocked"] for t in result["trace"]))
            prepare.assert_not_called()

    def test_first_call_cannot_ignore_an_explicit_request_for_a_pro_exit(self):
        with patch.object(pilot, "prepare") as prepare:
            result = self.chat(dict(action="create_exit", provider="adminvps", mode="lite"))
            self.assertNotIn("exit_task", result)
            self.assertIn("subdomain", self.messages[-1]["content"])
            prepare.assert_not_called()

    def test_russian_spoken_pro_mode_cannot_turn_into_lite(self):
        for prompt in ("Сделай про режим", "Установи с субдоменом", "Выход в режиме Про"):
            with self.subTest(prompt=prompt), patch.object(pilot, "prepare") as prepare:
                result = self.chat(dict(action="create_exit", provider="adminvps"), prompt=prompt)
                self.assertTrue(result["trace"][0]["blocked"])
                prepare.assert_not_called()

    def test_require_exactly_one_server_with_an_owner_subdomain_and_no_privileged_args(self):
        for valid in (ARGS, dict(ARGS, mode="pro"), dict(action="create_exit", provider="aeza", mode="lite")):
            self.assertEqual(dispatcher._provider_risk(valid), "destructive")
        for override in (dict(count=2), dict(mode="lite"), dict(mode="other"), dict(domain="example.com"),
                         dict(domain="https://k3-test.example.com"), dict(domain=""), dict(domain=None),
                         dict(approval_id="a"*64), dict(dns_consent=True), dict(ipv4="1.1.1.1"), dict(host="1.1.1.1")):
            with self.subTest(override=override):
                self.assertEqual(dispatcher._provider_risk(dict(ARGS, **override)), "blocked")
        self.assertEqual(dispatcher._provider_risk(dict(action="exit_status", mode="pro")), "blocked")
        self.assertEqual(dispatcher._provider_risk(dict(action="create_exit", provider="aeza", mode="pro")), "blocked")

    def test_private_review_crosses_the_queue_with_exact_dns_consent_and_no_worker(self):
        from kaskad.bot import handlers_ai
        from kaskad.exit_providers import control
        from tests.mcp.test_w2_2e_ai_mcp import _DummyBotApp, _DummyBotCfg, _DummyCtx

        ctx = _DummyCtx(_DummyBotApp(_DummyBotCfg(77)), 77, 77)
        ctx.message_id = 42
        key = self.chat(ARGS)["exit_task"]
        name = "k3-123456789abc.example.com"
        with control._db() as db:
            job = pilot._latest(db, key)
            job.update(state="awaiting", step="order", name=name, _epoch=pilot._EPOCH, approval_id="a"*64,
                       quote=dict(name=name, label="VPS FI", term="month", price="349.00",
                                  currency="RUB", os="Ubuntu 24.04", ram_mb="2000"))
            pilot._save(db, job)
        with patch.object(pilot, "_launch", side_effect=AssertionError("no worker")), \
                patch.object(pilot, "_enabled", return_value=True):
            old = dict(op="approve", job_id=key, approval_id="a"*64, accept_terms=True, ip_consent=True)
            self.assertFalse(pilot.handle(old)["ok"])
            handlers_ai.cb_providers(ctx, "prov:exit:" + key)
            message, buttons = ctx.edited[-1]
            self.assertIn(DOMAIN, message)
            self.assertNotIn("_bot_command", exit_tasks.get(key))
            button = buttons["inline_keyboard"][0][0]["callback_data"]
            handlers_ai.cb_providers(ctx, button)
            self.assertEqual(exit_tasks.get(key)["_bot_command"]["op"], "approve")
            self.assertTrue(exit_tasks.tick()["ok"])
            job = exit_tasks.get(key)
            self.assertEqual(job["_dns_consent"], DOMAIN)
            self.assertIs(job["_ip_consent"], True)
            self.assertNotIn("approval_id", job)
            handlers_ai.cb_providers(ctx, button)
            self.assertNotIn("_bot_command", exit_tasks.get(key))
