"""Admin-only estimate route using synthetic provider responses and a temporary provider DB."""
import json
import os
import tempfile
import unittest
from unittest import mock

from kaskad.exit_providers import aeza, browser, control, sessions
from kaskad.panel import api, routes
from tests.test_partner_aeza import _Reply
from tests.test_partner_adapters_aeza import _ACCOUNT, _CATALOG, _IP_PRICE, _PRICE, _SERVICE

_PATH = "/api/gw/exit-providers/estimate"
_CHOICES = dict(account_id="default", action="order", step="choices")
_ORDER = dict(_CHOICES, step="preview", id=42, count=2)
_SWAP = dict(_ORDER, action="change_ip", id=72, count=1)


class EstimatePanelTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.start(mock.patch.dict(os.environ, KASKAD_ROOT=tmp.name))
        self.read = self.start(mock.patch.object(aeza, "_read", return_value=b"TEST-ONLY"))
        self.connect = self.start(mock.patch.object(browser, "_connect"))
        self.conn = self.connect.return_value

    def start(self, patch):
        self.addCleanup(patch.stop)
        return patch.start()

    def post(self, data):
        req = routes.Request("POST", _PATH, body=json.dumps(data).encode())
        response = api.gw_provider_estimate(req)
        self.assertEqual(response.status, 200)
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        self.assertNotIn(b"PRIVATE", response.body)
        self.assertNotIn(b"TEST-ONLY", response.body)
        return json.loads(response.body)

    def test_only_admin_post_with_csrf(self):
        route, _ = routes.find("POST", _PATH)
        self.assertIs(route.handler, api.gw_provider_estimate)
        self.assertEqual(route.auth, "admin")
        self.assertTrue(route.csrf)
        for method in ("GET", "HEAD", "DELETE", "PUT", "PATCH"):
            self.assertEqual(routes.find(method, _PATH)[0], "method")

    def test_decision_accepts_only_reference_and_explicit_decision(self):
        path = "/api/gw/exit-providers/decision"
        route, _ = routes.find("POST", path)
        self.assertEqual(route.auth, "admin")
        self.assertTrue(route.csrf)
        choice = {"job_id": "f" * 16, "approve": True, "approval_id": "b" * 64}

        def send(data):
            request = routes.Request("POST", path, body=json.dumps(data).encode())
            return json.loads(route.handler(request).body)

        with mock.patch.object(control, "decide", return_value={"ok": True}) as decide:
            for key in ("account_id", "price", "currency", "actor", "target", "count", "action", "binding"):
                self.assertEqual(send(dict(choice, **{key: "other"})), {"ok": False, "code": "invalid"})
            self.assertFalse(send({"approve": True})["ok"])
            self.assertFalse(send({"job_id": choice["job_id"]})["ok"])
            self.assertFalse(send({"job_id": choice["job_id"], "approve": True})["ok"])
            for value in (None, [], 1, "", "a" * 63, "z" * 64, "b" * 65):
                self.assertFalse(send(dict(choice, approval_id=value))["ok"])
            self.assertFalse(send(dict(choice, approve=False))["ok"])
            decide.assert_not_called()
            self.assertTrue(send(choice)["ok"])
            decide.assert_called_with(choice["job_id"], True, approval_id=choice["approval_id"])
            self.assertTrue(send({"job_id": choice["job_id"], "approve": False})["ok"])
            decide.assert_called_with(choice["job_id"], False)

    def test_extra_or_missing_fields_do_not_reach_key_store(self):
        for body in (_CHOICES, _ORDER, _SWAP):
            for key in body:
                self.assertEqual(self.post({k: v for k, v in body.items() if k != key}),
                                 {"ok": False, "code": "invalid"})
            for key in ("provider", "price", "currency", "term", "term_count", "binding", "url", "key",
                        "product_id", "service_id", "approve", "execute", "job_id"):
                self.assertEqual(self.post(dict(body, **{key: "PRIVATE"})), {"ok": False, "code": "invalid"})
        for key in ("count", "id"):
            self.assertEqual(self.post(dict(_CHOICES, **{key: 1})), {"ok": False, "code": "invalid"})
        self.read.assert_not_called()
        self.connect.assert_not_called()

    def test_estimate_respects_term_and_provider_capacity(self):
        with mock.patch("kaskad.exit_providers.aeza_adapter.preview", return_value={"ok": True}) as preview:
            self.assertTrue(self.post(dict(_ORDER, count=15, term="year"))["ok"])
            preview.assert_called_once_with("default", "order", count=15, product_id=42, term="year")
            self.assertFalse(self.post(dict(_SWAP, term="month"))["ok"])
            self.assertFalse(self.post(dict(_ORDER, term="invalid"))["ok"])
            self.assertEqual(preview.call_count, 1)

    def test_invalid_types_and_profiles_blocked_before_transport(self):
        for key, values in (
                ("id", [None, False, True, 0, -1, 10**15, "42", 42.0, {}, []]),
                ("count", [None, False, True, 0, -1, 2**53, "2", 2.0, {}, []]),
                ("step", ["execute", "choices", "", False, 7, {}, []]),
                ("action", ["delete", "balance", "register", None, False, {}, []]),
                ("account_id", [None, False, "../default", "", "A", "review_guest", "a" * 41, {}, []])):
            for value in values:
                with self.subTest(key=key, value=value):
                    self.assertEqual(self.post(dict(_ORDER, **{key: value})), {"ok": False, "code": "invalid"})
        self.assertEqual(self.post(dict(_SWAP, count=2)), {"ok": False, "code": "invalid"})
        self.read.assert_not_called()
        self.connect.assert_not_called()

    def test_disabled_and_missing_profiles(self):
        with control._db() as db:
            sessions._schema(db)
            sessions._discover(db, [("aeza", "default")], 0)
        self.assertTrue(sessions.set_enabled("aeza", "default", False)["ok"])
        for body in (_CHOICES, _ORDER, _SWAP):
            self.assertEqual(self.post(body), {"ok": False, "code": "disabled"})
        self.read.assert_not_called()
        self.read.side_effect = aeza._Stop("login_required")
        self.assertEqual(self.post(dict(_CHOICES, account_id="other")), {"ok": False, "code": "login_required"})
        self.connect.assert_not_called()

    def test_order_and_ipv4_through_actual_adapter_no_jobs_or_writes(self):
        self.conn.getresponse.side_effect = [
            _Reply(body) for body in (_ACCOUNT, _CATALOG, _ACCOUNT, _CATALOG, dict(_PRICE, totalPrice=.015),
                                      _ACCOUNT, dict(items=[_SERVICE], total=1), _ACCOUNT, _SERVICE, _IP_PRICE)]
        self.assertEqual(self.post(_CHOICES), dict(ok=True, code="ok", truncated=False,
                                                   items=[dict(id=42, name="Paris-1")]))
        self.assertEqual(self.post(_ORDER), dict(ok=True, code="estimate", action="order", count=2,
                                                term="month", term_count=1, unit_price="0.015",
                                                price="0.03", currency="EUR"))
        self.assertEqual(self.post(dict(_CHOICES, action="change_ip")), dict(
            ok=True, code="ok", truncated=False, items=[dict(id=72, name="Paris-1")]))
        self.assertEqual(self.post(_SWAP), dict(ok=True, code="estimate", action="change_ip", count=1,
                                               term="once", term_count=1, unit_price="4.25",
                                               price="4.25", currency="EUR"))
        self.assertEqual(self.conn.request.call_count, 10)
        self.assertTrue(all(c.args[0] == "GET" for c in self.conn.request.call_args_list))
        self.assertFalse(os.path.exists(control._path()))

    def test_provider_error_is_not_a_price_or_a_job(self):
        self.conn.getresponse.side_effect = [_Reply(_ACCOUNT), _Reply(_CATALOG), _Reply({"message": "PRIVATE"}, 403)]
        self.assertEqual(self.post(_ORDER), {"ok": False, "code": "login_required"})
        self.assertEqual(self.conn.request.call_count, 3)
        self.assertFalse(os.path.exists(control._path()))
