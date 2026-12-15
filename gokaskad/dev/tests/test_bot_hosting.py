"""Offline Telegram receiver + real ticket validation, draft storage and claim logic."""

import contextlib
import html
import re
import time
from unittest.mock import Mock, patch

from kaskad.bot import handlers_ai, provider_tickets
from kaskad.exit_providers import control, sessions, tickets_aeza
from tests.bot.botcase import BotCase, OWNER
from tests.helpers import RootCase
from tests.mcp.test_w2_2e_ai_mcp import _DummyBotApp, _DummyBotCfg, _DummyCtx


class TestTicketMenu(BotCase):
    def setUp(self):
        super().setUp()
        self.addCleanup(provider_tickets._HANDLES.clear)
        self.profile = Mock(owner_id="owner")
        self.row = dict(id="77", subject="Alert <b>&", status="open", unread=1)
        self.profile.list_tickets.return_value = [self.row]
        self.thread = dict(ticket=self.row, messages=[dict(id="10", text="Hello <i>&", author="support",
                                                          files_count=2, created_at=1)], can_reply=True)
        self.profile.read_ticket.return_value = self.thread
        self.profile.send_reply.side_effect = lambda tid, text: {"author": "customer", "id": "11", "text": text}
        self.profiles = [dict(provider="aeza", account_id="home", enabled=True, status="active")]
        for sub in (patch.object(sessions, "list_status", return_value=self.profiles),
                    patch.object(tickets_aeza, "open_profile", side_effect=lambda *a: contextlib.nullcontext(self.profile)),
                    patch.object(control, "overview", return_value={"jobs": []})):
            sub.start()
            self.addCleanup(sub.stop)
        self.make_app()

    def choose(self, index=0):
        buttons = self.data_of("prov:ticket:")
        self.assertTrue(buttons, self.tg.last())
        for data in buttons:
            self.assertRegex(data, r"^prov:ticket:[a-f0-9]{24}$")
        self.press(buttons[index])

    def inbox(self):
        self.say("/providers")
        self.assertIn("prov:tickets", self.data_of("prov:"))
        self.press("prov:tickets")
        self.choose()
        self.assertIn("#77", self.buttons()[0][0])
        self.choose()
        self.assertIn("Hello &lt;i&gt;&amp;", self.tg.last().text)

    def compose(self):
        self.inbox()
        self.choose()
        self.assertEqual(self.app.dialogs.get(OWNER)[0], "provider_ticket_reply")

    def prepare(self, text="Please check the server"):
        self.compose()
        self.say(text)
        self.profile.send_reply.assert_not_called()
        buttons = self.data_of("prov:ticket:")
        self.assertEqual(len(buttons), 2, self.tg.last())
        return self.tg.next_message, buttons[0], buttons[1]

    def test_long_escaped_reply_preview_exact_bytes_admin_binding_replay(self):
        text = "  /ai " + '<"👋&' * 1000 + "\nThanks  "
        with patch.object(handlers_ai, "handle_text", side_effect=AssertionError("not an AI message")):
            message_id, send, _ = self.prepare(text)
        previews = [c for c in self.tg.sent("sendMessage") if "<pre>" in c.text]
        self.assertGreater(len(previews), 1)
        self.assertTrue(all(c.params.get("protect_content") and len(c.text) <= 4096 for c in previews))
        self.assertEqual("".join(html.unescape(re.search("<pre>(.*)</pre>", c.text, re.S)[1]) for c in previews), text)
        self.tg.press(OWNER, send, message_id=message_id, user=OWNER + 1)
        self.poll()
        self.press(send, message_id=message_id + 1)
        self.profile.send_reply.assert_not_called()
        self.press(send, message_id=message_id)
        self.assertIn("Ответ отправлен", self.tg.last().text)
        self.press(send, message_id=message_id)
        self.profile.send_reply.assert_called_once_with("77", text)

    def test_cancel_expiry_profile_disabled_and_changed_thread(self):
        message_id, send, cancel = self.prepare()
        self.press(cancel, message_id=message_id)
        self.press(send, message_id=message_id)
        message_id, send, _ = self.prepare()
        with patch.object(provider_tickets.time, "monotonic", return_value=time.monotonic() + 301):
            self.app.dispatch_callback(OWNER, OWNER, message_id, send)
        message_id, send, _ = self.prepare()
        self.profiles[0]["enabled"] = False
        self.press(send, message_id=message_id)
        self.profiles[0]["enabled"] = True
        message_id, send, _ = self.prepare()
        self.thread["messages"][0]["text"] = "Changed"
        self.press(send, message_id=message_id)
        self.profile.send_reply.assert_not_called()

    def test_uncertain_response_never_retried(self):
        message_id, send, _ = self.prepare()
        self.profile.send_reply.side_effect = TimeoutError
        self.press(send, message_id=message_id)
        self.assertIn("Не отправляйте", self.tg.last().text)
        self.press(send, message_id=message_id)
        self.profile.send_reply.assert_called_once()

    def test_truncated_or_closed_thread_has_no_reply_button(self):
        self.thread["truncated"] = True
        self.inbox()
        self.assertTrue(all("ответ" not in label.lower() for label, _ in self.buttons()))
        self.thread["truncated"] = False
        self.row["status"] = "closed"
        self.inbox()
        self.assertTrue(all("ответ" not in label.lower() for label, _ in self.buttons()))

    def test_voice_and_commands_do_not_escape_to_ai(self):
        self.compose()
        with patch.object(handlers_ai, "handle_voice") as voice:
            self.app.dispatch_voice(OWNER, OWNER, {"file_id": "test"})
            voice.assert_not_called()
        self.assertIn("/cancel", self.tg.last().text)
        self.say("/cancel")
        self.assertIsNone(self.app.dialogs.get(OWNER)[0])
        self.profile.send_reply.assert_not_called()


