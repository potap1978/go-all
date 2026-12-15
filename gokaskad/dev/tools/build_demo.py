#!/usr/bin/env python3
"""Kaskad K-3 public demo: a static site for GitHub Pages (repository k-3-demo) — the landing page, the installer as a
terminal replay, the Quick Start wizard and the panel, both on their fake backends (the dev mocks of the panel). Only
the front end: no server code, installer, core, licensing or Python goes into it.

    python3 tools/build_demo.py --out DIR [--media DIR | --no-media] [--no-minify] [--repo-url URL] [--guide-url URL]
    python3 tools/build_demo.py --scan DIR      the privacy scan of a built demo only

--out      the folder of the site. It is emptied first — only when it is empty or a build of this script (the file
           .k3-demo-build); .git, CNAME and README.md of the repository stay.
--media    the worktree of the branch ``media`` (clips of the wizard, ../wt-media by default): the files the manifest
           (lib/kaskad/panel/media.json) names are copied with their size and SHA-256 checked. --no-media — no clips:
           the wizard shows no video plaques (as a node without GitHub).
--no-minify  keep JS and CSS as they are (esbuild is not needed then; for the tests).

Minifying: esbuild — $ESBUILD, then esbuild in PATH, then the copy npx keeps (~/.npm/_npx/*/node_modules/.bin).

How the demo works (tools/demo/README.md has the details):
  app/            the static files of the panel (lib/kaskad/panel/static) with the fake backend always on — PATCHES
                  below (each must match exactly once: a change of the product fails the build, not the demo);
  demo/pre.js     the first script of every page: language and theme of the demo, the hooks of the fake backends
                  (video clips of the wizard, the address of the panel);
  demo/bar.js     the strip «Демо: данные выдуманы» with the pages, RU/EN and the theme — on every page;
  index.html      the landing page, install/ — the replay of tools/demo/install-replay.json
                  (python3 tools/demo/gen_install_replay.py makes it from the strings of install.sh).
Every page has the CSP of the panel (lib/kaskad/panel/server.py) as a <meta>; nothing is asked from another site.
"""

import argparse
import glob
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STATIC = os.path.join(ROOT, "lib", "kaskad", "panel", "static")
MANIFEST = os.path.join(ROOT, "lib", "kaskad", "panel", "media.json")
SITE = os.path.join(ROOT, "tools", "demo", "site")
REPLAY = os.path.join(ROOT, "tools", "demo", "install-replay.json")
MARK = ".k3-demo-build"
KEEP = {".git", "CNAME", "README.md", MARK}

# CSP of the panel (lib/kaskad/panel/server.py CSP) without frame-ancestors: a <meta> cannot carry it
CSP = ("default-src 'self'; img-src 'self' data:; style-src 'self'; script-src 'self'; connect-src 'self'; "
       "base-uri 'none'; form-action 'self'; object-src 'none'")

# files of the panel that stay out: the scene recorded on a live node (scrubbed, but not made up), the developer's
# bar of the wizard, the component sheet of the developer, the page of a user (its own API, no mock), caches
EXCLUDE = [re.compile(p) for p in (
    r"^dev-mock-scene[^/]*\.js$", r"^setup/dev-view-setup\.(js|css)$", r"^pages/dev-kit[^/]*$",
    r"^user(\.html|\.js|\.css|-i18n-(ru|en)\.js)$", r"^miniapp/",  # Telegram requires a live backend
    r"(^|/)__pycache__(/|$)", r"(^|/)\.[^/]+$", r"\.(py|pyc|md)$",
)]
KEEP_MD = {"fonts/SOURCES.md"}
# folders the server gives under another path (lib/kaskad/panel/server.py): icons of the apps — /static/apps/<id>.png
# (the panel and the wizard ask iconBase «static/» / «../static/»)
ROUTED = {"apps": "static/"}

