"""Video hints use GitHub and RAM. The packaged course also caches verified H.264 and poster files on demand.
An operator can also preinstall a read-only course under /opt/kaskad/assets/media, with the same manifest checks.

Where they lie. The branch ``media`` of the repository the node already reads with its GitHub key
(``kaskad.ghkey``: potap1978/go-all/gokaskad — the installer, the AmneziaWG core and the catalog of site templates come the
same way, raw.githubusercontent.com with ``Authorization``). The key of the club is a fine-grained one, read-only,
for a fixed list of repositories: a repository of its own for the media would be invisible to it, so the clips go
beside what it reads already — no new secret, no new host. The branch is an orphan one: nothing of it is in the
history of main, test or dev, and a node never clones the repository.

What is played. ``media.json`` beside this file travels in the payload: every file is named there with its size and
SHA-256, so a release plays exactly what it was built with — a file changed on GitHub is refused, not shown. A new
clip is a line of the manifest (``tools/qs_media.py add`` writes it) and a file in the branch; no code.

    {"schema": 1, "ref": "media",
     "clips": [{"id": "q1", "stage": "welcome", "title": {"ru": "…", "en": "…"}},
               {"id": "q8", "stage": "done", "modes": ["node"], "title": {"ru": "…", "en": "…"}}],
     "files": [{"id": "q1", "lang": "ru", "codec": "hevc" | "h264" | "poster", "path": "qs/q1-ru-hevc-<sha12>.mp4",
                "bytes": N, "sha256": "…", "duration": 46.8, "codecs": "hvc1.1.6.L120.90, mp4a.40.2"}]}

``modes`` (3.3.7.22) — optional: the clip is shown only in these modes of the wizard (``setup.product.RAIL``). A stage
both rails have («Готово», «Домен и сайт») may need it: «Первое подключение» is the «Готово» of the node; the
«Готово» of the classic Kaskad checks a forward and shows no device. No ``modes`` — every mode.

How it reaches the browser. The page asks ``listing()`` for the clips of a stage in its language; a clip is shown
when GitHub answers or a verified preview has been supplied in /run for this build. ``respond()`` gives a file
by its key of the manifest (``q1-ru-hevc``): the panel downloads it with the key of the node into memory, checks the
size and the SHA-256 and only then answers, with ``Range``/206 for seeking. The route asks for a session before it
gets here; the key never leaves the node (``ghkey.open_github``: a redirect to another host goes without it).

Limits. One file ≤ 12 MiB; in memory at most 4 clips / 32 MiB (the least recently used goes first), a file not asked
for 10 minutes is dropped, ``clear()`` drops everything (the wizard finished). At most 2 downloads and 6 answers at a
time. A stream holds its file until it ends, so the worst case is the cache plus the files of the running streams.
The disk cache is capped at 160 MiB with 1 GiB reserved for the OS. A preinstalled course is managed separately.

The memory given back (T-release-33721 F-mem). glibc keeps a freed buffer of a few MiB in the arena of its thread
(its mmap threshold grows with the first big free), so the panel stayed at +190 MB after the wizard. Under glibc
the first download fixes that threshold at MMAP_AT: a clip is a mapping of its own, unmapped when its last reference
goes; every drop (``clear``, the idle timer) also calls ``malloc_trim(0)``. Not glibc, no ctypes — nothing tuned,
nothing fails. A drop is one line of the journal with what left; ``status()`` (the panel's status.json →
``kaskadctl setup status --json``, «media») — what is kept now and the last drop.
"""

import collections
import hashlib
import http.client
import json
import os
import re
import threading
import time
import urllib.error
import urllib.request

from .. import ghkey, paths, util
from ..i18n import tr
from . import media_cache, routes
from .routes import HttpError

