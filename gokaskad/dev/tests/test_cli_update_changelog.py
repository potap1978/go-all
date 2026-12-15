"""q44: pre-update «Что нового» changelog preview, bounded HTTP/local lookup, and numeric confirmation."""

import io
import os
import urllib.error
from unittest import mock

from kaskad import cli, cli_update, errors, paths, sysrun
from kaskad.i18n import use_lang
from tests.helpers import RootCase

SAMPLE_README = """# goKaskad K-3

### Что нового

**3.3.7.29 — предустановки NIC drops, калибровка conntrack, короткие шапки пушей и ченджлог перед обновлением**

- Настраиваемые пороги `NIC drops` (`5% / 10% / 15% / Выкл.`) на экране диагностики и в API панели.
- Калибровка ложных тревог `conntrack 100%` на малых таблицах ядра и кратких всплесках.
- Короткая шапка пуш-уведомлений для смарт-часов с эмодзи и именем выхода на первой строке.

*In English.* **3.3.7.29 — NIC drops presets, conntrack calibration, watch-friendly push headers and pre-update changelog**

- Configurable `NIC drops` thresholds (`5% / 10% / 15% / Off`) in the diagnostics panel and API.
- Calibrated `conntrack 100%` alerts for tiny kernel tables and brief bursts.
- Watch-friendly push headers putting status emoji and exit/server name on line 1.

**3.3.7.28 — поддержка Ubuntu 26.04 LTS**

- Поддержка Ubuntu 26.04 LTS.
"""


