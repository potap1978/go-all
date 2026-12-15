"""The model can ask the local provider queue for public results, never approve."""

import json
import time
from unittest.mock import Mock, patch

from kaskad.ai import autopilot, dispatcher, providers, store
from kaskad.bot import handlers_ai, registry
from kaskad.exit_providers import aeza, aeza_adapter, control
from kaskad.gw.nodes import store as node_store
from tests.mcp.test_w2_2e_ai_mcp import _DummyBotApp, _DummyBotCfg, _DummyCtx, _SandboxTestCase


TOOL = "exit_provider_request"
JOB = "abcdef0123456789"
NODE = "n-0123abcd"


def tool_turn(*args):
    return {
        "usage": {"total_tokens": 9},
        "tool_calls": [{"id": str(index), "name": TOOL, "arguments": arg} for index, arg in enumerate(args)],
    }


class TestProviderRequests(_SandboxTestCase):
    def setUp(self):
        super().setUp()
        store.set_api_key("gemini", "test-key")
        self.worker = Mock()
        request = patch.object(control, "ai_request", self.worker)
        request.start()
        self.addCleanup(request.stop)

    def chat(self, *turns, channel="web", source="text"):
        responses = list(turns) + [{"text": "Done", "usage": {"total_tokens": 5}}]
        with patch.object(providers, "chat_completion", side_effect=responses) as llm, \
                patch.object(dispatcher, "create_confirmation_ticket", side_effect=AssertionError("MCP approval")), \
                patch.object(dispatcher, "_invoke_mcp_tool", side_effect=AssertionError("unexpected MCP")):
            res = dispatcher.chat_turn("Check services for a new exit", source=source, channel=channel, lang="en")
        self.schema = next(t["inputSchema"] for t in llm.call_args_list[0].kwargs["tools"] if t["name"] == TOOL)
        self.messages = llm.call_args_list[-1].args[0]
        self.assertIsNone(res["confirm_card"])
        return res

    def test_new_exit_has_one_shared_task_in_web_and_telegram(self):
        from kaskad.exit_providers import exit_tasks
        request = dict(action="create_exit", provider="aeza", country="FI", product="govless",
                       max_price="4.20", currency="RUB")
        result = self.chat(tool_turn(request))
        self.assertIn("create_exit", self.schema["properties"]["action"]["enum"])
        self.assertEqual(result["exit_task"], exit_tasks.get()["job_id"])
        self.assertEqual(exit_tasks.get()["state"], "ready")
        self.assertTrue(exit_tasks.get()["auto_pick"])
        self.assertNotIn("approval_id", exit_tasks.get())
        follow = self.chat(tool_turn(dict(action="exit_status", job_id=result["exit_task"])), channel="telegram")
        self.assertEqual(follow["exit_task"], result["exit_task"])
        for action in ("approve", "trust", "approve_hourly", "recover", "retry_ip"):
            self.assertEqual(dispatcher._provider_risk(dict(action=action, job_id=result["exit_task"])), "blocked")
        self.worker.assert_not_called()

    def test_website_tabs_are_named_read_only_destinations_for_web_only(self):
        guides = [dict(action="guide", provider="adminvps", operation="cabinet"),
                  dict(action="guide", provider="adminvps", operation="dns_a"),
                  dict(action="guide", provider="cloudvps", operation="cabinet")]
        reply = self.chat(tool_turn(*guides, guides[0]))
        self.assertEqual(reply.get("browser_tabs"), [dict(provider=g["provider"], section=g["operation"]) for g in guides])
        self.assertNotIn("browser_tabs", self.chat(tool_turn(*guides), channel="telegram"))
        self.worker.assert_not_called()

    def test_queue_then_check_public_result_in_both_channels(self):
        for channel in ("web", "telegram"):
            self.worker.reset_mock()
            self.worker.side_effect = [{"ok": True, "job": {"job_id": JOB, "state": "queued"}},
                                       {"ok": True, "job": {"provider": "adminvps", "account_id": "team_1", "result": {"services_count": 3}}}]
            res = self.chat(tool_turn({"action": "services", "account_id": "team_1"}),
                            tool_turn({"action": "status", "job_id": JOB}), channel=channel)
            self.assertTrue(res["ok"])
            self.assertEqual(self.worker.call_count, 2)
            self.worker.assert_any_call(lang="en", action="services", account_id="team_1")
            self.worker.assert_any_call(lang="en", action="status", job_id=JOB)
            replies = [json.loads(m["content"]) for m in self.messages if m["role"] == "tool"]
            self.assertEqual(replies[0]["job"]["job_id"], JOB)
            self.assertEqual(replies[1]["job"]["result"]["services_count"], 3)
            self.assertNotIn("approve", self.schema["properties"]["action"]["enum"])

    def test_status_is_scoped_to_selected_provider_and_profile(self):
        profiles = [{"provider": "cloudvps", "account_id": "home"}, {"provider": "aeza", "account_id": "home"},
                    {"provider": "aeza", "account_id": "work"}, {"provider": "other", "account_id": "home"}]
        self.worker.return_value = {"ok": True, "sessions": profiles, "jobs": profiles}
        self.chat(tool_turn(dict(action="status", provider="aeza", account_id="home")))
        answer = json.loads(self.messages[-1]["content"])
        self.assertEqual(answer["sessions"], [profiles[1]])
        self.assertEqual(answer["jobs"], [profiles[1]])
        self.assertEqual(self.schema["properties"]["provider"]["enum"], ["adminvps", "cloudvps", "aeza"])
        self.worker.return_value = {"ok": True, "job": profiles[0]}
        self.chat(tool_turn(dict(action="status", provider="aeza", account_id="home", job_id=JOB)))
        self.assertFalse(json.loads(self.messages[-1]["content"])["ok"])
        for provider in ("cloudvps", "aeza", "adminvps"):
            self.worker.reset_mock()
            self.chat(tool_turn(dict(action="balance", provider=provider, account_id="home")))
            self.worker.assert_called_once_with(lang="en", action="balance", provider=provider, account_id="home")

    def test_no_mcp_entry_point_or_ai_ticket_can_approve(self):
        with patch.object(control, "decide") as decide:
            for scopes in (None, ["mcp:read", "mcp:operator"]):
                server, catalog = dispatcher.get_mcp_runtime("en", scopes=scopes)
                for name in (TOOL, "exit_provider_decision", "exit_provider_approve"):
                    self.assertNotIn(name, catalog.tools)
                    self.assertNotIn(name, catalog.extended_tools)
                    args = {"action": "approve", "approve": True, "job_id": JOB}
                    self.assertFalse(dispatcher._invoke_mcp_tool(server, name, args)["ok"])
                    self.assertEqual(dispatcher.classify_tool_call(catalog, name, args), "blocked")
            ticket = dispatcher.create_confirmation_ticket(TOOL, {"action": "approve", "job_id": JOB})
            self.assertFalse(dispatcher.resolve_confirmation(ticket["cid"], approve=True)["ok"])
            decide.assert_not_called()
        self.worker.assert_not_called()

    def test_drafts_can_only_use_control_entry_point(self):
        self.worker.return_value = {"ok": True, "state": "awaiting_approval"}
        for args in (dict(action="order", target="approved_template", count=10),
                     dict(action="change_ip", target=NODE), dict(action="delete", target=NODE)):
            self.worker.reset_mock()
            self.assertTrue(self.chat(tool_turn(args))["trace"][0]["ok"])
            self.worker.assert_called_once_with(lang="en", **args)

    def test_unknown_fields_approval_and_unsafe_targets_rejected(self):
        rejected = [
            {"action": "approve", "job_id": JOB}, {"action": "order", "target": "basic", "approve": True},
            {"action": "delete", "target": NODE, "confirm": True}, {"action": "status", "job_id": "other"},
            {"action": "services", "url": "https://example.org"}, {"action": "login"},
            {"action": "status", "lang": "en"}, {"action": "change_ip", "target": "203.0.113.1"},
            {"action": "delete", "target": "n-123"}, {"action": "order", "target": "https://example.org"},
            {"action": "order", "target": "basic", "count": True},
            {"action": "order", "target": "basic", "count": 11},
            {"action": "invoices", "count": 2}, {"action": "status", "account_id": "../../other"},
            {"action": "balance", "provider": "unknown"}, {"action": "session_check", "password": "x"},
        ]
        result = self.chat(tool_turn(*rejected))
        self.assertEqual(len(result["trace"]), len(rejected))
        self.assertTrue(all(r["blocked"] for r in result["trace"]))
        self.worker.assert_not_called()

    def test_helper_and_limited_dictation_cannot_submit_drafts(self):
        for mode, scope, source in (("helper", "all_confirm", "text"), ("operator", "readonly", "voice"),
                                    ("operator", "safe", "voice")):
            store.save_config(dict(mode=mode, voice_scope=scope))
            answer = self.chat(tool_turn({"action": "order", "target": "basic"}), source=source)
            self.assertFalse(answer["trace"][0]["ok"])
            self.assertNotIn("order", self.schema["properties"]["action"]["enum"])
            self.assertIn("estimate", self.schema["properties"]["action"]["enum"])
            self.assertIn("target", self.schema["properties"])
        self.worker.assert_not_called()
        self.worker.return_value = {"ok": True}
        self.chat(tool_turn({"action": "status"}), source="voice")
        self.worker.assert_called_once_with(lang="en", action="status")

    def test_plans_paginate_and_estimate_in_helper_mode_without_a_job(self):
        store.save_config({"mode": "helper"})
        items = [dict(id=n, name="Plan " + "x" * 90, private="HIDDEN") for n in range(1, 43)]
        quote = dict(ok=True, unit_price="0.00000001", price="0.00000011", currency="JPY", binding="HIDDEN")
        with patch.object(aeza_adapter, "choices", return_value=dict(ok=True, items=items)) as plans, \
                patch.object(aeza_adapter, "preview", return_value=quote) as preview:
            base = dict(provider="aeza", account_id="home")
            res = self.chat(tool_turn(dict(base, action="plans"), dict(base, action="plans", page=3),
                                      dict(base, action="estimate", target="vps-42", term="hour", count=11)))
        self.assertTrue(all(item["ok"] for item in res["trace"]))
        self.assertEqual(plans.call_count, 2)
        plans.assert_called_with("home", "order")
        preview.assert_called_once_with("home", "order", product_id=42, count=11, term="hour")
        self.worker.assert_not_called()
        first, last, estimate = [json.loads(m["content"]) for m in self.messages if m["role"] == "tool"]
        self.assertEqual((len(first["items"]), first["next_page"], first["total"]), (20, 2, 42))
        self.assertEqual(last["items"][-1]["target"], "vps-42")
        self.assertIsNone(last["next_page"])
        self.assertEqual(estimate["price"], quote["price"])
        self.assertEqual(estimate["currency"], "JPY")
        self.assertEqual(estimate["term_count"], 1)
        self.assertFalse(estimate["auto_renew"])
        self.assertNotIn("HIDDEN", str(self.messages))
        self.assertNotIn("order", self.schema["properties"]["action"]["enum"])
        self.assertEqual(self.schema["properties"]["term"]["enum"], list(aeza._TERMS))

    def test_aeza_order_defaults_to_one_hour_without_ai_approval(self):
        self.worker.return_value = {"ok": True, "job": {"job_id": JOB, "state": "queued"}}
        request = dict(action="order", provider="aeza", target="vps-42", count=control.MAX_EXACT_COUNT)
        with patch.object(control, "decide") as decide:
            self.assertTrue(self.chat(tool_turn(request))["trace"][0]["ok"])
            decide.assert_not_called()
        self.worker.assert_called_once_with(lang="en", term="hour", **request)
        self.assertEqual(self.schema["properties"]["count"]["maximum"], control.MAX_EXACT_COUNT)

    def test_catalog_and_order_contract_block_invalid_or_approving_fields(self):
        order = dict(action="order", provider="aeza", target="vps-42")
        rejected = [dict(order, **fields) for fields in (
            {"target": "basic"}, {"target": "vps-0"}, {"target": "vps-042"}, {"term": "invalid"},
            {"count": control.MAX_EXACT_COUNT + 1}, {"count": 0}, {"count": True}, {"count": 1.5},
            {"approval_id": "e" * 64}, {"term_count": 1}, {"auto_renew": False}, {"price": "0.01"},
            {"account_id": "bad profile"}, {"provider": "cloudvps", "term": "hour"},
            {"action": "estimate", "provider": "adminvps"}, {"action": "estimate", "approve": True},
            {"action": "plans"}, {"action": "status"}, {"action": "balance"})]
        rejected.extend(({"action": "plans"}, {"action": "plans", "provider": "aeza", "page": False},
                         {"action": "plans", "provider": "aeza", "page": 0},
                         {"action": "estimate", "provider": "aeza"}))
        with patch.object(aeza_adapter, "choices") as plans, patch.object(aeza_adapter, "preview") as preview:
            res = self.chat(tool_turn(*rejected))
            self.assertEqual(len(res["trace"]), len(rejected))
            self.assertTrue(all(item["blocked"] for item in res["trace"]))
            plans.assert_not_called()
            preview.assert_not_called()
        self.worker.assert_not_called()

    def test_catalog_error_keeps_provider_details_out_of_chat(self):
        with patch.object(aeza_adapter, "choices", return_value={"ok": False, "code": "login_required",
                                                               "detail": "PRIVATE_DETAIL"}), \
                patch.object(aeza_adapter, "preview", side_effect=RuntimeError("PRIVATE_DETAIL")):
            res = self.chat(tool_turn(dict(action="plans", provider="aeza"),
                                      dict(action="estimate", provider="aeza", target="vps-42")))
        self.assertTrue(all(not action["ok"] for action in res["trace"]))
        self.assertIn("login_required", str(self.messages))
        self.assertNotIn("PRIVATE_DETAIL", str(self.messages))
        self.worker.assert_not_called()

    def test_private_exception_never_reaches_model(self):
        self.worker.side_effect = ValueError("PRIVATE_DETAIL")
        self.assertFalse(self.chat(tool_turn({"action": "balance"}))["trace"][0]["ok"])
        self.assertNotIn("PRIVATE_DETAIL", str(self.messages))

    def test_autopilot_cannot_queue_provider_actions(self):
        store.save_config({"mode": "autopilot"})
        turns = [tool_turn({"action": "order", "target": "basic"}), {"text": "Done"}]
        with patch.object(providers, "chat_completion", side_effect=turns) as llm:
            result = autopilot.on_collector_events([{"kind": "exit_down", "exit_id": "e-1"}])
        self.assertNotIn(TOOL, [t["name"] for t in llm.call_args_list[0].kwargs["tools"]])
        self.assertFalse(result["acted"])
        self.worker.assert_not_called()

    def test_autopilot_proposes_only_after_independent_node_diagnostics(self):
        store.save_config({"mode": "autopilot"})
        down = {"id": "e-1", "state": "dead", "alive": False, "enabled": True}
        owners = {eid: {"kind": "node", "id": NODE} for eid in ("e-1", "e-2")}
        event = [{"kind": "exit_down", "exit_id": "e-1"}]
        notified = []
        cfg, api = _DummyBotCfg(), Mock()
        with patch.object(providers, "chat_completion", return_value={"text": "Checked."}), \
                patch.object(node_store, "owners", return_value=owners), patch.object(dispatcher, "_invoke_mcp_tool") as check:
            for other in ({"state": "alive"}, {"state": "nodata"}, {"enabled": False}, {"problem": "key"}, {}):
                check.return_value = {"ok": True, "data": {"exits": [down, dict(down, id="e-2", **other)]}}
                result = autopilot.on_collector_events(event, cooldown_sec=0, notify_fn=notified.append)
                self.assertEqual(bool(result.get("provider_proposal")), not other or other == {"enabled": False})
                self.assertFalse(result["acted"])
        self.worker.assert_not_called()
        self.assertEqual(len(notified), 2)
        self.assertEqual(notified[0]["provider_proposal"]["count"], 1)
        self.assertIn(NODE, notified[0]["report"])
        self.assertTrue(handlers_ai.send_autopilot_report(notified[0], api=api, cfg=cfg, lang="ru"))
        api.send_message.assert_called_once()
        self.assertIsNone(api.send_message.call_args.kwargs["markup"])


