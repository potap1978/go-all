"""[q32] GitHub key candidate sync, bad-fingerprint skipping, and 401/403 fallback across ghkey, awg, nodes/flow, and install.sh."""

import io
import json
import os
import shutil
import stat
import subprocess
import tempfile
import unittest
import urllib.error
from unittest import mock

from kaskad import ghkey, paths
from kaskad.gw.inbounds import awg
from kaskad.gw.nodes import flow, pkg
from kaskad.i18n import use_lang
from kaskad.setup import steps as setup_steps
from tests.helpers import RootCase
from tests.test_i18n_terms_sh import bash4

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
INSTALL_SH = os.path.join(ROOT, "install.sh")
SH_DIR = os.path.join(ROOT, "lib", "kaskad", "i18n", "sh")

KEY_STALE = "ghp_" + "StaleKey01" * 4
KEY_CONFIG = "ghp_" + "ConfKey002" * 4
KEY_ENV = "ghp_" + "EnvKey0003" * 4
KEY_GOINST = "github_pat_" + "11GOINST00" * 6 + "_Ok99"
KEY_BAD2 = "ghp_" + "BadKey0004" * 4


class FakeGithubByToken(object):
    """Dispatches raw.githubusercontent.com responses by Authorization token (and optional branch)."""

    def __init__(self, by_token):
        self.by_token = by_token
        self.seen = []

    def __call__(self, req, timeout=None):
        auth = req.get_header("Authorization") or ""
        tok = auth[6:] if auth.startswith("token ") else auth
        self.seen.append((req.full_url, tok, timeout))
        ans = self.by_token.get(tok, 401)
        if callable(ans):
            ans = ans(req.full_url)
        if ans == "net":
            raise urllib.error.URLError("offline")
        if isinstance(ans, int):
            raise urllib.error.HTTPError(req.full_url, ans, "err", {}, io.BytesIO(b""))
        return io.BytesIO(ans)


