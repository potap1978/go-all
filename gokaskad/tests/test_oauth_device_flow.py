"""Owner 11.12: OpenAI sign-in in the K-3 panel completes by itself — the Codex device-code flow
(openai/codex codex-rs/login/src/device_code_auth.rs): usercode -> user enters it at auth.openai.com/codex/device ->
the panel polls deviceauth/token (403/404 = pending) -> {authorization_code, code_verifier} -> oauth/token.
Tokens land in the same secrets.json (0600) as the PKCE paste path. The PKCE paste stays as the fallback."""
import json
import os
import stat
import subprocess
import time
import unittest

from kaskad import paths
from kaskad.ai import oauth, providers, store
from tests.mcp.test_w2_2e_ai_mcp import _json_resp, _SandboxTestCase
from tests.test_oauth_paste_flow import STATIC, WizardPasteStepUiTest, _complete, _jwt


class _Fake(object):
    """Scripted OpenAI auth server: records every call, answers from ``script[url]`` (a list consumed in order)."""

    def __init__(self, script):
        self.script = {k: list(v) for k, v in script.items()}
        self.calls = []

    def __call__(self, url, method="GET", body=None, headers=None, proxy=None, timeout=45.0):
        raw = body.decode("utf-8") if isinstance(body, (bytes, bytearray)) else str(body or "")
        self.calls.append((url, raw))
        status, obj = self.script[url].pop(0)
        return _json_resp(obj, status=status)