MANIFEST = os.path.join(os.path.dirname(os.path.abspath(__file__)), "media.json")
SCHEMA = 1
LANGS = ("ru", "en")
VIDEO = ("h264", "hevc")                 # prefer a single widely supported encoding
POSTER = "poster"
TYPES = {"mp4": "video/mp4", "jpg": "image/jpeg", "webp": "image/webp"}
MANIFEST_MAX = 256 * 1024                # bytes of media.json
MAX_CLIPS = 64
MAX_FILE = 12 * 1024 * 1024              # one clip
MAX_POSTER = 512 * 1024
MAX_DURATION = 3600.0
CACHE_CLIPS = 4
CACHE_POSTERS = 16
CACHE_BYTES = 32 * 1024 * 1024
IDLE_S = 600                             # a file nobody asked for this long leaves the memory
FETCH_TIMEOUT = 15                       # s one read of GitHub may wait
FETCH_TOTAL = 60                         # s a whole file may take
CONNECT_S = 15                           # s the connects to every address of GitHub together (ghkey.open_github):
                                         # a black-holed GitHub holds a thread of the panel this long, not 8 × 15 s
PROBE_TIMEOUT = 6
PROBE_OK_S = 1800                        # «GitHub has it» is believed this long
PROBE_NO_S = 60                          # «it does not answer» — this long (the network may come back)
FAIL_S = 5                               # a download that failed is not tried again sooner (a player asks in a row)
DOWNLOADS = 2
STREAMS = 6
CHUNK = 64 * 1024
WRITE_S = 20                             # s one chunk may wait for a slow browser
MMAP_AT = 1024 * 1024                    # glibc: a buffer this big or more is mmap()ed alone, free() unmaps it
M_MMAP_THRESHOLD = -3                    # mallopt(3) of glibc (malloc.h)

_ID = re.compile(r"[a-z][a-z0-9]{0,15}")
_STAGE = re.compile(r"[a-z][a-z0-9:-]{0,31}")
_MODE = re.compile(r"[a-z][a-z0-9-]{0,15}")
MAX_MODES = 4
_REF = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,60}")
# a relative path of plain names: no dot but the one of the extension — «..», a leading «/», «\», «%» cannot be written
_PATH = re.compile(r"[a-z0-9][a-z0-9_-]{0,40}(?:/[a-z0-9][a-z0-9_-]{0,80}){0,3}\.(mp4|jpg|webp)")
_SHA = re.compile(r"[0-9a-f]{64}")
_CODECS = re.compile(r"[A-Za-z0-9.]{3,40}(?:, [A-Za-z0-9.]{3,40}){0,2}")
_RANGE = re.compile(r"bytes=([0-9]{0,18})-([0-9]{0,18})")

File = collections.namedtuple("File", "key id lang codec path bytes sha256 duration codecs ctype")
Clip = collections.namedtuple("Clip", "id stage title modes")      # modes: () — every mode of the wizard


class MediaError(Exception):
    """A file cannot be given now. ``reason``: nokey | bad (GitHub refused the key) | missing (no such file in the
    branch) | net | size | sha (not the file of the manifest) | busy."""

    def __init__(self, reason):
        Exception.__init__(self, reason)
        self.reason = reason


class Manifest(object):
    __slots__ = ("ref", "clips", "files", "persist")

    def __init__(self, ref="media", clips=(), files=None):
        self.ref = ref
        self.persist = False
        self.clips = tuple(clips)
        self.files = dict(files or {})


def _now():
    return time.monotonic()


# ── the manifest ────────────────────────────────────────────────────────────

def file_key(cid, lang, codec):
    return "%s-%s-%s" % (cid, lang, codec)


def _text(v, limit):
    return isinstance(v, str) and 0 < len(v.strip()) <= limit and "\n" not in v and "\r" not in v