class GhkeySyncTest(RootCase):
    def setUp(self):
        super().setUp()
        self._env = {k: os.environ.pop(k, None)
                     for k in ("GH_TOKEN", "GITHUB_TOKEN", "GOINST_TOKEN_FILE", "KASKAD_AWG_ROOTS")}
        self.goinst_file = self.path("/opt/go-installer/token")
        os.environ["GOINST_TOKEN_FILE"] = self.goinst_file
        os.environ["KASKAD_AWG_ROOTS"] = self.path("/srv/no-checkout")
        self.write("/etc/kaskad/config", 'BOT_TOKEN=""\nGITHUB_PAT=""\n')

    def tearDown(self):
        for k, v in self._env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        super().tearDown()

    def write(self, rel, text):
        p = self.path(rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8") as f:
            f.write(text)
        return p

    def read(self, rel):
        p = self.path(rel)
        if not os.path.exists(p):
            return ""
        with open(p, encoding="utf-8") as f:
            return f.read()

    def assertNoTokenLeak(self, *tokens):
        texts = [self.read("/etc/kaskad/panel/github.json"), self.read("/var/log/kaskad.log")]
        st = json.dumps(ghkey.status(), ensure_ascii=False)
        texts.append(st)
        for tok in tokens:
            for t in texts:
                self.assertNotIn(tok, t)

    def test_candidates_unique_in_order(self):
        self.write("/etc/kaskad/bot_state/system", "UPDATE_TOKEN=%s\n" % KEY_STALE)
        self.write("/etc/kaskad/config", 'GITHUB_PAT="%s"\n' % KEY_STALE)
        os.environ["GH_TOKEN"] = KEY_ENV
        os.environ["GITHUB_TOKEN"] = KEY_ENV
        self.write("/opt/go-installer/token", KEY_GOINST + "\nsecond line ignored\n")
        self.assertEqual(ghkey.candidates(), [
            (KEY_STALE, "bot"),
            (KEY_ENV, "env"),
            (KEY_GOINST, "goinstaller"),
        ])

    def test_current_skips_bad_cached_key_when_valid_goinstaller_or_env_exists(self):
        self.write("/etc/kaskad/bot_state/system", "UPDATE_TOKEN=%s\n" % KEY_STALE)
        self.write("/etc/kaskad/config", 'GITHUB_PAT="%s"\n' % KEY_STALE)
        self.write("/opt/go-installer/token", KEY_GOINST + "\n")
        # Before stale key is marked bad: bot keeps priority
        self.assertEqual(ghkey.current(), (KEY_STALE, "bot"))
        # Legacy github.json format (fp + ok=False + reason="bad", no bad_fps list)
        self.write("/etc/kaskad/panel/github.json", json.dumps({
            "schema": 1, "fp": ghkey.fingerprint(KEY_STALE), "ok": False, "reason": "bad",
            "error": "401", "at": "2026-12-01T00:00:00Z",
        }))
        self.assertEqual(ghkey.current(), (KEY_GOINST, "goinstaller"))
        st = ghkey.status()
        self.assertEqual((st["set"], st["source"], st["ours"], st["state"]),
                         (True, "goinstaller", False, "unchecked"))
        # env takes precedence over goinstaller when both exist
        os.environ["GH_TOKEN"] = KEY_ENV
        self.assertEqual(ghkey.current(), (KEY_ENV, "env"))
        self.assertNoTokenLeak(KEY_STALE, KEY_ENV, KEY_GOINST)

    def test_current_ignores_invalid_fallback_and_keeps_explicit_save_priority(self):
        self.write("/etc/kaskad/bot_state/system", "UPDATE_TOKEN=%s\n" % KEY_STALE)
        ghkey.remember(KEY_STALE, {"ok": False, "reason": "bad", "error": "401"})
        # Invalid/corrupt goInstaller file must NOT override cached key
        self.write("/opt/go-installer/token", "not-a-valid-token$(id)\n")
        self.assertEqual(ghkey.current(), (KEY_STALE, "bot"))
        self.assertEqual(ghkey.status()["state"], "bad")
        # Valid goInstaller key takes over
        self.write("/opt/go-installer/token", KEY_GOINST + "\n")
        self.assertEqual(ghkey.current(), (KEY_GOINST, "goinstaller"))
        # Explicit ghkey.save() of a newly saved key restores bot priority even without check
        ghkey.save(KEY_CONFIG)
        self.assertEqual(ghkey.current(), (KEY_CONFIG, "bot"))
        self.assertEqual(ghkey.status()["source"], "bot")
        # Re-saving a previously bad key explicitly (e.g. offline force save) clears its bad mark
        ghkey.save(KEY_STALE, {"ok": False, "reason": "net", "error": "offline"})
        self.assertEqual(ghkey.current(), (KEY_STALE, "bot"))
        self.assertEqual(ghkey.status()["state"], "unchecked")

    def test_check_explicit_key_never_falls_back_while_check_candidates_falls_back(self):
        self.write("/etc/kaskad/bot_state/system", "UPDATE_TOKEN=%s\n" % KEY_STALE)
        self.write("/opt/go-installer/token", KEY_GOINST + "\n")
        fake = FakeGithubByToken({KEY_STALE: 401, KEY_GOINST: b"\x7f"})
        with mock.patch.object(ghkey, "open_github", fake):
            # Explicit check of a bad key MUST return bad (PUT /api/github safety)
            r_explicit = ghkey.check(KEY_STALE)
            self.assertFalse(r_explicit["ok"])
            self.assertEqual(r_explicit["reason"], "bad")
            # Candidate check (key=None) tries stale (401 -> remembered bad), falls back to goinstaller -> ok!
            r_cand = ghkey.check()
            self.assertTrue(r_cand["ok"])
            self.assertEqual(r_cand["source"], "goinstaller")
            self.assertNotIn(KEY_GOINST, json.dumps(r_cand))
        # Status stays cleanly on goinstaller=ok even after github.json records KEY_GOINST as last fp
        self.assertEqual(ghkey.current(), (KEY_GOINST, "goinstaller"))
        st = ghkey.status()
        self.assertEqual((st["set"], st["source"], st["ours"], st["state"]),
                         (True, "goinstaller", False, "ok"))
        self.assertNoTokenLeak(KEY_STALE, KEY_GOINST)

    def test_check_candidates_all_bad_and_net_error(self):
        self.write("/etc/kaskad/bot_state/system", "UPDATE_TOKEN=%s\n" % KEY_STALE)
        self.write("/opt/go-installer/token", KEY_BAD2 + "\n")
        fake = FakeGithubByToken({KEY_STALE: 403, KEY_BAD2: 401})
        with mock.patch.object(ghkey, "open_github", fake):
            r = ghkey.check()
            self.assertFalse(r["ok"])
            self.assertEqual(r["reason"], "bad")
        # Both keys bad: falls back to primary source with state="bad"
        self.assertEqual(ghkey.current(), (KEY_STALE, "bot"))
        self.assertEqual(ghkey.status()["state"], "bad")

        # Network error does not mark unchecked key as bad
        os.unlink(ghkey.status_path())
        fake_net = FakeGithubByToken({KEY_STALE: "net", KEY_BAD2: b"\x7f"})
        with mock.patch.object(ghkey, "open_github", fake_net):
            r = ghkey.check()
            self.assertFalse(r["ok"])
            self.assertEqual(r["reason"], "net")
        self.assertEqual(len(fake_net.seen), 1)
        self.assertEqual(ghkey.current(), (KEY_STALE, "bot"))

    def test_awg_fetch_core_fallback_on_401_and_403(self):
        self.write("/etc/kaskad/bot_state/system", "UPDATE_TOKEN=%s\n" % KEY_STALE)
        self.write("/opt/go-installer/token", KEY_GOINST + "\n")

        def core_body(url):
            if "amneziawg-go" in url:
                return b"\x7fELF fake disable_cookies"
            return b"\x7fELF fake DisableCookies"

        fake = FakeGithubByToken({KEY_STALE: 403, KEY_GOINST: core_body})
        runner = mock.Mock()
        runner.run.return_value = mock.Mock(ok=True)
        with mock.patch.object(ghkey, "open_github", fake):
            dst = awg.fetch_core(runner, "amd64")
        self.assertTrue(os.path.isfile(os.path.join(dst, "awg")))
        self.assertEqual([t for _, t, _ in fake.seen], [KEY_STALE, KEY_GOINST, KEY_GOINST])
        self.assertEqual(ghkey.current(), (KEY_GOINST, "goinstaller"))
        self.assertEqual(ghkey.status()["state"], "ok")
        self.assertNoTokenLeak(KEY_STALE, KEY_GOINST)

    def test_nodes_flow_pkg_plan_fallback_on_401(self):
        self.write("/etc/kaskad/bot_state/system", "UPDATE_TOKEN=%s\n" % KEY_STALE)
        self.write("/opt/go-installer/token", KEY_GOINST + "\n")
        tried = []

        def fake_plan(products, refs, key, net=None):
            tried.append(key)
            if key == KEY_STALE:
                raise pkg.PkgError("E_GH_KEY", {"http": 401})
            return {"commits": {}, "trees": {}, "gopacks": {}, "terms": {}, "versions": {}}

        self.assertEqual(flow._gh_candidates(), [KEY_STALE, KEY_GOINST])
        with mock.patch.object(pkg, "plan", side_effect=fake_plan):
            # Exercise the candidate loop directly as flow.add does
            cands = flow._gh_candidates()
            pl = None
            for idx, tok in enumerate(cands):
                try:
                    pl = pkg.plan(["goamnezia"], {"goinstaller": "test", "goamnezia": "test"}, tok)
                    ghkey.remember(tok, {"ok": True, "ref": "test"})
                    break
                except pkg.PkgError as e:
                    if e.code == "E_GH_KEY" and (e.detail or {}).get("http") in (401, 403):
                        ghkey.remember(tok, {"ok": False, "reason": "bad", "error": "401"})
                        continue
                    raise
        self.assertIsNotNone(pl)
        self.assertEqual(tried, [KEY_STALE, KEY_GOINST])
        self.assertEqual(ghkey.current(), (KEY_GOINST, "goinstaller"))
        self.assertEqual(ghkey.status()["state"], "ok")
        self.assertNoTokenLeak(KEY_STALE, KEY_GOINST)

    def test_setup_github_state_falls_back_from_revoked_bot_to_goinstaller(self):
        """S1: setup.steps.github_state uses ghkey.check() candidate fallback and refreshes source/state."""
        self.write("/etc/kaskad/bot_state/system", "UPDATE_TOKEN=%s\n" % KEY_STALE)
        self.write("/etc/kaskad/config", 'GITHUB_PAT="%s"\n' % KEY_STALE)
        self.write("/opt/go-installer/token", KEY_GOINST + "\n")
        fake = FakeGithubByToken({KEY_STALE: 401, KEY_GOINST: b"\x7f"})
        with mock.patch.object(ghkey, "open_github", fake), use_lang("ru"):
            out = setup_steps.github_state(None, check=True)
        self.assertEqual((out["state"], out["ask"], out["source"]), ("ok", False, "goinstaller"))
        self.assertIn("goInstaller", out["from"])
        self.assertIn("goInstaller", out["text"])
        self.assertEqual(ghkey.status()["source"], "goinstaller")
        self.assertEqual(ghkey.status()["state"], "ok")
        self.assertNoTokenLeak(KEY_STALE, KEY_GOINST)

        # When both candidates are revoked, github_state asks for a new key
        os.unlink(ghkey.status_path())
        fake_all_bad = FakeGithubByToken({KEY_STALE: 401, KEY_GOINST: 403})
        with mock.patch.object(ghkey, "open_github", fake_all_bad), use_lang("en"):
            out_bad = setup_steps.github_state(None, check=True)
        self.assertEqual((out_bad["state"], out_bad["ask"]), ("bad", True))

    def test_awg_404_on_all_candidates_never_writes_bad_fps_but_404_then_ok_does(self):
        """Z1: buffered 404 in awg.fetch_core does not poison bad_fps when all candidates get 404."""
        self.write("/etc/kaskad/bot_state/system", "UPDATE_TOKEN=%s\n" % KEY_STALE)
        self.write("/opt/go-installer/token", KEY_GOINST + "\n")
        runner = mock.Mock()
        runner.run.return_value = mock.Mock(ok=True)

        fake_404 = FakeGithubByToken({KEY_STALE: 404, KEY_GOINST: 404})
        with mock.patch.object(ghkey, "open_github", fake_404):
            with self.assertRaises(awg.InboundError):
                awg.fetch_core(runner, "amd64")
        self.assertEqual(ghkey._bad_fps(), set())
        self.assertFalse(os.path.exists(ghkey.status_path()))

        # When second candidate succeeds after first got 404, first IS recorded in bad_fps and second as ok
        def core_body(url):
            return b"\x7fELF fake disable_cookies" if "amneziawg-go" in url else b"\x7fELF fake DisableCookies"

        fake_404_ok = FakeGithubByToken({KEY_STALE: 404, KEY_GOINST: core_body})
        with mock.patch.object(ghkey, "open_github", fake_404_ok):
            dst = awg.fetch_core(runner, "amd64")
        self.assertTrue(os.path.isfile(os.path.join(dst, "awg")))
        self.assertIn(ghkey.fingerprint(KEY_STALE), ghkey._bad_fps())
        self.assertEqual(ghkey.current(), (KEY_GOINST, "goinstaller"))
        self.assertEqual(ghkey.status()["state"], "ok")
        self.assertNoTokenLeak(KEY_STALE, KEY_GOINST)


@unittest.skipUnless(shutil.which("bash"), "no bash")
class InstallShGhTokenTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="k3-q32-sh-")
        self.kroot = os.path.join(self.tmp, "root")
        self.bin = os.path.join(self.tmp, "bin")
        os.makedirs(os.path.join(self.kroot, "etc", "kaskad", "bot_state"), exist_ok=True)
        os.makedirs(os.path.join(self.kroot, "etc", "kaskad", "panel"), exist_ok=True)
        os.makedirs(os.path.join(self.kroot, "var", "log"), exist_ok=True)
        os.makedirs(self.bin, exist_ok=True)
        self.goinst = os.path.join(self.tmp, "goinst_token")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def run_sh(self, body, extra_env=None):
        env = dict(os.environ)
        for k in ("GH_TOKEN", "GITHUB_TOKEN", "KASKAD_LANG", "LC_ALL"):
            env.pop(k, None)
        env.update({
            "KASKAD_ROOT": self.kroot,
            "GOINST_TOKEN_FILE": self.goinst,
            "PATH": self.bin + ":" + env.get("PATH", "/usr/bin:/bin"),
            "LANG": "en_US.UTF-8",
        })
        if extra_env:
            env.update(extra_env)
        head = 'source "$1" --lib >/dev/null 2>&1 || exit 97\n'
        r = subprocess.run([bash4(), "-c", head + body, "x", INSTALL_SH],
                           env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=30)
        return r.returncode, r.stdout.decode("utf-8", "replace")

    def test_update_fetch_classifies_http_and_transport_failures(self):
        code = """
        curl() { printf '%s' "$STATUS"; return "$RC"; }
        _k3_su_fetch dev "$KASKAD_ROOT/file" "" "$KASKAD_ROOT/header" && exit 99
        printf '%s' "$K3_FETCH_REASON"
        """
        for status, rc, reason in (("000", "28", "network"), ("502", "22", "network"),
                                   ("200", "0", "network"), ("401", "22", "fetch"),
                                   ("403", "22", "fetch"), ("404", "22", "fetch")):
            with self.subTest(status=status):
                self.assertEqual(self.run_sh(code, {"STATUS": status, "RC": rc}), (0, reason))

    def test_kaskad_gh_token_skips_bad_cached_and_kaskad_gh_curl_fallbacks_on_401(self):
        with open(os.path.join(self.kroot, "etc", "kaskad", "bot_state", "system"), "w") as f:
            f.write("UPDATE_TOKEN=%s\n" % KEY_STALE)
        with open(os.path.join(self.kroot, "etc", "kaskad", "config"), "w") as f:
            f.write('GITHUB_PAT="%s"\n' % KEY_STALE)
        with open(self.goinst, "w") as f:
            f.write(KEY_GOINST + "\n")

        # Initially unchecked: bot wins
        rc, out = self.run_sh('printf "%s" "$(kaskad_gh_token)"\n')
        self.assertEqual((rc, out), (0, KEY_STALE))

        # Install a fake curl returning 401 for KEY_STALE and 200+body for KEY_GOINST, logging argv
        argv_log = os.path.join(self.tmp, "curl_argv.log")
        curl_sh = os.path.join(self.bin, "curl")
        with open(curl_sh, "w") as f:
            f.write(
                "#!/usr/bin/env bash\n"
                'printf "%%s\\n" "$*" >> "%s"\n'
                'cfg=""; out=""; prev=""\n'
                'for a in "$@"; do\n'
                '  [ "$prev" = "--config" ] && cfg="$a"\n'
                '  [ "$prev" = "-o" ] && out="$a"\n'
                '  prev="$a"\n'
                'done\n'
                'if grep -q "%s" "$cfg" 2>/dev/null; then\n'
                '  printf "401"\n'
                '  exit 22\n'
                'fi\n'
                'if grep -q "%s" "$cfg" 2>/dev/null; then\n'
                '  printf "PAYLOAD_OK" > "$out"\n'
                '  printf "200"\n'
                '  exit 0\n'
                'fi\n'
                'printf "403"; exit 22\n' % (argv_log, KEY_STALE, KEY_GOINST)
            )
        os.chmod(curl_sh, 0o755)

        out_file = os.path.join(self.tmp, "downloaded.bin")
        rc, out = self.run_sh(
            'tok=$(kaskad_gh_token)\n'
            'kaskad_gh_curl "$tok" "https://raw.githubusercontent.com/o/r/main/x" "%s" 10 || exit 42\n'
            'printf "NEXT=%%s\\n" "$(kaskad_gh_token)"\n' % out_file
        )
        self.assertEqual(rc, 0, out)
        self.assertIn("NEXT=" + KEY_GOINST, out)
        with open(out_file) as f:
            self.assertEqual(f.read(), "PAYLOAD_OK")
        # Tokens NEVER appear in curl argv or github.json
        with open(argv_log) as f:
            argv_text = f.read()
        self.assertNotIn(KEY_STALE, argv_text)
        self.assertNotIn(KEY_GOINST, argv_text)
        gh_json_path = os.path.join(self.kroot, "etc", "kaskad", "panel", "github.json")
        self.assertEqual(stat.S_IMODE(os.stat(gh_json_path).st_mode), 0o600)
        with open(gh_json_path) as f:
            gh_raw = f.read()
        self.assertNotIn(KEY_STALE, gh_raw)
        self.assertNotIn(KEY_GOINST, gh_raw)
        gh_doc = json.loads(gh_raw)
        self.assertEqual(gh_doc["fp"], ghkey.fingerprint(KEY_GOINST))
        self.assertTrue(gh_doc["ok"])
        self.assertIn(ghkey.fingerprint(KEY_STALE), gh_doc["bad_fps"])

    def test_kaskad_gh_curl_404_private_repo_fallback_and_symlink_safety(self):
        with open(os.path.join(self.kroot, "etc", "kaskad", "bot_state", "system"), "w") as f:
            f.write("UPDATE_TOKEN=%s\n" % KEY_STALE)
        with open(self.goinst, "w") as f:
            f.write(KEY_GOINST + "\n")

        # Symlink in place of github.json must NEVER be overwritten
        victim = os.path.join(self.tmp, "victim.txt")
        with open(victim, "w") as f:
            f.write("INTACT\n")
        gh_json_path = os.path.join(self.kroot, "etc", "kaskad", "panel", "github.json")
        os.symlink(victim, gh_json_path)

        curl_sh = os.path.join(self.bin, "curl")
        with open(curl_sh, "w") as f:
            f.write(
                "#!/usr/bin/env bash\n"
                'cfg=""; out=""; prev=""\n'
                'for a in "$@"; do\n'
                '  [ "$prev" = "--config" ] && cfg="$a"\n'
                '  [ "$prev" = "-o" ] && out="$a"\n'
                '  prev="$a"\n'
                'done\n'
                'if grep -q "%s" "$cfg" 2>/dev/null; then printf "404"; exit 22; fi\n'
                'if grep -q "%s" "$cfg" 2>/dev/null; then printf "PRIVATE_OK" > "$out"; printf "200"; exit 0; fi\n'
                'printf "404"; exit 22\n' % (KEY_STALE, KEY_GOINST)
            )
        os.chmod(curl_sh, 0o755)

        out_file = os.path.join(self.tmp, "priv.bin")
        rc, out = self.run_sh(
            'tok=$(kaskad_gh_token)\n'
            'kaskad_gh_curl "$tok" "https://raw.githubusercontent.com/o/r/main/x" "%s" 10 || exit 43\n' % out_file
        )
        self.assertEqual(rc, 0, out)
        with open(out_file) as f:
            self.assertEqual(f.read(), "PRIVATE_OK")
        with open(victim) as f:
            self.assertEqual(f.read(), "INTACT\n")


