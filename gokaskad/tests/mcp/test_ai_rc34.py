"""Offline regressions for the 3.4 AI and MCP review. All credentials, devices and provider replies are fixtures."""
import json
import threading
import time
from unittest.mock import Mock, patch

from kaskad import state
from kaskad.ai import autopilot as ap, dispatcher as d, memory, providers, store
from kaskad.bot import handlers_ai
from kaskad.gw import collect, exits, model, policy, policy_ops
from kaskad.mcp import ext, server
from kaskad.panel import ai_api
from kaskad.panel.routes import Request
from tests.mcp.test_w2_2e_ai_mcp import _DummyBotApp, _DummyBotCfg, _DummyCtx, _SandboxTestCase


E1, E2 = "e-1111111111", "e-2222222222"
EVENT = {"kind": "exit_down", "exit_id": E1}
SUCCESS = {"ok": True, "data": {"ok": True}, "images": []}


def turn(tool, **args):
    return {"tool_calls": [{"name": tool, "arguments": args, "id": "one"}]}


class TestAiGuard(_SandboxTestCase):
    def setUp(self):
        super().setUp()
        store.set_api_key("gemini", "fixture")
        store.save_config({"cloud_use_proxy": False, "mode": "operator"})
        self.srv, self.catalog = d.get_mcp_runtime("en")

    def test_only_commands_request_autonomy_and_voices_cannot_bypass_consent(self):
        store.save_config({"mode": "helper"})
        with patch.object(providers, "metered_chat_completion", return_value={"text": "OK"}) as llm:
            for question in ("Что такое режим автопилота?", "Do not enable autopilot", "Enable autopilot?",
                             "Как работает режим автопилот?", "Не включи автопилот случайно"):
                self.assertIsNone(d.chat_turn(question)["confirm_card"])
            self.assertEqual(llm.call_count, 5)
        for scope in ("safe", "readonly", "all_confirm"):
            store.save_config({"voice_scope": scope})
            result = d.chat_turn("Встань на автопилот!", source="voice", lang="en")
            self.assertEqual(store.load_config()["mode"], "helper")
            self.assertEqual(bool(result["confirm_card"]), scope == "all_confirm")
        self.assertTrue(d.resolve_confirmation(result["confirm_card"]["cid"], lang="en")["ok"])
        self.assertEqual(store.load_config()["mode"], "autopilot")
        self.assertEqual(d.chat_turn("Сними автопилот")["mode"], "operator")
        store.add_tokens(2000000)
        self.assertTrue(d.chat_turn("enable autopilot")["budget_exhausted"])
        self.assertEqual(store.load_config()["mode"], "operator")

    def test_readers_only_get_read_actions_without_secret_tools(self):
        original = self.catalog.tools_list()
        readonly = self.catalog.tools_list(scopes=["mcp:read"])
        reader, _ = d.get_mcp_runtime("en", scopes=["mcp:read"])
        self.assertEqual(readonly, reader.m_tools_list({})["tools"])
        for schema in readonly:
            tool = self.catalog.tools[schema["name"]]
            self.assertFalse(tool.secret)
            self.assertTrue(schema["annotations"]["readOnlyHint"])
            if tool.by_action:
                props = schema["inputSchema"]["properties"]
                granted = {v.name for v in tool.variants() if ext.required_scope_for(tool, v) == "mcp:read"}
                self.assertEqual(granted, set(props["action"]["enum"]))
                self.assertNotIn("confirm", props)
        self.assertEqual(original, self.catalog.tools_list())
        helper = {s["name"]: s for s in d._select_tools_for_turn(self.catalog, "page", mode="helper")}
        self.assertIn("rules_custom_lists", helper)
        self.assertNotIn("device_issue", helper)
        self.assertNotIn("delete", helper["rules_custom_lists"]["inputSchema"]["properties"]["action"]["enum"])
        self.assertEqual(d.classify_tool_call(self.catalog, "rules_custom_lists", {"action": "list"}), "readonly")
        self.assertEqual(d.classify_tool_call(self.catalog, "device_issue", {}), "destructive")
        self.assertEqual(d.classify_tool_call(self.catalog, "rules_custom_lists", {"action": "invalid"}), "blocked")

    def test_config_and_qr_only_returned_to_admin_without_model_or_memory(self):
        cmd = turn("device_issue", device="phone")
        secret = "PRIVATE_SYNTHETIC_PROFILE"
        fake = {"ok": True, "items": [{"filename": "phone.conf", "body": secret, "png_b64": "iVBORw0KGgo="}]}
        with patch.object(self.srv.bridge, "run", return_value=fake) as bridge:
            for mode, source in (("helper", "text"), ("operator", "voice")):
                store.save_config({"mode": mode, "voice_scope": "readonly"})
                with patch.object(providers, "metered_chat_completion", side_effect=[cmd, {"text": "no"}]) as llm:
                    res = d.chat_turn("phone", source=source, lang="en")
                self.assertIsNone(res["confirm_card"])
                self.assertNotIn(secret, str(llm.call_args_list))
                bridge.assert_not_called()
            with patch.object(providers, "metered_chat_completion", return_value=cmd) as llm:
                res = d.chat_turn("phone", lang="en")
                bridge.assert_not_called()
                done = d.resolve_confirmation(res["confirm_card"]["cid"], lang="en")
            self.assertEqual(llm.call_count, 1)
            self.assertNotIn(secret, str(llm.call_args_list))
            self.assertTrue(done["ok"], done.get("reply"))
            self.assertEqual(done["deliveries"], [{"name": "phone.conf", "body": secret}])
            self.assertEqual(len(done["images"]), 1)
            self.assertEqual(done["data"], {"ok": True, "issued": True})
            self.assertNotIn(secret, str(memory.recent_messages()))
            self.assertNotIn(secret, str(store.load_config()))

    def test_route_fallback_and_delete_scope_only_after_click(self):
        for name in ("user_add", "device_add", "exit_move"):
            self.assertEqual(d.classify_tool_call(self.catalog, name, {"direct_ok": True}), "destructive")
        for name in ("user_add", "device_add"):
            self.assertEqual(d.classify_tool_call(self.catalog, name, {"fail": "direct"}), "destructive")
        args = dict(name="Person", route="pool", fail="direct", direct_ok=True)
        with patch.object(d, "_invoke_mcp_tool", return_value=SUCCESS) as invoke, \
                patch.object(providers, "metered_chat_completion", return_value=turn("user_add", **args)):
            blocked = d.chat_turn("add", source="voice", lang="en")
            self.assertEqual(blocked["trace"][0]["denied"], "voice_safe")
            card = d.chat_turn("add", lang="en")["confirm_card"]
            self.assertNotIn("direct_ok", card["arguments"])
            self.assertIn("bypass", card["summary"])
            invoke.assert_not_called()
            self.assertTrue(d.resolve_confirmation(card["cid"], lang="en")["ok"])
            self.assertTrue(invoke.call_args.args[2]["direct_ok"])
        st = state.load()
        st["gateway"].update(users=[{"id": "u-11111111", "name": "Person"}],
                             devices=[{"id": "d-11111111", "user": "u-11111111", "name": "phone"}],
                             routes={"default": {"via": "pool", "fail": "direct"}})
        state.save(st)
        self.assertEqual(d.classify_tool_call(self.catalog, "user_add", {"route": "pool"}), "destructive")
        card = d.create_confirmation_ticket("user_delete", {"user": "Person", "with_devices": True,
                                                          "confirm_with_devices": "with_devices"}, lang="en")
        self.assertIn("d-11111111", card["summary"])
        self.assertNotIn("confirm_with_devices", card["arguments"])
        st["gateway"]["devices"].append({"id": "d-22222222", "user": "u-11111111", "name": "tablet"})
        state.save(st)
        with patch.object(d, "_invoke_mcp_tool", return_value=SUCCESS) as invoke:
            self.assertFalse(d.resolve_confirmation(card["cid"])["ok"])
            invoke.assert_not_called()

    def test_hmac_covers_execution_arguments_and_summary(self):
        for mutation in ({"arguments": {"user": "B"}}, {"raw_arguments": {"user": "B"}}, {"summary": "Other"}):
            cid = d.create_confirmation_ticket("user_delete", {"user": "A"})["cid"]
            docs = d._load_confirms_unlocked()
            docs[cid].update(mutation)
            d._save_confirms_unlocked(docs)
            with patch.object(d, "_invoke_mcp_tool") as invoke:
                self.assertFalse(d.resolve_confirmation(cid)["ok"])
                invoke.assert_not_called()

    def test_sha_and_human_only_rf_phrase(self):
        sha = "b" * 40
        card = d.create_confirmation_ticket("site_decoy_guard", {"action": "promote", "confirm_sha": sha,
                                                                "confirm": "untrusted"}, lang="en")
        self.assertIn(sha, card["summary"])
        self.assertNotIn("confirm", card["arguments"])
        with patch.object(d, "_invoke_mcp_tool", return_value=SUCCESS) as invoke:
            self.assertTrue(d.resolve_confirmation(card["cid"], lang="en")["ok"])
            self.catalog.validate_call(self.catalog.tools[card["tool"]], invoke.call_args.args[2], "en")
            self.assertEqual(invoke.call_args.args[2]["confirm"], sha)
        with patch.object(server, "rf_block", return_value={"block": "Review", "orgs": ["first", "second"]}):
            card = d.create_confirmation_ticket("rules_consent", {"confirm_not_rf": "model", "orgs": "other"}, lang="en")
        self.assertEqual(card["block"], "Review")
        self.assertNotIn("confirm_not_rf", card["arguments"])
        def post(phrase):
            req = Request("POST", "/api/gw/ai/confirm", body=json.dumps(
                dict(cid=card["cid"], approve=True, phrase=phrase, lang="en")).encode())
            return json.loads(ai_api.ai_confirm(req).body)
        with patch.object(d, "_invoke_mcp_tool", return_value=SUCCESS) as invoke:
            self.assertTrue(post("model")["phrase_required"])
            invoke.assert_not_called()
            self.assertTrue(post(card["phrase"])["ok"])
            self.assertFalse(post(card["phrase"])["ok"])
            args = invoke.call_args.args[2]
            self.assertEqual(args["orgs"], "first,second")
            self.assertEqual(args["confirm_not_rf"], card["phrase"])
            self.catalog.validate_call(self.catalog.tools[card["tool"]], args, "en")

    def test_telegram_group_cannot_access_hosting_or_private_history(self):
        memory.append_message("assistant", "PRIVATE_BALANCE")
        cfg = _DummyBotCfg(admin_id=44)
        cfg.chat_id = -21
        ctx = _DummyCtx(_DummyBotApp(cfg), -21, 44)
        with patch.object(d, "_invoke_provider") as invoke, \
                patch.object(providers, "metered_chat_completion",
                             return_value=turn("exit_provider_request", action="status")) as llm:
            handlers_ai.handle_text(ctx, "group query")
        invoke.assert_not_called()
        self.assertNotIn("PRIVATE_BALANCE", str(llm.call_args))
        self.assertNotIn("group query", str(memory.recent_messages()))
        self.assertNotIn("exit_provider_request", [x["name"] for x in llm.call_args.kwargs["tools"]])
        self.assertNotIn("memory_search", [x["name"] for x in llm.call_args.kwargs["tools"]])
        self.assertNotIn("PRIVATE_BALANCE", str(ctx.sent))
        self.assertTrue(ctx.sent)

    def test_memory_compacted_before_prompt_and_disabled_after_reset(self):
        for i in range(12):
            memory.append_message("user", "OLD-%d" % i, ts=int(time.time()) - 2200 + i)
        with patch.object(providers, "metered_chat_completion", return_value={"text": "ok"}) as llm:
            d.chat_turn("resume")
        old = [m for m in llm.call_args.args[0] if m["content"].startswith("OLD-")]
        self.assertEqual(len(old), 6)
        store.save_config({"last_voice": {"text": "private"}})
        memory.clear_memory()
        self.assertIsNone(store.load_config()["last_voice"])
        memory.append_message("user", "secret history")
        store.save_config({"memory_enabled": False})
        store.reset_ai_settings()
        self.assertFalse(store.load_config()["memory_enabled"])
        self.assertEqual(memory.recent_messages(), [])
        store.save_config({"memory_enabled": True})
        self.assertEqual(memory.recent_messages()[0]["content"], "secret history")

    def test_chatgpt_never_uses_compatible_host_and_key_probe_calls_model(self):
        address = "https://example.invalid/v1"
        store.set_api_key("openai", "fixture")
        store.save_config({"model": "model-1", "base_url": address})
        store.set_oauth_bundle("openai", {"access_token": "session"}, activate_provider=True)
        self.assertEqual(store.load_config()["base_url"], "")
        self.assertEqual(store.load_config()["model"], store.DEFAULT_OPENAI_CODEX_MODEL)
        with patch.object(providers, "_fetch_openai_codex_models", return_value=(["demo"], True)), \
                patch.object(providers, "_chat_openai_codex_oauth", return_value={"text": "ok"}), \
                patch.object(providers, "_http_call", side_effect=AssertionError("unexpected endpoint")):
            self.assertEqual(providers.list_models()["models"], ["demo"])
            self.assertEqual(providers.chat_completion([])["text"], "ok")
            with self.assertRaises(providers.ProviderError):
                providers.list_models(base_url=address)
        cfg = store.save_config({"auth_mode": "api_key"})
        self.assertEqual((cfg["model"], cfg["base_url"]), ("model-1", address))
        cfg = store.save_config({"base_url": ""})
        self.assertNotIn("openai", cfg["base_urls_by_provider"])
        with patch.object(providers, "list_models", return_value={"models": ["other"]}), \
                patch.object(providers, "chat_completion", return_value={"text": "", "usage": {"total_tokens": 7}}) as chat:
            with self.assertRaises(providers.ProviderError):
                providers.test_connection(model="model-1")
            self.assertEqual(chat.call_args.kwargs["model"], "model-1")
            self.assertNotIn("device_issue", [x["name"] for x in chat.call_args.kwargs["tools"]])
            self.assertEqual(store.load_config()["tokens_today"], 7)


