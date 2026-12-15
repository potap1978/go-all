"""Hosted payment links never send card data, authorize orders or accept URLs from the caller."""
import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from kaskad.exit_providers import aeza, billing, sessions
from kaskad.panel import api, routes
from tests.panel.panelcase import PanelCase

_ROUTE = "/api/gw/exit-providers/billing"
_SESSION = dict(provider="adminvps", account_id="local", enabled=True, status="active")


class BillingApi(PanelCase):
    def test_owner_only_no_cache(self):
        path, _ = routes.find("POST", _ROUTE)
        self.assertEqual(path.auth, "admin")
        self.assertTrue(path.csrf)
        self.assertEqual(routes.find("GET", _ROUTE)[0], "method")
        args = dict(provider="adminvps", account_id="local")
        with patch.object(billing, "status", return_value={"ok": True}) as read:
            self.assertIn(self.call("POST", _ROUTE, args, csrf=False).status, (400, 403))
            self.assertIn(self.call("POST", _ROUTE, args, tunnel=False).status, (401, 403, 404))
            read.assert_not_called()
            resp = self.call("POST", _ROUTE, args)
            self.assertEqual(resp.status, 200)
            self.assertIn("no-store", resp.headers["cache-control"])
            self.assertIs(path.handler, api.gw_provider_billing)
            read.assert_called_once_with(args)


class TestBilling(unittest.TestCase):
    def test_no_arbitrary_fields_or_disabled_profile(self):
        args = dict(provider="adminvps", account_id="local")
        with patch.object(sessions, "list_status", return_value=[dict(_SESSION, enabled=False)]), \
                patch.object(billing, "_summary") as read:
            for bad in (None, [], dict(args, url="https://example.org"), dict(args, card="TEST"),
                        dict(args, method="post"), dict(args, provider="other"), dict(args, account_id="review_guest")):
                self.assertEqual(billing.status(bad)["code"], "invalid")
            self.assertFalse(billing.status(args)["ok"])
            read.assert_not_called()

    def test_admin_presence_only_and_no_false_positive(self):
        page = billing._Billing()
        page.feed('''<a href="/logout.php">Exit</a><div>Ваш баланс составляет 12.30 руб.</div>
          <table id="payMethodList"><tr><td colspan="6">Способы оплаты еще не созданы</td></tr></table>
          <table id="sbpPayMethodList"><tr><td colspan="3">Не привязан. Автооплата через СБП</td></tr></table>
          <form id="frmSbpUnbind"><input name="paymaster_sbp_unbind" value="1"></form>''')
        self.assertEqual(page.status(), {"card": "none", "sbp": "none"})
        self.assertEqual(page.balance, {"12.30"})
        for ident, key in (("payMethodList", "card"), ("sbpPayMethodList", "sbp")):
            html = ('<table id="%s"><tr><td>PRIVATE</td><td>TEST</td><td>'
                    '<button class="btn-unbind">remove</button></td></tr></table>' % ident)
            page = billing._Billing()
            page.feed(html)
            self.assertEqual(page.status(), {})
            page.feed('<a href="/logout.php">exit</a>')
            self.assertEqual(page.status(), {key: "linked"})
            page.feed(html)
            self.assertEqual(page.status(), {})

    def test_worker_cannot_choose_destination_or_leak_secrets(self):
        raw = dict(url="https://example.org", id="PRIVATE", balance="PRIVATE", currency="RUB",
                   card="unknown", sbp="linked", offers=["sbp", "bank", "card", "card"], topup=True)
        with patch.object(billing.b, "_command", return_value=["python"]), \
                patch.object(billing.subprocess, "run", return_value=SimpleNamespace(
                    returncode=0, stdout=json.dumps(raw).encode())):
            self.assertEqual(billing._summary("adminvps", "local"),
                             dict(sbp="linked", topup=True, offers=["card", "sbp"]))
        gate = SimpleNamespace(provider="adminvps")
        for path in ("/account/paymentmethods/add", "/pay", "/clientarea.php?action=addfunds&amount=1"):
            with self.assertRaises(billing.b._Stop):
                billing._page(gate, path)

    def test_aeza_mandate_requires_active_matching_method_and_owner(self):
        config = dict(accountId=1, paymentMethodId="PRIVATE", paymentAmount=500, balanceAmountThreshold=50)
        saved = dict(id="PRIVATE", status="active", accountId=1, paymentMethodSlug="bank:sbp",
                     details={"displayName": "SECRET"})
        docs = {aeza._ROUTES["session_check"]: dict(id=1, balance=1, currency="RUB", status="active"),
                "/api/v2/billing/payment-methods": {"items": [{"slug": "bank:sbp"}, {"group": "card"}]},
                "/api/v2/account/payment-methods": {"items": [saved], "total": 1},
                "/api/v2/billing/recurrent-payments/config": config}
        with patch.object(sessions, "list_status", return_value=[dict(_SESSION, provider="aeza")]), \
                patch.object(aeza, "_read", return_value=b"FAKE-KEY"), \
                patch.object(aeza, "_get", side_effect=lambda path, key: docs[path]), \
                patch.object(aeza, "_post_order") as post:
            call = lambda: billing.status(dict(provider="aeza", account_id="local"))
            self.assertEqual(call(), dict(ok=True, recurring="sbp", amount="500.00", threshold="50.00",
                                          balance="1.00", currency="RUB", offers=["card", "sbp"], sbp="linked"))
            for change in (dict(accountId=2), dict(paymentMethodId="other"), dict(paymentAmount=-1)):
                with patch.dict(config, change):
                    self.assertNotIn("recurring", call())
            with patch.dict(saved, status="deleted"):
                self.assertNotIn("recurring", call())
            docs.pop("/api/v2/billing/recurrent-payments/config")
            self.assertEqual(call()["sbp"], "linked")
            self.assertNotIn("recurring", call())
            post.assert_not_called()
