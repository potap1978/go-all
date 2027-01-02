"""Video hints of the quick setup (lib/kaskad/panel/media.py, 3.3.7.21) through the real panel server: only with the
session of the wizard and only under its secret path; a file is a key of the manifest and nothing else (no path);
Range/206 for seeking; a file that is not the one of the manifest (size, SHA-256) is refused and not kept; the limits
of the memory (4 clips / 32 MiB, 10 minutes, «Готово»); no key or no network — «not ready», no error; the request to
GitHub carries the key of the node to raw.githubusercontent.com only and nothing of it reaches an answer or the
journal. Injected manifests are memory-only. The official cache is bounded and verified. The tool of the publisher (tools/qs_media.py) reads real MP4 files."""

import hashlib
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
import urllib.error
from contextlib import redirect_stdout
from unittest import mock

from kaskad import cli, ghkey, paths, util
from kaskad.i18n import tr
from kaskad.gw import sys as gsys
from kaskad.panel import cli as pcli
from kaskad.panel import conf as pconf
from kaskad.panel import media
from kaskad.setup import model, product, web
from tests.setup.test_setup_web import PW, SetupWebCase

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
FIX = os.path.join(ROOT, "tests", "fixtures", "media")
TOOL = os.path.join(ROOT, "tools", "qs_media.py")
KEY = "ghp_" + "Zk3" * 12                            # a key of the right shape; never a real one

CLIPS = [{"id": "q1", "stage": "welcome", "title": {"ru": "Что такое Kaskad", "en": "What Kaskad is"}},
         {"id": "q2", "stage": "protocols", "title": {"ru": "Узел или пробросы", "en": "Protocol translator or forwards"}},
         {"id": "q3", "stage": "protocols", "title": {"ru": "Свой домен", "en": "Your own domain"}}]


def blob(n, seed=1):
    return bytes(bytearray((i * 31 + seed * 7) % 251 for i in range(n)))


def entry(cid, lang, codec, data, **over):
    ext = "jpg" if codec == "poster" else "mp4"
    f = {"id": cid, "lang": lang, "codec": codec, "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest(),
         "path": "qs/%s-%s-%s-%s.%s" % (cid, lang, codec, hashlib.sha256(data).hexdigest()[:12], ext)}
    if codec != "poster":
        f.update(duration=45.4, codecs="hvc1.1.6.L120.90, mp4a.40.2" if codec == "hevc" else "avc1.640029, mp4a.40.2")
    f.update(over)
    return f


def doc(files, clips=None, **over):
    d = {"schema": 1, "ref": "media", "clips": clips if clips is not None else [dict(c) for c in CLIPS], "files": files}
    d.update(over)
    return d


class Remote(object):
    """kaskad.panel.media._remote of the tests: GitHub as a dict of path -> bytes; ``fail`` — the reason it refuses
    with; every call is kept."""

    def __init__(self):
        self.files, self.calls, self.fail, self.gate = {}, [], None, None

    def __call__(self, f, ref, probe=False):
        self.calls.append((f.key, ref, probe))
        if self.gate is not None:
            self.gate.wait(10)
        if self.fail:
            raise media.MediaError(self.fail)
        if f.path not in self.files:
            raise media.MediaError("missing")
        return b"" if probe else bytearray(self.files[f.path])


class MediaCase(SetupWebCase):
    def setUp(self):
        super().setUp()
        self.clock = [5000.0]
        self.remote = Remote()
        for p in (mock.patch.object(media, "_remote", self.remote),
                  mock.patch.object(media, "_now", lambda: self.clock[0])):
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(media.use, None)
        self.tok = self.enter()[0]

    def install(self, *specs, **over):
        """The manifest of (id, lang, codec, bytes); GitHub holds the same bytes."""
        files = []
        for cid, lang, codec, data in specs:
            files.append(entry(cid, lang, codec, data))
            self.remote.files[files[-1]["path"]] = data
        media.use(media.parse(doc(files, **over)))
        return files

    def get(self, path="", cookie=True, method="GET", **headers):
        return self.scall(method, "/api/setup/media" + path, cookie=self.tok if cookie else None, headers=headers)

    def fetched(self):
        return [c for c in self.remote.calls if not c[2]]

    def streams(self):
        """The slots of the streams taken now. The server's thread gives a slot back in its ``finally`` — a moment
        after the client has read the last byte: that moment is waited for here (a thread to finish, not a result)."""
        end = time.monotonic() + 10
        while media._streams[0] and time.monotonic() < end:
            time.sleep(0.005)
        return media._streams[0]


class AccessTest(MediaCase):
    def test_only_with_the_session_of_the_wizard(self):
        self.install(("q1", "ru", "h264", blob(4000)))
        for path in ("?stage=welcome", "/q1-ru-h264"):
            r = self.get(path, cookie=False)
            self.assertEqual((r.status, r.json()["data"]["auth"]), (401, "required"), path)
            # a session of the panel is not one of the wizard
            r = self.scall("GET", "/api/setup/media" + path, headers={"Cookie": "kaskad_session=%s" % ("A" * 43)})
            self.assertEqual(r.status, 401, path)
        self.assertEqual(self.remote.calls, [])                               # nothing was asked of GitHub
        self.assertEqual(self.get("/q1-ru-h264").status, 200)

    def test_only_under_the_secret_path(self):
        self.install(("q1", "ru", "h264", blob(4000)))
        unknown = self.call("GET", "/nothing-here", tunnel=False)
        for p in ("/api/setup/media/q1-ru-h264", "/api/setup/media?stage=welcome",
                  "/setup-%s/api/setup/media/q1-ru-h264" % ("A" * 32)):
            r = self.call("GET", p, tunnel=False, headers={"Cookie": "%s=%s" % (web.COOKIE, self.tok)})
            self.assertEqual((r.status, r.body), (unknown.status, unknown.body), p)
            self.assertEqual(self.call("GET", p).status, 404, p)              # nor over the SSH tunnel (an admin)
        self.assertEqual(self.remote.calls, [])

    def test_expired_link_and_finished_wizard(self):
        self.install(("q1", "ru", "h264", blob(4000)))
        model.update(lambda d: d["link"].update(expires=int(time.time()) - 1))
        for path in ("?stage=welcome", "/q1-ru-h264"):
            self.assertEqual(self.get(path).status, 410, path)
        self.assertEqual(self.remote.calls, [])

    def test_a_key_of_the_manifest_and_nothing_else(self):
        self.install(("q1", "ru", "h264", blob(4000)))
        for bad in ("/q1-ru-hevc", "/q9-ru-h264", "/q1-en-h264", "/Q1-RU-H264", "/q1-ru-h264.mp4", "/q1-ru-h264/",
                    "/..%2F..%2Fetc%2Fpasswd", "/../../etc/passwd", "/q1-ru-h264/../q1-ru-h264", "/%71%31-ru-h264",
                    "/qs%2Fq1-ru-h264", "/q1-ru-h264%00", "/media.json", "/" + "a" * 200):
            r = self.get(bad)
            self.assertEqual(r.status, 404, bad)
        self.assertEqual(self.remote.calls, [])
        self.assertEqual(media.CACHE.stats(), {"clips": 0, "posters": 0, "bytes": 0})

    def test_post_is_not_a_way_in(self):
        self.install(("q1", "ru", "h264", blob(4000)))
        self.assertEqual(self.get("/q1-ru-h264", method="POST").status, 405)
        self.assertEqual(self.remote.calls, [])


ORIGINAL_REMOTE = media._remote


