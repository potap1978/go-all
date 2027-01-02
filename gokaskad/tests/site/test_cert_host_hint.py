"""Offline unit tests for Fix 3: offer switching gw host to domain after site cert issue."""

import io
import json
import unittest
from contextlib import redirect_stdout
from types import SimpleNamespace
from unittest import mock

from kaskad import i18n, state
from kaskad.site import cli as site_cli, ops, panel as site_panel
from tests.site.sitecase import DOMAIN, NODE, SiteCase


class CertHostHintOpsTest(SiteCase):
    def setUp(self):
        super().setUp()
        self.certbot_present()
        ops.set_domain(self.w.runner, DOMAIN)
        st = state.load()
        st["engine"] = "nft"
        st["gateway"]["enabled"] = True
        st["gateway"]["host"] = NODE
        state.save(st)

    def test_issue_returns_hint_without_changing_gw_host(self):
        res = ops.issue(self.w.runner)
        self.assertTrue(res["ok"])
        self.assertTrue(res["issued"])
        hint = res.get("host_switch_hint")
        self.assertIsInstance(hint, dict)
        self.assertEqual(hint["current_host"], NODE)
        self.assertEqual(hint["domain"], DOMAIN)
        self.assertEqual(hint["command"], "kaskadctl gw host %s" % DOMAIN)
        self.assertIn(DOMAIN, hint["text"])
        self.assertIn(NODE, hint["text"])
        self.assertIn("kaskadctl gw host %s" % DOMAIN, hint["text"])
        # Never silently rewrites gw host (protects existing non-TLS keys until confirmed).
        self.assertEqual(state.load()["gateway"]["host"], NODE)

    def test_kept_cert_also_returns_hint(self):
        first = ops.issue(self.w.runner)
        self.assertTrue(first["issued"])
        second = ops.issue(self.w.runner)
        self.assertTrue(second["kept"])
        self.assertEqual(second["host_switch_hint"]["command"], "kaskadctl gw host %s" % DOMAIN)
        self.assertEqual(state.load()["gateway"]["host"], NODE)

    def test_no_hint_when_gateway_disabled(self):
        st = state.load()
        st["gateway"]["enabled"] = False
        state.save(st)
        res = ops.issue(self.w.runner)
        self.assertNotIn("host_switch_hint", res)

    def test_no_hint_for_staging_cert(self):
        self.certbot.pem = "staging"
        res = ops.issue(self.w.runner, staging=True)
        self.assertTrue(res["cert"]["staging"])
        self.assertNotIn("host_switch_hint", res)

    def test_no_hint_when_gw_host_is_already_domain_or_ipv6_or_hostname(self):
        for val in (DOMAIN, "other.example.org", "2001:db8::10"):
            with self.subTest(host=val):
                st = state.load()
                st["gateway"]["host"] = val
                state.save(st)
                self.assertIsNone(ops._host_switch_hint(st, DOMAIN, staging=False))

    def test_cli_cmd_issue_prints_hint_and_json_includes_it(self):
        hint = {
            "current_host": NODE,
            "domain": DOMAIN,
            "command": "kaskadctl gw host %s" % DOMAIN,
            "text": i18n.tr("site.ops.switch_host_hint", host=NODE, domain=DOMAIN,
                            cmd="kaskadctl gw host %s" % DOMAIN),
        }
        fake_res = {
            "ok": True, "issued": True, "kept": False,
            "cert": {"kind": "letsencrypt", "staging": False, "not_after": "2026-12-30T00:00:00Z",
                     "days_left": 83, "issuer": "R11"},
            "warnings": [], "warning_codes": [], "consumers": [],
            "text": "ok", "host_switch_hint": hint,
        }
        with mock.patch.object(ops, "issue", return_value=fake_res):
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = site_cli.cmd_issue(SimpleNamespace(staging=False, json=False))
            self.assertEqual(rc, 0)
            self.assertIn(hint["text"], buf.getvalue())

            buf_j = io.StringIO()
            with redirect_stdout(buf_j):
                rc_j = site_cli.cmd_issue(SimpleNamespace(staging=False, json=True))
            self.assertEqual(rc_j, 0)
            doc = json.loads(buf_j.getvalue())
            self.assertEqual(doc["host_switch_hint"], hint)

    def test_panel_post_cert_returns_hint(self):
        req = SimpleNamespace(json=lambda: {"staging": False})
        with mock.patch.object(site_panel, "_runner", return_value=self.w.runner), \
             mock.patch.object(site_panel.snapshot, "bump"):
            resp = site_panel.post_cert(req)
        self.assertEqual(resp.status, 200)
        body = json.loads(resp.body.decode("utf-8"))
        self.assertEqual(body["host_switch_hint"]["command"], "kaskadctl gw host %s" % DOMAIN)


if __name__ == "__main__":
    unittest.main()