def _num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def parse(doc):
    """Manifest of a parsed ``media.json``; ValueError names what is wrong (one bad line — no manifest at all: a
    release with a broken manifest shows no video instead of half of them)."""
    if not isinstance(doc, dict) or doc.get("schema") != SCHEMA:
        raise ValueError("schema")
    ref = doc.get("ref")
    if not isinstance(ref, str) or not _REF.fullmatch(ref):
        raise ValueError("ref")
    rows, clips, seen = doc.get("clips"), [], set()
    if not isinstance(rows, list) or len(rows) > MAX_CLIPS:
        raise ValueError("clips")
    for c in rows:
        if not isinstance(c, dict):
            raise ValueError("clip")
        cid, stage, title = c.get("id"), c.get("stage"), c.get("title")
        if not isinstance(cid, str) or not _ID.fullmatch(cid) or cid in seen:
            raise ValueError("clip id")
        if not isinstance(stage, str) or not _STAGE.fullmatch(stage):
            raise ValueError("clip %s: stage" % cid)
        if not isinstance(title, dict) or not all(_text(title.get(lang), 80) for lang in LANGS):
            raise ValueError("clip %s: title" % cid)
        modes = c.get("modes", ())
        if "modes" in c and (not isinstance(modes, list) or not 0 < len(modes) <= MAX_MODES
                             or not all(isinstance(x, str) and _MODE.fullmatch(x) for x in modes)
                             or len(set(modes)) != len(modes)):
            raise ValueError("clip %s: modes" % cid)
        seen.add(cid)
        clips.append(Clip(cid, stage, dict((lang, title[lang].strip()) for lang in LANGS), tuple(modes)))
    rows, files = doc.get("files"), {}
    if not isinstance(rows, list) or len(rows) > MAX_CLIPS * len(LANGS) * (len(VIDEO) + 1):
        raise ValueError("files")
    for f in rows:
        if not isinstance(f, dict):
            raise ValueError("file")
        cid, lang, codec, path = f.get("id"), f.get("lang"), f.get("codec"), f.get("path")
        if cid not in seen or lang not in LANGS or codec not in VIDEO + (POSTER,):
            raise ValueError("file: id, lang or codec")
        key = file_key(cid, lang, codec)
        m = _PATH.fullmatch(path) if isinstance(path, str) else None
        if key in files or m is None or (m.group(1) == "mp4") != (codec in VIDEO):
            raise ValueError("file %s: path" % key)
        size, sha = f.get("bytes"), f.get("sha256")
        if not isinstance(size, int) or isinstance(size, bool) or not 0 < size <= (MAX_FILE if codec in VIDEO
                                                                                   else MAX_POSTER):
            raise ValueError("file %s: bytes" % key)
        if not isinstance(sha, str) or not _SHA.fullmatch(sha):
            raise ValueError("file %s: sha256" % key)
        dur, codecs = 0.0, ""
        if codec in VIDEO:
            dur, codecs = f.get("duration"), f.get("codecs")
            if not _num(dur) or not 0 < dur <= MAX_DURATION:
                raise ValueError("file %s: duration" % key)
            if not isinstance(codecs, str) or not _CODECS.fullmatch(codecs):
                raise ValueError("file %s: codecs" % key)
        files[key] = File(key, cid, lang, codec, path, size, sha, float(dur), codecs, TYPES[m.group(1)])
    return Manifest(ref, clips, files)


def load(path=None):
    """The manifest of the payload; an empty one when the file is absent or broken (a line in the journal)."""
    path = path or MANIFEST
    try:
        with open(path, "rb") as f:
            raw = f.read(MANIFEST_MAX + 1)
        if len(raw) > MANIFEST_MAX:
            raise ValueError("size")
        return parse(json.loads(raw.decode("utf-8")))
    except (OSError, ValueError) as e:              # UnicodeDecodeError and JSONDecodeError are ValueError
        util.log_tr("journal.media.manifest", why=util.redact(str(e))[:120])
        return Manifest()


_lock = threading.Lock()
_manifest = [None]


def manifest():
    with _lock:
        if _manifest[0] is None:
            _manifest[0] = load()
            _manifest[0].persist = True
        return _manifest[0]


def use(m):
    """Another manifest (None — the payload's one again); what was in memory goes. The tests and the stand of the
    developer (tools/qs_media.py serve) — never the node."""
    with _lock:
        _manifest[0] = m
    clear()


# ── GitHub ──────────────────────────────────────────────────────────────────

# The same file in two places. jsDelivr caches the repository and, from a node in RU, gives a clip in 0.3–2 s where
# raw.githubusercontent.com stalls at 30 KB/s (50 s for one 1.6 MB clip — the player looks hung). jsDelivr is a third
# party: no key ever goes there; the repository itself is the fallback (a commit jsDelivr has not cached answers 404).
def _sources(ref, path):
    return (("https://cdn.jsdelivr.net/gh/%s@%s/%s" % (ghkey.REPO, ref, path), False),
            ("https://raw.githubusercontent.com/%s/%s/%s" % (ghkey.REPO, ref, path), True))


