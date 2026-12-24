"""The page of a person — a secret link that shows ONE gateway user the connection settings of his devices
(docs/k3/SPEC-wave3.md §5). Python 3 stdlib only; the page itself is vanilla JS/CSS (``static/user.*``).

The idea comes from goAmnezia pro (``lib/pages_server.py``): the path IS the key, a wrong key tells nothing about
itself, and the first HTML carries no secrets.

Routes (registered at import, ``auth="page"`` — the server only rate-limits; THIS module checks the token):

    GET  /p/<token>                     the shell: the person's name, a button, no keys, a one-time nonce in <meta>
    POST /p/<token>/keys   {nonce}      the settings of the person's devices (``ops.issue``, in-process), QR as path data
    GET  /p/<token>/file/<grant>/<name> one issued file (.conf .ovpn .mobileconfig .ps1 .crt ...) by a 1-hour grant
    GET  /p/<subtoken>/sub              the subscription for apps: base64 of the user's vless://, hysteria2:// and
                                        amneziawg:// lines (below)
    GET  /p/user.css|user.js|user-i18n-*.js|qr-slides.js|qr.js|give.js|give.css|give-i18n-*.js|icons.js   the static
         files of the page (public: no secrets)
    any  /p/...                         everything else — the 404 of an empty site (and a miss for the ban); GET of a
                                        path that looks like a link (a cut one) — the page of a wrong link

Admin side (``auth="admin"``, for the panel): ``GET|POST /api/gw/users/<id>/page``. The same functions serve the
bot and ``kaskadctl page``: ``enable(user) -> url``, ``rotate(user) -> url``, ``disable(user)``, ``url(user)``,
``status(user)``, ``pages()``. The subscription: ``GET|POST /api/gw/users/<id>/sub``, ``kaskadctl page sub``,
``sub_enable``, ``sub_rotate``, ``sub_disable``, ``sub_url``, ``sub_status``, ``subs()``.

Security (what each point defends):
  * the token is 43 chars of base64url (256 bits), kept in ``secrets.json`` as ``user.<id>.page`` (0600); the
    lookup compares it with every stored token in constant time, without an early exit;
  * a link that opens nothing — a wrong, replaced, switched-off or cut token, a deleted user's — ONE and the same
    page «Ссылка больше не действует — попросите новую» (``gone_page()``, 404; nothing in it depends on the token,
    so nothing tells whether it ever existed; stand T-G1b, N8); any other path or method — ONE 404 of an empty site
    (``not_found()``); 10 misses from one address in 5 minutes — 15 minutes of the same answers for everything;
  * the first HTML has no keys (preview robots and mail scanners fetch pages); after a real gesture (the page
    checks ``isTrusted``) it POSTs ``{nonce}`` — one-time, in memory, 5 minutes — and only then gets the settings;
    ``GET .../keys`` is 405; link-preview robots get 404 for ``keys``;
  * files: a grant of 1 hour per (device, inbound), issued with the keys, in memory; the file is built again on
    download (always current); no grant — 404;
  * ``Cache-Control: no-store``, ``X-Robots-Tag: noindex``, ``Referrer-Policy: no-referrer``, CSP
    ``default-src 'none'`` + own scripts/styles/connect only; QR codes are drawn from path data, not HTML;
  * a token is never logged and never put in a URL query; the logs carry names and ids.

QR: ``qrencode -t SVG -m 0 -o -`` through the runner, the text on STDIN (never in argv); the SVG is read into a
module matrix and sent as compact path data (``{"n", "d"}``) — the page draws it in a white tile with a quiet zone.
No qrencode — no QR, the page says so and the other items (link, file) stay; ``qr_status()`` tells the panel how to
install it.

The subscription for apps (incy, Karing, v2RayTun, Hiddify, v2rayN; docs/k3/SPEC-vless-inbound.md §8): a token of
its own per person (``user.<id>.sub`` in ``secrets.json``, the same strength, never the page's), on/rotate/off apart
from the page. ``GET /p/<subtoken>/sub`` -> 200 ``text/plain``, base64 (standard, padded) of the ``vless://`` and
``hysteria2://`` links of the user's active devices, one per line (``SUB_KINDS``: only links the apps understand; SOCKS5
gives ``socks5://``, not the ``socks://`` of v2rayN — left out), then the .conf of their AmneziaWG and WireGuard as
``amneziawg://<base64url .conf>#<name>`` (``SUB_CONF_KINDS``: the line of incy, as goAmnezia Pro all.txt; the apps that
do not know it get nothing from the line — Happ and Karing among them: a body of these lines alone gives them no server,
so the tab «Подписка» offers only the ``subscription_conf`` apps then, fix-26-sub); 3.3.7.15 F13: then the same lines
on the IPv6 of «принимать и выдавать» (the twins of ``_sub_plan``, name + « · IPv6»); 3.3.7.17: every line on the address the giving gives the user (``gw/give``,
handoff/SPEC-R4-mip-2026-11-02.md §4.2–4.5), the addresses of a fetch in ``gw/subseen``; ``profile-title`` and ``profile-update-interval`` for the apps. The deliberate exception to «no keys by GET»: the token is a secret of its own and opens nothing else. A
paused user or no device with these protocols — 200 with an empty body (the app says «empty»; not a miss); an unknown,
replaced or revoked token, a robot of link previews — the 404 and the miss of the page (one ban).

The coupling with the panel's public mode: ``panel_access()`` reads ``<panel dir>/access.json`` (``public``,
``port``, ``scheme``, ``host``); without it a link is only a path and ``access_note()`` says the page needs the
public mode (WP-P1/integration: write that file when the mode changes, or change ``panel_access`` here).
The generic 404 of the server for unknown paths must be ``not_found()`` — else a wrong token is told apart.
"""

import base64
import collections
import hashlib
import hmac
import html
import ipaddress
import os
import re
import threading
import time
import urllib.parse

from .. import paths, snapshot, state, sysrun, util
from .. import qr as qrmod
from .. import secrets as ksecrets
from . import lang as weblang
from . import portoff
from ..errors import KaskadError, LockedError
from ..i18n import tr
from ..gw import install_apps, issue_os, model, ops, registry, subrecipe
from .routes import HttpError, Response, json_response, route

TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{43}$")
SECRET_KEY = "user.%s.page"                          # secrets.json: the token of the person's page
SECRET_KEY_RE = re.compile(r"^user\.(u-[0-9a-f]{8})\.page$")
SUB_KEY = "user.%s.sub"                              # secrets.json: the token of the person's subscription for apps
SUB_KEY_RE = re.compile(r"^user\.(u-[0-9a-f]{8})\.sub$")
DEV_SUB_KEY = "dev.%s.sub"                           # secrets.json: per-device standalone subscription token (Ф9б / q15)
DEV_SUB_KEY_RE = re.compile(r"^dev\.(d-[0-9a-f]{8})\.sub$")
RANDOM_RE = re.compile(r"^[A-Za-z0-9_-]{32}$")       # nonce and grant: 24 random bytes in base64url
FILE_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")

NONCE_TTL = 300.0           # a nonce of the shell lives 5 minutes
GRANT_TTL = 3600.0          # a file grant — 1 hour
BAN_FAILURES = 10           # misses from one address ...
BAN_WINDOW = 300.0          # ... within 5 minutes ...
BAN_SECONDS = 900.0         # ... — 15 minutes of silence (the same 404)
TABLE_MAX = 4096            # a scanner must not grow the tables of the process
LOCK_WAIT = 4.0             # seconds the page waits for the state lock (a long `gw apply` holds it)
BUILD_WAIT = 5.0            # seconds a request waits for one of the BUILD_PARALLEL places
BUILD_PARALLEL = 3          # keys are built by at most 3 requests at a time
RETRY_AFTER = 3             # seconds, in 503 and the body of busy answers
QR_MAX_SVG = 8 * 1024 * 1024
QR_TIMEOUT = 15
QRENCODE = "qrencode"

FILE_FORMATS = ("conf", "ovpn", "mobileconfig", "ps1")
FILE_TYPES = {".mobileconfig": "application/x-apple-aspen-config", ".crt": "application/x-x509-ca-cert",
              ".ovpn": "application/x-openvpn-profile"}
ASSETS = {"user.css": "text/css; charset=utf-8", "user.js": "application/javascript; charset=utf-8",
          "user-i18n-ru.js": "application/javascript; charset=utf-8",
          "user-i18n-en.js": "application/javascript; charset=utf-8",
          "qr-slides.js": "application/javascript; charset=utf-8",          # the QR of a key in parts (3.3.2 №10)
          "qr.js": "application/javascript; charset=utf-8",                 # the QR of the page's own link (3.3.3 №38)
          # the same «Выдать настройки» as the panel (3.3.2, design k3/design/issue-qr): the component, its words, the icons
          "give.js": "application/javascript; charset=utf-8", "give.css": "text/css; charset=utf-8",
          "give-i18n-ru.js": "application/javascript; charset=utf-8",
          "give-i18n-en.js": "application/javascript; charset=utf-8",
          "icons.js": "application/javascript; charset=utf-8"}