class OpenAiDeviceFlowTest(_SandboxTestCase):

    def _run(self, script, fn):
        fake = _Fake(script)
        providers.set_http_requester(fake)
        try:
            return fake, fn()
        finally:
            providers.set_http_requester(None)

    def _start(self, uc_answer=(200, {"device_auth_id": "deviceauth_abc123", "user_code": "ABCD-12345", "interval": "5"})):
        return self._run({oauth.OPENAI_DEVICE_USERCODE_URL: [uc_answer]},
                         lambda: oauth.start_oauth("openai", flow="device"))

    def test_start_returns_code_and_verification_page(self):
        fake, st = self._start()
        self.assertEqual(st["flow"], "device")
        self.assertEqual(st["user_code"], "ABCD-12345")
        self.assertEqual(st["verification_url"], "https://auth.openai.com/codex/device")
        self.assertEqual(st["interval"], 5)
        self.assertFalse(st["manual_paste"])
        self.assertEqual(json.loads(fake.calls[0][1]), {"client_id": oauth.OPENAI_DEFAULT_CLIENT_ID})
        self.assertNotIn("device_auth_id", json.dumps(st))          # the poll handle stays on the server

    def test_default_flow_is_still_pkce_for_api_callers(self):
        st = oauth.start_oauth("openai")
        self.assertEqual(st["flow"], "pkce")

    def test_pending_then_success_saves_bundle_0600(self):
        _f, st = self._start()
        acc = _jwt({"sub": "u", "email": "me@example.org", "exp": int(time.time()) + 3600})
        pending = {oauth.OPENAI_DEVICE_TOKEN_URL: [(403, {"error": "authorization_pending"})]}
        _f1, r1 = self._run(pending, lambda: _complete({"provider": "openai", "state": st["state"]}))
        self.assertEqual(r1.status, 202)
        self.assertTrue(json.loads(r1.body)["pending"])
        self.assertIsNone(store.get_oauth_bundle("openai"))
        ok = {
            oauth.OPENAI_DEVICE_TOKEN_URL: [(200, {"authorization_code": "ac_dev_123", "code_challenge": "ch", "code_verifier": "ver_dev_456"})],
            oauth.OPENAI_TOKEN_URL: [(200, {"access_token": acc, "refresh_token": "rt_dev_1234567890", "expires_in": 3600})],
        }
        fake, r2 = self._run(ok, lambda: _complete({"provider": "openai", "state": st["state"]}))
        self.assertEqual(r2.status, 200)
        self.assertEqual(json.loads(fake.calls[0][1]), {"device_auth_id": "deviceauth_abc123", "user_code": "ABCD-12345"})
        form = fake.calls[1][1]
        self.assertIn("code=ac_dev_123", form)
        self.assertIn("code_verifier=ver_dev_456", form)
        self.assertIn("redirect_uri=https%3A%2F%2Fauth.openai.com%2Fdeviceauth%2Fcallback", form)
        self.assertEqual(store.get_oauth_bundle("openai")["refresh_token"], "rt_dev_1234567890")
        self.assertEqual(stat.S_IMODE(os.stat(paths.secrets_file()).st_mode), 0o600)
        r3 = _complete({"provider": "openai", "state": st["state"]})   # the session is consumed
        self.assertEqual(r3.status, 400)

    def test_expired_is_clear_error(self):
        _f, st = self._start()
        exp = {oauth.OPENAI_DEVICE_TOKEN_URL: [(410, {"error": "expired_token", "error_description": "Device code expired"})]}
        _f2, r = self._run(exp, lambda: _complete({"provider": "openai", "state": st["state"]}))
        self.assertEqual(r.status, 400)
        with self.assertRaises(oauth.OAuthError) as cm:          # session dropped -> the stale-session message
            oauth.complete_oauth("openai", state=st["state"])
        self.assertEqual(cm.exception.status, 400)
        # message text of the expiry itself
        _f3, st2 = self._start()
        try:
            providers.set_http_requester(_Fake(exp))
            oauth.complete_oauth("openai", state=st2["state"])
            self.fail("expired must raise")
        except oauth.OAuthError as e:
            self.assertEqual(e.message, oauth.tr("ai.oauth.openai_device_expired"))
        finally:
            providers.set_http_requester(None)

    def test_session_past_ttl_is_refused(self):
        _f, st = self._start()
        real = time.time
        try:
            time.time = lambda: real() + oauth.OPENAI_DEVICE_TTL_SEC + 5
            r = _complete({"provider": "openai", "state": st["state"]})
        finally:
            time.time = real
        self.assertEqual(r.status, 400)

    def test_not_enabled_is_mapped_to_hint(self):
        for answer in [(404, {}), (400, {"error": {"message": "x"}, "error_description": "Device code login is not enabled"})]:
            try:
                self._start(answer)
                self.fail("must raise")
            except oauth.OAuthError as e:
                self.assertEqual(e.message, oauth.tr("ai.oauth.openai_device_off"))
                self.assertIn("Codex", e.message)

    def test_bad_usercode_answer_is_refused(self):
        with self.assertRaises(oauth.OAuthError) as cm:
            self._start((200, {"device_auth_id": "dauth_SECRET_999", "user_code": "<script>"}))
        self.assertNotIn("dauth_SECRET_999", cm.exception.message)
        self.assertNotIn("<script>", cm.exception.message)

    def test_malformed_200_poll_does_not_leak_secrets_and_checks_verifier(self):
        _f, st = self._start()
        self.assertEqual(stat.S_IMODE(os.stat(oauth.pending_sessions_path()).st_mode), 0o600)
        bad_poll = {oauth.OPENAI_DEVICE_TOKEN_URL: [(200, {"authorization_code": "bad+", "code_verifier": "VER_SEC_1234567890abcdef"})]}
        with self.assertRaises(oauth.OAuthError) as cm:
            self._run(bad_poll, lambda: oauth.complete_oauth("openai", state=st["state"]))
        self.assertNotIn("VER_SEC_1234567890abcdef", cm.exception.message)
        self.assertNotIn("bad+", cm.exception.message)
        bad_ver = {oauth.OPENAI_DEVICE_TOKEN_URL: [(200, {"authorization_code": "ac_ok_1234", "code_verifier": "short"})]}
        with self.assertRaises(oauth.OAuthError) as cm2:
            self._run(bad_ver, lambda: oauth.complete_oauth("openai", state=st["state"]))
        self.assertNotIn("ac_ok_1234", cm2.exception.message)

    def test_device_poll_429_is_pending_and_503_preserves_5xx(self):
        _f, st = self._start()
        _f1, r429 = self._run(
            {oauth.OPENAI_DEVICE_TOKEN_URL: [(429, {"error": "slow_down"})]},
            lambda: _complete({"provider": "openai", "state": st["state"]}),
        )
        self.assertEqual(r429.status, 202)
        self.assertTrue(json.loads(r429.body)["pending"])
        _f2, r503 = self._run(
            {oauth.OPENAI_DEVICE_TOKEN_URL: [(503, {"error": {"message": "upstream busy"}})]},
            lambda: _complete({"provider": "openai", "state": st["state"]}),
        )
        self.assertEqual(r503.status, 503)


