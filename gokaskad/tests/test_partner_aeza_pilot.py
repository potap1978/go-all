"""Offline only: mocked CDP and no existing browser profile."""
import contextlib
from decimal import Decimal
import json
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest import mock

from kaskad.exit_providers import aeza_pilot as pilot, browser as b, interactive as win


def product(**fields):
    return dict(dict(id=125, typeSlug="vps", name="FRA Basic", isPublic=True, isAvailable=True,
                     prices={"base": {"hour": Decimal(".00000123"), "month": 120}, "first": {"month": 100}},
                     tags=[]), **fields)


def catalog(*items):
    return dict(items=list(items), total=len(items))


class Preview(unittest.TestCase):
    def test_sanitized_selection(self):
        plans = pilot._catalog(catalog(product(), product(id=11, tags=["PROMO"]), product(id=12, name="<html>"),
                                       product(id=13, isPublic=False), product(id=14, isAvailable=False)), "USD")
        self.assertEqual(list(plans), ["125:hour", "125:month", "11:month"])
        self.assertEqual(plans["125:hour"]["price"], "0.00000123")
        self.assertEqual(plans["125:month"]["price"], "100.00")
        self.assertEqual(len(pilot._catalog(catalog(*(product(id=i + 1) for i in range(300))), "EUR")), 500)
        for value in (True, -1, "1", Decimal("1.000000001"), Decimal("NaN")):
            self.assertIsNone(pilot._money(value))

    def test_browser_never_borrows_an_api_key(self):
        pipe = mock.Mock()
        for path in ("/api/v2/services/orders", "//elsewhere.invalid", pilot._ME + "?extra=1"):
            with self.assertRaisesRegex(b._Stop, "^blocked$"):
                pilot._get(pipe, 1, path)
        pipe.call.assert_not_called()
        for status in (401, 403):
            pipe.call.return_value = {"result": {"value": {"status": status}}}
            with self.assertRaisesRegex(b._Stop, "^not_available$"):
                pilot._get(pipe, 1, pilot._ME)
        expression = pipe.call.call_args.kwargs["expression"]
        self.assertIn('credentials:"same-origin"', expression)
        self.assertIn('redirect:"error"', expression)
        for forbidden in ("Authorization", "Bearer", "storage", "cookie", "x-api-key", "POST"):
            self.assertNotIn(forbidden.lower(), expression.lower())

    def test_selection_and_recheck(self):
        owner = dict(status="active", id=92, currency="USD")
        plans = catalog(product())
        quote = dict(availability=dict(status="ok", resourcesAvailable=True, ipv4Available=True),
                     items=[{"slug": "base", "price": 100}], totalPrice=100)
        for account, price, expected in ((owner, quote, "not_available"),
                                         (owner, dict(quote, totalPrice=101), "quote_changed"),
                                         (dict(owner, id=93), quote, "quote_changed")):
            get = mock.Mock(side_effect=[owner, plans, account, plans, price])
            with self.assertRaisesRegex(b._Stop, "^%s$" % expected):
                pilot._preview(get, lambda opts: "125:month", mock.Mock())
        for selection in (None, 125, "123:month", "125:hour&termCount=4"):
            with self.assertRaisesRegex(b._Stop, "^blocked$"):
                pilot._preview(mock.Mock(side_effect=[owner, plans]), lambda opts: selection, mock.Mock())

    def test_only_read_requests_in_tab(self):
        with mock.patch.object(win._Window, "begin"), mock.patch.object(win._Window, "inspect", return_value="signed"), \
                mock.patch.object(win._Window, "post") as post, mock.patch.object(win._Window, "call", side_effect=[
                    {"frameTree": {"frame": {"url": pilot._ORIGIN + "/", "id": "abc"}}},
                    {"executionContextId": 22}]):
            pipe, ctx = pilot._window(None, None, None, pilot.time.monotonic() + 60)
            self.assertEqual(ctx, 22)
            for method, url, expected in (("POST", pilot._ORIGIN + "/api/v2/auth", "Fetch.failRequest"),
                                          ("GET", pilot._ORIGIN + "/api/v2/services/9", "Fetch.failRequest"),
                                          ("GET", "https://other.invalid/", "Fetch.failRequest"),
                                          ("GET", pilot._ORIGIN + pilot._ME, "Fetch.continueRequest")):
                pipe.event({"method": "Fetch.requestPaused", "params": {
                    "requestId": "one", "request": {"method": method, "url": url}, "resourceType": "Fetch"}})
                self.assertEqual(post.call_args.args[0], expected)

    def test_worker_uses_one_tab_and_never_approves_or_captures(self):
        worker = {"b": b, "win": win}
        exec(Path(pilot.__file__).read_bytes(), worker)
        profile = mock.MagicMock()
        profile.__truediv__.return_value.is_dir.return_value = True
        approve, observe = mock.Mock(), mock.Mock()
        owner = dict(status="active", id=23, currency="RUB")
        plans = catalog(product())
        response = dict(availability=dict(status="ok", resourcesAvailable=True, ipv4Available=True),
                        items=[{"slug": "base", "price": 100}], totalPrice=100)
        for stop in (None, b._Stop("cancelled")):
            choice = mock.Mock(return_value="125:month", side_effect=stop)
            pipe = mock.Mock()
            pipe.call.side_effect = [{"result": {"value": {"status": 200, "raw": json.dumps(doc, default=float)}}}
                                     for doc in (owner, plans, owner, plans, response)]
            worker["_window"] = mock.Mock(return_value=(pipe, 8))
            with mock.patch.object(pilot.os, "geteuid", return_value=999), \
                    mock.patch.object(pilot.pwd, "getpwuid", return_value=SimpleNamespace(pw_dir="offline")), \
                    mock.patch.object(b, "_locked", return_value=contextlib.nullcontext(profile)), \
                    mock.patch.object(b, "_slot", return_value=contextlib.nullcontext()), \
                    mock.patch.object(b, "_private", return_value=True), \
                    mock.patch.object(b, "_chrome", return_value=contextlib.nullcontext((1, 2, 3))) as chrome:
                with self.assertRaisesRegex(b._Stop, "^cancelled$" if stop else "^not_available$"):
                    worker["run"]("aeza", "default", "k3-123456abcdef", choice, approve, observe)
                chrome.assert_called_once()
                choice.assert_called_once()
                self.assertEqual(pipe.call.call_count, 2 if stop else 5)
                approve.assert_not_called()
                self.assertTrue(all(len(call.args) == 1 for call in observe.call_args_list))