class ListTest(MediaCase):
    def test_the_language_of_the_page_and_the_order_of_the_sources(self):
        a, b, p = blob(3000, 1), blob(3100, 2), blob(500, 3)
        files = self.install(("q2", "ru", "h264", a), ("q2", "ru", "hevc", b), ("q2", "ru", "poster", p),
                             ("q3", "ru", "h264", blob(2000, 4)), ("q2", "en", "h264", blob(2100, 5)))
        ru = self.get("?stage=protocols", **{"X-Kaskad-Lang": "ru"}).json()
        self.assertEqual([(c["id"], c["title"], c["dur"], c["ready"]) for c in ru["clips"]],
                         [("q2", "Узел или пробросы", 45, True), ("q3", "Свой домен", 45, True)])
        q2 = ru["clips"][0]
        sha = dict((f["codec"], f["sha256"][:12]) for f in files if f["id"] == "q2" and f["lang"] == "ru")
        # H.264 first, HEVC after it — whatever the order of the manifest; addresses relative to the page
        self.assertEqual(q2["sources"], [
            {"src": "api/setup/media/q2-ru-h264?v=" + sha["h264"], "type": 'video/mp4; codecs="avc1.640029, mp4a.40.2"'},
            {"src": "api/setup/media/q2-ru-hevc?v=" + sha["hevc"], "type": 'video/mp4; codecs="hvc1.1.6.L120.90, mp4a.40.2"'}])
        self.assertEqual(q2["poster"], "api/setup/media/q2-ru-poster?v=" + sha["poster"])
        self.assertIsNone(ru["clips"][1]["poster"])
        # English: only the clips that have an English file — never the voice of another language
        en = self.get("?stage=protocols", **{"X-Kaskad-Lang": "en"}).json()
        self.assertEqual([(c["id"], c["title"]) for c in en["clips"]], [("q2", "Protocol translator or forwards")])
        self.assertEqual(self.get("?stage=welcome").json()["clips"], [])
        for bad in ("", "?stage=nope", "?stage=../x", "?stage="):
            self.assertEqual(self.get(bad).status, 400, bad)

    def test_ready_is_what_github_says_now_and_is_not_asked_every_time(self):
        self.install(("q2", "ru", "h264", blob(3000, 1)), ("q3", "ru", "h264", blob(2000, 2)),
                     ("q3", "ru", "poster", blob(400, 3)))
        ready = lambda: [c["ready"] for c in self.get("?stage=protocols").json()["clips"]]   # noqa: E731
        self.assertEqual(ready(), [True, True])
        # q2 — the first byte of the clip is asked, q3 — its poster is taken (the player shows it at once)
        self.assertEqual(self.remote.calls, [("q2-ru-h264", "media", True), ("q3-ru-poster", "media", False)])
        self.assertEqual(ready(), [True, True])
        self.assertEqual(len(self.remote.calls), 2)                           # believed for a while
        self.assertEqual(media.CACHE.stats()["clips"], 0)                     # asking is not downloading a clip

    def test_unpublished_preview_in_ram_is_verified_even_when_github_is_down(self):
        data = blob(4000)
        f = self.install(("q1", "ru", "h264", data))[0]
        with tempfile.TemporaryDirectory() as run, mock.patch.object(paths, "run_dir", return_value=run):
            dest = os.path.join(run, "media-preview", f["path"])
            os.makedirs(os.path.dirname(dest))
            with open(dest, "wb") as stream:
                stream.write(data)
            with mock.patch.object(media, "_down", return_value=True):
                self.assertTrue(media.listing("ru", "welcome")[0]["ready"])
                self.assertEqual(media.data("q1-ru-h264")[1], data)
                media.clear()
                with open(dest, "wb") as stream:
                    stream.write(blob(4000, 2))
                self.assertFalse(media.listing("ru", "welcome")[0]["ready"])
                with self.assertRaises(media.MediaError) as bad:
                    media.data("q1-ru-h264")
                self.assertEqual(bad.exception.reason, "sha")
                self.assertFalse(self.remote.calls)

    def test_installed_course_survives_loss_of_preview_and_rejects_symlinks(self):
        data = blob(4000)
        f = self.install(("q1", "ru", "h264", data))[0]
        with tempfile.TemporaryDirectory() as assets, mock.patch.object(paths, "assets_dir", return_value=os.path.realpath(assets)), \
                mock.patch.object(media, "_down", return_value=True):
            dest = os.path.join(assets, "media", f["path"])
            os.makedirs(os.path.dirname(dest))
            with open(dest, "wb") as stream:
                stream.write(data)
            self.assertTrue(media.listing("ru", "welcome")[0]["ready"])
            self.assertEqual(media.data("q1-ru-h264")[1], data)
            media.clear()
            os.rename(dest, dest + ".saved")
            os.symlink(dest + ".saved", dest)
            self.assertIsNone(media._preview(media.manifest().files["q1-ru-h264"]))
            os.unlink(dest)
            with open(dest, "wb") as stream:
                stream.write(blob(4000, 2))
            self.assertFalse(media.listing("ru", "welcome")[0]["ready"])
            self.assertFalse(self.remote.calls)

    def test_verified_lesson_offline_without_hevc_or_poster_and_damaged_cache(self):
        data = blob(4000)
        self.install(("q1", "ru", "h264", data), ("q1", "ru", "hevc", blob(2000, 2)))
        media.manifest().persist = True
        self.assertTrue(paths.root())
        f, _ = media.data("q1-ru-h264")
        h, _ = media.data("q1-ru-hevc")
        self.assertIsNone(media.media_cache.locate(h))
        media.clear()
        with mock.patch.object(media, "_down", return_value=True):
            self.assertTrue(media.listing("ru", "welcome")[0]["ready"])
            self.assertEqual(media.data(f.key)[1], data)
        media.clear()
        with open(media.media_cache.locate(f), "wb") as out:
            out.write(blob(4000, 5))
        self.assertEqual(media.data(f.key)[1], data)
        self.assertEqual([r[0] for r in self.remote.calls], [f.key, h.key, f.key])

    def test_disk_cache_is_bounded_and_optional(self):
        self.assertTrue(paths.root())
        self.install(("q1", "ru", "h264", blob(3000)), ("q2", "ru", "h264", blob(3000, 2)))
        media.manifest().persist = True
        with mock.patch.object(media.media_cache, "LIMIT", 5000):
            a, _ = media.data("q1-ru-h264")
            b, _ = media.data("q2-ru-h264")
        self.assertIsNone(media.media_cache.locate(a))
        self.assertTrue(media.media_cache.locate(b))
        media.clear()
        with mock.patch.object(media.media_cache, "RESERVE", 2**60):
            self.assertEqual(media.data(a.key)[1], blob(3000))
        self.assertIsNone(media.media_cache.locate(a))

    def test_revoked_key_falls_back_but_integrity_failure_never_does(self):
        self.install(("q1", "ru", "h264", blob(4000)))
        f = media.manifest().files["q1-ru-h264"]
        with mock.patch.object(ghkey, "current", return_value=("first", "a")), \
                mock.patch.object(ghkey, "ordered_candidates", return_value=[("first", "a"), ("second", "b")]), \
                mock.patch.object(media, "_fetch_file", side_effect=[media.MediaError("bad"), b"ok"]) as get:
            self.assertEqual(ORIGINAL_REMOTE(f, "media"), b"ok")
            self.assertEqual([c.args[-1] for c in get.call_args_list], ["first", "second"])
            get.reset_mock()
            get.side_effect = media.MediaError("sha")
            with self.assertRaises(media.MediaError):
                ORIGINAL_REMOTE(f, "media")
            self.assertEqual(get.call_count, 1)

    def test_no_network_no_button_no_error(self):
        self.install(("q2", "ru", "h264", blob(3000, 1)), ("q3", "ru", "h264", blob(2000, 2)))
        self.remote.fail = "net"
        r = self.get("?stage=protocols")
        self.assertEqual((r.status, [c["ready"] for c in r.json()["clips"]]), (200, [False, False]))
        self.assertEqual(len(self.remote.calls), 1)                           # the network is down: the second is not tried
        self.get("?stage=protocols")
        self.assertEqual(len(self.remote.calls), 1)                           # nor again at once
        self.remote.fail = None
        self.clock[0] += media.PROBE_NO_S + 1
        self.assertEqual([c["ready"] for c in self.get("?stage=protocols").json()["clips"]], [True, True])

    def test_no_key_yet_is_asked_again_at_once(self):
        self.install(("q2", "ru", "h264", blob(3000, 1)))
        self.remote.fail = "nokey"
        self.assertEqual([c["ready"] for c in self.get("?stage=protocols").json()["clips"]], [False])
        self.remote.fail = None                                               # the key came (the stage asks for it)
        self.assertEqual([c["ready"] for c in self.get("?stage=protocols").json()["clips"]], [True])

    def test_a_clip_of_one_rail_only_on_a_shared_stage(self):
        # «Готово» is on both rails: «Первое подключение» is the one of the node (the classic Kaskad checks a forward)
        clips = [dict(CLIPS[0]), {"id": "q7", "stage": "done", "title": {"ru": "Для всех", "en": "For everyone"}},
                 {"id": "q8", "stage": "done", "modes": ["node"], "title": {"ru": "Первое подключение", "en": "First connection"}}]
        self.install(("q7", "ru", "h264", blob(2000, 1)), ("q8", "ru", "h264", blob(2100, 2)), clips=clips)
        ids = lambda q="": [c["id"] for c in self.get("?stage=done" + q).json()["clips"]]       # noqa: E731
        self.assertEqual((model.mode(model.load()), ids()), ("node", ["q7", "q8"]))
        model.update(lambda d: d.update(mode="classic"))
        self.assertEqual(ids(), ["q7"])
        self.assertEqual(ids("&mode=node"), ["q7"])                          # the mode of the saved state, not of the request
        model.update(lambda d: d.update(mode="node"))
        self.assertEqual(ids(), ["q7", "q8"])
        self.assertEqual([c["id"] for c in media.listing("ru", "done", check=False)], ["q7", "q8"])   # the tools: no filter

    # where the clips of the payload stand (owner 13–14.11): Q1 «Вход», Q2 and Q3 «Режим и протоколы», Q4 «Домен и
    # сайт» (both rails), Q5 «Пробросы», Q6 «Выходы», Q7 «Дополнительно», Q8 «Готово» of the node.
    PAYLOAD = [("q1", "welcome", ()), ("q2", "protocols", ()), ("q3", "protocols", ()), ("q4", "domain", ()),
               ("q5", "forward", ()), ("q6", "exits", ()), ("q7", "extras", ()), ("q8", "done", ("node",))]

    TOPICS = (
        "mcp webhooks summary health events check history forwards "
        "inbounds people people-groups templates keys default exitlist groups "
        "internal profile blocking rules trace map gateway addresses "
        "site monitor time storage bot notifications api backup "
        "github look access about chatgpt limits device lists "
        "migrate xray themes assistant nodes dns restore share partners "
    ).split()
    SETTINGS = [("q%d" % i, stage, ()) for i, stage in enumerate(TOPICS, 9)]

    def test_the_q4_title_is_the_headline_of_its_poster(self):
        # review 3.3.7.22 F3: the plaque says what the poster says («Свой домен — A-запись и сертификат»), not
        # «Домен на AdminVPS»; RU with the non-breaking hyphen U+2011 (the word does not break at 390 px)
        q4 = [c for c in media.load().clips if c.id == "q4"][0]
        self.assertEqual(q4.title, {"ru": "Свой домен: A‑запись и сертификат", "en": "Your domain: A record and certificate"})

    def test_the_manifest_of_the_payload(self):
        m = media.load()
        self.assertEqual([(c.id, c.stage, c.modes) for c in m.clips], self.PAYLOAD + self.SETTINGS)
        self.assertEqual(m.ref, "media")
        with open(media.MANIFEST, encoding="utf-8") as f:
            raw = json.load(f)
        self.assertEqual(sorted(raw), ["clips", "files", "ref", "schema"])
        for c in m.clips:
            if (c.id, c.stage, c.modes) in self.SETTINGS:
                self.assertNotIn(c.stage, product.STAGES)
            else:
                self.assertIn(c.stage, product.STAGES)
                self.assertLessEqual(set(c.modes), set(product.RAIL), c.id)
                # the clip is seen somewhere: its stage is on the rail of a mode it is for («Вход» is before every rail)
                self.assertTrue(c.stage == "welcome" or any(c.stage in product.RAIL[x] for x in c.modes or product.RAIL), c.id)
            self.assertRegex(c.title["ru"], "[А-Яа-яЁё]")
            self.assertIsNone(re.search("[А-Яа-яЁё]", c.title["en"]), c.id)
            for lang in media.LANGS:                                          # both languages: HEVC, H.264 and a poster
                got = dict((f.codec, f) for f in m.files.values() if f.id == c.id and f.lang == lang)
                self.assertEqual(sorted(got), ["h264", "hevc", "poster"], (c.id, lang))
                self.assertAlmostEqual(got["hevc"].duration, got["h264"].duration, delta=0.1, msg=(c.id, lang))
                # The setup videos teach an entire stage. Panel clips address one action.
                minimum = 20 if c.stage in product.STAGES else 7
                self.assertTrue(minimum <= got["h264"].duration <= 120, (c.id, lang))
                if c.stage not in product.STAGES:
                    for codec in ("h264", "hevc"):
                        self.assertIn("mp4a", got[codec].codecs, (c.id, lang, codec))
        media.use(None)
        for md in sorted(product.RAIL):                                       # the route: in each mode, each stage —
            model.update(lambda d, md=md: d.update(mode=md))                  # exactly the clips of the manifest for it
            for st in product.STAGES:
                got = [x["id"] for x in self.get("?stage=" + st).json()["clips"]]
                self.assertEqual(got, [c.id for c in m.clips if c.stage == st and (not c.modes or md in c.modes)], (md, st))