class FakeResp(object):
    def __init__(self, body, status=200):
        self._buf = io.BytesIO(body)
        self.status = status

    def read(self, n=-1):
        return self._buf.read(n)

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class CliUpdateChangelogTest(RootCase):
    def setUp(self):
        super(CliUpdateChangelogTest, self).setUp()
        self._gh_env = dict((k, os.environ.pop(k, None)) for k in ("GH_TOKEN", "GITHUB_TOKEN", "GOINST_TOKEN_FILE"))
        os.environ["GOINST_TOKEN_FILE"] = self.path("/opt/go-installer/token")
        self.runner = sysrun.FakeRunner()
        self._old = sysrun._default
        sysrun._default = self.runner
        self.write("/usr/local/bin/gokaskad", '#!/bin/bash\nKASKAD_VERSION="3.3.7.28"\n', mode=0o755)

    def tearDown(self):
        sysrun._default = self._old
        for k, v in self._gh_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        super(CliUpdateChangelogTest, self).tearDown()

    def test_parse_whats_new_ru_and_en_and_real_readme(self):
        ru = cli_update.parse_whats_new(SAMPLE_README, version="3.3.7.29", lang="ru")
        self.assertIsNotNone(ru)
        self.assertEqual(ru["version"], "3.3.7.29")
        self.assertEqual(ru["lang"], "ru")
        self.assertIn("NIC drops", ru["title"])
        self.assertEqual(len(ru["items"]), 3)
        en = cli_update.parse_whats_new(SAMPLE_README, version="v3.3.7.29", lang="en")
        self.assertEqual(en["lang"], "en")
        self.assertIn("watch-friendly", en["title"].lower())
        self.assertEqual(len(en["items"]), 3)
        # Missing target version returns None instead of showing a wrong version
        self.assertIsNone(cli_update.parse_whats_new(SAMPLE_README, version="9.9.9", lang="ru"))
        # Real repository README.md parses cleanly in both languages
        repo_readme = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "README.md")
        with open(repo_readme, encoding="utf-8") as f:
            real_text = f.read(cli_update.WHATS_NEW_MAX_BYTES)
        real_ru = cli_update.parse_whats_new(real_text, lang="ru")
        real_en = cli_update.parse_whats_new(real_text, lang="en")
        self.assertIsNotNone(real_ru)
        self.assertIsNotNone(real_en)
        self.assertEqual(real_ru["version"], real_en["version"])
        self.assertGreater(len(real_ru["items"]), 0)

    def test_http_fetch_uses_header_not_url_and_bounds_bytes(self):
        secret = "ghp_TESTSECRETTOKEN1234567890"
        self.write("/etc/kaskad/config", 'GITHUB_PAT="%s"\n' % secret, mode=0o600)
        seen = {}

        class FakeOpener(object):
            def open(self, req, timeout=None):
                seen["url"] = req.full_url
                seen["auth"] = req.get_header("Authorization")
                seen["timeout"] = timeout
                return FakeResp(SAMPLE_README.encode("utf-8"))

        with mock.patch("urllib.request.build_opener", return_value=FakeOpener()):
            info = cli_update.fetch_whats_new(branch="dev", version="3.3.7.29", lang="ru")
        self.assertIsNotNone(info)
        self.assertEqual(info["version"], "3.3.7.29")
        self.assertNotIn(secret, seen["url"])
        self.assertTrue(seen["url"].startswith("https://raw.githubusercontent.com/"))
        self.assertEqual(seen["auth"], "token " + secret)
        self.assertLessEqual(seen["timeout"], 10.0)
        # Invalid branch rejected before any network call
        with mock.patch("urllib.request.build_opener", side_effect=AssertionError("must not fetch bad branch")):
            self.assertIsNone(cli_update._fetch_readme_http("../evil"))
            self.assertIsNone(cli_update._fetch_readme_http("dev?token=1"))

    def test_redirect_handler_blocks_downgrade_and_strips_auth_cross_host(self):
        h = cli_update._SafeHttpsRedirect()
        req = cli_update.urllib.request.Request(
            "https://raw.githubusercontent.com/potap1978/go-all/gokaskad/dev/README.md",
            headers={"Authorization": "Bearer ghp_SECRET"},
        )
        for bad_url in (
            "http://raw.githubusercontent.com/x",
            "https://evil.example.com/README.md",
            "https://raw.githubusercontent.com:8443/potap1978/go-all/gokaskad/dev/README.md",
            "https://evil@raw.githubusercontent.com/potap1978/go-all/gokaskad/dev/README.md",
            "https://user:pass@raw.githubusercontent.com/potap1978/go-all/gokaskad/dev/README.md",
        ):
            with self.assertRaises(urllib.error.URLError, msg=bad_url):
                h.redirect_request(req, None, 302, "Found", {}, bad_url)
        r_same = h.redirect_request(
            req, None, 302, "Found", {}, "https://raw.githubusercontent.com/potap1978/go-all/gokaskad/main/README.md"
        )
        self.assertIsNotNone(r_same)
        self.assertEqual(r_same.get_header("Authorization"), "Bearer ghp_SECRET")
        r2 = h.redirect_request(req, None, 302, "Found", {}, "https://objects.githubusercontent.com/README.md")
        self.assertIsNotNone(r2)
        self.assertIsNone(r2.get_header("Authorization"))

    def test_fetch_readme_http_delegates_to_ghkey_open_github(self):
        from kaskad import ghkey

        secret = "ghp_TESTDELEGATE123456"
        self.write("/etc/kaskad/config", 'GITHUB_PAT="%s"\n' % secret, mode=0o600)
        seen = {}

        def fake_open_github(req, timeout, connect_s=None):
            seen.update(
                url=req.full_url,
                auth=req.get_header("Authorization"),
                timeout=timeout,
                connect_s=connect_s,
            )
            return FakeResp(SAMPLE_README.encode("utf-8"))

        with mock.patch.object(ghkey, "open_github", side_effect=fake_open_github):
            txt = cli_update._fetch_readme_http("main", timeout=3.0)
        self.assertIsNotNone(txt)
        self.assertIn("3.3.7.29", txt)
        self.assertEqual(seen["auth"], "token " + secret)
        self.assertTrue(seen["url"].startswith("https://raw.githubusercontent.com/"))
        self.assertEqual(seen["timeout"], 3.0)
        self.assertEqual(seen["connect_s"], 3.0)

    def test_fetch_readme_http_falls_back_on_401_to_goinstaller_and_defers_404(self):
        from kaskad import ghkey

        stale = "ghp_" + "StaleBot01" * 4
        good = "github_pat_" + "11GOINST00" * 6 + "_Ok99"
        self.write("/etc/kaskad/bot_state/system", "UPDATE_TOKEN=%s\n" % stale, mode=0o600)
        self.write("/opt/go-installer/token", good + "\n", mode=0o600)
        seen = []

        def fake_open_github(req, timeout, connect_s=None):
            auth = req.get_header("Authorization") or ""
            tok = auth[6:] if auth.startswith("token ") else auth
            seen.append(tok)
            if tok == stale:
                raise urllib.error.HTTPError(req.full_url, 401, "Unauthorized", {}, io.BytesIO(b""))
            if tok == good:
                return FakeResp(SAMPLE_README.encode("utf-8"))
            raise urllib.error.HTTPError(req.full_url, 404, "Not Found", {}, io.BytesIO(b""))

        with mock.patch.object(ghkey, "open_github", side_effect=fake_open_github):
            info = cli_update.fetch_whats_new(branch="dev", version="3.3.7.29", lang="ru")
        self.assertIsNotNone(info)
        self.assertEqual(info["version"], "3.3.7.29")
        self.assertEqual(seen, [stale, good])
        self.assertEqual(ghkey.current(), (good, "goinstaller"))
        st = ghkey.status()
        self.assertEqual((st["source"], st["state"]), ("goinstaller", "ok"))
        gh_json = self.read("/etc/kaskad/panel/github.json")
        self.assertNotIn(stale, gh_json)
        self.assertNotIn(good, gh_json)

        # Z1 deferral: when all candidates get 404 (e.g. missing branch), none is marked bad
        os.unlink(ghkey.status_path())
        with mock.patch.object(
            ghkey,
            "open_github",
            side_effect=lambda req, timeout, connect_s=None: (_ for _ in ()).throw(
                urllib.error.HTTPError(req.full_url, 404, "Not Found", {}, io.BytesIO(b""))
            ),
        ):
            self.assertIsNone(cli_update._fetch_readme_http("nonexistent-branch"))
        self.assertEqual(ghkey._bad_fps(), set())

        # Empty candidate list -> tries one unauthenticated request (no Authorization header)
        os.unlink(self.path("/etc/kaskad/bot_state/system"))
        os.unlink(self.path("/opt/go-installer/token"))
        seen_unauth = []

        def fake_unauth(req, timeout, connect_s=None):
            seen_unauth.append(req.get_header("Authorization"))
            return FakeResp(SAMPLE_README.encode("utf-8"))

        with mock.patch.object(ghkey, "open_github", side_effect=fake_unauth):
            txt = cli_update._fetch_readme_http("main")
        self.assertIsNotNone(txt)
        self.assertEqual(seen_unauth, [None])

    def test_cmd_run_offline_uses_configured_branch_not_hardcoded_dev(self):
        self.write("/etc/kaskad/config", 'KASKAD_BRANCH="test"\n', mode=0o600)
        seen = []

        def fake_fetch(branch=None, version=None, **kw):
            seen.append((branch, version))
            return None

        out = io.StringIO()
        with mock.patch.object(cli_update, "_is_interactive", return_value=True), \
             mock.patch.object(cli_update, "check", side_effect=errors.KaskadError("offline")), \
             mock.patch.object(cli_update, "fetch_whats_new", side_effect=fake_fetch), \
             mock.patch.dict(os.environ, {}, clear=False), \
             mock.patch("sys.stdin", io.StringIO("2\n")), \
             mock.patch("sys.stdout", out):
            os.environ.pop("KASKAD_BRANCH", None)
            rc = cli.main(["update", "run"])
        self.assertEqual(rc, errors.OK)
        self.assertEqual(seen, [("test", None)])
        # Without KASKAD_BRANCH in config or env -> defaults to "main", never "dev"
        os.unlink(self.path("/etc/kaskad/config"))
        self.assertEqual(cli_update._configured_branch(), "main")

    def test_offline_fallback_to_local_and_graceful_none(self):
        self.write("/etc/kaskad/README.md", SAMPLE_README)
        with mock.patch.object(cli_update, "_fetch_readme_http", return_value=None):
            info = cli_update.fetch_whats_new(branch="dev", version="3.3.7.29", lang="en")
        self.assertIsNotNone(info)
        self.assertEqual(info["version"], "3.3.7.29")
        os.unlink(self.path("/etc/kaskad/README.md"))
        with mock.patch.object(cli_update, "_fetch_readme_http", return_value=None):
            self.assertIsNone(cli_update.fetch_whats_new(branch="dev", version="3.3.7.29", lang="ru"))
        lines = cli_update.format_whats_new(None, "ru")
        self.assertIn("недоступен", lines[0])

    def test_confirm_update_uses_numeric_prompt_never_yn(self):
        wn = cli_update.parse_whats_new(SAMPLE_README, version="3.3.7.29", lang="ru")
        doc = {"current": "3.3.7.28", "latest": "3.3.7.29", "branch": "dev", "auto": False}
        # Rejects 'y', then accepts '1'
        out = io.StringIO()
        ok = cli_update.confirm_update(doc=doc, whats_new=wn, inp=io.StringIO("y\n1\n"), out=out, lang="ru")
        self.assertTrue(ok)
        txt = out.getvalue()
        self.assertIn("Что нового (v3.3.7.29):", txt)
        self.assertIn("1) Да", txt)
        self.assertIn("2) Нет", txt)
        self.assertNotRegex(txt.lower(), r"\by/n\b|\(y/n\)|\[y/n\]")
        self.assertIn("Введите 1 или 2.", txt)
        # Choice 2 cancels
        out2 = io.StringIO()
        with use_lang("en"):
            ok2 = cli_update.confirm_update(doc=doc, whats_new=None, inp=io.StringIO("2\n"), out=out2, lang="en")
        self.assertFalse(ok2)
        self.assertIn("1) Yes", out2.getvalue())
        self.assertIn("2) No", out2.getvalue())
        self.assertIn("changelog unavailable", out2.getvalue())

    def test_interactive_cmd_run_cancels_on_2_and_runs_on_1(self):
        self.runner.on([paths.command(), "--update-check"],
                       '{"ok":true,"current":"3.3.7.28","latest":"3.3.7.29","branch":"dev","auto":false,'
                       '"remembered":false,"available":true,"same_file":false}\n')
        ran = []

        def upd(argv, inp):
            ran.append(argv)
            return 0, "@K3:update_done:3.3.7.29:dev\n", ""

        self.runner.on([paths.command(), "--self-update"], upd)
        wn = cli_update.parse_whats_new(SAMPLE_README, version="3.3.7.29", lang="ru")
        out = io.StringIO()
        with mock.patch.object(cli_update, "_is_interactive", return_value=True), \
             mock.patch.object(cli_update, "fetch_whats_new", return_value=wn), \
             mock.patch("sys.stdin", io.StringIO("2\n")), \
             mock.patch("sys.stdout", out):
            rc = cli.main(["update", "run"])
        self.assertEqual(rc, errors.OK)
        self.assertEqual(ran, [])
        self.assertIn("Обновление отменено.", out.getvalue())

        out2 = io.StringIO()
        with mock.patch.object(cli_update, "_is_interactive", return_value=True), \
             mock.patch.object(cli_update, "fetch_whats_new", return_value=wn), \
             mock.patch("sys.stdin", io.StringIO("1\n")), \
             mock.patch("sys.stdout", out2):
            rc = cli.main(["update", "run"])
        self.assertEqual(rc, errors.OK)
        self.assertEqual(len(ran), 1)
        self.assertIn("Что нового (v3.3.7.29):", out2.getvalue())