class WizardDeviceUiTest(unittest.TestCase):
    """Wizard: «Войти через ChatGPT» shows the code + «Открыть страницу OpenAI» and polls /oauth/complete by itself."""

    SCRIPT = (WizardPasteStepUiTest.SCRIPT
              .replace('const START = { ok: true, provider: "openai", flow: "pkce"',
                       'const START = { ok: true, provider: "openai", flow: "device", user_code: "ABCD-12345", interval: 2,'
                       ' expires_in: 900, verification_url: "https://auth.openai.com/codex/device", _x: 0')
              .replace('fetch: async (url) => ({ ok: true, status: 200, json: async () => (String(url).indexOf("/oauth/start") >= 0 ? START : STATUS) }),',
                       'fetch: async (url, o) => { const u = String(url); if (u.indexOf("/oauth/complete") >= 0) {'
                       ' globalThis.__polls = (globalThis.__polls || []).concat([o.body]);'
                       ' return { ok: true, status: 200, json: async () => ({ ok: true, oauth: { account_hint: "me@x" } }) }; }'
                       ' if (u.indexOf("/oauth/start") >= 0) globalThis.__startBody = o.body;'
                       ' return { ok: true, status: 200, json: async () => (u.indexOf("/oauth/start") >= 0 ? START : STATUS) }; },')
              .replace("  process.stdout.write(texts(host));",
                       "  const before = texts(host);\n"
                       "  await new Promise((r) => setTimeout(r, 2300));\n"
                       "  process.stdout.write(JSON.stringify({ before, start: globalThis.__startBody || '',"
                       " polls: globalThis.__polls || [], after: texts(host) }));")
              .replace("  let pill = null;",
                       "  let ow = null; walk(host, (n) => { if (n.textContent === BIND && n.listeners.click) ow = n; });\n"
                       "  if (!ow) throw new Error(\"no wizard button\"); ow.listeners.click();\n  let pill = null;")
              .replace("(async () => {", "const BIND = lang === \"ru\" ? \"Привязать ИИ\" : \"Connect AI\";\n(async () => {"))

    def test_ru_device_autopoll(self):
        p = subprocess.run(["node", "-e", self.SCRIPT, STATIC, "ru"], capture_output=True, text=True)
        self.assertEqual(p.returncode, 0, p.stderr or p.stdout)
        out = json.loads(p.stdout)
        self.assertIn('"flow":"device"', out["start"])
        self.assertIn("ABCD-12345", out["before"])
        self.assertIn("Открыть страницу OpenAI", out["before"])
        self.assertIn("Другой способ (вставить адрес)", out["before"])
        self.assertIn("Вход по коду устройства для Codex", out["before"])
        self.assertNotIn("Завершить вход", out["before"])
        self.assertEqual(len(out["polls"]), 1)                     # polled once by itself, no click
        self.assertIn('"state":"' + "s" * 24 + '"', out["polls"][0])


class WizardPasteAutoSubmitUiTest(unittest.TestCase):
    """PKCE fallback: a valid callback URL of THIS sign-in (same state) completes sign-in on paste / from the clipboard."""

    GOOD = "http://localhost:1455/auth/callback?code=ac_1&scope=openid&state=" + "s" * 24
    BAD = "http://localhost:1455/auth/callback?code=ac_1&state=" + "x" * 24

    def run_mode(self, mode):
        script = (WizardPasteStepUiTest.SCRIPT
                  .replace("navigator: {},", "navigator: { clipboard: { readText: async () => globalThis.__clip } },")
                  .replace('fetch: async (url) => ({ ok: true, status: 200, json: async () => (String(url).indexOf("/oauth/start") >= 0 ? START : STATUS) }),',
                           'fetch: async (url, o) => { const u = String(url); if (u.indexOf("/oauth/complete") >= 0) {'
                           ' globalThis.__polls = (globalThis.__polls || []).concat([o.body]);'
                           ' return { ok: true, status: 200, json: async () => ({ ok: true, oauth: { account_hint: "me@x" } }) }; }'
                           ' return { ok: true, status: 200, json: async () => (u.indexOf("/oauth/start") >= 0 ? START : STATUS) }; },')
                  .replace("  process.stdout.write(texts(host));",
                           "  const [mode, good, bad] = process.argv.slice(3);\n"
                           "  let inp = null, clip = null; walk(host, (n) => { if (n.tagName === 'INPUT' && n.listeners.input && String(n.placeholder || n.attrs.placeholder || '').indexOf('localhost') >= 0) inp = n;"
                           " if (n.listeners.click && /буфера|clipboard/.test(n.textContent)) clip = n; });\n"
                           "  if (!inp || !clip) throw new Error('no paste input / clipboard button');\n"
                           "  if (mode === 'input') { inp.listeners.input({ target: { value: bad } }); await new Promise((r) => setTimeout(r, 20));\n"
                           "    inp.listeners.input({ target: { value: good } }); }\n"
                           "  else { globalThis.__clip = bad; await clip.listeners.click(); await new Promise((r) => setTimeout(r, 20));\n"
                           "    globalThis.__clip = good; await clip.listeners.click(); }\n"
                           "  await new Promise((r) => setTimeout(r, 30));\n"
                           "  process.stdout.write(JSON.stringify(globalThis.__polls || []));"))
        p = subprocess.run(["node", "-e", script, STATIC, "ru", mode, self.GOOD, self.BAD], capture_output=True, text=True)
        self.assertEqual(p.returncode, 0, p.stderr or p.stdout)
        return json.loads(p.stdout)

    def test_paste_into_field_autosubmits_only_matching_state(self):
        polls = self.run_mode("input")
        self.assertEqual(len(polls), 1)
        self.assertIn("ac_1", polls[0])

    def test_clipboard_button_submits_only_matching_state(self):
        polls = self.run_mode("clip")
        self.assertEqual(len(polls), 1)
        self.assertIn("state=" + "s" * 24, json.loads(polls[0])["code_or_url"])