class TestEventGuard(_SandboxTestCase):
    def setUp(self):
        super().setUp()
        store.set_api_key("gemini", "fixture")
        store.save_config({"mode": "autopilot"})

    def test_no_speculative_or_dry_rollbacks(self):
        for call, ok in ((turn("exit_group_regroup", group="main", dry=True), True),
                         (turn("exit_mute_manage", action="list"), True),
                         (turn("exit_mute_manage", action="mute", id=E1), False)):
            with patch.object(providers, "metered_chat_completion", side_effect=[call, {"text": "ok"}]), \
                    patch.object(d, "_invoke_mcp_tool", return_value=dict(SUCCESS, ok=ok)):
                result = ap.on_collector_events([EVENT], cooldown_sec=0)
            self.assertFalse(result["acted"])
            self.assertIsNone(result["rollback_id"])
            self.assertIsNone(ap.latest_rollback())
        self.assertFalse(ap.rollback_action()["ok"])

    def test_compare_actual_fields_and_report_partial_completion(self):
        notify = Mock()
        cmd = turn("exit_mute_manage", action="mute", id=E1)
        with patch.object(providers, "metered_chat_completion", side_effect=[cmd, providers.ProviderError("failure")]):
            result = ap.on_collector_events([EVENT], notify_fn=notify, cooldown_sec=0)
        self.assertTrue(result["acted"])
        self.assertTrue(result["partial"])
        self.assertIn(E1, result["report"])
        self.assertIn("failure", result["report"])
        notify.assert_called_once_with(result)
        self.assertTrue(policy.exit_mute_notify(state.load(), E1))
        self.assertIsNone(ap.record_manual_snapshot("exit_mute_manage", {"id": E1, "action": "mute"}))
        self.assertTrue(ap.rollback_action(result["rollback_id"])["ok"])
        self.assertFalse(ap.rollback_action(result["rollback_id"])["ok"])
        self.assertFalse(policy.exit_mute_notify(state.load(), E1))

    def test_health_must_be_current_enabled_and_in_same_group(self):
        pool = [{"id": eid, "kind": "awg"} for eid in (E1, E2)]
        st = {}
        now = time.time()
        rows = {E2: dict(alive=True, state="ok")}
        snap = {"at": now, "exits": rows}
        with patch.object(state, "load", return_value=st), patch.object(policy_ops, "pool_rows", return_value=pool), \
                patch.object(exits, "load_snapshot", return_value=snap):
            self.assertTrue(ap._has_healthy_alternative_exit(E1))
            for manual in ("standby", "maintenance"):
                model.set_exit(st, E2, manual=manual)
                self.assertFalse(ap._has_healthy_alternative_exit(E1))
            model.set_exit(st, E2, manual=None)
            rows[E2]["state"] = "unknown"
            self.assertFalse(ap._has_healthy_alternative_exit(E1))
            rows[E2]["state"] = "ok"
            snap["at"] -= 1000
            self.assertFalse(ap._has_healthy_alternative_exit(E1))
            snap["at"] = now
            pol = policy.default_doc()
            pol["groups"] = [policy.default_group(exits=[E1]), policy.default_group("g-abcdef", exits=[E2])]
            with patch.object(policy_ops, "_base", return_value=pol):
                self.assertFalse(ap._has_healthy_alternative_exit(E1))

    def test_collector_returns_while_model_waits_and_old_epoch_never_writes(self):
        start, release = threading.Event(), threading.Event()

        def delayed(*args, **kwargs):
            start.set()
            release.wait(3)
            return turn("exit_mute_manage", action="mute", id=E1)

        with patch.object(providers, "metered_chat_completion", side_effect=delayed) as chat, \
                patch.object(d, "_invoke_mcp_tool") as invoke:
            try:
                collect._dispatch_published_events([{"kind": "exit_degraded", "exit": E1}])
                self.assertTrue(start.wait(1))
                worker = ap._WORKER
                self.assertTrue(worker.is_alive())
                for _ in range(4):
                    collect._dispatch_published_events([{"kind": "exit_degraded", "exit": E1}])
                self.assertEqual(len(ap._PENDING), 1)
                store.save_config({"mode": "helper"})
                store.save_config({"mode": "autopilot"})
            finally:
                release.set()
                if ap._WORKER is not None:
                    ap._WORKER.join(2)
            self.assertIsNone(ap._WORKER)
            invoke.assert_not_called()
            self.assertEqual(chat.call_count, 1)
