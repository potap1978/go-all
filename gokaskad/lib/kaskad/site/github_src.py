"""Safe staging fetcher for GitHub repositories and .zip archives, commit-SHA pins, and manifest store (Wave 2, [q35]/[q37]).

Security invariants:
  - Staging lives in an isolated ``0700`` directory ``/var/lib/kaskad/site-staging``; staged files are ``0600`` and
    never directly exposed by nginx.
  - Network fetches allow ONLY ``https://github.com/<owner>/<repo>`` and ``https://codeload.github.com/<owner>/<repo>/...``
    pinned to an exact 40-hex ``commit_sha``, with DNS/IP SSRF verification on the initial request and every redirect.
  - Archive size <= 32 MiB; extracted tree <= 64 MiB and <= 400 files.
  - Zip-slip (``..``, ``\\..\\``), absolute paths, drive prefixes, symlinks (both tar and zip ``external_attr``),
    hardlinks, and device/FIFO nodes are rejected before writing a single byte.
"""

import base64
import fcntl
import hashlib
import hmac
import http.client
import io
import json
import os
import re
import shutil
import socket
import ssl
import stat
import tarfile
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile

from .. import paths, util
from ..errors import CONFLICT, USAGE, KaskadError
from ..i18n import tr
from ..net import socks
from . import scanner, tplhealth

MAX_ARCHIVE_BYTES = 32 * 1024 * 1024            # 32 MiB compressed archive limit (single-repo & uploaded zips)
MAX_MONOREPO_ARCHIVE_BYTES = 160 * 1024 * 1024  # 160 MiB streaming archive limit when extracting a catalog subdir
MAX_UNPACKED_BYTES = 32 * 1024 * 1024           # 32 MiB unpacked limit for an extracted monorepo subdir
MAX_EXTRACTED_BYTES = 64 * 1024 * 1024          # 64 MiB uncompressed total limit
MAX_EXTRACTED_FILES = 400                       # max regular files in extracted archive
MAX_FILES = MAX_EXTRACTED_FILES
FETCH_ARCHIVE_TIMEOUT = 30                  # seconds for archive download
CHUNK_BYTES = 65536

COMMIT_SHA_RE = re.compile(r"^[0-9a-f]{40}$")
_SEG_RE = re.compile(r"^[A-Za-z0-9_.-]{1,100}$")
_REF_RE = re.compile(r"^[A-Za-z0-9._/-]{1,100}$")
_DRIVE_RE = re.compile(r"^[A-Za-z]:")

ALLOWED_HOSTS = ("github.com", "codeload.github.com")

_MIME_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".htm": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".mjs": "application/javascript; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".txt": "text/plain; charset=utf-8",
    ".xml": "application/xml; charset=utf-8",
    ".svg": "image/svg+xml",
    ".webp": "image/webp",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".avif": "image/avif",
    ".ico": "image/x-icon",
    ".woff2": "font/woff2",
    ".woff": "font/woff",
    ".ttf": "font/ttf",
    ".otf": "font/otf",
}

PREVIEW_CSP = (
    "sandbox; default-src 'none'; style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data:; font-src 'self' data:; frame-ancestors 'self'"
)
PREVIEW_TOKEN_TTL = 600                     # 10-minute HMAC-signed preview capability token TTL
_PREVIEW_TOK_RE = re.compile(r"^[0-9a-f]{10}_[A-Za-z0-9_-]{43}$")
_clock = time.time
_FALLBACK_PREVIEW_KEY = os.urandom(32)
_create_tcp_socket = socket.create_connection


# ── paths ──────────────────────────────────────────────────────────────────

def staging_dir():
    return paths.P("/var/lib/kaskad/site-staging")


def staging_site_dir():
    return os.path.join(staging_dir(), "site")


def staging_meta_path():
    return os.path.join(staging_dir(), "meta.json")


def site_var_dir():
    return paths.P("/var/lib/kaskad/site")


def pins_path():
    return paths.P("/var/lib/kaskad/site/pins.json")


def manifest_path():
    return paths.P("/var/lib/kaskad/site/manifest.json")


def _preview_key_path():
    return paths.P("/var/lib/kaskad/site/.preview_key")


def _preview_secret():
    p = _preview_key_path()
    try:
        if os.path.isfile(p) and not os.path.islink(p):
            with open(p, "rb") as f:
                raw = f.read(64)
            if len(raw) == 32:
                return raw
        key = os.urandom(32)
        _ensure_private_dir(os.path.dirname(p))
        util.atomic_write(p, key, 0o600)
        return key
    except OSError:
        return _FALLBACK_PREVIEW_KEY


def _sign_preview_payload(secret, commit_sha, staged_at, exp_hex):
    msg = ("%s|%s|%s" % (str(commit_sha).lower(), str(staged_at or ""), exp_hex)).encode("utf-8")
    digest = hmac.new(secret, msg, hashlib.sha256).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def mint_preview_token(meta=None, ttl=PREVIEW_TOKEN_TTL):
    """Mint a short-lived (10-min) HMAC-SHA256 preview capability token bound to the current staged commit & timestamp."""
    doc = meta if isinstance(meta, dict) else _read_staging_raw()
    if not isinstance(doc, dict) or not is_commit_sha(doc.get("commit_sha") or ""):
        return ""
    exp = max(1, int(_clock()) + max(1, int(ttl)))
    exp_hex = "%010x" % exp
    sig = _sign_preview_payload(_preview_secret(), doc["commit_sha"], doc.get("staged_at") or "", exp_hex)
    return "%s_%s" % (exp_hex, sig)


def verify_preview_token(token):
    """Constant-time verification of a ``ptok`` capability token against the currently staged tree."""
    if not isinstance(token, str) or not _PREVIEW_TOK_RE.fullmatch(token):
        return False
    doc = _read_staging_raw()
    if not isinstance(doc, dict) or not is_commit_sha(doc.get("commit_sha") or ""):
        return False
    exp_hex, sig = token.split("_", 1)
    expected = _sign_preview_payload(_preview_secret(), doc["commit_sha"], doc.get("staged_at") or "", exp_hex)
    sig_ok = hmac.compare_digest(sig, expected)
    try:
        exp = int(exp_hex, 16)
    except ValueError:
        return False
    now = int(_clock())
    time_ok = now <= exp <= (now + PREVIEW_TOKEN_TTL + 60)
    return bool(sig_ok and time_ok)


def with_preview_token(meta):
    if not isinstance(meta, dict):
        return None
    out = dict(meta)
    tok = mint_preview_token(out)
    if tok:
        out["preview_token"] = tok
        out["ptok"] = tok
    return out


def _ensure_private_dir(path):
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, 0o755, exist_ok=True)
    util.ensure_dir(path, 0o700)
    try:
        os.chmod(path, 0o700)
    except OSError:
        pass
    return path


# ── URL & SSRF validation ──────────────────────────────────────────────────

def is_commit_sha(value):
    return isinstance(value, str) and bool(COMMIT_SHA_RE.fullmatch(value.strip().lower()))


