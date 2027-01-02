#!/usr/bin/env python3
"""Video hints of the panel (lib/kaskad/panel/media.py): prepare the clips for GitHub, check them, show them locally.

    python3 tools/qs_media.py add   --out DIR [--manifest M] [--poster-at 1.0] [--no-poster] ID:LANG=FILE …
    python3 tools/qs_media.py check [--manifest M] [--dir DIR | --remote]
    python3 tools/qs_media.py serve --dir DIR [--manifest M] [--port 8765]

add    reads every FILE (an MP4 of a clip the manifest names in «clips»: ``q1:ru=q1-ru-hevc.mp4``), refuses what a
       browser would not play well (not «faststart», HEVC tagged hev1 instead of hvc1, bigger than the limit of the
       panel), copies it to ``DIR/qs/<id>-<lang>-<codec>-<sha12>.mp4`` — the name carries the hash, so an address never
       changes its content — makes a poster with ffmpeg (when it is here) and writes the lines of the manifest:
       size, SHA-256, duration and the ``codecs`` of the <source>. The codec is read from the file, not from its name.
       A FILE that is a JPEG or a WebP is the ready poster of the clip (``q1:ru=q1-poster.jpg``): no frame is cut then.
       M — lib/kaskad/panel/media.json by default (the one of the payload); a manifest that does not exist yet starts
       from the clips of that one (a fixture for the stand: ``--manifest DIR/media.json``).
check  the manifest as the panel reads it; with --dir every file is there with its size and hash; with --remote every
       file is taken from GitHub the way a node takes it (the key — GH_TOKEN of the environment, never printed).
serve  the stand of the developer: the static files of the panel as ``python3 -m http.server`` gives them, plus the
       two routes of the video hints answered by the real kaskad.panel.media from DIR (Range/206 as on a node):
       http://127.0.0.1:8765/setup/index.html?mock=1&media=1 . Only 127.0.0.1.

Publishing (by hand; this tool never pushes). W — a worktree of the branch ``media`` of the product repository (the
clone that has the GitHub remote); the branch holds only ``qs/`` and has no history in common with the code:

    git worktree add --orphan -b media W                  # the first time (git >= 2.42); later: git worktree add W media
    python3 tools/qs_media.py add --out W q1:ru=q1-hevc.mp4 q1:ru=q1-h264.mp4 q1:ru=q1-poster.jpg q1:en=…
    python3 tools/qs_media.py check --dir W               # every file of the manifest is in W, size and hash
    git -C W add qs && git -C W commit -m "media: …" && git -C W push origin media
    GH_TOKEN=… python3 tools/qs_media.py check --remote   # as a node takes them: the key of the club, read only
    python3 tools/build_payload.py                        # the manifest goes to the nodes with the next release

The files go first, the manifest (a release) after them: a node asks only for what its own manifest names, and a name
carries the hash — so an old release keeps working while its files stay in the branch. A new clip: one line in
«clips» of the manifest (id, stage, title ru/en; «modes» when only one rail of the wizard has it) and ``add``; no code
changes — the head of every stage asks for its clips.
"""

import argparse
import hashlib
import http.server
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import urllib.parse

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "lib"))

from kaskad.panel import media, routes  # noqa: E402

STATIC = os.path.join(ROOT, "lib", "kaskad", "panel", "static")
SUBDIR = "qs"
SPEC = re.compile(r"([a-z][a-z0-9]{0,15}):(ru|en)=(.+)")


# ── MP4: what the browser needs to know, read from the boxes ────────────────

def boxes(buf, start, end):
    """(type, body start, body end) of the boxes in buf[start:end]."""
    i = start
    while i + 8 <= end:
        size, kind = struct.unpack(">I4s", buf[i:i + 8])
        head = 8
        if size == 1:
            size, head = struct.unpack(">Q", buf[i + 8:i + 16])[0], 16
        elif size == 0:
            size = end - i
        if size < head or i + size > end:
            raise ValueError("broken box %r at %d" % (kind, i))
        yield kind.decode("latin-1"), i + head, i + size
        i += size


def _child(buf, span, name):
    for k, a, b in boxes(buf, span[0], span[1]):
        if k == name:
            return a, b
    return None


