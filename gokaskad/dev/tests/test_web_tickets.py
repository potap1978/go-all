"""WHMCS Six-style fixtures. No real partner, profile, browser credentials or Telegram traffic."""
from email.message import Message
from html import escape
from pathlib import Path
import socket
import sys
from types import SimpleNamespace
from unittest.mock import Mock, patch
from urllib.parse import parse_qs

from kaskad.exit_providers import sessions, tickets, web_tickets as web
from tests.helpers import RootCase


TID = "A-42"
PATH = "/viewticket.php?tid=A-42&c=opaque0001"
TOKEN = "synthetic" * 3
LOGOUT = '<a href="logout.php">Sign out</a>'
FORM = f"""<form method="post" action="{escape(PATH)}&amp;postreply=true" id="frmReply">
<input name="token" type="hidden" value="{TOKEN}">
<textarea name="replymessage"></textarea><input name="save" type="submit"></form>"""
TEXT = "Проверьте маршрут & настройки."


def listing(*, status="answered", unread=True, stamp="2025-03-08 14:20:00", path=PATH, empty=False):
    row = "" if empty else f"""<tr>
      <td>Support</td><td><a href="{escape(path.lstrip('/'))}">
        <span class="ticket-number">#A-42</span>
        <span class="ticket-subject{' unread' if unread else ''}">Network &amp; routes</span></a></td>
      <td><span class="label status status-{status}">{status}</span></td>
      <td class="text-center"><span class="hidden">{stamp}</span>08.03.2025 14:20</td></tr>"""
    return f'{LOGOUT}<table id="tableTicketsList"><thead><tr><th>Subject</th></tr></thead><tbody>{row}</tbody></table>'


def reply(text, date, staff=False, files=False):
    attachments = '<div class="attachments"><a href="dl.php?type=ar&id=15">Private attachment</a></div>' if files else ""
    return f"""<div class="ticket-reply markdown-content{' staff' if staff else ''}">
      <div class="date">{date}</div><div class="user"><span>Private author</span></div>
      <div class="message"><p>{escape(text)}</p><hr>Private IP address</div>{attachments}</div>"""


HISTORY = reply("Проверяем", "08.03.2025 14:20", staff=True, files=True) + reply("Question", "08/03/2025 14:10")
ANSWER = reply(TEXT, "08.03.2025 14:30")


class Cookies(list):
    def add_cookie_header(self, request):
        request.add_header("Cookie", "test_cookie=synthetic")

    def extract_cookies(self, response, request):
        pass


