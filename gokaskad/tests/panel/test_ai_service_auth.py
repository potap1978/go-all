"""Provider credentials and the administrator's panel session are independent."""

import os
from pathlib import Path
import shutil
import subprocess
from unittest import mock

from kaskad.i18n import tr
from kaskad.panel import ai_api, auth
from tests.panel.panelcase import PanelCase
from tests.test_333q_layout import chrome_path


class AiServiceAuthTest(PanelCase):
    def setUp(self):
        super().setUp()
        self.gateway()

    def test_background_models_request_does_not_challenge_panel_login(self):
        auth.set_password("test-panel-password", "admin")
        login = self.call("POST", "/api/login", {"login": "admin", "password": "test-panel-password"},
                          tunnel=False)
        session = dict(tunnel=False, cookie=self.cookie_of(login))
        path = "/api/gw/ai/models"
        body = {"provider": "openai"}
        failure = ai_api.providers.ProviderError("private upstream detail", status=401)
        with mock.patch.object(ai_api.providers, "list_models", side_effect=failure) as models:
            for lang in ("ru", "en"):
                reply = self.err(502, "POST", path, body, headers={"X-Kaskad-Lang": lang}, **session)
                self.assertEqual(reply["code"], "ai_auth_required")
                self.assertEqual(reply["error"], tr("ai.err.provider_auth", lang))
                self.assertNotIn("private upstream detail", str(reply))
            self.assertTrue(self.ok("GET", "/api/session", **session)["auth"])
            self.ok("GET", "/api/overview", **session)
            self.ok("POST", "/api/logout", **session)
            self.assertEqual(self.err(401, "POST", path, body, **session)["data"], {"auth": "required"})
            self.assertEqual(models.call_count, 2)

    def test_unauthorized_upstream_across_ai_settings(self):
        for endpoint, service, method, error in (
            ("test", ai_api.providers, "test_connection", ai_api.providers.ProviderError),
            ("transcribe", ai_api.voice, "transcribe_audio", ai_api.voice.VoiceError),
            ("oauth/start", ai_api.oauth, "start_oauth", ai_api.oauth.OAuthError),
            ("oauth/complete", ai_api.oauth, "complete_oauth", ai_api.oauth.OAuthError),
            ("oauth/disconnect", ai_api.oauth, "disconnect_oauth", ai_api.oauth.OAuthError),
        ):
            with self.subTest(endpoint=endpoint), mock.patch.object(service, method, side_effect=error("denied", status=401)):
                body = {"audio_b64": "YWJj"} if endpoint == "transcribe" else {"provider": "openai"}
                reply = self.err(502, "POST", "/api/gw/ai/" + endpoint, body)
                self.assertEqual(reply["code"], "ai_auth_required")

    def test_rate_limit_and_pending_oauth_keep_their_status(self):
        limited = ai_api.providers.ProviderError("limit", status=429)
        with mock.patch.object(ai_api.providers, "list_models", side_effect=limited):
            self.assertEqual(self.err(429, "POST", "/api/gw/ai/models", {})["error"], "limit")
        pending = ai_api.oauth.OAuthError("pending", status=401, pending=True)
        with mock.patch.object(ai_api.oauth, "complete_oauth", side_effect=pending):
            reply = self.call("POST", "/api/gw/ai/oauth/complete", {"provider": "openai"})
            self.assertEqual(reply.status, 202)
            self.assertTrue(reply.json()["pending"])

    def test_browser_keeps_bot_and_addresses_open_when_models_fail(self):
        script = Path(__file__).with_name("ai_service_auth.cjs")
        if not chrome_path() or not shutil.which("node") or subprocess.run(
                ["node", "-e", "require.resolve('playwright')"], cwd=script.parent, stderr=subprocess.DEVNULL).returncode:
            self.skipTest("Chrome and Playwright for Node required")
        auth.set_password("test-panel-password", "admin")
        ai_api.store.save_config({"provider": "openai", "cloud_use_proxy": False})
        ai_api.store.set_oauth_bundle("openai", {"access_token": "synthetic"}, activate_provider=True)
        denied = mock.Mock(status=401)
        success = mock.Mock(status=200, body=b'{"models":[{"slug":"gpt-5"}]}')
        with mock.patch.dict(os.environ, {"KASKAD_LANG": "ru"}), mock.patch.object(
                ai_api.providers, "_http_call", side_effect=[denied, denied, success]) as upstream:
            proc = subprocess.run(["node", str(script), str(self.port), chrome_path()],
                                  capture_output=True, text=True, timeout=60)
            self.assertEqual(proc.returncode, 0, proc.stderr[-1600:])
            self.assertEqual(upstream.call_count, 3)
