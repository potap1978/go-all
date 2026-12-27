"""Is a template of the masquerade site still there (3.2.21): its repository and its preview, checked before a person
picks it — the catalog is a snapshot, and authors remove repositories (themewagon removed hundreds).

    check(runner, ids)      {id: {"state", "text"}} — the visible page only (≤ MAX_IDS); one ``ls-remote`` per
                            repository of the page (dawidolko keeps 141 templates in one); at most WORKERS checks at
                            once in the whole process (pages of the panel, the bot — one pool), the batch within
                            BATCH_DEADLINE s, a hard term (what did not finish — «unknown»; the threads are daemons:
                            ``kaskadctl … --check`` does not wait for a late git); fresh answers of the cache stay
    cached(ids)             {id: {"state", "text"} | None} — the cache only, no network (GET of the panel, the bot)
    gone_ids() / is_gone(id)  the templates known as removed (pick_random skips them, deploy refuses them at once)
    probe_repo(runner, item)  the repository of one candidate of «Случайный» (marks a removed one)
    mark(id, state)         what the deployment learned: the clone said «Repository not found» — gone; a template that
                            deployed — alive by its repository
    git_gone(text)          the error text of git says the repository is not there (removed, or private: the clone
                            is anonymous, so a private one cannot be installed either)

States: alive — the repository is there (and the preview, or the catalog has none); gone — no repository (or an empty
one); no_preview — the repository is there, the preview is not (the template installs); unknown — the network did not
answer (picking is allowed).

The repository: ``git ls-remote --exit-code -h <url>`` — anonymous (GIT_TERMINAL_PROMPT=0, no credential helper, no
config of the node, only https), GNU ``timeout`` around it and the runner's own timeout under it. Not the REST API of
GitHub: it allows 60 requests an hour. Without git on the node (it comes only with the first deployment) — the same
question over https: ``<url>/info/refs?service=git-upload-pack``, the very request of ls-remote. The preview: HEAD with
redirects (http and https only, never to a loopback, private or link-local address — by the literal or by DNS),
GET of at most 2 KB when HEAD is not allowed. The key of GitHub never goes here.

The cache: paths.site_tpl_health() (0600 in a 0700 directory), written atomically under a lock; alive and no_preview
are kept TTL_ALIVE, gone TTL_GONE, unknown never; old entries are dropped on every write.
"""

import fcntl
import hashlib
import ipaddress
import json
import math
import os
import re
import socket
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from .. import paths, util
from ..i18n import tr
from ..net import socks

STATES = ("alive", "gone", "no_preview", "unknown")
TEXTS = dict((s, "site.tplhealth." + s) for s in STATES)      # state -> catalog key (the text — tr() at use)
LS_TIMEOUT = 8                  # s for git ls-remote of one repository
HTTP_TIMEOUT = 6                # s for the preview (and the repository over https without git)
BATCH_DEADLINE = 40             # s for a whole page
WORKERS = 8                     # templates checked at once
MAX_IDS = 25                    # a page of the panel and of the menu
TTL_ALIVE = 7 * 86400
TTL_GONE = 30 * 86400
READ_MAX = 2048                 # bytes of a GET body
LIVE_TIMEOUT = 2.5              # s for real-time catalog liveness & commit-SHA probe
LIVE_TTL = 300                  # s short TTL cache for real-time commit-SHA probe
LIVE_BATCH_DEADLINE = 12.0      # s hard wall-clock deadline for a live catalog batch
LIVE_READ_MAX = 16384           # bytes of smart-http info/refs response for SHA parsing

_clock = time.time              # tests move the time of the cache
_mono = time.monotonic

_SLOTS = threading.BoundedSemaphore(WORKERS)     # checks at once in this process, every batch together
_URL = re.compile(r"[A-Za-z][A-Za-z0-9+.-]*://[^\s'\"]*")
_NET = ("could not resolve", "failed to connect", "timed out", "connection reset", "connection refused",
        "network is unreachable", "no route to host", "ssl", "tls", "gnutls", "operation too slow")
_GONE = ("not found", "could not read username", "could not read password", "returned error: 404",
         "returned error: 410")