def _remote(f, ref, probe=False):
    """The bytes of ``f`` from the branch ``ref`` (at most ``f.bytes``: more is not read); ``probe`` — only ask
    whether the file is given (its first byte), b"". MediaError says why not (the reason of the last source tried).
    A key goes into the header of a request to the repository itself and nowhere else."""
    key = ghkey.current()[0]
    if not key:
        # No key in the fork: jsDelivr first (fast from RU), the repository itself as the fallback.
        fail = MediaError("net")
        for url, _may_key in _sources(ref, f.path):
            try:
                return _fetch_file(f, ref, probe, "", url)
            except MediaError as e:
                if e.reason == "sha":
                    raise
                fail = e
        raise fail
    try:
        return _fetch_file(f, ref, probe, key)
    except MediaError as exc:
        # A revoked local token can mask a still-valid installer key. An integrity failure is never retried.
        if exc.reason not in ("bad", "missing"):
            raise
        fallback = next((k for k, _fp in ghkey.ordered_candidates() if k != key), None)
        if not fallback:
            raise
        return _fetch_file(f, ref, probe, fallback)


def _fetch_file(f, ref, probe, key, url=None):
    """One request to one place: the repository itself, unless ``url`` names another source."""
    url = url or _sources(ref, f.path)[1][0]
    headers = {"User-Agent": "kaskad"}
    if key:
        headers["Authorization"] = "token " + key
    if probe:
        headers["Range"] = "bytes=0-0"
    end = _now() + FETCH_TOTAL
    try:
        req = urllib.request.Request(url, headers=headers)
        with ghkey.open_github(req, PROBE_TIMEOUT if probe else FETCH_TIMEOUT, connect_s=CONNECT_S) as r:
            if probe:
                r.read(1)
                return b""
            said = r.headers.get("Content-Length")
            if said is not None and said.strip() != str(f.bytes):
                raise MediaError("size")
            buf, n = bytearray(f.bytes), 0
            with memoryview(buf) as mv:
                while n < f.bytes:
                    if _now() > end:
                        raise MediaError("net")
                    got = r.readinto(mv[n:n + CHUNK])
                    if not got:
                        raise MediaError("size")
                    n += got
            if r.read(1):
                raise MediaError("size")
            return buf
    except urllib.error.HTTPError as e:
        code = e.code
        e.close()
        raise MediaError("bad" if code in (401, 403) else "missing" if code == 404 else "net")
    except (urllib.error.URLError, http.client.HTTPException, OSError, ValueError):
        raise MediaError("net")




# ── the memory ──────────────────────────────────────────────────────────────