class FileTest(MediaCase):
    def setUp(self):
        super().setUp()
        self.data, self.jpg = blob(200000, 9), blob(900, 2)
        self.files = self.install(("q1", "ru", "h264", self.data), ("q1", "ru", "poster", self.jpg))
        self.etag = '"%s"' % self.files[0]["sha256"][:32]

    def test_the_whole_file(self):
        r = self.get("/q1-ru-h264?v=whatever")
        self.assertEqual((r.status, r.body), (200, self.data))
        h = r.headers
        self.assertEqual((h["content-type"], h["accept-ranges"], h["content-length"], h["etag"]),
                         ("video/mp4", "bytes", str(len(self.data)), self.etag))
        self.assertEqual(h["cache-control"], "private, max-age=86400")
        self.assertEqual(h["x-content-type-options"], "nosniff")
        self.assertIn("default-src 'self'", h["content-security-policy"])     # the CSP of the panel as it was
        self.assertNotIn("media-src", h["content-security-policy"])
        p = self.get("/q1-ru-poster")
        self.assertEqual((p.status, p.headers["content-type"], p.body), (200, "image/jpeg", self.jpg))
        self.get("/q1-ru-h264")
        self.assertEqual(len(self.fetched()), 2)                              # each file came from GitHub once

    def test_ranges(self):
        n = len(self.data)
        for rng, first, last in (("bytes=0-99", 0, 99), ("bytes=100-", 100, n - 1), ("bytes=-50", n - 50, n - 1),
                                 ("bytes=0-0", 0, 0), ("bytes=%d-" % (n - 1), n - 1, n - 1),
                                 ("bytes=65000-%d" % (n + 500), 65000, n - 1), ("bytes=-%d" % (n * 2), 0, n - 1),
                                 (" bytes=5-9 ", 5, 9)):
            r = self.get("/q1-ru-h264", Range=rng)
            self.assertEqual(r.status, 206, rng)
            self.assertEqual(r.headers["content-range"], "bytes %d-%d/%d" % (first, last, n), rng)
            self.assertEqual(r.body, self.data[first:last + 1], rng)
            self.assertEqual(r.headers["content-length"], str(last - first + 1), rng)
        for rng in ("bytes=%d-" % n, "bytes=%d-%d" % (n + 5, n + 9), "bytes=-0"):
            r = self.get("/q1-ru-h264", Range=rng)
            self.assertEqual((r.status, r.headers["content-range"], r.body), (416, "bytes */%d" % n, b""), rng)
        # not a single range of bytes — the whole file (RFC 9110 §14.2)
        for rng in ("bytes=0-1,5-6", "bytes=9-5", "items=0-5", "bytes=a-b", "bytes=-", "bytes=1-2-3", "0-5",
                    "bytes=" + "9" * 40 + "-"):
            r = self.get("/q1-ru-h264", Range=rng)
            self.assertEqual((r.status, len(r.body), r.headers.get("content-range")), (200, n, None), rng)
        self.assertEqual(len(self.fetched()), 1)
        self.assertEqual(self.streams(), 0)

    def test_if_range_head_and_304(self):
        n = len(self.data)
        r = self.get("/q1-ru-h264", **{"Range": "bytes=0-9", "If-Range": self.etag})
        self.assertEqual((r.status, r.body), (206, self.data[:10]))
        r = self.get("/q1-ru-h264", **{"Range": "bytes=0-9", "If-Range": '"another-file"'})
        self.assertEqual((r.status, len(r.body)), (200, n))                   # a part of another file is useless
        r = self.get("/q1-ru-h264", method="HEAD")
        self.assertEqual((r.status, r.body, r.headers["content-length"]), (200, b"", str(n)))
        r = self.get("/q1-ru-h264", method="HEAD", Range="bytes=10-19")
        self.assertEqual((r.status, r.body, r.headers["content-range"]), (206, b"", "bytes 10-19/%d" % n))
        r = self.get("/q1-ru-h264", **{"If-None-Match": self.etag})
        self.assertEqual((r.status, r.body), (304, b""))
        self.assertEqual(self.get("/q1-ru-h264", cookie=False, **{"If-None-Match": self.etag}).status, 401)
        self.assertEqual(self.streams(), 0)

    def test_another_file_is_refused_and_not_kept(self):
        path = self.files[0]["path"]
        for name, wrong in (("sha", blob(len(self.data), 77)), ("size", self.data + b"x"), ("size", self.data[:-1]),
                            ("size", b"")):
            self.remote.files[path] = wrong
            r = self.get("/q1-ru-h264")
            self.assertEqual((r.status, r.json()["data"]["reason"]), (502, name), name)
            self.assertNotIn(b"video", r.headers["content-type"].encode())
            self.assertEqual(media.CACHE.stats()["clips"], 0)
            self.clock[0] += media.FAIL_S + 1
        self.remote.files[path] = self.data                                    # the file of the manifest again
        self.assertEqual(self.get("/q1-ru-h264").body, self.data)

    def test_github_does_not_answer(self):
        for reason in ("net", "missing", "bad", "nokey"):
            self.remote.fail = reason
            r = self.get("/q1-ru-h264", Range="bytes=0-9")
            self.assertEqual((r.status, r.json()["ok"], r.json()["data"]["reason"]), (502, False, reason))
            self.clock[0] += (media.PROBE_NO_S if reason == "net" else media.FAIL_S) + 1   # «net» holds every file
        # a player asks in a row: a download that has just failed is not started again at once
        self.remote.fail = "net"
        n = len(self.remote.calls)
        self.get("/q1-ru-h264")
        self.get("/q1-ru-h264")
        self.assertEqual(len(self.remote.calls), n + 1)
        self.remote.fail = "nokey"                                             # no key is no failure to remember
        self.clock[0] += media.PROBE_NO_S + 1
        self.get("/q1-ru-h264")
        self.remote.fail = None
        self.assertEqual(self.get("/q1-ru-h264").status, 200)

    def test_too_many_at_a_time(self):
        self.get("/q1-ru-h264")
        self.assertEqual(self.streams(), 0)                                    # nobody gives a slot back into the patch
        with mock.patch.object(media, "_streams", [media.STREAMS]):
            r = self.get("/q1-ru-h264")
            self.assertEqual((r.status, r.json()["data"]["reason"], r.headers["retry-after"]), (503, "busy", "2"))
        self.assertEqual(self.get("/q1-ru-h264").status, 200)

    def test_one_download_for_requests_side_by_side(self):
        self.remote.gate = threading.Event()
        got = []
        ts = [threading.Thread(target=lambda: got.append(self.get("/q1-ru-h264", Range="bytes=0-9").status)) for _ in range(4)]
        for t in ts:
            t.start()
        deadline = time.time() + 5
        while not self.remote.calls and time.time() < deadline:
            time.sleep(0.01)
        self.remote.gate.set()
        for t in ts:
            t.join(15)
        self.assertEqual(got, [206] * 4)
        self.assertEqual(len(self.fetched()), 1)

    def test_injected_manifest_never_writes_to_disk(self):
        with mock.patch.object(media, "open", create=True) as opened:
            self.assertEqual(self.get("/q1-ru-h264").status, 200)
            self.assertEqual(self.get("?stage=welcome").status, 200)
        opened.assert_not_called()
        self.assertFalse(os.path.lexists(paths.P("/var/cache/kaskad-media")))
        seen = [os.path.join(d, n) for d, _, names in os.walk(paths.P("/")) for n in names
                if n.endswith((".mp4", ".jpg", ".webp"))]
        self.assertEqual(seen, [])