# The demo hooks in the product code: (file, old, new). «old» must be found exactly once.
PATCHES = [
    # the fake backend always on (the product: only with ?mock=1)
    ("app.js", 'let MOCK = !TELEGRAM && QS.get("mock") === "1";', "let MOCK = true;"),
    # The product can fall back to its API if the mock is missing. A static demo must stop instead.
    ("app.js", 'catch (e) { MOCK = false; try { console.warn("dev-mock.js not found — using the real API"); } catch (x) { /* консоли нет */ } }',
     'catch (e) { return window.KaskadDemo.unavailable(); }\n      if (!window.KASKAD_MOCK) return window.KaskadDemo.unavailable();'),
    # sections of the developer (component sheet) stay hidden, as in the product
    ("app.js", "(!s.dev || MOCK)", "!s.dev"),
    # no debug handle on window
    ("app.js", "if (MOCK) window.KASKAD_DEBUG = { S, R };", ""),
    # the wizard: the fake backend on any host (the product: only localhost with ?mock=1)
    ("setup/setup.js", 'let MOCK = DEV && QS.get("mock") === "1";', "let MOCK = true;"),
    ("setup/setup.js", '.then(boot, () => { MOCK = false; boot(); });',
     '.then(() => window.KASKAD_SETUP_MOCK ? boot() : window.KaskadDemo.unavailable(), window.KaskadDemo.unavailable);'),
    # Never prompt for a real private key or put a PEM header into an asset of the public demo.
    ("i18n-ru.js", '"gh.sshKeyPh": "ключ OpenSSH: -----BEGIN OPENSSH PRIVATE KEY-----"',
     '"gh.sshKeyPh": "Демо. Не вводите настоящий ключ OpenSSH"'),
    ("i18n-en.js", '"gh.sshKeyPh": "-----BEGIN OPENSSH PRIVATE KEY-----"',
     '"gh.sshKeyPh": "Demo. Do not enter a real OpenSSH key"'),
    # without the developer's bar of stages (dev-view-setup.js is not in the demo)
    ("setup/setup.js", '.then(() => load("dev-view-setup.js").catch(() => null))', ""),
    # «Finish» of the wizard opens the panel of the demo with its tour (the mock showed «the wizard is closed»)
    ("setup/setup.js", 'if (MOCK) { showSys("closed"); return; }',
     'if (MOCK) { location.assign((window.KaskadDemo && window.KaskadDemo.panelIntro) || url); return; }'),
]

TEXT_EXT = (".html", ".js", ".css", ".json", ".txt", ".md", ".svg")


def fail(msg):
    print("build_demo: " + msg, file=sys.stderr)
    sys.exit(1)


def product_version():
    with open(os.path.join(ROOT, "install.sh"), encoding="utf-8", errors="replace") as f:
        for i, line in enumerate(f):
            m = re.match(r'^KASKAD_VERSION="([0-9.]+)"\s*$', line)
            if m:
                return m.group(1)
            if i > 40:
                break
    fail("KASKAD_VERSION is not in the first lines of install.sh")