class Cache(object):
    """The files in memory: key -> [bytes, last use, poster]. The least recently used leaves first; one not asked
    for IDLE_S leaves by itself (a timer of its own — the memory is given back even when nobody comes again)."""

    def __init__(self):
        self.lock = threading.Lock()
        self.items = collections.OrderedDict()
        self.timer = None

    def get(self, key):
        with self.lock:
            e = self.items.get(key)
            if e is None:
                return None
            if _now() - e[1] >= IDLE_S:
                del self.items[key]
                return None
            e[1] = _now()
            self.items.move_to_end(key)
            return e[0]

    def has(self, key):
        with self.lock:
            e = self.items.get(key)
            return e is not None and _now() - e[1] < IDLE_S

    def put(self, key, data, poster=False):
        with self.lock:
            self.items.pop(key, None)
            self._drop_idle()
            limit = CACHE_POSTERS if poster else CACHE_CLIPS
            for k in [k for k, e in self.items.items() if e[2] == poster][:max(0, self._count(poster) - limit + 1)]:
                del self.items[k]
            while self.items and self._bytes() + len(data) > CACHE_BYTES:
                self.items.popitem(last=False)
            self.items[key] = [data, _now(), poster]
            self._arm()

    def _count(self, poster):
        return sum(1 for e in self.items.values() if e[2] == poster)

    def _bytes(self):
        return sum(len(e[0]) for e in self.items.values())

    def _drop_idle(self):
        """Drop what was not asked for IDLE_S; what left: {"clips", "posters", "bytes"}."""
        now = _now()
        old = [k for k, e in self.items.items() if now - e[1] >= IDLE_S]
        gone = _tally(self.items[k] for k in old)
        for k in old:
            del self.items[k]
        return gone

    def _arm(self):
        if self.timer is not None or not self.items:
            return
        wait = max(1.0, min(e[1] for e in self.items.values()) + IDLE_S - _now())
        self.timer = threading.Timer(wait, self.purge)
        self.timer.daemon = True
        self.timer.start()

    def purge(self):
        """Drop what was not asked for IDLE_S; look again later while something is kept. A drop is a line of the
        journal and the freed memory goes back to the system (``_dropped``)."""
        with self.lock:
            if self.timer is not None:
                self.timer.cancel()                  # called by hand: the timer of before is not needed
                self.timer = None
            gone = self._drop_idle()
            self._arm()
            left = len(self.items)
        if gone["clips"] or gone["posters"]:
            _dropped("idle", gone, left)

    def clear(self):
        """Drop everything; what was kept: {"clips", "posters", "bytes"}."""
        with self.lock:
            gone = _tally(self.items.values())
            self.items.clear()
            if self.timer is not None:
                self.timer.cancel()
                self.timer = None
        return gone

    def stats(self):
        with self.lock:
            return _tally(self.items.values())


def _tally(entries):
    out = {"clips": 0, "posters": 0, "bytes": 0}
    for e in entries:
        out["posters" if e[2] else "clips"] += 1
        out["bytes"] += len(e[0])
    return out


CACHE = Cache()
_flights = {}                            # key -> Lock: one download of a file at a time, the others wait for it
_fails = {}                              # key -> (reason, until): a failed download is not repeated at once
_probes = {}                             # key -> (ok, until)
_said = {}                               # key -> the reason the journal has already: one line until it changes
_net_down = [0.0]                        # until when «GitHub does not answer» is believed for every file not asked yet
_downloads = threading.BoundedSemaphore(DOWNLOADS)
_streams = [0]
on_change = None                         # callable(): the panel rewrites its status file (server.Panel sets it)
_last_drop = [None]                      # the last drop: {"at", "why": "finish" | "idle", "clips", "posters", "bytes"}
_libc = []                               # [glibc of this process through ctypes, or None]: looked up once
_libc_lock = threading.Lock()
_tuned = [False]


def _glibc():
    """The C library of the process when it is glibc (``mallopt``/``malloc_trim`` are its own), else None — musl,
    macOS, no ctypes: nothing is tuned and nothing fails."""
    with _libc_lock:
        if not _libc:
            lib = None
            try:
                if (os.confstr("CS_GNU_LIBC_VERSION") or "").startswith("glibc"):
                    import ctypes
                    lib = ctypes.CDLL("libc.so.6")
                    lib.mallopt.argtypes, lib.mallopt.restype = [ctypes.c_int, ctypes.c_int], ctypes.c_int
                    lib.malloc_trim.argtypes, lib.malloc_trim.restype = [ctypes.c_size_t], ctypes.c_int
            except Exception:                        # noqa: BLE001 — the memory as it is, the video works
                lib = None
            _libc.append(lib)
        return _libc[0]


def _tune():
    """Once, before the first download: a clip gets a mapping of its own (glibc), given back whole by free()."""
    if _tuned[0]:
        return
    _tuned[0] = True
    lib = _glibc()
    if lib is not None:
        try:
            lib.mallopt(M_MMAP_THRESHOLD, MMAP_AT)
        except Exception:                            # noqa: BLE001
            pass


def _trim():
    """What the dropped files freed goes back to the system now (glibc keeps it in its arenas otherwise)."""
    lib = _glibc()
    if lib is not None:
        try:
            lib.malloc_trim(0)
        except Exception:                            # noqa: BLE001
            pass


def _changed():
    cb = on_change
    if cb is not None:
        try:
            cb()
        except Exception:                            # noqa: BLE001 — the status file is a courtesy
            pass


