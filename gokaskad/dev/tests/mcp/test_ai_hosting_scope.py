"""Check what the model actually receives, including a change of topic in the same conversation."""
import json
import time
from unittest.mock import patch

from kaskad.ai import dispatcher, hosting_instructions as policy, providers, store
from kaskad.exit_providers import pilot
from tests.mcp import test_ai_exit_provider as sandbox
from tests.mcp.test_w2_2e_ai_mcp import _SandboxTestCase


class HostingScope(_SandboxTestCase):
    def setUp(self):
        super().setUp()
        store.set_api_key("gemini", "fake-key")

    def test_scope_is_recomputed_from_the_latest_request(self):
        for channel in ("web", "telegram:99"):
            with self.subTest(channel=channel), patch.object(
                    providers, "chat_completion", return_value={"text": "OK", "usage": {"total_tokens": 1}}) as model:
                for prompt, expected in [
                        ("Покажи нагрузку на сервере", ""), ("Добавь пользователя на сервер", ""),
                        ("Нужна новая нода выхода", "setup"), ("AdminVPS", "setup"), ("k3-test.example.org", "setup"),
                        ("Сколько клиентов сейчас в сети?", ""), ("продолжай", ""),
                        ("Открой DNS в AdminVPS", "account"), ("Check my Aeza balance", "account"),
                        ("Add an hourly VPS in Finland", "setup"), ("What time is it?", "")]:
                    result = dispatcher.chat_turn(prompt, channel=channel, lang="ru")
                    self.assertTrue(result["ok"], result)
                    sent = model.call_args
                    system = sent.args[0][0]["content"]
                    schema = next((t for t in sent.kwargs["tools"] if t["name"] == sandbox.TOOL), None)
                    self.assertEqual(bool(schema), bool(expected), prompt)
                    self.assertEqual(policy.SETUP in system, expected == "setup", prompt)
                    self.assertEqual(policy.ACCOUNT in system, bool(expected), prompt)
                    if expected != "setup":
                        self.assertNotIn("create_exit", json.dumps(schema))
                        self.assertNotIn("goInstaller", system)
                    self.assertNotIn(policy.SETUP, str(sent.args[0][1:]))

    def test_only_recent_followups_by_same_owner_can_inherit(self):
        previous = dict(ts=time.time(), channel="telegram:10", role="user", content="Закажи новый сервер")
        for change in ({"ts": 0}, {"channel": "web"}, {"channel": "telegram:11"}, {"role": "assistant"}):
            self.assertEqual(policy.scope("Продолжай", "telegram:10", [dict(previous, **change)]), "")
        self.assertEqual(policy.scope("Продолжай", "telegram:10", [previous]), "setup")
        self.assertEqual(policy.scope("Добавь новый выход", "telegram_group"), "")
        self.assertEqual(policy.scope("Открой вкладку CloudVPS"), "account")
        self.assertEqual(policy.scope("Add an A record at AdminVPS"), "account")

    def test_routine_maintenance_and_hosting_clarifications(self):
        for text in ("Расскажи про режим стримера", "Настрой уведомления на сервере",
                     "Сделай проверку сервера", "Создай пользователя на новом сервере", "I need server logs"):
            self.assertEqual(policy.scope(text), "", text)
        self.assertEqual(policy.scope("Добавь А-запись для сервера"), "account")
        history = []
        for text in ("Хочу VPS в Финляндии", "на AdminVPS", "за 349 рублей", "Pro"):
            self.assertEqual(policy.scope(text, "web", history), "setup", text)
            history.append(dict(ts=time.time(), role="user", channel="web", content=text))
        self.assertEqual(policy.scope("Расскажи про режим стримера", "web", history), "")

    def test_unrelated_turn_cannot_replay_tool_from_previous_request(self):
        call = sandbox.tool_turn(dict(action="create_exit", provider="adminvps", mode="lite"))
        with patch.object(providers, "chat_completion", side_effect=[call, {"text": "OK"}]), \
                patch.object(pilot, "prepare") as prepare:
            reply = dispatcher.chat_turn("Сколько пользователей онлайн?")
            self.assertTrue(reply["trace"][0]["blocked"])
            prepare.assert_not_called()
