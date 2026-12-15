"""The partner panel cannot submit an operation through a read-only endpoint."""
import json
import os
import tempfile
import unittest
from unittest.mock import patch

from kaskad.exit_providers import control, operations, tickets
from kaskad.panel import api, routes
from kaskad.site import dns

BASE = {"provider": "aeza", "account_id": "default"}


class HostingOperationsTest(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        env = patch.dict(os.environ, KASKAD_ROOT=root.name)
        env.start()
        self.addCleanup(env.stop)

    def post(self, endpoint, payload, token="session-a"):
        path = "/api/gw/exit-providers/" + endpoint
        route = routes.find("POST", path)[0]
        self.assertEqual(route.auth, "admin")
        self.assertTrue(route.csrf)
        self.assertEqual(routes.find("GET", path)[0], "method")
        req = routes.Request("POST", path, body=json.dumps(payload).encode(), session={"token": token})
        res = route.handler(req)
        self.assertEqual(res.headers["Cache-Control"], "no-store")
        return json.loads(res.body)

    def test_guides_do_not_queue_jobs(self):
        with patch.object(control, "_db", side_effect=AssertionError):
            for provider in control.PROVIDERS:
                for task in ("change_ip", "add_ipv4", "buy_domain", "dns_a", "tickets", "cabinet"):
                    data = dict(BASE, provider=provider, action="guide", task=task)
                    en = self.post("options", dict(data, lang="en"))
                    ru = self.post("options", dict(data, lang="ru"))
                    self.assertNotEqual(ru["steps"], en["steps"])
                    self.assertTrue(en["manual"])
                    self.assertTrue(en["url"].startswith("https://"))
            self.assertFalse(self.post("options", dict(data, url="https://invalid.example"))["ok"])
            self.assertFalse(operations.guide("other", "tickets")["ok"])
            self.assertFalse(operations.guide("aeza", "dns_a", "example.org", "veryexample.org")["ok"])

    def test_dns_query_and_validation(self):
        with patch.object(dns, "query", return_value=("ok", ["1.1.1.1"])) as resolve:
            d = dict(BASE, action="resolve")
            for host in ("127.0.0.1", "a.org/path", "*.example.org", "K.example.org", "", None):
                self.assertFalse(self.post("options", dict(d, domain=host))["ok"])
            resolve.assert_not_called()
            self.assertEqual(self.post("options", dict(d, domain="VPN.EXAMPLE.ORG"))["addresses"], ["1.1.1.1"])
            resolve.assert_called_once_with("vpn.example.org", dns.A)

    def test_options_create_only_drafts(self):
        op = dict(BASE, action="dns_a", domain="vpn.example.org", target="example.org", ipv4="1.1.1.1")
        for extra in ({"domain": "K.example.org"}, {"target": "example.com"}, {"count": 5}, {"approve": True},
                      {"provider": "adminvps"}, {"term": "hour"}, {"domain": []}, {"ipv4": "127.0.0.1"}):
            self.assertFalse(self.post("request", dict(op, **extra))["ok"])
        for item in (op, dict(BASE, action="add_ipv4", target="42", domain="vpn.example.org")):
            self.assertFalse(self.post("options", item)["ok"])
            created = self.post("request", item)
            self.assertEqual(created["job"]["state"], "queued")
            self.assertNotIn("approval_id", created["job"])

    def test_ticket_reply_bound_to_panel_session(self):
        body = dict(BASE, ticket_id="1", text="Reply to ticket", revision="a"*64, step="prepare")
        with patch.object(tickets, "prepare_reply", return_value={"ok": True}) as prepare:
            for field in ("actor", "principal", "approval_id", "url"):
                self.assertFalse(self.post("tickets", dict(body, **{field: "unsafe"}))["ok"])
            prepare.assert_not_called()
            for token in ("a", "b"):
                self.assertTrue(self.post("tickets", body, token)["ok"])
            first, second = [c.kwargs for c in prepare.call_args_list]
            self.assertEqual(first["actor"], "panel")
            self.assertNotEqual(first["principal"], second["principal"])
            self.assertEqual(len(first["principal"]), 64)
        with patch.object(tickets, "confirm_reply", return_value={"ok": True}) as confirm:
            approved = dict(body, step="confirm", approval_id="c"*64)
            self.assertFalse(self.post("tickets", approved)["ok"])
            self.assertTrue(self.post("tickets", dict(approved, draft_id="1"*16), "a")["ok"])
            self.assertEqual(confirm.call_count, 1)
            self.assertEqual(confirm.call_args.kwargs["principal"], first["principal"])

    def test_browser_and_api_do_not_substitute_for_each_other(self):
        with patch("kaskad.exit_providers.aeza_web.check", return_value={"ok": True}) as check:
            for p in ("cloudvps", "adminvps", "other"):
                self.assertFalse(self.post("options", dict(BASE, provider=p, action="browser"))["ok"])
            self.assertTrue(self.post("options", dict(BASE, action="browser"))["ok"])
            check.assert_called_once_with()
