"""Partner support contracts against isolated SQLite and synthetic HTTP, never a live provider."""
from concurrent.futures import ThreadPoolExecutor
from email.message import Message
import json
import os
from pathlib import Path
import socket
from types import SimpleNamespace
from unittest.mock import Mock, patch

from kaskad.bot import handlers_ai
from kaskad.exit_providers import aeza, sessions, tickets
from tests.helpers import RootCase


PROFILE = ("aeza", "home")
TICKET = (*PROFILE, "71")
BODY = "Please verify the route.\nСпасибо!"
THREAD = "/api/v2/support/tickets/71"
SECRET = b"synthetic-ticket-credential"


def message(mid, role="support", body="support text", stamp="2025-03-08T12:10:30Z"):
    return dict(id=mid, body=body, role=role, createdAt=stamp, reaction="none", files=[],
                author=dict(name="private author", photo="unsent attachment", id=19))


class TestPartnerTickets(RootCase):
    def setUp(self):
        super().setUp()
        self.account = 17
        self.messages = [message(2), message(1, role="client", body="customer text")]
        self.unread = 1
        self.status = "open"
        self.calls = []
        self.bad = {}
        self.notify = Mock(return_value=True)
        self.session = Mock(return_value=True)
        self.reply = None
        self.extra = 0
        self.now = Mock(return_value=1800000000)
        for guard in (
            patch.object(socket, "getaddrinfo", side_effect=AssertionError("external DNS")),
            patch.object(socket.socket, "connect", side_effect=AssertionError("external connection")),
            patch.object(aeza, "_read", return_value=SECRET),
            patch.object(aeza, "_connect", side_effect=self.connection),
            patch.object(tickets.time, "time", self.now),
            patch.object(handlers_ai, "send_provider_session_notice", self.session),
            patch.object(handlers_ai, "send_provider_ticket_notice", self.notify, create=True),
        ):
            guard.start()
            self.addCleanup(guard.stop)
        sessions.record(dict(provider="aeza", account_id="home", action="session_check", state="done",
                             code="ok", result={"ok": True, "authenticated": True}))

    def connection(self):
        def request(method, path, headers=None, body=None):
            self.assertEqual(headers["x-api-key"], SECRET)
            self.calls.append((method, path, body))
            conn.status = 200
            if path in self.bad:
                issue = self.bad[path]
                if isinstance(issue, Exception):
                    raise issue
                conn.status = issue
                result = {"error": "not public"}
            elif path == aeza._ROUTES["session_check"]:
                result = {"id": self.account, "status": "active", "email": "owner-private"}
            elif path == "/api/v2/support/tickets":
                result = dict(open=[], closed=[], solved=[], totalUnread=self.unread, gpt={"id": 45})
                result[self.status].append(dict(id=71, name="Private topic", unreadCount=self.unread,
                                                paidTaskId=None, isAbuse=False))
            elif path == THREAD:
                result = dict(id=71, name="Private topic", status=self.status, isAbuse=False, paidTaskId=None)
            elif path == THREAD + "/messages" and method == "GET":
                result = dict(items=self.messages, total=len(self.messages) + self.extra)
            elif path == THREAD + "/messages" and method == "POST":
                self.assertEqual(json.loads(body), {"body": BODY})
                conn.status = 201
                if isinstance(self.reply, Exception):
                    raise self.reply
                result = self.reply or message(3, "client", BODY)
            else:
                raise AssertionError("unexpected request")
            conn.payload = json.dumps(result).encode("utf-8")
        mime = Message()
        mime["Content-Type"] = "application/json"
        conn = SimpleNamespace(headers=mime, request=request, close=lambda: None)
        conn.getresponse = lambda: conn
        conn.read = lambda n: conn.payload[:n]
        return conn

    def draft(self, actor="panel", principal="person"):
        revision = tickets.read_ticket(*TICKET)["revision"]
        approval = tickets.prepare_reply(*TICKET, BODY, revision=revision, actor=actor, principal=principal)
        self.assertTrue(approval["ok"], approval)
        self.assertEqual(approval["text"], BODY)
        return dict(draft_id=approval["draft_id"], approval_id=approval["approval_id"], revision=revision,
                    actor=actor, principal=principal)

    def posts(self):
        return [call for call in self.calls if call[0] == "POST"]

    def advance(self, seconds=61):
        self.now.return_value += seconds

    def test_list_and_read_do_not_acknowledge_anything_or_fetch_attachments(self):
        self.messages[0]["files"] = [{"id": 2, "name": "file", "mime": "text/plain", "url": "private file"}]
        doc = tickets.list_tickets(*PROFILE)
        self.assertEqual(doc["items"], [dict(id="71", status="open", subject="Private topic", unread=1, updated_at=None)])
        self.assertIsNone(doc["next_page"])
        read = tickets.read_ticket(*TICKET)
        self.assertTrue(read["can_reply"])
        self.assertEqual([x["author"] for x in read["messages"]], ["customer", "support"])
        self.assertEqual(read["messages"][1]["files_count"], 1)
        self.assertEqual(read["ticket"]["updated_at"], 1741435830)
        for hidden in ("private author", "private file", "owner-private", SECRET.decode()):
            self.assertNotIn(hidden, str(read))
        self.assertTrue(all(item[0] == "GET" and not item[1].endswith("/read") for item in self.calls))

    def test_approval_binds_exact_text_admin_and_profile_and_is_single_use(self):
        draft = self.draft(actor="telegram")
        self.assertFalse(self.posts())
        for route, body, change in ((TICKET, BODY + " ", {}), (TICKET, BODY, {"actor": "panel"}),
                                    (TICKET, BODY, {"principal": "other"}), (TICKET, BODY, {"actor": "ai"}),
                                    (("aeza", "home", "72"), BODY, {}), (("aeza", "work", "71"), BODY, {}),
                                    (TICKET, BODY, {"approval_id": "1" * 64}), (TICKET, BODY, {"revision": "0" * 64})):
            self.assertFalse(tickets.confirm_reply(*route, body, **dict(draft, **change))["ok"])
        self.assertFalse(self.posts())
        result = tickets.confirm_reply(*TICKET, BODY, **draft)
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["message_id"], "3")
        self.assertFalse(tickets.confirm_reply(*TICKET, BODY, **draft)["ok"])
        self.assertEqual(len(self.posts()), 1)
        self.assertTrue(tickets.maintain())
        path = Path(tickets._path())
        self.assertEqual(os.stat(path).st_mode & 0o777, 0o600)
        for field in (SECRET, BODY.encode(), b"customer text", b"support text", b"Private topic",
                      draft["approval_id"].encode(), b"private author", b"person"):
            self.assertNotIn(field, path.read_bytes())

    def test_concurrent_human_decisions_send_once_even_for_two_different_drafts(self):
        one, two = self.draft(), self.draft(principal="person-2")
        with ThreadPoolExecutor(3) as pool:
            replies = list(pool.map(lambda x: tickets.confirm_reply(*TICKET, BODY, **x), [one, one, two]))
        self.assertEqual(sum(item["ok"] for item in replies), 1)
        self.assertEqual(len(self.posts()), 1)

    def test_identity_and_conversation_are_checked_again_before_submit(self):
        draft = self.draft()
        self.account += 1
        self.assertEqual(tickets.confirm_reply(*TICKET, BODY, **draft)["code"], "stale")
        self.account -= 1
        self.messages[0]["body"] = "edited response"
        self.assertEqual(tickets.confirm_reply(*TICKET, BODY, **draft)["code"], "stale")
        self.messages[0]["body"] = "support text"
        self.messages[0]["author"]["id"] = 20
        self.assertEqual(tickets.confirm_reply(*TICKET, BODY, **draft)["code"], "stale")
        self.messages[0]["author"]["id"] = 19
        self.messages[0]["role"] = "client"
        self.assertEqual(tickets.confirm_reply(*TICKET, BODY, **draft)["code"], "stale")
        self.messages[0]["role"] = "support"
        self.extra = 1
        self.assertFalse(tickets.confirm_reply(*TICKET, BODY, **draft)["ok"])
        self.extra = 0
        self.status = "closed"
        self.assertFalse(tickets.confirm_reply(*TICKET, BODY, **draft)["ok"])
        self.assertFalse(self.posts())

    def test_invalid_fields_not_sent_or_disclosed(self):
        self.assertFalse(tickets.capabilities("other")["list"])
        self.assertEqual(tickets.list_tickets("other")["code"], "unsupported")
        for invalid in (None, 71, "0", "1/2", "00", "-2", "71/message", "9007199254740992"):
            self.assertFalse(tickets.read_ticket(*PROFILE, invalid)["ok"])
        for text, actor in (("ab", "panel"), ("a" * 4097, "panel"), ("hello", "ai"), ("hello", "mcp"),
                            ("test\x00", "panel"), ("test\u202eaaa", "panel")):
            self.assertFalse(tickets.prepare_reply(*TICKET, text, revision="1" * 64, actor=actor)["ok"])
        self.assertFalse(self.calls)
        revision = tickets.read_ticket(*TICKET)["revision"]
        self.assertTrue(tickets.prepare_reply(*TICKET, "я" * 4096, revision=revision, actor="panel")["ok"])

    def test_incomplete_unverified_and_timed_out_replies_are_never_retried(self):
        for condition in (TimeoutError("private exception"), message(9, "support", BODY),
                          message(11, "client", "wrong text"), message(2, "client", BODY)):
            self.messages.append(message(20 + len(self.messages)))
            self.reply = condition
            draft = self.draft()
            before = len(self.posts())
            for _ in range(2):
                got = tickets.confirm_reply(*TICKET, BODY, **draft)
                self.assertEqual(got, {"ok": False, "code": "unverified"})
            self.assertEqual(len(self.posts()), before + 1)

    def test_expiry_and_disabled_profile_prevent_late_send(self):
        draft = self.draft()
        self.advance(301)
        self.assertEqual(tickets.confirm_reply(*TICKET, BODY, **draft)["code"], "expired")
        draft = self.draft()
        sessions.set_enabled(*PROFILE, False)
        self.assertEqual(tickets.confirm_reply(*TICKET, BODY, **draft)["code"], "disabled")
        self.assertFalse(tickets.maintain())
        self.assertFalse(self.posts())

    def test_background_first_poll_is_silent_and_counts_only_new_support_replies(self):
        self.assertTrue(tickets.maintain())
        self.assertFalse(tickets.maintain())
        self.advance()
        self.messages.reverse()
        self.messages.append(message(3, "client", "my reply"))
        self.assertTrue(tickets.maintain())
        self.notify.assert_not_called()
        self.advance()
        # No change in unread count or timestamp. Identity and role are decisive.
        self.messages.append(message(4, "support", "private new answer"))
        self.assertTrue(tickets.maintain())
        self.notify.assert_called_once_with(*TICKET)
        self.advance()
        self.assertTrue(tickets.maintain())
        self.notify.assert_called_once()
        self.assertNotIn(b"private new answer", Path(tickets._path()).read_bytes())
        self.assertFalse(self.posts())

    def test_background_recovers_after_outage_and_retries_unacknowledged_notice(self):
        self.assertTrue(tickets.maintain())
        self.notify.side_effect = [False, True]
        self.messages.append(message(3))
        self.bad[THREAD] = TimeoutError("private text")
        self.advance()
        self.assertTrue(tickets.maintain())
        self.notify.assert_not_called()
        self.bad.clear()
        for _ in range(3):
            self.advance(120)
            self.assertTrue(tickets.maintain())
        self.assertEqual(self.notify.call_count, 2)
        self.assertEqual(self.notify.call_args.args, TICKET)

    def test_session_expiry_uses_the_standard_warning_once_and_stops_polling(self):
        self.bad[aeza._ROUTES["session_check"]] = 401
        self.assertTrue(tickets.maintain())
        self.advance(3600)
        self.assertFalse(tickets.maintain())
        self.session.assert_called_once_with("aeza", "home", "expired")
        self.notify.assert_not_called()
        self.assertEqual(tickets.list_tickets(*PROFILE)["code"], "login_required")
        self.assertEqual(len(self.calls), 1)

    def test_expired_session_during_send_keeps_single_use_claim(self):
        draft = self.draft()
        self.reply = aeza._Stop("login_required")
        self.assertEqual(tickets.confirm_reply(*TICKET, BODY, **draft)["code"], "login_required")
        self.assertFalse(tickets.confirm_reply(*TICKET, BODY, **draft)["ok"])
        self.assertEqual(len(self.posts()), 1)
        self.session.assert_called_once_with("aeza", "home", "expired")

    def test_partial_snapshot_does_not_lose_arrivals_or_starve_pending_notices(self):
        self.assertTrue(tickets.maintain())
        self.notify.side_effect = [False, True, True]
        self.messages.append(message(3))
        self.advance()
        self.assertTrue(tickets.maintain())
        self.notify.assert_called_once()
        self.extra = 1
        self.messages.append(message(4))
        self.advance()
        self.assertTrue(tickets.maintain())
        self.assertEqual(self.notify.call_count, 2)
        self.extra = 0
        self.advance()
        self.assertTrue(tickets.maintain())
        self.assertEqual(self.notify.call_count, 3)
        self.notify.assert_called_with(*TICKET)

    def test_thread_outage_does_not_block_delivery_of_an_earlier_verified_answer(self):
        self.assertTrue(tickets.maintain())
        self.notify.side_effect = [False, True]
        self.messages.append(message(3))
        self.advance()
        self.assertTrue(tickets.maintain())
        self.bad[THREAD] = 503
        self.advance()
        self.assertTrue(tickets.maintain())
        self.assertEqual(self.notify.call_count, 2)
        self.notify.assert_called_with(*TICKET)
        self.bad.clear()
        self.advance()
        self.assertTrue(tickets.maintain())
        self.assertEqual(self.notify.call_count, 2)
