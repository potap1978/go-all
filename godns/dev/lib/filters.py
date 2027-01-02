#!/usr/bin/env python3
# goDNS — Copyright (c) 2026 potap1978. All rights reserved.
"""
goDNS — DNS filter list manager, compiler, and domain attribution engine.

Responsibilities:
  - Manage filter list sources metadata in sources.json (5 curated presets,
    all disabled by default, plus arbitrary user-added HTTPS list URLs).
  - Validate downloaded list payloads (rejecting empty responses and HTML
    captive-portal / 404 pages with 'html_response' so broken responses never
    overwrite cached lists or enter compiled tables).
  - Parse and normalize AdGuard DNS rules, /etc/hosts sinkhole entries,
    wildcard rules, plain domain lists, and punycode/IDN hostnames at high
    throughput (300k+ lines in <0.5s using stdlib only).
  - Apply precedence (allow overrides block; $important block overrides
    non-important allow; $important allow overrides $important block) and
    parent/child suffix deduplication.
  - Atomically write allow_suffix.txt, allow_exact.txt, block_suffix.txt,
    block_exact.txt, and meta.json into GODNS_FILTERS_VAR (0640).
  - Test domain verdicts and attribute matching rules back to custom.rules
    and enabled cached source lists.

Python 3.8+ stdlib only. All diagnostic output goes to stderr; stdout carries
only machine-readable results.
"""

import datetime
import fcntl
import functools
import hashlib
import json
import os
import re
import sys
import tempfile
from urllib.parse import urlsplit

MAX_LIST_BYTES = 26214400  # 25 MiB hard ceiling (matches curl max-filesize)
MAX_CUSTOM_BYTES = 5242880  # 5 MiB ceiling for custom.rules

# Curated built-in presets — ALL disabled by default per project contract.
CURATED_PRESETS = [
    {
        "id": "adguard-dns",
        "name": "AdGuard DNS Filter",
        "url": "https://adguardteam.github.io/HostlistsRegistry/assets/filter_1.txt",
    },
    {
        "id": "oisd-small",
        "name": "OISD Blocklist Small",
        "url": "https://small.oisd.nl/domainswild2",
    },
    {
        "id": "oisd-big",
        "name": "OISD Blocklist Big",
        "url": "https://big.oisd.nl/domainswild2",
    },
    {
        "id": "stevenblack",
        "name": "StevenBlack Unified Hosts",
        "url": "https://raw.githubusercontent.com/StevenBlack/hosts/master/hosts",
    },
    {
        "id": "hagezi-pro",
        "name": "HaGeZi Multi PRO",
        "url": "https://raw.githubusercontent.com/hagezi/dns-blocklists/main/adblock/pro.txt",
    },
]
PRESET_IDS = {p["id"] for p in CURATED_PRESETS}
PRESET_MAP = {p["id"]: p for p in CURATED_PRESETS}

_SOURCE_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,47}$")

# Strict DNS hostname after lowercasing & IDNA punycode conversion:
#   - 1..253 chars total
#   - >= 2 labels separated by '.'
#   - each label 1..63 chars of [a-z0-9_-], not starting or ending with '-'
_HOST_RE = re.compile(
    r"^(?=.{1,253}$)"
    r"[a-z0-9_](?:[a-z0-9_-]{0,61}[a-z0-9_])?"
    r"(?:\.[a-z0-9_](?:[a-z0-9_-]{0,61}[a-z0-9_])?)+$"
)
# Zero-backtracking character-class matcher used by the ASCII fast-path.
_HOST_CHARS_RE = re.compile(r"[a-z0-9._-]+\Z")
# Single-pass lowercase ASCII host matcher (start [a-z0-9_], non-numeric TLD starting [a-z_]).
_FAST_LOWER_HOST_RE = re.compile(r"[a-z0-9_][a-z0-9._-]*\.[a-z_][a-z0-9_-]*\Z")
_FAST_LOWER_HOST_MATCH = _FAST_LOWER_HOST_RE.match

_RES_EMPTY = ("empty", ())
_RES_UNSUP = ("unsupported", ())
_RES_INVALID = ("invalid", ())

# Valid host for HTTPS source URLs (DNS domain or literal IPv4/IPv6).
_URL_HOST_RE = re.compile(
    r"^(?=.{1,253}$)[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
    r"(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+$"
)

_SINKHOLE_IPS = frozenset({
    "0.0.0.0",
    "127.0.0.1",
    "::",
    "::1",
    "0:0:0:0:0:0:0:0",
    "0:0:0:0:0:0:0:1",
})

_IGNORED_HOSTS = frozenset({
    "localhost",
    "localhost.localdomain",
    "local",
    "broadcasthost",
    "0.0.0.0",
    "127.0.0.1",
    "::",
    "::1",
})

_HTML_PREFIXES = (
    "<!doctype",
    "<html",
    "<head",
    "<body",
    "<title",
    "<meta",
    "<?xml",
    "<!--",
)

_COSMETIC_MARKERS = ("##", "#@#", "#?#", "#$#", "#%#")

_INLINE_COMMENT_RE = re.compile(r"[ \t]+#")


class FilterError(Exception):
    """Structured operational error carrying a short machine code."""

    def __init__(self, code, message=""):
        super().__init__(message or code)
        self.code = code
        self.message = message or code


def _err(msg):
    sys.stderr.write("filters.py: %s\n" % msg)


def _utc_now():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _paths():
    etc_root = os.environ.get("GODNS_ETC") or "/etc/godns"
    filters_etc = os.environ.get("GODNS_FILTERS_ETC") or os.path.join(etc_root, "filters")
    sources = os.environ.get("GODNS_FILTERS_SOURCES") or os.path.join(filters_etc, "sources.json")
    lists_dir = os.environ.get("GODNS_FILTERS_LISTS_DIR") or os.path.join(filters_etc, "lists")
    custom = os.environ.get("GODNS_FILTERS_CUSTOM") or os.path.join(filters_etc, "custom.rules")
    var_dir = os.environ.get("GODNS_FILTERS_VAR") or os.path.join(
        os.environ.get("GODNS_STATS_DIR") or "/var/lib/godns", "filters"
    )
    return {
        "etc": filters_etc,
        "sources": sources,
        "lists_dir": lists_dir,
        "custom": custom,
        "var": var_dir,
    }


class _FileLock:
    """Exclusive flock on a dedicated sidecar lockfile (never replaced)."""

    def __init__(self, target_path):
        self.lock_path = target_path + ".lock"
        self.fd = None

    def __enter__(self):
        parent = os.path.dirname(self.lock_path) or "."
        os.makedirs(parent, exist_ok=True)
        self.fd = os.open(self.lock_path, os.O_CREAT | os.O_WRONLY, 0o600)
        fcntl.flock(self.fd, fcntl.LOCK_EX)
        return self

    def __exit__(self, exc_type, exc, tb):
        if self.fd is not None:
            try:
                fcntl.flock(self.fd, fcntl.LOCK_UN)
            finally:
                os.close(self.fd)
                self.fd = None