def _dropped(why, gone, left=0):
    """Files left the memory (``why``: "finish" — the wizard finished, "idle" — not asked for IDLE_S): one line of
    the journal (none when nothing was kept — a finish without a clip), the record for ``status()``, the memory back
    to the system."""
    _last_drop[0] = dict(gone, at=util.now_iso(), why=why)
    if gone["clips"] or gone["posters"]:
        key = "journal.media.dropped_idle" if why == "idle" else "journal.media.dropped_finish"
        util.log_tr(key, clips=gone["clips"], posters=gone["posters"], mb="%.1f" % (gone["bytes"] / 1048576.0),
                    left=left, min=IDLE_S // 60)
    _trim()
    _changed()


def status():
    """The clips in the memory of the panel now and the last drop (None — none since the start) — status.json of
    the panel, «media» of ``kaskadctl setup status --json``."""
    out = CACHE.stats()
    last = _last_drop[0]
    out["dropped"] = dict(last) if last else None
    return out


def clear(why=""):
    """Forget everything kept. ``why`` "finish" — the wizard finished: a line of the journal and the memory back to
    the system; "" — another manifest (the tests, the stand of the developer), quietly."""
    gone = CACHE.clear()
    with _lock:
        _fails.clear()
        _probes.clear()
        _said.clear()
        _net_down[0] = 0.0
    if why:
        _dropped(why, gone)


def _down():
    """GitHub has just not answered (a probe or a download, PROBE_NO_S): a file not in memory is refused at once."""
    return _net_down[0] > _now()


def _preview(f):
    """Prefer the optional persistent course installed alongside assets.
    Both sources are read-only. data() verifies size and SHA-256 before playback.
    """
    for root in (os.path.join(paths.assets_dir(), "media"),
                 os.path.join(os.path.realpath(paths.run_dir()), "media-preview")):
        file = os.path.join(root, f.path)
        if os.path.isfile(file) and os.path.realpath(file) == os.path.abspath(file):
            return file
    return None


def data(key):
    """(File, bytes) of a key of the manifest — from memory, preview or GitHub, checked against the manifest (size
    and SHA-256) before anybody sees a byte. KeyError — no such key; MediaError — not now."""
    m = manifest()
    f = m.files.get(key) if isinstance(key, str) else None
    if f is None:
        raise KeyError(key)
    got = CACHE.get(key)
    if got is not None:
        return f, got
    with _lock:
        flight = _flights.setdefault(key, threading.Lock())
    with flight:
        got = CACHE.get(key)
        if got is not None:
            return f, got
        with _lock:
            bad = _fails.get(key)
        if bad is not None and bad[1] > _now():
            raise MediaError(bad[0])
        # F-502: GitHub has just not answered — the next <source> of the player is refused now, not after CONNECT_S
        local = _preview(f)
        cached = media_cache.locate(f) if m.persist and not local else None
        if not local and not cached and _down():
            raise MediaError("net")
        if not _downloads.acquire(timeout=FETCH_TOTAL):
            raise MediaError("busy")
        try:
            _tune()
            downloaded = False
            if local:
                try:
                    with open(local, "rb") as src:
                        got = src.read(f.bytes + 1)
                except OSError:
                    raise MediaError("missing")
            else:
                got = media_cache.read(f, cached) if cached else None
                if got is None:
                    if _down():
                        raise MediaError("net")
                    got = _remote(f, m.ref)
                    downloaded = True
            if len(got) != f.bytes:
                raise MediaError("size")
            if hashlib.sha256(got).hexdigest() != f.sha256:
                raise MediaError("sha")
            if downloaded and m.persist:
                media_cache.save(f, got)
        except MediaError as e:
            if e.reason != "nokey":                  # the key may come any second (the stage «protocols» asks for it)
                with _lock:
                    _fails[key] = (e.reason, _now() + FAIL_S)
                    new = _said.get(key) != e.reason
                    _said[key] = e.reason
                    if e.reason == "net":
                        _net_down[0] = _now() + PROBE_NO_S
                if new:
                    util.log_tr("journal.media.failed", file=key, reason=e.reason)
            raise
        finally:
            _downloads.release()
        with _lock:
            _fails.pop(key, None)
            _said.pop(key, None)
            _probes[key] = (True, _now() + PROBE_OK_S)
            if downloaded:
                _net_down[0] = 0.0
        CACHE.put(key, got, f.codec == POSTER)
    _changed()
    return f, got


def _ready(f, ref):
    """(GitHub gives ``f`` now, the network is down). A poster is simply downloaded (small, and the player shows it
    at once); of a clip only the first byte is asked. The answer is believed for a while."""
    if CACHE.has(f.key):
        return True, False
    with _lock:
        known = _probes.get(f.key)
    if known is not None and known[1] > _now():
        return known[0], False
    if _net_down[0] > _now():
        return False, True
    try:
        if f.codec == POSTER:
            data(f.key)
        else:
            _remote(f, ref, probe=True)
        ok, reason = True, ""
    except MediaError as e:
        ok, reason = False, e.reason
    if reason != "nokey":
        with _lock:
            _probes[f.key] = (ok, _now() + (PROBE_OK_S if ok else PROBE_NO_S))
            _net_down[0] = _now() + PROBE_NO_S if reason == "net" else 0.0
    return ok, reason == "net"


def listing(lang, stage=None, base="", check=True, mode=None):
    """The clips of ``stage`` (None — of every stage, unchecked) in ``lang`` for the page: ``[{"id", "stage",
    "title", "dur": seconds, "poster": address | None, "sources": [{"src", "type"}], "ready": bool}]`` — H.264 first.
    ``ready`` — GitHub answers for the clip now: the page shows its button only then. A clip without a file in this
    language is not in the list (no voice of another language instead). ``base`` — the address of the route.
    ``mode`` — the mode of the wizard (node | classic): a clip with ``modes`` is only in the list of its modes;
    None — no filter (the tools)."""
    m, out, down = manifest(), [], False
    lang = lang if lang in LANGS else LANGS[0]
    for c in m.clips:
        if stage is not None and c.stage != stage:
            continue
        if mode is not None and c.modes and mode not in c.modes:
            continue
        vids = [m.files[k] for k in (file_key(c.id, lang, codec) for codec in VIDEO) if k in m.files]
        if not vids:
            continue
        poster = m.files.get(file_key(c.id, lang, POSTER))
        ok = False
        if check and stage is not None:
            preferred = vids[0]
            if CACHE.has(preferred.key):
                ok = True
            elif _preview(preferred) or (m.persist and media_cache.locate(preferred)):
                try:
                    data(preferred.key)
                    ok = True
                except MediaError:
                    pass
            elif not down:
                ok, down = _ready(poster or preferred, m.ref)
                if not ok and not down and poster:
                    # A missing thumbnail must not disable a playable lesson.
                    ok, down = _ready(preferred, m.ref)
        out.append({"id": c.id, "stage": c.stage, "title": c.title[lang], "dur": int(round(vids[0].duration)),
                    "poster": _href(base, poster) if poster is not None else None,
                    "sources": [{"src": _href(base, f), "type": 'video/mp4; codecs="%s"' % f.codecs} for f in vids],
                    "ready": ok})
    return out


def _href(base, f):
    return "%s%s?v=%s" % (base, f.key, f.sha256[:12])


# ── interactive visual mini-schemes (q33): inline SVG/HTML diagrams beside Q1–Q8 clips ──

SCHEMES = (
    {
        "id": "tiers",
        "stage": "exits",
        "clip": "q6",
        "title": {"ru": "Уровни 1 → 2 → 3 и резерв", "en": "Tiers 1 → 2 → 3 and failover"},
        "desc": {
            "ru": "Трафик идёт через Уровень 1; при отказе переходит на Уровень 2, затем 3, и возвращается после стабилизации.",
            "en": "Traffic uses Tier 1; on failure it moves to Tier 2, then Tier 3, and returns once Tier 1 stays healthy.",
        },
        "steps": ("normal", "failover", "return"),
    },
    {
        "id": "balancer",
        "stage": "exits",
        "clip": "q6",
        "title": {"ru": "Умный балансировщик и «По соединениям»", "en": "Smart Balancer and “By connections”"},
        "desc": {
            "ru": "Сравнение выходов уровня по отклику, потерям и скорости (без флаппинга), а также режим «По соединениям».",
            "en": "Compares exits in a tier by latency, packet loss and speed (with anti-flap hold), plus “By connections”.",
        },
        "modes": ("best_rtt", "least_conn", "even", "capacity", "weights"),
    },
)


def schemes(lang, stage="exits"):
    """Offline-safe metadata for built-in interactive visual mini-schemes (q33) for ``stage`` in ``lang``.
    Never performs network I/O; pairs cleanly with ``listing(..., base="api/gw/media/")`` for the Q1–Q8 player."""
    lang = lang if lang in LANGS else LANGS[0]
    m = manifest()
    clip_ids = set(c.id for c in m.clips)
    out = []
    for sc in SCHEMES:
        if stage is not None and sc["stage"] != stage:
            continue
        row = {
            "id": sc["id"],
            "stage": sc["stage"],
            "title": sc["title"][lang],
            "desc": sc["desc"][lang],
            "clip": sc["clip"] if sc.get("clip") in clip_ids else None,
        }
        if "steps" in sc:
            row["steps"] = list(sc["steps"])
        if "modes" in sc:
            row["modes"] = list(sc["modes"])
        out.append(row)
    return out


# ── the answer ──────────────────────────────────────────────────────────────

def _range(value, size):
    """(first, last) of a single ``Range: bytes=…``; None — no range to honour (absent, several, not understood: the
    whole file, RFC 9110 §14.2); False — a range past the end (416)."""
    m = _RANGE.fullmatch((value or "").strip())
    if m is None or (not m.group(1) and not m.group(2)):
        return None
    if not m.group(1):                               # the last N bytes
        n = int(m.group(2))
        return (max(0, size - n), size - 1) if n else False
    first = int(m.group(1))
    if first >= size:
        return False
    last = int(m.group(2)) if m.group(2) else size - 1
    if last < first:
        return None
    return first, min(last, size - 1)


def respond(key, headers):
    """The answer of ``GET <route>/<key>`` (the route has checked the session): 200 or 206 with the bytes of the
    file, 304 for the same ETag, 416 for a range past the end. HttpError: 404 — no such key in the manifest, 502 —
    GitHub does not give the file or gives another one, 503 — too many at a time."""
    try:
        f, buf = data(key)
    except KeyError:
        raise HttpError(404, tr("panel.media.unknown"))
    except MediaError as e:
        if e.reason == "busy":
            raise HttpError(503, tr("panel.media.busy"), data={"reason": "busy", "retry_after": 5})
        raise HttpError(502, tr("panel.media.unavailable"), data={"reason": e.reason})
    etag = '"%s"' % f.sha256[:32]
    # the browser may keep the file (owner 13.11): the address carries the hash, the bytes behind it never change
    h = {"Content-Type": f.ctype, "Accept-Ranges": "bytes", "ETag": etag, "Cache-Control": "private, max-age=86400"}
    if (headers.get("if-none-match") or "").strip() in (etag, "*"):
        return routes.Response(304, b"", h)
    size = len(buf)
    rng = _range(headers.get("range"), size)
    if rng is not None and (headers.get("if-range") or etag).strip() != etag:
        rng = None                                   # the browser holds a part of another file: the whole one again
    if rng is False:
        return routes.Response(416, b"", dict(h, **{"Content-Range": "bytes */%d" % size}))
    first, last = rng if rng else (0, size - 1)
    if rng:
        h["Content-Range"] = "bytes %d-%d/%d" % (first, last, size)
    with _lock:
        if _streams[0] >= STREAMS:
            raise HttpError(503, tr("panel.media.busy"), data={"reason": "busy", "retry_after": 2})
        _streams[0] += 1
    part = memoryview(buf)[first:last + 1]

    def write_fn(write):
        try:
            for i in range(0, len(part), CHUNK):
                write(part[i:i + CHUNK], WRITE_S)
        finally:
            with _lock:
                _streams[0] -= 1

    return routes.RawStream(206 if rng else 200, len(part), h, write_fn)