class PanelGithubCheckFallbackTest(unittest.TestCase):
    def test_post_api_github_check_falls_back_from_revoked_bot_and_config_to_goinstaller(self):
        from tests.panel.panelcase import PanelCase

        class _Case(PanelCase):
            def runTest(self):
                pass

        c = _Case()
        c.setUp()
        env_saved = dict((k, os.environ.pop(k, None)) for k in ("GH_TOKEN", "GITHUB_TOKEN", "GOINST_TOKEN_FILE"))
        try:
            goinst = c.path("/opt/go-installer/token")
            os.environ["GOINST_TOKEN_FILE"] = goinst
            c.write("/etc/kaskad/bot_state/system", "UPDATE_TOKEN=%s\n" % KEY_STALE)
            c.write("/etc/kaskad/config", 'BOT_TOKEN=""\nGITHUB_PAT="%s"\n' % KEY_CONFIG)
            c.write("/opt/go-installer/token", KEY_GOINST + "\n")
            fake = FakeGithubByToken({KEY_STALE: 401, KEY_CONFIG: 403, KEY_GOINST: b"\x7f"})
            with mock.patch.object(ghkey, "open_github", fake):
                resp = c.call("POST", "/api/github/check", {})
            self.assertEqual(resp.status, 200)
            doc = resp.json()
            self.assertTrue(doc["ok"])
            self.assertEqual(doc["source"], "goinstaller")
            self.assertEqual(doc["state"], "ok")
            self.assertFalse(doc["ours"])
            self.assertEqual([t for _, t, _ in fake.seen], [KEY_STALE, KEY_CONFIG, KEY_GOINST])
            raw_resp = json.dumps(doc)
            gh_json = c.read("/etc/kaskad/panel/github.json")
            for tok in (KEY_STALE, KEY_CONFIG, KEY_GOINST):
                self.assertNotIn(tok, raw_resp)
                self.assertNotIn(tok, gh_json)
        finally:
            for k, v in env_saved.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v
            c.tearDown()


if __name__ == "__main__":
    unittest.main()
