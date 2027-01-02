"""Ш2 — the package for a node (SPEC-exit-node-install-key К5, К0 п. 1 и 5, 7.2 п. 4): the gateway downloads
everything the node needs from the public monorepo of the series (no GitHub key: the repository is public; a key, if
the operator has one, is only used to raise the API limit) and builds the archives the node gets over SSH (Р4: the node
never goes to GitHub during the installation; the key never leaves the gateway).

    plan(products, refs, gh_key, net)   -> the components: the commit of each ref first (a refused key — E_GH_KEY
                                     before anything is downloaded), then the tree of that commit, the subdirectory of
                                     the component (goinstaller — the root, goamnezia — goamnezia/, goamnezia/dev/ for
                                     the dev ref), every file checked by its ``gopack.sha256``; gopack.json: the
                                     version, the contract 1, the modes and features of the key (else PkgError
                                     E_UNSUPPORTED)
    build(…)                      -> the files ``<name>.tar.gz`` and ``manifest.json`` (К5.2) in the package directory,
                                     with the SHA-256 of the manifest for the key

Components: ``goinstaller`` (always), ``goamnezia`` / ``govless`` (the key's products), ``govless-xui`` (the release
archive of 3X-UI named in goVLESS's ``deps``, checked by its sum), ``shield-lists`` (the lists of the protection from
the open repository of goInstaller's ``deps`` — without the key: a foreign repository gets no key), ``site-template``
(К0 п. 1, 5: a site of the product's ``templates_catalog.json`` — random or the chosen id ≤ 64 — its page directory,
the service files out, broken pages refused, ``.template-id`` beside). Everything downloaded is foreign input: only
regular files, relative paths, limits of size and number."""

import concurrent.futures
import gzip
import hashlib
import io
import json
import os
import random
import re
import tarfile
import time
import urllib.error
import urllib.request

from ... import ghkey
from . import kik

REPO = "potap1978/go-all"           # публичный монорепозиторий серии (продукты — в подкаталогах)
ENTRY = {"goinstaller": "go-installer.sh", "goamnezia": "bootstrap.sh", "govless": "bootstrap.sh"}
SHIELD_DEP = "shield-lists"
XUI_DEP = "govless-xui"
ARCH = "amd64"
REPO_MAX = 1 << 30                  # one archive of a repository (1 GiB — the monorepo tarball is ~474 MiB)
FILE_MAX = 1 << 30                  # К5.2 (1 GiB per file)
SITE_MAX = 150 << 20
SITE_FILES_MAX = 5000
SITE_TOTAL_MAX = 60 << 20
SITE_TRIES = 5
TIMEOUT = 120
_REPO = re.compile(r"\A[A-Za-z0-9_.-]{1,64}/[A-Za-z0-9_.-]{1,100}\Z")
_REF = re.compile(r"\A[A-Za-z0-9._-]{1,64}\Z")
_NAME = re.compile(r"\A[A-Za-z0-9._-]{1,128}\Z")
_COMP_VER = re.compile(r"\A[A-Za-z0-9._-]{1,32}\Z")
_SHA_LINE = re.compile(r"\A([0-9a-f]{64})  ([A-Za-z0-9._/+-]{1,255})\Z")
_GH_URL = re.compile(r"\Ahttps://github\.com/([A-Za-z0-9_.-]{1,64})/([A-Za-z0-9_.-]{1,100}?)(?:\.git)?/?\Z")
_SERVICE = re.compile(r"\A(readme|license|licence|changelog|contributing)(\..*)?\Z|\.md\Z|\Apackage(-lock)?\.json\Z",
                      re.I)
_SKIP_DIRS = (".git", "node_modules", ".github")
_PRECOMPRESSED = (".gz", ".tgz", ".xz", ".bz2", ".zst", ".zip")
_rng = random.SystemRandom()


class PkgError(Exception):
    """``code``: E_GH_KEY | E_PKG_FETCH | E_PKG_CHECKSUM | E_UNSUPPORTED (К10, the codes of the gateway);
    ``detail`` — {"name": component, …}."""

    def __init__(self, code, detail=None):
        self.code, self.detail = code, detail or {}
        super().__init__("%s %s" % (code, json.dumps(self.detail, sort_keys=True)))