def _atomic_write_bytes(path, data, mode):
    parent = os.path.dirname(path) or "."
    os.makedirs(parent, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".tmp.", dir=parent)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _atomic_write_json(path, obj, mode=0o600):
    payload = (json.dumps(obj, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    _atomic_write_bytes(path, payload, mode)


def _validate_source_id(src_id):
    if not src_id or not _SOURCE_ID_RE.fullmatch(src_id):
        raise FilterError("invalid_id", "Invalid source id: %r" % (src_id,))
    return src_id


def _list_raw_path(lists_dir, src_id):
    _validate_source_id(src_id)
    return os.path.join(lists_dir, src_id + ".raw")


def _parse_bool(val):
    v = str(val).strip().lower()
    if v in ("yes", "true", "1", "on"):
        return True
    if v in ("no", "false", "0", "off"):
        return False
    raise FilterError("invalid_bool", "Expected yes/no, got %r" % (val,))


def _sanitize_name(name):
    cleaned = re.sub(r"[\x00-\x1f\x7f]+", " ", str(name or "")).strip()
    cleaned = re.sub(r"\s+", " ", cleaned)
    if not cleaned:
        raise FilterError("empty_name", "Filter source name cannot be empty")
    return cleaned[:80]


def _validate_https_url(raw_url):
    url = str(raw_url or "").strip()
    if not url:
        raise FilterError("empty_url", "Filter URL is empty")
    if len(url) > 1024:
        raise FilterError("invalid_url", "Filter URL exceeds 1024 characters")
    if any(ord(c) <= 0x20 or ord(c) == 0x7F for c in url):
        raise FilterError("invalid_url", "Filter URL contains whitespace or control characters")
    try:
        parts = urlsplit(url)
    except Exception as exc:
        raise FilterError("invalid_url", "Malformed URL: %s" % exc)
    if parts.scheme.lower() != "https":
        raise FilterError("invalid_scheme", "Only https:// filter URLs are permitted")
    if parts.username is not None or parts.password is not None or "@" in (parts.netloc or ""):
        raise FilterError("url_userinfo_forbidden", "Credentials in filter URL are forbidden")
    host = (parts.hostname or "").strip().lower().rstrip(".")
    if not host:
        raise FilterError("invalid_url", "Filter URL has no hostname")
    try:
        if not host.isascii():
            host = host.encode("idna").decode("ascii").lower()
    except UnicodeError:
        raise FilterError("invalid_url", "Invalid IDN hostname in filter URL")
    if not _URL_HOST_RE.fullmatch(host):
        raise FilterError("invalid_url", "Filter URL hostname is not a valid DNS domain")
    try:
        if parts.port is not None and not (1 <= int(parts.port) <= 65535):
            raise FilterError("invalid_url", "Invalid port in filter URL")
    except ValueError:
        raise FilterError("invalid_url", "Invalid port in filter URL")
    return url


_CYR_MAP = {
    "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "yo",
    "ж": "zh", "з": "z", "и": "i", "й": "y", "к": "k", "л": "l", "м": "m",
    "н": "n", "о": "o", "п": "p", "р": "r", "с": "s", "т": "t", "у": "u",
    "ф": "f", "х": "kh", "ц": "ts", "ч": "ch", "ш": "sh", "щ": "shch",
    "ъ": "", "ы": "y", "ь": "", "э": "e", "ю": "yu", "я": "ya",
}


def _make_source_id(name, existing_ids):
    buf = []
    for ch in name.lower():
        if "a" <= ch <= "z" or "0" <= ch <= "9":
            buf.append(ch)
        elif ch in _CYR_MAP:
            buf.append(_CYR_MAP[ch])
        else:
            buf.append("-")
    slug = re.sub(r"-+", "-", "".join(buf)).strip("-")[:32].strip("-")
    if not slug:
        slug = hashlib.sha256(name.encode("utf-8")).hexdigest()[:8]
    base = "custom-" + slug
    cand = base
    seq = 2
    while cand in existing_ids:
        suffix = "-%d" % seq
        cand = base[: 48 - len(suffix)].rstrip("-") + suffix
        seq += 1
    return cand


# ═══════════════════════════════════════════════════════════════════════
# Sources state (sources.json)
# ═══════════════════════════════════════════════════════════════════════

def _default_source_record(preset_def):
    return {
        "id": preset_def["id"],
        "name": preset_def["name"],
        "url": preset_def["url"],
        "preset": True,
        "enabled": False,
        "rules_count": 0,
        "skipped_unsupported": 0,
        "last_sync": "",
        "last_status": "never",
        "last_error": "",
    }


def _normalize_sources_doc(raw_doc):
    existing_by_id = {}
    custom_list = []
    if isinstance(raw_doc, dict) and isinstance(raw_doc.get("sources"), list):
        for item in raw_doc["sources"]:
            if not isinstance(item, dict):
                continue
            sid = str(item.get("id") or "").strip()
            if not _SOURCE_ID_RE.fullmatch(sid):
                continue
            existing_by_id[sid] = item
            if sid not in PRESET_IDS:
                custom_list.append(item)

    merged = []
    # Built-in presets always appear first in canonical order.
    for p in CURATED_PRESETS:
        sid = p["id"]
        prev = existing_by_id.get(sid)
        rec = _default_source_record(p)
        if prev:
            rec["enabled"] = bool(prev.get("enabled", False))
            rec["rules_count"] = max(0, int(prev.get("rules_count", 0) or 0))
            rec["skipped_unsupported"] = max(0, int(prev.get("skipped_unsupported", 0) or 0))
            rec["last_sync"] = str(prev.get("last_sync") or "")
            status = str(prev.get("last_status") or "never")
            rec["last_status"] = status if status in ("never", "ok", "error") else "never"
            rec["last_error"] = str(prev.get("last_error") or "")
        merged.append(rec)

    seen_ids = set(PRESET_IDS)
    for item in custom_list:
        sid = str(item.get("id") or "").strip()
        if sid in seen_ids:
            continue
        url = str(item.get("url") or "").strip()
        try:
            _validate_https_url(url)
        except FilterError:
            continue
        try:
            name = _sanitize_name(item.get("name") or sid)
        except FilterError:
            name = sid
        seen_ids.add(sid)
        status = str(item.get("last_status") or "never")
        merged.append({
            "id": sid,
            "name": name,
            "url": url,
            "preset": False,
            "enabled": bool(item.get("enabled", False)),
            "rules_count": max(0, int(item.get("rules_count", 0) or 0)),
            "skipped_unsupported": max(0, int(item.get("skipped_unsupported", 0) or 0)),
            "last_sync": str(item.get("last_sync") or ""),
            "last_status": status if status in ("never", "ok", "error") else "never",
            "last_error": str(item.get("last_error") or ""),
        })

    return {"version": 1, "sources": merged}


def _load_sources_unlocked(sources_path):
    raw = None
    if os.path.isfile(sources_path):
        try:
            with open(sources_path, "r", encoding="utf-8", errors="replace") as fh:
                raw = json.load(fh)
        except Exception:
            raw = None
    return _normalize_sources_doc(raw)


# ═══════════════════════════════════════════════════════════════════════
# Domain normalization & AdGuard / hosts / domain rule parser
# ═══════════════════════════════════════════════════════════════════════

_HOST_CHARS_MATCH = _HOST_CHARS_RE.match


@functools.lru_cache(maxsize=4096)
def _idna_to_ascii(d):
    try:
        return d.encode("idna").decode("ascii").lower()
    except UnicodeError:
        return None


def _normalize_domain_stripped(d):
    """Fast-path domain normalizer for an already-stripped non-empty token."""
    # Ultra-fast path: already lowercase ASCII, <= 63 chars, standard non-numeric TLD, no trailing dot.
    if (
        len(d) <= 63
        and _FAST_LOWER_HOST_MATCH(d) is not None
        and d[-1] != "-"
        and ".." not in d
        and "-." not in d
        and ".-" not in d
        and d != "localhost.localdomain"
        and (d[0] != "i" or not d.startswith("ip6-"))
        and (d[-1] != "t" or not d.endswith(".localhost"))
    ):
        return d

    if d[-1] == ".":
        d = d[:-1]
        if not d:
            return None
    if len(d) > 253 or "." not in d:
        return None

    if d.isascii():
        d = d.lower()
    else:
        d = _idna_to_ascii(d.lower())
        if not d or len(d) > 253 or "." not in d:
            return None

    # Validate host syntax in O(n) with zero regex backtracking.
    # Equivalent to _HOST_RE.fullmatch(d):
    #   - every char in [a-z0-9._-]
    #   - no empty labels (no leading/trailing '.' or '..')
    #   - no label starts or ends with '-'
    #   - each label <= 63 chars (only possible to exceed if len(d) > 63)
    if (
        d[0] in ".-"
        or d[-1] in ".-"
        or ".." in d
        or "-." in d
        or ".-" in d
        or _HOST_CHARS_MATCH(d) is None
    ):
        return None
    if len(d) > 63:
        for lbl in d.split("."):
            if len(lbl) > 63:
                return None

    if (
        d in _IGNORED_HOSTS
        or (d[0] == "i" and d.startswith("ip6-"))
        or (d[-1] == "t" and d.endswith(".localhost"))
    ):
        return None

    # ICANN / RFC 3696: valid DNS TLDs are never purely numeric. Checking the
    # final label rejects all dotted-decimal IPv4 literals (1.2.3.4, 127.1,
    # 999.999.999.999) in O(1) without invoking ipaddress on 300k tokens.
    if d[d.rfind(".") + 1 :].isdigit():
        return None

    return d


def normalize_domain(raw_token):
    """Normalize and validate a DNS hostname.

    Lowercases, strips a single trailing FQDN dot, converts non-ASCII IDN
    labels via IDNA punycode, rejects IPv4/IPv6 literals, localhost/loopback
    aliases, single-label names, and any non-DNS characters.
    Returns normalized ASCII hostname or None if invalid/ignored.
    """
    if not raw_token:
        return None
    d = raw_token.strip()
    if not d:
        return None
    return _normalize_domain_stripped(d)


def detect_html_payload(text):
    """Raise FilterError('html_response') if payload looks like HTML/XML."""
    if not text:
        return
    head = text[:4096].lstrip("\ufeff \t\r\n").lower()
    if head.startswith(_HTML_PREFIXES):
        raise FilterError("html_response", "Payload is an HTML/XML page, not a filter list")

    checked = 0
    for raw_line in text.splitlines():
        s = raw_line.strip()
        if not s:
            continue
        if checked == 0:
            s = s.lstrip("\ufeff").strip()
            if not s:
                continue
        if s[0] in ("!", "#"):
            continue
        low = s.lower()
        if low.startswith(_HTML_PREFIXES) or "<html" in low or "<!doctype" in low:
            raise FilterError("html_response", "Payload contains HTML markup")
        checked += 1
        if checked >= 40:
            break


def parse_rule_line(raw_line):
    """Parse one filter line.

    Returns a tuple (status, entries):
      - ('empty', ())             comment, header, or blank line
      - ('unsupported', ())       cosmetic, regex, or unsupported $modifier
      - ('invalid', ())           malformed line or ignored localhost host
      - ('ok', ((kind, domain, is_important), ...))
        where kind is one of:
          'allow_suffix', 'allow_exact', 'block_suffix', 'block_exact'
    """
    s = raw_line.strip()
    if not s:
        return _RES_EMPTY

    c0 = s[0]
    if c0 == "!":
        return _RES_EMPTY

    # Fast-path 1: AdGuard '||domain^' lowercase ASCII rules (dominant in AdGuard/HaGeZi/OISD)
    if c0 == "|":
        if len(s) > 3 and s[1] == "|":
            if s[-1] == "^":
                body = s[2:-1]
                if (
                    len(body) <= 63
                    and _FAST_LOWER_HOST_MATCH(body) is not None
                    and body[-1] != "-"
                    and ".." not in body
                    and "-." not in body
                    and ".-" not in body
                    and body != "localhost.localdomain"
                    and (body[0] != "i" or not body.startswith("ip6-"))
                    and (body[-1] != "t" or not body.endswith(".localhost"))
                ):
                    return ("ok", (("block_suffix", body, False),))
            if "#" not in s and " " not in s and "\t" not in s and "$" not in s:
                body = s[2:-1] if s[-1] == "^" else s[2:]
                if body.startswith("*."):
                    body = body[2:]
                if "/" in body or "*" in body or ":" in body:
                    return _RES_UNSUP
                if not body:
                    return _RES_INVALID
                dom = _normalize_domain_stripped(body)
                if dom is not None:
                    return ("ok", (("block_suffix", dom, False),))
                return _RES_INVALID
    # Fast-path 2: /etc/hosts '0.0.0.0 domain' single-host lines (dominant in StevenBlack/hosts)
    elif c0 == "0" and s.startswith("0.0.0.0 "):
        body = s[8:]
        if (
            len(body) <= 63
            and _FAST_LOWER_HOST_MATCH(body) is not None
            and body[-1] != "-"
            and ".." not in body
            and "-." not in body
            and ".-" not in body
            and body != "localhost.localdomain"
            and (body[0] != "i" or not body.startswith("ip6-"))
            and (body[-1] != "t" or not body.endswith(".localhost"))
        ):
            return ("ok", (("block_exact", body, False),))
        if "#" not in s:
            rest = body.lstrip(" \t")
            if rest and " " not in rest and "\t" not in rest:
                dom = _normalize_domain_stripped(rest)
                if dom is not None:
                    return ("ok", (("block_exact", dom, False),))
                return _RES_EMPTY
    # Fast-path 3: plain lowercase ASCII domain line (e.g. 'ads.example.com')
    elif (
        len(s) <= 63
        and _FAST_LOWER_HOST_MATCH(s) is not None
        and s[-1] != "-"
        and ".." not in s
        and "-." not in s
        and ".-" not in s
        and s != "localhost.localdomain"
        and (c0 != "i" or not s.startswith("ip6-"))
        and (s[-1] != "t" or not s.endswith(".localhost"))
    ):
        return ("ok", (("block_suffix", s, False),))

    if c0 == "\ufeff":
        s = s.lstrip("\ufeff").strip()
        if not s:
            return _RES_EMPTY
        c0 = s[0]
        if c0 == "!":
            return _RES_EMPTY

    if c0 == "[" and s[-1] == "]":
        # [Adblock Plus 2.0] metadata header
        return _RES_EMPTY
    if c0 == "#":
        # Distinguish standard '#' / '### Header' comments from generic
        # AdGuard cosmetic selectors ('#@#...', '#?#...', '##.banner').
        if s.startswith(("#@#", "#?#", "#$#", "#%#")):
            return _RES_UNSUP
        if s.startswith("##") and not s.startswith("###") and len(s) > 2 and not s[2].isspace():
            return _RES_UNSUP
        return _RES_EMPTY

    # Strip trailing inline '# comment' when '#' is preceded by whitespace.
    # Done BEFORE cosmetic marker detection so '/etc/hosts' lines like
    # '0.0.0.0 ads.example.com ## note' are not misclassified as cosmetic.
    if "#" in s:
        m = _INLINE_COMMENT_RE.search(s)
        if m:
            s = s[: m.start()].rstrip()
            if not s:
                return _RES_EMPTY
        # Domain-anchored AdGuard cosmetic rules (e.g. example.com##.banner).
        if "#" in s:
            for marker in _COSMETIC_MARKERS:
                if marker in s:
                    return _RES_UNSUP

    # /etc/hosts format: '<ip> <host1> [host2 ...]'
    if " " in s or "\t" in s:
        parts = s.split()
        if parts[0] in _SINKHOLE_IPS:
            if len(parts) < 2:
                return _RES_INVALID
            out = []
            for tok in parts[1:]:
                dom = _normalize_domain_stripped(tok)
                if dom is not None:
                    out.append(("block_exact", dom, False))
            if out:
                return ("ok", tuple(out))
            return _RES_EMPTY
        return _RES_INVALID

    # Single-token rule: AdGuard DNS, wildcard, or plain domain.
    is_important = False
    if "$" in s:
        s, mod_str = s.split("$", 1)
        if not mod_str:
            return _RES_UNSUP
        mods = [m.strip().lower() for m in mod_str.split(",") if m.strip()]
        if not mods or any(m != "important" for m in mods):
            return _RES_UNSUP
        is_important = True

    is_allow = False
    if s.startswith("@@"):
        is_allow = True
        s = s[2:]

    if not s:
        return _RES_INVALID

    # Regex rule: '/.../'
    if s[0] == "/":
        return _RES_UNSUP

    # AdGuard domain suffix rule: '||example.com^' (or '||*.example.com^')
    if s.startswith("||"):
        body = s[2:]
        if body.endswith("^"):
            body = body[:-1]
        if body.startswith("*."):
            body = body[2:]
        if "/" in body or "*" in body or ":" in body:
            return _RES_UNSUP
        dom = _normalize_domain_stripped(body) if body else None
        if dom is None:
            return _RES_INVALID
        kind = "allow_suffix" if is_allow else "block_suffix"
        return ("ok", ((kind, dom, is_important),))

    # AdGuard exact domain rule: '|example.com^' (or '|example.com|')
    if s.startswith("|"):
        body = s[1:]
        if body.startswith(("http://", "https://", "ws://", "wss://")) or "/" in body:
            return _RES_UNSUP
        if body.endswith("^") or body.endswith("|"):
            body = body[:-1]
        if "*" in body or ":" in body:
            return _RES_UNSUP
        dom = _normalize_domain_stripped(body) if body else None
        if dom is None:
            return _RES_INVALID
        kind = "allow_exact" if is_allow else "block_exact"
        return ("ok", ((kind, dom, is_important),))

    # Wildcard / domain list syntax: '*.example.com', '.example.com', 'example.com'
    body = s
    if body.endswith("^"):
        body = body[:-1]
    if body.startswith("*."):
        body = body[2:]
    elif body.startswith("."):
        body = body[1:]

    if "/" in body or "*" in body or ":" in body:
        return _RES_UNSUP

    dom = _normalize_domain_stripped(body) if body else None
    if dom is None:
        return _RES_INVALID
    kind = "allow_suffix" if is_allow else "block_suffix"
    return ("ok", ((kind, dom, is_important),))


def parse_list_text(text):
    """Validate and parse an entire filter text buffer.

    Returns (rules_list, stats_dict) where rules_list contains
    (kind, domain, is_important) tuples.
    Raises FilterError('html_response') if text is an HTML error page.
    """
    detect_html_payload(text)
    rules = []
    allow_count = 0
    block_count = 0
    skipped_unsupported = 0
    invalid = 0

    for raw_line in text.splitlines():
        status, items = parse_rule_line(raw_line)
        if status == "ok":
            for item in items:
                rules.append(item)
                if item[0].startswith("allow_"):
                    allow_count += 1
                else:
                    block_count += 1
        elif status == "unsupported":
            skipped_unsupported += 1
        elif status == "invalid":
            invalid += 1

    stats = {
        "rules_count": len(rules),
        "allow_count": allow_count,
        "block_count": block_count,
        "skipped_unsupported": skipped_unsupported,
        "invalid": invalid,
    }
    return rules, stats


# ═══════════════════════════════════════════════════════════════════════
# Precedence resolution & parent/child suffix deduplication
# ═══════════════════════════════════════════════════════════════════════

def _has_proper_parent_in(domain, suffix_set):
    """Return True if any proper ancestor domain of `domain` is in `suffix_set`."""
    if not suffix_set:
        return False
    idx = domain.find(".")
    while idx != -1:
        next_idx = domain.find(".", idx + 1)
        if next_idx == -1:
            break
        if domain[idx + 1 :] in suffix_set:
            return True
        idx = next_idx
    return False


def _self_or_parent_in(domain, suffix_set):
    """Return True if `domain` or any ancestor domain is in `suffix_set`."""
    if not suffix_set:
        return False
    if domain in suffix_set:
        return True
    idx = domain.find(".")
    while idx != -1:
        next_idx = domain.find(".", idx + 1)
        if next_idx == -1:
            break
        if domain[idx + 1 :] in suffix_set:
            return True
        idx = next_idx
    return False


def _dedup_suffix_set(domains):
    """Remove domains whose proper ancestor is already present in `domains`."""
    if len(domains) <= 1:
        return set(domains)
    out = set()
    add = out.add
    for d in domains:
        idx = d.find(".")
        n = d.find(".", idx + 1)
        while n != -1:
            if d[idx + 1 :] in domains:
                break
            idx = n
            n = d.find(".", idx + 1)
        else:
            add(d)
    return out


def _filter_not_covered_by_suffix(domains, suffix_set):
    """Return subset of `domains` not equal to or descending from any domain in `suffix_set`."""
    if not suffix_set or not domains:
        return set(domains)
    cand = domains - suffix_set if isinstance(domains, (set, frozenset)) else set(domains) - suffix_set
    if not cand:
        return cand
    out = set()
    add = out.add
    for d in cand:
        idx = d.find(".")
        n = d.find(".", idx + 1)
        while n != -1:
            if d[idx + 1 :] in suffix_set:
                break
            idx = n
            n = d.find(".", idx + 1)
        else:
            add(d)
    return out


def _filter_not_covered_by_two_suffixes(domains, suf1, suf2):
    """Single-pass filter dropping domains covered by either `suf1` or `suf2` without set union."""
    if not domains:
        return set()
    if not suf1:
        return _filter_not_covered_by_suffix(domains, suf2)
    if not suf2:
        return _filter_not_covered_by_suffix(domains, suf1)
    cand = (domains - suf1) if isinstance(domains, (set, frozenset)) else (set(domains) - suf1)
    cand -= suf2
    if not cand:
        return cand
    out = set()
    add = out.add
    for d in cand:
        idx = d.find(".")
        n = d.find(".", idx + 1)
        while n != -1:
            parent = d[idx + 1 :]
            if parent in suf1 or parent in suf2:
                break
            idx = n
            n = d.find(".", idx + 1)
        else:
            add(d)
    return out


def _find_matching_suffix(domain, suffix_set):
    """Return the matching suffix from `suffix_set` (self -> parent), or None."""
    if not suffix_set:
        return None
    if domain in suffix_set:
        return domain
    idx = domain.find(".")
    while idx != -1:
        next_idx = domain.find(".", idx + 1)
        if next_idx == -1:
            break
        parent = domain[idx + 1 :]
        if parent in suffix_set:
            return parent
        idx = next_idx
    return None


def _parse_stream_into_maps(fh, target_maps, max_bytes):
    """Stream-parse a text file handle directly into target_maps with low RAM.

    Performs the same HTML/XML check as detect_html_payload() on the first
    4096 chars and first 40 non-comment lines before mutating target_maps,
    avoiding full-file string buffering and intermediate rule tuple lists.
    """
    allow_count = 0
    block_count = 0
    skipped_unsupported = 0
    invalid = 0
    total_chars = 0

    head_chunks = []
    head_len = 0
    head_checked = False
    non_comment_checked = 0
    buffered_items = []
    flushed = False

    def _check_head():
        nonlocal head_checked
        if head_checked:
            return
        head_checked = True
        head = "".join(head_chunks)[:4096].lstrip("\ufeff \t\r\n").lower()
        if head.startswith(_HTML_PREFIXES):
            raise FilterError("html_response", "Payload is an HTML/XML page, not a filter list")

    m_allow_suf = target_maps["allow_suffix"]
    m_allow_ext = target_maps["allow_exact"]
    m_block_suf = target_maps["block_suffix"]
    m_block_ext = target_maps["block_exact"]
    parse_fn = parse_rule_line
    fast_host_match = _FAST_LOWER_HOST_MATCH

    def _emit_item(item):
        nonlocal allow_count, block_count
        kind, dom, imp = item
        if kind == "block_suffix":
            if imp:
                m_block_suf[dom] = True
            elif dom not in m_block_suf:
                m_block_suf[dom] = False
            block_count += 1
        elif kind == "block_exact":
            if imp:
                m_block_ext[dom] = True
            elif dom not in m_block_ext:
                m_block_ext[dom] = False
            block_count += 1
        elif kind == "allow_suffix":
            if imp:
                m_allow_suf[dom] = True
            elif dom not in m_allow_suf:
                m_allow_suf[dom] = False
            allow_count += 1
        else:
            if imp:
                m_allow_ext[dom] = True
            elif dom not in m_allow_ext:
                m_allow_ext[dom] = False
            allow_count += 1

    for raw_line in fh:
        total_chars += len(raw_line)
        if total_chars > max_bytes:
            raise FilterError("too_large", "List exceeds max size")

        if flushed:
            s = raw_line.strip()
            if not s:
                continue
            c0 = s[0]
            if c0 == "!":
                continue
            # Zero-allocation inline fast-paths for dominant AdGuard '||domain^' & hosts '0.0.0.0 domain'
            if c0 == "|" and len(s) > 3 and s[1] == "|" and s[-1] == "^":
                body = s[2:-1]
                if (
                    len(body) <= 63
                    and fast_host_match(body) is not None
                    and body[-1] != "-"
                    and ".." not in body
                    and "-." not in body
                    and ".-" not in body
                    and body != "localhost.localdomain"
                    and (body[0] != "i" or not body.startswith("ip6-"))
                    and (body[-1] != "t" or not body.endswith(".localhost"))
                ):
                    if body not in m_block_suf:
                        m_block_suf[body] = False
                    block_count += 1
                    continue
            elif c0 == "0" and s.startswith("0.0.0.0 "):
                body = s[8:]
                if (
                    len(body) <= 63
                    and fast_host_match(body) is not None
                    and body[-1] != "-"
                    and ".." not in body
                    and "-." not in body
                    and ".-" not in body
                    and body != "localhost.localdomain"
                    and (body[0] != "i" or not body.startswith("ip6-"))
                    and (body[-1] != "t" or not body.endswith(".localhost"))
                ):
                    if body not in m_block_ext:
                        m_block_ext[body] = False
                    block_count += 1
                    continue

            status, items = parse_fn(s)
            if status == "ok":
                if len(items) == 1:
                    kind, dom, imp = items[0]
                    if kind == "block_suffix":
                        if imp:
                            m_block_suf[dom] = True
                        elif dom not in m_block_suf:
                            m_block_suf[dom] = False
                        block_count += 1
                    elif kind == "block_exact":
                        if imp:
                            m_block_ext[dom] = True
                        elif dom not in m_block_ext:
                            m_block_ext[dom] = False
                        block_count += 1
                    elif kind == "allow_suffix":
                        if imp:
                            m_allow_suf[dom] = True
                        elif dom not in m_allow_suf:
                            m_allow_suf[dom] = False
                        allow_count += 1
                    else:
                        if imp:
                            m_allow_ext[dom] = True
                        elif dom not in m_allow_ext:
                            m_allow_ext[dom] = False
                        allow_count += 1
                else:
                    for item in items:
                        _emit_item(item)
            elif status == "unsupported":
                skipped_unsupported += 1
            elif status == "invalid":
                invalid += 1
            continue

        if not head_checked:
            head_chunks.append(raw_line)
            head_len += len(raw_line)
            if head_len >= 4096:
                _check_head()

        if non_comment_checked < 40:
            s = raw_line.strip()
            if non_comment_checked == 0 and s:
                s = s.lstrip("\ufeff").strip()
            if s and s[0] not in ("!", "#"):
                low = s.lower()
                if low.startswith(_HTML_PREFIXES) or "<html" in low or "<!doctype" in low:
                    raise FilterError("html_response", "Payload contains HTML markup")
                non_comment_checked += 1

        status, items = parse_fn(raw_line)
        if status == "ok":
            buffered_items.extend(items)
        elif status == "unsupported":
            skipped_unsupported += 1
        elif status == "invalid":
            invalid += 1

        if non_comment_checked >= 40:
            _check_head()
            for item in buffered_items:
                _emit_item(item)
            buffered_items.clear()
            flushed = True

    if not flushed:
        _check_head()
        for item in buffered_items:
            _emit_item(item)
        buffered_items.clear()

    return {
        "rules_count": allow_count + block_count,
        "allow_count": allow_count,
        "block_count": block_count,
        "skipped_unsupported": skipped_unsupported,
        "invalid": invalid,
    }


def compile_rule_maps_full(allow_suf_map, allow_ext_map, block_suf_map, block_ext_map):
    """Resolve 4-tier AdGuard precedence and suffix dedup from rule maps.

    Precedence tiers (highest -> lowest):
      1. @@...$important (imp_allow_suffix, imp_allow_exact)
      2. ||...$important / |...$important (imp_block_suffix, imp_block_exact)
      3. @@||... / @@|... (allow_suffix, allow_exact)
      4. ||... / |... / hosts / domains (block_suffix, block_exact)

    Returns 8 sorted lists:
      (allow_suffix, allow_exact, block_suffix, block_exact,
       imp_allow_suffix, imp_allow_exact, imp_block_suffix, imp_block_exact)
    """
    if any(allow_suf_map.values()):
        raw_imp_allow_suf = {d for d, imp in allow_suf_map.items() if imp}
        std_allow_suf = allow_suf_map.keys() - raw_imp_allow_suf
    else:
        raw_imp_allow_suf = set()
        std_allow_suf = set(allow_suf_map)

    if any(allow_ext_map.values()):
        raw_imp_allow_ext = {d for d, imp in allow_ext_map.items() if imp}
        std_allow_ext = allow_ext_map.keys() - raw_imp_allow_ext
    else:
        raw_imp_allow_ext = set()
        std_allow_ext = set(allow_ext_map)

    if any(block_suf_map.values()):
        raw_imp_block_suf = {d for d, imp in block_suf_map.items() if imp}
        std_block_suf = block_suf_map.keys() - raw_imp_block_suf
    else:
        raw_imp_block_suf = set()
        std_block_suf = set(block_suf_map)

    if any(block_ext_map.values()):
        raw_imp_block_ext = {d for d, imp in block_ext_map.items() if imp}
        std_block_ext = block_ext_map.keys() - raw_imp_block_ext
    else:
        raw_imp_block_ext = set()
        std_block_ext = set(block_ext_map)

    # Tier 1: $important allows (deduplicated)
    imp_allow_suffix = _dedup_suffix_set(raw_imp_allow_suf)
    imp_allow_exact = _filter_not_covered_by_suffix(raw_imp_allow_ext, imp_allow_suffix)

    # Tier 2: $important blocks (only shadowed by Tier 1 imp_allow, NEVER by normal allow)
    unshadowed_imp_block_suf = _filter_not_covered_by_suffix(raw_imp_block_suf, imp_allow_suffix)
    imp_block_suffix = _dedup_suffix_set(unshadowed_imp_block_suf)
    if raw_imp_block_ext:
        cand_imp_be = raw_imp_block_ext - imp_allow_exact if imp_allow_exact else raw_imp_block_ext
        imp_block_exact = _filter_not_covered_by_two_suffixes(cand_imp_be, imp_allow_suffix, imp_block_suffix)
    else:
        imp_block_exact = set()

    # Tier 3: standard allows (drop non-important allows fully covered by imp_block)
    if imp_block_suffix:
        raw_allow_suf = raw_imp_allow_suf | _filter_not_covered_by_suffix(std_allow_suf, imp_block_suffix)
    else:
        raw_allow_suf = raw_imp_allow_suf | std_allow_suf if raw_imp_allow_suf else std_allow_suf
    allow_suffix = _dedup_suffix_set(raw_allow_suf)

    if imp_block_suffix or imp_block_exact:
        if imp_block_exact:
            std_allow_ext -= imp_block_exact
        if imp_block_suffix:
            std_allow_ext = _filter_not_covered_by_suffix(std_allow_ext, imp_block_suffix)
        cand_allow_ext = raw_imp_allow_ext | std_allow_ext
    else:
        cand_allow_ext = raw_imp_allow_ext | std_allow_ext if raw_imp_allow_ext else std_allow_ext
    allow_exact = _filter_not_covered_by_suffix(cand_allow_ext, allow_suffix)

    # Tier 4: effective blocks = (standard blocks not shadowed by allow) U imp_blocks
    # Keeping imp_block entries inside block_suffix/block_exact lets dnsdist's
    # godns-filter-block rule catch both standard and $important blocks uniformly.
    unshadowed_std_bs = _filter_not_covered_by_suffix(std_block_suf, allow_suffix)
    unshadowed_block_suf = (unshadowed_std_bs | unshadowed_imp_block_suf) if unshadowed_imp_block_suf else unshadowed_std_bs
    block_suffix = _dedup_suffix_set(unshadowed_block_suf)

    if allow_exact:
        std_block_ext -= allow_exact
    eff_std_be = _filter_not_covered_by_two_suffixes(std_block_ext, allow_suffix, block_suffix)
    if raw_imp_block_ext:
        imp_be = raw_imp_block_ext - imp_allow_exact if imp_allow_exact else raw_imp_block_ext
        eff_imp_be = _filter_not_covered_by_two_suffixes(imp_be, imp_allow_suffix, block_suffix)
        block_exact = eff_std_be | eff_imp_be
    else:
        block_exact = eff_std_be

    return (
        sorted(allow_suffix),
        sorted(allow_exact),
        sorted(block_suffix),
        sorted(block_exact),
        sorted(imp_allow_suffix),
        sorted(imp_allow_exact),
        sorted(imp_block_suffix),
        sorted(imp_block_exact),
    )


def compile_rule_sets(all_rules):
    """Compile raw (kind, domain, is_important) tuples into 4 minimal sorted lists."""
    allow_suf_map = {}
    allow_ext_map = {}
    block_suf_map = {}
    block_ext_map = {}
    target_maps = {
        "allow_suffix": allow_suf_map,
        "allow_exact": allow_ext_map,
        "block_suffix": block_suf_map,
        "block_exact": block_ext_map,
    }
    for kind, dom, imp in all_rules:
        m = target_maps[kind]
        if imp:
            m[dom] = True
        elif dom not in m:
            m[dom] = False

    allow_suf, allow_ext, block_suf, block_ext, _, _, _, _ = compile_rule_maps_full(
        allow_suf_map, allow_ext_map, block_suf_map, block_ext_map
    )
    return allow_suf, allow_ext, block_suf, block_ext


def _format_domain_list(domains):
    if not domains:
        return b""
    return ("\n".join(domains) + "\n").encode("ascii")


def _compute_compiled_sha256(
    allow_suf_b,
    allow_ext_b,
    block_suf_b,
    block_ext_b,
    imp_allow_suf_b=b"",
    imp_allow_ext_b=b"",
    imp_block_suf_b=b"",
    imp_block_ext_b=b"",
):
    h = hashlib.sha256()
    for tag, blob in (
        ("allow_suffix", allow_suf_b),
        ("allow_exact", allow_ext_b),
        ("block_suffix", block_suf_b),
        ("block_exact", block_ext_b),
        ("imp_allow_suffix", imp_allow_suf_b),
        ("imp_allow_exact", imp_allow_ext_b),
        ("imp_block_suffix", imp_block_suf_b),
        ("imp_block_exact", imp_block_ext_b),
    ):
        h.update(("#%s:%d\n" % (tag, len(blob))).encode("ascii"))
        h.update(blob)
    return h.hexdigest()


# ═══════════════════════════════════════════════════════════════════════
# Commands
# ═══════════════════════════════════════════════════════════════════════

def _chown_dnsdist_group(target_path):
    """Ensure compiled filter dir/files keep root:_dnsdist ownership when run as root."""
    if not hasattr(os, "geteuid") or os.geteuid() != 0:
        return
    try:
        import grp
        grp_name = (os.environ.get("DNSDIST_GROUP") or "_dnsdist").strip() or "_dnsdist"
        gid = grp.getgrnam(grp_name).gr_gid
        os.chown(target_path, 0, gid)
    except (ImportError, KeyError, OSError):
        pass


def _ensure_var_dir_perms(var_dir):
    os.makedirs(var_dir, exist_ok=True)
    parent_dir = os.path.dirname(os.path.normpath(var_dir))
    if (
        hasattr(os, "geteuid")
        and os.geteuid() == 0
        and parent_dir == "/var/lib/godns"
        and os.path.isdir(parent_dir)
    ):
        try:
            os.chmod(parent_dir, 0o751)
        except OSError:
            pass
    os.chmod(var_dir, 0o750)
    _chown_dnsdist_group(var_dir)


def cmd_ensure_init(_args):
    p = _paths()
    os.makedirs(p["etc"], exist_ok=True)
    os.chmod(p["etc"], 0o700)
    os.makedirs(p["lists_dir"], exist_ok=True)
    os.chmod(p["lists_dir"], 0o700)
    _ensure_var_dir_perms(p["var"])

    with _FileLock(p["sources"]):
        doc = _load_sources_unlocked(p["sources"])
        _atomic_write_json(p["sources"], doc, mode=0o600)

    if not os.path.isfile(p["custom"]):
        with _FileLock(p["custom"]):
            if not os.path.isfile(p["custom"]):
                header = (
                    "# goDNS pro — custom DNS filter rules\n"
                    "# Supported: AdGuard (||example.com^, @@||safe.example.com^, |exact.com^),\n"
                    "# /etc/hosts (0.0.0.0 host.com), wildcards (*.example.com), plain domains.\n"
                ).encode("utf-8")
                _atomic_write_bytes(p["custom"], header, mode=0o600)

    # Ensure compiled output files exist so dnsdist never encounters ENOENT.
    needed = [
        os.path.join(p["var"], name)
        for name in (
            "allow_suffix.txt",
            "allow_exact.txt",
            "block_suffix.txt",
            "block_exact.txt",
            "imp_allow_suffix.txt",
            "imp_allow_exact.txt",
            "imp_block_suffix.txt",
            "imp_block_exact.txt",
            "meta.json",
        )
    ]
    if not all(os.path.isfile(f) for f in needed):
        _run_compile(p)
    return 0


def _run_compile(p):
    _ensure_var_dir_perms(p["var"])

    with _FileLock(p["sources"]):
        doc = _load_sources_unlocked(p["sources"])
        sources = doc["sources"]

    allow_suf_map = {}
    allow_ext_map = {}
    block_suf_map = {}
    block_ext_map = {}
    target_maps = {
        "allow_suffix": allow_suf_map,
        "allow_exact": allow_ext_map,
        "block_suffix": block_suf_map,
        "block_exact": block_ext_map,
    }
    source_stats = {}
    updated_counts = {}

    # 1. Custom rules (streamed directly into target_maps)
    custom_stats = {
        "rules_count": 0,
        "allow_count": 0,
        "block_count": 0,
        "skipped_unsupported": 0,
        "invalid": 0,
    }
    if os.path.isfile(p["custom"]):
        try:
            if os.path.getsize(p["custom"]) <= MAX_CUSTOM_BYTES:
                with open(p["custom"], "r", encoding="utf-8", errors="replace") as fh:
                    custom_stats = _parse_stream_into_maps(fh, target_maps, MAX_CUSTOM_BYTES)
        except FilterError as exc:
            _err("custom.rules skipped (%s): %s" % (exc.code, exc.message))
        except OSError as exc:
            _err("custom.rules unreadable: %s" % exc)

    # 2. Enabled remote lists (streamed line-by-line from cached lists/<id>.raw)
    for src in sources:
        sid = src["id"]
        raw_path = _list_raw_path(p["lists_dir"], sid)
        cached = os.path.isfile(raw_path)
        if not src.get("enabled", False):
            source_stats[sid] = {
                "enabled": False,
                "cached": cached,
                "rules_count": int(src.get("rules_count", 0) or 0),
                "allow_count": 0,
                "block_count": 0,
                "skipped_unsupported": int(src.get("skipped_unsupported", 0) or 0),
                "invalid": 0,
            }
            continue

        if not cached:
            source_stats[sid] = {
                "enabled": True,
                "cached": False,
                "rules_count": 0,
                "allow_count": 0,
                "block_count": 0,
                "skipped_unsupported": 0,
                "invalid": 0,
            }
            continue

        try:
            if os.path.getsize(raw_path) > MAX_LIST_BYTES:
                raise FilterError("too_large", "Cached list exceeds max size")
            with open(raw_path, "r", encoding="utf-8", errors="replace") as fh:
                sstats = _parse_stream_into_maps(fh, target_maps, MAX_LIST_BYTES)
            source_stats[sid] = {
                "enabled": True,
                "cached": True,
                **sstats,
            }
            updated_counts[sid] = (sstats["rules_count"], sstats["skipped_unsupported"])
        except FilterError as exc:
            _err("cached list %s skipped (%s)" % (sid, exc.code))
            source_stats[sid] = {
                "enabled": True,
                "cached": cached,
                "rules_count": 0,
                "allow_count": 0,
                "block_count": 0,
                "skipped_unsupported": 0,
                "invalid": 0,
                "error": exc.code,
            }
        except OSError as exc:
            _err("cached list %s unreadable: %s" % (sid, exc))
            source_stats[sid] = {
                "enabled": True,
                "cached": cached,
                "rules_count": 0,
                "allow_count": 0,
                "block_count": 0,
                "skipped_unsupported": 0,
                "invalid": 0,
                "error": "read_error",
            }

    if updated_counts:
        with _FileLock(p["sources"]):
            doc2 = _load_sources_unlocked(p["sources"])
            dirty = False
            for src in doc2["sources"]:
                sid = src["id"]
                if sid in updated_counts:
                    rcnt, skcnt = updated_counts[sid]
                    if src.get("rules_count") != rcnt or src.get("skipped_unsupported") != skcnt:
                        src["rules_count"] = rcnt
                        src["skipped_unsupported"] = skcnt
                        dirty = True
            if dirty:
                _atomic_write_json(p["sources"], doc2, mode=0o600)

    (
        allow_suf,
        allow_ext,
        block_suf,
        block_ext,
        imp_allow_suf,
        imp_allow_ext,
        imp_block_suf,
        imp_block_ext,
    ) = compile_rule_maps_full(allow_suf_map, allow_ext_map, block_suf_map, block_ext_map)

    allow_suf_b = _format_domain_list(allow_suf)
    allow_ext_b = _format_domain_list(allow_ext)
    block_suf_b = _format_domain_list(block_suf)
    block_ext_b = _format_domain_list(block_ext)
    imp_allow_suf_b = _format_domain_list(imp_allow_suf)
    imp_allow_ext_b = _format_domain_list(imp_allow_ext)
    imp_block_suf_b = _format_domain_list(imp_block_suf)
    imp_block_ext_b = _format_domain_list(imp_block_ext)

    sha256 = _compute_compiled_sha256(
        allow_suf_b,
        allow_ext_b,
        block_suf_b,
        block_ext_b,
        imp_allow_suf_b,
        imp_allow_ext_b,
        imp_block_suf_b,
        imp_block_ext_b,
    )
    now = _utc_now()

    c_allow_suf = len(allow_suf)
    c_allow_ext = len(allow_ext)
    c_block_suf = len(block_suf)
    c_block_ext = len(block_ext)
    total_effective = c_allow_suf + c_allow_ext + c_block_suf + c_block_ext

    meta = {
        "version": 1,
        "sha256": sha256,
        "updated_at": now,
        "allow_suffix": c_allow_suf,
        "allow_exact": c_allow_ext,
        "block_suffix": c_block_suf,
        "block_exact": c_block_ext,
        "imp_allow_suffix": len(imp_allow_suf),
        "imp_allow_exact": len(imp_allow_ext),
        "imp_block_suffix": len(imp_block_suf),
        "imp_block_exact": len(imp_block_ext),
        "total_allow": c_allow_suf + c_allow_ext,
        "total_block": c_block_suf + c_block_ext,
        "total_effective": total_effective,
        "counts": {
            "allow_suffix": c_allow_suf,
            "allow_exact": c_allow_ext,
            "block_suffix": c_block_suf,
            "block_exact": c_block_ext,
            "imp_allow_suffix": len(imp_allow_suf),
            "imp_allow_exact": len(imp_allow_ext),
            "imp_block_suffix": len(imp_block_suf),
            "imp_block_exact": len(imp_block_ext),
            "total_allow": c_allow_suf + c_allow_ext,
            "total_block": c_block_suf + c_block_ext,
            "total_effective": total_effective,
        },
        "custom_rules": custom_stats,
        "sources": source_stats,
    }

    compile_lock = os.path.join(p["var"], ".compile")
    with _FileLock(compile_lock):
        for fname, payload in (
            ("allow_suffix.txt", allow_suf_b),
            ("allow_exact.txt", allow_ext_b),
            ("block_suffix.txt", block_suf_b),
            ("block_exact.txt", block_ext_b),
            ("imp_allow_suffix.txt", imp_allow_suf_b),
            ("imp_allow_exact.txt", imp_allow_ext_b),
            ("imp_block_suffix.txt", imp_block_suf_b),
            ("imp_block_exact.txt", imp_block_ext_b),
        ):
            fpath = os.path.join(p["var"], fname)
            _atomic_write_bytes(fpath, payload, 0o640)
            _chown_dnsdist_group(fpath)
        mpath = os.path.join(p["var"], "meta.json")
        _atomic_write_json(mpath, meta, mode=0o640)
        _chown_dnsdist_group(mpath)

    return meta


def cmd_compile(args):
    p = _paths()
    meta = _run_compile(p)
    if "--json" in args:
        sys.stdout.write(json.dumps(meta, ensure_ascii=False) + "\n")
    else:
        sys.stdout.write("%s\t%d\n" % (meta["sha256"], meta["total_effective"]))
    return 0


def cmd_status_json(args):
    p = _paths()
    enabled = False
    action = "nxdomain"
    schedule = "off"
    cfg_sha = ""
    timer_installed = False
    timer_active = False

    i = 0
    while i < len(args):
        a = args[i]
        if a == "--enabled" and i + 1 < len(args):
            enabled = args[i + 1].lower() in ("yes", "true", "1", "on")
            i += 2
        elif a == "--action" and i + 1 < len(args):
            action = args[i + 1] or "nxdomain"
            i += 2
        elif a == "--schedule" and i + 1 < len(args):
            schedule = args[i + 1] or "off"
            i += 2
        elif a == "--sha256" and i + 1 < len(args):
            cfg_sha = args[i + 1]
            i += 2
        elif a == "--timer-installed" and i + 1 < len(args):
            timer_installed = args[i + 1].lower() in ("yes", "true", "1", "on")
            i += 2
        elif a == "--timer-active" and i + 1 < len(args):
            timer_active = args[i + 1].lower() in ("yes", "true", "1", "on")
            i += 2
        else:
            i += 1

    with _FileLock(p["sources"]):
        doc = _load_sources_unlocked(p["sources"])

    sources_out = []
    for src in doc["sources"]:
        raw_path = _list_raw_path(p["lists_dir"], src["id"])
        item = dict(src)
        item["cached"] = os.path.isfile(raw_path)
        sources_out.append(item)

    custom_lines = 0
    custom_rules_count = 0
    if os.path.isfile(p["custom"]):
        try:
            with open(p["custom"], "r", encoding="utf-8", errors="replace") as fh:
                ctext = fh.read(MAX_CUSTOM_BYTES)
            for line in ctext.splitlines():
                st = line.strip()
                if st and not st.startswith(("#", "!")):
                    custom_lines += 1
            crules, _ = parse_list_text(ctext)
            custom_rules_count = len(crules)
        except Exception:
            pass

    meta_path = os.path.join(p["var"], "meta.json")
    compiled = {
        "sha256": cfg_sha,
        "updated_at": "",
        "allow_suffix": 0,
        "allow_exact": 0,
        "block_suffix": 0,
        "block_exact": 0,
        "total_allow": 0,
        "total_block": 0,
        "total_effective": 0,
    }
    if os.path.isfile(meta_path):
        try:
            with open(meta_path, "r", encoding="utf-8", errors="replace") as fh:
                m = json.load(fh)
            for k in tuple(compiled.keys()):
                if k in m:
                    compiled[k] = m[k]
        except Exception:
            pass

    out = {
        "enabled": enabled,
        "action": action,
        "schedule": schedule,
        "timer_installed": timer_installed,
        "timer_active": timer_active,
        "sha256": compiled["sha256"] or cfg_sha,
        "sources": sources_out,
        "custom": {
            "lines_count": custom_lines,
            "rules_count": custom_rules_count,
        },
        "compiled": compiled,
    }
    sys.stdout.write(json.dumps(out, ensure_ascii=False, indent=2) + "\n")
    return 0


def cmd_list_tsv(args):
    p = _paths()
    enabled_only = False
    only_id = ""
    sync_targets = False

    i = 0
    while i < len(args):
        a = args[i]
        if a == "--enabled-only":
            enabled_only = True
            i += 1
        elif a == "--sync-targets":
            sync_targets = True
            i += 1
        elif a == "--id" and i + 1 < len(args):
            only_id = args[i + 1]
            i += 2
        else:
            i += 1

    with _FileLock(p["sources"]):
        doc = _load_sources_unlocked(p["sources"])

    found_only = False
    for src in doc["sources"]:
        if only_id and src["id"] != only_id:
            continue
        found_only = True
        if enabled_only and not src.get("enabled", False):
            continue
        if sync_targets:
            # Used by filters_sync_all: id and human name only (no URL on stdout).
            sys.stdout.write("%s\t%s\n" % (src["id"], src["name"]))
            continue
        sys.stdout.write(
            "%s\t%s\t%s\t%s\t%d\t%s\t%s\t%s\t%s\n"
            % (
                src["id"],
                src["name"].replace("\t", " "),
                "yes" if src.get("preset") else "no",
                "yes" if src.get("enabled") else "no",
                int(src.get("rules_count", 0) or 0),
                src.get("last_status") or "never",
                src.get("last_sync") or "",
                (src.get("last_error") or "").replace("\t", " ").replace("\n", " "),
                src["url"],
            )
        )
    if only_id and not found_only:
        raise FilterError("not_found", "Unknown filter source: %s" % only_id)
    return 0


def cmd_preset_toggle(args):
    if len(args) != 2:
        raise FilterError("usage", "Usage: preset-toggle <id> <yes|no>")
    sid = _validate_source_id(args[0])
    if sid not in PRESET_IDS:
        raise FilterError("not_preset", "Unknown preset id: %s" % sid)
    enable = _parse_bool(args[1])

    p = _paths()
    with _FileLock(p["sources"]):
        doc = _load_sources_unlocked(p["sources"])
        for src in doc["sources"]:
            if src["id"] == sid:
                src["enabled"] = enable
                break
        _atomic_write_json(p["sources"], doc, mode=0o600)
    return 0


def cmd_source_toggle(args):
    if len(args) != 2:
        raise FilterError("usage", "Usage: source-toggle <id> <yes|no>")
    sid = _validate_source_id(args[0])
    enable = _parse_bool(args[1])

    p = _paths()
    with _FileLock(p["sources"]):
        doc = _load_sources_unlocked(p["sources"])
        matched = False
        for src in doc["sources"]:
            if src["id"] == sid:
                src["enabled"] = enable
                matched = True
                break
        if not matched:
            raise FilterError("not_found", "Source not found: %s" % sid)
        _atomic_write_json(p["sources"], doc, mode=0o600)
    return 0


def cmd_source_add(args):
    if not (1 <= len(args) <= 2):
        raise FilterError("usage", "Usage: source-add <name> [yes|no] (URL via GODNS_FILTER_URL)")
    name = _sanitize_name(args[0])
    enable = _parse_bool(args[1]) if len(args) == 2 else True

    # Read URL strictly from environment — never argv.
    raw_url = os.environ.get("GODNS_FILTER_URL", "")
    url = _validate_https_url(raw_url)

    p = _paths()
    with _FileLock(p["sources"]):
        doc = _load_sources_unlocked(p["sources"])
        for src in doc["sources"]:
            if src["url"] == url:
                raise FilterError("duplicate_url", "URL already exists under source %s" % src["id"])
        existing_ids = {src["id"] for src in doc["sources"]}
        new_id = _make_source_id(name, existing_ids)
        doc["sources"].append({
            "id": new_id,
            "name": name,
            "url": url,
            "preset": False,
            "enabled": enable,
            "rules_count": 0,
            "skipped_unsupported": 0,
            "last_sync": "",
            "last_status": "never",
            "last_error": "",
        })
        _atomic_write_json(p["sources"], doc, mode=0o600)

    sys.stdout.write(new_id + "\n")
    return 0


def cmd_source_remove(args):
    if len(args) != 1:
        raise FilterError("usage", "Usage: source-remove <id>")
    sid = _validate_source_id(args[0])
    if sid in PRESET_IDS:
        raise FilterError("is_preset", "Cannot remove built-in preset: %s" % sid)

    p = _paths()
    with _FileLock(p["sources"]):
        doc = _load_sources_unlocked(p["sources"])
        before = len(doc["sources"])
        doc["sources"] = [s for s in doc["sources"] if s["id"] != sid]
        if len(doc["sources"]) == before:
            raise FilterError("not_found", "Source not found: %s" % sid)
        _atomic_write_json(p["sources"], doc, mode=0o600)

    raw_path = _list_raw_path(p["lists_dir"], sid)
    try:
        if os.path.exists(raw_path):
            os.unlink(raw_path)
    except OSError:
        pass
    return 0


def _curl_escape(val):
    return val.replace("\\", "\\\\").replace('"', '\\"')


def cmd_curl_config(args):
    if len(args) != 2:
        raise FilterError("usage", "Usage: curl-config <id> <output_file>")
    sid = _validate_source_id(args[0])
    out_file = args[1]
    if not out_file or any(ord(c) < 0x20 for c in out_file):
        raise FilterError("invalid_output", "Invalid output path")

    p = _paths()
    with _FileLock(p["sources"]):
        doc = _load_sources_unlocked(p["sources"])

    target = None
    for src in doc["sources"]:
        if src["id"] == sid:
            target = src
            break
    if target is None:
        raise FilterError("not_found", "Source not found: %s" % sid)

    url = _validate_https_url(target["url"])
    cfg = "\n".join([
        'url = "%s"' % _curl_escape(url),
        'output = "%s"' % _curl_escape(out_file),
        'proto = "=https"',
        'proto-redir = "=https"',
        "max-time = 45",
        "connect-timeout = 15",
        "max-filesize = %d" % MAX_LIST_BYTES,
        "compressed",
        "location",
        "max-redirs = 5",
        "fail",
        "silent",
        "show-error",
        'user-agent = "goDNS-Filters/1.1"',
    ]) + "\n"
    sys.stdout.write(cfg)
    return 0


def _record_source_result(p, sid, status, error_msg="", rules_count=None, skipped=None):
    now = _utc_now()
    with _FileLock(p["sources"]):
        doc = _load_sources_unlocked(p["sources"])
        for src in doc["sources"]:
            if src["id"] == sid:
                src["last_sync"] = now
                src["last_status"] = status
                src["last_error"] = error_msg
                if rules_count is not None:
                    src["rules_count"] = int(rules_count)
                if skipped is not None:
                    src["skipped_unsupported"] = int(skipped)
                break
        _atomic_write_json(p["sources"], doc, mode=0o600)


def cmd_record_error(args):
    if len(args) < 2:
        raise FilterError("usage", "Usage: record-error <id> <reason>")
    sid = _validate_source_id(args[0])
    reason = str(args[1] or "download_failed").strip()[:120]
    p = _paths()
    _record_source_result(p, sid, "error", error_msg=reason)
    return 0


def cmd_install_list(args):
    if len(args) != 2:
        raise FilterError("usage", "Usage: install-list <id> <tmp_file>")
    sid = _validate_source_id(args[0])
    tmp_file = args[1]
    p = _paths()
    os.makedirs(p["lists_dir"], exist_ok=True)
    os.chmod(p["lists_dir"], 0o700)

    try:
        if not os.path.isfile(tmp_file):
            raise FilterError("missing_file", "Downloaded file missing")
        sz = os.path.getsize(tmp_file)
        if sz == 0:
            raise FilterError("empty_response", "Downloaded list is empty")
        if sz > MAX_LIST_BYTES:
            raise FilterError("too_large", "Downloaded list exceeds 25 MiB limit")

        with open(tmp_file, "rb") as fh:
            raw_bytes = fh.read(MAX_LIST_BYTES + 1)
        if len(raw_bytes) > MAX_LIST_BYTES:
            raise FilterError("too_large", "Downloaded list exceeds 25 MiB limit")
        if b"\x00" in raw_bytes[:8192]:
            raise FilterError("binary_response", "Downloaded payload is binary, not text")

        text = raw_bytes.decode("utf-8", errors="replace")
        _rules, stats = parse_list_text(text)
        if stats["rules_count"] == 0:
            raise FilterError("no_valid_rules", "Downloaded list contains zero valid rules")
    except FilterError as exc:
        # Preserve any existing cached lists/<id>.raw untouched!
        _record_source_result(p, sid, "error", error_msg=exc.code)
        raise

    raw_dest = _list_raw_path(p["lists_dir"], sid)
    _atomic_write_bytes(raw_dest, raw_bytes, mode=0o600)
    _record_source_result(
        p,
        sid,
        "ok",
        error_msg="",
        rules_count=stats["rules_count"],
        skipped=stats["skipped_unsupported"],
    )
    sys.stdout.write("%d\n" % stats["rules_count"])
    return 0


def cmd_custom_set(args):
    if args:
        raise FilterError("rules_in_argv", "Custom rules must not be passed in argv")
    p = _paths()
    rules_file = os.environ.get("GODNS_FILTER_RULES_FILE", "")
    if rules_file:
        if not os.path.isfile(rules_file):
            raise FilterError("unreadable_file", "Cannot read %s" % rules_file)
        with open(rules_file, "rb") as fh:
            raw_bytes = fh.read(MAX_CUSTOM_BYTES + 1)
    else:
        raw_bytes = sys.stdin.buffer.read(MAX_CUSTOM_BYTES + 1)

    if len(raw_bytes) > MAX_CUSTOM_BYTES:
        raise FilterError("too_large", "Custom rules exceed 5 MiB limit")
    if b"\x00" in raw_bytes:
        raise FilterError("binary_response", "Custom rules contain binary NUL bytes")

    text = raw_bytes.decode("utf-8", errors="replace")
    detect_html_payload(text)
    if text and not text.endswith("\n"):
        text += "\n"

    os.makedirs(p["etc"], exist_ok=True)
    os.chmod(p["etc"], 0o700)
    with _FileLock(p["custom"]):
        _atomic_write_bytes(p["custom"], text.encode("utf-8"), mode=0o600)
    return 0


def _load_compiled_sets(p):
    files = (
        "allow_suffix.txt",
        "allow_exact.txt",
        "block_suffix.txt",
        "block_exact.txt",
        "imp_allow_suffix.txt",
        "imp_allow_exact.txt",
        "imp_block_suffix.txt",
        "imp_block_exact.txt",
    )
    paths = [os.path.join(p["var"], f) for f in files]
    if not all(os.path.isfile(fp) for fp in paths):
        _run_compile(p)

    sets = []
    for fp in paths:
        s = set()
        if os.path.isfile(fp):
            with open(fp, "r", encoding="ascii", errors="ignore") as fh:
                for line in fh:
                    d = line.strip()
                    if d:
                        s.add(d)
        sets.append(s)
    return tuple(sets)  # allow_suf, allow_ext, block_suf, block_ext, imp_allow_suf, imp_allow_ext, imp_block_suf, imp_block_ext


def _rule_matches_domain(kind, rule_dom, query_dom, want_allow):
    if want_allow:
        if kind == "allow_exact":
            return query_dom == rule_dom
        if kind == "allow_suffix":
            return query_dom == rule_dom or query_dom.endswith("." + rule_dom)
        return False
    else:
        if kind == "block_exact":
            return query_dom == rule_dom
        if kind == "block_suffix":
            return query_dom == rule_dom or query_dom.endswith("." + rule_dom)
        return False


def _attribute_sources(p, query_dom, verdict, only_important=False):
    if verdict not in ("allowed", "blocked"):
        return []
    want_allow = verdict == "allowed"

    # Fast ASCII substring pre-filter: any ASCII rule matching query_dom must
    # at least contain its top-level label (or 2nd-level domain if >=2 labels).
    parts = query_dom.rsplit(".", 2)
    ascii_needle = parts[-1] if len(parts) < 2 else (parts[-2] + "." + parts[-1])
    # If query_dom has punycode 'xn--', raw rules might contain Unicode IDN,
    # so only skip pure-ASCII lines that lack ascii_needle.
    has_punycode = "xn--" in query_dom

    candidates = []
    if os.path.isfile(p["custom"]):
        candidates.append(("custom", "Custom rules", p["custom"]))

    with _FileLock(p["sources"]):
        doc = _load_sources_unlocked(p["sources"])

    for src in doc["sources"]:
        if not src.get("enabled", False):
            continue
        raw_path = _list_raw_path(p["lists_dir"], src["id"])
        if os.path.isfile(raw_path):
            candidates.append((src["id"], src["name"], raw_path))

    matches = []
    seen = set()
    for sid, sname, fpath in candidates:
        try:
            with open(fpath, "r", encoding="utf-8", errors="replace") as fh:
                for lineno, raw_line in enumerate(fh, 1):
                    if raw_line.isascii():
                        if ascii_needle not in raw_line.lower():
                            continue
                    elif not has_punycode and ascii_needle not in raw_line.lower():
                        continue

                    status, items = parse_rule_line(raw_line)
                    if status != "ok":
                        continue
                    for kind, rdom, imp in items:
                        if only_important and not imp:
                            continue
                        if _rule_matches_domain(kind, rdom, query_dom, want_allow):
                            rule_txt = raw_line.strip()
                            dedup_key = (sid, rule_txt)
                            if dedup_key not in seen:
                                seen.add(dedup_key)
                                matches.append({
                                    "id": sid,
                                    "name": sname,
                                    "rule": rule_txt,
                                    "kind": kind,
                                    "line": lineno,
                                })
                            break
                    if len(matches) >= 25:
                        return matches
        except OSError:
            continue
    return matches


def _extract_test_domain(raw_input):
    """Forgivingly normalize operator-pasted input for `test-domain`.

    Accepts plain hostnames, FQDNs with trailing dot, URLs (`https://host:port/path`),
    hosts lines (`0.0.0.0 host` / `127.0.0.1 host`), AdGuard syntax (`@@||host^$important`,
    `||host^`, `|host^`, `*.host`), and `host:port`, then validates via `normalize_domain()`.
    """
    s = str(raw_input or "").strip().lstrip("\ufeff").strip()
    if not s:
        return None

    # Strip inline comments preceded by whitespace (e.g. `0.0.0.0 ads.example.com # note`).
    s = re.split(r"\s+[#!]", s, maxsplit=1)[0].strip()
    if not s:
        return None

    # /etc/hosts entry: `<sinkhole-ip> <host1> [host2 ...]`
    if " " in s or "\t" in s:
        parts = s.split()
        if parts[0] not in _SINKHOLE_IPS or len(parts) < 2:
            return None
        chosen = ""
        for tok in parts[1:]:
            low = tok.lower().rstrip(".")
            if low in _IGNORED_HOSTS or low.startswith("ip6-") or low.endswith(".localhost"):
                continue
            chosen = tok
            break
        if not chosen:
            return None
        s = chosen

    # AdGuard exception / domain anchors
    if s.startswith("@@"):
        s = s[2:]
    if s.startswith("||"):
        s = s[2:]
    elif s.startswith("|"):
        s = s[1:]

    # AdGuard modifiers (`$important`, `$third-party`, ...) when not part of a URL path/query
    if "$" in s and "://" not in s and "/" not in s:
        s = s.split("$", 1)[0]

    s = s.rstrip("^|")
    if not s:
        return None

    if "://" in s:
        try:
            parts = urlsplit(s)
            _ = parts.port  # validate numeric port in [0..65535]
            if parts.port is not None and not (1 <= int(parts.port) <= 65535):
                return None
            host = parts.hostname or ""
        except ValueError:
            return None
        s = host
    else:
        if "/" in s or "?" in s or "#" in s:
            s = re.split(r"[/?#]", s, maxsplit=1)[0]
        s = s.rstrip("^|")
        if ":" in s:
            if s.count(":") != 1:
                return None
            host_part, port_part = s.split(":", 1)
            if not port_part.isdigit() or not (1 <= int(port_part) <= 65535):
                return None
            s = host_part

    if s.startswith("*."):
        s = s[2:]
    elif s.startswith("."):
        s = s[1:]

    return normalize_domain(s)


def cmd_test_domain(args):
    out_fmt = "json"
    raw_dom = ""
    for a in args:
        if a == "--json":
            out_fmt = "json"
        elif a == "--tsv":
            out_fmt = "tsv"
        elif not raw_dom:
            raw_dom = a
        else:
            raise FilterError("usage", "Usage: test-domain [--json|--tsv] <domain>")

    dom = _extract_test_domain(raw_dom)
    if not dom:
        raise FilterError("invalid_domain", "Invalid domain name: %r" % (raw_dom,))

    p = _paths()
    (
        allow_suf,
        allow_ext,
        block_suf,
        block_ext,
        imp_allow_suf,
        imp_allow_ext,
        imp_block_suf,
        imp_block_ext,
    ) = _load_compiled_sets(p)

    verdict = "pass"
    reason = "none"
    matched_domain = ""
    matched_imp = False

    # 4-tier AdGuard precedence matching dnsdist C++ rules exactly:
    # 1) @@$important  2) ||$important  3) @@allow  4) ||block
    if dom in imp_allow_ext:
        verdict = "allowed"
        reason = "allow_exact"
        matched_domain = dom
        matched_imp = True
    else:
        ms = _find_matching_suffix(dom, imp_allow_suf)
        if ms is not None:
            verdict = "allowed"
            reason = "allow_suffix"
            matched_domain = ms
            matched_imp = True
        elif dom in imp_block_ext:
            verdict = "blocked"
            reason = "block_exact"
            matched_domain = dom
            matched_imp = True
        else:
            ms = _find_matching_suffix(dom, imp_block_suf)
            if ms is not None:
                verdict = "blocked"
                reason = "block_suffix"
                matched_domain = ms
                matched_imp = True
            elif dom in allow_ext:
                verdict = "allowed"
                reason = "allow_exact"
                matched_domain = dom
            else:
                ms = _find_matching_suffix(dom, allow_suf)
                if ms is not None:
                    verdict = "allowed"
                    reason = "allow_suffix"
                    matched_domain = ms
                elif dom in block_ext:
                    verdict = "blocked"
                    reason = "block_exact"
                    matched_domain = dom
                else:
                    ms = _find_matching_suffix(dom, block_suf)
                    if ms is not None:
                        verdict = "blocked"
                        reason = "block_suffix"
                        matched_domain = ms

    sources = _attribute_sources(p, dom, verdict, only_important=matched_imp)
    res = {
        "domain": dom,
        "verdict": verdict,
        "reason": reason,
        "matched_domain": matched_domain,
        "important": bool(matched_imp),
        "sources": sources,
    }

    if out_fmt == "tsv":
        src_ids = ",".join(dict.fromkeys(s["id"] for s in sources))
        rules = ",".join(dict.fromkeys(s["rule"].replace("\t", " ") for s in sources))
        sys.stdout.write(
            "%s\t%s\t%s\t%s\t%s\t%s\n"
            % (dom, verdict, reason, matched_domain, src_ids, rules)
        )
    else:
        sys.stdout.write(json.dumps(res, ensure_ascii=False) + "\n")
    return 0


COMMANDS = {
    "ensure-init": cmd_ensure_init,
    "compile": cmd_compile,
    "status-json": cmd_status_json,
    "list-tsv": cmd_list_tsv,
    "preset-toggle": cmd_preset_toggle,
    "source-toggle": cmd_source_toggle,
    "source-add": cmd_source_add,
    "source-remove": cmd_source_remove,
    "curl-config": cmd_curl_config,
    "install-list": cmd_install_list,
    "record-error": cmd_record_error,
    "custom-set": cmd_custom_set,
    "test-domain": cmd_test_domain,
}


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if not argv or argv[0] not in COMMANDS:
        _err("Usage: filters.py <%s> [args...]" % "|".join(sorted(COMMANDS)))
        return 2
    cmd = argv[0]
    try:
        return COMMANDS[cmd](argv[1:])
    except FilterError as exc:
        _err("%s: %s" % (exc.code, exc.message))
        if exc.code in ("not_found", "not_preset"):
            return 2
        if exc.code in ("is_preset", "duplicate_url"):
            return 3
        if exc.code == "html_response":
            return 4
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