def _hevc(c):
    """«hvc1.1.6.L120.90» of an hvcC body (ISO/IEC 14496-15 E.3)."""
    space, tier, profile = c[1] >> 6, (c[1] >> 5) & 1, c[1] & 31
    compat = int("{:032b}".format(struct.unpack(">I", bytes(c[2:6]))[0])[::-1], 2)
    cons = bytearray(c[6:12])
    while cons and cons[-1] == 0:
        cons.pop()
    return "hvc1.%s%d.%X.%s%d%s" % (("", "A", "B", "C")[space], profile, compat, "H" if tier else "L", c[12],
                                    "".join(".%02X" % x for x in cons))


def _aac(buf, span):
    """«mp4a.40.2» of an esds box (the audio object type of its DecoderSpecificInfo); AAC-LC when it is not there."""
    try:
        i = span[0] + 4

        def tag(want):
            nonlocal i
            if buf[i] != want:
                raise ValueError("esds")
            i += 1
            n = 0
            for _ in range(4):
                b = buf[i]
                i += 1
                n = (n << 7) | (b & 0x7F)
                if not b & 0x80:
                    break
            return n

        tag(0x03)
        flags = buf[i + 2]
        i += 3 + (2 if flags & 0x80 else 0) + (2 if flags & 0x20 else 0)
        if flags & 0x40:
            i += 1 + buf[i]
        tag(0x04)
        oti = buf[i]
        i += 13
        tag(0x05)
        aot = buf[i] >> 3
        if aot == 31:
            aot = 32 + (((buf[i] & 7) << 3) | (buf[i + 1] >> 5))
        return "mp4a.%X.%d" % (oti, aot)
    except (IndexError, ValueError):
        return "mp4a.40.2"


def probe(buf):
    """What an MP4 is: ``{"codec": "hevc" | "h264", "codecs", "duration", "faststart", "width", "height"}``.
    ValueError says what is wrong with it."""
    top = list(boxes(buf, 0, len(buf)))
    names = [k for k, _, _ in top]
    if "moov" not in names or "mdat" not in names:
        raise ValueError("not an MP4 (no moov or no mdat)")
    out = {"faststart": names.index("moov") < names.index("mdat"), "duration": 0.0}
    moov = next((a, b) for k, a, b in top if k == "moov")
    video = audio = None
    for k, a, b in boxes(buf, moov[0], moov[1]):
        if k == "mvhd":
            if buf[a] == 1:
                scale, dur = struct.unpack(">IQ", buf[a + 20:a + 32])
            else:
                scale, dur = struct.unpack(">II", buf[a + 12:a + 20])
            out["duration"] = round(dur / float(scale), 3) if scale else 0.0
        elif k == "trak":
            span = (a, b)
            for name in ("mdia", "minf", "stbl", "stsd"):
                span = _child(buf, span, name) if span else None
            if not span:
                continue
            entry = next(boxes(buf, span[0] + 8, span[1]), None)
            if entry is None:
                continue
            kind, ea, eb = entry
            if kind in ("avc1", "avc3", "hvc1", "hev1") and video is None:
                out["width"], out["height"] = struct.unpack(">HH", buf[ea + 24:ea + 28])
                if kind == "hev1":
                    raise ValueError("HEVC is tagged hev1 — Safari will not play it; re-mux: "
                                     "ffmpeg -i in.mp4 -c copy -tag:v hvc1 -movflags +faststart out.mp4")
                conf = _child(buf, (ea + 78, eb), "avcC" if kind.startswith("avc") else "hvcC")
                if conf is None:
                    raise ValueError("no codec configuration in the %s track" % kind)
                c = buf[conf[0]:conf[1]]
                if kind.startswith("avc"):
                    out["codec"], video = "h264", "avc1.%02x%02x%02x" % (c[1], c[2], c[3])
                else:
                    out["codec"], video = "hevc", _hevc(c)
            elif kind == "mp4a" and audio is None:
                esds = _child(buf, (ea + 28, eb), "esds")
                audio = _aac(buf, esds) if esds else "mp4a.40.2"
    if video is None:
        raise ValueError("no H.264 or HEVC video track")
    if out["duration"] <= 0:
        raise ValueError("no duration")
    out["codecs"] = video + (", " + audio if audio else "")
    return out


# ── the manifest as a file ──────────────────────────────────────────────────