class TestProviderTelegram(RootCase):
    def setUp(self):
        super().setUp()
        self.addCleanup(handlers_ai._PROVIDER_REVIEWS.clear)
        self.cfg = _DummyBotCfg(OWNER)
        self.ctx = _DummyCtx(_DummyBotApp(self.cfg), OWNER, OWNER)
        self.ctx.message_id = 12

    def test_notices_only_to_configured_private_admins(self):
        self.cfg.admins = (OWNER, -55, OWNER + 1)
        self.cfg.chat_id = -55
        api = Mock()
        for provider in ("aeza", "adminvps", "cloudvps"):
            api.reset_mock()
            self.assertTrue(handlers_ai.send_provider_ticket_notice(provider, "home", "77", api, self.cfg, "en"))
            self.assertEqual({c.args[0] for c in api.send_message.call_args_list}, {OWNER, OWNER + 1})
            self.assertIn("#77", api.send_message.call_args.args[1])
        for ticket_id in ("", "abc<script>", "A" * 33):
            self.assertFalse(handlers_ai.send_provider_ticket_notice("adminvps", "home", ticket_id, api, self.cfg))
        for chat, user in ((-55, OWNER), (OWNER, OWNER + 1), (OWNER + 2, OWNER + 2)):
            self.ctx.chat_id, self.ctx.user_id = chat, user
            self.assertIsNone(handlers_ai.cb_providers(self.ctx, "prov:tickets"))
            self.assertIsNone(handlers_ai.state_provider_ticket_reply(self.ctx, "hello", {}))
        self.assertEqual(self.ctx.edited, [])

    def test_options_approval_shows_full_terms_and_rejects_changed_label(self):
        for action in ("add_ipv4", "dns_a", "order"):
            job = dict(provider="aeza", account_id="home", action=action, currency="RUB", price="25.00",
                       expires_at=int(time.time()) + 600, job_id="e" * 16, count=1, can_approve=True,
                       state="awaiting", approval_id="a" * 64, code="ok")
            if action == "add_ipv4":
                job.update(target="125", domain="exit.example.org", ipv4="",
                           label="IPv4 #125 · now 25.00 RUB · renewal +55.00 RUB/month · auto off")
            elif action == "dns_a":
                job.update(target="example.org", domain="exit.example.org", ipv4="1.1.1.1", price="0.00",
                           label="A exit.example.org · 10.0.0.1 → 1.1.1.1 · TTL 300")
            else:
                job.update(target="vps-7", term="hour", label="VM 7")
            with patch.object(control, "overview", return_value={"jobs": [job]}), patch.object(control, "decide") as decide:
                handlers_ai.cb_providers(self.ctx, "prov:show:" + job["job_id"])
                body, buttons = self.ctx.edited[-1]
                for key in ("label", "account_id", "target", "ipv4", "domain"):
                    if job.get(key):
                        self.assertIn(job[key], body)
                if action == "dns_a":
                    self.assertIn("Трафик", body)
                    self.assertNotIn("0.00 RUB", str(self.ctx.edited[-1]))
                if action == "order":
                    self.assertIn("24 часа", body)
                data = buttons["inline_keyboard"][0][0]["callback_data"]
                self.assertTrue(data.startswith("prov:yes:"))
                job["label"] += " changed"
                handlers_ai.cb_providers(self.ctx, data)
                decide.assert_not_called()