class TestTelegramProviderDecisions(_SandboxTestCase):
    def setUp(self):
        super().setUp()
        self.ctx = _DummyCtx(_DummyBotApp(_DummyBotCfg()), 100500, 100500)
        self.ctx.message_id = 55
        self.job = dict(job_id=JOB, action="order", provider="adminvps", account_id="default", count=2,
                        target="basic", price="25.00", currency="RUB", state="awaiting",
                        can_approve=True, approval_id="e" * 64,
                        expires_at=int(time.time()) + 600, result={}, created_at=int(time.time()))
        self.addCleanup(handlers_ai._PROVIDER_REVIEWS.clear)

    def callbacks(self):
        rows = self.ctx.edited[-1][1]["inline_keyboard"]
        data = [btn["callback_data"] for row in rows for btn in row]
        for item in data:
            self.assertLessEqual(len(item.encode()), 64)
            self.assertIs(registry.find_callback(item)[0], handlers_ai.cb_providers)
        return data

    def press(self, data):
        handlers_ai.cb_providers(self.ctx, data)

    def test_real_queue_fake_provider_two_steps_no_model_or_external_call(self):
        adapter = Mock()
        adapter.quote.return_value = dict(price="25.00", currency="RUB", binding="local-only")
        adapter.execute.return_value = "verified"
        with patch.dict(control.ADAPTERS, {"adminvps": adapter}), \
                patch.object(control.browser, "status", return_value={"available": False}), \
                patch.object(providers, "chat_completion", side_effect=AssertionError("no model for decisions")):
            job = dispatcher._invoke_provider(dict(action="order", target="basic", count=2), "ru")["data"]["job"]
            self.assertEqual(job["state"], "queued")
            self.assertTrue(control.tick())
            registry.COMMANDS["/providers"](self.ctx, "/providers")
            self.press(self.callbacks()[0])
            review = self.callbacks()[0]
            self.assertTrue(review.startswith("prov:review:"))
            self.press(review)
            final = self.callbacks()[0]
            self.assertTrue(final.startswith("prov:yes:"))
            self.assertEqual(control.overview()["jobs"][0]["state"], "awaiting")
            for expected in (job["job_id"], "basic", "adminvps", "default", "25.00 RUB", "2"):
                self.assertIn(expected, self.ctx.edited[-1][0])
            self.assertNotIn("local-only", self.ctx.edited[-1][0])
            self.press(final)
            self.assertEqual(control.overview()["jobs"][0]["state"], "approved")
            adapter.execute.assert_not_called()
            self.assertTrue(control.tick())
            self.press(final)
            self.assertFalse(control.tick())
            adapter.execute.assert_called_once()
            self.assertEqual(control.overview()["jobs"][0]["state"], "done")

    def test_private_admin_only_unchanged_quote_bound_to_message_and_timeout(self):
        with patch.object(control, "overview", return_value={"jobs": [self.job]}) as overview, \
                patch.object(control, "decide") as decide:
            for chat, user in ((-5, 100500), (100500, None), (100500, 4), (4, 4)):
                self.ctx.chat_id, self.ctx.user_id = chat, user
                handlers_ai.cmd_providers(self.ctx)
                self.press("prov:no:" + JOB)
            overview.assert_not_called()
            self.ctx.chat_id = self.ctx.user_id = 100500
            self.press("prov:yes:" + JOB + ":" + "0" * 24)
            self.press("prov:review:" + JOB)
            final = self.callbacks()[0]
            self.ctx.message_id += 1
            self.press(final)
            self.ctx.message_id -= 1
            self.job["price"] = "26.00"
            self.press(final)
            self.job["price"] = "25.00"
            self.press(final)
            self.press("prov:review:" + JOB)
            with patch.object(handlers_ai.time, "monotonic", return_value=time.monotonic() + 121):
                self.press(self.callbacks()[0])
            for missing in ("price", "currency", "target", "can_approve", "approval_id"):
                with patch.dict(self.job, {missing: ""}):
                    self.press("prov:review:" + JOB)
                    self.assertFalse(any(c.startswith("prov:yes:") for c in self.callbacks()))
            for state in ("expired", "done", "review", "approved", "running"):
                with patch.dict(self.job, {"state": state}):
                    self.press("prov:no:" + JOB)
            decide.assert_not_called()
            decide.return_value = {"ok": True, "job": dict(self.job, state="cancelled")}
            self.press("prov:no:" + JOB)
            decide.assert_called_once_with(JOB, approve=False, actor="telegram")

    def test_only_allowed_providers_may_be_approved_or_cancelled(self):
        with patch.object(control, "overview", return_value={"jobs": [self.job]}), patch.object(control, "decide") as decide:
            for provider in ("cloudvps", "aeza", "adminvps"):
                self.job.update(provider=provider, target="vps-42" if provider == "aeza" else "basic",
                                label="VPS 42", term="month")
                decide.return_value = {"ok": True, "job": dict(self.job, state="approved")}
                self.press("prov:review:" + JOB)
                self.assertIn(provider, self.ctx.edited[-1][0].lower())
                self.press(self.callbacks()[0])
                decide.assert_called_once_with(JOB, approve=True, actor="telegram", approval_id=self.job["approval_id"])
                decide.reset_mock()
            self.job["provider"] = "unknown"
            self.press("prov:review:" + JOB)
            self.press("prov:no:" + JOB)
            decide.assert_not_called()

    def test_removed_adapter_hides_approval_and_preserves_rejection(self):
        adapter = Mock()
        adapter.quote.return_value = dict(price="15.00", currency="EUR", binding="resource-a")
        with patch.dict(control.ADAPTERS, adminvps=adapter), patch.object(control, "_notify"), \
                patch.object(control.browser, "status", return_value={"available": False}):
            jid = control.ai_request("change_ip", target=NODE)["job"]["job_id"]
            self.assertTrue(control.tick())
            self.press("prov:review:" + jid)
            old = self.callbacks()[0]
            self.assertTrue(old.startswith("prov:yes:"))
            admin_job = control.live(jid)["job"]
            self.assertNotIn(admin_job["approval_id"], str(self.ctx.edited))
            ai = dispatcher._invoke_provider({"action": "status", "job_id": jid}, "ru")
            self.assertNotIn("approval_id", ai["data"]["job"])
            with patch.dict(control.ADAPTERS, clear=True):
                self.press(old)
                self.press("prov:review:" + jid)
                self.assertFalse(any(c.startswith(("prov:yes:", "prov:review:")) for c in self.callbacks()))
                self.assertIn("prov:no:" + jid, self.callbacks())
                self.press("prov:no:" + jid)
            self.assertEqual(control.live(jid)["job"]["state"], "cancelled")
            self.assertFalse(control.tick())
            adapter.execute.assert_not_called()

    def test_free_node_deletion_requires_explicit_approval_even_after_valid_quote(self):
        adapter = Mock()
        adapter.quote.return_value = dict(price="0.00", currency="RUB", binding="local-node")
        adapter.execute.return_value = "verified"
        with patch.dict(control.ADAPTERS, {"adminvps": adapter}), \
                patch.object(control.browser, "status", return_value={"available": False}):
            server, catalog = dispatcher.get_mcp_runtime()
            self.assertIn("gw exit-node del", catalog.hidden)
            self.assertIn("gw exit-node exit-del", catalog.hidden)
            for name in ("exit_node_delete", "exit_node_del", "exit_provider_decision", TOOL):
                self.assertFalse(dispatcher._invoke_mcp_tool(server, name, {"target": NODE, "action": "delete"})["ok"])
            spec = dict(action="delete", target=NODE)
            self.assertEqual(dispatcher.classify_tool_call(catalog, TOOL, spec), "destructive")
            job = dispatcher._invoke_provider(spec, "ru")["data"]["job"]
            self.assertTrue(control.tick())
            jid = job["job_id"]
            self.assertEqual(control.overview()["jobs"][0]["state"], "awaiting")
            for attempt in (dict(spec, approve=True), dict(action="approve", job_id=jid),
                            dict(action="status", job_id=jid, approve=True)):
                self.assertFalse(dispatcher._invoke_provider(attempt, "ru")["ok"])
            self.assertFalse(control.decide(jid, True, actor="ai")["ok"])
            self.assertFalse(control.decide(jid, True, actor="mcp")["ok"])
            self.press("prov:review:" + jid)
            self.assertIn("0.00 RUB", self.ctx.edited[-1][0])
            self.assertIn(NODE, self.ctx.edited[-1][0])
            self.assertFalse(control.tick())
            adapter.execute.assert_not_called()
            self.press(self.callbacks()[0])
            self.assertTrue(control.tick())
            adapter.execute.assert_called_once()

    def test_promo_display_is_informational_only(self):
        promo = dict(self.job, action="promo", target="OFF60", state="done")
        with patch.object(control, "overview", return_value={"jobs": [promo]}), patch.object(control, "decide") as decide:
            handlers_ai.cmd_providers(self.ctx)
            self.press(self.callbacks()[0])
            self.assertIn("OFF60", self.ctx.edited[-1][0])
            self.assertNotIn("ai.tg.", self.ctx.edited[-1][0])
            self.assertFalse(any(entry.startswith("prov:review:") for entry in self.callbacks()))
            self.press("prov:no:" + JOB)
            decide.assert_not_called()

    def test_profiles_in_private_chat_are_local_even_without_ai(self):
        from kaskad.exit_providers import sessions
        rows = [dict(provider="aeza", account_id="team%d" % n, status="active", checked_at=1800000000,
                     enabled=False) for n in range(9)]
        with patch.object(sessions, "list_status", return_value=rows), \
                patch.object(control, "overview", return_value={"jobs": []}), \
                patch.object(control, "ai_request", side_effect=AssertionError("no browser")), \
                patch.object(providers, "chat_completion", side_effect=AssertionError("no model")):
            handlers_ai.cmd_providers(self.ctx)
            self.assertIn("prov:profiles:0", self.callbacks())
            self.press("prov:profiles:0")
            self.assertIn("team0", self.ctx.edited[-1][0])
            self.assertIn("Автопроверка выключена", self.ctx.edited[-1][0])
            self.assertIn("prov:profiles:1", self.callbacks())
            self.press("prov:profiles:1")
            self.assertIn("team8", self.ctx.edited[-1][0])
            self.assertNotIn("ai.tg.", self.ctx.edited[-1][0])