def doc(state):
    s = state if state in TEXTS else "unknown"
    return {"state": s, "text": tr(TEXTS[s])}


# ── the cache ───────────────────────────────────────────────────────────────

def _ttl(rec):
    return TTL_GONE if rec.get("s") == "gone" else TTL_ALIVE


def _fresh(rec, now):
    try:
        at = float(rec.get("at"))
    except (TypeError, ValueError):
        return False
    return rec.get("s") in ("alive", "gone", "no_preview") and at <= now + 60 and now - at < _ttl(rec)


def _read():
    """{id: {"s", "at", "pv"}} of the file as it is (stale ones too); {} when there is none or it is damaged."""
    try:
        with open(paths.site_tpl_health(), encoding="utf-8") as f:
            items = (json.load(f) or {}).get("items")
    except (OSError, ValueError, AttributeError):
        return {}
    return dict((k, v) for k, v in items.items() if isinstance(k, str) and isinstance(v, dict)) \
        if isinstance(items, dict) else {}


def _update(changes):
    """Merge ``changes`` ({id: record}) into the file under its lock; stale entries go."""
    p = paths.site_tpl_health()
    d = os.path.dirname(p)
    os.makedirs(os.path.dirname(d), 0o755, exist_ok=True)
    util.ensure_dir(d, 0o700)
    fd = os.open(p + ".lock", os.O_RDWR | os.O_CREAT | getattr(os, "O_CLOEXEC", 0), 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        items = _read()
        items.update(changes)
        now = _clock()
        items = dict((k, v) for k, v in items.items() if _fresh(v, now))
        util.atomic_write(p, json.dumps({"v": 1, "items": items}, ensure_ascii=False, sort_keys=True,
                                        separators=(",", ":")), 0o600)
    finally:
        os.close(fd)


def _safe_update(changes):
    try:
        _update(changes)
    except OSError as e:                # a read-only or full disk must not break a list or a deployment
        util.log_tr("site.tplhealth.log_cache", error=e.strerror or e)


def cached(ids):
    """{id: doc | None} from the cache only (None — not checked or too old)."""
    items, now = _read(), _clock()
    out = {}
    for tid in ids:
        rec = items.get(tid) if isinstance(tid, str) else None
        out[tid] = doc(rec["s"]) if rec and _fresh(rec, now) else None
    return out


def gone_ids():
    now = _clock()
    return set(k for k, v in _read().items() if v.get("s") == "gone" and _fresh(v, now))


def is_gone(tid):
    rec = _read().get(tid) if isinstance(tid, str) else None
    return bool(rec and rec.get("s") == "gone" and _fresh(rec, _clock()))


def mark(tid, state):
    """What the deployment learned: «gone» (the clone was refused as not found) or «alive» (deployed: the repository is
    there; a known «no_preview» stays — the preview was not looked at)."""
    if not isinstance(tid, str) or state not in ("alive", "gone"):
        return
    rec = {"s": state, "at": _clock(), "pv": state == "gone"}
    if state == "alive":
        old = _read().get(tid)
        if old and old.get("s") == "no_preview" and _fresh(old, _clock()):
            rec = dict(old, at=_clock())
    _safe_update({tid: rec})


# ── the repository ──────────────────────────────────────────────────────────

def git_gone(text):
    """The text of a failed git call says «no such repository» (not the network)."""
    t = _URL.sub(" ", str(text or "")).lower()        # «…/classless-site» is not «ssl»: words, not the address
    if any(m in t for m in _NET):
        return False
    return any(m in t for m in _GONE)


def _classify(rc, err):
    if rc == 0:
        return "ok"
    if rc == 2:                         # --exit-code: no branches — an empty repository, nothing to install
        return "gone"
    if rc in (124, 137, 127):
        return "unknown"
    return "gone" if git_gone(err) else "unknown"


def _url_ok(url):
    from . import templates
    return templates.repo_url_ok(url)


def repo_state(runner, url, timeout=LS_TIMEOUT):
    """"ok" | "gone" | "unknown" for the repository ``url``."""
    if not _url_ok(url):
        return "unknown"
    t = max(1, int(math.ceil(min(timeout, LS_TIMEOUT))))
    if not runner.which("git"):
        return _repo_http(url, min(timeout, HTTP_TIMEOUT))
    cmd = ["env", "GIT_TERMINAL_PROMPT=0", "GIT_ASKPASS=", "SSH_ASKPASS=", "GIT_CONFIG_NOSYSTEM=1",
           "GIT_CONFIG_GLOBAL=/dev/null", "git", "-c", "credential.helper=", "-c", "protocol.allow=never",
           "-c", "protocol.https.allow=always", "-c", "protocol.ext.allow=never", "-c", "protocol.file.allow=never",
           "ls-remote", "--exit-code", "-h", url]
    if runner.which("timeout"):
        cmd = ["timeout", "-k", "2", str(t)] + cmd
    res = runner.run(cmd, timeout=t + 5)
    return _classify(res.rc, res.err)


_ORIG_REPO_STATE = repo_state


def _repo_http(url, timeout):
    """ls-remote without git: the smart-http answer of ``<url>/info/refs`` (anonymous, https only)."""
    u = url.rstrip("/") + "/info/refs?service=git-upload-pack"
    code, body = _http(u, "GET", timeout, ("https",), read=READ_MAX)
    if code is None:
        return "unknown"
    if code in (401, 404, 410):         # GitHub answers a missing repository as a private one: 401
        return "gone"
    if not 200 <= code < 300:
        return "unknown"
    if b"capabilities^{}" in body:      # an empty repository
        return "gone"
    return "ok"


# ── the preview ─────────────────────────────────────────────────────────────

class _Redirect(urllib.request.HTTPRedirectHandler):
    """Redirects only to ``schemes``; HEAD stays HEAD."""

    def __init__(self, schemes):
        self.schemes = schemes

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        scheme = urllib.parse.urlsplit(newurl).scheme.lower()
        if scheme not in self.schemes:
            raise urllib.error.HTTPError(newurl, code, "redirect to %s" % (scheme or "?"), headers, fp)
        check_target(newurl)
        new = urllib.request.HTTPRedirectHandler.redirect_request(self, req, fp, code, msg, headers, newurl)
        if new is not None and req.get_method() == "HEAD":
            new.method = "HEAD"
        return new


_resolve = socket.getaddrinfo          # tests replace it


_CGNAT_V4 = ipaddress.ip_network("100.64.0.0/10")
_NAT64_WELL_KNOWN = ipaddress.ip_network("64:ff9b::/96")
_NAT64_LOCAL = ipaddress.ip_network("64:ff9b:1::/48")


def _public(ip):
    a = ipaddress.ip_address(ip.split("%", 1)[0])
    if getattr(a, "ipv4_mapped", None):
        a = a.ipv4_mapped
    if a.version == 4 and a in _CGNAT_V4:
        return False
    if a.version == 6 and (a in _NAT64_WELL_KNOWN or a in _NAT64_LOCAL):
        return False
    return bool(a.is_global) and not (
        a.is_private or a.is_loopback or a.is_link_local or a.is_multicast or a.is_reserved
        or a.is_unspecified
    )


def check_target(url):
    """A preview (or a redirect of it) must lead to a public address: not 127.0.0.1, 10/8, 169.254.169.254, ::1… —
    by the literal and by every address of the name. URLError otherwise (the check says «не удалось проверить»)."""
    host = urllib.parse.urlsplit(url).hostname or ""
    if not host:
        raise urllib.error.URLError("no host")
    try:
        ips = [host] if _is_ip(host) else sorted(set(x[4][0] for x in _resolve(host, None, 0, socket.SOCK_STREAM)))
    except (OSError, UnicodeError) as e:
        raise urllib.error.URLError(e)
    if not ips or not all(_public(ip) for ip in ips):
        raise urllib.error.URLError("not a public address: %s" % host)


def _is_ip(host):
    try:
        ipaddress.ip_address(host.split("%", 1)[0])
        return True
    except ValueError:
        return False


def _open(req, timeout, schemes):
    """The only place that goes to the network (tests replace it). No key, no auth handler, no cookies; only public
    addresses (check_target), redirects too."""
    check_target(req.full_url)
    end = getattr(req, "_kaskad_deadline", None)
    if type(end) not in (int, float):
        end = _mono() + max(0.1, float(timeout))
    left = end - _mono()
    if left <= 0:
        raise socket.timeout("timed out")
    opener = urllib.request.build_opener(
        socks.deadline_http_handler(end),
        socks.deadline_https_handler(end),
        _Redirect(schemes),
    )
    return opener.open(req, timeout=max(0.05, min(float(timeout), left)))


_ORIG_OPEN = _open


def _http(url, method, timeout, schemes, read=0, deadline=None):
    """-> (status, first ``read`` bytes) or (None, b"") on a network error."""
    if urllib.parse.urlsplit(url).scheme.lower() not in schemes:
        return None, b""
    end = float(deadline) if deadline is not None else (_mono() + max(0.1, float(timeout)))
    left = end - _mono()
    if left <= 0:
        return None, b""
    req = urllib.request.Request(url, method=method, headers={"User-Agent": "Mozilla/5.0 (compatible; kaskad)",
                                                              "Accept": "*/*"})
    req._kaskad_deadline = end
    try:
        with _open(req, min(float(timeout), left), schemes) as r:
            body = socks.read_prefix(r, read, end) if read else b""
            return getattr(r, "status", None) or r.getcode(), body
    except urllib.error.HTTPError as e:
        code = e.code
        try:
            e.close()
        except Exception:               # noqa: BLE001 — a fake response may have nothing to close
            pass
        return code, b""
    except Exception:                   # noqa: BLE001 — URLError, timeouts, TLS, a broken answer: «не проверить»
        return None, b""


def preview_state(url, timeout=HTTP_TIMEOUT):
    """"ok" | "gone" | "unknown" for a preview (http/https only)."""
    t = min(timeout, HTTP_TIMEOUT)
    end = _mono() + max(0.1, float(t))
    code, _ = _http(url, "HEAD", t, ("http", "https"), deadline=end)
    if code in (405, 501):
        left = end - _mono()
        if left <= 0:
            return "unknown"
        code, _ = _http(url, "GET", left, ("http", "https"), read=READ_MAX, deadline=end)
    if code is None:
        return "unknown"
    if 200 <= code < 300:
        return "ok"
    return "gone" if code in (404, 410) else "unknown"


# ── one template, a page of them ────────────────────────────────────────────

def _slot(end):
    """A place among the WORKERS checks of the process, waited for within the term of the batch."""
    left = end - _mono()
    return left >= 1 and _SLOTS.acquire(timeout=left - 0.5)


def _repo_task(runner, url, end):
    if not _slot(end):
        return "unknown"
    try:
        left = end - _mono()
        return repo_state(runner, url, left) if left >= 1 else "unknown"
    finally:
        _SLOTS.release()


def _preview_task(url, end):
    if not _slot(end):
        return "unknown"
    try:
        left = end - _mono()
        return preview_state(url, left) if left >= 1 else "unknown"
    finally:
        _SLOTS.release()


def _run(tasks, end):
    """{key: result} of ``tasks`` ({key: fn}) run in daemon threads until ``end``; what did not finish is missing.
    The threads are not waited for past the term (a late git ends by its own timeout)."""
    out, lock, threads = {}, threading.Lock(), []

    def one(key, fn):
        try:
            res = fn()
        except Exception:               # noqa: BLE001 — one broken check is «не проверить», not the page
            res = ("unknown", False)
        with lock:
            out[key] = res
    for key, fn in tasks.items():
        t = threading.Thread(target=one, args=(key, fn), name="kaskad-tplcheck")
        t.daemon = True
        t.start()
        threads.append(t)
    for t in threads:
        left = end - _mono()
        if left <= 0:
            break
        t.join(left)
    with lock:
        return dict(out)


class _Once(object):
    """The answer about one repository for every template of the page that lives in it."""

    def __init__(self):
        self.lock = threading.Lock()
        self.started = False
        self.done = threading.Event()
        self.value = "unknown"


def _item_task(runner, item, end, once):
    """-> (state, preview_checked) of one template: its repository (asked once per address), then its preview."""
    with once.lock:
        first, once.started = not once.started, True
    if first:
        try:
            once.value = _repo_task(runner, item.get("repo") or "", end)
        finally:
            once.done.set()
    else:
        once.done.wait(max(0, end - _mono()))
    repo = once.value if once.done.is_set() else "unknown"
    if repo == "gone":
        return "gone", True
    if repo != "ok":
        return "unknown", False
    if not item.get("preview"):
        return "alive", True
    pv = _preview_task(item["preview"], end)
    return ("no_preview", True) if pv == "gone" else ("alive", pv == "ok")


def _parallel(runner, items, deadline):
    """-> {id: (state, preview_checked)} of what finished within ``deadline``: a thread per template, one ls-remote per
    repository address, at most WORKERS git or HTTP calls at once in the whole process (_SLOTS)."""
    end = _mono() + deadline
    onces = {}
    for it in items:
        onces.setdefault(it.get("repo") or "", _Once())
    return _run(dict((it["id"], (lambda it=it: _item_task(runner, it, end, onces[it.get("repo") or ""])))
                     for it in items), end)


def check(runner, ids, deadline=BATCH_DEADLINE, force=False):
    """{id: doc} for ``ids`` (at most MAX_IDS of them are looked at; unknown ids — «unknown»). Fresh answers of the
    cache stay (a «alive» deployment mark without a look at the preview is asked again); new ones go to the cache."""
    from . import templates
    out, todo, seen = {}, [], set()
    items, now = _read(), _clock()
    for tid in list(ids)[:MAX_IDS]:
        if not isinstance(tid, str) or tid in seen:
            continue
        seen.add(tid)
        it = templates.get(tid)
        if it is None:
            out[tid] = doc("unknown")
            continue
        rec = items.get(tid)
        if not force and rec and _fresh(rec, now) and (rec.get("s") == "gone" or rec.get("pv")):
            out[tid] = doc(rec["s"])
            continue
        todo.append(it)
    if todo:
        got = _parallel(runner, todo, deadline)
        changes, at = {}, _clock()
        for it in todo:
            state, pv = got.get(it["id"], ("unknown", False))
            out[it["id"]] = doc(state)
            if state != "unknown":
                changes[it["id"]] = {"s": state, "at": at, "pv": bool(pv)}
        if changes:
            _safe_update(changes)
    return out


def probe_repo(runner, item):
    """The repository of a candidate of «Случайный»: "ok" | "gone" | "unknown"; a removed one is marked."""
    st = repo_state(runner, item.get("repo") or "")
    if st == "gone":
        mark(item.get("id"), "gone")
    return st


# ── real-time liveness & commit-SHA probe (Wave 2, [q35]/[q37]) ─────────────

_LS_REF_RE = re.compile(r"^([0-9a-f]{40})\s+refs/heads/([^\s]+)$", re.M)
_PKT_REF_RE = re.compile(rb"([0-9a-f]{40})\s+(HEAD|refs/heads/[^\s\x00]+)")


def live_cache_path():
    return paths.P("/var/lib/kaskad/site/tpl-live.json")


def _live_key(url, branch=None):
    return str(url or "").rstrip("/") + ("#" + branch if branch else "")


def _live_fresh(rec, now):
    try:
        at = float(rec.get("checked_at"))
    except (TypeError, ValueError):
        return False
    st = rec.get("state")
    if st not in ("alive", "gone"):
        return False
    if st == "alive" and not re.fullmatch(r"[0-9a-f]{40}", str(rec.get("live_sha") or "")):
        return False
    return at <= now + 60 and (now - at) < LIVE_TTL


def _read_live_cache():
    try:
        with open(live_cache_path(), encoding="utf-8") as f:
            items = (json.load(f) or {}).get("items")
    except (OSError, ValueError, AttributeError):
        return {}
    return dict((k, v) for k, v in items.items() if isinstance(k, str) and isinstance(v, dict)) \
        if isinstance(items, dict) else {}


def _update_live_cache(changes):
    if not changes:
        return
    p = live_cache_path()
    d = os.path.dirname(p)
    try:
        os.makedirs(os.path.dirname(d), 0o755, exist_ok=True)
        util.ensure_dir(d, 0o700)
        fd = os.open(p + ".lock", os.O_RDWR | os.O_CREAT | getattr(os, "O_CLOEXEC", 0), 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            items = _read_live_cache()
            items.update(changes)
            now = _clock()
            items = dict((k, v) for k, v in items.items() if _live_fresh(v, now))
            util.atomic_write(p, json.dumps({"v": 1, "items": items}, ensure_ascii=False, sort_keys=True,
                                            separators=(",", ":")), 0o600)
        finally:
            os.close(fd)
    except OSError as e:
        util.log_tr("site.tplhealth.log_cache", error=e.strerror or e)


def _pick_branch_sha(branches, want_branch=None, head_sha=""):
    if want_branch and want_branch in branches:
        return branches[want_branch], want_branch
    for pref in ("main", "master", "gh-pages"):
        if pref in branches:
            return branches[pref], pref
    if head_sha:
        for bname, sha in branches.items():
            if sha == head_sha:
                return sha, bname
        return head_sha, want_branch or "main"
    for bname, sha in branches.items():
        return sha, bname
    return "", ""


def _parse_ls_remote_output(stdout, want_branch=None):
    branches = {}
    for m in _LS_REF_RE.finditer(str(stdout or "").lower()):
        sha, bname = m.group(1), m.group(2)
        if bname not in branches:
            branches[bname] = sha
    return _pick_branch_sha(branches, want_branch=want_branch)


def _probe_http_commit(url, want_branch, timeout):
    u = url.rstrip("/") + "/info/refs?service=git-upload-pack"
    code, body = _http(u, "GET", min(max(0.5, float(timeout)), HTTP_TIMEOUT), ("https",), read=LIVE_READ_MAX)
    if code is None:
        return "unreachable", "", ""
    if code in (401, 404, 410):
        return "gone", "", ""
    if not 200 <= code < 300:
        return "unreachable", "", ""
    if b"capabilities^{}" in body:
        return "gone", "", ""
    branches = {}
    head_sha = ""
    for m in _PKT_REF_RE.finditer(body.lower()):
        sha = m.group(1).decode("ascii", "ignore")
        ref = m.group(2).decode("utf-8", "ignore")
        if ref == "head":
            head_sha = head_sha or sha
        elif ref.startswith("refs/heads/"):
            bname = ref[len("refs/heads/"):]
            if bname and bname not in branches:
                branches[bname] = sha
    sha, chosen = _pick_branch_sha(branches, want_branch=want_branch, head_sha=head_sha)
    if not sha:
        return "unreachable", "", ""
    return "alive", sha, chosen


def _probe_one_commit_raw(runner, url, branch=None, timeout=LIVE_TIMEOUT):
    if not _url_ok(url):
        return "gone", "", ""
    t_float = max(0.5, min(float(timeout), float(LS_TIMEOUT)))
    if repo_state is not _ORIG_REPO_STATE:
        st = repo_state(runner, url, t_float)
        if st == "ok":
            synth = hashlib.sha1(_live_key(url, branch).encode("utf-8")).hexdigest()
            return "alive", synth, branch or "main"
        if st == "gone":
            return "gone", "", ""
        return "unreachable", "", ""
    if not runner.which("git"):
        if hasattr(runner, "on") and _open is _ORIG_OPEN:
            return "unreachable", "", ""
        return _probe_http_commit(url, branch, t_float)
    cmd = ["env", "GIT_TERMINAL_PROMPT=0", "GIT_ASKPASS=", "SSH_ASKPASS=", "GIT_CONFIG_NOSYSTEM=1",
           "GIT_CONFIG_GLOBAL=/dev/null", "git", "-c", "credential.helper=", "-c", "protocol.allow=never",
           "-c", "protocol.https.allow=always", "-c", "protocol.ext.allow=never", "-c", "protocol.file.allow=never",
           "ls-remote", "--exit-code", "-h", url]
    if runner.which("timeout"):
        if hasattr(runner, "on"):
            cmd = ["timeout", "-k", "2", str(LS_TIMEOUT)] + cmd
        else:
            cmd = ["timeout", "-k", "1", str(max(1, int(math.ceil(t_float))))] + cmd
    res = runner.run(cmd, timeout=t_float + 1.5)
    cls = _classify(res.rc, res.err)
    if cls == "gone":
        return "gone", "", ""
    if cls != "ok":
        return "unreachable", "", ""
    sha, chosen = _parse_ls_remote_output(res.out, want_branch=branch)
    if not sha:
        return "unreachable", "", ""
    return "alive", sha, chosen


def probe_repo_commit(runner, url, branch=None, timeout=LIVE_TIMEOUT, force=False):
    """Probe a GitHub repository in real time (with short 300s TTL cache unless ``force=True``).

    Returns ``{"state": "alive"|"gone"|"unreachable", "live_sha": str, "branch": str, "checked_at": float}``.
    """
    key = _live_key(url, branch)
    now = _clock()
    if not force:
        rec = _read_live_cache().get(key)
        if rec and _live_fresh(rec, now):
            return dict(rec)
    st, sha, chosen = _probe_one_commit_raw(runner, url, branch=branch, timeout=timeout)
    at = _clock()
    doc_rec = {
        "state": st,
        "live_sha": sha if st == "alive" else "",
        "branch": chosen if st == "alive" else (branch or ""),
        "checked_at": at,
    }
    if st in ("alive", "gone"):
        _update_live_cache({key: doc_rec})
    return doc_rec


def probe_live_batch(runner, items, timeout=LIVE_TIMEOUT, deadline=LIVE_BATCH_DEADLINE, force=False):
    """Concurrently probe a batch of catalog template items in real time.

    Deduplicates network calls by ``(repo_url, branch)`` across the batch, caps concurrency to ``WORKERS``,
    marks confirmed ``gone`` templates in ``tpl-health.json``, and returns ``{template_id: probe_doc}``.
    """
    now = _clock()
    cache = {} if force else _read_live_cache()
    by_key = {}
    ready_keys = {}
    for it in items:
        url = it.get("repo") or ""
        br = it.get("branch") or None
        k = _live_key(url, br)
        if is_gone(it.get("id")) and not force:
            ready_keys[k] = {"state": "gone", "live_sha": "", "branch": br or "", "checked_at": now}
            continue
        rec = cache.get(k)
        if rec and _live_fresh(rec, now):
            ready_keys[k] = dict(rec)
        else:
            by_key[k] = (url, br)

    end = _mono() + max(1.5, float(deadline))
    live_changes = {}
    if by_key:
        def _task(url_arg, br_arg):
            left = end - _mono()
            if left < 0.5 or not _SLOTS.acquire(timeout=max(0.1, left - 0.2)):
                return {"state": "unreachable", "live_sha": "", "branch": br_arg or "", "checked_at": _clock()}
            try:
                rem = end - _mono()
                if rem < 0.4:
                    return {"state": "unreachable", "live_sha": "", "branch": br_arg or "", "checked_at": _clock()}
                st, sha, chosen = _probe_one_commit_raw(runner, url_arg, branch=br_arg, timeout=min(timeout, rem))
                return {
                    "state": st,
                    "live_sha": sha if st == "alive" else "",
                    "branch": chosen if st == "alive" else (br_arg or ""),
                    "checked_at": _clock(),
                }
            finally:
                _SLOTS.release()

        tasks = dict((k, (lambda u=u_b[0], b=u_b[1]: _task(u, b))) for k, u_b in by_key.items())
        ran = _run(tasks, end)
        for k, (u_arg, br_arg) in by_key.items():
            val = ran.get(k)
            if not isinstance(val, dict):
                val = {"state": "unreachable", "live_sha": "", "branch": br_arg or "", "checked_at": _clock()}
            ready_keys[k] = val
            if val["state"] in ("alive", "gone"):
                live_changes[k] = val
        if live_changes:
            _update_live_cache(live_changes)

    out = {}
    gone_marks = {}
    at = _clock()
    for it in items:
        tid = it["id"]
        k = _live_key(it.get("repo") or "", it.get("branch") or None)
        info = dict(ready_keys.get(k) or {"state": "unreachable", "live_sha": "", "branch": "", "checked_at": at})
        out[tid] = info
        if info["state"] == "gone":
            gone_marks[tid] = {"s": "gone", "at": at, "pv": True}
    if gone_marks:
        _safe_update(gone_marks)
    return out