class WizardDeviceSafetyUiTest(unittest.TestCase):
    """Verify reviewer #5/#6: timer cleanup on closeWizard/leave/HTTP 400, and clearing keyDraft after OAuth."""

    RUNNER = r"""
const fs = require("fs"), path = require("path"), vm = require("vm");
const [staticDir, scenario] = process.argv.slice(1);
function mkNode(tag) {
  return {
    tagName: String(tag || "DIV").toUpperCase(), attrs: {}, listeners: {}, children: [],
    style: {}, className: "", textContent: "", value: "", hidden: false, isConnected: true,
    classList: { contains: () => false },
    setAttribute(k, v) { this.attrs[k] = v; },
    addEventListener(k, f) { this.listeners[k] = f; },
    appendChild(c) { this.children.push(c); return c; },
    replaceChildren(...a) { this.children = a; },
  };
}
function walk(n, fn) { if (!n || typeof n !== "object") return; fn(n); (n.children || []).forEach((c) => walk(c, fn)); }
const timers = new Map(); let tidSeq = 1;
const STATUS = {
  ok: true, configured: false,
  config: { provider: "gemini", model: "gemini-2.5-flash", mode: "operator", voice_scope: "safe", daily_token_limit: 150000 },
  has_key: {}, masked_keys: {},
  oauth: { openai: { supported: true, connected: false, auth_mode: "none" } },
  oauth_providers: ["openrouter", "openai", "gemini"],
  curated_models: { openai: ["gpt-6.2-sol"], gemini: ["gemini-2.5-flash"] },
  model_meta: {}, default_base_urls: { openai: "https://api.openai.com/v1" },
  route: { via: "direct" }, budget: { used: 0, limit: 150000, percent: 0 },
  memory: {}, voice: {}, mcp: { tokens: [] }, bot: {}, smart_chips: [],
};
const START = {
  ok: true, provider: "openai", flow: "device", user_code: "ABCD-12345", interval: 2,
  expires_in: 900, verification_url: "https://auth.openai.com/codex/device",
  auth_url: "https://auth.openai.com/codex/device", state: "s".repeat(24),
};
let resolveStart = null;
const modelsPayloads = [];
let oauthConnected = false;
const ctx = {
  console, URL, CustomEvent: function(n) { this.type = n; },
  Date, Math, JSON, Object, Array, String, Number, Boolean, RegExp, Promise,
  setTimeout(fn, ms) { const id = tidSeq++; timers.set(id, { fn, ms }); return id; },
  clearTimeout(id) { timers.delete(id); },
  location: { origin: "https://p.test", pathname: "/", href: "https://p.test/" },
  navigator: {},
  document: {
    documentElement: { lang: "ru", getAttribute: () => "ru" }, visibilityState: "visible",
    createElement: (t) => mkNode(t), createElementNS: (_ns, t) => mkNode(t), createTextNode: (t) => ({ textContent: String(t) }),
    addEventListener: () => {},
  },
  fetch: async (url, o) => {
    const u = String(url);
    if (u.indexOf("/oauth/start") >= 0) {
      if (scenario === "close_during_start") {
        await new Promise((r) => { resolveStart = r; });
      }
      return { ok: true, status: 200, json: async () => START };
    }
    if (u.indexOf("/oauth/complete") >= 0) {
      if (scenario === "http400_stop") {
        return { ok: false, status: 400, json: async () => ({ ok: false, error: "expired" }) };
      }
      oauthConnected = true;
      return { ok: true, status: 200, json: async () => ({ ok: true, oauth: { account_hint: "me@x" } }) };
    }
    if (u.indexOf("/ai/models") >= 0) {
      modelsPayloads.push(JSON.parse(o.body || "{}"));
      return { ok: true, status: 200, json: async () => ({ ok: true, models: ["gpt-6.2-sol"] }) };
    }
    const st = JSON.parse(JSON.stringify(STATUS));
    if (oauthConnected) {
      st.configured = true;
      st.config.provider = "openai";
      st.config.model = "gpt-6.2-sol";
      st.oauth.openai = { supported: true, connected: true, auth_mode: "oauth", account_hint: "me@x" };
    }
    return { ok: true, status: 200, json: async () => st };
  },
};
ctx.window = ctx;
ctx.window.addEventListener = () => {};
ctx.window.dispatchEvent = () => {};
vm.createContext(ctx);
for (const f of ["pages/ai-operator-i18n-ru.js", "pages/ai-operator-i18n-en.js", "pages/ai-operator.js"]) {
  vm.runInContext(fs.readFileSync(path.join(staticDir, f), "utf8"), ctx);
}
const flush = () => new Promise((r) => setImmediate(r));
(async () => {
  const host = mkNode("div");
  ctx.window.KaskadAiOperator.build(host);
  await flush(); await flush();
  ctx.window.KaskadAiOperator.openWizard(1);
  let oaPill = null; walk(host, (n) => { if (n.textContent === "OpenAI" && n.listeners.click) oaPill = n; });
  oaPill.listeners.click();
  let nextBtn = null; walk(host, (n) => { if (n.textContent === "Далее" && n.listeners.click) nextBtn = n; });
  await nextBtn.listeners.click();
  if (scenario === "key_draft_cleared") {
    let keyInp = null;
    walk(host, (n) => { if (n.tagName === "INPUT" && n.attrs.type === "password" && n.listeners.input) keyInp = n; });
    if (keyInp) keyInp.listeners.input({ target: { value: "sk-typed-stale-key-123456" } });
  }
  let oaBtn = null; walk(host, (n) => { if (/Войти через ChatGPT/.test(n.textContent) && n.listeners.click) oaBtn = n; });
  const startPromise = oaBtn.listeners.click();
  await flush();
  if (scenario === "close_during_start") {
    ctx.window.KaskadAiOperator.closeWizard();
    resolveStart();
    await startPromise;
    await flush();
    process.stdout.write(JSON.stringify({ timers: timers.size }));
    return;
  }
  await startPromise; await flush();
  if (scenario === "leave_clears") {
    const before = timers.size;
    ctx.window.KaskadAiOperator.leave();
    process.stdout.write(JSON.stringify({ before, timers: timers.size }));
    return;
  }
  // Fire the armed poll timer once
  const firstEntry = Array.from(timers.entries())[0];
  timers.delete(firstEntry[0]);
  await firstEntry[1].fn();
  await flush(); await flush();
  process.stdout.write(JSON.stringify({ timers: timers.size, modelsPayloads }));
})().catch((e) => { console.error(e); process.exit(1); });
"""

    def _run_js(self, scenario):
        p = subprocess.run(["node", "-e", self.RUNNER, STATIC, scenario], capture_output=True, text=True)
        self.assertEqual(p.returncode, 0, p.stderr or p.stdout)
        return json.loads(p.stdout)

    def test_close_wizard_during_pending_start_leaves_zero_timers(self):
        self.assertEqual(self._run_js("close_during_start")["timers"], 0)

    def test_leave_cancels_device_poll_timer(self):
        out = self._run_js("leave_clears")
        self.assertEqual(out["before"], 1)
        self.assertEqual(out["timers"], 0)

    def test_fetch_http_400_stops_poll_loop(self):
        self.assertEqual(self._run_js("http400_stop")["timers"], 0)

    def test_typed_api_key_draft_cleared_after_oauth_done(self):
        out = self._run_js("key_draft_cleared")
        self.assertGreaterEqual(len(out["modelsPayloads"]), 1)
        self.assertFalse(out["modelsPayloads"][-1].get("api_key"))


if __name__ == "__main__":
    unittest.main()