CSP = ("default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; "
       "base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
SECURE_HEADERS = {
    "Cache-Control": "no-store, no-cache, must-revalidate, private",
    "Pragma": "no-cache",
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "X-Robots-Tag": "noindex, nofollow",
    "Referrer-Policy": "no-referrer",
    "Content-Security-Policy": CSP,
    "Cross-Origin-Resource-Policy": "same-origin",
}

# The body of a 404 of an empty site: the answer to a wrong token must not differ from the answer to any other path.
# It names no server (docs/k3/SPEC-wave4.md §3.8): behind nginx the site's own 404 is nginx's business.
NOT_FOUND_BODY = (b"<html>\r\n<head><title>404 Not Found</title></head>\r\n<body>\r\n"
                  b"<center><h1>404 Not Found</h1></center>\r\n"
                  b"</body>\r\n</html>\r\n")

# Link-preview and mail-scanning robots: they get no nonce-bound answers and no name.
BOT_RE = re.compile(
    r"(telegrambot|vkshare|facebookexternalhit|facebot|slackbot|slack-imgproxy|discordbot|twitterbot|"
    r"linkedinbot|skypeuripreview|mail\.ru_bot|googlebot|bingbot|yandex[a-z]*bot|redditbot|pinterestbot|"
    r"embedly|iframely|bot/|crawler|spider)|^whatsapp/", re.I)

_mono = time.monotonic          # tests patch it
_STATIC = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")


# ── the one 404 and the headers of the real answers ─────────────────────────

def not_found():
    """The 404 of an empty site. ``Server``, ``Date`` and ``Content-Length`` are the server's business."""
    return Response(404, NOT_FOUND_BODY, {"Content-Type": "text/html"})


def _secure(resp):
    resp.headers.update(SECURE_HEADERS)
    return resp


def _json(status, obj):
    return _secure(json_response(obj, status=status))


def _fail(status, reason, text, **extra):
    body = {"ok": False, "reason": reason, "error": text}
    body.update(extra)
    resp = _json(status, body)
    if status == 503:
        resp.headers["Retry-After"] = str(RETRY_AFTER)
    return resp


# ── guards in memory: misses and the ban, nonces, file grants ───────────────

def ip_key(ip):
    """The address a ban is kept for: an IPv4 address as it is, an IPv6 one — its /64 (one host of a /64 has billions
    of addresses to scan from), an IPv4-mapped IPv6 address — the IPv4 one."""
    try:
        a = ipaddress.ip_address(str(ip).split("%", 1)[0])
    except ValueError:
        return str(ip)
    if a.version == 6:
        if a.ipv4_mapped is not None:
            return str(a.ipv4_mapped)
        return a.exploded[:19] + "::/64"
    return str(a)


class Guards(object):
    """Everything the page keeps in memory (lost on restart — an open tab then says «обновите страницу»)."""

    def __init__(self):
        self._lock = threading.Lock()
        self.reset()

    def reset(self):
        with self._lock:
            self._misses = {}                        # ip -> [monotonic stamps]
            self._banned = {}                        # ip -> until
            self._nonces = collections.OrderedDict()  # nonce -> (page key, expires)
            self._grants = collections.OrderedDict()  # grant -> (page key, device, inbound, os, expires)
            self._ban_logged = -1e9

    # misses
    def banned(self, ip):
        ip = ip_key(ip)
        with self._lock:
            until = self._banned.get(ip)
            if until is None:
                return False
            if until <= _mono():
                del self._banned[ip]
                return False
            return True

    def miss(self, ip):
        """Count a miss of ``ip``; True when it has just been banned."""
        ip = ip_key(ip)
        now = _mono()
        with self._lock:
            stamps = [t for t in self._misses.get(ip, ()) if now - t < BAN_WINDOW]
            stamps.append(now)
            self._misses[ip] = stamps
            if len(self._misses) > TABLE_MAX:
                for k in [k for k, v in self._misses.items() if not v or now - v[-1] >= BAN_WINDOW]:
                    del self._misses[k]
                while len(self._misses) > TABLE_MAX:
                    self._misses.pop(next(iter(self._misses)))
            for k in [k for k, until in self._banned.items() if until <= now]:
                del self._banned[k]
            while len(self._banned) > TABLE_MAX:
                self._banned.pop(next(iter(self._banned)))
            if len(stamps) >= BAN_FAILURES:
                self._banned[ip] = now + BAN_SECONDS
                self._misses.pop(ip, None)
                return True
            return False

    def ban_log_due(self):
        """True at most once in 10 s: a scan from many addresses must not flood the log."""
        now = _mono()
        with self._lock:
            if now - self._ban_logged < 10.0:
                return False
            self._ban_logged = now
            return True

    # nonces
    @staticmethod
    def _new_random():
        return base64.urlsafe_b64encode(os.urandom(24)).decode("ascii")

    def nonce_issue(self, page):
        nonce = self._new_random()
        now = _mono()
        with self._lock:
            while self._nonces and next(iter(self._nonces.values()))[1] <= now:
                self._nonces.popitem(last=False)
            self._nonces[nonce] = (page, now + NONCE_TTL)
            while len(self._nonces) > TABLE_MAX:
                self._nonces.popitem(last=False)
        return nonce

    def nonce_take(self, page, nonce):
        """True once for a nonce of THIS page that has not expired; the nonce is gone after the call."""
        if not isinstance(nonce, str) or not RANDOM_RE.match(nonce):
            return False
        with self._lock:
            item = self._nonces.get(nonce)
            if item is None or item[0] != page:
                return False                         # not this page's: left alone (its owner may still use it)
            del self._nonces[nonce]
        return item[1] > _mono()

    # file grants
    def grant_issue(self, page, device, inbound, os_name):
        grant = self._new_random()
        now = _mono()
        with self._lock:
            while self._grants and next(iter(self._grants.values()))[4] <= now:
                self._grants.popitem(last=False)
            self._grants[grant] = (page, device, inbound, os_name, now + GRANT_TTL)
            while len(self._grants) > TABLE_MAX:
                self._grants.popitem(last=False)
        return grant

    def grant_get(self, page, grant):
        """(device, inbound, os) of a live grant of THIS page, else None (an expired one is dropped)."""
        if not isinstance(grant, str) or not RANDOM_RE.match(grant):
            return None
        with self._lock:
            item = self._grants.get(grant)
            if item is None:
                return None
            if item[4] <= _mono():
                del self._grants[grant]
                return None
        return (item[1], item[2], item[3]) if item[0] == page else None


GUARDS = Guards()
_BUILD = threading.BoundedSemaphore(BUILD_PARALLEL)


# ── tokens ──────────────────────────────────────────────────────────────────

def new_token():
    """43 characters of base64url — 32 random bytes (what ``token_urlsafe(32)`` gives; the stdlib module
    ``secrets`` is not used here on purpose, like in ``kaskad.secrets``)."""
    return base64.urlsafe_b64encode(os.urandom(32)).decode("ascii").rstrip("=")


def valid_token(value):
    return isinstance(value, str) and bool(TOKEN_RE.match(value))


def page_key(token):
    """What the memory tables hold instead of the token itself."""
    return hashlib.sha256(token.encode("ascii", "replace")).hexdigest()


_tokens_cache = (None, {}, {}, {})  # (parsed secrets doc, {uid: page}, {uid: sub}, {did: dev_sub})


def _load_tokens():
    """({uid: page}, {uid: sub}, {did: dev_sub}) of those that are on, cached per secrets file snapshot. Read-only."""
    global _tokens_cache
    doc = snapshot.read_json(paths.secrets_file())
    cached = _tokens_cache
    if doc is not None and cached[0] is doc:
        return cached[1], cached[2], cached[3]
    values = doc.get("values") if isinstance(doc, dict) else None
    pages, subs, dev_subs = {}, {}, {}
    if isinstance(values, dict):
        for key, val in values.items():
            if not isinstance(key, str) or not valid_token(val):
                continue
            m = SECRET_KEY_RE.match(key)
            if m:
                pages[m.group(1)] = val
                continue
            m = SUB_KEY_RE.match(key)
            if m:
                subs[m.group(1)] = val
                continue
            m = DEV_SUB_KEY_RE.match(key)
            if m:
                dev_subs[m.group(1)] = val
    _tokens_cache = (doc, pages, subs, dev_subs)
    return pages, subs, dev_subs


def _all_tokens():
    """({user id: token of the page}, {user id: token of the subscription}) of those that are on."""
    pages, subs, _dev_subs = _load_tokens()
    return pages, subs


def _stored_tokens():
    """{user id: token} of the pages that are on."""
    return _load_tokens()[0]


def _stored_sub_tokens():
    """{user id: token} of the subscriptions that are on."""
    return _load_tokens()[1]


def _stored_dev_sub_tokens():
    """{device id: token} of the per-device subscriptions that are on."""
    return _load_tokens()[2]


def find_token(token, sub=False):
    """The id of the user the token belongs to (a page's, or with ``sub`` a subscription's — never the other kind),
    else None. Compares with every stored token in constant time (no early exit): the time says nothing about which
    of them was close."""
    if not valid_token(token):
        return None
    cand = token.encode("ascii")
    found = None
    for uid, stored in (_stored_sub_tokens() if sub else _stored_tokens()).items():
        if hmac.compare_digest(stored.encode("ascii"), cand):
            found = uid
    return found


def find_dev_sub_token(token):
    """Device id of a per-device standalone subscription token (never matches user page/sub tokens), else None.
    Compares with every stored device subscription token in constant time without early exit."""
    if not valid_token(token):
        return None
    cand = token.encode("ascii")
    found = None
    for did, stored in _stored_dev_sub_tokens().items():
        if hmac.compare_digest(stored.encode("ascii"), cand):
            found = did
    return found


def _user_by_id(uid):
    st = snapshot.read_json(paths.state())
    for u in model.users(st if isinstance(st, dict) else {}):
        if u.get("id") == uid:
            return u
    return None


def _device_and_user(did):
    st = snapshot.read_json(paths.state())
    st = st if isinstance(st, dict) else {}
    dev = model.find_device(st, did)
    if dev is None:
        return None, None
    user = model.find_user(st, dev.get("user"))
    if user is None:
        return None, None
    return dev, user


def authorize(req, token=None, sub=False):
    """The user the token of the request's path belongs to (``sub`` — a subscription's token), or None — then the
    caller answers ``not_found()``. A banned address gets None without being looked at; a miss is counted and may
    start a ban (one ban for the page and the subscription)."""
    ip = req.client_ip or "-"
    if GUARDS.banned(ip):
        return None
    token = token if token is not None else req.match.group("token")
    uid = find_token(token, sub=sub)
    user = _user_by_id(uid) if uid else None
    if user is None:
        if GUARDS.miss(ip) and GUARDS.ban_log_due():
            util.log_tr("journal.page.banned", ip=ip, min=int(BAN_SECONDS // 60), n=int(BAN_FAILURES))
        return None
    if getattr(req, "listener", None) == "public":
        portoff.mark_port_link()        # someone opens a link of people on the port (one given before 3.3.7.5 too)
    return user


def authorize_device_sub(req, token=None):
    """(device, user) of a per-device subscription token, or (None, None) -> caller returns ``not_found()``.
    Uses the same IP ban table and constant-time comparison as user subscriptions."""
    ip = req.client_ip or "-"
    if GUARDS.banned(ip):
        return None, None
    token = token if token is not None else req.match.group("token")
    did = find_dev_sub_token(token)
    dev, user = _device_and_user(did) if did else (None, None)
    if dev is None or user is None:
        if GUARDS.miss(ip) and GUARDS.ban_log_due():
            util.log_tr("journal.page.banned", ip=ip, min=int(BAN_SECONDS // 60), n=int(BAN_FAILURES))
        return None, None
    if getattr(req, "listener", None) == "public":
        portoff.mark_port_link()
    return dev, user


# ── the link: panel access, qrencode, the admin functions ───────────────────

def panel_access():
    """Where the panel can be reached from outside: ``{"public", "scheme", "host", "port"}``. The panel's public
    mode (WP-P1) is written to ``<panel dir>/access.json`` (``public``, ``port``, ``scheme``, optional ``host`` —
    a domain); ``panel.json`` and ``config.json`` of that directory are looked at too. Without it — not public."""
    acc = {"public": False, "scheme": "https", "host": "", "port": None}
    for name in ("access.json", "panel.json", "config.json"):
        doc = snapshot.read_json(os.path.join(paths.panel_dir(), name))
        if not isinstance(doc, dict):
            continue
        flag = next((doc[k] for k in ("public", "public_mode", "open") if k in doc), None)
        if flag is None:
            continue
        acc["public"] = bool(flag)
        port = doc.get("port", doc.get("public_port"))
        acc["port"] = port if isinstance(port, int) and not isinstance(port, bool) and 0 < port < 65536 else None
        acc["scheme"] = "http" if doc.get("scheme") == "http" else "https"
        acc["host"] = doc["host"].strip() if isinstance(doc.get("host"), str) else ""
        break
    return acc


# The notes are catalog keys (3.3.2: the language changes on the fly): ``tr`` where a document is built. The old
# names ``NOTE_CLOSED`` etc. still give the text in the current language (``__getattr__`` below).
_NOTE_KEYS = {"NOTE_CLOSED": "panel.userpage.noteClosed", "NOTE_NO_HOST": "panel.userpage.noteNoHost",
              "NOTE_NO_QR": "panel.userpage.noteNoQr", "NOTE_SUB_EMPTY": "panel.userpage.noteSubEmpty",
              "NOTE_SUB_PAUSED": "panel.userpage.noteSubPaused"}


def __getattr__(name):
    """``userpage.NOTE_*`` — the text of the note in the current language (PEP 562: looked up on every access)."""
    if name in _NOTE_KEYS:
        return tr(_NOTE_KEYS[name])
    raise AttributeError("module %r has no attribute %r" % (__name__, name))


def _format_url(acc, host, token):
    scheme = "http" if acc.get("scheme") == "http" else "https"
    port = acc.get("port")
    h = host if not (":" in host and not host.startswith("[")) else "[%s]" % host     # an IPv6 literal
    netloc = h if (not port or port == {"https": 443, "http": 80}[scheme]) else "%s:%d" % (h, port)
    return "%s://%s/p/%s" % (scheme, netloc, token)


def access_note(st=None):
    """Why a link cannot be opened by a person yet ("" — it can): the panel is closed, or the node has no address."""
    acc = panel_access()
    if not acc["public"]:
        return tr("panel.userpage.noteClosed")
    host = acc["host"] or model.public_host(st if st is not None else (snapshot.read_json(paths.state()) or {}))
    return "" if host else tr("panel.userpage.noteNoHost")


def qr_status(runner=None):
    """{"available": bool, "note": str} — whether the node can draw QR codes for the page."""
    runner = runner or sysrun.default_runner()
    ok = bool(runner.which(QRENCODE))
    return {"available": ok, "note": "" if ok else tr("panel.userpage.noteNoQr")}


def _token_of(uid):
    return _stored_tokens().get(uid)


def _resolve(ref):
    """The user (dict of state.json) by id or name; KaskadError when there is none."""
    return model.get_user(state.load(), ref)


def _link(uid, token, st=None):
    """(path, url): the absolute link when the panel is public and the node has an address, else url is None."""
    path = "/p/%s" % token
    acc = panel_access()
    if not acc["public"]:
        return path, None
    host = acc["host"] or model.public_host(st if st is not None else (snapshot.read_json(paths.state()) or {}))
    if not host:
        return path, None
    if acc.get("port") not in (None, {"https": 443, "http": 80}.get(acc.get("scheme"), 443)):
        portoff.mark_port_link()        # 3.3.7.5 круг 3: a link with the port given — the port never goes off by itself
    return path, _format_url(acc, host, token)


def status(ref):
    """What the admin sees for one user: ``{"user": {...}, "enabled", "path", "url", "public", "note", "qr"}``.
    The link carries the token — this is the only place besides ``url``/``enable``/``rotate`` that shows it."""
    st = state.load()
    u = model.get_user(st, ref)
    token = _token_of(u["id"])
    acc = panel_access()
    path, link = _link(u["id"], token, st) if token else (None, None)
    note = access_note(st) if token else ""
    qr = qr_status()
    return {"user": {"id": u["id"], "name": u["name"], "enabled": u.get("enabled", True) is not False},
            "enabled": bool(token), "path": path, "url": link, "public": acc["public"], "note": note,
            "qr": qr["available"], "qr_note": qr["note"]}


def url(ref):
    """The link to give the person: absolute when the panel is public (https://<node>:<port>/p/<token>), else just
    the path ``/p/<token>`` (see ``access_note``); None when the page is off. KaskadError for an unknown user."""
    u = _resolve(ref)
    token = _token_of(u["id"])
    if not token:
        return None
    path, link = _link(u["id"], token)
    return link or path


def _prune(sec, st):
    """Tokens (of pages, user subscriptions and device subscriptions) of removed users/devices leave the file."""
    alive_u = set(u.get("id") for u in model.users(st))
    alive_d = set(d.get("id") for d in model.devices(st))
    for key in list(sec):
        m = SECRET_KEY_RE.match(key) or SUB_KEY_RE.match(key)
        if m and m.group(1) not in alive_u:
            sec.delete(key)
            continue
        m = DEV_SUB_KEY_RE.match(key)
        if m and m.group(1) not in alive_d:
            sec.delete(key)


def _change(ref, fn):
    """Under the state lock: ``fn(sec, user)`` changes the secrets; saved; the read cache is dropped."""
    with state.locked():
        st = state.load()
        u = model.get_user(st, ref)
        sec = ksecrets.load()
        out = fn(sec, u)
        _prune(sec, st)
        sec.save()
    snapshot.bump()
    return u, out


def enable(ref):
    """Switch the person's page on (a token is made once; on again — the same link). Returns ``url(ref)``."""
    def fn(sec, u):
        key = SECRET_KEY % u["id"]
        if valid_token(sec.get(key)):
            return False
        sec.set(key, new_token())
        return True
    u, made = _change(ref, fn)
    if made:
        util.log_tr("journal.page.on", name=u["name"], id=u["id"])
    return url(u["id"])


def rotate(ref):
    """A new link: the old one stops working at once (404). Switches the page on if it was off."""
    def fn(sec, u):
        sec.set(SECRET_KEY % u["id"], new_token())
    u, _ = _change(ref, fn)
    util.log_tr("journal.page.rotated", name=u["name"], id=u["id"])
    return url(u["id"])


def disable(ref):
    """Switch the page off: the link dies. True if it was on."""
    def fn(sec, u):
        return sec.delete(SECRET_KEY % u["id"])
    u, was = _change(ref, fn)
    if was:
        util.log_tr("journal.page.off", name=u["name"], id=u["id"])
    return bool(was)


def pages():
    """Users with a page, by name: ``[{"user", "name", "enabled", "path", "url"}]`` (``enabled`` — the PERSON is
    enabled; a disabled person's page shows «доступ приостановлен»). Stale tokens of deleted users are skipped."""
    st = snapshot.read_json(paths.state())
    st = st if isinstance(st, dict) else {}
    tokens = _stored_tokens()
    out = []
    for u in model.users(st):
        token = tokens.get(u.get("id"))
        if not token:
            continue
        path, link = _link(u["id"], token, st)
        out.append({"user": u["id"], "name": u.get("name", ""), "enabled": u.get("enabled", True) is not False,
                    "path": path, "url": link})
    out.sort(key=lambda r: (str(r["name"]).casefold(), r["user"]))
    return out


def page_users():
    """{user id: True} for the users whose page is on — the panel adds the flag to its list of people."""
    return dict((uid, True) for uid in _stored_tokens())


# ── the subscription for apps: the admin side ──────────────────────────────

SUB_KINDS = model.SUB_KINDS                  # inbound -> the schemes of its links apps take by a subscription
SUB_CONF_KINDS = model.SUB_CONF_KINDS        # inbounds whose .conf goes in as amneziawg://<base64url .conf>#<name>
SUB_INTERVAL = 12                            # hours: profile-update-interval


def _sub_kinds_of(st, device):
    """The subscription's inbounds of an active device that are installed and enabled."""
    usable = set(model.enabled_kinds(st))
    return [k for k in device.get("access") or [] if k in SUB_KINDS and k in usable and registry.get(k) is not None]


def _sub_conf_kinds_of(st, device):
    """The inbounds of the WireGuard family of a device that go into the subscription as ``amneziawg://`` lines
    (``SUB_CONF_KINDS``: installed, enabled, granted), 3.1 → 2.0 → 1.5 → WireGuard."""
    usable, acc = set(model.enabled_kinds(st)), set(device.get("access") or [])
    return [k for k in SUB_CONF_KINDS if k in acc and k in usable and registry.get(k) is not None]


def _sub_devices(st, uid):
    """Active devices of the user that the subscription carries (no secrets: for the counter of the admin)."""
    return [d for d in model.devices(st, user=uid)
            if model.device_active(st, d) and (_sub_kinds_of(st, d) or _sub_conf_kinds_of(st, d))]


def _sub_carries(st, devices):
    """What the subscription of ``devices`` holds, for the apps of the tab «Подписка» (fix-26-sub): ``links`` —
    vless:// or hysteria2:// lines, ``confs`` — amneziawg:// lines (only incy reads them; Happ and Karing take nothing
    from a subscription of these lines alone). By the protocols of the devices: a recipe only leaves rows out
    (``_usable``), so a False here is exact; a True may find no line in the body."""
    return {"links": any(_sub_kinds_of(st, d) for d in devices),
            "confs": any(_sub_conf_kinds_of(st, d) for d in devices)}


def _sub_link(token, st=None):
    path, link = _link(None, token, st)
    return path + "/sub", (link + "/sub" if link else None)


def sub_status(ref):
    """What the admin sees of the subscription: ``{"user", "enabled", "path", "url", "public", "note", "devices",
    "empty_note", "qr", "qr_note", "carries"}`` (``carries`` — ``_sub_carries``: which kinds of lines the body holds).
    Like ``status`` — the link carries the token. The same for the panel, CLI (``page sub … --json``) and MCP
    (``page_sub_*``); the apps of the subscription — only in ``admin_sub_doc``."""
    st = state.load()
    u = model.get_user(st, ref)
    token = _stored_sub_tokens().get(u["id"])
    acc = panel_access()
    path, link = _sub_link(token, st) if token else (None, None)
    person_on = u.get("enabled", True) is not False
    devices = _sub_devices(st, u["id"]) if person_on else []
    count = len(devices)
    empty = "" if count else tr("panel.userpage.noteSubPaused" if not person_on else "panel.userpage.noteSubEmpty")
    qr = qr_status()
    return {"user": {"id": u["id"], "name": u["name"], "enabled": person_on},
            "enabled": bool(token), "path": path, "url": link, "public": acc["public"],
            "note": access_note(st) if token else "", "devices": count, "empty_note": empty,
            "interval": SUB_INTERVAL, "qr": qr["available"], "qr_note": qr["note"],
            "carries": _sub_carries(st, devices)}


def admin_sub_doc(ref):
    """``sub_status`` + ``apps`` for the panel (GET/POST ``/api/gw/users/<id>/sub``): the apps that take the
    subscription, ``{platform: block}`` of the catalog (``install_apps.sub_blocks``) — the tab «Подписка» of «Выдать
    настройки» lists them as «Установите приложение» of a key; by what this subscription holds (``carries``: only
    AmneziaWG and WireGuard — only the apps that read amneziawg://, fix-26-sub). Not in CLI/MCP: ~11 KB of catalog on
    every call."""
    doc = sub_status(ref)
    # Check whether a public URL is possible before the UI creates a token.
    # Do not call _link here: it marks a port as used when issuing a link.
    doc["link_ready"] = bool(doc["public"] and (panel_access()["host"] or model.public_host(state.load())))
    return dict(doc, apps=install_apps.sub_blocks(doc["carries"]))


def sub_url(ref):
    """The link to add in an app (absolute when the panel is public, else the path); None when it is off."""
    u = _resolve(ref)
    token = _stored_sub_tokens().get(u["id"])
    if not token:
        return None
    path, link = _sub_link(token)
    return link or path


def sub_enable(ref):
    """Switch the subscription on (a token is made once; on again — the same link). Returns ``sub_url(ref)``."""
    def fn(sec, u):
        key = SUB_KEY % u["id"]
        if valid_token(sec.get(key)):
            return False
        sec.set(key, new_token())
        return True
    u, made = _change(ref, fn)
    if made:
        util.log_tr("journal.sub.on", name=u["name"], id=u["id"])
    return sub_url(u["id"])


def sub_rotate(ref):
    """A new link: the old one stops working at once (404). Switches the subscription on if it was off."""
    def fn(sec, u):
        sec.set(SUB_KEY % u["id"], new_token())
    u, _ = _change(ref, fn)
    util.log_tr("journal.sub.rotated", name=u["name"], id=u["id"])
    return sub_url(u["id"])


def sub_disable(ref):
    """Revoke the subscription: the link dies. True if it was on."""
    def fn(sec, u):
        return sec.delete(SUB_KEY % u["id"])
    u, was = _change(ref, fn)
    if was:
        util.log_tr("journal.sub.off", name=u["name"], id=u["id"])
    return bool(was)


def sub_users():
    """{user id: True} for the users whose subscription is on — the mark in the panel's list of people."""
    return dict((uid, True) for uid in _stored_sub_tokens())


def subs():
    """Users with a subscription, by name: ``[{"user", "name", "enabled", "devices"}]`` — no links."""
    st = snapshot.read_json(paths.state())
    st = st if isinstance(st, dict) else {}
    tokens = _stored_sub_tokens()
    out = []
    for u in model.users(st):
        if not tokens.get(u.get("id")):
            continue
        on = u.get("enabled", True) is not False
        out.append({"user": u["id"], "name": u.get("name", ""), "enabled": on,
                    "devices": len(_sub_devices(st, u["id"])) if on else 0})
    out.sort(key=lambda r: (str(r["name"]).casefold(), r["user"]))
    return out


# ── per-device standalone subscription (Ф9б / q15): admin side ──────────────

def _dev_sub_link(token, st=None):
    path = "/p/d/%s/sub" % token
    acc = panel_access()
    if not acc["public"]:
        return path, None
    host = acc["host"] or model.public_host(st if st is not None else (snapshot.read_json(paths.state()) or {}))
    if not host:
        return path, None
    if acc.get("port") not in (None, {"https": 443, "http": 80}.get(acc.get("scheme"), 443)):
        portoff.mark_port_link()
    return path, _format_url(acc, host, "d/" + token) + "/sub"


def _dev_change(ref, fn):
    """Under the state lock: ``fn(sec, device)`` mutates secrets; saved; snapshot cache bumped."""
    with state.locked():
        st = state.load()
        d = model.get_device(st, ref)
        sec = ksecrets.load()
        out = fn(sec, d)
        _prune(sec, st)
        sec.save()
    snapshot.bump()
    return d, out


def dev_sub_status(ref):
    """Admin status of a single device's standalone subscription (carries token only when enabled)."""
    st = state.load()
    d = model.get_device(st, ref)
    u = model.find_user(st, d.get("user")) or {"id": d.get("user"), "name": "", "enabled": False}
    token = _stored_dev_sub_tokens().get(d["id"])
    acc = panel_access()
    path, link = _dev_sub_link(token, st) if token else (None, None)
    user_on = u.get("enabled", True) is not False
    dev_on = d.get("enabled", True) is not False
    active = user_on and dev_on
    devs = [d] if active and (_sub_kinds_of(st, d) or _sub_conf_kinds_of(st, d)) else []
    empty = "" if devs else tr("panel.userpage.noteSubPaused" if not active else "panel.userpage.noteSubEmpty")
    qr = qr_status()
    return {"device": {"id": d["id"], "name": d.get("name") or "", "user": u.get("id"), "enabled": dev_on},
            "user": {"id": u.get("id"), "name": u.get("name") or "", "enabled": user_on},
            "enabled": bool(token), "path": path, "url": link, "public": acc["public"],
            "note": access_note(st) if token else "", "devices": len(devs), "empty_note": empty,
            "interval": SUB_INTERVAL, "qr": qr["available"], "qr_note": qr["note"],
            "carries": _sub_carries(st, devs)}


def admin_dev_sub_doc(ref):
    """``dev_sub_status`` + ``apps`` catalog for the panel (GET/POST ``/api/gw/devices/<id>/sub``)."""
    doc = dev_sub_status(ref)
    return dict(doc, apps=install_apps.sub_blocks(doc["carries"]))


def dev_sub_url(ref):
    """Standalone subscription link for one device (absolute if public, else path), or None if off."""
    d = model.get_device(state.load(), ref)
    token = _stored_dev_sub_tokens().get(d["id"])
    if not token:
        return None
    path, link = _dev_sub_link(token)
    return link or path


def dev_sub_enable(ref):
    """Enable per-device subscription (idempotent: keeps existing token if valid). Returns ``dev_sub_url``."""
    def fn(sec, d):
        key = DEV_SUB_KEY % d["id"]
        if valid_token(sec.get(key)):
            return False
        sec.set(key, new_token())
        return True
    d, made = _dev_change(ref, fn)
    if made:
        util.log_tr("gw_sub.log.dev_on", dev=d["id"], name=d.get("name") or "")
    return dev_sub_url(d["id"])


def dev_sub_rotate(ref):
    """Rotate per-device subscription token: old link returns 404 immediately. Enables if off."""
    def fn(sec, d):
        sec.set(DEV_SUB_KEY % d["id"], new_token())
    d, _ = _dev_change(ref, fn)
    util.log_tr("gw_sub.log.dev_rotated", dev=d["id"], name=d.get("name") or "")
    return dev_sub_url(d["id"])


def dev_sub_disable(ref):
    """Revoke per-device subscription token: link dies immediately. Returns True if it was on."""
    def fn(sec, d):
        return sec.delete(DEV_SUB_KEY % d["id"])
    d, was = _dev_change(ref, fn)
    if was:
        util.log_tr("gw_sub.log.dev_off", dev=d["id"], name=d.get("name") or "")
    return bool(was)


def dev_sub_prune_device(did):
    """Best-effort removal of a deleted device's standalone subscription token."""
    if not isinstance(did, str) or not re.match(r"^d-[0-9a-f]{8}$", did):
        return False
    try:
        with state.locked(timeout=LOCK_WAIT):
            st = state.load()
            sec = ksecrets.load()
            was = sec.delete(DEV_SUB_KEY % did)
            _prune(sec, st)
            if was:
                sec.save()
    except (KaskadError, OSError):
        return False
    if was:
        snapshot.bump()
    return bool(was)


def dev_sub_devices():
    """{device id: True} for devices with an active per-device subscription token."""
    return dict((did, True) for did in _stored_dev_sub_tokens())


def dev_subs():
    """Devices with a standalone subscription (no tokens exposed)."""
    st = snapshot.read_json(paths.state())
    st = st if isinstance(st, dict) else {}
    tokens = _stored_dev_sub_tokens()
    out = []
    for d in model.devices(st):
        if not tokens.get(d.get("id")):
            continue
        out.append({"device": d["id"], "name": d.get("name") or "", "user": d.get("user"),
                    "enabled": model.device_active(st, d)})
    out.sort(key=lambda r: (str(r["name"]).casefold(), r["device"]))
    return out


# ── the operating system of the visitor ─────────────────────────────────────

def detect_os(user_agent):
    """A platform of the gateway model (``ios``, ``android``, ``androidtv``, ``windows``, ``macos``, ``linux``) from
    the User-Agent, else ``other``. iPadOS 13+ says «Macintosh» like a Mac — it is told apart on the page (a Mac
    has no touch screen): ``navigator.maxTouchPoints`` upgrades ``macos`` to ``ios`` there."""
    ua = (user_agent or "").lower()
    if "iphone" in ua or "ipad" in ua or "ipod" in ua:
        return "ios"
    if "android" in ua:
        if any(w in ua for w in (" tv", "smart-tv", "smarttv", "bravia", "shield", "mibox", "googletv")) \
                or re.search(r"\baft[a-z0-9]{1,5}\b", ua):
            return "androidtv"
        return "android"
    if "windows" in ua:
        return "windows"
    if "macintosh" in ua or "mac os x" in ua:
        return "macos"
    if "cros" in ua or "linux" in ua or "x11" in ua:
        return "linux"
    return "other"


def is_bot(user_agent):
    return bool(BOT_RE.search(user_agent or ""))


# ── QR: qrencode -t SVG -> module matrix -> compact path data ───────────────

_RE_VIEWBOX = re.compile(r'viewBox="\s*0\s+0\s+(\d+(?:\.\d+)?)\s+(\d+(?:\.\d+)?)\s*"')
_RE_TAG = re.compile(r"<(rect|use|path|g)\b([^>]*?)/?>", re.S)
_RE_ATTR = re.compile(r'([A-Za-z_:][\w:.-]*)\s*=\s*"([^"]*)"')
_RE_TRANSLATE = re.compile(r"translate\(\s*(-?[\d.]+)\s*[, ]\s*(-?[\d.]+)\s*\)")
_RE_PATH_CMD = re.compile(r"([MmHhVvZz])\s*(-?\d+(?:\.\d+)?)?(?:\s*,\s*|\s+)?(-?\d+(?:\.\d+)?)?")


def _num(text, default=0.0):
    try:
        return float(text)
    except (TypeError, ValueError):
        return default


def _is_light(fill):
    f = (fill or "").strip().lower()
    return f in ("#fff", "#ffffff", "white", "none", "")


def _path_modules(d, tx, ty, put):
    """Modules of a qrencode ``--svg-path`` style path: ``M x,y h len`` strokes of one module height."""
    x = y = 0.0
    for m in _RE_PATH_CMD.finditer(d):
        cmd, a, b = m.group(1), m.group(2), m.group(3)
        if cmd == "M" and a is not None and b is not None:
            x, y = float(a), float(b)
        elif cmd == "m" and a is not None and b is not None:
            x, y = x + float(a), y + float(b)
        elif cmd == "H" and a is not None:
            put(x + tx, y + ty - 0.5, float(a) - x)
            x = float(a)
        elif cmd == "h" and a is not None:
            put(x + tx, y + ty - 0.5, float(a))
            x += float(a)
        elif cmd == "V" and a is not None:
            y = float(a)
        elif cmd == "v" and a is not None:
            y += float(a)


def parse_qr_svg(svg):
    """``{"n": modules per side, "d": path data}`` from the SVG of ``qrencode -t SVG``, or None when the text is not
    a QR code we can read. Reads the three shapes qrencode has used: ``<rect width=1>`` per module (also ``--rle``
    runs), ``<use>`` of a one-module symbol, one ``<path>`` of ``M x,y h len`` strokes (``--svg-path``). The quiet
    zone is cut off (the page draws its own). The result is checked: a square of 21..177 modules (version 1..40)
    whose top-left finder pattern is intact."""
    if not isinstance(svg, str) or not svg or len(svg) > QR_MAX_SVG:
        return None
    vb = _RE_VIEWBOX.search(svg)
    if not vb or vb.group(1) != vb.group(2):
        return None
    size = _num(vb.group(1))
    side = int(size)
    if size != side or not 21 <= side <= 400:
        return None
    grid = [bytearray(side) for _ in range(side)]

    def put(x, y, w, h=1.0):
        xi, yi, wi, hi = int(round(x)), int(round(y)), int(round(w)), int(round(h))
        for yy in range(max(yi, 0), min(yi + hi, side)):
            row = grid[yy]
            for xx in range(max(xi, 0), min(xi + wi, side)):
                row[xx] = 1

    tx = ty = 0.0
    unit = (1.0, 1.0)
    for tag in _RE_TAG.finditer(svg):
        kind = tag.group(1)
        attrs = dict(_RE_ATTR.findall(tag.group(2)))
        tr = _RE_TRANSLATE.search(attrs.get("transform", ""))
        if kind == "g":
            if tr and attrs.get("id") == "Pattern":
                tx, ty = _num(tr.group(1)), _num(tr.group(2))
        elif kind == "rect":
            if "id" in attrs:                                            # <defs><rect id="p" .../></defs>
                unit = (_num(attrs.get("width"), 1.0), _num(attrs.get("height"), 1.0))
            elif not _is_light(attrs.get("fill", "#000000")) and not (
                    _num(attrs.get("width")) >= side and _num(attrs.get("height")) >= side):
                put(_num(attrs.get("x")) + tx, _num(attrs.get("y")) + ty, _num(attrs.get("width"), 1.0),
                    _num(attrs.get("height"), 1.0))
        elif kind == "use":
            put(_num(attrs.get("x")) + tx, _num(attrs.get("y")) + ty, unit[0], unit[1])
        elif kind == "path" and "d" in attrs:
            ptx, pty = (_num(tr.group(1)), _num(tr.group(2))) if tr else (0.0, 0.0)
            _path_modules(attrs["d"], ptx, pty, put)
    ys = [y for y in range(side) if any(grid[y])]
    xs = [x for x in range(side) if any(grid[y][x] for y in ys)]
    if not ys or not xs:
        return None
    n = xs[-1] - xs[0] + 1
    if ys[-1] - ys[0] + 1 != n or not 21 <= n <= 177 or (n - 17) % 4:
        return None
    rows = [grid[y][xs[0]:xs[0] + n] for y in range(ys[0], ys[0] + n)]
    if any(not rows[0][i] or not rows[6][i] or not rows[i][0] or not rows[i][6] for i in range(7)):
        return None
    return {"n": n, "d": _matrix_path(rows, n)}


def _matrix_path(rows, n):
    """Path data of the dark modules: a horizontal stroke per run, ``M x y.5 h len`` (relative ``m`` inside a row);
    drawn with ``stroke-width: 1`` (the half module centres the stroke on the row)."""
    parts = []
    for y in range(n):
        row, x, end, first = rows[y], 0, 0, True
        while x < n:
            if not row[x]:
                x += 1
                continue
            e = x
            while e < n and row[e]:
                e += 1
            if first:
                parts.append("M%d %d.5h%d" % (x, y, e - x))
                first = False
            else:
                parts.append("m%d 0h%d" % (x - end, e - x))
            end = x = e
    return "".join(parts)


def qr_matrix(runner, text):
    """The QR code of ``text`` as ``{"n", "d"}`` or None (no qrencode, the text does not fit, odd output). The
    text goes to qrencode on stdin — it is a secret and must not appear in the argv of a process."""
    if not text or not isinstance(text, str):
        return None
    # the byte mode (-8) and the level as the panel draws it (qr.version_of: the smallest version, "M" only when it
    # fits the same one) — a code of /p/ is of the very version of the panel and the wizard: the same limit of the
    # camera, not one version less in a mixed mode (3.3.3 №38)
    level = qrmod.version_of(text)[1] or "L"
    res = runner.run([QRENCODE, "-8", "-l", level, "-t", "SVG", "-m", "0", "-o", "-"], input=text, timeout=QR_TIMEOUT)
    if not res.ok:
        return None
    return parse_qr_svg(res.out)


# ── the settings of the person's devices ────────────────────────────────────

def _file_name(item):
    name = item.get("filename")
    return name if isinstance(name, str) and FILE_NAME_RE.match(name) else None


def _item_out(runner, token, grant, item, qr_ok):
    """One entry of an issuance for the page: the format, the title, the notes and — by format — the text
    (``body``), the fields, the QR codes, the file link."""
    fmt = str(item.get("format") or "")
    out = {"format": fmt, "title": str(item.get("title") or ""),
           "notes": [str(n) for n in (item.get("notes") or []) if n]}
    body = item.get("body")
    if fmt == "qr":
        texts = [t for t in (body if isinstance(body, list) else [body]) if isinstance(t, str) and t]
        codes = [qr_matrix(runner, t) for t in texts] if qr_ok else []
        drawn = bool(texts) and len(codes) == len(texts) and all(codes)
        out["qr"] = codes if drawn else None
        # for which app and in which format (the page names it under the code): by the text, as the panel does it
        out["qr_for"] = qrmod.qr_for(texts[0]) if texts else "text"
        if not drawn:
            out["texts"] = texts                       # kept only when it is the one way to the text (_qr_fallbacks)
    elif fmt == "fields":
        out["fields"] = [[str(r[0]), str(r[1])] for r in (body if isinstance(body, list) else [])
                         if isinstance(r, (list, tuple)) and len(r) >= 2]
    else:
        out["body"] = body if isinstance(body, str) else ""
        if isinstance(item.get("body_ru_bypass"), str) and item["body_ru_bypass"]:
            out["body_ru_bypass"] = item["body_ru_bypass"]
        name = _file_name(item)
        if name and fmt in FILE_FORMATS and out["body"]:
            out["filename"] = name
            out["file"] = "/p/%s/file/%s/%s" % (token, grant, name)
    return out


def _install_out(runner, block, qr_ok):
    """«Установите приложение» for the page: the block of ``ops.issue`` with the QR of every store link (``{"n", "d"}``,
    drawn by qrencode here as the codes of the keys; the page itself draws only the QR of its own address, KaskadQR,
    3.3.3 №38) — scanned from a computer by the phone."""
    if not isinstance(block, dict):
        return None
    out = {"supported": block.get("supported") is not False, "builtin": str(block.get("builtin") or ""),
           "text": str(block.get("text") or ""), "apps": []}
    for a in block.get("apps") or []:
        if not isinstance(a, dict):
            continue
        links = []
        for ln in a.get("links") or []:
            url = str((ln or {}).get("url") or "")
            if not url.startswith("https://"):
                continue
            links.append({"kind": str(ln.get("kind") or ""), "label": str(ln.get("label") or ""), "url": url,
                          "note": str(ln.get("note") or ""), "qr": qr_matrix(runner, url) if qr_ok else None})
        icon = str(a.get("icon") or "")
        out["apps"].append({"id": str(a.get("id") or ""), "name": str(a.get("name") or ""),
                            "recommended": bool(a.get("recommended")), "note": str(a.get("note") or ""), "links": links,
                            # the icon ships with the product: /p/apps/<id>.png, never a store's server
                            "icon": "/p/" + icon if ICON_PAT.match(icon) else "",
                            "fakes": str(a.get("fakes") or ""), "unverified": str(a.get("unverified") or "")})
    return out


def _support_out(sup, alts):
    """The support table for the page (SPEC-issue-fallbacks.md): the lines in the words of the page («Попросите
    администратора включить …» — the person cannot turn a protocol on himself) and the other protocols with state."""
    if not isinstance(sup, dict):
        return None
    def https(u):
        u = str(u or "")
        return u if u.startswith("https://") else ""
    levels = sup.get("levels")
    return {"level": str(sup.get("level") or ""), "text": str(sup.get("text") or ""), "min": str(sup.get("min") or ""),
            "note": str(sup.get("note") or ""), "unverified": str(sup.get("unverified") or ""),
            "guide": https(sup.get("guide")),
            # the level of every protocol on this platform (SPEC п. 4, FIX-332g №5): the page dims the chip of one the
            # platform cannot take and puts a triangle by a workaround, as the panel does
            "levels": dict((str(k), v) for k, v in (levels if isinstance(levels, dict) else {}).items()
                           if v in install_apps.LEVELS),
            "links": [{"label": str(l.get("label") or ""), "url": https(l.get("url"))} for l in sup.get("links") or []
                      if isinstance(l, dict) and https(l.get("url"))],
            "alternatives": [{"proto": str(a.get("proto") or ""), "title": str(a.get("title") or ""),
                              "state": str(a.get("state") or ""), "text": str(a.get("text") or ""),
                              "note": str(a.get("note") or "")}
                             for a in alts or [] if isinstance(a, dict)]}


def _qr_fallbacks(items):
    """A QR item that could not be drawn shows its text instead — but only when that is the one way to it: one text,
    and no other entry of the issuance carries the same (a WireGuard QR is the .conf that is listed beside it; the
    parts of an AmneziaVPN code are no text to paste)."""
    bodies = set(it.get("body") for it in items if it.get("body"))
    for it in items:
        if it.get("format") == "qr" and "texts" in it:
            texts = it.pop("texts")
            if len(texts) == 1 and texts[0] not in bodies:
                it["texts"] = texts


def _order(platform, usable):
    """The device's inbounds, best first: the matrix of its platform (issue_os), then what else it was granted."""
    first = [o["inbound"] for o in issue_os.offers(platform, available=usable)]
    return first + [k for k in usable if k not in first]


def _inbound_title(kind):
    ad = registry.get(kind)
    return issue_os.TITLES.get(kind) or (getattr(ad, "title", "") if ad is not None else "") or kind


def _inbound_shown(st, kind):
    """The title of the card of an inbound with the owner's label (T13: «AmneziaWG 2.0 — для роутеров»): only shown —
    the items, the file names and the links keep the titles of issue_os (SPEC-stage1-rename §3.1)."""
    from ..gw import rename
    lab = rename.inbound_label(st, kind)
    title = _inbound_title(kind)
    return tr("gw_rename.inbound_shown", title=title, label=lab) if lab else title


def _exit_choice_groups(st, lang=None):
    """Non-internal (``role != 'ru'``) exit groups available for optional client exit choice on ``/p/``."""
    from ..gw import policy
    source = policy.load(st).get("groups") or []
    out = []
    seen = set()
    for g in source:
        if not isinstance(g, dict):
            continue
        gid = g.get("id")
        if not isinstance(gid, str) or not re.fullmatch(r"main|g-[0-9a-f]{6}", gid) or gid in seen:
            continue
        if g.get("role") == "ru" or g.get("enabled", True) is False:
            continue
        seen.add(gid)
        title = str(g.get("title") or g.get("name") or "").strip()
        if not title:
            title = policy.label(g, lang) if gid == policy.MAIN else gid
        out.append({"id": gid, "title": title})
    return out


def _user_exit_choice_enabled(st, user, single_device=None):
    """Return True if ``client_exit_choice`` is active on the user's (or single device's) subscription recipe."""
    if not isinstance(user, dict):
        return False
    try:
        if single_device is not None:
            return subrecipe.client_exit_choice(st, user=user, device=single_device)
        if subrecipe.client_exit_choice(st, user=user):
            return True
        starts, ug_of = subrecipe._starts(st, None, user)
        _got, r_u, _sk = subrecipe._walk(st, starts, ug_of, lambda x: "client_exit_choice" in x)
        if r_u is not None and r_u.get("client_exit_choice") is False:
            return False
        for d in model.devices(st, user=user.get("id")):
            if model.device_active(st, d) and subrecipe.client_exit_choice(st, user=user, device=d):
                return True
    except Exception:                                                # noqa: BLE001 — never fail /p/ or /sub
        return False
    return False


def _user_own_exit_target(user, allowed_ids):
    src = user.get("cfg_src") if isinstance(user, dict) else None
    if isinstance(src, dict) and src.get("route") is not None:
        return "inherit"
    r = user.get("route") if isinstance(user, dict) else None
    gid = model.group_of_route(r)
    if gid is None and isinstance(r, dict):
        via = str(r.get("via") or "")
        if via.startswith("group:"):
            gid = via[len("group:"):]
    return gid if gid in allowed_ids else "inherit"


def _user_active_exit_title(st, user, lang=None):
    groups = _exit_choice_groups(st, lang=lang)
    by_id = dict((g["id"], g["title"]) for g in groups)
    r = user.get("route") if isinstance(user, dict) else None
    gid = model.group_of_route(r)
    if gid is None and isinstance(r, dict):
        via = str(r.get("via") or "")
        if via.startswith("group:"):
            gid = via[len("group:"):]
    if gid and gid in by_id:
        return by_id[gid]
    def_r = (model.peek(st).get("routes") or {}).get("default")
    def_gid = model.group_of_route(def_r)
    if def_gid and def_gid in by_id:
        return by_id[def_gid]
    return None


def _user_exit_choice_doc(st, user, page, lang=None):
    groups = _exit_choice_groups(st, lang=lang)
    allowed_ids = set(g["id"] for g in groups)
    cur_target = _user_own_exit_target(user, allowed_ids)
    auto_title = "Auto" if (lang or "ru") == "en" else tr("gw_cfg.how.inherit", lang).capitalize()
    options = [{"id": "inherit", "title": auto_title}] + groups
    return {
        "enabled": True,
        "current": cur_target,
        "route_nonce": GUARDS.nonce_issue("route:" + page),
        "options": options,
    }


def _inbound_endpoints(st, d, kind, addr_ctx):
    try:
        from ..gw import addresses, give
        if addr_ctx[0] is False:
            addr_ctx[0] = addresses.load_cache()
            addr_ctx[1] = give.pool(st, addr_ctx[0])
        m, p = addr_ctx[0], addr_ctx[1]
        if give._kind_host(st, m, kind, p) is not None:
            return None
        dom_el = give.lines(st, m, d, "domain", kind, pool=p)[0][0]
        ip_el = give.lines(st, m, d, "ip", kind, pool=p)[0][0]
        dom = str(dom_el.get("name") or "").strip()
        ip4 = str(ip_el.get("ip") or "").strip()
        if not ip4:
            gw = st.get("gateway") or {}
            cand = str(gw.get("public_ip") or gw.get("ip") or "").strip()
            if cand and addresses._v4(cand) is not None:
                ip4 = cand
        if dom and ip4 and dom != ip4:
            return {"domain": dom, "ip": ip4}
    except Exception:                                                # noqa: BLE001 — optional hint for give.js
        return None
    return None


def build_keys(user, token, runner=None, lang=None):
    """The settings of every device of ``user`` for the page. Under the state lock (one consistent state and secrets,
    and ``kaskad.gw.addr`` is not safe for two threads at once). Raises LockedError when a change holds the lock."""
    runner = runner or sysrun.default_runner()
    page = page_key(token)
    qr_ok = bool(runner.which(QRENCODE))
    devices = []
    quota = None
    addr_ctx = [False, None]
    with state.locked(timeout=LOCK_WAIT):
        st = state.load()
        fresh = model.find_user(st, user["id"])
        if fresh is None:
            return None
        usable_kinds = set(model.enabled_kinds(st))
        for d in model.devices(st, user=user["id"]):
            platform = d.get("platform") if d.get("platform") in model.PLATFORMS else "other"
            entry = {"id": d["id"], "name": str(d.get("name") or ""), "kind": str(d.get("kind") or "other"),
                     "platform": platform, "enabled": d.get("enabled", True) is not False, "inbounds": []}
            devices.append(entry)
            if not entry["enabled"]:
                continue
            usable = [k for k in d.get("access") or [] if k in usable_kinds and registry.get(k) is not None]
            for kind in _order(platform, usable):
                inb = {"kind": kind, "title": _inbound_shown(st, kind), "recommended": not entry["inbounds"],
                       "error": None, "howto": [], "items": []}
                entry["inbounds"].append(inb)
                try:
                    # «Показать» shows every device of the user: not «выдали» (П5 С-1) — the mark «ждут новых
                    # настроек» stays; the file of one device and kind (``file_for``) takes it off
                    got = ops.issue(runner, d["id"], inbound=kind, os_name=platform, where="page", mark=False)
                except KaskadError as e:
                    inb["error"] = util.redact(str(e))
                    continue
                except Exception as e:                               # noqa: BLE001 — one inbound must not fail all
                    util.log_tr("journal.page.issue_failed", dev=d["id"], kind=kind, err=type(e).__name__)      # the text of the error may hold a secret
                    inb["error"] = tr("panel.userpage.issueFailed")
                    continue
                items = [it for it in got.get("items") or [] if isinstance(it, dict)]
                grant = None
                if any(_file_name(it) and it.get("format") in FILE_FORMATS for it in items):
                    grant = GUARDS.grant_issue(page, d["id"], kind, platform)
                inb["items"] = [_item_out(runner, token, grant, it, qr_ok) for it in items]
                _qr_fallbacks(inb["items"])
                # «Как подключить» in the words of this page: «Скопировать», «Скачать файл» (issue_os, where="page")
                inb["howto"] = [str(x) for x in got.get("howto") or [] if isinstance(x, str) and x]
                inb["install"] = _install_out(runner, got.get("install"), qr_ok)
                inb["support"] = _support_out(got.get("support"), got.get("alternatives"))
                eps = _inbound_endpoints(st, d, kind, addr_ctx)
                if eps is not None:
                    inb["endpoints"] = eps
        gateway_on = model.enabled(st)
        host = model.public_host(st)
        exit_choice = _user_exit_choice_doc(st, fresh, page, lang=lang) \
            if _user_exit_choice_enabled(st, fresh) else None
        try:
            from ..gw import limits
            quota = limits.public_quota_summary(fresh["id"], st=st, lang=lang)
        except Exception:                                            # noqa: BLE001 — quota display never fails /p/
            quota = None
    out = {"ok": True, "user": {"id": fresh["id"], "name": str(fresh.get("name") or "")},
           "gateway": {"enabled": gateway_on, "host": host}, "qr": qr_ok, "devices": devices}
    if quota is not None:
        out["quota"] = quota
    if exit_choice is not None:
        out["exit_choice"] = exit_choice
    return out


def file_for(grant_rec, name, runner=None):
    """(bytes, content type) of the issued file ``name`` of a grant, built again now; None when there is none. A
    download is «выдали» for this device and kind (``mark=True``: its mark «ждут новых настроек» is taken off)."""
    device, kind, os_name = grant_rec
    runner = runner or sysrun.default_runner()
    with state.locked(timeout=LOCK_WAIT):
        got = ops.issue(runner, device, inbound=kind, os_name=os_name, where="page")
    for it in got.get("items") or []:
        if isinstance(it, dict) and it.get("format") in FILE_FORMATS and _file_name(it) == name \
                and isinstance(it.get("body"), str) and it["body"]:
            ext = os.path.splitext(name)[1].lower()
            return it["body"].encode("utf-8"), FILE_TYPES.get(ext, "application/octet-stream")
    return None


# ── the static files and the shell ──────────────────────────────────────────

_asset_cache = {}


def _asset(name):
    """{"body", "hash"} of a file of ``static/`` (cached by its signature), None when it is missing."""
    path = os.path.join(_STATIC, name)
    sig = snapshot.signature(path)
    if sig is None:
        return None
    hit = _asset_cache.get(name)
    if hit is None or hit["sig"] != sig:
        try:
            with open(path, "rb") as f:
                body = f.read()
        except OSError:
            return None
        hit = {"sig": sig, "body": body, "hash": hashlib.sha256(body).hexdigest()[:10]}
        _asset_cache[name] = hit
    return hit


_SHELL_MARK = re.compile(r"\{\{([A-Z0-9_]+)\}\}")


def render_shell(name, nonce, os_hint, paused, state=None, base="", lang=None):
    """The shell: user.html with the marks filled in one pass (a value is never searched for marks again). ``state``
    — the page's state for user.js (``ok``, ``paused``, ``gone``); by default from ``paused``. ``base`` — the prefix
    the page is under behind nginx ("" — the root): its own CSS and JS are loaded from there. ``lang`` — ru|en
    (3.3.2): ``<html lang>`` and the dictionary the page loads (user-i18n-<lang>.js); by default the server's one."""
    lang = weblang.norm(lang) or weblang.server_lang()
    tpl = _asset("user.html")
    if tpl is None:
        raise HttpError(500, tr("panel.userpage.notInstalled"))
    vals = {"NAME": html.escape(name, quote=True), "NONCE": nonce, "OS": os_hint,
            "STATE": state or ("paused" if paused else "ok"), "BASE": html.escape(base or "", quote=True),
            "LANG": lang}
    for key, fname in (("V_CSS", "user.css"), ("V_JS", "user.js"), ("V_I18N", "user-i18n-%s.js" % lang),
                       ("V_QRS", "qr-slides.js"), ("V_QR", "qr.js"), ("V_GIVE", "give.js"), ("V_GCSS", "give.css"),
                       ("V_GI18N", "give-i18n-%s.js" % lang), ("V_ICONS", "icons.js")):
        a = _asset(fname)
        vals[key] = a["hash"] if a else "0"
    text = _SHELL_MARK.sub(lambda m: vals.get(m.group(1), ""), tpl["body"].decode("utf-8"))
    return text.encode("utf-8")


# ── a link that does not open ───────────────────────────────────────────────

# GET of a path that looks like a link (one segment of base64url, a cut one too): the page «Ссылка больше не действует»
GONE_PATH = re.compile(r"^/p/[A-Za-z0-9_-]{16,64}/?$")


def gone_page(base=""):
    """The answer to a link that opens nothing — a replaced, switched-off, cut or mistyped one, the link of a deleted
    person, any link asked for from a banned address: user.html in the state «gone» («Ссылка больше не действует —
    попросите новую у того, кто её прислал») instead of the bare 404 of an empty site (stand T-G1b, N8). One and the
    same for every such link: nothing in it depends on the token, nothing tells whether it ever existed. Status 404
    (the server counts it as a miss), the headers of the real page: its own CSS and JS load under the same CSP.
    Without the template — ``not_found()``."""
    try:
        body = render_shell("", "", "other", False, state="gone", base=base)
    except HttpError:
        return not_found()
    return _secure(Response(404, body, {"Content-Type": "text/html; charset=utf-8"}))


def refused(method, path, base=""):
    """What a request under /p/ that opens nothing gets: GET of a link — ``gone_page()``, anything else — the 404 of
    an empty site (``not_found``). The server answers a banned address with it too."""
    if method in ("GET", "HEAD") and GONE_PATH.match(path or ""):
        return gone_page(base)
    return not_found()


# ── routes of the person's page ─────────────────────────────────────────────

TOKEN_PAT = r"(?P<token>[A-Za-z0-9_-]{43})"


@route("GET", r"/p/(?P<name>user\.css|user\.js|user-i18n-(?:ru|en)\.js|qr-slides\.js|qr\.js|give\.js|give\.css|give-i18n-(?:ru|en)\.js|icons\.js)",
       auth="public")
def static_file(req):
    name = req.match.group("name")
    a = _asset(name)
    if a is None:
        return not_found()
    cache = "public, max-age=31536000, immutable" if req.query.get("v") == a["hash"] else "no-cache"
    return Response(200, a["body"], {"Content-Type": ASSETS[name], "Cache-Control": cache,
                                     "X-Content-Type-Options": "nosniff"})


ICON_PAT = re.compile(r"^apps/[a-z0-9-]{1,40}\.png$")


@route("GET", r"/p/(?P<name>apps/[a-z0-9-]{1,40}\.png)", auth="public")
def app_icon(req):
    """The icon of an app of «Установите приложение» (gw/install_apps.json ``icon``): a file of the product."""
    a = _asset(req.match.group("name"))
    if a is None:
        return not_found()
    return Response(200, a["body"], {"Content-Type": "image/png", "Cache-Control": "public, max-age=86400",
                                     "X-Content-Type-Options": "nosniff"})


@route("GET", r"/p/%s/?" % TOKEN_PAT, auth="page")
def shell(req):
    user = authorize(req)
    if user is None:
        return gone_page(req.base)              # the same page for every link that does not open
    agent = req.headers.get("user-agent", "")
    bot = is_bot(agent)
    token = req.match.group("token")
    paused = user.get("enabled", True) is False
    nonce = "" if (bot or paused) else GUARDS.nonce_issue(page_key(token))
    # the visitor's own language (3.3.2): RU · EN on the page are links «?lang=…» — the choice goes to the cookie of
    # /p/ (a year, the script of the page never touches cookies or storage); else the cookie; else the server's one
    pick = weblang.norm(req.query.get("lang")) if req.query.get("lang") else None
    lang = pick or weblang.cookie_lang(req.headers)
    body = render_shell("" if bot else str(user.get("name") or ""), nonce, detect_os(agent), paused,
                        base=req.base, lang=lang)
    headers = {"Content-Type": "text/html; charset=utf-8"}
    if pick:
        headers["Set-Cookie"] = "%s=%s; Path=%s/p/; Max-Age=31536000; HttpOnly; SameSite=Lax%s" % (
            weblang.COOKIE, pick, req.base or "", "; Secure" if req.scheme == "https" else "")
    return _secure(Response(200, body, headers))


@route("GET", r"/p/%s/keys" % TOKEN_PAT, auth="page")
def keys_wrong_method(req):
    if authorize(req) is None:
        return not_found()
    resp = _fail(405, "method", tr("panel.userpage.postOnly"))
    resp.headers["Allow"] = "POST"
    return resp


@route("POST", r"/p/%s/keys" % TOKEN_PAT, auth="page")
def keys(req):
    user = authorize(req)
    if user is None:
        return not_found()
    h = req.headers
    ctype = h.get("content-type", "").split(";")[0].strip().lower()
    if is_bot(h.get("user-agent", "")) or ctype != "application/json" \
            or (h.get("sec-fetch-site") or "same-origin").strip().lower() not in ("same-origin", "none"):
        return not_found()                                      # a robot, a form post, another site
    try:
        body = req.json()
    except HttpError:
        body = {}
    token = req.match.group("token")
    page = page_key(token)
    if not GUARDS.nonce_take(page, str(body.get("nonce") or "")):
        return _fail(409, "reveal", tr("panel.userpage.stale"))
    if user.get("enabled", True) is False:
        return _fail(403, "paused", tr("panel.userpage.paused"))
    got = False
    try:
        got = _BUILD.acquire(timeout=BUILD_WAIT)
        if not got:
            return _fail(503, "busy", tr("panel.userpage.busy"), retry_after=RETRY_AFTER,
                         nonce=GUARDS.nonce_issue(page))
        req_lang = weblang.norm(h.get("x-kaskad-lang")) or weblang.cookie_lang(h)
        data = build_keys(user, token, lang=req_lang)
    except LockedError:
        return _fail(503, "busy", tr("panel.userpage.locked"),
                     retry_after=RETRY_AFTER, nonce=GUARDS.nonce_issue(page))
    except KaskadError as e:
        return _fail(500, "error", util.redact(str(e)))
    finally:
        if got:
            _BUILD.release()
    if data is None:
        return not_found()                                      # the person vanished while we were working
    data["nonce"] = GUARDS.nonce_issue(page)
    util.log_tr("journal.page.shown", name=user.get("name"), id=user.get("id"), n=len(data["devices"]))
    return _json(200, data)


@route("POST", r"/p/%s/route" % TOKEN_PAT, auth="page")
def user_route_choice(req):
    """Self-service exit group switch on ``/p/<token>/route`` when ``client_exit_choice`` is enabled."""
    user = authorize(req)
    if user is None:
        return not_found()
    h = req.headers
    ctype = h.get("content-type", "").split(";")[0].strip().lower()
    if is_bot(h.get("user-agent", "")) or ctype != "application/json" \
            or (h.get("sec-fetch-site") or "same-origin").strip().lower() not in ("same-origin", "none"):
        return not_found()
    try:
        body = req.json()
    except HttpError:
        body = {}
    token = req.match.group("token")
    route_page = "route:" + page_key(token)
    rnonce = str(body.get("route_nonce") or body.get("nonce") or "")
    if not GUARDS.nonce_take(route_page, rnonce):
        return _fail(409, "reveal", tr("panel.userpage.stale"))
    if user.get("enabled", True) is False:
        return _fail(403, "paused", tr("panel.userpage.paused"))
    target = str(body.get("target") if body.get("target") is not None else (body.get("route") or "")).strip()
    try:
        with state.locked(timeout=LOCK_WAIT):
            st = state.load()
            fresh = model.find_user(st, user["id"])
            if fresh is None:
                return not_found()
            if fresh.get("enabled", True) is False:
                return _fail(403, "paused", tr("panel.userpage.paused"))
            if not _user_exit_choice_enabled(st, fresh):
                return _fail(403, "disabled", tr("panel.userpage.paused"))
            groups = _exit_choice_groups(st)
            allowed_ids = set(g["id"] for g in groups)
            if target != "inherit" and target not in allowed_ids:
                return _fail(400, "bad_target", tr("panel.api.badExitTarget"),
                             route_nonce=GUARDS.nonce_issue(route_page))
            kept_fail = model.kept_fail(st, "user", fresh)
            via = "inherit" if target == "inherit" else "group:" + target
            model.set_route(fresh, via, kept_fail, st=st)
            from ..gw import cfg
            cfg.compile(st)
            gateway_on = model.enabled(st)
            state.save(st)
    except LockedError:
        return _fail(503, "busy", tr("panel.userpage.locked"),
                     retry_after=RETRY_AFTER, route_nonce=GUARDS.nonce_issue(route_page))
    except KaskadError as e:
        return _fail(400, "error", util.redact(str(e)),
                     route_nonce=GUARDS.nonce_issue(route_page))
    snapshot.bump()
    if gateway_on and hasattr(req, "after") and isinstance(req.after, list):
        def _soft_apply():
            fn = getattr(ops, "apply", None)
            if callable(fn):
                fn(sysrun.default_runner(), probe=False)
        req.after.append(_soft_apply)
    new_nonce = GUARDS.nonce_issue(route_page)
    return _json(200, {"ok": True, "current": target, "route_nonce": new_nonce})


@route("GET", r"/p/%s/file/(?P<grant>[A-Za-z0-9_-]{32})/(?P<fname>[A-Za-z0-9][A-Za-z0-9._-]{0,63})" % TOKEN_PAT,
       auth="page")
def issued_file(req):
    user = authorize(req)
    if user is None or user.get("enabled", True) is False:
        return not_found()
    if is_bot(req.headers.get("user-agent", "")):
        return not_found()
    rec = GUARDS.grant_get(page_key(req.match.group("token")), req.match.group("grant"))
    if rec is None:
        return not_found()
    try:
        got = file_for(rec, req.match.group("fname"))
    except (KaskadError, LockedError):
        return not_found()
    if got is None:
        return not_found()
    body, ctype = got
    name = req.match.group("fname")
    return _secure(Response(200, body, {"Content-Type": ctype,
                                        "Content-Disposition": 'attachment; filename="%s"' % name}))


def build_sub(user, runner=None):
    """The links of the subscription of ``user``: ``(fresh user, [link, ...])`` — ``build_sub_doc`` without the title.
    None when the user is gone."""
    doc = build_sub_doc(user, runner)
    return None if doc is None else (doc["user"], doc["links"])


def build_sub_doc(user, runner=None):
    """The subscription of ``user``: ``{"user": fresh user, "links": [link, ...], "title": the name of the
    subscription | None}``; None when the user is gone. A paused user — no links.

    No recipe acting for any of his devices (3.3.7.16 Ф9) — the body of 3.3.7.15 byte for byte: the ``vless://`` and
    ``hysteria2://`` links (``SUB_KINDS``) of his active devices in their order, then the ``amneziawg://`` lines of
    their AmneziaWG and WireGuard (``SUB_CONF_KINDS``), then the IPv6 lines of F13; no duplicates. With a recipe —
    by devices in their order the rows of the recipe of each, then the IPv6 lines of the rows of the recipes (both —
    ``_sub_plan``, every row on the addresses of the giving, 3.3.7.17). ``seen`` — the addresses of the body for
    ``gw/subseen`` ({"n", "host", "users": the ids of the users there are}; a paused user — none). Under the state
    lock, like ``build_keys``; LockedError when a change holds it."""
    runner = runner or sysrun.default_runner()
    with state.locked(timeout=LOCK_WAIT):
        st = state.load()
        fresh = model.find_user(st, user["id"])
        if fresh is None:
            return None
        if fresh.get("enabled", True) is False:
            return {"user": fresh, "links": [], "title": None, "seen": None}
        plan = _sub_plan(runner, st, fresh, _sub_devices(st, fresh["id"]), say=True)
        seen = dict(plan["seen"], users=[u.get("id") for u in model.users(st)])
        exit_title = _user_active_exit_title(st, fresh) if _user_exit_choice_enabled(st, fresh) else None
    return {"user": fresh, "links": [e["line"] for e in plan["lines"]], "title": plan["title"], "seen": seen,
            "clean_names": plan.get("clean_names", False), "prefix": plan.get("prefix"),
            "support_url": plan.get("support_url"), "exit_title": exit_title}


def build_device_sub_doc(device, runner=None):
    """Per-device standalone subscription (Ф9б / q15): serves ONLY ``device``'s keys (never sibling devices).
    Disabled device or paused user -> empty links list (200 empty body). Gone device/user -> None."""
    runner = runner or sysrun.default_runner()
    with state.locked(timeout=LOCK_WAIT):
        st = state.load()
        fresh_d = model.find_device(st, device["id"])
        if fresh_d is None:
            return None
        fresh_u = model.find_user(st, fresh_d.get("user"))
        if fresh_u is None:
            return None
        if not model.device_active(st, fresh_d):
            return {"device": fresh_d, "user": fresh_u, "links": [], "title": None, "clean_names": False,
                    "prefix": None, "support_url": None, "exit_title": None}
        devs = [fresh_d] if (_sub_kinds_of(st, fresh_d) or _sub_conf_kinds_of(st, fresh_d)) else []
        plan = _sub_plan(runner, st, fresh_u, devs, say=True, single_device=fresh_d)
        exit_title = _user_active_exit_title(st, fresh_u) \
            if _user_exit_choice_enabled(st, fresh_u, single_device=fresh_d) else None
    return {"device": fresh_d, "user": fresh_u, "links": [e["line"] for e in plan["lines"]],
            "title": plan["title"], "clean_names": plan.get("clean_names", False),
            "prefix": plan.get("prefix"), "support_url": plan.get("support_url"), "exit_title": exit_title}


# ── 3.3.7.16 Ф9: the recipe of the subscription (handoff/SPEC-R2-3316-2026-10-30.md §4 Ф9, §2 п. 8, 9) ──

RECIPE_EMPTY_EVERY = 86400                                     # s: «no row left» in the journal once a day per device
_EMPTY_SAID = {}
_EMPTY_LOCK = threading.Lock()


def _usable(st, device, kind):
    """None — ``kind`` goes into the subscription of ``device``; else why not: ``off`` (not installed, disabled: a grant
    would not help) or ``no_access`` (not granted) — the conditions of ``_sub_kinds_of`` / ``_sub_conf_kinds_of``."""
    if kind not in model.enabled_kinds(st) or registry.get(kind) is None:
        return "off"
    if kind not in (device.get("access") or []):
        return "no_access"
    return None


def _default_kinds(st, device):
    return _sub_kinds_of(st, device) + _sub_conf_kinds_of(st, device)


def _why_text(why, n=None, same=None):
    """The words of a reason of a row or a line (``gw_sub.why.<why>``); ``n`` — the address it names, ``same`` — the
    row a line repeats (SPEC-R4 §3.9)."""
    if why == subrecipe.WHY_LIMIT:
        return tr("gw_sub.why.limit", max=subrecipe.MAX_ROWS)
    if why == "lines_max":
        return tr("gw_sub.why.lines_max", max=LINES_MAX)
    if why == "same_line":
        return tr("gw_sub.why.same_line", n=same if same is not None else "—")
    if why == "dark":                                          # Ш9: the guard «замолчал» took the address out
        return tr("gw_edge.why.dark", n=n if n is not None else "—")
    if why in _N_WHY:
        return tr("gw_sub.why." + why, n=n if n is not None else "—")
    return tr("gw_sub.why." + why)


def _say_empty(device, whys):
    """``gw_sub.log.recipe_empty`` at most once a day per device (the memory of the panel process: an app fetches the
    subscription by itself every few hours, REV-SPEC-R2 П-3)."""
    now = time.time()
    with _EMPTY_LOCK:
        if now - _EMPTY_SAID.get(device["id"], -RECIPE_EMPTY_EVERY) < RECIPE_EMPTY_EVERY:
            return
        _EMPTY_SAID[device["id"]] = now
        for k in [k for k, t in _EMPTY_SAID.items() if now - t >= RECIPE_EMPTY_EVERY]:
            _EMPTY_SAID.pop(k, None)
    util.log_tr("gw_sub.log.recipe_empty", dev=device["id"], name=device.get("name") or "",
                why=", ".join(whys) or "-")


# ── 3.3.7.17 (handoff/SPEC-R4-mip-2026-11-02.md §4.2–4.5): the lines by the addresses of the giving ─────────────

LINES_MAX = 48                         # lines of one device (SPEC-R4 Р-12); the rest — «lines_max»
ADDR_FALLBACK_EVERY = 86400            # s: «the row went on the given address» in the journal once a day per pair
_FALLBACK_SAID = {}
_PROTO_WHY = ("tls_name", "hy2_domain", "route_only", "cert_host", "v6_kind")     # the protocol does not take it
_N_WHY = ("addr_off", "addr_gone", "addr_none", "tls_name", "pin_off")             # the words name an address N
_HOW = {"main": "main", "host": "host", "domain": "host", "ip": "ip", "all": "all", "v6": "v6"}  # else «n:<N>» — "n"


class _Build:
    """One build of a subscription (or of its addresses): the state the caller read under its lock, the cache of the
    addresses and ``give.pool`` of them read once (the pool of the subscription, ``sub=True``: the epoch of the
    rotation, Ш10 — the body, ``sub_plan`` and «Забрали новое» by one rule), the secrets once on the first issue, the settings of a device ×
    protocol × address issued once (REV З-11). The cache unreadable — the pool of the address for devices alone (the
    lines of 3.3.7.16 without IPv6), said in the journal."""

    def __init__(self, runner, st, m=False):
        from ..gw import addresses, give
        self.runner, self.st, self._sec = runner, st, None
        if m is False:
            try:
                m = addresses.load_cache()
            except Exception as e:                             # noqa: BLE001 — the IPv4 lines never fail for it
                util.log_tr("journal.sub.issue_failed", dev="-", kind="addresses", err=type(e).__name__)
                m = None
        try:
            pool = give.pool(st, m, sub=True)                  # Ш10 (Р-24): the epoch of the rotation — here only
        except Exception as e:                                 # noqa: BLE001 — as above
            util.log_tr("journal.sub.issue_failed", dev="-", kind="addresses", err=type(e).__name__)
            m, pool = None, give.pool(st, None, sub=True)
        self.m, self.pool = m, pool
        self._ep, self._lines, self._twin, self._items = {}, {}, {}, {}

    def endpoint(self, d, kind):
        key = (d["id"], kind)
        if key not in self._ep:
            from ..gw import give
            self._ep[key] = give.endpoint(self.st, self.m, d, kind, pool=self.pool)
        return self._ep[key]

    def lines(self, d, kind, tok):
        """``give.lines`` of a row -> [(el, why)]."""
        key = (d["id"], kind, tok)
        if key not in self._lines:
            from ..gw import give
            self._lines[key] = give.lines(self.st, self.m, d, tok, kind, pool=self.pool)
        return self._lines[key]

    def twin(self, d, kind):
        """``give.twin`` -> (el | None, why)."""
        key = (d["id"], kind)
        if key not in self._twin:
            from ..gw import give
            self._twin[key] = give.twin(self.st, self.m, d, kind, pool=self.pool)
        return self._twin[key]

    def items(self, d, kind, el):
        """The items of the settings of ``d`` × ``kind`` on ``el`` (``ops.issue``, ``mark=False``: a fetch is not
        «выдали»), [] — not ready (no key yet) or failing (said in the journal): one device must not fail all. The
        address «как выдача» — without ``host`` (the address for devices: no copy of the state, byte for byte);
        another one — ``host`` = its IP or the name of the address for devices (CONTRACT-3317-give, journal of Ш2)."""
        key = (d["id"], kind, el["id"])
        if key in self._items:
            return self._items[key]
        host = None if el["id"] == self.endpoint(d, kind)["id"] else (el["ip"] or el["name"])
        if host is None and el["id"] != self.endpoint(d, kind)["id"]:
            # REV-3317-Sh4 П-3: the address for devices is not written (no IP, no name) — ``ops.issue`` would give the
            # line of the giving under its name; none — the row says why (``not_ready``)
            self._items[key] = []
            return []
        if self._sec is None:
            try:
                self._sec = ksecrets.load()
            except Exception:                                  # noqa: BLE001 — ops.issue reads them and says it
                self._sec = False
        try:
            got = ops.issue(self.runner, d["id"], inbound=kind, where="page", mark=False, host=host, st=self.st,
                            sec=None if self._sec is False else self._sec, m=self.m, pool=self.pool)
            out = [it for it in got.get("items") or [] if isinstance(it, dict)]
        except KaskadError:
            out = []                                           # not ready (no key yet): the others still go
        except Exception as e:                                 # noqa: BLE001 — one device must not fail all
            util.log_tr("journal.sub.issue_failed", dev=d["id"], kind=kind, err=type(e).__name__)
            out = []
        self._items[key] = out
        return out


def _how(tok):
    return _HOW.get(tok or "main", "n")


def _hostport(el):
    return ("[%s]" % el["ip"]) if el["fam"] == 6 else el["ip"]


def _drafts(b, d, kind, el):
    """The lines of ``d`` × ``kind`` on ``el`` with no name yet: [{"key", "line" | "conf"}]. ``key`` — what tells two
    lines apart (REV З-1): a link up to «#», an ``amneziawg://`` by its .conf without the comment lines. On an address
    other than the one for devices a line goes only when it holds that address (``@<IP>:``, ``@[IPv6]:``,
    ``Endpoint = <IP>:``) — never a name or another address by mistake (as the IPv6 lines of 3.3.7.15)."""
    out = []
    items = b.items(d, kind, el)
    if kind in SUB_KINDS:
        for it in items:
            body = it.get("body")
            if it.get("format") != "link" or not isinstance(body, str) or not body.startswith(SUB_KINDS[kind]) \
                    or "\n" in body:
                continue
            head, mark, _frag = body.rpartition("#")
            head = head if mark else body
            if el["host"] or ("@%s:" % _hostport(el)) in head:
                out.append({"key": head, "line": body, "conf": None})
        return out
    conf = next((it.get("body") for it in items if it.get("format") == "conf" and isinstance(it.get("body"), str)
                 and it["body"].startswith("[Interface]")), None)        # not the script of RouterOS (WireGuard)
    if conf and (el["host"] or re.search(r"(?m)^Endpoint = %s:\d+$" % re.escape(_hostport(el)), conf)):
        key = "\n".join(x for x in conf.rstrip("\n").split("\n") if not x.lstrip().startswith("#"))
        out.append({"key": "conf\n" + key, "line": None, "conf": conf})
    return out


def _v6_el(b, d):
    """The IPv6 of the device — its own pinned IPv6, else the user's (as ``give.twin``): the number in the words."""
    from ..gw import give
    tok = give.own(d).get("pin") or ""
    if tok.startswith("n:"):
        el = next((e for e in b.pool["v6"] if e["n"] == int(tok[2:])), None)
        if el is not None:
            return el
    return give.user6(b.pool, d.get("user"))


def _pin_off_n(b, d):
    """The number of the nearest pin that does not act (device → user → group): the words of ``pin_off``."""
    from ..gw import give, ugroups
    u = model.find_user(b.st, d.get("user"))
    g = ugroups.group_of_user(b.st, u.get("id")) if u else None
    for level, o in (("device", d), ("user", u), ("ugroup", g)):
        tok = give.own(o).get("pin") if o else None
        if tok and give.pin_el(b.st, b.m, level, tok, pool=b.pool) is None:
            return subrecipe.addr_n(tok)
    return None


def _reason(b, d, kind, tok, why):
    """(why, n) of a line of the row ``tok`` (``give.lines``): the row «как выдача» on the address for devices because
    the protocol takes only it (§3.8) — a reason only when the giving would give the device another address now (else
    nothing changed: no word); ``n`` — the address the words name."""
    if why is None:
        return None, None
    how = _how(tok)
    if why in ("addr_off", "addr_gone", "addr_none"):
        return why, subrecipe.addr_n(tok)
    if why == "pin_off":
        return why, _pin_off_n(b, d)
    if why == "dark":                                          # Ш9: a row «адрес N» or a pin on a dark address
        return why, subrecipe.addr_n(tok) if how == "n" else _pin_off_n(b, d)
    if why in _PROTO_WHY:
        if how in ("main", "host"):
            from ..gw import give
            want = give.endpoint(b.st, b.m, d, None, pool=b.pool)
            return (None, None) if want["host"] else (why, want["n"])
        if how == "n":
            return why, subrecipe.addr_n(tok)
        if how == "v6":
            return why, (_v6_el(b, d) or {}).get("n")
        if how == "all":
            from ..gw import give
            el = next((e for e in b.pool["v4"] + b.pool["v6"]
                       if not e["host"] and give.takes(b.st, b.m, kind, e, pool=b.pool) == why), None)
            return why, (el or {}).get("n")
    return why, None


def _twinned(tok, els):
    """A row gets an IPv6 twin (§4.3) when its addresses are IPv4 only: «как выдача», ``host``, ``n:<IPv4>``; never
    ``all`` and ``v6`` (they name their IPv6 themselves). The address for devices counts as IPv4 (3.3.7.15)."""
    return _how(tok) not in ("all", "v6") and all(el["host"] or el["fam"] == 4 for el in els)


def _rows(st, d, e):
    """[(row number, kind, addr)] of ``d``: its recipe (``subrecipe.read`` pairs) when it acts, else its protocols in
    the order of 3.3.7.15, each «как выдача»."""
    r = (e or {}).get("read") or {}
    if r.get("ordered"):
        return [(p["n"], p["kind"], p.get("addr") or subrecipe.ADDR_MAIN) for p in r.get("pairs") or []]
    return [(i, k, subrecipe.ADDR_MAIN) for i, k in enumerate(_default_kinds(st, d), 1)]


def _row_items(st, d, e):
    """[(row number, kind, addr, name | None)] of ``d``: pairs with optional custom row name (Сн6)."""
    r = (e or {}).get("read") or {}
    if r.get("ordered"):
        return [(p["n"], p["kind"], p.get("addr") or subrecipe.ADDR_MAIN, p.get("name")) for p in r.get("pairs") or []]
    return [(i, k, subrecipe.ADDR_MAIN, None) for i, k in enumerate(_default_kinds(st, d), 1)]


def _options_for(st, d, user=None):
    """Safe wrapper around ``subrecipe.options`` — a broken recipe never fails a subscription."""
    try:
        return subrecipe.options(st, d, user)
    except Exception as e:                                     # noqa: BLE001
        util.log_tr("gw_sub.log.recipe_failed", err=type(e).__name__)
        return {"clean_names": False, "prefix": None, "addr_mode": None}


def _plan_set(b, devices, eff):
    """The addresses the subscription of these devices carries now -> {"n": [numbers], "host": bool} — by the rows and
    their twins as the giving unfolds them, whatever the keys (``sub_seen.json``, SPEC-R4 §4.7): one rule for the
    record of a fetch and for «Забрали новое» (``addr_sets``). A device whose recipe has no row it can take (§2 п. 9:
    not granted, off) — its protocols «как выдача» with the twin, as ``_sub_plan`` gives it (REV-3317-Sh4 С-1); rows
    it can take that give nothing at the issue (``not_ready``) are not seen here — the record of a fetch adds the
    addresses of the body itself (``_sub_plan`` ``seen``)."""
    ns, host = set(), False
    for d in devices:
        e = eff.get(d["id"])
        opts = _options_for(b.st, d)
        rows = [(n, kind, tok) for n, kind, tok in _rows(b.st, d, e) if _usable(b.st, d, kind) is None]
        if not rows and ((e or {}).get("read") or {}).get("ordered"):
            rows = [(n, kind, subrecipe.ADDR_MAIN) for n, kind in enumerate(_default_kinds(b.st, d), 1)]
        for _n, kind, tok in rows:
            eff_tok = opts["addr_mode"] if tok == subrecipe.ADDR_MAIN and opts.get("addr_mode") in ("domain", "ip") \
                else tok
            els = [el for el, _w in b.lines(d, kind, eff_tok)]
            if _twinned(eff_tok, els):
                el6, _w = b.twin(d, kind)
                if el6 is not None:
                    els.append(el6)
            for el in els:
                host = host or bool(el["host"])
                if el["n"]:
                    ns.add(el["n"])
    return {"n": sorted(ns), "host": host}


def _effective(st, devices):
    """{device id: subrecipe.effective}, the title — a recipe never breaks a subscription (REV-3316-b2 П-3)."""
    try:
        return dict((d["id"], subrecipe.effective(st, d)) for d in devices), True
    except Exception as e:                                     # noqa: BLE001
        util.log_tr("gw_sub.log.recipe_failed", err=type(e).__name__)
        return dict((d["id"], {"value": None, "read": None, "src": "default", "tpl": None,
                               "from": [{"level": "server", "id": None, "name": None}], "skipped": []})
                    for d in devices), False                   # «как по умолчанию», as subrecipe.effective / the card


def addr_sets(st, m=None):
    """{user id: {"n": [numbers], "host": bool}} — the addresses the subscription of every user on carries now
    (``_plan_set``; no issue, no secret): «Забрали новое» of ``gw/subseen.stats`` compares the last fetch with it.
    ``m`` — the cache of the addresses (None — read)."""
    b = _Build(None, st, m if m is not None else False)
    out = {}
    for u in model.users(st):
        if u.get("enabled", True) is False:
            continue
        devices = _sub_devices(st, u["id"])
        if devices:
            eff, _ok = _effective(st, devices)
            out[u["id"]] = _plan_set(b, devices, eff)
    return out


def _say_fallback(d, row, why, n):
    """``gw_sub.log.addr_fallback`` (the device, the row, the reason) at most once a day per pair «device × reason»
    (the memory of the panel process, as ``_say_empty``; SPEC-R4 §4.4)."""
    now = time.time()
    key = (d["id"], why)
    with _EMPTY_LOCK:
        if now - _FALLBACK_SAID.get(key, -ADDR_FALLBACK_EVERY) < ADDR_FALLBACK_EVERY:
            return
        _FALLBACK_SAID[key] = now
        for k in [k for k, t in _FALLBACK_SAID.items() if now - t >= ADDR_FALLBACK_EVERY]:
            _FALLBACK_SAID.pop(k, None)
    with util.journal_lang():
        util.log_action(tr("gw_sub.log.addr_fallback", dev=d["id"], name=d.get("name") or "", row=row["n"],
                           what="%s · %s" % (subrecipe.kind_title(row["kind"]), subrecipe.addr_label(row["addr"])),
                           why=_why_text(why, n=n)))


def _addr_word(el, lang):
    """« · адрес N» of a line in the language of the server; no number — the address for devices by its words, an
    IPv6 by its mark alone (SPEC-R4 §3.3: an address without a number until the next write)."""
    if el["n"]:
        return " · " + tr("gw_sub.addr.n", lang, n=el["n"])
    if el["host"]:
        return " · " + tr("gw_sub.addr.host", lang)
    return ""


def _v6_named(dr):
    """The line is named as an IPv6 one (« · IPv6»): a twin, a row ``v6``, the pinned IPv6 of a row «как выдача»."""
    el = dr["el"]
    return dr["twin"] or (not el["host"] and el["fam"] == 6 and (dr["named"] == "v6" or
                                                                 (dr["named"] == "main" and el.get("by") == "pin")))


def _suffix(dr, many6, lang):
    """What the name of a line gets after the name of 3.3.7.16 (SPEC-R4 §4.2): «как выдача» and ``host`` — nothing
    (a move of the mix never renames a line); ``n:<N>`` and the unfolding of «все» — « · адрес N», the address for
    devices in it — nothing (one → all keeps the line the app has chosen, придирка 7); an IPv6 line — « · IPv6»,
    with several IPv6 in the body — « · адрес N · IPv6». A row «адрес N» / «IPv6» gone on the given address is named
    as «как выдача» (``named``)."""
    el, how = dr["el"], dr["named"]
    if _v6_named(dr):
        return (_addr_word(el, lang) if many6 and el["n"] else "") + SUB6_MARK
    if el["host"] and how != "n":
        return ""
    if how in ("n", "all") or (how == "main" and el.get("by") == "all"):
        return _addr_word(el, lang)
    return ""


def _named(st, dr, suffix):
    """The line of ``dr`` with its name + ``suffix``; no suffix — the line as the adapter gave it (byte for byte)."""
    if dr["conf"] is not None:
        return amneziawg_link(dr["conf"], issue_os.app_label(_conf_title(st, dr["kind"]), dr["d"].get("name")) + suffix)
    if not suffix:
        return dr["line"]
    head, mark, frag = dr["line"].rpartition("#")
    if not mark:                                               # REV-3315-b2 П-1: a link without a name — the mark alone
        head, frag = dr["line"], ""
    name = urllib.parse.unquote(frag) + suffix if frag else suffix.lstrip()
    return "%s#%s" % (head, urllib.parse.quote(name, safe=""))


def _base_name(st, dr):
    if dr["conf"] is not None:
        return issue_os.app_label(_conf_title(st, dr["kind"]), dr["d"].get("name"))
    head, mark, frag = dr["line"].rpartition("#")
    return urllib.parse.unquote(frag) if mark else ""


def _strip_brand(text):
    pref = issue_os.BRAND + " · "
    return text[len(pref):] if text.startswith(pref) else text


def _clamp_name(base, suffix):
    if len(base) + len(suffix) <= subrecipe.NAME_MAX:
        return base + suffix
    room = max(1, subrecipe.NAME_MAX - len(suffix))
    return base[:room].rstrip() + suffix


def _with_name(st, dr, name):
    if dr["conf"] is not None:
        return amneziawg_link(dr["conf"], name)
    head, mark, _frag = dr["line"].rpartition("#")
    if not mark:
        head = dr["line"]
    return "%s#%s" % (head, urllib.parse.quote(name, safe=""))


def _custom_base_name(st, user, dr, opts):
    """(base_name, is_custom) for Сн6 row.name and q14 clean_names/prefix.
    Returns (default_base, False) when no v2 naming applies so v1 output stays byte-for-byte identical."""
    row_name = (dr.get("row") or {}).get("name")
    if row_name:
        proto = _conf_title(st, dr["kind"]) if dr["conf"] is not None else subrecipe.kind_title(dr["kind"])
        brand = opts.get("prefix") or issue_os.BRAND
        rendered = subrecipe.render_row_name(row_name.replace("{prefix}", "{brand}"),
                                             device=dr["d"].get("name") or "",
                                             user=(user or {}).get("name") or "", protocol=proto, brand=brand)
        if rendered:
            return rendered, True
    prefix = opts.get("prefix")
    if prefix:
        clean = _strip_brand(_base_name(st, dr))
        return ("%s · %s" % (prefix, clean)) if clean else prefix, True
    if opts.get("clean_names"):
        clean = _strip_brand(_base_name(st, dr))
        if clean:
            return clean, True
    return _base_name(st, dr), False


def _sub_plan(runner, st, user, devices, say=False, single_device=None):
    """The subscription of ``user`` line by line: ``{"title", "recipe": bool, "lines": [{"device", "kind", "line",
    "v6", "addr"}], "devices": [{"device", "eff", "rows": [{"n", "kind", "addr", "why", "same", "notes"}],
    "fallback"}], "seen": {"n", "host"}}`` (``why`` None — the row gave a line; ``notes`` — [(why, n)] of its lines and
    its twin; ``seen`` — ``_plan_set`` and the addresses of the lines of the body, REV-3317-Sh4 С-1). ``say`` — the
    journal (a real fetch, not a preview).

    Every row unfolds into the addresses of the giving (``give.lines``; SPEC-R4 §4.2): ``recipe`` False (no device has
    a recipe with rows) — the order of 3.3.7.15: the links of every device, then the ``amneziawg://`` lines of every
    device, each «как выдача»; ``recipe`` True — by devices in their order, the rows of the recipe of each, a device
    without a recipe — its protocols as without one, a device the recipe left without any line — its protocols as
    without a recipe and the journal (3.3.7.16 §2 п. 9). Then the IPv6 twins (§4.3) of the rows in the same order
    (``give.twin``). Collected without names, the repeats dropped (by the link up to «#», by the .conf: REV З-1), at
    most ``LINES_MAX`` lines a device, then named. No new field — the body of 3.3.7.16 byte for byte."""
    eff, ok = _effective(st, devices)
    try:
        if ok and single_device is not None and hasattr(subrecipe, "title_for_device"):
            title = subrecipe.title_for_device(st, single_device, user)
        else:
            title = subrecipe.title(st, user) if ok else None
    except Exception as e:                                     # noqa: BLE001
        util.log_tr("gw_sub.log.recipe_failed", err=type(e).__name__)
        title = None
    dev_opts = dict((d["id"], _options_for(st, d, user)) for d in devices) if ok else {}
    top_opts = _options_for(st, single_device, user) if ok else {"clean_names": False, "prefix": None, "addr_mode": None}
    ordered = any((e["read"] or {}).get("ordered") for e in eff.values())
    b = _Build(runner, st)
    drafts, twins, info = [], [], []

    def unfold(d, row):
        """The drafts of one row; its twin is queued. -> the number of drafts."""
        opts = dev_opts.get(d["id"]) or {}
        eff_addr = opts["addr_mode"] if row["addr"] == subrecipe.ADDR_MAIN \
            and opts.get("addr_mode") in ("domain", "ip") else row["addr"]
        pairs = b.lines(d, row["kind"], eff_addr)
        got, how = 0, _how(eff_addr)
        # a row «адрес N» / «IPv6» whose address is not taken went on the given address (§4.4): named as «как выдача»
        named = "main" if how in ("n", "v6") and any(w is not None for _el, w in pairs) else how
        for el, why in pairs:
            why, n = _reason(b, d, row["kind"], eff_addr, why)
            if why is not None:
                row["notes"].append((why, n))
                # Ш9 (REV З-4): an address the guard took out — not here, its push ``addr_dark`` tells it once
                if say and why != "dark" and (_how(eff_addr) in ("n", "all", "v6") or why == "pin_off"):
                    _say_fallback(d, row, why, n)
            for dr in _drafts(b, d, row["kind"], el):
                drafts.append(dict(dr, d=d, kind=row["kind"], el=el, how=how, named=named, why=why, row=row,
                                   twin=False))
                got += 1
        if _twinned(eff_addr, [el for el, _w in pairs]):
            twins.append((d, row))
        return got

    def rows_of(d):
        return [{"n": n, "kind": k, "addr": tok, "name": rname, "why": None, "same": None, "notes": []}
                for n, k, tok, rname in _row_items(st, d, eff[d["id"]])]

    if not ordered:
        per = [(d, rows_of(d)) for d in devices]
        for want in (SUB_KINDS, SUB_CONF_KINDS):
            for d, rows in per:
                for row in rows:
                    if row["kind"] in want:
                        unfold(d, row)
        for d, rows in per:
            info.append({"device": d, "eff": eff[d["id"]], "fallback": False, "rows": rows})
    else:
        for d in devices:
            r = eff[d["id"]]["read"] or {}
            rows, got, tried = rows_of(d), 0, []
            for row in rows:
                row["why"] = _usable(st, d, row["kind"])
                if row["why"] is None:
                    got += unfold(d, row)
                    tried.append(row["kind"])
            fallback = bool(r.get("ordered")) and not got
            if fallback:                                       # §2 п. 9: never a device without lines by mistake
                del twins[len(twins) - sum(1 for t in twins if t[0] is d):]
                for n, kind in enumerate(_default_kinds(st, d), 1):
                    extra = {"n": n, "kind": kind, "addr": subrecipe.ADDR_MAIN, "why": None, "same": None,
                             "notes": [], "extra": True}
                    if kind in tried:                          # a protocol tried above gave nothing: its twin only
                        if _twinned(extra["addr"], [el for el, _w in b.lines(d, kind, extra["addr"])]):
                            twins.append((d, extra))
                    else:
                        unfold(d, extra)
                if say:
                    _say_empty(d, ["%s — %s" % (subrecipe.kind_title(x["kind"]), _why_text(x["why"] or "not_ready"))
                                   for x in rows] + [_why_text(x["why"]) for x in r.get("skipped") or []])
            info.append({"device": d, "eff": eff[d["id"]], "rows": rows, "fallback": fallback})
    for d, row in twins:
        el, why = b.twin(d, row["kind"])
        if el is None:
            if why is not None:
                row["notes"].append((why, (_v6_el(b, d) or {}).get("n")))
            continue
        for dr in _drafts(b, d, row["kind"], el):
            drafts.append(dict(dr, d=d, kind=row["kind"], el=el, how="twin", named="twin", why=None, row=row,
                               twin=True))
    kept, first, per_dev = [], {}, {}
    for dr in drafts:                                          # REV З-1: the repeats out before any name
        if dr["key"] in first:
            dr["dup"] = first[dr["key"]]
            continue
        if per_dev.get(dr["d"]["id"], 0) >= LINES_MAX:         # Р-12
            dr["cut"] = True
            continue
        per_dev[dr["d"]["id"]] = per_dev.get(dr["d"]["id"], 0) + 1
        first[dr["key"]] = dr
        kept.append(dr)
    for dr in drafts:
        row = dr["row"]
        if dr.get("cut") and ("lines_max", None) not in row["notes"]:
            row["notes"].append(("lines_max", None))
    for x in info:
        for row in x["rows"]:
            mine = [dr for dr in drafts if dr["row"] is row and not dr["twin"]]
            if row["why"] is not None or not mine:
                if row["why"] is None:
                    row["why"] = "not_ready"
                continue
            if any(not dr.get("dup") and not dr.get("cut") for dr in mine):
                continue
            dup = next((dr["dup"] for dr in mine if dr.get("dup")), None)
            if dup is not None and not dup["row"].get("extra") and dup["d"] is x["device"]:
                row["why"], row["same"] = "same_line", dup["row"]["n"]
            else:
                row["why"] = "lines_max" if any(dr.get("cut") for dr in mine) else "same_line"
    from .. import i18n
    lang = i18n.server_lang()
    six = set(dr["el"]["id"] for dr in kept if _v6_named(dr))
    lines, names, used_all = [], {}, set()
    for dr in kept:
        opts = dev_opts.get(dr["d"]["id"]) or {}
        suffix = _suffix(dr, len(six) > 1, lang)
        base, is_custom = _custom_base_name(st, user, dr, opts)
        name = _clamp_name(base, suffix) if is_custom else (base + suffix)
        seen_as = names.setdefault(dr["d"]["id"], {})
        if name in seen_as and seen_as[name] != dr["el"]["id"]:
            more = _addr_word(dr["el"], lang)                  # §4.2: the later of two equal names
            if more and more not in suffix:
                suffix += more
                name = _clamp_name(base, suffix) if is_custom else (base + suffix)
        if is_custom and name in used_all:
            k = 2
            while _clamp_name(base, suffix + (" · %d" % k)) in used_all:
                k += 1
            suffix = suffix + (" · %d" % k)
            name = _clamp_name(base, suffix)
        seen_as.setdefault(name, dr["el"]["id"])
        used_all.add(name)
        el = dr["el"]
        line = _with_name(st, dr, name) if is_custom else _named(st, dr, suffix)
        lines.append({"device": dr["d"]["id"], "kind": dr["kind"], "line": line,
                      "v6": el["fam"] == 6,
                      "addr": {"how": dr["how"], "n": el["n"], "fam": el["fam"], "ip": el["ip"], "host": el["name"],
                               "by": el.get("by"), "why": dr["why"], "same": None}})
    seen = _plan_set(b, devices, eff)                          # REV-3317-Sh4 С-1: the record ⊇ the body
    body = [dr["el"] for dr in kept]
    seen = {"n": sorted(set(seen["n"]) | set(el["n"] for el in body if el["n"])),
            "host": seen["host"] or any(el["host"] for el in body)}
    return {"title": title, "recipe": ordered, "lines": lines, "devices": info, "seen": seen,
            "clean_names": top_opts["clean_names"], "prefix": top_opts["prefix"]}


def sub_plan(ref, runner=None):
    """«Как увидит приложение» (Ф9): the subscription of the user ``ref`` without a secret — ``{"user": {"id", "name",
    "enabled"}, "title", "recipe", "lines": [{"device", "kind", "inbound", "name", "ipv6", "addr"}], "devices": [{"id",
    "name", "src", "tpl", "from", "rows": [{"n", "kind", "inbound", "addr", "ok", "why", "text", "same", "notes"}],
    "skipped": [...], "fallback"}]}`` — the lines in the order of the body, each by the name the app shows (the part
    after «#»), never the link, a uuid or a key. ``addr`` of a line (SPEC-R4 §4.5): {"how": main|host|n|all|v6|twin,
    "n", "fam", "ip", "host" (the name of the address for devices), "by", "why", "same"}; ``addr`` of a row — its
    token, ``notes`` — [{"why", "text"}] of its lines and twin (a row on the given address, a twin left out), ``same``
    — the row a row repeats (``why`` «same_line»). The same for the panel (``GET /api/gw/users/<id>/sub/plan``), CLI
    and MCP. Under the state lock, as a fetch; no journal of a fetch, no mark of an issue, no ``sub_seen.json``."""
    runner = runner or sysrun.default_runner()
    with state.locked(timeout=LOCK_WAIT):
        st = state.load()
        u = model.get_user(st, ref)
        on = u.get("enabled", True) is not False
        devices = _sub_devices(st, u["id"]) if on else []
        plan = _sub_plan(runner, st, u, devices)
        names = dict((d["id"], d.get("name") or "") for d in model.devices(st, user=u["id"]))
    lines = [{"device": e["device"], "kind": e["kind"], "inbound": registry.title(e["kind"]),
              "name": urllib.parse.unquote(e["line"].rpartition("#")[2]) if "#" in e["line"] else "", "ipv6": e["v6"],
              "addr": dict(e["addr"])}
             for e in plan["lines"]]
    devs = []
    for x in plan["devices"]:
        eff, d = x["eff"], x["device"]
        skipped = [dict(s, text=_why_text(s["why"]))
                   for s in ((eff["read"] or {}).get("skipped") or []) + (eff.get("skipped") or [])]
        rows = []
        for r in x["rows"]:
            notes, said = [], set()
            for why, n in r["notes"]:
                if (why, n) not in said:
                    said.add((why, n))
                    notes.append({"why": why, "n": n, "text": _why_text(why, n=n)})
            rows.append({"n": r["n"], "kind": r["kind"], "inbound": registry.title(r["kind"]), "addr": r["addr"],
                         "ok": r["why"] is None, "why": r["why"],
                         "text": _why_text(r["why"], same=r["same"]) if r["why"] else "", "same": r["same"],
                         "notes": notes})
        devs.append({"id": d["id"], "name": names.get(d["id"], ""), "src": eff["src"], "tpl": eff["tpl"],
                     "from": eff["from"], "fallback": x["fallback"], "skipped": skipped, "rows": rows})
    return {"user": {"id": u["id"], "name": u.get("name") or "", "enabled": on}, "title": plan["title"],
            "recipe": plan["recipe"], "lines": lines, "devices": devs}


def dev_sub_plan(ref, runner=None):
    """Preview of one device's standalone subscription without secrets (Ф9б / q15)."""
    runner = runner or sysrun.default_runner()
    with state.locked(timeout=LOCK_WAIT):
        st = state.load()
        d = model.get_device(st, ref)
        u = model.find_user(st, d.get("user")) or {"id": d.get("user"), "name": "", "enabled": False}
        active = model.device_active(st, d)
        devices = [d] if active and (_sub_kinds_of(st, d) or _sub_conf_kinds_of(st, d)) else []
        plan = _sub_plan(runner, st, u, devices, single_device=d)
    lines = [{"device": e["device"], "kind": e["kind"], "inbound": registry.title(e["kind"]),
              "name": urllib.parse.unquote(e["line"].rpartition("#")[2]) if "#" in e["line"] else "", "ipv6": e["v6"],
              "addr": dict(e["addr"])}
             for e in plan["lines"]]
    devs = []
    for x in plan["devices"]:
        eff = x["eff"]
        skipped = [dict(s, text=_why_text(s["why"]))
                   for s in ((eff["read"] or {}).get("skipped") or []) + (eff.get("skipped") or [])]
        rows = []
        for r in x["rows"]:
            notes, said = [], set()
            for why, n in r["notes"]:
                if (why, n) not in said:
                    said.add((why, n))
                    notes.append({"why": why, "n": n, "text": _why_text(why, n=n)})
            rows.append({"n": r["n"], "kind": r["kind"], "inbound": registry.title(r["kind"]), "addr": r["addr"],
                         "ok": r["why"] is None, "why": r["why"],
                         "text": _why_text(r["why"], same=r["same"]) if r["why"] else "", "same": r["same"],
                         "notes": notes})
        devs.append({"id": d["id"], "name": d.get("name") or "", "src": eff["src"], "tpl": eff["tpl"],
                     "from": eff["from"], "fallback": x["fallback"], "skipped": skipped, "rows": rows})
    return {"device": {"id": d["id"], "name": d.get("name") or "", "user": u.get("id"), "enabled": active},
            "user": {"id": u.get("id"), "name": u.get("name") or "", "enabled": u.get("enabled", True) is not False},
            "title": plan["title"], "recipe": plan["recipe"], "lines": lines, "devices": devs}


SUB6_MARK = " · IPv6"                                          # the name of an IPv6 line: the name before + the mark


def _conf_title(st, kind):
    """«AmneziaWG 2.0», «AmneziaWG 1.0» (the line of awg1 the node gives), «WireGuard» — as in the name of the key
    vpn:// (``issue_os.app_label``)."""
    ad = registry.get(kind)
    try:
        line = ad.line(st) if hasattr(ad, "line") else None
    except KaskadError:
        line = None
    return "AmneziaWG %s" % line if line else registry.title(kind)


def amneziawg_link(conf, name):
    """A line of the subscription for Incy: ``amneziawg://<base64url .conf, no «=»>#<name, percent-encoded UTF-8>``
    (docs.incy.cc «subscription format»; the same as goAmnezia Pro ``pages_server.amneziawg_link``): the line decodes
    back to the .conf byte for byte (one line feed at the end). WireGuard goes the same way — a .conf without the
    obfuscation is WireGuard for the app."""
    body = (conf.rstrip("\n") + "\n").encode("utf-8")
    return "%s%s#%s" % (model.SUB_CONF_SCHEME, base64.urlsafe_b64encode(body).decode("ascii").rstrip("="),
                        urllib.parse.quote(str(name or ""), safe=""))


def _b64(text):
    return base64.b64encode(text.encode("utf-8")).decode("ascii")


def _clean_header_val(text):
    """Strip CR/LF/NUL control characters so no HTTP header injection is possible."""
    return "".join(ch for ch in str(text or "") if ord(ch) >= 32 and ord(ch) != 127).strip()


def _safe_https_url(url):
    """Accept only a clean https:// URL (<= 256 chars, no whitespace/control chars), else None."""
    if not isinstance(url, str):
        return None
    s = url.strip()
    if not s.startswith("https://") or len(s) > 256:
        return None
    if any(ord(ch) <= 32 or ord(ch) == 127 for ch in s):
        return None
    parsed = urllib.parse.urlsplit(s)
    return s if parsed.scheme == "https" and parsed.netloc else None


def _sub_profile_title(data, fallback_name):
    if data.get("title"):
        base = data["title"]
    elif data.get("prefix"):
        prefix = data["prefix"]
        base = "%s · %s" % (prefix, fallback_name) if fallback_name else prefix
    elif data.get("clean_names"):
        base = fallback_name or issue_os.BRAND
    else:
        base = "%s · %s" % (issue_os.BRAND, fallback_name)
    exit_title = data.get("exit_title")
    if exit_title and exit_title not in base:
        return "%s · %s" % (base, exit_title)
    return base


def _sub_userinfo_for(uid, dev_id=None):
    if not uid:
        return "upload=0; download=0; total=0; expire=0"
    try:
        from ..gw import limits
        return _clean_header_val(limits.subscription_userinfo(uid, dev_id=dev_id))
    except Exception:                                                # noqa: BLE001 — never fail a subscription fetch
        return "upload=0; download=0; total=0; expire=0"


def _check_sub_hwid(req, uid, dev_id=None):
    raw_hwid = req.headers.get("x-hwid") or req.headers.get("x-device-id") or ""
    raw_ua = req.headers.get("user-agent") or ""
    try:
        from ..gw import limits
        res = limits.check_and_bind_hwid(uid, raw_hwid, raw_ua=raw_ua, dev_id=dev_id)
    except Exception:                                                # noqa: BLE001 — fail open only on unexpected error
        return None
    if res.get("allowed", True):
        return None
    lim = int(res.get("limit") or 0)
    return Response(403, b"", {
        "Content-Type": "text/plain; charset=utf-8",
        "Cache-Control": "no-store",
        "x-hwid-limit": str(lim),
        "announce": "base64:" + _b64(tr("panel.api.hwidLimitReached")),
        "subscription-userinfo": _sub_userinfo_for(uid, dev_id=dev_id),
        "X-Content-Type-Options": "nosniff",
        "X-Robots-Tag": "noindex, nofollow",
        "Referrer-Policy": "no-referrer",
    })


def _sub_headers(title, interval=SUB_INTERVAL, support_url=None, userinfo=None):
    """Standard subscription HTTP headers for Happ, Karing, v2rayN, Hiddify, v2RayTun, and Incy (q09).
    Emits UTF-8 base64 profile-title, profile-update-interval, subscription-userinfo, optional safe https support-url,
    and strict security headers. Omits Content-Disposition (preserved by test_usersub)."""
    clean_title = _clean_header_val(title)
    uinfo = _clean_header_val(userinfo) if userinfo else "upload=0; download=0; total=0; expire=0"
    headers = {
        "Content-Type": "text/plain; charset=utf-8",
        "Cache-Control": "no-store",
        "profile-title": "base64:" + _b64(clean_title),
        "profile-update-interval": str(interval),
        "subscription-userinfo": uinfo,
        "X-Content-Type-Options": "nosniff",
        "X-Robots-Tag": "noindex, nofollow",
        "Referrer-Policy": "no-referrer",
    }
    sup = _safe_https_url(support_url)
    if sup:
        headers["support-url"] = sup
    return headers


@route("GET", r"/p/%s/sub" % TOKEN_PAT, auth="page")
def subscription(req):
    """The subscription for apps: 200 text/plain, base64 of the links (an empty body — nothing to give now)."""
    user = authorize(req, sub=True)
    if user is None or is_bot(req.headers.get("user-agent", "")):
        return not_found()                                  # a robot of link previews gets no keys either
    hwid_resp = _check_sub_hwid(req, user.get("id"))
    if hwid_resp is not None:
        return hwid_resp
    got = False
    try:
        got = _BUILD.acquire(timeout=BUILD_WAIT)
        if not got:
            return _fail(503, "busy", tr("panel.userpage.busy"), retry_after=RETRY_AFTER)
        data = build_sub_doc(user)
    except LockedError:
        return _fail(503, "busy", tr("panel.userpage.locked"),
                     retry_after=RETRY_AFTER)
    finally:
        if got:
            _BUILD.release()
    if data is None:
        return not_found()                                  # the person vanished while we were working
    fresh, links = data["user"], data["links"]
    util.log_tr("journal.sub.served", name=fresh.get("name"), id=fresh.get("id"), n=len(links))
    _seen(fresh, data.get("seen"))
    body = _b64("\n".join(links)).encode("ascii")
    # 3.3.7.16 Ф9 + q14: the name of the subscription in the app — the title of the recipe (the user's, else his
    # group's); none — «goKaskad K-3 · <name>» as before (or clean name / custom prefix in v2)
    title = _sub_profile_title(data, fresh.get("name") or "")
    uinfo = _sub_userinfo_for(fresh.get("id"))
    return Response(200, body, _sub_headers(title, support_url=data.get("support_url"), userinfo=uinfo))


@route("GET", r"/p/d/%s/sub" % TOKEN_PAT, auth="page")
def device_subscription(req):
    """Per-device standalone subscription (Ф9б / q15): 200 text/plain, base64 of ONLY this device's links."""
    dev, user = authorize_device_sub(req)
    if dev is None or user is None or is_bot(req.headers.get("user-agent", "")):
        return not_found()
    hwid_resp = _check_sub_hwid(req, user.get("id"), dev_id=dev.get("id"))
    if hwid_resp is not None:
        return hwid_resp
    got = False
    try:
        got = _BUILD.acquire(timeout=BUILD_WAIT)
        if not got:
            return _fail(503, "busy", tr("panel.userpage.busy"), retry_after=RETRY_AFTER)
        data = build_device_sub_doc(dev)
    except LockedError:
        return _fail(503, "busy", tr("panel.userpage.locked"), retry_after=RETRY_AFTER)
    finally:
        if got:
            _BUILD.release()
    if data is None:
        return not_found()
    fresh_d, links = data["device"], data["links"]
    util.log_tr("gw_sub.log.dev_served", dev=fresh_d.get("id"), name=fresh_d.get("name") or "", n=len(links))
    body = _b64("\n".join(links)).encode("ascii")
    title = _sub_profile_title(data, fresh_d.get("name") or data["user"].get("name") or "")
    uinfo = _sub_userinfo_for((data.get("user") or {}).get("id"), dev_id=fresh_d.get("id"))
    return Response(200, body, _sub_headers(title, support_url=data.get("support_url"), userinfo=uinfo))


def _seen(user, seen):
    """«Кто забрал новое» (SPEC-R4 §4.7): the addresses of the body a fetch gave go to ``sub_seen.json``
    (``gw/subseen.record``: at most once in 10 min while they stay the same). Never fails the fetch."""
    if not seen:
        return
    try:
        from ..gw import subseen
        subseen.record(user["id"], seen["n"], seen["host"], keep=seen["users"])
    except Exception as e:                                     # noqa: BLE001 — the body went: said in the journal
        util.log_tr("gw_sub.log.seen_failed", err=type(e).__name__)


def _anything_else(req):
    """Everything else under /p/ — one 404 and a miss, unless the path starts with a live token (then no miss:
    the person mistyped a sub-path, not a secret). GET of what looks like a link (a cut one) — the page «Ссылка
    больше не действует» (``refused``)."""
    ip = req.client_ip or "-"
    if GUARDS.banned(ip):
        return refused(req.method, req.path, req.base)
    m = re.match(r"^/p/([A-Za-z0-9_-]{43})(?:/|$)", req.path)
    if m and find_token(m.group(1)) is not None:
        return not_found()
    m2 = re.match(r"^/p/d/([A-Za-z0-9_-]{43})(?:/|$)", req.path)
    if m2 and find_dev_sub_token(m2.group(1)) is not None:
        return not_found()
    GUARDS.miss(ip)
    return refused(req.method, req.path, req.base)


# Register the exact Mini App paths before the catch-all for unknown personal links.
from . import miniapp  # noqa: E402,F401

for _method in ("GET", "POST", "PUT", "DELETE"):
    route(_method, r"/p(?:/.*)?", auth="page")(_anything_else)


# ── routes for the admin side of the panel ──────────────────────────────────

def _http(e, uid=None):
    """404 when the person or the device is gone (model.NotFound — by the class, never by the words), else 400.
    ``uid`` — kept for the callers, not needed any more."""
    return HttpError(404 if isinstance(e, model.NotFound) else 400, str(e), code=getattr(e, "code", None))


@route("GET", r"/api/gw/users/(?P<uid>u-[0-9a-f]{8})/page")
def admin_status(req):
    uid = req.match.group("uid")
    try:
        out = status(uid)
    except KaskadError as e:
        raise _http(e, uid)
    return json_response(dict(out, ok=True))


@route("POST", r"/api/gw/users/(?P<uid>u-[0-9a-f]{8})/page")
def admin_change(req):
    uid = req.match.group("uid")
    action = str(req.json().get("action") or "")
    if action not in ("enable", "rotate", "disable"):
        raise HttpError(400, tr("panel.userpage.badAction"))
    try:
        {"enable": enable, "rotate": rotate, "disable": disable}[action](uid)
        out = status(uid)
    except KaskadError as e:
        raise _http(e, uid)
    return json_response(dict(out, ok=True))


@route("GET", r"/api/gw/users/(?P<uid>u-[0-9a-f]{8})/sub")
def admin_sub_status(req):
    uid = req.match.group("uid")
    try:
        out = admin_sub_doc(uid)
    except KaskadError as e:
        raise _http(e, uid)
    return json_response(dict(out, ok=True))


@route("POST", r"/api/gw/users/(?P<uid>u-[0-9a-f]{8})/sub")
def admin_sub_change(req):
    uid = req.match.group("uid")
    action = str(req.json().get("action") or "")
    if action not in ("enable", "rotate", "disable"):
        raise HttpError(400, tr("panel.userpage.badAction"))
    try:
        {"enable": sub_enable, "rotate": sub_rotate, "disable": sub_disable}[action](uid)
        out = admin_sub_doc(uid)
    except KaskadError as e:
        raise _http(e, uid)
    return json_response(dict(out, ok=True))


@route("GET", r"/api/gw/devices/(?P<did>d-[0-9a-f]{8})/sub")
def admin_dev_sub_status(req):
    did = req.match.group("did")
    try:
        out = admin_dev_sub_doc(did)
    except KaskadError as e:
        raise _http(e, did)
    return json_response(dict(out, ok=True))


@route("POST", r"/api/gw/devices/(?P<did>d-[0-9a-f]{8})/sub")
def admin_dev_sub_change(req):
    did = req.match.group("did")
    action = str(req.json().get("action") or "")
    if action not in ("enable", "rotate", "disable"):
        raise HttpError(400, tr("panel.userpage.badAction"))
    try:
        {"enable": dev_sub_enable, "rotate": dev_sub_rotate, "disable": dev_sub_disable}[action](did)
        out = admin_dev_sub_doc(did)
    except KaskadError as e:
        raise _http(e, did)
    return json_response(dict(out, ok=True))