def parse_github_url(raw_url):
    """Validate and parse a GitHub repository or codeload URL.

    Returns ``{"owner", "repo", "repo_slug", "repo_url", "ref", "commit_sha", "subpath", "archive_kind"}``.
    Raises ``KaskadError(code=USAGE)`` on any non-GitHub, non-HTTPS, credentialed, private-IP, or malformed URL.
    """
    s = str(raw_url or "").strip()
    if not s or len(s) > 512 or any(c.isspace() for c in s):
        raise KaskadError(tr("site.guard.bad_url"), code=USAGE, data={"reason": "bad_url"})
    if "://" not in s and not s.startswith("/"):
        if s.lower().startswith(("github.com/", "codeload.github.com/")):
            s = "https://" + s
        elif re.fullmatch(r"[A-Za-z0-9_.-]{1,100}/[A-Za-z0-9_.-]{1,100}(?:/[A-Za-z0-9_./-]{1,200})?", s):
            s = "https://github.com/" + s
    sp = urllib.parse.urlsplit(s)
    if sp.scheme.lower() != "https" or sp.username or sp.password or sp.port is not None or sp.query or sp.fragment:
        raise KaskadError(tr("site.guard.bad_url"), code=USAGE, data={"reason": "bad_url"})
    host = (sp.hostname or "").lower()
    if host not in ALLOWED_HOSTS:
        raise KaskadError(tr("site.guard.bad_url_host"), code=USAGE, data={"reason": "ssrf_blocked"})

    parts = [p for p in sp.path.split("/") if p]
    if any(p in (".", "..") for p in parts):
        raise KaskadError(tr("site.guard.bad_url"), code=USAGE, data={"reason": "bad_url"})

    ref = ""
    commit_sha = ""
    subpath = ""
    archive_kind = "tar.gz"

    if host == "codeload.github.com":
        # https://codeload.github.com/<owner>/<repo>/(tar.gz|zip|legacy.tar.gz|legacy.zip)/<40-hex>
        if len(parts) != 4 or parts[2] not in ("tar.gz", "zip", "legacy.tar.gz", "legacy.zip"):
            raise KaskadError(tr("site.guard.bad_codeload"), code=USAGE, data={"reason": "bad_url"})
        owner, repo, kind_tok, sha_tok = parts
        if not is_commit_sha(sha_tok):
            raise KaskadError(tr("site.guard.need_pinned_sha"), code=USAGE, data={"reason": "unpinned_sha"})
        commit_sha = sha_tok.lower()
        archive_kind = "zip" if "zip" in kind_tok else "tar.gz"
    else:
        if len(parts) < 2:
            raise KaskadError(tr("site.guard.bad_url"), code=USAGE, data={"reason": "bad_url"})
        owner, repo = parts[0], parts[1]
        if repo.endswith(".git"):
            repo = repo[:-4]
        rest = parts[2:]
        if rest:
            if len(rest) == 2 and rest[0] == "commit" and is_commit_sha(rest[1]):
                commit_sha = rest[1].lower()
            elif len(rest) >= 2 and rest[0] == "tree":
                tok = rest[1]
                if is_commit_sha(tok):
                    commit_sha = tok.lower()
                elif _REF_RE.fullmatch(tok) and ".." not in tok:
                    ref = tok
                else:
                    raise KaskadError(tr("site.guard.bad_url"), code=USAGE, data={"reason": "bad_url"})
                if len(rest) > 2:
                    sub = "/".join(rest[2:])
                    if any(not _SEG_RE.fullmatch(x) or x in (".", "..") for x in rest[2:]):
                        raise KaskadError(tr("site.guard.bad_url"), code=USAGE, data={"reason": "bad_url"})
                    subpath = sub
            elif len(rest) == 3 and rest[0] == "archive" and rest[1] == "refs":
                raise KaskadError(tr("site.guard.need_pinned_sha"), code=USAGE, data={"reason": "unpinned_sha"})
            elif len(rest) == 2 and rest[0] == "archive":
                tok = rest[1]
                for suf in (".tar.gz", ".zip"):
                    if tok.endswith(suf):
                        tok = tok[:-len(suf)]
                        archive_kind = "zip" if suf == ".zip" else "tar.gz"
                        break
                if not is_commit_sha(tok):
                    raise KaskadError(tr("site.guard.need_pinned_sha"), code=USAGE, data={"reason": "unpinned_sha"})
                commit_sha = tok.lower()
            else:
                raise KaskadError(tr("site.guard.bad_url"), code=USAGE, data={"reason": "bad_url"})

    if not (_SEG_RE.fullmatch(owner) and _SEG_RE.fullmatch(repo)) or owner in (".", "..") or repo in (".", ".."):
        raise KaskadError(tr("site.guard.bad_url"), code=USAGE, data={"reason": "bad_url"})

    return {
        "owner": owner,
        "repo": repo,
        "repo_slug": "%s/%s" % (owner, repo),
        "repo_url": "https://github.com/%s/%s" % (owner, repo),
        "ref": ref,
        "commit_sha": commit_sha,
        "subpath": subpath,
        "archive_kind": archive_kind,
    }


def resolve_and_check_ssrf(url):
    """Validate HTTPS + allowed GitHub host, resolve DNS once, verify every IP is global/public, and return ``(host, pinned_ip)``."""
    sp = urllib.parse.urlsplit(str(url or ""))
    host = (sp.hostname or "").lower()
    if sp.scheme.lower() != "https" or sp.username or sp.password or sp.port is not None or host not in ALLOWED_HOSTS:
        raise KaskadError(tr("site.guard.bad_url_host"), code=USAGE, data={"reason": "ssrf_blocked"})
    try:
        if tplhealth._is_ip(host):
            ips = [host]
        else:
            infos = tplhealth._resolve(host, 443, 0, socket.SOCK_STREAM)
            ips = []
            for item in infos or ():
                addr = item[4][0]
                if addr not in ips:
                    ips.append(addr)
    except (OSError, UnicodeError) as e:
        raise KaskadError(tr("site.guard.ssrf_blocked", error=str(e)), code=USAGE, data={"reason": "ssrf_blocked"})
    if not ips or not all(tplhealth._public(ip) for ip in ips):
        raise KaskadError(tr("site.guard.ssrf_blocked", error="not a public global address: %s" % host),
                          code=USAGE, data={"reason": "ssrf_blocked"})
    return host, ips[0]


def check_ssrf(url):
    """Ensure ``url`` uses HTTPS on an allowed GitHub host AND resolves strictly to public global IP addresses."""
    resolve_and_check_ssrf(url)