class MemoryTest(MediaCase):
    def clips(self, n, size=1000):
        ids = ["c%d" % i for i in range(n)]
        specs = [(i, "ru", "h264", blob(size, k + 1)) for k, i in enumerate(ids)]
        self.install(*specs, clips=[{"id": i, "stage": "welcome", "title": {"ru": "А", "en": "A"}} for i in ids])
        return ["%s-ru-h264" % i for i in ids]

    def held(self):
        return list(media.CACHE.items)

    def test_four_clips_at_most_the_least_recent_goes(self):
        keys = self.clips(6)
        for k in keys[:4]:
            media.data(k)
        self.assertEqual(self.held(), keys[:4])
        media.data(keys[0])                                                   # used again: the oldest is now c1
        media.data(keys[4])
        self.assertEqual(self.held(), [keys[2], keys[3], keys[0], keys[4]])
        media.data(keys[5])
        self.assertEqual(media.CACHE.stats()["clips"], media.CACHE_CLIPS)
        self.assertEqual(len(self.fetched()), 6)
        media.data(keys[1])                                                   # it left the memory: GitHub again
        self.assertEqual(len(self.fetched()), 7)

    def test_bytes_at_most(self):
        keys = self.clips(3, size=100000)
        with mock.patch.object(media, "CACHE_BYTES", 250000):
            for k in keys:
                media.data(k)
            self.assertEqual(self.held(), keys[1:])
            self.assertLessEqual(media.CACHE.stats()["bytes"], 250000)
        self.assertEqual((media.CACHE_CLIPS, media.CACHE_BYTES, media.IDLE_S), (4, 32 * 1024 * 1024, 600))
        self.assertLessEqual(media.MAX_FILE, media.CACHE_BYTES // 2)

    def test_ten_minutes_without_a_request(self):
        keys = self.clips(2)
        media.data(keys[0])
        self.clock[0] += 400
        media.data(keys[1])
        self.assertIsNotNone(media.CACHE.timer)                               # the memory is given back by itself
        self.clock[0] += 250                                                  # 650 s for the first, 250 s for the second
        media.CACHE.purge()
        self.assertEqual(self.held(), [keys[1]])
        self.clock[0] += 300
        media.data(keys[1])                                                   # asked again: its ten minutes start anew
        self.clock[0] += 500
        media.CACHE.purge()
        self.assertEqual(self.held(), [keys[1]])
        self.clock[0] += 200
        self.assertIsNone(media.CACHE.get(keys[1]))                           # late even without the timer
        media.CACHE.purge()
        self.assertEqual((self.held(), media.CACHE.timer), ([], None))

    def test_the_wizard_finished(self):
        keys = self.clips(2)
        media.data(keys[0])
        r = self.scall("POST", "/api/setup/step/password", {"password": PW}, cookie=self.tok)
        new, _ = self.setup_cookie(r)
        self.assertEqual(media.CACHE.stats()["clips"], 1)
        self.assertEqual(self.scall("POST", "/api/setup/finish", {}, cookie=new).status, 200)
        self.assertEqual((media.CACHE.stats(), media.CACHE.timer), ({"clips": 0, "posters": 0, "bytes": 0}, None))
        self.assertEqual(self.scall("GET", "/api/setup/media/" + keys[0], cookie=new).status, 404)   # no wizard — no route


class FakeLibc(object):
    """glibc of the tests: what mallopt and malloc_trim were asked."""

    def __init__(self):
        self.opts, self.trims = [], []

    def mallopt(self, param, value):
        self.opts.append((param, value))
        return 1

    def malloc_trim(self, pad):
        self.trims.append(pad)
        return 1


class GiveBackTest(MediaCase):
    """T-release-33721 F-mem and F-obs: the memory of the clips goes back to the system when they leave it (glibc:
    mallopt before the first download, malloc_trim on every drop), and every drop is the «media» of the panel's
    status.json / ``kaskadctl setup status --json`` and, when something was kept, a line of the journal."""

    clips = MemoryTest.clips

    def setUp(self):
        super().setUp()
        self.lib = FakeLibc()
        for p in (mock.patch.object(media, "_libc", [self.lib]), mock.patch.object(media, "_tuned", [False]),
                  mock.patch.object(media, "_last_drop", [None])):
            p.start()
            self.addCleanup(p.stop)

    def journal(self):
        try:
            with open(paths.log(), encoding="utf-8") as f:
                return [ln[ln.index("MEDIA:"):] for ln in f.read().splitlines() if "MEDIA:" in ln]   # no time stamp
        except OSError:
            return []

    def said(self, key, **kw):
        with util.journal_lang():
            return tr(key, **kw)

    def test_idle_then_finish(self):
        keys = self.clips(3, size=1000)
        self.assertEqual((self.journal(), self.lib.trims, self.lib.opts), ([], [], []))   # another manifest: quiet
        media.data(keys[0])
        media.data(keys[1])
        self.assertEqual(self.lib.opts, [(media.M_MMAP_THRESHOLD, media.MMAP_AT)])        # once, before the first
        self.assertEqual((media.M_MMAP_THRESHOLD, media.MMAP_AT), (-3, 1024 * 1024))
        self.assertEqual(pconf.read_status()["media"], {"clips": 2, "posters": 0, "bytes": 2000, "dropped": None})
        self.clock[0] += 400
        media.data(keys[2])
        self.clock[0] += 250
        media.CACHE.purge()                                                   # the timer: two clips are 650 s old
        self.assertEqual(self.journal()[-1:], [self.said("journal.media.dropped_idle", clips=2, posters=0, mb="0.0",
                                                         left=1, min=10)])
        self.assertEqual(self.lib.trims, [0])
        st = media.status()
        self.assertEqual((st["clips"], st["bytes"], st["dropped"]["why"], st["dropped"]["clips"],
                          st["dropped"]["bytes"]), (1, 1000, "idle", 2, 2000))
        self.assertEqual(pconf.read_status()["media"], st)                    # the panel said it at once
        media.CACHE.purge()                                                   # nothing old: no line, no trim
        self.assertEqual((len(self.journal()), self.lib.trims), (1, [0]))
        r = self.scall("POST", "/api/setup/step/password", {"password": PW}, cookie=self.tok)
        new, _ = self.setup_cookie(r)
        self.assertEqual(self.scall("POST", "/api/setup/finish", {}, cookie=new).status, 200)
        self.assertEqual(self.journal()[-1:], [self.said("journal.media.dropped_finish", clips=1, posters=0,
                                                         mb="0.0")])
        self.assertEqual(self.lib.trims, [0, 0])
        st = pconf.read_status()["media"]
        self.assertEqual((st["clips"], st["bytes"], st["dropped"]["why"], st["dropped"]["clips"]), (0, 0, "finish", 1))
        self.assertEqual(self.status_media(True), st)
        self.assertEqual(len(self.lib.opts), 1)

    def status_media(self, active, unit=True):
        """«media» of ``kaskadctl setup status --json`` with the unit of the panel there (or not) and active (or not)."""
        path = gsys.unit_path(pcli.UNIT)
        if unit:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8") as f:
                f.write("[Unit]\n")
        elif os.path.exists(path):
            os.remove(path)
        out = io.StringIO()
        with mock.patch.object(pcli, "_active", return_value=active) as asked, redirect_stdout(out):
            self.assertEqual(cli.main(["setup", "status", "--json"]), 0)
        self.assertEqual(asked.call_count, 1 if unit else 0)
        return json.loads(out.getvalue())["media"]

    def test_a_stopped_panel_says_no_media(self):
        # review of 789797ff, item 5: status.json of a stopped panel stays on the disk — not the memory of anybody now
        p = subprocess.Popen([sys.executable, "-c", "pass"])
        p.wait()                                                              # its pid is dead now
        kept = {"clips": 3, "posters": 1, "bytes": 9000, "dropped": None}
        pconf.write_status(dict(pconf.read_status() or {}, pid=p.pid, media=kept))
        self.assertIsNone(self.status_media(False))                           # the unit is not active
        self.assertIsNone(self.status_media(True, unit=False))                # no unit at all
        self.assertEqual(self.status_media(True), kept)                       # running: what it said

    def test_a_finish_with_nothing_kept_is_recorded_without_a_line(self):
        # review of 789797ff, item 7: no «0 clips, 0 posters, 0.0 MB» line in the journal; the record and the trim stay
        r = self.scall("POST", "/api/setup/step/password", {"password": PW}, cookie=self.tok)
        new, _ = self.setup_cookie(r)
        self.assertEqual(self.scall("POST", "/api/setup/finish", {}, cookie=new).status, 200)
        self.assertEqual(self.journal(), [])
        st = media.status()
        self.assertEqual((st["dropped"]["why"], st["dropped"]["clips"], st["dropped"]["posters"], st["dropped"]["bytes"]),
                         ("finish", 0, 0, 0))
        self.assertEqual(pconf.read_status()["media"], st)
        self.assertEqual((self.lib.trims, self.lib.opts), ([0], []))          # no download, nothing tuned

    def test_no_glibc_nothing_fails(self):
        media._libc[:] = []
        with mock.patch.object(media.os, "confstr", side_effect=ValueError("unrecognized configuration name")):
            self.assertIsNone(media._glibc())
        media._libc[:] = []
        with mock.patch.object(media.os, "confstr", return_value="glibc 2.36"), \
                mock.patch("ctypes.CDLL", side_effect=OSError("libc.so.6: cannot open")):
            self.assertIsNone(media._glibc())
        keys = self.clips(1)
        self.assertEqual(media.data(keys[0])[1], self.remote.files[media.manifest().files[keys[0]].path])
        media.clear("finish")
        self.assertEqual(media.status()["dropped"]["why"], "finish")
        broken = mock.Mock(mallopt=mock.Mock(side_effect=OSError), malloc_trim=mock.Mock(side_effect=OSError))
        media._libc[:], media._tuned[0] = [broken], False
        media.data(keys[0])
        media.clear("finish")                                                 # a libc that fails: the video goes on
        self.assertEqual((broken.mallopt.call_count, broken.malloc_trim.call_count), (1, 1))

    def test_the_real_libc_of_this_machine(self):
        media._libc[:] = []
        lib = media._glibc()                                                  # never raises, whatever the system
        if sys.platform.startswith("linux") and (os.confstr("CS_GNU_LIBC_VERSION") or "").startswith("glibc"):
            self.assertIsNotNone(lib)
            self.assertIn(lib.malloc_trim(0), (0, 1))
        else:
            self.assertIsNone(lib)
        media._trim()


def _glibc_here():
    try:
        return sys.platform.startswith("linux") and (os.confstr("CS_GNU_LIBC_VERSION") or "").startswith("glibc")
    except (ValueError, OSError):
        return False


# F-mem harness: the real data()/clear() of kaskad.panel.media with GitHub replaced by a function that allocates a
# fresh buffer of the size of the file (as _remote does), 12 files of 2.6–5.1 MB (the clips of the stand) asked in 6
# rounds of 12 threads side by side (the parallel stress of T-release-33721 §2.4) and 2 rounds one after another;
# prints {"base", "peak", "after"} — VmRSS in MiB before the first download, after the rounds, after clear("finish").
# argv: <lib> <1 — as released | 0 — the release of before (no mallopt, no malloc_trim)>.
RSS_HARNESS = r"""
import hashlib, json, os, subprocess, sys, threading
sys.path.insert(0, sys.argv[1])
from kaskad import util
from kaskad.panel import media
util.log_tr = lambda *a, **k: None
if sys.argv[2] != "1":
    media._libc[:] = [None]

def rss():
    try:
        with open("/proc/self/status") as f:
            for ln in f:
                if ln.startswith("VmRSS:"):
                    return int(ln.split()[1]) // 1024
    except OSError:
        return int(subprocess.check_output(["ps", "-o", "rss=", "-p", str(os.getpid())]).strip()) // 1024

github, files = {}, []
for i in range(12):
    n = 2600000 + i * 230000
    b = (hashlib.sha256(str(i).encode()).digest() * (n // 32 + 1))[:n]
    path = "qs/c%d-ru-h264-%s.mp4" % (i, hashlib.sha256(b).hexdigest()[:12])
    github[path] = b
    files.append({"id": "c%d" % i, "lang": "ru", "codec": "h264", "path": path, "bytes": n,
                  "sha256": hashlib.sha256(b).hexdigest(), "duration": 45.0, "codecs": "avc1.640029, mp4a.40.2"})
media.use(media.parse({"schema": 1, "ref": "media", "files": files,
                       "clips": [{"id": "c%d" % i, "stage": "welcome", "title": {"ru": "A", "en": "A"}} for i in range(12)]}))
media._remote = lambda f, ref, probe=False: bytearray(github[f.path])
keys = ["c%d-ru-h264" % i for i in range(12)]
base = rss()

def ask(k):
    f, buf = media.data(k)
    hashlib.sha256(memoryview(buf)[:65536]).digest()

for r in range(8):
    if r < 6:
        ts = [threading.Thread(target=ask, args=(k,)) for k in (keys[r % 3:] + keys[:r % 3])]
        for t in ts:
            t.start()
        for t in ts:
            t.join()
    else:
        for k in keys:
            ask(k)
peak = rss()
media.clear("finish")
print(json.dumps({"base": base, "peak": peak, "after": rss()}))
"""


@unittest.skipUnless(_glibc_here(), "нужен Linux с glibc (на нём и была утечка)")
class GiveBackRssTest(unittest.TestCase):
    """F-mem measured: after the clips leave, VmRSS of the process is back near where it was before the first one."""

    def run_harness(self, tuned):
        lib = os.path.join(ROOT, "lib")
        root = tempfile.TemporaryDirectory(prefix="k3-rss-")
        self.addCleanup(root.cleanup)
        p = subprocess.run([sys.executable, "-c", RSS_HARNESS, lib, "1" if tuned else "0"], stdout=subprocess.PIPE,
                           stderr=subprocess.PIPE, universal_newlines=True, timeout=300,
                           env=dict(os.environ, KASKAD_ROOT=root.name))
        self.assertEqual(p.returncode, 0, p.stderr[-2000:])
        return json.loads(p.stdout.strip().splitlines()[-1])

    def test_rss_back_near_the_start(self):
        got = self.run_harness(True)
        before = self.run_harness(False)
        print("F-mem RSS MiB: as released %s, the release of before %s" % (got, before), file=sys.stderr)
        kept, kept_before = got["after"] - got["base"], before["after"] - before["base"]
        self.assertLessEqual(kept, 12, got)                                   # was +190 MB on the stand
        self.assertGreater(kept_before, kept, (before, got))                  # the harness does show the leak


class NetDownTest(MediaCase):
    """F-502 (T-release-33721): GitHub has just not answered — the next file (the H.264 source of the same clip right
    after the HEVC one) is refused at once, not after another CONNECT_S of «Загружаем видео…»."""

    def setUp(self):
        super().setUp()
        self.hevc, self.h264, self.jpg = blob(3000, 3), blob(2000, 4), blob(500, 5)
        self.install(("q1", "ru", "hevc", self.hevc), ("q1", "ru", "h264", self.h264), ("q1", "ru", "poster", self.jpg))

    def test_the_next_source_is_refused_at_once(self):
        self.remote.fail = "net"
        r = self.get("/q1-ru-hevc")
        self.assertEqual((r.status, r.json()["data"]["reason"]), (502, "net"))
        n = len(self.remote.calls)
        r = self.get("/q1-ru-h264")
        self.assertEqual((r.status, r.json()["data"]["reason"]), (502, "net"))
        self.assertEqual(len(self.remote.calls), n)                           # GitHub was not asked again
        self.remote.fail = None
        self.clock[0] += media.PROBE_NO_S - 1
        self.assertEqual(self.get("/q1-ru-h264").status, 502)                 # still believed down
        self.assertEqual(len(self.remote.calls), n)
        self.clock[0] += 2
        self.assertEqual(self.get("/q1-ru-h264").body, self.h264)            # the network may come back
        self.assertEqual(media._net_down[0], 0.0)
        self.remote.fail = "net"                                              # down again: what is kept is still given
        self.clock[0] += media.FAIL_S + 1
        self.assertEqual(self.get("/q1-ru-hevc").status, 502)
        self.assertEqual(self.get("/q1-ru-h264").body, self.h264)

    def test_another_failure_holds_only_its_file(self):
        for reason in ("missing", "sha", "bad", "nokey"):
            self.remote.fail = reason
            n = len(self.remote.calls)
            self.get("/q1-ru-hevc")
            self.get("/q1-ru-h264")
            self.assertEqual(len(self.remote.calls), n + 2, reason)
            self.assertEqual(media._net_down[0], 0.0, reason)
            self.clock[0] += media.FAIL_S + 1

    def test_a_probe_that_found_github_down(self):
        self.remote.fail = "net"
        self.assertFalse(self.get("?stage=welcome").json()["clips"][0]["ready"])
        n = len(self.remote.calls)
        r = self.get("/q1-ru-h264")
        self.assertEqual((r.status, r.json()["data"]["reason"], len(self.remote.calls)), (502, "net", n))

    def test_down_no_turn_is_taken(self):
        # review of 789797ff, item 3: refused before a download slot is asked for, not after waiting for one
        class Slots(object):
            asked = []

            def acquire(self, timeout=None):
                Slots.asked.append(timeout)
                return True

            def release(self):
                pass

        media._net_down[0] = self.clock[0] + media.PROBE_NO_S
        with mock.patch.object(media, "_downloads", Slots()):
            with self.assertRaises(media.MediaError) as c:
                media.data("q1-ru-h264")
        self.assertEqual((c.exception.reason, Slots.asked, self.fetched()), ("net", [], []))

    def test_down_while_waiting_for_a_turn(self):
        clock = self.clock

        class Slots(object):
            released = 0

            def acquire(self, timeout=None):
                media._net_down[0] = clock[0] + media.PROBE_NO_S             # another download has just failed
                return True

            def release(self):
                Slots.released += 1

        with mock.patch.object(media, "_downloads", Slots()):
            with self.assertRaises(media.MediaError) as c:
                media.data("q1-ru-h264")
        self.assertEqual((c.exception.reason, Slots.released, self.fetched()), ("net", 1, []))


class ManifestTest(unittest.TestCase):
    def good(self):
        return doc([entry("q1", "ru", "h264", blob(100)), entry("q1", "ru", "poster", blob(50))])

    def test_good(self):
        m = media.parse(self.good())
        self.assertEqual(sorted(m.files), ["q1-ru-h264", "q1-ru-poster"])
        self.assertEqual((m.files["q1-ru-h264"].ctype, m.files["q1-ru-poster"].ctype), ("video/mp4", "image/jpeg"))
        self.assertEqual(m.clips[0].modes, ())                                # no «modes» — every mode of the wizard
        d = self.good()
        d["clips"][0]["modes"] = ["node", "classic"]
        self.assertEqual(media.parse(d).clips[0].modes, ("node", "classic"))

    def test_one_bad_line_no_manifest(self):
        def with_file(**over):
            d = self.good()
            d["files"][0].update(over)
            return d

        def with_clip(**over):
            d = self.good()
            d["clips"][0].update(over)
            return d

        bad = [with_file(path=p) for p in (
            "../x.mp4", "qs/../x.mp4", "/etc/x.mp4", "qs//x.mp4", "qs/x.mp4?y=1", "https://example.com/x.mp4", "//example.com/x.mp4",
            "qs\\x.mp4", "qs/x.MP4", "qs/x.exe", "qs/x", "qs/.x.mp4", "qs/x..mp4", "qs/%2e%2e/x.mp4", "qs/x.mp4\n", "qs/x y.mp4",
            "qs/x.jpg", "a/b/c/d/e/x.mp4", "", None, 5)]
        bad += [with_file(bytes=v) for v in (0, -1, media.MAX_FILE + 1, True, "100", 1.5, None)]
        bad += [with_file(sha256=v) for v in ("A" * 64, "a" * 63, "a" * 65, "g" * 64, None)]
        bad += [with_file(duration=v) for v in (0, -1, media.MAX_DURATION + 1, True, "45", float("nan"), float("inf"), None)]
        bad += [with_file(codecs=v) for v in ('avc1.640029"; x="', "avc1.640029,mp4a", "", None, "a, b, c, d", "x" * 90)]
        bad += [with_file(lang="de"), with_file(codec="vp9"), with_file(id="q9"), with_file(codec="poster")]
        bad += [with_clip(id=v) for v in ("Q1", "q-1", "", "q1" * 9, None)] + [with_clip(stage=v) for v in ("", "../x", "A", None)]
        bad += [with_clip(title=v) for v in ({"ru": "А"}, {"ru": "А", "en": ""}, {"ru": "А", "en": "x" * 81}, {"ru": "А\nБ", "en": "A"}, "A")]
        bad += [with_clip(modes=v) for v in ("node", [], ["node", "node"], ["Node"], ["node", 1], [None], [["node"]], ["a" * 17],
                                             ["../x"], ["a", "b", "c", "d", "e"], {"node": 1}, None)]
        bad += [doc([], schema=2), doc([], ref="../main"), doc([], ref="a/b"), doc([], ref=""), doc([], ref="a b"), doc("x"), doc([], clips={}),
                doc([entry("q1", "ru", "h264", blob(9))] * 2), doc([], clips=[CLIPS[0], CLIPS[0]]), [], None,
                doc([entry("q1", "ru", "poster", blob(9), path="qs/p.mp4")]),
                doc([entry("q1", "ru", "poster", blob(9), bytes=media.MAX_POSTER + 1)]),
                doc([], clips=[dict(CLIPS[0], id="c%d" % i) for i in range(media.MAX_CLIPS + 1)])]
        for i, d in enumerate(bad):
            with self.assertRaises(ValueError, msg="№ %d of the list" % i):
                media.parse(d)

    def test_a_broken_file_is_an_empty_manifest_and_a_line_of_the_journal(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "media.json")
            for raw in (b"{", b"\xff\xfe", json.dumps(doc([], schema=9)).encode(), b" " * (media.MANIFEST_MAX + 1)):
                with open(p, "wb") as f:
                    f.write(raw)
                with mock.patch.object(media.util, "log_tr") as said:
                    m = media.load(p)
                self.assertEqual((m.clips, m.files), ((), {}))
                self.assertEqual(said.call_args[0][0], "journal.media.manifest")
            with mock.patch.object(media.util, "log_tr") as said:
                self.assertEqual(media.load(os.path.join(d, "absent.json")).files, {})
            self.assertEqual(said.call_count, 1)


class FakeResponse(object):
    def __init__(self, body, length="auto", status=200):
        self.buf = io.BytesIO(body)
        self.headers = {} if length is None else {"Content-Length": str(len(body) if length == "auto" else length)}
        self.status = status

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def read(self, n=-1):
        return self.buf.read(n)

    def readinto(self, mv):
        return self.buf.readinto(mv)


class GithubTest(unittest.TestCase):
    """The real request (kaskad.panel.media._remote) against a GitHub of the test."""

    def setUp(self):
        self.data = blob(150000, 4)
        self.f = media.parse(doc([entry("q1", "ru", "h264", self.data)])).files["q1-ru-h264"]
        self.reqs = []
        self.answer = lambda req: FakeResponse(self.data)
        for p in (mock.patch.object(ghkey, "open_github", lambda req, timeout, connect_s=None: (self.reqs.append((req, timeout, connect_s)), self.answer(req))[1]),
                  mock.patch.object(ghkey, "current", lambda: (KEY, "config"))):
            p.start()
            self.addCleanup(p.stop)

    def why(self, **kw):
        with self.assertRaises(media.MediaError) as c:
            media._remote(self.f, "media", **kw)
        return c.exception.reason

    def test_the_request(self):
        got = media._remote(self.f, "media")
        self.assertEqual(bytes(got), self.data)
        req, timeout, connect_s = self.reqs[0]
        self.assertEqual(req.full_url, "https://raw.githubusercontent.com/%s/media/%s" % (ghkey.REPO, self.f.path))
        self.assertEqual(req.get_method(), "GET")
        self.assertEqual(dict(req.header_items()), {"Authorization": "token " + KEY, "User-agent": "kaskad"})
        self.assertEqual((timeout, connect_s), (media.FETCH_TIMEOUT, media.CONNECT_S))
        self.assertEqual(media._remote(self.f, "media", probe=True), b"")
        req, timeout, connect_s = self.reqs[1]
        self.assertEqual((req.get_header("Range"), timeout, connect_s), ("bytes=0-0", media.PROBE_TIMEOUT, media.CONNECT_S))

    def test_no_key_no_request(self):
        with mock.patch.object(ghkey, "current", lambda: ("", None)):
            self.assertEqual(self.why(), "nokey")
            self.assertEqual(self.why(probe=True), "nokey")
        self.assertEqual(self.reqs, [])

    def test_never_more_than_the_manifest_says(self):
        for body, length in ((self.data + b"tail", None), (self.data + b"tail", "auto"), (self.data[:-1], None),
                             (self.data, len(self.data) + 1), (b"", None)):
            self.answer = lambda req, body=body, length=length: FakeResponse(body, length)
            self.assertEqual(self.why(), "size", (len(body), length))
        big = FakeResponse(self.data + blob(4 * 1024 * 1024), None)
        self.answer = lambda req: big
        self.assertEqual(self.why(), "size")
        self.assertLessEqual(big.buf.tell(), len(self.data) + 1)              # a huge answer is not read to its end

    def test_what_github_says(self):
        def http(code):
            def go(req):
                raise urllib.error.HTTPError(req.full_url, code, "x", {}, io.BytesIO(b""))
            return go

        for code, reason in ((401, "bad"), (403, "bad"), (404, "missing"), (500, "net"), (429, "net")):
            self.answer = http(code)
            self.assertEqual(self.why(), reason, code)
            self.assertEqual(self.why(probe=True), reason, code)

        def boom(exc):
            def go(req):
                raise exc
            return go

        for exc in (urllib.error.URLError("no route"), OSError("timed out"), ValueError("bad header")):
            self.answer = boom(exc)
            self.assertEqual(self.why(), "net", exc)

    def test_a_download_does_not_last_for_ever(self):
        clock = [100.0]

        class Slow(FakeResponse):
            def readinto(self, mv):
                clock[0] += 40                                                # every 64 KiB takes 40 s
                return self.buf.readinto(mv)

        self.answer = lambda req: Slow(self.data)
        with mock.patch.object(media, "_now", lambda: clock[0]):
            self.assertEqual(self.why(), "net")
        self.assertLessEqual(clock[0], 100 + media.FETCH_TOTAL + 50)


class BlackHoleTest(unittest.TestCase):
    """GitHub black-holed (SYN never answered) on all eight addresses of raw.githubusercontent.com: the connects of one
    request share CONNECT_S (ghkey._connect), the families take turns. The clock and the sockets are the test's: each
    connect «waits» its whole timeout on the clock and fails — or answers, for the addresses in ``alive``."""

    V6 = [("2606:50c0:800%d::154" % i, 443, 0, 0) for i in range(4)]
    V4 = [("185.199.%d.133" % (108 + i), 443) for i in range(4)]

    def setUp(self):
        import socket as real
        self.clock, self.tried, self.alive = [1000.0], [], set()
        test = self

        class Sock(object):
            def __init__(self, af, kind, proto):
                self.t = None

            def settimeout(self, t):
                self.t = t

            def bind(self, a):
                pass

            def connect(self, sa):
                test.tried.append((sa[0], self.t))
                if sa[0] in test.alive:
                    return
                test.clock[0] += self.t                                           # the whole wait, then nothing
                raise real.timeout("timed out")

            def close(self):
                pass

        infos = [(real.AF_INET6, real.SOCK_STREAM, 6, "", a) for a in self.V6] + \
                [(real.AF_INET, real.SOCK_STREAM, 6, "", a) for a in self.V4]
        fake = types.SimpleNamespace(SOCK_STREAM=real.SOCK_STREAM, timeout=real.timeout, getaddrinfo=lambda *a: list(infos),
                                     socket=Sock, getdefaulttimeout=lambda: None)
        for p in (mock.patch.object(ghkey, "socket", fake), mock.patch.object(ghkey, "_clock", lambda: self.clock[0]),
                  mock.patch.object(ghkey, "current", lambda: (KEY, "config"))):
            p.start()
            self.addCleanup(p.stop)
        self.f = media.parse(doc([entry("q1", "ru", "h264", blob(5000))])).files["q1-ru-h264"]

    def test_a_download_and_a_probe_give_up_within_the_deadline(self):
        for probe in (False, True):
            self.clock[0], self.tried[:] = 1000.0, []
            with self.assertRaises(media.MediaError) as c:
                media._remote(self.f, "media", probe=probe)                    # the real urllib, the real handlers
            self.assertEqual(c.exception.reason, "net")
            self.assertLessEqual(self.clock[0] - 1000.0, media.CONNECT_S, self.tried)
            self.assertEqual([a for a, _ in self.tried], [self.V6[0][0], self.V4[0][0], self.V6[1][0]])   # turns
            self.assertTrue(all(t <= ghkey.CONNECT_EACH for _, t in self.tried), self.tried)
        # before: 8 addresses × FETCH_TIMEOUT (2 min) for a download, 8 × PROBE_TIMEOUT for the list of a stage

    def test_a_broken_ipv6_route_still_reaches_github_over_ipv4(self):
        self.alive.add(self.V4[0][0])
        s = ghkey._connect(("raw.githubusercontent.com", 443), media.FETCH_TIMEOUT, None, self.clock[0] + media.CONNECT_S)
        self.assertEqual([a for a, _ in self.tried], [self.V6[0][0], self.V4[0][0]])
        self.assertEqual((s.t, self.clock[0] - 1000.0), (media.FETCH_TIMEOUT, ghkey.CONNECT_EACH))   # reads keep 15 s

    def test_one_address_gets_what_is_left_but_never_more_than_the_timeout(self):
        self.alive.add(self.V4[0][0])
        with mock.patch.object(ghkey.socket, "getaddrinfo", lambda *a: [(2, 1, 6, "", self.V4[0])]):
            ghkey._connect(("h", 443), 6, None, self.clock[0] + 15)
        self.assertEqual(self.tried, [(self.V4[0][0], 6)])
        self.tried[:] = []
        with self.assertRaises(OSError):
            ghkey._connect(("h", 443), 6, None, self.clock[0])                  # no time left: no connect at all
        self.assertEqual(self.tried, [])

    def test_the_key_still_stays_home(self):
        """The opener with the deadline keeps the redirect handler that drops the key on another host."""
        built = []

        def spy(*handlers):
            built.append([type(h) for h in handlers])
            raise urllib.error.URLError("stop")

        with mock.patch.object(ghkey.urllib.request, "build_opener", spy), self.assertRaises(urllib.error.URLError):
            ghkey.open_github(object(), 1, connect_s=5)
        self.assertEqual(built, [[ghkey._KeyStaysHome, ghkey._ConnectBy]])


class KeyStaysTest(MediaCase):
    """The whole way with the real request: nothing of the key in an answer or in the journal."""

    def test_the_key_is_in_no_answer_and_no_journal(self):
        data = blob(5000, 6)
        self.install(("q1", "ru", "h264", data))
        seen = []

        def github(req, timeout, connect_s=None):
            seen.append(req)
            if len(seen) == 1:
                raise urllib.error.HTTPError(req.full_url, 403, "Forbidden token " + KEY, {}, io.BytesIO(KEY.encode()))
            return FakeResponse(data)

        said, write = [], media.util.log_tr

        def log_tr(key, **kw):
            said.append((key, kw))
            return write(key, **kw)

        with mock.patch.object(media, "_remote", REAL_REMOTE), mock.patch.object(ghkey, "current", lambda: (KEY, "config")), \
                mock.patch.object(ghkey, "open_github", github), mock.patch.object(media.util, "log_tr", log_tr):
            bad = self.get("/q1-ru-h264")
            self.clock[0] += media.FAIL_S + 1
            good = self.get("/q1-ru-h264")
            listed = self.get("?stage=welcome")
        self.assertEqual((bad.status, bad.json()["data"]["reason"], good.status, good.body), (502, "bad", 200, data))
        self.assertTrue(all(r.full_url.startswith("https://raw.githubusercontent.com/") for r in seen))
        for r in (bad, good, listed):
            self.assertNotIn(KEY.encode(), r.body)
            self.assertNotIn(KEY, json.dumps(r.headers))
        try:
            with open(paths.log(), encoding="utf-8") as f:
                journal = f.read()
        except OSError:
            journal = ""
        self.assertIn("q1-ru-h264", journal)                                  # the failure is in the journal — once
        self.assertEqual(journal.count("MEDIA:"), 1)
        self.assertNotIn(KEY, journal)
        self.assertNotIn("ghp_", journal)
        # and it is not the journal that hid it (it masks keys by itself): the key was never given to it
        self.assertEqual([k for k, _ in said], ["journal.media.failed"])
        self.assertNotIn(KEY, repr(said))


REAL_REMOTE = media._remote


class ToolTest(unittest.TestCase):
    """tools/qs_media.py: what the publisher runs before the clips go to GitHub."""

    def run_tool(self, *args):
        p = subprocess.run([sys.executable, TOOL] + list(args), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                           universal_newlines=True, timeout=120)
        return p.returncode, p.stdout

    def test_add_then_check_real_files(self):
        with tempfile.TemporaryDirectory() as d:
            man = os.path.join(d, "media.json")
            code, out = self.run_tool("add", "--manifest", man, "--out", d, "--no-poster",
                                      "q2:ru=" + os.path.join(FIX, "tiny-hevc.mp4"), "q2:ru=" + os.path.join(FIX, "tiny-h264.mp4"),
                                      "q1:en=" + os.path.join(FIX, "tiny-h264.mp4"))
            self.assertEqual(code, 0, out)
            with open(man, encoding="utf-8") as f:
                m = media.parse(json.load(f))
            self.assertEqual(sorted(m.files), ["q1-en-h264", "q2-ru-h264", "q2-ru-hevc"])
            hevc, h264 = m.files["q2-ru-hevc"], m.files["q2-ru-h264"]
            # the codec and the «codecs» of <source> are read from the file itself
            self.assertEqual((hevc.codecs, h264.codecs), ("hvc1.1.6.L30.90, mp4a.40.2", "avc1.64000a, mp4a.40.2"))
            self.assertEqual((hevc.duration, h264.duration), (2.0, 2.0))
            for f in m.files.values():
                with open(os.path.join(d, f.path), "rb") as fh:
                    data = fh.read()
                self.assertEqual((len(data), hashlib.sha256(data).hexdigest()), (f.bytes, f.sha256))
                self.assertIn(f.sha256[:12], f.path)                         # the name carries the hash
            # the clips of the shipped manifest, as they are there («modes» too)
            self.assertEqual([(c.id, c.stage, c.modes, c.title) for c in m.clips],
                             [(c.id, c.stage, c.modes, c.title) for c in media.load().clips])
            code, out = self.run_tool("check", "--manifest", man, "--dir", d)
            self.assertEqual(code, 0, out)
            # a file a browser would wait for whole is refused; the manifest stays as it was
            code, out = self.run_tool("add", "--manifest", man, "--out", d, "--no-poster", "q1:en=" + os.path.join(FIX, "tiny-slow.mp4"))
            self.assertNotEqual(code, 0, out)
            self.assertIn("faststart", out)
            with open(os.path.join(d, h264.path), "ab") as fh:
                fh.write(b"x")
            code, out = self.run_tool("check", "--manifest", man, "--dir", d)
            self.assertEqual(code, 1, out)
            self.assertIn("q2-ru-h264       FAIL", out)

    def test_refuses_what_a_browser_would_not_play_well(self):
        with tempfile.TemporaryDirectory() as d:
            man = os.path.join(d, "media.json")
            junk = os.path.join(d, "junk.mp4")
            with open(junk, "wb") as f:
                f.write(blob(5000))
            big = os.path.join(d, "big.mp4")
            with open(big, "wb") as f:
                f.truncate(media.MAX_FILE + 1)
            for src, word in ((os.path.join(FIX, "tiny-hev1.mp4"), "hvc1"), (os.path.join(FIX, "tiny-slow.mp4"), "faststart"),
                              (junk, "junk.mp4"), (big, "encode it smaller"), (os.path.join(d, "absent.mp4"), "absent.mp4")):
                code, out = self.run_tool("add", "--manifest", man, "--out", d, "--no-poster", "q1:ru=" + src)
                self.assertNotEqual(code, 0, out)
                self.assertIn(word, out)
                self.assertFalse(os.path.exists(man), src)                    # nothing half-written
            code, out = self.run_tool("add", "--manifest", man, "--out", d, "--no-poster", "zz:ru=" + os.path.join(FIX, "tiny-h264.mp4"))
            self.assertNotEqual(code, 0)
            self.assertIn("«zz»", out)

    def test_a_ready_poster_is_taken_as_it_is(self):
        with tempfile.TemporaryDirectory() as d:
            man, jpg = os.path.join(d, "media.json"), os.path.join(FIX, "tiny-poster.jpg")
            # the poster goes after the clip in the line — still no frame is cut (no ffmpeg needed)
            code, out = self.run_tool("add", "--manifest", man, "--out", d, "q3:ru=" + os.path.join(FIX, "tiny-h264.mp4"), "q3:ru=" + jpg)
            self.assertEqual(code, 0, out)
            with open(man, encoding="utf-8") as f:
                m = media.parse(json.load(f))
            self.assertEqual(sorted(m.files), ["q3-ru-h264", "q3-ru-poster"])
            with open(jpg, "rb") as f:
                data = f.read()
            poster = m.files["q3-ru-poster"]
            self.assertEqual((poster.bytes, poster.sha256, poster.ctype), (len(data), hashlib.sha256(data).hexdigest(), "image/jpeg"))
            self.assertEqual(sorted(os.listdir(os.path.join(d, "qs"))), sorted(os.path.basename(f.path) for f in m.files.values()))
            self.assertEqual(self.run_tool("check", "--manifest", man, "--dir", d)[0], 0)
            # not a picture, or a picture bigger than the panel serves — refused, the manifest stays
            with open(man, encoding="utf-8") as f:
                before = f.read()
            fake, big = os.path.join(d, "fake.jpg"), os.path.join(d, "big.jpg")
            with open(fake, "wb") as f:
                f.write(b"<html>" + blob(2000))
            with open(big, "wb") as f:
                f.write(b"\xff\xd8\xff" + bytes(media.MAX_POSTER))
            for src, word in ((fake, "neither a JPEG nor a WebP"), (big, "for a poster")):
                code, out = self.run_tool("add", "--manifest", man, "--out", d, "q3:ru=" + src)
                self.assertNotEqual(code, 0, out)
                self.assertIn(word, out)
            with open(man, encoding="utf-8") as f:
                self.assertEqual(f.read(), before)

    @unittest.skipUnless(__import__("shutil").which("ffmpeg"), "нет ffmpeg")
    def test_poster(self):
        with tempfile.TemporaryDirectory() as d:
            man = os.path.join(d, "media.json")
            code, out = self.run_tool("add", "--manifest", man, "--out", d, "q1:ru=" + os.path.join(FIX, "tiny-h264.mp4"))
            self.assertEqual(code, 0, out)
            with open(man, encoding="utf-8") as f:
                m = media.parse(json.load(f))
            p = m.files["q1-ru-poster"]
            with open(os.path.join(d, p.path), "rb") as fh:
                self.assertEqual(fh.read(3), b"\xff\xd8\xff")
            self.assertEqual(p.ctype, "image/jpeg")


if __name__ == "__main__":
    unittest.main()