class Net(object):
    """HTTP of the package: ``get(url, key, limit)`` -> bytes. ``key`` — the GitHub key, if the operator has one (the
    monorepo is public: a request without it is the normal case; with it — through ``ghkey.open_github``, and a
    redirect to another host goes without it); None — no key."""

    def get(self, url, key=None, limit=REPO_MAX, accept=None):
        """HTTP of the package: ``get(url, key, limit)`` -> bytes. ``key`` — the GitHub key, if the operator has one (the
        monorepo is public: a request without it is the normal case; with it — through ``ghkey.open_github``,
        and a redirect to another host goes without it); None — no key."""
        headers = {"User-Agent": "kaskad"}
        if accept:
            headers["Accept"] = accept
        if key:
            headers["Authorization"] = "token " + key
        req = urllib.request.Request(url, headers=headers)
        opener = ghkey.open_github if key else (lambda r, t: urllib.request.urlopen(r, timeout=t))
        try:
            with opener(req, TIMEOUT) as r:
                data = r.read(limit + 1)
        except urllib.error.HTTPError as e:
            code = e.code
            e.close()
            raise PkgError("E_GH_KEY" if key and code in (401, 403, 404) else "E_PKG_FETCH", {"http": code})
        except (urllib.error.URLError, OSError, ValueError):
            raise PkgError("E_PKG_FETCH", {})
        if len(data) > limit:
            raise PkgError("E_PKG_FETCH", {"too_big": True})
        return data

    def get_stream(self, url, key=None, accept=None):
        """HTTP stream of the package: ``get_stream(url, key)`` -> file-like object.
        ``key`` — the GitHub key, if the operator has one (the monorepo is public:
        a request without it is the normal case; with it — through ``ghkey.open_github``,
        and a redirect to another host goes without it); None — no key."""
        headers = {"User-Agent": "kaskad"}
        if accept:
            headers["Accept"] = accept
        if key:
            headers["Authorization"] = "token " + key
        req = urllib.request.Request(url, headers=headers)
        opener = ghkey.open_github if key else (lambda r, t: urllib.request.urlopen(r, timeout=t))
        try:
            return opener(req, TIMEOUT)
        except urllib.error.HTTPError as e:
            code = e.code
            e.close()
            raise PkgError("E_GH_KEY" if key and code in (401, 403, 404) else "E_PKG_FETCH", {"http": code})
        except (urllib.error.URLError, OSError, ValueError):
            raise PkgError("E_PKG_FETCH", {})


def _commit(net, repo, ref, key):
    data = net.get("https://api.github.com/repos/%s/commits/%s" % (repo, ref), key, 4096,
                   accept="application/vnd.github.sha")
    sha = data.decode("ascii", "replace").strip()
    if not re.match(r"\A[0-9a-f]{40}\Z", sha):
        raise PkgError("E_PKG_FETCH", {"repo": repo})
    return sha


def _members(fileobj, limit_files=20000):
    """The dict of regular files of a GitHub tar.gz (bytes or a file-like object)."""
    if isinstance(fileobj, (bytes, bytearray)):
        fileobj = io.BytesIO(fileobj)
    out = {}
    try:
        tf = tarfile.open(fileobj=fileobj, mode="r|gz")
    except (tarfile.TarError, OSError, EOFError):
        raise PkgError("E_PKG_FETCH", {"archive": True})
    comment = (tf.pax_headers or {}).get("comment")
    total = 0
    with tf:
        for m in tf:
            if len(out) >= limit_files:
                raise PkgError("E_PKG_FETCH", {"too_many": True})
            if not m.isreg():
                continue
            parts = m.name.split("/")
            if m.name.startswith("/") or any(p in ("", ".", "..") for p in parts[1:]) or len(parts) < 2:
                continue
            total += m.size
            if total > FILE_MAX * 2:
                raise PkgError("E_PKG_FETCH", {"too_big": True})
            f = tf.extractfile(m)
            out["/".join(parts[1:])] = (f.read(), m.mode)
    return out, comment if isinstance(comment, str) and re.match(r"\A[0-9a-f]{40}\Z", comment) else None


def _subdir(name, ref):
    """The subdirectory of the monorepo that holds a component at ``ref``: goInstaller lives in the root, a product in
    its own directory, the branches of a product — nested (``goamnezia/dev`` on the branch ``dev``)."""
    if name == "goinstaller":
        return ""
    return name if ref in ("", "main") else name + "/" + ref


def _subtree(tree, prefix):
    """{relative path: (bytes, mode)} of one subdirectory (``prefix`` without the trailing slash; "" — the whole tree)."""
    if not prefix:
        return tree
    pre = prefix.rstrip("/") + "/"
    return dict((p[len(pre):], v) for p, v in tree.items() if p.startswith(pre))


