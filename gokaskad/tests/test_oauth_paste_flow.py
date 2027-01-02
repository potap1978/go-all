"""Owner 11.12: OpenAI OAuth on a remote server — the Codex public client returns only to http://localhost:1455, so the
wizard says the localhost error page is expected and takes its full address (paste flow). The paste is tied to the
pending PKCE session (``state``); a JSON/raw token there is refused (B-REL-1); success saves secrets.json 0600."""
import base64
import json
import os
import stat
import subprocess
import time
import unittest

from kaskad import paths
from kaskad.ai import oauth, providers, store
from kaskad.panel import ai_api
from kaskad.panel.routes import HttpError, Request
from tests.mcp.test_w2_2e_ai_mcp import _json_resp, _SandboxTestCase

STATIC = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "lib", "kaskad", "panel", "static"))


def _jwt(claims):
    enc = lambda o: base64.urlsafe_b64encode(json.dumps(o).encode()).rstrip(b"=").decode()     # noqa: E731
    return "%s.%s.sig" % (enc({"alg": "none"}), enc(claims))


class _Refused(object):
    def __init__(self, status):
        self.status = status


def _complete(body):
    try:
        return ai_api.ai_oauth_complete(Request("POST", "/api/gw/ai/oauth/complete",
                                                body=json.dumps(body).encode("utf-8"), session={"ok": True}))
    except HttpError as e:          # the router turns it into the answer of that status
        return _Refused(e.status)


class OpenAiPasteFlowTest(_SandboxTestCase):

    def test_start_redirects_to_localhost_codex_callback(self):
        st = oauth.start_oauth("openai")
        self.assertEqual(st["redirect_uri"], "http://localhost:1455/auth/callback")
        self.assertTrue(st["manual_paste"])

    def test_valid_pasted_url_saves_bundle_0600(self):
        st = oauth.start_oauth("openai")
        acc = _jwt({"sub": "u", "exp": int(time.time()) + 3600})
        seen = {}

        def fake(url, method="GET", body=None, headers=None, proxy=None, timeout=45.0):
            seen["url"], seen["body"] = url, body
            return _json_resp({"access_token": acc, "refresh_token": "rt_1234567890abcdef", "expires_in": 3600})

        providers.set_http_requester(fake)
        try:
            url = "http://localhost:1455/auth/callback?code=ac_valid_123&scope=openid&state=%s" % st["state"]
            r = _complete({"provider": "openai", "state": st["state"], "code_or_url": url})
        finally:
            providers.set_http_requester(None)
        self.assertEqual(r.status, 200)
        self.assertEqual(seen["url"], oauth.OPENAI_TOKEN_URL)
        self.assertIn(b"ac_valid_123", seen["body"] if isinstance(seen["body"], bytes) else str(seen["body"]).encode())
        self.assertEqual(store.get_oauth_bundle("openai")["refresh_token"], "rt_1234567890abcdef")
        mode = stat.S_IMODE(os.stat(paths.secrets_file()).st_mode)
        self.assertEqual(mode, 0o600)

    def test_wrong_state_is_400(self):
        st = oauth.start_oauth("openai")
        url = "http://localhost:1455/auth/callback?code=ac_valid_123&state=%s" % ("x" * 32)
        r = _complete({"provider": "openai", "state": st["state"], "code_or_url": url})   # URL state != pending
        self.assertEqual(r.status, 400)
        r2 = _complete({"provider": "openai", "state": "y" * 32, "code_or_url": "ac_valid_123"})   # unknown state
        self.assertEqual(r2.status, 400)
        self.assertIsNone(store.get_oauth_bundle("openai"))

    def test_json_token_in_code_with_state_is_400(self):
        st = oauth.start_oauth("openai")
        bundle = json.dumps({"access_token": _jwt({"sub": "evil", "exp": 9999999999}), "refresh_token": "rt_evil_123456"})
        r = _complete({"provider": "openai", "state": st["state"], "code_or_url": bundle})
        self.assertEqual(r.status, 400)
        self.assertIsNone(store.get_oauth_bundle("openai"))


