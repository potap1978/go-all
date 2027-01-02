"""Synthetic Aeza v2 DTOs. Tests never load a key or make DNS/network requests."""
import os
import tempfile
import unittest
from unittest import mock

from kaskad.exit_providers import aeza, aeza_adapter as adapter, browser, control, sessions
from tests.test_partner_aeza import _Reply

_ACCOUNT = dict(id=18, status="active", currency="EUR", balance=6000, email="PRIVATE")
_PRODUCT = dict(id=42, name="Paris-1", isPublic=True, isAvailable=True, typeSlug="vps")
_CATALOG = dict(items=[_PRODUCT], total=1)
_SERVICE = dict(id=72, typeSlug="vps", ownerId=18, status="active", productName="Paris-1",
                ip="PRIVATE", name="PRIVATE", secureParameters={"password": "PRIVATE"})
_PRICE = dict(totalPrice=12.35, items=[dict(slug="base", price=12.35)], totalPriceWithBackups=33,
              prolongPrice=15, availability=dict(status="ok", resourcesAvailable=True,
                                                 ipv4Available=False, ipv6Available=True))
_IP_PRICE = dict(changePrice=4.25, price=1, installPrice=2, termLimits={})


class PreviewTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.start(mock.patch.dict(os.environ, KASKAD_ROOT=temp.name))
        self.connect = self.start(mock.patch.object(browser, "_connect"))
        self.read = self.start(mock.patch.object(aeza, "_read", return_value=b"TEST-ONLY"))
        self.conn = self.connect.return_value

    def start(self, patch):
        self.addCleanup(patch.stop)
        return patch.start()

    def feed(self, *bodies):
        self.connect.reset_mock()
        self.conn.getresponse.side_effect = [b if isinstance(b, _Reply) else _Reply(b) for b in bodies]

    def order(self, **kwargs):
        return adapter.preview("default", "order", product_id=42, **kwargs)

    def change_ip(self):
        return adapter.preview("default", "change_ip", service_id=72)

    def assert_paths(self, *paths):
        self.assertEqual(self.connect.call_args_list, [mock.call(7, "aeza")] * len(paths))
        self.assertEqual([call.args for call in self.conn.request.call_args_list],
                         [("GET", path) for path in paths])
        self.assertEqual(self.conn.close.call_count, len(paths))

    def test_base_order_in_account_currency(self):
        self.feed(_ACCOUNT, _CATALOG, _PRICE)
        result = self.order(count=3, term="day", term_count=2)
        self.assertEqual(result, dict(ok=True, code="estimate", action="order", count=3,
                                      term="day", term_count=2, unit_price="12.35",
                                      price="37.05", currency="EUR"))
        self.assert_paths("/api/v2/accounts/me", "/api/v2/services/products?type=vps",
                          "/api/v2/services/orders/price?productId=42&paymentTerm=day&termCount=2")
        other = mock.Mock()
        other.quote.return_value = result
        self.assertIsNone(control._quote(other, {}))
        self.assertFalse(os.path.exists(control._path()))

    def test_preview_accepts_provider_currency_and_exact_integer_counts(self):
        self.feed(dict(_ACCOUNT, currency="CHF"), _CATALOG, dict(_PRICE, totalPrice=1))
        result = self.order(count=2**53 - 1, term="eternal")
        self.assertEqual((result["price"], result["currency"]), ("9007199254740991.00", "CHF"))
        self.feed(dict(_ACCOUNT, currency="KZT"), _CATALOG, _PRICE)
        self.assertEqual(self.order(count=11, term_count=25)["price"], "135.85")

    def test_id_types_period_and_action_rejected_locally(self):
        for invalid_id in ("42", True, 42.0, None, -1, 0, 10**15):
            self.assertEqual(adapter.preview("default", "order", product_id=invalid_id)["code"], "invalid")
            self.assertEqual(adapter.service_status("default", invalid_id)["code"], "invalid")
        for keyword, values in (("term", ["forever", "month&arg=1", True, []]),
                                ("term_count", [0, 2**53, True, "5", 1.0]),
                                ("count", [2**53, 0, True, "5", 1.5]), ("service_id", [7])):
            for value in values:
                self.assertEqual(self.order(**{keyword: value})["code"], "invalid")
        for extra in (dict(count=2), dict(term_count=2), dict(term="day"), dict(product_id=42)):
            result = adapter.preview("default", "change_ip", service_id=72, **extra)
            self.assertEqual(result["code"], "invalid")
        for action in ("delete", "pay", "reinstall", "register", ["order"]):
            self.assertEqual(adapter.preview("default", action)["code"], "unsupported")
            self.assertEqual(adapter.choices("default", action)["code"], "unsupported")
        for account in ("review_guest", "../default", "", None):
            self.assertEqual(adapter.choices(account, "order")["code"], "invalid")
        self.read.assert_not_called()
        self.connect.assert_not_called()

    def test_account_must_be_active_and_currency_explicit(self):
        for currency in (None, "", True, "???", "INVALID", "eur"):
            self.feed(dict(_ACCOUNT, currency=currency))
            self.assertEqual(self.order(), {"ok": False, "code": "layout_changed"})
            self.assert_paths("/api/v2/accounts/me")
        self.feed(dict(_ACCOUNT, status="blocked"))
        self.assertEqual(self.change_ip(), {"ok": False, "code": "blocked"})
        self.assert_paths("/api/v2/accounts/me")
        self.feed(_ACCOUNT, _CATALOG, dict(_PRICE, currency="RUB"))
        self.assertEqual(self.order(), {"ok": False, "code": "layout_changed"})

    def test_catalog_is_filtered_and_sanitized(self):
        rows = [_PRODUCT, dict(_PRODUCT, id=50, isAvailable=False), dict(_PRODUCT, id=51, isPublic=False),
                dict(_PRODUCT, id=52, typeSlug="other"), dict(_PRODUCT, id=53, name="<html>")]
        self.feed(_ACCOUNT, dict(total=len(rows), items=rows))
        self.assertEqual(adapter.choices("default", "order"),
                         dict(ok=True, code="ok", items=[dict(id=42, name="Paris-1"),
                                                        dict(id=53, name="VPS")], truncated=False))
        self.feed(_ACCOUNT, dict(total=2, items=[_PRODUCT, _PRODUCT]))
        self.assertEqual(self.order()["code"], "layout_changed")
        self.feed(_ACCOUNT, dict(total=1, items=[dict(_PRODUCT, isAvailable=False)]))
        self.assertEqual(self.order()["code"], "not_available")
        self.assertEqual(self.conn.request.call_count, 2)

    def test_service_list_never_forwards_owner_or_parameters(self):
        rows = [_SERVICE] + [dict(_SERVICE, id=i, status="suspended") for i in range(1, 50)]
        self.feed(_ACCOUNT, dict(total=52, items=rows))
        self.assertEqual(adapter.choices("default", "change_ip"),
                         dict(ok=True, code="ok", items=[dict(id=72, name="Paris-1")], truncated=True))
        self.assert_paths("/api/v2/accounts/me", "/api/v2/services?limit=50")

    def test_price_must_be_present_positive_available_and_well_formed(self):
        for field in (None, False, True, "123", 0, -1, .000000001, 1.000000001, 10**16):
            self.feed(_ACCOUNT, _CATALOG, dict(_PRICE, totalPrice=field))
            self.assertEqual(self.order(), {"ok": False, "code": "layout_changed"})
        for field in ("items", "totalPrice"):
            self.feed(_ACCOUNT, _CATALOG, {k: v for k, v in _PRICE.items() if k != field})
            self.assertEqual(self.order()["code"], "layout_changed")
        self.feed(_ACCOUNT, _CATALOG, dict(_PRICE, totalPrice=5000000000000000))
        self.assertEqual(self.order(count=2)["code"], "layout_changed")
        for change in (dict(status="not_enough_ips"), dict(resourcesAvailable=False), dict(ipv6Available=False)):
            self.feed(_ACCOUNT, _CATALOG, dict(_PRICE, availability=dict(_PRICE["availability"], **change)))
            self.assertEqual(self.order()["code"], "not_available")

    def test_fractional_cent_preserves_unit_and_total(self):
        for unit, individual, total in ((.015, "0.015", "0.03"), (.00000001, "0.00000001", "0.00000002"),
                                        (5, "5.00", "10.00"), (1.05, "1.05", "2.10")):
            self.feed(_ACCOUNT, _CATALOG, dict(_PRICE, totalPrice=unit))
            result = self.order(count=2, term="hour")
            self.assertEqual((result["unit_price"], result["price"]), (individual, total))

    def test_ambiguous_json_fields_are_rejected(self):
        for body in (b'{"changePrice":5,"changePrice":6}', b'{"changePrice":NaN}',
                     b'{"changePrice":5,"price":Infinity}'):
            self.feed(_ACCOUNT, _SERVICE, body)
            self.assertEqual(self.change_ip(), {"ok": False, "code": "layout_changed"})

    def test_change_ip_only_one_time_price_for_owned_service(self):
        self.feed(dict(_ACCOUNT, currency="USD"), _SERVICE, _IP_PRICE)
        self.assertEqual(self.change_ip(), dict(ok=True, code="estimate", action="change_ip", count=1,
                                                term="once", term_count=1, unit_price="4.25",
                                                price="4.25", currency="USD"))
        self.assert_paths("/api/v2/accounts/me", "/api/v2/services/72",
                          "/api/v2/services/72/networks/ipv4/price")
        self.feed(_ACCOUNT, _SERVICE, dict(price=1, installPrice=2))
        self.assertEqual(self.change_ip()["code"], "layout_changed")
        for fields, code in ((dict(ownerId=19), "blocked"), (dict(id=71), "blocked"),
                             (dict(typeSlug="domain"), "unsupported"), (dict(status="suspended"), "not_available"),
                             (dict(status="new"), "layout_changed")):
            self.feed(_ACCOUNT, dict(_SERVICE, **fields))
            self.assertEqual(self.change_ip(), {"ok": False, "code": code})
            self.assertEqual(self.conn.request.call_count, 2)

    def test_service_status_never_means_bound(self):
        for state in ("activation_wait", "active", "deleted", "rescue"):
            self.feed(_ACCOUNT, dict(_SERVICE, status=state))
            self.assertEqual(adapter.service_status("default", 72), dict(ok=True, code="ok", status=state))

    def test_disabled_profile_stops_before_key_access_or_follow_up_get(self):
        with control._db() as db:
            sessions._schema(db)
            sessions._discover(db, [("aeza", "default")], 0)
        self.assertTrue(sessions.set_enabled("aeza", "default", False)["ok"])
        for result in (self.order(), self.change_ip(), adapter.choices("default", "order"),
                       adapter.service_status("default", 72)):
            self.assertEqual(result, dict(ok=False, code="disabled"))
        self.read.assert_not_called()
        self.connect.assert_not_called()
        self.assertTrue(sessions.set_enabled("aeza", "default", True)["ok"])

        def disable():
            sessions.set_enabled("aeza", "default", False)
            return _Reply(_ACCOUNT)

        self.conn.getresponse.side_effect = disable
        self.assertEqual(self.order(), dict(ok=False, code="disabled"))
        self.assert_paths("/api/v2/accounts/me")

    def test_no_retry_redirect_or_exception_details(self):
        for status, code in ((401, "login_required"), (403, "login_required"), (302, "blocked"),
                             (429, "unavailable"), (503, "unavailable")):
            self.feed(_ACCOUNT, _CATALOG, _Reply({"error": "PRIVATE"}, status=status))
            self.assertEqual(self.order(), dict(ok=False, code=code))
            self.assertEqual(self.conn.request.call_count, 3)
        self.conn.request.side_effect = TimeoutError("PRIVATE")
        self.assertEqual(self.order(), dict(ok=False, code="timeout"))
        self.read.side_effect = OSError("PRIVATE")
        self.assertEqual(self.order(), dict(ok=False, code="unavailable"))

    def test_transport_rejects_arbitrary_in_host_get(self):
        for path in ("https://my.aeza.net/api/v2/accounts/me", "//example.invalid", "/api/v2/services/0",
                     "/api/v2/services/42/delete", "/api/v2/services/42?arg=1", "/api/v2/services/42/../me",
                     "/api/v2/services?limit=50\r\nX: forged", "/api/v2/services/products?type=vps&arg=1",
                     "/api/v2/services/orders/price?productId=42&paymentTerm=month&termCount=9007199254740992",
                     "/api/v2/services/orders/price?productId=42&paymentTerm=month&termCount=2&x=y",
                     None):
            with self.assertRaisesRegex(aeza._Stop, "blocked"):
                aeza._get(path, b"TEST-ONLY")
        with self.assertRaisesRegex(aeza._Stop, "blocked"):
            aeza._get("/api/v2/accounts/me", b"TEST-ONLY\r\nX: forged")
        self.connect.assert_not_called()