def _parallel(items, fn, max_workers=3):
    """Run fn(item) across items (parallel up to max_workers when len(items) > 1),
    preserving input order and re-raising the first failure in input order."""
    if len(items) <= 1:
        return [fn(x) for x in items]
    with concurrent.futures.ThreadPoolExecutor(max_workers=min(max_workers, len(items))) as ex:
        futs = [ex.submit(fn, x) for x in items]
        return [f.result() for f in futs]


def _tar(files, compresslevel=1):
    """{relative path: (bytes, mode)} -> tar.gz bytes: regular files only, owner root, sorted."""
    buf = io.BytesIO()
    with gzip.GzipFile(fileobj=buf, mode="wb", compresslevel=compresslevel, mtime=0) as gz:
        with tarfile.open(fileobj=gz, mode="w", format=tarfile.PAX_FORMAT) as tf:
            for path in sorted(files):
                data, mode = files[path]
                ti = tarfile.TarInfo(path)
                ti.size = len(data)
                ti.mode = 0o755 if mode & 0o111 else 0o644
                ti.uid = ti.gid = 0
                ti.uname = ti.gname = "root"
                ti.mtime = 0
                tf.addfile(ti, io.BytesIO(data))
    return buf.getvalue()


def sums_files(tree, name):
    """The files of a component by its ``gopack.sha256`` (К5.3): exactly the listed ones, every sum checked.
    -> {path: (bytes, mode)} with ``gopack.sha256`` itself."""
    lst = tree.get("gopack.sha256")
    if lst is None:
        raise PkgError("E_PKG_CHECKSUM", {"name": name, "file": "gopack.sha256"})
    files = {"gopack.sha256": lst}
    try:
        lines = lst[0].decode("ascii").splitlines()
    except UnicodeDecodeError:
        raise PkgError("E_PKG_CHECKSUM", {"name": name})
    for line in lines:
        m = _SHA_LINE.match(line)
        if not m:
            raise PkgError("E_PKG_CHECKSUM", {"name": name})
        p = m.group(2)
        if p.startswith("/") or any(x in ("", ".", "..") for x in p.split("/")) or p in files:
            raise PkgError("E_PKG_CHECKSUM", {"name": name})
        if p not in tree or hashlib.sha256(tree[p][0]).hexdigest() != m.group(1):
            raise PkgError("E_PKG_CHECKSUM", {"name": name, "file": p})
        files[p] = tree[p]
    return files


