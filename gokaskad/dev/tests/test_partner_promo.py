"""Isolated WHMCS cart fixture. Never send requests, coupons or cookies to a partner."""
import contextlib
import http.server
import json
import os
import sys
import tempfile
import threading
import unittest
from unittest import mock
from urllib.parse import parse_qsl

from kaskad.exit_providers import browser as b, promo


class PolicyTest(unittest.TestCase):
    def test_unknown_provider_account_or_code_never_start(self):
        with mock.patch.object(b, "_stream") as stream:
            for provider, account, coupon in (("aeza", "a", "OFF60"), ("cloudvps", "a", "antenka20"),
                                              ("adminvps", "a", "notacode"), ("adminvps", "../a", "OFF60"),
                                              ("adminvps", "a", "OFF60&checkout=1"), (None, "a", [])):
                self.assertEqual(promo.run(provider, account, coupon), {"ok": False, "code": "blocked"})
            stream.assert_not_called()

    def test_standalone_worker_rechecks_allowlist_from_unmodified_stdin(self):
        # Exercise exactly the production interpreter invocation, independent of
        # the loopback fixture bootstrap. Unsupported codes stop before profile I/O.
        events = []
        command = [sys.executable, "-I", "-", "cloudvps", "test", "antenka20"]
        raw = b._stream(command, promo._source(), events.append)
        self.assertEqual(json.loads(raw), "blocked")
        self.assertEqual(events, [])

    def test_worker_result_is_an_enum(self):
        with mock.patch.object(b, "_command", return_value=["mock"]), mock.patch.object(b, "_stream") as stream:
            for response in (b'{"token":"PRIVATE"}', b'"PRIVATE"', b'not-json', b'"applied"\n"PRIVATE"'):
                stream.return_value = response
                result = promo.run("adminvps", "a", "OFF60")
                self.assertFalse(result["ok"])
                self.assertNotIn("PRIVATE", json.dumps(result))

    def test_cart_gate_rejects_replay_other_origins_and_untyped_fields(self):
        with tempfile.TemporaryDirectory() as home, b._locked(home, "adminvps", "local") as path, \
                mock.patch.object(b, "_connect") as connect:
            gate = promo._Cart(path, "adminvps", "local", "OFF60")
            gate.cookies.set_cookie(b._transfer_cookie(["test", "mock", None]))
            url = gate.origin + promo._CART
            body = "token=synthetic&promocode=OFF60&validatepromo=Apply"
            args = dict(method="POST", url=url, postData=body)
            for phase in ((False, False, False), (True, False, False), (True, True, True)):
                gate.initial, gate.armed, gate.sent = phase
                with self.assertRaisesRegex(b._Stop, "blocked"):
                    gate.fetch(args, "Document", 1)
            gate.initial, gate.armed, gate.sent = True, True, False
            for payload in (body + "&checkout=1", body.replace("OFF60", "OTHER"), body + "&token=again",
                            body.replace("token=", "unexpected="), body.replace("synthetic", ""),
                            body.replace("synthetic", "bad%0Atoken"), body.replace("Apply", "%0D%0A"),
                            body + "x" * 2049, "token=x&validatepromo=1&promocode=%ff", "malformed"):
                with self.assertRaisesRegex(b._Stop, "blocked"):
                    gate.fetch(dict(args, postData=payload), "Document", 1)
            for dest in (url + "&checkout=1", gate.origin + "/cart.php?a=checkout",
                         "https://client.cloudvps.by" + promo._CART, "http://127.0.0.1/"):
                with self.assertRaisesRegex(b._Stop, "blocked"):
                    gate.fetch(dict(args, url=dest), "Document", 1)
            with self.assertRaisesRegex(b._Stop, "blocked"):
                gate.fetch(args, "XHR", 1)
            connect.assert_not_called()


