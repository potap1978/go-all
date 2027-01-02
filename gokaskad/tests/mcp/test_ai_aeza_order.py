"""Aeza in private chats. Real local queue and adapter, only synthetic HTTP and Telegram."""
from decimal import Decimal
import json
import socket
import time
from unittest.mock import Mock, patch

from kaskad.ai import dispatcher, providers, store
from kaskad.bot import handlers_ai
from kaskad.exit_providers import aeza, control
from tests.mcp.test_ai_exit_provider import JOB, tool_turn
from tests.mcp.test_w2_2e_ai_mcp import _DummyBotApp, _DummyBotCfg, _DummyCtx, _SandboxTestCase


class TestAezaChat(_SandboxTestCase):
    def setUp(self):
        super().setUp()
        store.set_api_key("gemini", "local-fixture")
        self.app = _DummyBotApp(_DummyBotCfg())
        self.ctx = _DummyCtx(self.app, 100500, 100500)
        self.ctx.message_id = 67
        self.addCleanup(handlers_ai._PROVIDER_REVIEWS.clear)
        self.price = Decimal("0.12345678")
        self.label = "Moscow VPS 42"
        self.post = Mock(side_effect=self.purchase)
        self.notice = Mock()
        self.base = dict(provider="aeza", account_id="home")
        self.offer = dict(self.base, target="vps-42", count=11, term="half_day")
        for guard in (
                patch.object(socket, "getaddrinfo", side_effect=AssertionError("unexpected lookup")),
                patch.object(socket.socket, "connect", side_effect=AssertionError("unexpected network")),
                patch.object(aeza, "_read", return_value="synthetic-only"),
                patch.object(aeza, "_get", side_effect=self.fetch),
                patch.object(aeza, "_post_order", self.post),
                patch.object(control.browser, "status", return_value={"available": False}),
                patch.object(handlers_ai, "server_lang", return_value="ru"),
                patch.object(handlers_ai, "_send_provider_message", self.notice)):
            guard.start()
            self.addCleanup(guard.stop)

    def fetch(self, path, key):
        self.assertEqual(key, "synthetic-only")
        if path == aeza._ROUTES["session_check"]:
            return {"id": 137, "status": "active", "balance": 20, "currency": "JPY"}
        if path == aeza._PRODUCTS:
            return {"total": 1, "items": [{"id": 42, "typeSlug": "vps", "name": self.label,
                                           "isPublic": True, "isAvailable": True}]}
        if path == "/api/v2/services/orders/price?productId=42&paymentTerm=half_day&termCount=1":
            return {"totalPrice": self.price, "items": [{"slug": "base", "price": self.price}]}
        service_id = int(path.split("/")[-1])
        self.assertTrue(100 <= service_id <= 110)
        return dict(id=service_id, ownerId=137, typeSlug="vps", productId=42, name=self.server_name,
                    autoProlong=False, paymentTerm="half_day", status="activation_wait")

    def purchase(self, key, ident, count, name, term):
        self.assertEqual((key, ident, count, term), ("synthetic-only", 42, 11, "half_day"))
        self.server_name = name
        return {"transactions": [dict(id=i + 1, serviceId=i + 100, status="performed",
                                      type="buy", amount=self.price, bonusAmount=0) for i in range(count)]}

    def buttons(self):
        return [button["callback_data"] for row in self.ctx.edited[-1][1]["inline_keyboard"] for button in row]

    def show(self, jid):
        handlers_ai.cb_providers(self.ctx, "prov:show:" + jid)
        return self.ctx.edited[-1][0]

    def request(self):
        turns = [tool_turn(dict(self.base, action="plans")), tool_turn(dict(self.offer, action="estimate")),
                 tool_turn(dict(self.offer, action="order")), {"text": "Draft queued"}]
        with patch.object(providers, "chat_completion", side_effect=turns) as model,                 patch.object(dispatcher, "create_confirmation_ticket", side_effect=AssertionError("second approval")),                 patch.object(control, "decide", side_effect=AssertionError("AI cannot approve")):
            result = dispatcher.chat_turn("Plan 42", channel="telegram:100500", lang="en")
        self.assertIsNone(result["confirm_card"])
        self.assertTrue(all(step["ok"] for step in result["trace"]))
        plans, estimate, draft = [json.loads(item["content"]) for item in model.call_args.args[0]
                                  if item["role"] == "tool"]
        self.assertEqual(plans["items"], [dict(id=42, name=self.label, target="vps-42")])
        self.assertEqual(estimate["price"], "1.35802458")
        self.assertEqual(draft["job"]["state"], "queued")
        self.assertNotIn("synthetic-only", str(model.call_args))
        self.assertTrue(control.tick())
        self.post.assert_not_called()
        jid = draft["job"]["job_id"]
        job = control.live(jid)["job"]
        self.assertEqual(job["state"], "awaiting")
        self.assertTrue(job["can_approve"])
        public = dispatcher._invoke_provider(dict(self.base, job_id=jid, action="status"), "en")["data"]
        self.assertNotIn("approval_id", public["job"])
        return job

    def test_one_approval_after_all_terms_then_no_claim_of_exit_binding(self):
        job = self.request()
        jid = job["job_id"]
        self.assertIn("1.35802458 JPY", self.notice.call_args.args[0])
        for lang, phrases in (("ru", ("12 часов", "Предварительная сумма", "баланса", "без автопродления", "кабинете")),
                              ("en", ("12 hours", "Estimated total", "balance", "auto-renewal off", "dashboard"))):
            self.app.lang = lambda: lang
            message = self.show(jid)
            for piece in (jid, "vps-42", self.label, "11", "1.35802458 JPY", "home") + phrases:
                self.assertIn(piece, message)
            self.assertNotIn(job["approval_id"], message)
            self.assertNotIn("prov:review:" + jid, self.buttons())
            self.assertEqual(sum(item.startswith("prov:yes:") for item in self.buttons()), 1)
        token = self.buttons()[0]
        self.post.assert_not_called()
        with patch.object(control, "decide", wraps=control.decide) as decide:
            handlers_ai.cb_providers(self.ctx, token)
            handlers_ai.cb_providers(self.ctx, token)
            decide.assert_called_once_with(jid, approve=True, actor="telegram", approval_id=job["approval_id"])
        self.assertTrue(control.tick())
        self.assertFalse(control.tick())
        self.post.assert_called_once_with("synthetic-only", 42, 11, "k3-" + jid, "half_day")
        ordered = control.live(jid)["job"]
        self.assertEqual((ordered["state"], ordered["code"]), ("done", "ordered"))
        self.assertIn("order placed", self.show(jid))
        self.assertIn("unconfirmed", self.ctx.edited[-1][0])
        self.assertIn("Привязка выхода ещё не подтверждена", self.notice.call_args.args[0])
        self.app.lang = lambda: "ru"
        self.assertIn("Привязка выхода ещё не подтверждена", self.show(jid))

    def test_price_refresh_cancels_execution_after_human_decision(self):
        jid = self.request()["job_id"]
        self.show(jid)
        handlers_ai.cb_providers(self.ctx, self.buttons()[0])
        self.assertEqual(control.live(jid)["job"]["state"], "approved")
        self.price += Decimal("0.00000001")
        self.assertTrue(control.tick())
        self.post.assert_not_called()
        self.assertEqual(control.live(jid)["job"]["code"], "quote_changed")
        self.assertIn("не отправлен", self.show(jid))

    def test_uncertain_receipt_warns_about_double_payment_and_does_not_repeat(self):
        jid = self.request()["job_id"]
        self.show(jid)
        self.post.side_effect = TimeoutError()
        handlers_ai.cb_providers(self.ctx, self.buttons()[0])
        self.assertTrue(control.tick())
        self.assertFalse(control.tick())
        self.post.assert_called_once()
        self.assertIn("дважды", self.notice.call_args.args[0])
        self.app.lang = lambda: "en"
        self.assertIn("paying twice", self.show(jid))
        self.assertFalse(any(k.startswith("prov:yes:") for k in self.buttons()))

    def test_all_terms_and_price_formats_and_stale_offers(self):
        job = dict(self.offer, job_id=JOB, action="order", price="9999999999999999.12345678",
                   currency="JPY", label=self.label, approval_id="e" * 64, state="awaiting",
                   expires_at=int(time.time()) + 600, can_approve=True)
        with patch.object(control, "overview", return_value={"jobs": [job]}), patch.object(control, "decide") as decide:
            for lang in ("en", "ru"):
                self.app.lang = lambda: lang
                for term in aeza._TERMS:
                    job["term"] = term
                    self.assertNotIn("ai.tg.", self.show(JOB))
                    self.assertTrue(self.buttons()[0].startswith("prov:yes:"))
            for change in (dict(term="hour"), dict(label="New name"), dict(approval_id="f" * 64), dict(count=2)):
                self.show(JOB)
                button = self.buttons()[0]
                with patch.dict(job, change):
                    handlers_ai.cb_providers(self.ctx, button)
            for bad in (dict(label=""), dict(term=""), dict(target="basic"), dict(count=control.MAX_EXACT_COUNT+1),
                        dict(price="1.0"), dict(price="1.000000000"), dict(currency="usd"), dict(currency="JP")):
                with patch.dict(job, bad):
                    self.show(JOB)
                    self.assertFalse(any(k.startswith("prov:yes:") for k in self.buttons()))
            decide.assert_not_called()