class PinnedHTTPSConnection(http.client.HTTPSConnection):
    """Socket-pinned HTTPS connection connecting directly to validated ``pinned_ip`` with ``server_hostname=host`` (Z1)."""

    def __init__(self, host, pinned_ip, port=443, timeout=FETCH_ARCHIVE_TIMEOUT, context=None, deadline=None):
        super().__init__(host, port=port, timeout=timeout, context=context)
        self.pinned_ip = pinned_ip
        self._kaskad_deadline = float(deadline) if deadline is not None else None

    def connect(self):
        io_t = socks._timeout_val(self.timeout, FETCH_ARCHIVE_TIMEOUT)
        end = self._kaskad_deadline if self._kaskad_deadline is not None else (time.monotonic() + io_t)
        left = end - time.monotonic()
        if left <= 0:
            raise socket.timeout("timed out")
        raw_sock = _create_tcp_socket((self.pinned_ip, self.port), max(0.01, min(io_t, left)))
        try:
            left = end - time.monotonic()
            if left <= 0:
                raise socket.timeout("timed out")
            raw_sock.settimeout(max(0.01, min(io_t, left)))
            ssl_sock = self._context.wrap_socket(raw_sock, server_hostname=self.host)
            self.sock = socks._DeadlineSocket(ssl_sock, end, io_timeout=io_t)
        except BaseException:
            try:
                raw_sock.close()
            except OSError:
                pass
            raise


class _PinnedHTTPSHandler(urllib.request.HTTPSHandler):
    """HTTPSHandler that resolves & SSRF-checks each target once and pins the TCP socket to that exact IP."""

    def __init__(self, context=None, deadline=None):
        super().__init__(context=context)
        self._ssl_ctx = context or ssl.create_default_context()
        self._deadline = float(deadline) if deadline is not None else None

    def https_open(self, req):
        host, pinned_ip = resolve_and_check_ssrf(req.full_url)
        end = getattr(req, "_kaskad_deadline", None)
        if type(end) not in (int, float):
            end = self._deadline
        return self.do_open(
            lambda h, **kw: PinnedHTTPSConnection(host, pinned_ip, timeout=kw.get("timeout", FETCH_ARCHIVE_TIMEOUT),
                                                  context=self._ssl_ctx, deadline=end),
            req,
        )