class WizardPasteStepUiTest(unittest.TestCase):
    """The wizard step right after «Войти через ChatGPT»: the localhost-error note, the paste field, «Завершить вход»."""

    SCRIPT = r"""
const fs = require("fs"), path = require("path"), vm = require("vm");
const [staticDir, lang] = process.argv.slice(1);
class Elem {
  constructor(tag) { this.tagName = tag.toUpperCase(); this.children = []; this.attrs = {}; this.listeners = {};
    this.className = ""; this.textContent = ""; this.value = ""; this.hidden = false; }
  setAttribute(k, v) { if (String(k).toLowerCase() === "style") throw new Error("Inline style forbidden"); this.attrs[k] = String(v); }
  getAttribute(k) { return Object.prototype.hasOwnProperty.call(this.attrs, k) ? this.attrs[k] : null; }
  appendChild(c) { if (c) this.children.push(c); return c; }
  replaceChildren(...kids) { this.children = kids.filter(Boolean); }
  addEventListener(ev, fn) { this.listeners[ev] = fn; }
}
const walk = (r, f) => { if (!r) return; f(r); for (const c of (r.children || [])) walk(c, f); };
const texts = (r) => { const o = []; walk(r, (n) => { if (n.textContent) o.push(n.textContent); if (n.placeholder) o.push(n.placeholder);
  if (n.attrs && n.attrs.placeholder) o.push(n.attrs.placeholder); }); return o.join(" | "); };
const STATUS = { ok: true, configured: false,
  config: { provider: "openai", model: "gpt-5", mode: "operator", voice_scope: "safe", daily_token_limit: 150000 },
  oauth: { openai: { supported: true, connected: false, auth_mode: "none" } },
  default_base_urls: {}, budget: { used: 0, limit: 150000, percent: 0 }, memory: { size_bytes: 0 },
  mcp: { tools_count: 1, tokens: [], endpoint_path: "/api/v1/mcp" } };
const START = { ok: true, provider: "openai", flow: "pkce", state: "s".repeat(24), manual_paste: true,
  redirect_uri: "http://localhost:1455/auth/callback",
  auth_url: "https://auth.openai.com/oauth/authorize?client_id=app_EMoamEEZ73f0CkXaXp7hrann&state=" + "s".repeat(24) };
const host = new Elem("div"), html = new Elem("html"); html.setAttribute("lang", lang);
const sb = { console, setTimeout, clearTimeout, URL, encodeURIComponent, location: { pathname: "/", hash: "" }, navigator: {},
  fetch: async (url) => ({ ok: true, status: 200, json: async () => (String(url).indexOf("/oauth/start") >= 0 ? START : STATUS) }),
  document: { readyState: "complete", documentElement: html, styleSheets: [], createElement: (t) => new Elem(t),
    createElementNS: (_n, t) => new Elem(t), createTextNode: (s) => ({ textContent: String(s) }),
    getElementById: () => null, querySelector: () => null, addEventListener: () => {} }, window: null };
sb.window = sb; sb.window.addEventListener = () => {}; sb.window.dispatchEvent = () => {};
for (const rel of ["pages/ai-operator-i18n-ru.js", "pages/ai-operator-i18n-en.js", "pages/ai-operator.js"])
  vm.runInNewContext(fs.readFileSync(path.join(staticDir, rel), "utf8"), sb);
(async () => {
  sb.window.KaskadAiOperator.build(host);
  await new Promise((r) => setTimeout(r, 20));
  let pill = null; walk(host, (n) => { if ((n.className || "").indexOf("w2-prov-pill") >= 0 && n.textContent === "OpenAI") pill = n; });
  if (pill) pill.listeners.click();
  const label = lang === "ru" ? "Войти через ChatGPT" : "Sign in with ChatGPT";
  let btn = null; walk(host, (n) => { if (n.textContent === label && n.listeners.click) btn = n; });
  if (!btn) throw new Error("no sign-in button " + label + " :: " + texts(host).slice(0, 400));
  await btn.listeners.click();
  await new Promise((r) => setTimeout(r, 20));
  process.stdout.write(texts(host));
})().catch((e) => { console.error(e); process.exit(1); });
"""

    def run_ui(self, lang):
        p = subprocess.run(["node", "-e", self.SCRIPT, STATIC, lang], capture_output=True, text=True)
        self.assertEqual(p.returncode, 0, p.stderr or p.stdout)
        return p.stdout

    def test_ru(self):
        out = self.run_ui("ru")
        self.assertIn("браузер откроет страницу localhost с ошибкой — это нормально", out)
        self.assertIn("Скопируйте адрес этой страницы целиком и вставьте сюда", out)
        self.assertIn("Завершить вход", out)
        self.assertIn("http://localhost", out)                    # the paste field says what to paste
        self.assertNotIn("auth.json", out)

    def test_en(self):
        out = self.run_ui("en")
        self.assertIn("opens a localhost page with an error — that is expected", out)
        self.assertIn("Copy the full address of that page and paste it here", out)
        self.assertIn("Complete sign-in", out)
        self.assertNotIn("auth.json", out)


if __name__ == "__main__":
    unittest.main()