class TestWebTickets(RootCase):
    def setUp(self):
        super().setUp()
        self.index = listing()
        self.form = FORM
        self.history = HISTORY
        self.confirmed = ANSWER
        self.cookie = SimpleNamespace(name="test_cookie", value="synthetic", expires=100)
        self.gate = SimpleNamespace(provider="adminvps", origin="https://example.invalid",
                                    profile=Path("fixture"), cookies=Cookies([self.cookie]), portable=lambda c: True)
        self.calls = []
        self.now = Mock(return_value=1800000000)
        for guard in (
            patch.object(socket, "getaddrinfo", side_effect=AssertionError("external DNS")),
            patch.object(socket.socket, "connect", side_effect=AssertionError("external connection")),
            patch.object(web.b, "_connect", side_effect=self.connection),
            patch.object(tickets.time, "time", self.now),
        ):
            guard.start()
            self.addCleanup(guard.stop)

    def connection(self, timeout, provider):
        self.assertEqual(provider, self.gate.provider)
        headers = Message()
        headers["Content-Type"] = "text/html; charset=utf-8"
        conn = SimpleNamespace(headers=headers, status=200, close=lambda: None, getheader=headers.get)

        def request(method, path, body, headers):
            self.calls.append((method, path, body))
            self.assertIn("Cookie", headers)
            if method == "GET" and path == "/supporttickets.php":
                if isinstance(self.index, Exception):
                    raise self.index
                html = self.index
            elif method == "GET" and path == PATH:
                html = LOGOUT + self.form + self.history
            elif method == "POST" and path == PATH + "&postreply=true":
                self.assertEqual(headers["Origin"], self.gate.origin)
                self.assertEqual(parse_qs(body.decode()), {"replymessage": [TEXT], "token": [TOKEN], "save": ["1"]})
                if isinstance(self.confirmed, Exception):
                    raise self.confirmed
                self.history = self.confirmed + self.history
                conn.status, html = 302, ""
            else:
                raise AssertionError("unexpected request")
            conn.payload = html.encode()

        conn.request = request
        conn.getresponse = lambda: conn
        conn.read = lambda n: conn.payload[:n]
        return conn

    def local_worker(self):
        return patch.object(web, "_rpc", side_effect=lambda **req: web._operation(self.gate, req))

    def posts(self):
        return [call for call in self.calls if call[0] == "POST"]

    def test_reads_both_templates_and_excludes_private_fields(self):
        for provider in ("adminvps", "cloudvps"):
            self.gate.provider = provider
            with self.local_worker():
                rows = tickets.list_tickets(provider, "home")
                self.assertEqual(rows["items"], [{"id": TID, "subject": "Network & routes", "status": "open",
                                                  "unread": 1, "updated_at": 1741432800}])
                doc = tickets.read_ticket(provider, "home", TID)
                self.assertTrue(doc["can_reply"])
                messages = doc["messages"]
                self.assertEqual([m["text"] for m in messages], ["Question", "Проверяем"])
                self.assertEqual([m["author"] for m in messages], ["customer", "support"])
                self.assertEqual([m["files_count"] for m in messages], [0, 1])
                self.assertEqual(doc["ticket"]["updated_at"], 1741432800)
                for field in ("Private", "opaque0001", TOKEN, "test_cookie", "dl.php"):
                    self.assertNotIn(field, str((doc, rows)))
        self.assertFalse(self.posts())

    def test_only_an_explicit_human_confirmation_posts_once_and_checks_echo(self):
        key = "cloudvps", "home", TID
        self.gate.provider = key[0]
        with self.local_worker():
            revision = tickets.read_ticket(*key)["revision"]
            bound = dict(revision=revision, actor="telegram", principal="owner")
            review = tickets.prepare_reply(*key, TEXT, **bound)
            bound.update(draft_id=review["draft_id"], approval_id=review["approval_id"])
            for wrong in (dict(actor="ai"), dict(principal="other"), dict(revision="a" * 64)):
                self.assertFalse(tickets.confirm_reply(*key, TEXT, **dict(bound, **wrong))["ok"])
            self.assertFalse(self.posts())
            self.cookie.expires += 1
            sent = tickets.confirm_reply(*key, TEXT, **bound)
            self.assertEqual(sent["code"], "sent")
            self.assertFalse(tickets.confirm_reply(*key, TEXT, **bound)["ok"])
            self.assertEqual(len(self.posts()), 1)
            self.assertEqual(self.calls[-1][:2], ("GET", PATH))
            raw = Path(tickets._path()).read_bytes()
            for field in (TOKEN, TEXT, "Question", "opaque0001", review["approval_id"]):
                self.assertNotIn(field.encode(), raw)

    def test_stale_session_form_ticket_and_changed_thread_cannot_post(self):
        with self.local_worker(), web.open_profile("adminvps", "home") as profile:
            with self.assertRaisesRegex(ValueError, "not_found"):
                profile.read_ticket("different")
            with self.assertRaisesRegex(ValueError, "stale"):
                profile.send_reply(TID, TEXT)
            for form in ("", FORM + FORM, FORM.replace("A-42", "B-42"), FORM.replace(TOKEN, "short"),
                         FORM.replace('name="replymessage"', 'name="replymessage" disabled')):
                self.form = form
                self.assertFalse(profile.read_ticket(TID)["can_reply"])
                with self.assertRaisesRegex(ValueError, "stale"):
                    profile.send_reply(TID, TEXT)
            self.form = FORM
            profile.read_ticket(TID)
            self.history = reply("New answer", "08.03.2025 14:25", True) + HISTORY
            with self.assertRaisesRegex(ValueError, "stale"):
                profile.send_reply(TID, TEXT)
            self.index = listing(status="closed")
            self.assertFalse(profile.read_ticket(TID)["can_reply"])
            self.index = listing()
            profile.read_ticket(TID)
            self.cookie.value = "different-session"
            with self.assertRaisesRegex(ValueError, "stale"):
                profile.send_reply(TID, TEXT)
        self.assertFalse(self.posts())

    def test_uncertain_delivery_or_wrong_sender_never_retries(self):
        for received in ("", reply(TEXT, "08.03.2025 14:30", True), reply("Other", "08.03.2025 14:30"),
                         TimeoutError("private")):
            self.history, self.confirmed = HISTORY, received
            with self.local_worker(), web.open_profile("adminvps", "home") as profile:
                profile.read_ticket(TID)
                before = len(self.posts())
                with self.assertRaisesRegex(ValueError, "unverified"):
                    profile.send_reply(TID, TEXT)
                with self.assertRaisesRegex(ValueError, "stale"):
                    profile.send_reply(TID, TEXT)
                self.assertEqual(len(self.posts()), before + 1)

    def test_session_change_during_last_read_blocks_the_write(self):
        with self.local_worker(), web.open_profile("adminvps", "home") as profile:
            profile.read_ticket(TID)
            self.gate.cookies.extract_cookies = lambda *_: setattr(self.cookie, "value", "another-owner")
            with self.assertRaisesRegex(ValueError, "^stale$"):
                profile.send_reply(TID, TEXT)
        self.assertFalse(self.posts())

    def test_localized_whmcs_status_and_visible_date_fallback(self):
        self.index = listing(status="custom", stamp="not-a-date").replace(">custom<", ">Отвечен<")
        with self.local_worker(), web.open_profile("adminvps", "home") as profile:
            row, = profile.list_tickets()
            self.assertTrue(row["support_reply"])
            self.assertEqual(row["updated_at"], 1741432800)
            self.index = listing(status="customer-reply")
            self.assertFalse(profile.list_tickets()[0]["support_reply"])

    def test_no_external_link_fallback_and_missing_auth_is_not_an_empty_list(self):
        with self.local_worker(), web.open_profile("adminvps", "home") as profile:
            self.index = listing(empty=True)
            self.assertEqual(profile.list_tickets(), [])
            for html, expected in ((listing(path="https://example.invalid" + PATH), "layout_changed"),
                                   (LOGOUT + '<table id="tableTicketsList"></table>', "layout_changed"),
                                   (LOGOUT, "layout_changed"), ('<form action="/login"></form>', "login_required"),
                                   ('<div class="h-captcha"></div>', "captcha_required")):
                self.index = html
                with self.assertRaisesRegex(ValueError, expected):
                    profile.list_tickets()
            self.assertTrue(all(call[1] == "/supporttickets.php" for call in self.calls))

    def test_isolated_worker_rejects_a_guest_before_opening_a_profile(self):
        with patch.object(web.b, "_command", return_value=[sys.executable, "-I", "-"]):
            with self.assertRaisesRegex(ValueError, "^blocked$"):
                web._rpc(op="probe", provider="adminvps", account="review_guest")

    def test_background_uses_only_index_preserves_unread_and_recovers_after_outage(self):
        sessions.record(dict(provider="adminvps", account_id="home", action="session_check", state="done",
                             code="ok", result={"ok": True, "authenticated": True}))
        notice = Mock(side_effect=[False, True, True, True])

        def tick(page):
            self.index = page
            self.now.return_value += 120
            self.assertTrue(tickets.maintain(notify=notice))

        with self.local_worker():
            tick(listing())
            tick(listing())
            tick(listing(status="customer-reply"))
            tick(listing(unread=False))
            tick(TimeoutError())
            notice.assert_not_called()
            tick(listing(stamp="2025-03-08 14:45:00"))
            tick(listing(stamp="2025-03-08 14:45:00"))
            tick(listing(stamp="2025-03-08 14:45:00"))
            self.assertEqual(notice.call_count, 2)
            # A changed marker is enough, even if the server timezone shifted backwards.
            tick(listing(stamp="2025-03-08 12:46:00"))
            tick(listing(stamp="2025-03-08 12:46:00"))
            self.assertEqual(notice.call_count, 3)
            self.cookie.value = "other-owner"
            tick(listing(stamp="2025-03-08 15:00:00"))
            self.assertEqual(notice.call_count, 3)
            notice.assert_called_with("adminvps", "home", TID)
        self.assertTrue(all(call[:2] == ("GET", "/supporttickets.php") for call in self.calls))