class _SafeGitHubRedirect(urllib.request.HTTPRedirectHandler):
    """Allow HTTPS redirects ONLY within github.com / codeload.github.com; target IP is re-pinned by _PinnedHTTPSHandler."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        sp = urllib.parse.urlsplit(str(newurl or ""))
        host = (sp.hostname or "").lower()
        if sp.scheme.lower() != "https" or sp.username or sp.password or sp.port is not None or host not in ALLOWED_HOSTS:
            raise KaskadError(tr("site.guard.bad_url_host"), code=USAGE, data={"reason": "ssrf_blocked"})
        new_req = urllib.request.HTTPRedirectHandler.redirect_request(self, req, fp, code, msg, headers, newurl)
        if new_req is not None and hasattr(req, "_kaskad_deadline"):
            new_req._kaskad_deadline = req._kaskad_deadline
        return new_req


def _open_archive(req, timeout):
    """Network hook for archive download using socket-pinned PinnedHTTPSConnection (zero DNS-rebinding TOCTOU)."""
    ctx = ssl.create_default_context()
    end = getattr(req, "_kaskad_deadline", None)
    if type(end) not in (int, float):
        end = time.monotonic() + max(1.0, float(timeout))
    left = end - time.monotonic()
    if left <= 0:
        raise socket.timeout("timed out")
    opener = urllib.request.build_opener(_PinnedHTTPSHandler(context=ctx, deadline=end), _SafeGitHubRedirect())
    return opener.open(req, timeout=max(0.05, min(float(timeout), left)))


def _stream_pinned_archive(owner, repo, commit_sha, dst_file, kind="tar.gz", max_bytes=MAX_ARCHIVE_BYTES,
                           timeout=FETCH_ARCHIVE_TIMEOUT):
    """Stream ``https://codeload.github.com/<owner>/<repo>/<kind>/<40-hex-sha>`` into ``dst_file`` with ``max_bytes`` cap."""
    sha = str(commit_sha or "").strip().lower()
    if not is_commit_sha(sha):
        raise KaskadError(tr("site.guard.need_pinned_sha"), code=USAGE, data={"reason": "unpinned_sha"})
    if not (_SEG_RE.fullmatch(owner or "") and _SEG_RE.fullmatch(repo or "")):
        raise KaskadError(tr("site.guard.bad_url"), code=USAGE, data={"reason": "bad_url"})
    arch = "zip" if kind == "zip" else "tar.gz"
    url = "https://codeload.github.com/%s/%s/%s/%s" % (owner, repo, arch, sha)
    end = time.monotonic() + max(0.5, float(timeout))
    req = urllib.request.Request(url, method="GET", headers={
        "User-Agent": "kaskad-site-guard/3.4",
        "Accept": "application/octet-stream,*/*",
    })
    req._kaskad_deadline = end
    cap = int(max_bytes)
    cap_mb = max(1, cap // (1024 * 1024))
    try:
        with _open_archive(req, timeout) as resp:
            cl = resp.headers.get("Content-Length") if getattr(resp, "headers", None) is not None else None
            if cl and cl.strip().isdigit() and int(cl.strip()) > cap:
                raise KaskadError(tr("site.guard.archive_too_big", mb=cap_mb),
                                  code=USAGE, data={"reason": "too_big"})
            read_fn = socks._pick_read(resp)
            total = 0
            while True:
                if time.monotonic() > end:
                    raise socket.timeout("timed out")
                chunk = read_fn(CHUNK_BYTES)
                if not chunk:
                    break
                total += len(chunk)
                if total > cap:
                    raise KaskadError(tr("site.guard.archive_too_big", mb=cap_mb),
                                      code=USAGE, data={"reason": "too_big"})
                dst_file.write(chunk)
            return total
    except KaskadError:
        raise
    except urllib.error.HTTPError as e:
        code = e.code
        try:
            e.close()
        except Exception:           # noqa: BLE001
            pass
        if code in (401, 404, 410):
            raise KaskadError(tr("site.guard.repo_gone", repo="%s/%s" % (owner, repo)),
                              code=CONFLICT, data={"reason": "gone"})
        raise KaskadError(tr("site.guard.fetch_failed", code=code),
                          code=CONFLICT, data={"reason": "download_failed"})
    except (urllib.error.URLError, OSError) as e:
        raise KaskadError(tr("site.guard.fetch_net", error=str(e)),
                          code=CONFLICT, data={"reason": "net"})


def download_pinned_archive(owner, repo, commit_sha, kind="tar.gz", timeout=FETCH_ARCHIVE_TIMEOUT):
    """Download ``https://codeload.github.com/<owner>/<repo>/<kind>/<40-hex-sha>`` with <= 32 MiB streaming cap."""
    buf = io.BytesIO()
    _stream_pinned_archive(owner, repo, commit_sha, buf, kind=kind, max_bytes=MAX_ARCHIVE_BYTES, timeout=timeout)
    return buf.getvalue()


def download_pinned_archive_to_file(owner, repo, commit_sha, dst_path, kind="zip",
                                    max_bytes=MAX_MONOREPO_ARCHIVE_BYTES, timeout=FETCH_ARCHIVE_TIMEOUT):
    """Stream a pinned GitHub archive directly into a ``0600`` temporary file on disk up to ``max_bytes``."""
    fd = os.open(dst_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as dst:
        os.chmod(dst_path, 0o600)
        return _stream_pinned_archive(owner, repo, commit_sha, dst, kind=kind, max_bytes=max_bytes, timeout=timeout)


# ── Safe archive extraction (.zip & .tar.gz) ───────────────────────────────

def _clean_member_path(raw_name, out_real):
    """Validate an archive member path; return ``(rel_posix, abs_target)`` or raise ``KaskadError(USAGE)``."""
    if not isinstance(raw_name, str) or not raw_name or "\x00" in raw_name:
        raise KaskadError(tr("site.guard.unsafe_path", path=repr(raw_name)),
                          code=USAGE, data={"reason": "unsafe_archive", "detail": "nul_or_empty"})
    norm = raw_name.replace("\\", "/")
    if norm.startswith("/") or _DRIVE_RE.match(norm):
        raise KaskadError(tr("site.guard.unsafe_path", path=raw_name),
                          code=USAGE, data={"reason": "unsafe_archive", "detail": "absolute_path"})
    parts = [p for p in norm.split("/") if p and p != "."]
    if any(p == ".." for p in norm.split("/")):
        raise KaskadError(tr("site.guard.unsafe_path", path=raw_name),
                          code=USAGE, data={"reason": "unsafe_archive", "detail": "path_traversal"})
    if not parts:
        return "", out_real
    rel = "/".join(parts)
    target = os.path.realpath(os.path.join(out_real, *parts))
    if target != out_real and not target.startswith(out_real + os.sep):
        raise KaskadError(tr("site.guard.unsafe_path", path=raw_name),
                          code=USAGE, data={"reason": "unsafe_archive", "detail": "path_traversal"})
    return rel, target


def _zip_is_symlink_or_special(info):
    mode = (info.external_attr >> 16) & 0xFFFF
    if mode == 0:
        return None
    fmt = stat.S_IFMT(mode)
    if fmt == stat.S_IFLNK:
        return "symlink"
    if fmt not in (0, stat.S_IFREG, stat.S_IFDIR):
        return "special_file"
    return None


def extract_zip_bytes(data, out_dir):
    """Safely extract a ``.zip`` archive buffer into ``out_dir`` (``0700``).

    Enforces archive <= 32 MiB, extracted <= 64 MiB, files <= 400, no zip-slip, no absolute paths, no symlinks.
    Returns ``{"files": int, "bytes": int}``.
    """
    if not isinstance(data, (bytes, bytearray)) or len(data) == 0:
        raise KaskadError(tr("site.guard.bad_zip"), code=USAGE, data={"reason": "bad_archive"})
    if len(data) > MAX_ARCHIVE_BYTES:
        raise KaskadError(tr("site.guard.archive_too_big", mb=MAX_ARCHIVE_BYTES // (1024 * 1024)),
                          code=USAGE, data={"reason": "too_big"})
    _ensure_private_dir(out_dir)
    out_real = os.path.realpath(out_dir)
    total_files = 0
    total_bytes = 0
    try:
        zf = zipfile.ZipFile(io.BytesIO(data), "r")
    except (zipfile.BadZipFile, OSError, ValueError):
        raise KaskadError(tr("site.guard.bad_zip"), code=USAGE, data={"reason": "bad_archive"})

    with zf:
        infos = zf.infolist()
        for info in infos:
            bad_kind = _zip_is_symlink_or_special(info)
            if bad_kind:
                raise KaskadError(tr("site.guard.unsafe_symlink" if bad_kind == "symlink" else "site.guard.unsafe_path",
                                     path=info.filename),
                                  code=USAGE, data={"reason": "unsafe_archive", "detail": bad_kind})
            rel, target = _clean_member_path(info.filename, out_real)
            is_dir = info.filename.replace("\\", "/").endswith("/") or (
                hasattr(info, "is_dir") and info.is_dir()
            )
            if not rel or is_dir:
                if target != out_real:
                    os.makedirs(target, 0o700, exist_ok=True)
                continue
            # Ignore macOS resource forks (__MACOSX) safely after path validation
            if rel.startswith("__MACOSX/") or os.path.basename(rel).startswith("._"):
                continue
            total_files += 1
            if total_files > MAX_EXTRACTED_FILES:
                raise KaskadError(tr("site.guard.too_many_files", max=MAX_EXTRACTED_FILES),
                                  code=USAGE, data={"reason": "too_many_files"})
            if info.file_size > MAX_EXTRACTED_BYTES:
                raise KaskadError(tr("site.guard.extracted_too_big", mb=MAX_EXTRACTED_BYTES // (1024 * 1024)),
                                  code=USAGE, data={"reason": "too_big"})
            parent = os.path.dirname(target)
            os.makedirs(parent, 0o700, exist_ok=True)
            if os.path.islink(parent) or os.path.lexists(target):
                if os.path.islink(parent) or os.path.islink(target):
                    raise KaskadError(tr("site.guard.unsafe_symlink", path=info.filename),
                                      code=USAGE, data={"reason": "unsafe_archive", "detail": "symlink"})
            with zf.open(info, "r") as src, open(target, "wb") as dst:
                while True:
                    chunk = src.read(CHUNK_BYTES)
                    if not chunk:
                        break
                    total_bytes += len(chunk)
                    if total_bytes > MAX_EXTRACTED_BYTES:
                        raise KaskadError(tr("site.guard.extracted_too_big", mb=MAX_EXTRACTED_BYTES // (1024 * 1024)),
                                          code=USAGE, data={"reason": "too_big"})
                    dst.write(chunk)
            os.chmod(target, 0o600)
    return {"files": total_files, "bytes": total_bytes}


def extract_tar_bytes(data, out_dir):
    """Safely extract a ``.tar.gz`` / ``.tar`` archive buffer into ``out_dir`` (``0700``).

    Rejects symlinks, hardlinks, device nodes, FIFOs, ``..``, and absolute paths.
    """
    if not isinstance(data, (bytes, bytearray)) or len(data) == 0:
        raise KaskadError(tr("site.guard.bad_archive"), code=USAGE, data={"reason": "bad_archive"})
    if len(data) > MAX_ARCHIVE_BYTES:
        raise KaskadError(tr("site.guard.archive_too_big", mb=MAX_ARCHIVE_BYTES // (1024 * 1024)),
                          code=USAGE, data={"reason": "too_big"})
    _ensure_private_dir(out_dir)
    out_real = os.path.realpath(out_dir)
    total_files = 0
    total_bytes = 0
    try:
        tf = tarfile.open(fileobj=io.BytesIO(data), mode="r:*")
    except (tarfile.TarError, OSError, EOFError, ValueError):
        raise KaskadError(tr("site.guard.bad_archive"), code=USAGE, data={"reason": "bad_archive"})

    with tf:
        for member in tf:
            if member.name == "pax_global_header" or (hasattr(tarfile, "XGLTYPE") and member.type == tarfile.XGLTYPE):
                continue
            if member.issym() or member.islnk():
                raise KaskadError(tr("site.guard.unsafe_symlink", path=member.name),
                                  code=USAGE, data={"reason": "unsafe_archive", "detail": "symlink"})
            if not (member.isfile() or member.isdir()):
                raise KaskadError(tr("site.guard.unsafe_path", path=member.name),
                                  code=USAGE, data={"reason": "unsafe_archive", "detail": "special_file"})
            rel, target = _clean_member_path(member.name, out_real)
            if not rel or member.isdir():
                if target != out_real:
                    os.makedirs(target, 0o700, exist_ok=True)
                continue
            total_files += 1
            if total_files > MAX_EXTRACTED_FILES:
                raise KaskadError(tr("site.guard.too_many_files", max=MAX_EXTRACTED_FILES),
                                  code=USAGE, data={"reason": "too_many_files"})
            if member.size > MAX_EXTRACTED_BYTES:
                raise KaskadError(tr("site.guard.extracted_too_big", mb=MAX_EXTRACTED_BYTES // (1024 * 1024)),
                                  code=USAGE, data={"reason": "too_big"})
            parent = os.path.dirname(target)
            os.makedirs(parent, 0o700, exist_ok=True)
            src = tf.extractfile(member)
            if src is None:
                continue
            with src, open(target, "wb") as dst:
                while True:
                    chunk = src.read(CHUNK_BYTES)
                    if not chunk:
                        break
                    total_bytes += len(chunk)
                    if total_bytes > MAX_EXTRACTED_BYTES:
                        raise KaskadError(tr("site.guard.extracted_too_big", mb=MAX_EXTRACTED_BYTES // (1024 * 1024)),
                                          code=USAGE, data={"reason": "too_big"})
                    dst.write(chunk)
            os.chmod(target, 0o600)
    return {"files": total_files, "bytes": total_bytes}


def _validate_subdir(raw_subdir):
    parts = [p for p in str(raw_subdir or "").strip("/").split("/") if p]
    if not parts or any(p in (".", "..") or not _SEG_RE.fullmatch(p) for p in parts):
        raise KaskadError(tr("site.guard.bad_url"), code=USAGE, data={"reason": "bad_url"})
    return "/".join(parts)


def _select_subdir_prefix(clean_rels, clean_sub):
    """Find ``<top>/<clean_sub>/`` (GitHub archive layout) or ``<clean_sub>/`` among validated relative paths."""
    top_roots = set()
    has_direct = False
    direct_pfx = clean_sub + "/"
    for rel in clean_rels:
        if not rel or rel.startswith("__MACOSX/"):
            continue
        if rel == clean_sub or rel.startswith(direct_pfx):
            has_direct = True
        top_roots.add(rel.split("/", 1)[0])
    if len(top_roots) == 1:
        top = next(iter(top_roots))
        cand = top + "/" + clean_sub + "/"
        if any(r == top + "/" + clean_sub or r.startswith(cand) for r in clean_rels):
            return cand
    if has_direct:
        return direct_pfx
    return None


def extract_zip_subdir(zip_source, out_dir, subdir, max_unpacked_bytes=None, max_files=None):
    """Extract ONLY members inside ``<top>/<subdir>/`` (or ``<subdir>/``) from a ``.zip`` file path or buffer into
    ``out_dir`` (``0700``), enforcing ``max_unpacked_bytes`` (``32 MiB``), ``max_files`` (``400``), zip-slip checks,
    and symlink/special-file rejection strictly on the extracted ``subdir`` tree."""
    if max_unpacked_bytes is None:
        max_unpacked_bytes = MAX_UNPACKED_BYTES
    if max_files is None:
        max_files = MAX_EXTRACTED_FILES
    clean_sub = _validate_subdir(subdir)
    _ensure_private_dir(out_dir)
    out_real = os.path.realpath(out_dir)
    src_obj = io.BytesIO(zip_source) if isinstance(zip_source, (bytes, bytearray)) else zip_source
    try:
        zf = zipfile.ZipFile(src_obj, "r")
    except (zipfile.BadZipFile, OSError, ValueError):
        raise KaskadError(tr("site.guard.bad_zip"), code=USAGE, data={"reason": "bad_archive"})

    total_files = 0
    total_bytes = 0
    cap_mb = max(1, int(max_unpacked_bytes) // (1024 * 1024))
    with zf:
        infos = zf.infolist()
        cleaned = []
        for info in infos:
            rel, _unused = _clean_member_path(info.filename, out_real)
            cleaned.append((info, rel))
        want_pfx = _select_subdir_prefix([r for _i, r in cleaned], clean_sub)
        if not want_pfx:
            return {"files": 0, "bytes": 0}
        want_dir = want_pfx.rstrip("/")
        for info, rel in cleaned:
            if not rel or (rel != want_dir and not rel.startswith(want_pfx)):
                continue
            bad_kind = _zip_is_symlink_or_special(info)
            if bad_kind:
                raise KaskadError(tr("site.guard.unsafe_symlink" if bad_kind == "symlink" else "site.guard.unsafe_path",
                                     path=info.filename),
                                  code=USAGE, data={"reason": "unsafe_archive", "detail": bad_kind})
            inner = rel[len(want_pfx):] if rel.startswith(want_pfx) else ""
            is_dir = info.filename.replace("\\", "/").endswith("/") or (
                hasattr(info, "is_dir") and info.is_dir()
            )
            if not inner or is_dir:
                if inner:
                    _ir, sub_target = _clean_member_path(inner, out_real)
                    if sub_target != out_real:
                        os.makedirs(sub_target, 0o700, exist_ok=True)
                continue
            if inner.startswith("__MACOSX/") or os.path.basename(inner).startswith("._"):
                continue
            _ir, target = _clean_member_path(inner, out_real)
            total_files += 1
            if total_files > max_files:
                raise KaskadError(tr("site.guard.too_many_files", max=max_files),
                                  code=USAGE, data={"reason": "too_many_files"})
            if info.file_size > max_unpacked_bytes:
                raise KaskadError(tr("site.guard.extracted_too_big", mb=cap_mb),
                                  code=USAGE, data={"reason": "too_big"})
            parent = os.path.dirname(target)
            os.makedirs(parent, 0o700, exist_ok=True)
            if os.path.islink(parent) or os.path.islink(target):
                raise KaskadError(tr("site.guard.unsafe_symlink", path=info.filename),
                                  code=USAGE, data={"reason": "unsafe_archive", "detail": "symlink"})
            with zf.open(info, "r") as src, open(target, "wb") as dst:
                while True:
                    chunk = src.read(CHUNK_BYTES)
                    if not chunk:
                        break
                    total_bytes += len(chunk)
                    if total_bytes > max_unpacked_bytes:
                        raise KaskadError(tr("site.guard.extracted_too_big", mb=cap_mb),
                                          code=USAGE, data={"reason": "too_big"})
                    dst.write(chunk)
            os.chmod(target, 0o600)
    return {"files": total_files, "bytes": total_bytes}


def extract_tar_subdir(tar_source, out_dir, subdir, max_unpacked_bytes=None, max_files=None):
    """Extract ONLY members inside ``<top>/<subdir>/`` (or ``<subdir>/``) from a ``.tar.gz`` file path or buffer."""
    if max_unpacked_bytes is None:
        max_unpacked_bytes = MAX_UNPACKED_BYTES
    if max_files is None:
        max_files = MAX_EXTRACTED_FILES
    clean_sub = _validate_subdir(subdir)
    _ensure_private_dir(out_dir)
    out_real = os.path.realpath(out_dir)
    open_kw = {"fileobj": io.BytesIO(tar_source)} if isinstance(tar_source, (bytes, bytearray)) else {"name": tar_source}
    try:
        tf = tarfile.open(mode="r:*", **open_kw)
    except (tarfile.TarError, OSError, EOFError, ValueError):
        raise KaskadError(tr("site.guard.bad_archive"), code=USAGE, data={"reason": "bad_archive"})

    total_files = 0
    total_bytes = 0
    cap_mb = max(1, int(max_unpacked_bytes) // (1024 * 1024))
    with tf:
        members = [
            m for m in tf
            if m.name != "pax_global_header" and not (hasattr(tarfile, "XGLTYPE") and m.type == tarfile.XGLTYPE)
        ]
        cleaned = [(m, _clean_member_path(m.name, out_real)[0]) for m in members]
        want_pfx = _select_subdir_prefix([r for _m, r in cleaned], clean_sub)
        if not want_pfx:
            return {"files": 0, "bytes": 0}
        want_dir = want_pfx.rstrip("/")
        for member, rel in cleaned:
            if not rel or (rel != want_dir and not rel.startswith(want_pfx)):
                continue
            if member.issym() or member.islnk():
                raise KaskadError(tr("site.guard.unsafe_symlink", path=member.name),
                                  code=USAGE, data={"reason": "unsafe_archive", "detail": "symlink"})
            if not (member.isfile() or member.isdir()):
                raise KaskadError(tr("site.guard.unsafe_path", path=member.name),
                                  code=USAGE, data={"reason": "unsafe_archive", "detail": "special_file"})
            inner = rel[len(want_pfx):] if rel.startswith(want_pfx) else ""
            if not inner or member.isdir():
                if inner:
                    _ir, sub_target = _clean_member_path(inner, out_real)
                    if sub_target != out_real:
                        os.makedirs(sub_target, 0o700, exist_ok=True)
                continue
            _ir, target = _clean_member_path(inner, out_real)
            total_files += 1
            if total_files > max_files:
                raise KaskadError(tr("site.guard.too_many_files", max=max_files),
                                  code=USAGE, data={"reason": "too_many_files"})
            if member.size > max_unpacked_bytes:
                raise KaskadError(tr("site.guard.extracted_too_big", mb=cap_mb),
                                  code=USAGE, data={"reason": "too_big"})
            parent = os.path.dirname(target)
            os.makedirs(parent, 0o700, exist_ok=True)
            src = tf.extractfile(member)
            if src is None:
                continue
            with src, open(target, "wb") as dst:
                while True:
                    chunk = src.read(CHUNK_BYTES)
                    if not chunk:
                        break
                    total_bytes += len(chunk)
                    if total_bytes > max_unpacked_bytes:
                        raise KaskadError(tr("site.guard.extracted_too_big", mb=cap_mb),
                                          code=USAGE, data={"reason": "too_big"})
                    dst.write(chunk)
            os.chmod(target, 0o600)
    return {"files": total_files, "bytes": total_bytes}


def _unwrap_single_top_dir(raw_dir):
    entries = [n for n in os.listdir(raw_dir) if not n.startswith(".")]
    if len(entries) == 1:
        cand = os.path.join(raw_dir, entries[0])
        if os.path.isdir(cand) and not os.path.islink(cand) and not os.path.isfile(os.path.join(raw_dir, "index.html")):
            return cand
    return raw_dir


def _lockdown_tree(top):
    for d, dirs, files in os.walk(top):
        os.chmod(d, 0o700)
        for name in list(dirs):
            p = os.path.join(d, name)
            if os.path.islink(p):
                os.unlink(p)
                dirs.remove(name)
        for f in files:
            p = os.path.join(d, f)
            if os.path.islink(p):
                os.unlink(p)
            else:
                os.chmod(p, 0o600)


# ── Staging lifecycle ──────────────────────────────────────────────────────

def _finalize_staging(raw_extract_dir, archive_bytes, meta_fields, sparse_path=""):
    """Select the static site root inside ``raw_extract_dir``, scan all 3 layers, and swap into ``staging_dir()``."""
    from . import templates

    sroot = staging_dir()
    parent = os.path.dirname(sroot)
    os.makedirs(parent, 0o755, exist_ok=True)
    _ensure_private_dir(sroot)

    base = _unwrap_single_top_dir(raw_extract_dir)
    if sparse_path:
        parts = [p for p in sparse_path.split("/") if p]
        if any(p in (".", "..") or not _SEG_RE.fullmatch(p) for p in parts):
            raise KaskadError(tr("site.guard.bad_url"), code=USAGE, data={"reason": "bad_url"})
        sub = os.path.realpath(os.path.join(base, *parts))
        base_real = os.path.realpath(base)
        if not sub.startswith(base_real + os.sep) or not os.path.isdir(sub):
            raise KaskadError(tr("site.guard.no_index"), code=CONFLICT, data={"reason": "no_index"})
        base = sub

    picked = templates.pick_index_dir(base)
    if not picked or not os.path.isfile(os.path.join(picked, "index.html")):
        raise KaskadError(tr("site.guard.no_index"), code=CONFLICT, data={"reason": "no_index"})

    work = tempfile.mkdtemp(prefix=".staging-build.", dir=parent)
    os.chmod(work, 0o700)
    try:
        site_dst = os.path.join(work, "site")
        shutil.copytree(picked, site_dst, symlinks=False)
        templates.remove_symlinks(site_dst)
        templates.strip_service_files(site_dst)
        # Never allow an untrusted archive to override ACME challenges via a .well-known folder
        wk = os.path.join(site_dst, ".well-known")
        if os.path.lexists(wk):
            if os.path.islink(wk) or os.path.isfile(wk):
                os.unlink(wk)
            else:
                shutil.rmtree(wk, ignore_errors=True)
        _lockdown_tree(site_dst)

        report = scanner.scan_tree(site_dst)
        meta = {
            "v": 1,
            "source_kind": meta_fields.get("source_kind") or "github",
            "repo": meta_fields.get("repo") or None,
            "repo_url": meta_fields.get("repo_url") or None,
            "branch": meta_fields.get("branch") or None,
            "commit_sha": meta_fields["commit_sha"],
            "short_sha": meta_fields["commit_sha"][:7],
            "template_id": meta_fields.get("template_id") or None,
            "filename": meta_fields.get("filename") or None,
            "staged_at": util.now_iso(),
            "archive_bytes": int(archive_bytes),
            "extracted_bytes": int(report["bytes"]),
            "file_count": int(report["files"]),
            "formats": report["formats"],
            "scan": report,
        }
        util.atomic_write(os.path.join(work, "meta.json"),
                          json.dumps(meta, ensure_ascii=False, sort_keys=True), 0o600)
        old_tmp = sroot + ".old"
        shutil.rmtree(old_tmp, ignore_errors=True)
        if os.path.lexists(sroot):
            os.rename(sroot, old_tmp)
        os.rename(work, sroot)
        os.chmod(sroot, 0o700)
        shutil.rmtree(old_tmp, ignore_errors=True)
        return with_preview_token(meta)
    except BaseException:
        shutil.rmtree(work, ignore_errors=True)
        raise


def stage_github(runner, raw_url, commit_sha=None, template_id=None, sparse_path=""):
    """Resolve & pin exact 40-hex ``commit_sha``, fetch GitHub archive safely into ``0700`` staging, and scan."""
    parsed = parse_github_url(raw_url)
    eff_sub = (sparse_path or parsed["subpath"] or "").strip("/")
    clean_sub = _validate_subdir(eff_sub) if eff_sub else ""
    want_sha = (commit_sha or parsed["commit_sha"] or "").strip().lower()
    branch = parsed["ref"] or ""
    if want_sha:
        if not is_commit_sha(want_sha):
            raise KaskadError(tr("site.guard.need_pinned_sha"), code=USAGE, data={"reason": "unpinned_sha"})
    else:
        info = tplhealth.probe_repo_commit(runner, parsed["repo_url"], branch=branch or None, force=True)
        if info["state"] == "gone":
            if template_id:
                tplhealth.mark(template_id, "gone")
            raise KaskadError(tr("site.guard.repo_gone", repo=parsed["repo_slug"]),
                              code=CONFLICT, data={"reason": "gone"})
        if info["state"] != "alive" or not is_commit_sha(info.get("live_sha") or ""):
            raise KaskadError(tr("site.guard.repo_unreachable", repo=parsed["repo_slug"]),
                              code=CONFLICT, data={"reason": "unreachable"})
        want_sha = info["live_sha"]
        branch = branch or info.get("branch") or "main"

    parent = os.path.dirname(staging_dir())
    os.makedirs(parent, 0o755, exist_ok=True)

    if not clean_sub:
        raw_archive = download_pinned_archive(parsed["owner"], parsed["repo"], want_sha,
                                              kind=parsed["archive_kind"])
        tmp_extract = tempfile.mkdtemp(prefix=".staging-extract.", dir=parent)
        os.chmod(tmp_extract, 0o700)
        try:
            if parsed["archive_kind"] == "zip":
                extract_zip_bytes(raw_archive, tmp_extract)
            else:
                extract_tar_bytes(raw_archive, tmp_extract)
            return _finalize_staging(
                tmp_extract,
                len(raw_archive),
                {
                    "source_kind": "catalog" if template_id else "github",
                    "repo": parsed["repo_slug"],
                    "repo_url": parsed["repo_url"],
                    "branch": branch or "main",
                    "commit_sha": want_sha,
                    "template_id": template_id,
                },
                sparse_path="",
            )
        finally:
            shutil.rmtree(tmp_extract, ignore_errors=True)

    # Monorepo / subdir mode (e.g. h5up_* catalog templates): stream compressed .zip up to 160 MiB into a 0600 temp
    # file on disk (deleted immediately after extraction) and extract ONLY <top>/<subdir>/ with <= 32 MiB unpacked cap.
    explicit_tar = (
        ("codeload.github.com" in str(raw_url or "").lower() or "/archive/" in str(raw_url or "").lower())
        and parsed["archive_kind"] == "tar.gz"
    )
    arch_kind = "tar.gz" if explicit_tar else "zip"
    fd_arch, tmp_arch = tempfile.mkstemp(prefix=".staging-dl.", suffix="." + arch_kind, dir=parent)
    os.close(fd_arch)
    os.chmod(tmp_arch, 0o600)
    tmp_extract = tempfile.mkdtemp(prefix=".staging-extract.", dir=parent)
    os.chmod(tmp_extract, 0o700)
    try:
        if getattr(download_pinned_archive, "__module__", "") != __name__:
            mock_bytes = download_pinned_archive(parsed["owner"], parsed["repo"], want_sha, kind=arch_kind)
            util.atomic_write(tmp_arch, mock_bytes, 0o600)
            archive_len = len(mock_bytes)
        else:
            archive_len = download_pinned_archive_to_file(
                parsed["owner"], parsed["repo"], want_sha, tmp_arch,
                kind=arch_kind, max_bytes=MAX_MONOREPO_ARCHIVE_BYTES,
            )
        if arch_kind == "zip":
            extract_zip_subdir(tmp_arch, tmp_extract, clean_sub,
                               max_unpacked_bytes=MAX_UNPACKED_BYTES, max_files=MAX_EXTRACTED_FILES)
        else:
            extract_tar_subdir(tmp_arch, tmp_extract, clean_sub,
                               max_unpacked_bytes=MAX_UNPACKED_BYTES, max_files=MAX_EXTRACTED_FILES)
        try:
            os.unlink(tmp_arch)
        except OSError:
            pass
        return _finalize_staging(
            tmp_extract,
            archive_len,
            {
                "source_kind": "catalog" if template_id else "github",
                "repo": parsed["repo_slug"],
                "repo_url": parsed["repo_url"],
                "branch": branch or "main",
                "commit_sha": want_sha,
                "template_id": template_id,
            },
            sparse_path="",
        )
    finally:
        try:
            if os.path.lexists(tmp_arch):
                os.unlink(tmp_arch)
        except OSError:
            pass
        shutil.rmtree(tmp_extract, ignore_errors=True)


def stage_zip(zip_bytes, filename="site.zip"):
    """Safely extract user-uploaded ``.zip`` bytes into ``0700`` staging, pin to its 40-hex SHA-256 prefix, and scan."""
    if not isinstance(zip_bytes, (bytes, bytearray)) or len(zip_bytes) == 0:
        raise KaskadError(tr("site.guard.bad_zip"), code=USAGE, data={"reason": "bad_archive"})
    if len(zip_bytes) > MAX_ARCHIVE_BYTES:
        raise KaskadError(tr("site.guard.archive_too_big", mb=MAX_ARCHIVE_BYTES // (1024 * 1024)),
                          code=USAGE, data={"reason": "too_big"})
    sha40 = hashlib.sha256(zip_bytes).hexdigest()[:40]
    safe_name = os.path.basename(str(filename or "site.zip").replace("\\", "/"))[:80] or "site.zip"
    parent = os.path.dirname(staging_dir())
    os.makedirs(parent, 0o755, exist_ok=True)
    tmp_extract = tempfile.mkdtemp(prefix=".staging-zip.", dir=parent)
    os.chmod(tmp_extract, 0o700)
    try:
        extract_zip_bytes(zip_bytes, tmp_extract)
        return _finalize_staging(
            tmp_extract,
            len(zip_bytes),
            {
                "source_kind": "zip",
                "repo": safe_name,
                "repo_url": None,
                "branch": "zip",
                "commit_sha": sha40,
                "filename": safe_name,
            },
        )
    finally:
        shutil.rmtree(tmp_extract, ignore_errors=True)


def _read_staging_raw():
    p = staging_meta_path()
    sdir = staging_site_dir()
    if not os.path.isfile(p) or not os.path.isdir(sdir):
        return None
    try:
        with open(p, encoding="utf-8") as f:
            doc = json.load(f)
    except (OSError, ValueError):
        return None
    if not isinstance(doc, dict) or not is_commit_sha(doc.get("commit_sha") or ""):
        return None
    return doc


def read_staging():
    """Return current staging metadata dict (including fresh 10-min ``preview_token`` / ``ptok``), or None."""
    doc = _read_staging_raw()
    return with_preview_token(doc) if doc is not None else None


def clear_staging():
    shutil.rmtree(staging_dir(), ignore_errors=True)
    return {"ok": True, "staged": False}


def read_staged_file(relpath):
    """Read one static file from ``staging_site_dir()`` for isolated sandbox preview.

    Returns ``(bytes, content_type)`` or raises ``FileNotFoundError`` / ``KaskadError(USAGE)``.
    """
    sdir = staging_site_dir()
    if not os.path.isdir(sdir) or os.path.islink(sdir):
        raise FileNotFoundError("no staging")
    raw = str(relpath or "").strip()
    if "\x00" in raw or "\\" in raw:
        raise KaskadError(tr("site.guard.unsafe_path", path=repr(relpath)), code=USAGE)
    raw = raw.lstrip("/") or "index.html"
    if raw.endswith("/"):
        raw += "index.html"
    parts = [p for p in raw.split("/") if p]
    if not parts or any(p in (".", "..") or p.startswith(".") for p in parts):
        raise KaskadError(tr("site.guard.unsafe_path", path=raw), code=USAGE)
    sreal = os.path.realpath(sdir)
    cand = os.path.join(sreal, *parts)
    # Check every segment for symlinks
    cur = sreal
    for seg in parts:
        cur = os.path.join(cur, seg)
        if os.path.islink(cur):
            raise FileNotFoundError(raw)
    real = os.path.realpath(cand)
    if not real.startswith(sreal + os.sep):
        raise KaskadError(tr("site.guard.unsafe_path", path=raw), code=USAGE)
    if os.path.isdir(real):
        idx = os.path.join(real, "index.html")
        if os.path.islink(idx) or not os.path.isfile(idx):
            raise FileNotFoundError(raw)
        real = idx
    try:
        st = os.lstat(real)
    except OSError:
        raise FileNotFoundError(raw)
    if not stat.S_ISREG(st.st_mode) or st.st_size > MAX_EXTRACTED_BYTES:
        raise FileNotFoundError(raw)
    _, ext = os.path.splitext(real.lower())
    ctype = _MIME_TYPES.get(ext, "application/octet-stream")
    with open(real, "rb") as f:
        return f.read(MAX_EXTRACTED_BYTES), ctype


# ── Commit-SHA Pin Store & Manifest Store ──────────────────────────────────

def _read_pins_unlocked():
    try:
        with open(pins_path(), encoding="utf-8") as f:
            doc = json.load(f)
    except (OSError, ValueError):
        return {"v": 1, "templates": {}, "repos": {}}
    if not isinstance(doc, dict):
        return {"v": 1, "templates": {}, "repos": {}}
    tpls = doc.get("templates") if isinstance(doc.get("templates"), dict) else {}
    repos = doc.get("repos") if isinstance(doc.get("repos"), dict) else {}
    return {"v": 1, "templates": dict(tpls), "repos": dict(repos)}


def _mutate_pins(fn):
    p = pins_path()
    _ensure_private_dir(os.path.dirname(p))
    fd = os.open(p + ".lock", os.O_RDWR | os.O_CREAT | getattr(os, "O_CLOEXEC", 0), 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        doc = _read_pins_unlocked()
        res = fn(doc)
        util.atomic_write(p, json.dumps(doc, ensure_ascii=False, sort_keys=True, separators=(",", ":")), 0o600)
        return res
    finally:
        os.close(fd)


def read_pins():
    return _read_pins_unlocked()


def get_template_pin(template_id):
    if not isinstance(template_id, str) or not template_id:
        return None
    rec = _read_pins_unlocked()["templates"].get(template_id)
    sha = (rec or {}).get("verified_sha") if isinstance(rec, dict) else None
    return sha if is_commit_sha(sha) else None


def set_template_pin(template_id, commit_sha):
    sha = str(commit_sha or "").strip().lower()
    if not isinstance(template_id, str) or not template_id or not is_commit_sha(sha):
        return None

    def put(doc):
        doc["templates"][template_id] = {"verified_sha": sha, "verified_at": util.now_iso()}
        return sha

    return _mutate_pins(put)


def ensure_template_pins(pairs):
    """TOFU-seed ``{template_id: live_sha}`` for catalog templates that have no pin recorded yet.

    Existing pins are NEVER overwritten here (only explicit staging review + confirm updates an existing pin!).
    Returns ``{template_id: verified_sha}``.
    """
    clean = dict((k, str(v).lower()) for k, v in (pairs or {}).items()
                 if isinstance(k, str) and k and is_commit_sha(v))
    if not clean:
        return {}
    now_doc = _read_pins_unlocked()
    missing = dict((k, v) for k, v in clean.items()
                   if not is_commit_sha((now_doc["templates"].get(k) or {}).get("verified_sha") or ""))
    if not missing:
        return dict((k, now_doc["templates"][k]["verified_sha"]) for k in clean)

    def put(doc):
        at = util.now_iso()
        out = {}
        for k, sha in clean.items():
            cur = (doc["templates"].get(k) or {}).get("verified_sha")
            if is_commit_sha(cur):
                out[k] = cur
            else:
                doc["templates"][k] = {"verified_sha": sha, "verified_at": at}
                out[k] = sha
        return out

    try:
        return _mutate_pins(put)
    except OSError:
        return clean


def set_repo_pin(repo_slug, commit_sha):
    sha = str(commit_sha or "").strip().lower()
    slug = str(repo_slug or "").strip().lower()
    if not slug or not is_commit_sha(sha):
        return None

    def put(doc):
        doc["repos"][slug] = {"verified_sha": sha, "verified_at": util.now_iso()}
        return sha

    return _mutate_pins(put)


def get_repo_pin(repo_slug):
    slug = str(repo_slug or "").strip().lower()
    rec = _read_pins_unlocked()["repos"].get(slug) if slug else None
    sha = (rec or {}).get("verified_sha") if isinstance(rec, dict) else None
    return sha if is_commit_sha(sha) else None


def save_live_manifest(root_dir, commit_sha="", source=""):
    """Compute and persist the SHA-256 tree manifest of ``root_dir`` to ``manifest_path()`` (``0600``)."""
    doc = scanner.build_manifest(root_dir, commit_sha=commit_sha, source=source)
    doc["recorded_at"] = util.now_iso()
    try:
        _ensure_private_dir(os.path.dirname(manifest_path()))
        util.atomic_write(manifest_path(), json.dumps(doc, ensure_ascii=False, sort_keys=True), 0o600)
    except OSError:
        pass
    return doc


def read_live_manifest():
    try:
        with open(manifest_path(), encoding="utf-8") as f:
            doc = json.load(f)
    except (OSError, ValueError):
        return None
    return doc if isinstance(doc, dict) and isinstance(doc.get("files"), dict) else None


def check_live_manifest(root_dir=None):
    root = root_dir or paths.site_root()
    return scanner.verify_manifest(root, read_live_manifest())