# A small original fixture using the field names and structure of WHMCS standard_cart.
_ITEM = '<a href="/logout">Logout</a><div class="view-cart-items"><div class="item">PRIVATE</div></div>'
_FORM = """<section id="applyPromo" class="promo"><form method="post" action="/cart.php?a=view">
<input type="hidden" name="token" value="synthetic">
<input type="text" name="promocode" id="inputPromotionCode" required>
<button type="submit" name="validatepromo" value="Применить">Apply</button>
</form></section><script>fetch("/mutate")</script><img src="/also-blocked">"""
_APPLIED = """<section id="applyPromo" class="promo"><div class="view-cart-promotion-code">OFF60 - discount</div>
<a href="/cart.php?a=removepromo">Remove coupon</a></section>
<div class="order-summary" id="orderSummary"><span id="discount">-123.45 ₽</span></div>"""


class _WHMCS(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def html(self, page):
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write(page.encode())

    def redirect(self, dest):
        self.send_response(303)
        self.send_header("Location", dest)
        self.end_headers()

    def do_GET(self):
        self.server.calls.append(("GET", self.path))
        if self.path != promo._CART or self.headers.get("Cookie") != "session=synthetic":
            self.send_error(403)
            return
        mode = self.server.mode
        if mode == "login_redirect":
            return self.redirect("/login")
        if mode == "redirect" and self.server.fields:
            return self.html(_ITEM + _APPLIED)
        page = {
            "login": '<input type="password">',
            "captcha": '<input name="code">',
            "no_cart": '<a href="/logout">Logout</a>' + _FORM,
            "already": _ITEM + _APPLIED,
            "other": _ITEM + _APPLIED.replace("OFF60 - discount", "OTHER - includes OFF60 in description"),
            "extra": _ITEM + _FORM.replace("</form>", '<input type="hidden" name="checkout" value="1"></form>'),
            "missing_token": _ITEM + _FORM.replace('name="token"', 'name="other"'),
            "override": _ITEM + _FORM.replace("<button ", '<button formaction="/checkout" '),
            "truncated": _ITEM + _FORM.replace("required", 'maxlength="3" required'),
            "bad_path": _ITEM + _FORM.replace("a=view", "a=checkout"),
        }.get(mode, _ITEM + _FORM)
        self.html(page)

    def do_POST(self):
        self.server.calls.append(("POST", self.path))
        body = self.rfile.read(int(self.headers["Content-Length"]))
        self.server.fields.append(parse_qsl(body.decode(), keep_blank_values=True))
        mode = self.server.mode
        if mode == "redirect":
            return self.redirect(promo._CART)
        if mode == "checkout_redirect":
            return self.redirect("/cart.php?a=checkout")
        if mode == "login_after":
            return self.redirect("/login")
        if mode == "failure":
            self.send_error(503)
            return
        page = {
            "rejected": '<div class="alert alert-warning">Промокод недействителен</div>' + _FORM,
            "conflict": '<div class="alert alert-danger">Invalid promo</div>' + _APPLIED,
            "echo": _FORM.replace("required", 'value="OFF60" required'),
            "other_after": _APPLIED.replace("OFF60 - discount", "OTHER - includes OFF60 in description"),
            "missing_amount": _APPLIED.replace('id="discount"', 'id="other"'),
            "zero": _APPLIED.replace("-123.45", "0.00"),
            "wrong_link": _APPLIED.replace('/cart.php?a=removepromo', 'https://other.invalid/cart.php?a=removepromo'),
            "hidden": _APPLIED.replace("<section ", '<section hidden '),
            "plain_text": '<div class="alert-success">Coupon applied: OFF60</div>',
        }.get(mode, _APPLIED)
        self.html(_ITEM + page)


# Execute the full production stream and its two trusted modules in an isolated
# interpreter. Only the test bootstrap substitutes a temporary home and local transport.
_BOOTSTRAP = r"""
import http.client,sys,types
prefix, sep, main = sys.stdin.buffer.read().rpartition(b'if __name__ == "__main__":')
assert sep
exec(prefix)
home, port = sys.argv[1], int(sys.argv[2])
sys.argv = [sys.argv[0]] + sys.argv[3:]
pwd.getpwuid = lambda uid: types.SimpleNamespace(pw_dir=home)
b._connect = lambda timeout, provider: http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
exec(sep + main)
"""


@unittest.skipUnless(os.geteuid() != 0 and b._binary(), "requires desktop Chromium under an unprivileged UID")
class CartChromeTest(unittest.TestCase):
    def setUp(self):
        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        self.home = stack.enter_context(tempfile.TemporaryDirectory())
        self.server = stack.enter_context(http.server.ThreadingHTTPServer(("127.0.0.1", 0), _WHMCS))
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        stack.callback(self.server.shutdown)
        command = [sys.executable, "-I", "-c", _BOOTSTRAP, self.home, str(self.server.server_address[1])]
        stack.enter_context(mock.patch.object(b, "_command", return_value=command))

    def check_mode(self, mode, expected, posts, provider="adminvps", verified=True):
        self.server.mode, self.server.calls, self.server.fields = mode, [], []
        with b._locked(self.home, provider, "cart") as profile:
            gate = b._Gate(profile, "session_check", provider)
            gate.cookies.set_cookie(b._transfer_cookie(["session", "synthetic", None], provider))
            gate._save()
            if verified:
                gate.mark_verified("cart")
            else:
                gate.clear_verified()
        events = []
        result = promo.run(provider, "cart", "OFF60", events.append)
        self.assertEqual(result, {"ok": expected in ("applied", "already_applied"), "code": expected})
        self.assertEqual(len(self.server.fields), posts)
        self.assertNotIn("PRIVATE", json.dumps(events))
        self.assertNotIn("OFF60", json.dumps(events))
        self.assertNotIn("synthetic", json.dumps(events))
        self.assertFalse(any(path != promo._CART for _, path in self.server.calls))
        if expected in ("login_required", "captcha_required"):
            self.assertFalse(b._Gate(profile, "session_check", provider).verified("cart"))
        return events

    def test_real_typing_exact_fields_and_one_redirect(self):
        for provider, mode in (("adminvps", "success"), ("cloudvps", "redirect")):
            with self.subTest(provider=provider):
                events = self.check_mode(mode, "applied", 1, provider)
                self.assertEqual([e["length"] for e in events if e["step"] == "typing"], [1, 2, 3, 4, 5])
                self.assertIn("frame", [e["step"] for e in events])
                self.assertIn("validate", [e["step"] for e in events])
                self.assertEqual(self.server.fields, [[("token", "synthetic"), ("promocode", "OFF60"),
                                                       ("validatepromo", "Применить")]])
                methods = [method for method, _ in self.server.calls]
                self.assertEqual(methods, ["GET", "POST", "GET"] if mode == "redirect" else ["GET", "POST"])

    def test_never_submit_without_verified_profile(self):
        self.check_mode("success", "login_required", 0, verified=False)
        self.assertEqual(self.server.calls, [])

    def test_preconditions_stop_before_post(self):
        for mode, expected in (("login", "login_required"), ("login_redirect", "login_required"),
                               ("captcha", "captcha_required"), ("no_cart", "no_cart"),
                               ("already", "already_applied"), ("other", "other_code"),
                               ("extra", "blocked"), ("missing_token", "layout_changed"),
                               ("override", "layout_changed"), ("truncated", "layout_changed"),
                               ("bad_path", "layout_changed")):
            with self.subTest(mode=mode):
                self.check_mode(mode, expected, 0)

    def test_server_must_confirm_exact_promo_and_nonzero_discount(self):
        for mode, expected in (("rejected", "rejected"), ("conflict", "rejected"),
                               ("checkout_redirect", "blocked"), ("login_after", "login_required"),
                               ("failure", "unconfirmed"), ("echo", "unconfirmed"),
                               ("plain_text", "unconfirmed"), ("other_after", "unconfirmed"),
                               ("missing_amount", "unconfirmed"), ("zero", "unconfirmed"),
                               ("wrong_link", "unconfirmed"), ("hidden", "unconfirmed")):
            with self.subTest(mode=mode):
                self.check_mode(mode, expected, 1)