def git_sha():
    try:
        return subprocess.run(["git", "-C", ROOT, "rev-parse", "--short=8", "HEAD"], capture_output=True, text=True,
                              check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return "nogit"


# ── the folder of the site ──────────────────────────────────────────────────

def prepare_out(out):
    if os.path.exists(out) and not os.path.isdir(out):
        fail("%s is not a folder" % out)
    os.makedirs(out, exist_ok=True)
    names = [n for n in os.listdir(out) if n not in (".DS_Store",)]
    marker = os.path.join(out, MARK)
    if names and (not os.path.isfile(marker) or os.path.islink(marker)):
        fail("%s is not empty and not a demo build (no %s) — refusing to empty it" % (out, MARK))
    for n in names:
        if n in KEEP:
            continue
        p = os.path.join(out, n)
        if os.path.isdir(p) and not os.path.islink(p):
            shutil.rmtree(p)
        else:
            os.remove(p)
    with open(os.path.join(out, MARK), "w", encoding="utf-8") as f:
        f.write("made by tools/build_demo.py of Kaskad — the whole folder is rebuilt each time\n")


def excluded(rel):
    if rel in KEEP_MD:
        return False
    return any(p.search(rel) for p in EXCLUDE)


def copy_static(app):
    n = 0
    for base, dirs, files in os.walk(STATIC):
        dirs.sort()
        for name in sorted(files):
            src = os.path.join(base, name)
            rel = os.path.relpath(src, STATIC).replace(os.sep, "/")
            if excluded(rel):
                continue
            if os.path.islink(src):
                fail("unexpected symlink in panel assets: %s" % rel)
            dst = os.path.join(app, ROUTED.get(rel.split("/")[0], "") + rel)
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.copyfile(src, dst)
            n += 1
    return n


def apply_patches(app):
    for rel, old, new in PATCHES:
        p = os.path.join(app, rel)
        with open(p, encoding="utf-8") as f:
            text = f.read()
        k = text.count(old)
        if k != 1:
            fail("patch of %s: %r found %d times (must be 1) — the product changed, update PATCHES" % (rel, old, k))
        with open(p, "w", encoding="utf-8") as f:
            f.write(text.replace(old, new))


def page_html(path, ver, depth, title, extra_head="", extra_body=""):
    """The panel's index.html or the wizard's: version, no language of a server, CSP, the demo scripts and strip."""
    up = "../" * depth
    with open(path, encoding="utf-8") as f:
        text = f.read()
    text = re.sub(r"<!--.*?-->\s*", "", text, flags=re.S)
    text = text.replace("__KASKAD_V__", ver).replace('lang="__KASKAD_LANG__"', 'lang="" data-demo=""')
    if "__KASKAD_" in text:
        fail("%s: an unknown placeholder __KASKAD_…__ is left" % path)
    head = ('<meta http-equiv="Content-Security-Policy" content="%s">\n  ' % CSP)
    text, k = re.subn(r'(<meta charset="utf-8">\s*)', r"\1" + head.replace("\\", "\\\\"), text, count=1)
    if k != 1:
        fail("%s: no <meta charset>" % path)
    text, k = re.subn(r"<title>[^<]*</title>", "<title>%s</title>" % title, text, count=1)
    if k != 1:
        fail("%s: no <title>" % path)
    pre = ('<script src="%sdemo/pre.js?v=%s"></script>\n  <script src="%sdemo/data.js?v=%s"></script>\n  '
           % (up, ver, up, ver))
    k = text.count("<script src=")
    if k < 1:
        fail("%s: no first <script src=…> for pre.js" % path)
    text = text.replace("<script src=", pre + "<script src=", 1)
    css = '  <link rel="stylesheet" href="%sdemo/demo.css?v=%s">\n%s</head>' % (up, ver, extra_head)
    text = text.replace("</head>", css, 1)
    bar = '  <script defer src="%sdemo/bar.js?v=%s"></script>\n%s</body>' % (up, ver, extra_body)
    text = text.replace("</body>", bar, 1)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


# ── video clips of the wizard ───────────────────────────────────────────────

VIDEO = ("hevc", "h264")         # HEVC first, H.264 the fallback — as kaskad.panel.media.listing


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def copy_media(app, media_dir):
    """Copies the files of the manifest, checks size and hash; returns {stage: [clip]} for demo/media.js."""
    with open(MANIFEST, encoding="utf-8") as f:
        man = json.load(f)
    files = {}
    total = 0
    for fl in man.get("files", []):
        rel = fl["path"]
        if not re.match(r"^qs/[a-z0-9-]+\.(mp4|jpg|webp)$", rel):
            fail("media.json: odd path %r" % rel)
        if media_dir:
            src = os.path.join(media_dir, rel)
            if not os.path.isfile(src):
                fail("clip %s is not in %s" % (rel, media_dir))
            if os.path.getsize(src) != fl["bytes"] or sha256(src) != fl["sha256"]:
                fail("clip %s: size or SHA-256 differs from media.json" % rel)
            dst = os.path.join(app, "media", rel)
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.copyfile(src, dst)
            total += fl["bytes"]
        files[(fl["id"], fl["lang"], fl["codec"])] = fl
    stages = {}
    if not media_dir:
        return stages, 0
    for c in man.get("clips", []):
        for lang in ("ru", "en"):
            vids = [files[(c["id"], lang, k)] for k in VIDEO if (c["id"], lang, k) in files]
            if not vids:
                continue
            poster = files.get((c["id"], lang, "poster"))
            stages.setdefault(c["stage"], []).append({
                "id": c["id"], "lang": lang, "modes": c.get("modes") or [], "stage": c["stage"],
                "title": c["title"][lang], "dur": int(round(vids[0]["duration"])),
                "poster": ("media/" + poster["path"]) if poster else None,
                "sources": [{"src": "media/" + v["path"], "type": 'video/mp4; codecs="%s"' % v["codecs"]} for v in vids],
            })
    return stages, total


# ── pages of the demo itself ─────────────────────────────────────────────────

def site_pages(out, ver, stages, replay, links):
    demo = os.path.join(out, "demo")
    os.makedirs(demo, exist_ok=True)
    for name in sorted(os.listdir(SITE)):
        src = os.path.join(SITE, name)
        if name.endswith(".html"):
            continue
        shutil.copyfile(src, os.path.join(demo, name))
    data = {"ver": ver.split("-")[0], "build": ver, "media": stages, "links": links}
    with open(os.path.join(demo, "data.js"), "w", encoding="utf-8") as f:
        f.write("/* Kaskad K-3 demo: generated by tools/build_demo.py — do not edit */\n")
        f.write("window.KASKAD_DEMO_DATA = %s;\n" % json.dumps(data, ensure_ascii=False, separators=(",", ":")))
    with open(os.path.join(demo, "replay-data.js"), "w", encoding="utf-8") as f:
        f.write("/* Kaskad K-3 demo: the installer replay, tools/demo/install-replay.json — do not edit */\n")
        f.write("window.KASKAD_REPLAY = %s;\n" % json.dumps({"ru": replay["ru"], "en": replay["en"],
                                                            "version": replay.get("version", "")},
                                                           ensure_ascii=False, separators=(",", ":")))
    for name, dst in (("index.html", "index.html"), ("install.html", os.path.join("install", "index.html"))):
        with open(os.path.join(SITE, name), encoding="utf-8") as f:
            text = f.read()
        text = re.sub(r"<!--.*?-->\s*", "", text, flags=re.S)
        text = text.replace("__V__", ver).replace("__CSP__", CSP)
        if "__" in re.sub(r"[a-z]__[a-z]", "", text) and re.search(r"__[A-Z]+__", text):
            fail("%s: a placeholder __…__ is left" % name)
        p = os.path.join(out, dst)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8") as f:
            f.write(text)
    with open(os.path.join(out, ".nojekyll"), "w", encoding="utf-8") as f:
        f.write("")
    readme = os.path.join(out, "README.md")            # the repository's own README stays once it is there
    if not os.path.exists(readme):
        shutil.copyfile(os.path.join(ROOT, "tools", "demo", "repo-README.md"), readme)


# ── minifying ─────────────────────────────────────────────────────────────────

def find_esbuild():
    cands = [os.environ.get("ESBUILD", ""), shutil.which("esbuild") or ""]
    cands += sorted(glob.glob(os.path.expanduser("~/.npm/_npx/*/node_modules/.bin/esbuild")))
    for c in cands:
        if c and os.path.isfile(c) and os.access(c, os.X_OK):
            return c
    return None


def minify(out):
    es = find_esbuild()
    if not es:
        fail("esbuild is not found ($ESBUILD, PATH, ~/.npm/_npx) — install it or build with --no-minify")
    todo = []
    for base, _dirs, files in os.walk(out):
        if os.path.relpath(base, out).split(os.sep)[0] in (".git", "media"):
            continue
        for name in files:
            if name.endswith((".js", ".css")):
                todo.append(os.path.join(base, name))
    before = sum(os.path.getsize(p) for p in todo)
    for i in range(0, len(todo), 200):
        part = todo[i:i + 200]
        r = subprocess.run([es] + part + ["--minify", "--charset=utf8", "--legal-comments=none", "--log-level=error",
                                          "--outdir=" + out, "--outbase=" + out, "--allow-overwrite"],
                           capture_output=True, text=True)
        if r.returncode != 0:
            fail("esbuild: " + (r.stderr or r.stdout).strip()[-2000:])
    after = sum(os.path.getsize(p) for p in todo)
    return len(todo), before, after


# ── privacy scan ─────────────────────────────────────────────────────────────

IP4 = re.compile(r"(?<![\w.])(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})(?![\w.]*\d)")
IP6 = re.compile(r"(?<![\w:.])((?:[0-9a-fA-F]{1,4}:){2,7}(?::|[0-9a-fA-F]{1,4})(?:/\d{1,3})?|"
                 r"(?:[0-9a-fA-F]{1,4}:){1,6}:(?:[0-9a-fA-F]{1,4}(?::[0-9a-fA-F]{1,4})*)?)(?![\w:])")
EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")
SECRETS = [
    ("github token", re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}|\bgithub_pat_[A-Za-z0-9_]{20,}")),
    # a whole key (the mock of «Add an exit node» builds one of random hex at run time: only its prefix is in the code)
    ("ssh key", re.compile(r"\bssh-(?:rsa|ed25519|dss) AAAA[0-9A-Za-z+/]{60,}|ecdsa-sha2-nistp\d+ AAAA[0-9A-Za-z+/]{60,}")),
    ("private key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("telegram bot token", re.compile(r"\b\d{8,10}:AA[0-9A-Za-z_-]{30,}\b")),
    ("anthropic/openai key", re.compile(r"\bsk-(?:ant-)?[A-Za-z0-9_-]{20,}")),
    ("user page token", re.compile(r"/p/[A-Za-z0-9_-]{16,}")),
    ("local path", re.compile(r"/Users/[a-z]|/home/[a-z][a-z0-9_-]*/|\\Users\\")),
]
# version numbers look like IPv4: Kaskad's own (3.3.7.22 — 3.3.<0-9>.<n>), the minimal versions of client apps the
# texts name (VERSIONS — add a new one here when the scan names it and the text says «version»), or the text around
# them says so (minified code keeps no context: those go to VERSIONS)
VERSION_CTX = re.compile(r"(?:Kaskad|kaskad|версии|версия|version|Version|[vV]|PRO|K-3|K‑3|goInstaller|xray|Xray|"
                         r"AmneziaVPN|AmneziaWG|WireGuard|nginx|Python|python)[\s:=\"'(]{0,3}$")
KASKAD_VER = re.compile(r"^3\.3\.[0-9]\.[0-9]{1,2}$")
VERSIONS = {"4.8.8.3", "4.8.12.9", "5.0.1.5"}            # AmneziaVPN «4.8.8.3 or later» (issue_os catalog)


def ip4_ok(o):
    a, b, c, d = o
    if any(x > 255 for x in o):
        return "not an address"
    if (a, b, c) in ((192, 0, 2), (198, 51, 100), (203, 0, 113)):
        return "documentation"
    if a in (0, 10, 127) or a >= 224 or (a == 169 and b == 254) or (a == 172 and 16 <= b <= 31) \
            or (a == 192 and b == 168) or (a == 100 and 64 <= b <= 127) or (a == 198 and b in (18, 19)) \
            or (a, b, c, d) == (255, 255, 255, 255):
        return "private/special"
    if (a, b, c, d) in ((1, 1, 1, 1), (1, 0, 0, 1), (8, 8, 8, 8), (8, 8, 4, 4), (9, 9, 9, 9), (149, 112, 112, 112),
                        (77, 88, 8, 8), (77, 88, 8, 1), (94, 140, 14, 14), (208, 67, 222, 222)):
        return "public DNS resolver"
    return None


def ip6_ok(s):
    x = s.lower().split("/")[0]
    if x.startswith("2001:db8:") or x == "2001:db8::":
        return "documentation"
    if x.startswith(("fe80:", "fd", "fc", "ff0", "::")) or x in ("::1", "::"):
        return "private/special"
    if x.startswith(("2606:4700:4700::", "2001:4860:4860::", "2620:fe::", "2a02:6b8::feed:")):
        return "public DNS resolver"
    return None


def scan(out):
    """Every text file of the site: addresses outside documentation/private ranges, e-mails, keys, tokens, paths."""
    bad, notes = [], {}
    if not os.path.isdir(out):
        return ["scan target is not a directory"], notes
    for base, dirs, files in os.walk(out):
        dirs[:] = [d for d in dirs if d != ".git"]
        for name in files:
            p = os.path.join(base, name)
            rel = os.path.relpath(p, out)
            if not name.endswith(TEXT_EXT):
                if not name.endswith((".mp4", ".jpg", ".png", ".webp", ".woff2")) and name not in (MARK, ".nojekyll", "CNAME"):
                    bad.append("%s: unexpected file type" % rel)
                continue
            with open(p, encoding="utf-8", errors="replace") as f:
                text = f.read()
            for m in IP4.finditer(text):
                o = tuple(int(x) for x in m.groups())
                why = ip4_ok(o)
                if why is None and (KASKAD_VER.match(m.group(0)) or m.group(0) in VERSIONS
                                    or VERSION_CTX.search(text[max(0, m.start() - 14):m.start()])):
                    why = "version number"
                if why is None:
                    bad.append("%s: IPv4 at offset %d" % (rel, m.start()))
                else:
                    notes.setdefault("IPv4 " + why, set()).add(m.group(0))
            for m in IP6.finditer(text):
                s = m.group(1)
                groups = [g for g in s.split("/")[0].split(":") if g]
                # a global address: 2000::/3 and at least three groups (2a01:4f8::1); «10::5», «2000::/3» in the
                # texts and comments, times (10:30:00) are not addresses
                if len(groups) < 3 or not re.match(r"^[23][0-9a-fA-F]{3}$", groups[0]) or re.match(r"^\d+:\d+:\d+$", s):
                    if s.lower().startswith(("fd", "fe80", "2001:db8")):
                        notes.setdefault("IPv6 " + (ip6_ok(s) or "short"), set()).add(s)
                    continue
                why = ip6_ok(s)
                if why is None:
                    bad.append("%s: IPv6 at offset %d" % (rel, m.start()))
                else:
                    notes.setdefault("IPv6 " + why, set()).add(s)
            for m in EMAIL.finditer(text):
                dom = m.group(0).split("@")[1].lower()
                # An exact geosite tag in the public rules list, between two other known tags. Neither
                # this address elsewhere nor another address in this list gets an exception.
                if (rel in ("app/pages/rules-lists.js", "app/dev-mock.js") and m.group(0) == "jetbrains@grazie.ai"
                        and re.search(r'jetbrains@cdn(?: |",\s*")$', text[max(0, m.start() - 32):m.start()])
                        and re.match(r'(?: |",\s*")jsdelivr\.net\b', text[m.end():m.end() + 32])):
                    notes.setdefault("geosite tag", set()).add(rel)
                elif dom in ("example.com", "example.org", "example.net") or dom.endswith(
                        (".example.com", ".example.org", ".example.net", ".invalid", ".test", ".example")):
                    notes.setdefault("e-mail (example)", set()).add(m.group(0))
                elif re.search(r"\.(png|jpg|js|css|woff2|svg|mp4)$", dom) or "@media" in m.group(0):
                    continue
                else:
                    bad.append("%s: e-mail at offset %d" % (rel, m.start()))
            for what, rx in SECRETS:
                for m in rx.finditer(text):
                    bad.append("%s: %s at offset %d" % (rel, what, m.start()))
            for m in re.finditer(r"ssh-(?:rsa|ed25519|dss) [0-9A-Za-z+/]{0,59}(?![0-9A-Za-z+/])", text):
                notes.setdefault("ssh key prefix only (no key)", set()).add(rel)
            for m in re.finditer(r"anten-ka[^\s\"'<>)]*", text):
                notes.setdefault("anten-ka (public name)", set()).add(m.group(0)[:60])
    return bad, notes


def report_scan(bad, notes):
    for k in sorted(notes):
        vals = sorted(notes[k])
        print("  scan ok — %s: %d (%s%s)" % (k, len(vals), ", ".join(vals[:8]), " …" if len(vals) > 8 else ""))
    for b in bad:
        print("  SCAN FAIL " + b[:300])
    return not bad


# ── main ─────────────────────────────────────────────────────────────────────

def size_of(path):
    n = 0
    for base, dirs, files in os.walk(path):
        dirs[:] = [d for d in dirs if d != ".git"]
        n += sum(os.path.getsize(os.path.join(base, f)) for f in files)
    return n


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--out")
    ap.add_argument("--media", default=os.path.join(ROOT, "..", "wt-media"))
    ap.add_argument("--no-media", action="store_true")
    ap.add_argument("--no-minify", action="store_true")
    ap.add_argument("--repo-url", default="")
    ap.add_argument("--guide-url", default="")
    ap.add_argument("--scan", metavar="DIR")
    a = ap.parse_args(argv)
    if a.scan:
        ok = report_scan(*scan(os.path.abspath(a.scan)))
        print("scan: " + ("clean" if ok else "FOUND"))
        return 0 if ok else 1
    if not a.out:
        ap.error("--out DIR is required")
    for u in (a.repo_url, a.guide_url):
        if u and not re.match(r"^https://[A-Za-z0-9.-]+/[^\s\"'<>]*$", u):
            ap.error("links must be https:// addresses: %r" % u)
    out = os.path.realpath(a.out)
    root = os.path.realpath(ROOT)
    if os.path.commonpath([root, out]) in (root, out):
        ap.error("--out must be outside the repository")
    media_dir = None if a.no_media else os.path.abspath(a.media)
    if media_dir and not os.path.isdir(os.path.join(media_dir, "qs")):
        fail("no clips in %s/qs — give --media DIR (worktree of the branch media) or --no-media" % media_dir)

    pver = product_version()
    ver = "%s-demo-%s" % (pver, git_sha())
    with open(REPLAY, encoding="utf-8") as f:
        replay = json.load(f)
    if replay.get("version") != pver:
        print("  note: install-replay.json is of %s, the product is %s — python3 tools/demo/gen_install_replay.py"
              % (replay.get("version"), pver))

    prepare_out(out)
    app = os.path.join(out, "app")
    n = copy_static(app)
    apply_patches(app)
    page_html(os.path.join(app, "index.html"), ver, 1, "goKaskad K‑3 — демо")
    page_html(os.path.join(app, "setup", "index.html"), ver, 2, "goKaskad K‑3 — демо")
    stages, mbytes = copy_media(app, media_dir)
    links = {"repo": a.repo_url, "guide": a.guide_url}
    site_pages(out, ver, stages, replay, links)
    mins = minify(out) if not a.no_minify else None
    print("demo %s → %s" % (ver, out))
    print("  panel files: %d; clips: %d (%.1f MB)" % (n, sum(len(v) for v in stages.values()), mbytes / 1e6))
    if mins:
        print("  minified %d files: %.2f MB → %.2f MB" % (mins[0], mins[1] / 1e6, mins[2] / 1e6))
    total = size_of(out)
    print("  total %.1f MB (without clips %.1f MB)" % (total / 1e6, (total - mbytes) / 1e6))
    ok = report_scan(*scan(out))
    print("scan: " + ("clean" if ok else "FOUND — fix before publishing"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