def gopack(tree, name):
    raw = tree.get("gopack.json")
    if raw is None:
        # Срез серии собран без контракта install-key: пакета для узла нет.
        raise PkgError("E_UNSUPPORTED", {"name": name, "what": "gopack"})
    try:
        g = json.loads(raw[0].decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        g = None
    if not isinstance(g, dict) or g.get("gopack") != 1 or g.get("id") != name:
        raise PkgError("E_PKG_CHECKSUM", {"name": name, "file": "gopack.json"})
    if not isinstance(g.get("version"), str) or not _COMP_VER.match(g["version"]):
        raise PkgError("E_PKG_CHECKSUM", {"name": name, "file": "gopack.json"})
    return g


def supports(g, product):
    """None — the component takes this product of the key; else the «what» of E_UNSUPPORTED (К0 п. 7)."""
    if not isinstance(g.get("contract"), list) or kik.VERSION not in g["contract"]:
        return "contract"
    if product is None:
        return None
    if product["mode"] not in (g.get("modes") or []):
        return "mode:" + product["mode"]
    if any(u["family"] == 6 for u in product["users"]) and "family6" not in (g.get("features") or []):
        return "feature:family6"
    return None


def _component(name, version, ref, commit, data):
    if len(data) > FILE_MAX:
        raise PkgError("E_PKG_FETCH", {"name": name, "too_big": True})
    return {"name": name, "version": version, "ref": ref, "commit": commit, "file": name + ".tar.gz",
            "size": len(data), "sha256": hashlib.sha256(data).hexdigest(), "_data": data}


def _dep(g, name):
    for d in g.get("deps") or []:
        if isinstance(d, dict) and d.get("name") == name:
            return d
    raise PkgError("E_PKG_CHECKSUM", {"name": name})


def _repo_of(d, name):
    repo = d.get("repo")
    if not isinstance(repo, str) or not _REPO.match(repo):
        raise PkgError("E_PKG_CHECKSUM", {"name": name})
    return repo


def shield_lists(net, g):
    d = _dep(g, SHIELD_DEP)
    repo = _repo_of(d, SHIELD_DEP)
    ref, path, names = d.get("ref"), d.get("path"), d.get("files")
    if not (isinstance(ref, str) and _COMP_VER.match(ref) and isinstance(path, str) and _NAME.match(path)
            and isinstance(names, list) and 0 < len(names) <= 16 and all(isinstance(n, str) and _NAME.match(n)
                                                                         for n in names)):
        raise PkgError("E_PKG_CHECKSUM", {"name": SHIELD_DEP})
    commit = _commit(net, repo, ref, None)                    # a foreign repository: no key
    got = _parallel(
        names,
        lambda n: net.get("https://raw.githubusercontent.com/%s/%s/%s/%s" % (repo, commit, path, n), None, 50 << 20),
        max_workers=3,
    )
    files = dict((n, (data, 0o644)) for n, data in zip(names, got))
    return _component(SHIELD_DEP, commit[:12], ref, commit, _tar(files))


def xui(net, g):
    d = _dep(g, XUI_DEP)
    repo = _repo_of(d, XUI_DEP)
    tag, asset, sums = d.get("tag"), d.get("asset"), d.get("sha256")
    if not (isinstance(tag, str) and _COMP_VER.match(tag) and isinstance(asset, str) and isinstance(sums, dict)):
        raise PkgError("E_PKG_CHECKSUM", {"name": XUI_DEP})
    asset = asset.replace("{arch}", ARCH)
    want = sums.get(ARCH)
    if not _NAME.match(asset) or not isinstance(want, str) or not re.match(r"\A[0-9a-f]{64}\Z", want):
        raise PkgError("E_PKG_CHECKSUM", {"name": XUI_DEP})
    commit, data = _parallel(
        [
            lambda: _commit(net, repo, tag, None),
            lambda: net.get("https://github.com/%s/releases/download/%s/%s" % (repo, tag, asset), None, FILE_MAX),
        ],
        lambda fn: fn(),
        max_workers=2,
    )
    if hashlib.sha256(data).hexdigest() != want:
        raise PkgError("E_PKG_CHECKSUM", {"name": XUI_DEP})
    lvl = 0 if asset.lower().endswith(_PRECOMPRESSED) else 1
    return _component(XUI_DEP, tag, tag, commit, _tar({asset: (data, 0o644)}, compresslevel=lvl))


# ── the site of the masquerade (К0 п. 1, 5) ─────────────────────────────────

def catalog(tree):
    """[{"id", "repo", "sparse"}] of ``templates_catalog.json`` of a product: ids by К3.4 (≤ 64 — the longer ones are
    never offered), a repository of github.com over https."""
    raw = tree.get("templates_catalog.json")
    try:
        doc = json.loads(raw[0].decode("utf-8")) if raw else None
    except (ValueError, UnicodeDecodeError):
        doc = None
    out = []
    cats = doc.get("categories") if isinstance(doc, dict) else None
    for c in cats if isinstance(cats, list) else []:
        ts = c.get("templates") if isinstance(c, dict) else None
        for t in ts if isinstance(ts, list) else []:
            if not isinstance(t, dict) or not kik.TEMPLATE(t.get("id")):
                continue
            m = _GH_URL.match(str(t.get("repo_url") or ""))
            sp = str(t.get("sparse_path") or "").strip("/")
            if not m or (sp and (sp.startswith(".") and sp != ".")) or ".." in sp.split("/"):
                continue
            out.append({"id": t["id"], "repo": "%s/%s" % (m.group(1), m.group(2)), "sparse": "" if sp == "." else sp})
    return out


_PICK_DIRS = ("dist", "build", "", "html", "theme", "live", "public_html", "site", "_site")
_NOT_PAGE = ("documentation/", "docs/", "src/", "public/", "node_modules/", ".github/", "test/", "tests/", "example")


def pick_index(files):
    """The directory of the main page of a template (goAmnezia ``_tpl_pick_index_dir``) -> its prefix ("" — the root,
    else «dir/») or None; ``home.html``/``main.html`` at the root stands for ``index.html``."""
    for d in _PICK_DIRS:
        if (d + "/index.html" if d else "index.html") in files:
            return d + "/" if d else ""
    for skip in (_NOT_PAGE, ("documentation/", "src/", "node_modules/", ".github/")):
        found = sorted((p.count("/"), p) for p in files if p.endswith("/index.html") and 1 <= p.count("/") <= 4
                       and not any(("/" + s) in ("/" + p) for s in skip) and ".git/" not in p)
        if found:
            return found[0][1][:-len("index.html")]
    return None


def page_ok(files):
    """goAmnezia ``_tpl_page_ok``: a ready page (not an application shell), its own css/js not all missing."""
    raw = files.get("index.html")
    if raw is None:
        return False
    html = raw[0].decode("utf-8", "replace")
    if "%PUBLIC_URL%" in html or re.search(r'src="\.?/?src/[^"]*\.(jsx?|tsx?)"', html):
        return False
    text = re.sub(r"(?is)<script[^>]*>.*?</script>|<style[^>]*>.*?</style>", "", html)
    text = " ".join(re.sub(r"<[^>]*>", " ", text).split())
    if len(text) < 300 and not re.search(r"(?i)<img|background(-image)?:", html):
        return False
    refs = [r for r in re.findall(r'(?i)(?:href|src)="([^"#?:]+\.(?:css|js))(?:\?[^"]*)?"', html)
            if not r.startswith("//")][:20]
    missing = sum(1 for r in refs if r.lstrip("/").lstrip("./") not in files and r.lstrip("/") not in files)
    return not (len(refs) >= 2 and missing == len(refs))


def site_files(tree, sparse):
    """The site of a downloaded template: the page directory of ``sparse``, the service files out. -> {path: (bytes,
    mode)} or None (no ready page)."""
    pre = (sparse + "/") if sparse else ""
    sub = dict((p[len(pre):], v) for p, v in tree.items() if p.startswith(pre))
    d = pick_index(sub)
    if d is None:
        for alt in ("home.html", "main.html", "Home.html"):
            if alt in sub:
                sub["index.html"] = sub[alt]
                d = ""
                break
    if d is None:
        return None
    site = {}
    for p, v in sub.items():
        if not p.startswith(d):
            continue
        rel = p[len(d):]
        parts = rel.split("/")
        if any(x in _SKIP_DIRS for x in parts[:-1]) or _SERVICE.search(parts[-1]) or parts[-1] == ".template-id":
            continue
        site[rel] = v
    if not page_ok(site) or len(site) > SITE_FILES_MAX or sum(len(v[0]) for v in site.values()) > SITE_TOTAL_MAX:
        return None
    return site


def site_template(net, cat, want):
    """The component ``site-template``: ``want`` — "random" or an id of ``cat``. A template that does not download
    or has no ready page: «random» tries another (SITE_TRIES), a chosen id — PkgError(E_PKG_FETCH)."""
    if want == "random":
        pool = list(cat)
        _rng.shuffle(pool)
        pool = pool[:SITE_TRIES]
    else:
        pool = [t for t in cat if t["id"] == want][:1]
    if not pool:
        raise PkgError("E_PKG_FETCH", {"name": "site-template"})
    for t in pool:
        try:
            blob = net.get("https://github.com/%s/archive/HEAD.tar.gz" % t["repo"], None, SITE_MAX)
            tree, commit = _members(blob)
        except PkgError:
            continue
        site = site_files(tree, t["sparse"])
        if site is None:
            continue
        site[".template-id"] = ((t["id"] + "\n").encode("ascii"), 0o644)
        commit = commit or hashlib.sha1(blob).hexdigest()
        return _component("site-template", commit[:12], "HEAD", commit, _tar(site)), t["id"]
    raise PkgError("E_PKG_FETCH", {"name": "site-template"})


# ── the whole package ─────────────────────────────────────────────────────


def plan(products, refs, gh_key, net=None):
    """The components at their refs (``refs`` {id: "main"|"dev"|"test"}) -> {"commits", "trees", "gopacks",
    "versions", "terms"}. A commit is asked before its tree: a refused key is E_GH_KEY before any download, and
    without a key the public monorepo answers anonymously."""
    net = net or Net()
    names = ["goinstaller"] + list(products)
    commits, trees, gopacks, fetched = {}, {}, {}, {}
    for n in names:
        ref = refs.get(n, "main")
        if not isinstance(ref, str) or not _REF.match(ref):
            raise PkgError("E_PKG_FETCH", {"name": n})
        try:
            commit = _commit(net, REPO, ref, gh_key)
        except PkgError as e:
            e.detail.setdefault("name", n)
            raise
        if commit not in fetched:                 # один коммит — один архив, сколько бы компонентов в нём ни было
            url = "https://api.github.com/repos/%s/tarball/%s" % (REPO, commit)
            if hasattr(net, "get_stream"):
                r = net.get_stream(url, gh_key)
                try:
                    fetched[commit] = _members(r)[0]
                finally:
                    r.close()
            else:
                fetched[commit] = _members(net.get(url, gh_key, REPO_MAX))[0]
        tree = _subtree(fetched[commit], _subdir(n, ref))
        g = gopack(tree, n)
        if ENTRY[n] not in tree:
            raise PkgError("E_PKG_CHECKSUM", {"name": n, "file": ENTRY[n]})
        commits[n], trees[n], gopacks[n] = commit, tree, g
    terms = {}
    for n in products:
        t = gopacks[n].get("terms")
        terms[n] = {}
        for lang in ("ru", "en"):
            path = t.get(lang) if isinstance(t, dict) else None
            raw = trees[n].get(path) if isinstance(path, str) else None
            terms[n][lang] = raw[0].decode("utf-8", "replace")[:20000] if raw else ""
    return {"commits": commits, "trees": trees, "gopacks": gopacks, "terms": terms,
            "versions": dict((n, gopacks[n]["version"]) for n in names)}


def build(pl, key_products, shield, iid, created, refs, outdir, net=None):
    """The package of the key's products into ``outdir`` (created 0700). -> {"manifest_sha256", "files": [names],
    "template": the id of the site or None, "size"}."""
    net = net or Net()
    order = ["goinstaller"] + [p["id"] for p in key_products]
    verified = {}
    for n in order:
        prod = next((p for p in key_products if p["id"] == n), None)
        why = supports(pl["gopacks"][n], prod)
        if why:
            raise PkgError("E_UNSUPPORTED", {"product": n, "what": why})
        files = sums_files(pl["trees"][n], n)
        if n != "goinstaller" and pl["gopacks"][n]["version"] != prod["version"]:
            raise PkgError("E_PKG_CHECKSUM", {"name": n, "version": True})
        verified[n] = files
    fetch_jobs = []
    if "govless" in verified:
        fetch_jobs.append(("xui", lambda: xui(net, pl["gopacks"]["govless"])))
    if shield["scan"] or shield["vk"]:
        fetch_jobs.append(("shield", lambda: shield_lists(net, pl["gopacks"]["goinstaller"])))
    site = next((p for p in key_products if p["site"] is not None), None)
    if site is not None:
        fetch_jobs.append(("site", lambda s=site: site_template(net, catalog(pl["trees"][s["id"]]),
                                                                s["site"]["template"])))
    fetched = dict(_parallel(fetch_jobs, lambda item: (item[0], item[1]()), max_workers=3))
    comps = []
    for n in order:
        comps.append(_component(n, pl["gopacks"][n]["version"], refs.get(n, "main"), pl["commits"][n],
                                _tar(verified[n])))
        if n == "govless":
            comps.append(fetched["xui"])
    if "shield" in fetched:
        comps.append(fetched["shield"])
    template = None
    if "site" in fetched:
        comp, template = fetched["site"]
        comps.append(comp)
    if sum(c["size"] for c in comps) > 400 << 20:
        raise PkgError("E_PKG_FETCH", {"too_big": True})
    os.makedirs(outdir, 0o700, exist_ok=True)
    os.chmod(outdir, 0o700)
    for c in comps:
        _put(os.path.join(outdir, c["file"]), c.pop("_data"))
    manifest = {"arch": ARCH, "components": comps, "contract": kik.VERSION, "created": int(created), "iid": iid}
    raw = kik.canon(manifest)
    _put(os.path.join(outdir, "manifest.json"), raw)
    return {"manifest_sha256": hashlib.sha256(raw).hexdigest(), "files": [c["file"] for c in comps],
            "template": template, "size": sum(c["size"] for c in comps)}


def _put(path, data):
    tmp = path + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(data)
    os.rename(tmp, path)


def installer_script(pl):
    """``go-installer.sh`` of the package (Ш4 runs it from /run before anything is set up)."""
    files = sums_files(pl["trees"]["goinstaller"], "goinstaller")
    if ENTRY["goinstaller"] not in files:
        raise PkgError("E_PKG_CHECKSUM", {"name": "goinstaller", "file": ENTRY["goinstaller"]})
    return files[ENTRY["goinstaller"]][0]


def now():
    return int(time.time())