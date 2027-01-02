"""tools/build_demo.py — the public demo (k-3-demo): what goes in and what stays out, the hooks of the fake backend,
CSP on every page, links that work under a subpath, the privacy scan, the clips of the wizard."""

import contextlib
import hashlib
import http.server
import importlib.util
import io
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TOOL = os.path.join(ROOT, "tools", "build_demo.py")
GEN = os.path.join(ROOT, "tools", "demo", "gen_install_replay.py")


def load():
    spec = importlib.util.spec_from_file_location("build_demo_t", TOOL)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


B = load()


def build(out, *extra):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
        try:
            code = B.main(["--out", out, "--no-media", "--no-minify"] + list(extra))
        except SystemExit as e:
            code = e.code
    return code, buf.getvalue()


class BuiltDemo(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="k3-demo-test-")
        cls.out = os.path.join(cls.tmp, "site")
        cls.code, cls.log = build(cls.out)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def read(self, rel):
        with open(os.path.join(self.out, rel), encoding="utf-8") as f:
            return f.read()

    def files(self):
        for base, _dirs, names in os.walk(self.out):
            for n in names:
                yield os.path.relpath(os.path.join(base, n), self.out).replace(os.sep, "/")

    def test_builds_clean(self):
        self.assertEqual(self.code, 0, self.log)
        self.assertIn("scan: clean", self.log)

    def test_pages_and_assets(self):
        for rel in ("index.html", "install/index.html", "app/index.html", "app/setup/index.html", "demo/pre.js",
                    "demo/bar.js", "demo/demo.css", "demo/data.js", "demo/replay-data.js", "demo/replay.js",
                    "demo/land.js", ".nojekyll", B.MARK, "app/dev-mock.js", "app/setup/dev-mock-setup.js",
                    "app/fonts/OFL-onest.txt", "app/static/apps/amneziavpn.png", "README.md"):
            self.assertTrue(os.path.isfile(os.path.join(self.out, rel)), rel)

    def test_left_out(self):
        names = set(self.files())
        for rel in ("app/dev-mock-scene-node3373.js", "app/dev-mock-scene.js", "app/setup/dev-view-setup.js",
                    "app/setup/dev-view-setup.css", "app/pages/dev-kit.js", "app/user.html", "app/user.js"):
            self.assertNotIn(rel, names)
        for n in names:
            self.assertFalse(n.startswith("app/miniapp/"), n)
            self.assertFalse(n.endswith((".py", ".pyc", ".sh", ".map")), n)
            self.assertNotIn("__pycache__", n)

    def test_fake_backend_always_on(self):
        app, setup = self.read("app/app.js"), self.read("app/setup/setup.js")
        self.assertIn("let MOCK = true;", app)
        self.assertNotIn('QS.get("mock") === "1"', app)
        self.assertNotIn("KASKAD_DEBUG", app)
        self.assertIn("return s && !s.dev &&", app)                 # the developer's sections stay hidden
        self.assertIn("let MOCK = true;", setup)
        self.assertNotIn('load("dev-view-setup.js")', setup)
        self.assertIn("window.KaskadDemo.panelIntro", setup)              # «Finish» opens the panel of the demo
        for src in (app, setup):
            self.assertNotIn("MOCK = false", src)
            self.assertIn("window.KaskadDemo.unavailable", src)

    def test_csp_on_every_page_as_the_panel(self):
        with open(os.path.join(ROOT, "lib", "kaskad", "panel", "server.py"), encoding="utf-8") as f:
            m = re.search(r'CSP = \(("[^)]*")\)', f.read(), re.S)
        panel = "".join(re.findall(r'"([^"]*)"', m.group(1)))
        want = "; ".join(x.strip() for x in panel.split(";") if x.strip() and not x.strip().startswith("frame-ancestors"))
        self.assertEqual(B.CSP, want)
        for rel in self.files():
            if rel.endswith(".html"):
                text = self.read(rel)
                self.assertIn('<meta http-equiv="Content-Security-Policy" content="%s">' % B.CSP, text, rel)
                self.assertNotRegex(text, r"<script>|<script [^>]*>[^<]+</script>|\sstyle=\"|\son[a-z]+=\"", rel)
                self.assertNotIn("__KASKAD_", text, rel)
                self.assertNotIn("<!--", text, rel)

    def test_links_work_under_a_subpath(self):
        for rel in self.files():
            if rel.endswith((".html", ".css")):
                text = self.read(rel)
                self.assertNotRegex(text, r'(?:src|href)="/(?!/)', rel)
                self.assertNotRegex(text, r'(?:src|href)="(?:https?:)?//', rel)    # nothing from another site
                self.assertNotRegex(text, r"url\(\s*['\"]?/", rel)
        self.assertIn('src="../demo/pre.js?v=', self.read("app/index.html"))
        self.assertIn('src="../../demo/pre.js?v=', self.read("app/setup/index.html"))
        self.assertLess(self.read("app/index.html").index("demo/pre.js"), self.read("app/index.html").index("boot.js"))

    def test_replay_data(self):
        text = self.read("demo/replay-data.js")
        doc = json.loads(text[text.index("=") + 1:].strip().rstrip(";"))
        self.assertEqual(doc["version"], B.product_version())
        for lang in ("ru", "en"):
            kinds = {e["k"] for e in doc[lang]}
            self.assertLessEqual(kinds, {"chapter", "cmd", "out", "ask", "bar", "wait", "clear"})
            self.assertEqual(len([e for e in doc[lang] if e["k"] == "chapter"]),
                             len([e for e in doc["ru"] if e["k"] == "chapter"]))
            for e in doc[lang]:
                if e["k"] == "ask":
                    self.assertRegex(e["s"], r"\[\d*\]: $|Enter|Ввод", e)      # numbered choices, never y/n
                    self.assertNotRegex(e["s"], r"\b[yY]/[nN]\b", e)

    def test_product_name(self):
        """Owner 15.11: the display name is «goKaskad K-3» everywhere, the demo too (3.3.7.26 renamed the installer,
        the replay kept «Kaskad PRO v…» banners and the pages «Kaskad K‑3»). Identifiers (KaskadDemo, kaskad-pro) stay."""
        old = re.compile(r"(?<!go)Kaskad K[-‑]3|Kaskad PRO|KASKAD PRO|Kaskad 3(?![.\d])|Установка Kaskad<|Installing Kaskad<"
                         r"|>Kaskad (?:превращает|turns)")
        for rel in ("index.html", "install/index.html", "demo/land.js", "demo/replay-data.js", "app/index.html",
                    "app/setup/index.html", "README.md"):
            text = re.sub(r"/\*.*?\*/|<!--.*?-->", "", self.read(rel), flags=re.S)      # comments are not shown
            self.assertIsNone(old.search(text), (rel, old.search(text) and old.search(text).group(0)))
        self.assertIn("<title>goKaskad K‑3 — демо</title>", self.read("index.html"))
        self.assertIn("<title>goKaskad K‑3 — демо</title>", self.read("app/index.html"))
        replay = self.read("demo/replay-data.js")
        doc = json.loads(replay[replay.index("=") + 1:].strip().rstrip(";"))
        for lang in ("ru", "en"):
            lines = [e.get("s", "") for e in doc[lang]]
            self.assertTrue(any("goKaskad K-3 v" + doc["version"] in s for s in lines), lang)   # installer banners
            self.assertIn({"ru": "Ядро goKaskad K-3 и сеть", "en": "goKaskad K-3 core and network"}[lang],
                          [e["s"] for e in doc[lang] if e["k"] == "chapter"])

    def test_still_in_a_browser(self):
        """The owner's video (3.3.7.22): in the demo the root password of «Добавить ноду выхода» emptied itself while
        typed and the page jumped. The built demo (its hooks of the fake backend on) in a real Chrome —
        tests/setup/still_check.mjs: every stage of the wizard after poll cycles — nothing replaced, no layout shift,
        scroll and focus kept; the window over the wizard and in the panel — what is typed stays in the same focused
        field across the polls, nothing in the window replaced, it does not move. Skipped without node 22+ / Chrome."""
        from tests.test_333q_layout import ChromeServer
        from tests.test_qs333_layout import browser_missing
        why = browser_missing()
        if why:
            self.skipTest(why)

        self.assertEqual(self.code, 0, self.log)
        api_calls = []

        class H(http.server.SimpleHTTPRequestHandler):
            def __init__(h, *a, **k):
                super().__init__(*a, directory=self.out, **k)

            def log_message(h, *a):
                pass

            def log_request(h, *a):
                if "/api/" in h.path or h.command not in ("GET", "HEAD"):
                    api_calls.append((h.command, h.path.partition("?")[0]))
        srv = ChromeServer(("127.0.0.1", 0), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        base = "http://127.0.0.1:%d/app" % srv.server_address[1]
        r = subprocess.run(["node", os.path.join(ROOT, "tests", "setup", "still_check.mjs"), base, "--demo"],
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=400)
        out = r.stdout.decode("utf-8", "replace").strip().splitlines()
        self.assertTrue(out, r.stderr.decode("utf-8", "replace")[-800:])
        got = json.loads(out[-1])
        if got.get("skip"):
            self.skipTest(got["skip"])
        self.assertEqual(r.returncode, 0)
        self.assertEqual(api_calls, [], "the demo sent a request to an API")
        self.assertEqual(got["demoVersion"], B.product_version())
        self.assertEqual(got["errors"], [])
        self.assertGreaterEqual(len(got["stages"]), 8, got["stages"])
        for kind, s in got["stages"].items():
            self.assertEqual((s["rem"], s["cls"], s["scroll"], s["focus"]), (0, 0, True, True), (kind, s))
        for where in ("wizard", "panel"):
            w = got[where]
            for field in ("addr", "pw", "show") + (("port",) if where == "wizard" else ()):
                f = w[field]
                self.assertEqual((f["lost"], f["blur"], f["swapped"], f["moved"], f["dlg"]), (0, 0, 0, 0, 0), (where, field, f))
            self.assertEqual((w["fp"]["dlg"], w["fp"]["moved"]), (0, False), (where, w["fp"]))
            self.assertEqual(w["shown"], "text:18", where)
        self.assertTrue(got["wizard"]["sent"], got["wizard"])
        for field in ("addr", "fp", "pw", "port"):
            self.assertEqual((got["wizard"][field]["rem"], got["wizard"][field]["cls"]), (0, 0), (field, got["wizard"][field]))


class Guards(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="k3-demo-guard-")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_refuses_a_folder_that_is_not_a_demo(self):
        out = os.path.join(self.tmp, "mine")
        os.makedirs(out)
        with open(os.path.join(out, "notes.txt"), "w") as f:
            f.write("keep me")
        code, log = build(out)
        self.assertNotEqual(code, 0)
        self.assertIn("refusing", log)
        self.assertTrue(os.path.isfile(os.path.join(out, "notes.txt")))

    def test_rebuild_keeps_git_and_readme(self):
        out = os.path.join(self.tmp, "site")
        self.assertEqual(build(out)[0], 0)
        os.makedirs(os.path.join(out, ".git"))
        for n in ("README.md", "CNAME", "stale.txt"):
            with open(os.path.join(out, n), "w") as f:
                f.write("x")
        self.assertEqual(build(out)[0], 0)
        self.assertTrue(os.path.isdir(os.path.join(out, ".git")))
        with open(os.path.join(out, "README.md")) as f:
            self.assertEqual(f.read(), "x")                       # the repository's README is not overwritten
        self.assertTrue(os.path.isfile(os.path.join(out, "CNAME")))
        self.assertFalse(os.path.exists(os.path.join(out, "stale.txt")))

    def test_out_inside_the_repository_is_refused(self):
        code, _log = build(os.path.join(ROOT, "k3-demo-out"))
        self.assertNotEqual(code, 0)
        self.assertFalse(os.path.exists(os.path.join(ROOT, "k3-demo-out")))

    def test_output_symlink_cannot_write_into_the_repository(self):
        alias = os.path.join(self.tmp, "alias")
        root = os.path.join(self.tmp, "repository")
        os.mkdir(root)
        os.symlink(root, alias, target_is_directory=True)
        with mock.patch.object(B, "ROOT", root):
            code, log = build(os.path.join(alias, "k3-demo-out"))
        self.assertNotEqual(code, 0)
        self.assertIn("outside the repository", log)

    def test_marker_must_be_a_regular_file(self):
        out = os.path.join(self.tmp, "site")
        os.mkdir(out)
        with tempfile.NamedTemporaryFile(dir=self.tmp, delete=False) as target:
            os.symlink(target.name, os.path.join(out, B.MARK))
        code, log = build(out)
        self.assertNotEqual(code, 0)
        self.assertIn("refusing", log)
        self.assertEqual(os.path.getsize(target.name), 0)

    def test_a_patch_that_no_longer_matches_fails_the_build(self):
        old = B.PATCHES
        B.PATCHES = old + [("app.js", "this text is not in app.js", "")]
        try:
            code, log = build(os.path.join(self.tmp, "site"))
        finally:
            B.PATCHES = old
        self.assertNotEqual(code, 0)
        self.assertIn("update PATCHES", log)

    def test_scan_finds_leaks(self):
        d = os.path.join(self.tmp, "leaky")
        os.makedirs(d)
        tok = "gh" + "p_" + "A1b2C3d4" * 5
        cases = {
            "a.js": 'var host = "8.8.8.9";',
            "b.js": 'var k = "%s";' % tok,
            "c.html": "<p>owner@mail.example-real.org</p>",
            "d.css": "/* 2a01:4f8:1c1c:abcd::1 */",
            "e.js": 'var p = "/p/AbCdEfGhIjKlMnOpQrStUv";',
            "f.js": 'var x = "/Users/someone/secret";',
            "g.js": "-----BEGIN OPENSSH PRIVATE KEY-----",
            "h.js": "123@realexample.org",
            "i.js": "jetbrains@grazie.ai",
        }
        for n, text in cases.items():
            with open(os.path.join(d, n), "w") as f:
                f.write(text)
        bad, _notes = B.scan(d)
        found = " ".join(bad)
        for n in cases:
            self.assertIn(n + ":", found, (n, bad))
        self.assertNotIn(tok[:20], found)
        self.assertNotIn("owner@mail", found)

    def test_scan_rejects_missing_site(self):
        bad, _ = B.scan(os.path.join(self.tmp, "missing"))
        self.assertTrue(bad)

    def test_scan_allows_documentation_ranges_and_versions(self):
        d = os.path.join(self.tmp, "ok")
        os.makedirs(d)
        with open(os.path.join(d, "a.js"), "w") as f:
            f.write('var a = ["203.0.113.10", "198.51.100.7", "192.0.2.1", "10.66.0.1", "2001:db8::10", "fd00::1", '
                    '"Kaskad 3.3.7.22", "1.1.1.1", "you@example.com", "AmneziaVPN 4.8.8.3", "12:30:45"];')
        bad, notes = B.scan(d)
        self.assertEqual(bad, [])
        self.assertIn("IPv4 documentation", notes)


class Clips(unittest.TestCase):
    """The clips of the wizard: copied with size and hash checked; the list per stage — HEVC first, poster, modes."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="k3-demo-media-")
        self.media = os.path.join(self.tmp, "media")
        os.makedirs(os.path.join(self.media, "qs"))
        files = []
        for cid, codec, ext in (("q1", "hevc", "mp4"), ("q1", "h264", "mp4"), ("q1", "poster", "jpg"),
                                ("q8", "h264", "mp4")):
            data = ("%s-%s" % (cid, codec)).encode()
            sha = hashlib.sha256(data).hexdigest()
            rel = "qs/%s-ru-%s-%s.%s" % (cid, codec, sha[:12], ext)
            with open(os.path.join(self.media, rel), "wb") as f:
                f.write(data)
            fl = {"id": cid, "lang": "ru", "codec": codec, "bytes": len(data), "sha256": sha, "path": rel}
            if codec != "poster":
                fl.update({"codecs": "%s.1, mp4a.40.2" % ("hvc1" if codec == "hevc" else "avc1"), "duration": 47.4})
            files.append(fl)
        self.man = os.path.join(self.tmp, "media.json")
        with open(self.man, "w", encoding="utf-8") as f:
            json.dump({"schema": 1, "ref": "media", "files": files, "clips": [
                {"id": "q1", "stage": "welcome", "title": {"ru": "Что такое Kaskad", "en": "What Kaskad is"}},
                {"id": "q8", "stage": "done", "modes": ["node"], "title": {"ru": "Первое", "en": "First"}}]}, f)
        self.old = B.MANIFEST
        B.MANIFEST = self.man

    def tearDown(self):
        B.MANIFEST = self.old
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_copied_and_listed(self):
        app = os.path.join(self.tmp, "app")
        stages, total = B.copy_media(app, self.media)
        self.assertEqual(total, sum(len(("%s-%s" % x).encode()) for x in
                                    (("q1", "hevc"), ("q1", "h264"), ("q1", "poster"), ("q8", "h264"))))
        q1 = stages["welcome"][0]
        self.assertEqual((q1["id"], q1["lang"], q1["dur"], q1["modes"]), ("q1", "ru", 47, []))
        self.assertEqual([s["type"].split('"')[1].split(".")[0] for s in q1["sources"]], ["avc1", "hvc1"])
        self.assertTrue(q1["poster"].startswith("media/qs/q1-ru-poster-"))
        for s in q1["sources"] + [{"src": q1["poster"]}]:
            self.assertTrue(os.path.isfile(os.path.join(app, s["src"])), s)
        q8 = stages["done"][0]
        self.assertEqual((q8["modes"], q8["poster"], len(q8["sources"])), (["node"], None, 1))

    def test_a_changed_clip_fails(self):
        p = os.path.join(self.media, "qs", sorted(os.listdir(os.path.join(self.media, "qs")))[0])
        with open(p, "ab") as f:
            f.write(b"!")
        with self.assertRaises(SystemExit):
            with contextlib.redirect_stderr(io.StringIO()):
                B.copy_media(os.path.join(self.tmp, "app"), self.media)

    def test_a_clip_of_the_same_size_but_other_bytes_fails(self):
        p = os.path.join(self.media, "qs", sorted(os.listdir(os.path.join(self.media, "qs")))[0])
        with open(p, "r+b") as f:
            b0 = f.read(1)
            f.seek(0)
            f.write(b"#" if b0 != b"#" else b"%")
        with self.assertRaises(SystemExit):
            with contextlib.redirect_stderr(io.StringIO()):
                B.copy_media(os.path.join(self.tmp, "app"), self.media)


class Replay(unittest.TestCase):
    @unittest.skipUnless(shutil.which("qrencode"), "qrencode is not here")
    def test_generator_runs_on_this_installer(self):
        tmp = tempfile.mkdtemp(prefix="k3-demo-replay-")
        try:
            out = os.path.join(tmp, "r.json")
            r = subprocess.run(["python3", GEN, os.path.join(ROOT, "install.sh"), out], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            with open(out, encoding="utf-8") as f:
                doc = json.load(f)
            self.assertEqual(doc["version"], B.product_version())
            self.assertTrue(doc["ru"] and doc["en"])
            with open(os.path.join(ROOT, "tools", "demo", "install-replay.json"), encoding="utf-8") as f:
                self.assertEqual(doc, json.load(f), "regenerate the demo replay from install.sh")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    @unittest.skipUnless(shutil.which("qrencode"), "qrencode is not here")
    def test_partner_links_come_from_the_installer(self):
        """test_333_wizard_ux.test_no_second_copy: the hosting links live in product.py and install.sh only. The replay
        shows the installer's promo, so the generator reads K3_HOST_URL_* of install.sh (no copy of its own); an
        installer without them stops it."""
        with open(GEN, encoding="utf-8") as f:
            self.assertNotIn("vk.cc/", f.read())
        tmp = tempfile.mkdtemp(prefix="k3-demo-replay-")
        try:
            with open(os.path.join(ROOT, "install.sh"), encoding="utf-8") as f:
                src = f.read()
            providers = ("ADMINVPS", "CLOUDVPS", "AEZA")
            moved = src
            for provider in providers:
                moved, count = re.subn(r"^K3_HOST_URL_%s='[^']+'" % provider,
                                       "K3_HOST_URL_%s='https://example.com/%s'" % (provider, provider), moved, flags=re.M)
                self.assertEqual(count, 1)
            with open(os.path.join(tmp, "moved.sh"), "w", encoding="utf-8") as f:
                f.write(moved)
            out = os.path.join(tmp, "r.json")
            r = subprocess.run(["python3", GEN, os.path.join(tmp, "moved.sh"), out], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            with open(out, encoding="utf-8") as f:
                doc = json.load(f)
            for lang in ("ru", "en"):
                lines = [e.get("s", "") for e in doc[lang]]
                self.assertEqual([s for s in lines if " >>> " in s],
                                 ["{bold} >>> https://example.com/%s{/}" % p for p in providers])
                self.assertFalse([s for s in lines if "vk.cc/" in s])
            for provider in providers:
                with open(os.path.join(tmp, "none.sh"), "w", encoding="utf-8") as f:
                    f.write(re.sub(r"^K3_HOST_URL_%s=.*$" % provider, "", src, flags=re.M))
                r = subprocess.run(["python3", GEN, os.path.join(tmp, "none.sh"), os.path.join(tmp, "n.json")],
                                   capture_output=True, text=True)
                self.assertNotEqual(r.returncode, 0)
                self.assertIn("K3_HOST_URL_" + provider, r.stderr)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