def read_manifest(path):
    with open(path, encoding="utf-8") as f:
        doc = json.load(f)
    media.parse(doc)                                 # ValueError names the line
    return doc


def write_manifest(path, doc):
    """One clip and one file per line (a diff shows what changed); checked the way the panel reads it first."""
    media.parse(doc)
    order = dict((c["id"], i) for i, c in enumerate(doc["clips"]))
    kinds = {"hevc": 0, "h264": 1, "poster": 2}
    files = sorted(doc["files"], key=lambda f: (order[f["id"]], f["lang"] != "ru", kinds[f["codec"]]))

    def row(d, keys):
        return "{" + ", ".join("%s: %s" % (json.dumps(k), json.dumps(d[k], ensure_ascii=False)) for k in keys if k in d) + "}"

    lines = ["{", ' "schema": %d,' % doc["schema"], ' "ref": %s,' % json.dumps(doc["ref"]), ' "clips": [']
    lines.append(",\n".join("  " + row(c, ("id", "stage", "modes", "title")) for c in doc["clips"]))
    lines.append(' ],')
    if files:
        lines.append(' "files": [')
        lines.append(",\n".join("  " + row(f, ("id", "lang", "codec", "codecs", "duration", "bytes", "sha256", "path"))
                                for f in files))
        lines.append(' ]')
    else:
        lines.append(' "files": []')
    lines.append("}")
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    os.replace(tmp, path)


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _poster(src, at):
    """JPEG bytes of the frame at ``at`` s, 960 px wide, within the limit of the panel; None without ffmpeg."""
    ff = shutil.which("ffmpeg")
    if not ff:
        return None
    for q in (4, 8, 14, 22):
        with tempfile.TemporaryDirectory() as d:
            dst = os.path.join(d, "p.jpg")
            r = subprocess.run([ff, "-v", "error", "-y", "-ss", "%.3f" % at, "-i", src, "-frames:v", "1",
                                "-vf", "scale=960:-2", "-q:v", str(q), dst], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            if r.returncode != 0 or not os.path.exists(dst):
                raise SystemExit("ffmpeg could not make a poster of %s: %s" % (src, r.stderr.decode("utf-8", "replace")[-300:]))
            with open(dst, "rb") as f:
                data = f.read()
        if len(data) <= media.MAX_POSTER:
            return data
    raise SystemExit("the poster of %s does not fit %d bytes" % (src, media.MAX_POSTER))


def _image(data):
    """"jpg" | "webp" by the first bytes of a ready poster, None — not a picture the panel serves."""
    if data[:3] == b"\xff\xd8\xff":
        return "jpg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    return None


def cmd_add(a):
    shipped = os.path.join(ROOT, "lib", "kaskad", "panel", "media.json")
    if os.path.exists(a.manifest):
        doc = read_manifest(a.manifest)
    else:
        doc = dict(read_manifest(shipped), files=[])
        print("new manifest %s — the clips of %s" % (a.manifest, os.path.relpath(shipped, ROOT)))
    known = set(c["id"] for c in doc["clips"])
    dst_dir = os.path.join(a.out, SUBDIR)
    os.makedirs(dst_dir, exist_ok=True)
    stale, postered = [], set()
    specs = []
    for spec in a.clips:
        m = SPEC.fullmatch(spec)
        if not m:
            raise SystemExit("not ID:LANG=FILE: %s" % spec)
        if m.group(1) not in known:
            raise SystemExit("the manifest has no clip «%s»: add it to «clips» (id, stage, title ru/en) first" % m.group(1))
        specs.append(m.groups())

    def put(entry, data, ext):
        name = "%s-%s-%s-%s.%s" % (entry["id"], entry["lang"], entry["codec"], _sha(data)[:12], ext)
        entry.update(bytes=len(data), sha256=_sha(data), path="%s/%s" % (SUBDIR, name))
        with open(os.path.join(dst_dir, name), "wb") as f:
            f.write(data)
        for old in [f for f in doc["files"] if (f["id"], f["lang"], f["codec"]) == (entry["id"], entry["lang"], entry["codec"])]:
            doc["files"].remove(old)
            if old["path"] != entry["path"]:
                stale.append(old["path"])
        doc["files"].append(entry)
        print("  %-14s %9d bytes  %s  %s" % (media.file_key(entry["id"], entry["lang"], entry["codec"]), len(data),
                                             entry["sha256"][:12], entry.get("codecs", "")))

    for cid, lang, src in specs:                         # ready posters first: no frame is cut for their clips
        if not src.lower().endswith((".jpg", ".jpeg", ".webp")):
            continue
        if os.path.getsize(src) > media.MAX_POSTER:
            raise SystemExit("%s: more than the %d bytes the panel takes for a poster" % (src, media.MAX_POSTER))
        with open(src, "rb") as f:
            data = f.read()
        ext = _image(data)
        if ext is None:
            raise SystemExit("%s: neither a JPEG nor a WebP" % src)
        print("%s (poster)" % src)
        put({"id": cid, "lang": lang, "codec": "poster"}, data, ext)
        postered.add((cid, lang))
    for cid, lang, src in specs:
        if src.lower().endswith((".jpg", ".jpeg", ".webp")):
            continue
        size = os.path.getsize(src)
        if size > media.MAX_FILE:
            raise SystemExit("%s: %d bytes — more than the %d the panel takes; encode it smaller" % (src, size, media.MAX_FILE))
        with open(src, "rb") as f:
            data = f.read()
        try:
            info = probe(data)
        except (ValueError, struct.error, IndexError) as e:
            raise SystemExit("%s: %s" % (src, e))
        if not info["faststart"]:
            raise SystemExit("%s: «moov» is after «mdat» — the browser would download the whole file before the first "
                             "frame; re-mux: ffmpeg -i in.mp4 -c copy -movflags +faststart out.mp4" % src)
        if not 0 < info["duration"] <= media.MAX_DURATION:
            raise SystemExit("%s: duration %s s" % (src, info["duration"]))
        print("%s (%s, %dx%d, %.1f s)" % (src, info["codec"], info.get("width", 0), info.get("height", 0), info["duration"]))
        put({"id": cid, "lang": lang, "codec": info["codec"], "codecs": info["codecs"], "duration": info["duration"]}, data, "mp4")
        if not a.no_poster and (cid, lang) not in postered:
            jpg = _poster(src, min(a.poster_at, info["duration"] / 2))
            if jpg is None:
                print("  no ffmpeg here — no poster for %s-%s (the player shows a dark frame until the clip comes)" % (cid, lang))
            else:
                put({"id": cid, "lang": lang, "codec": "poster"}, jpg, "jpg")
            postered.add((cid, lang))
    write_manifest(a.manifest, doc)
    print("manifest: %s (%d files)" % (a.manifest, len(doc["files"])))
    for p in sorted(set(stale)):
        print("no longer in the manifest — delete from the branch: %s" % p)
    return 0


def cmd_check(a):
    doc = read_manifest(a.manifest)
    m = media.parse(doc)
    bad = 0
    print("%s: ref «%s», %d clips, %d files" % (a.manifest, m.ref, len(m.clips), len(m.files)))
    for c in m.clips:
        for lang in media.LANGS:
            have = [codec for codec in media.VIDEO + (media.POSTER,) if media.file_key(c.id, lang, codec) in m.files]
            note = ""
            if have and "h264" not in have:
                note = "  ← no H.264: Firefox and Chrome without an HEVC decoder will not play it"
            print("  %-4s %-10s %s  %s%s" % (c.id, c.stage + (":" + "|".join(c.modes) if c.modes else ""), lang,
                                            ", ".join(have) or "—", note))
    if a.remote:
        media.use(m)
    for key in sorted(m.files):
        f = m.files[key]
        why = ""
        if a.dir:
            try:
                with open(os.path.join(a.dir, f.path), "rb") as fh:
                    data = fh.read()
                if len(data) != f.bytes or _sha(data) != f.sha256:
                    why = "another file (size or SHA-256)"
                elif f.codec in media.VIDEO:
                    info = probe(data)
                    if not info["faststart"] or info["codec"] != f.codec or info["codecs"] != f.codecs:
                        why = "not what the manifest says: %s, faststart %s" % (info["codecs"], info["faststart"])
            except (OSError, ValueError, struct.error, IndexError) as e:
                why = str(e)
        elif a.remote:
            try:
                media.data(key)
            except media.MediaError as e:
                why = "GitHub: %s" % e.reason
        if a.dir or a.remote:
            print("  %-16s %s" % (key, "OK" if not why else "FAIL — " + why))
            bad += bool(why)
    return 1 if bad else 0


# ── the stand of the developer ──────────────────────────────────────────────

MEDIA_PATH = re.compile(r"^/setup/api/setup/media(?:/([a-z0-9-]{1,40}))?$")


def make_handler(root):
    root = os.path.realpath(root)

    def local(f, ref, probe=False):
        """kaskad.panel.media._remote of the stand: the file of the manifest from the folder, never GitHub."""
        path = os.path.realpath(os.path.join(root, f.path))
        if os.path.commonpath([root, path]) != root:
            raise media.MediaError("missing")
        try:
            with open(path, "rb") as fh:
                return b"" if probe else fh.read(f.bytes + 1)
        except OSError:
            raise media.MediaError("missing")

    media._remote = local

    class Handler(http.server.SimpleHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def __init__(self, *args, **kw):
            super().__init__(*args, directory=STATIC, **kw)

        def log_message(self, fmt, *args):
            if MEDIA_PATH.match(urllib.parse.urlsplit(self.path).path):
                sys.stderr.write("%s  %s\n" % (self.headers.get("Range") or "-", fmt % args))

        def do_GET(self):
            u = urllib.parse.urlsplit(self.path)
            m = MEDIA_PATH.match(u.path)
            if not m:
                self.close_connection = True         # the plain files: one request per connection, as http.server
                return super().do_GET()
            headers = dict((k.lower(), v) for k, v in self.headers.items())
            try:
                if m.group(1) is None:
                    q = urllib.parse.parse_qs(u.query)
                    stage, mode = q.get("stage", [""])[0], q.get("mode", [None])[0]   # mode: the mock says its rail
                    lang = "en" if headers.get("x-kaskad-lang") == "en" else "ru"
                    resp = routes.json_response({"ok": True, "clips": media.listing(lang, stage, "api/setup/media/", mode=mode)})
                else:
                    resp = media.respond(m.group(1), headers)
            except routes.HttpError as e:
                resp = routes.error_response(e)
            raw = isinstance(resp, routes.RawStream)
            self.send_response(resp.status)
            for k, v in resp.headers.items():
                self.send_header(k, v)
            if resp.status != 304:
                self.send_header("Content-Length", str(resp.length if raw else len(resp.body)))
            self.end_headers()
            if raw:
                try:
                    resp.write_fn(lambda data, timeout=None: None if self.command == "HEAD" else self.wfile.write(data))
                except OSError:
                    self.close_connection = True     # the player dropped the connection (a seek)
            elif self.command != "HEAD":
                self.wfile.write(resp.body)

        do_HEAD = do_GET

    return Handler


def cmd_serve(a):
    path = a.manifest or os.path.join(a.dir, "media.json")
    media.use(media.parse(read_manifest(path)))
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", a.port), make_handler(a.dir))
    srv.daemon_threads = True
    print("manifest: %s, files: %s" % (path, a.dir))
    print("http://127.0.0.1:%d/setup/index.html?mock=1&media=1" % srv.server_address[1], flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


def main(argv=None):
    shipped = os.path.join(ROOT, "lib", "kaskad", "panel", "media.json")
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = p.add_subparsers(dest="cmd")
    s = sub.add_parser("add")
    s.add_argument("--manifest", default=shipped)
    s.add_argument("--out", required=True)
    s.add_argument("--poster-at", type=float, default=1.0)
    s.add_argument("--no-poster", action="store_true")
    s.add_argument("clips", nargs="+", metavar="ID:LANG=FILE")
    s = sub.add_parser("check")
    s.add_argument("--manifest", default=shipped)
    s.add_argument("--dir")
    s.add_argument("--remote", action="store_true")
    s = sub.add_parser("serve")
    s.add_argument("--dir", required=True)
    s.add_argument("--manifest")
    s.add_argument("--port", type=int, default=8765)
    a = p.parse_args(argv)
    if a.cmd is None:
        p.print_help()
        return 2
    try:
        return {"add": cmd_add, "check": cmd_check, "serve": cmd_serve}[a.cmd](a)
    except (OSError, ValueError) as e:
        print("qs_media: %s" % e, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
