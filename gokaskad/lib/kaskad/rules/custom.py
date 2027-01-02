"""Custom domain and CIDR lists ([q23], Wave 2 Stream 2A): local manual lists (applied immediately offline) and
remote HTTPS lists (opencck, GitHub raw) with strict SSRF protection, DNS-pinned TLS connections, bounded size and
line count, strict domain/CIDR validation (zero broken lines), SHA-256 verification, ⚠РФ content scan, and atomic
``current -> previous`` versioned storage under ``<rules_dir>/custom/<id>/``.
"""

import hashlib
import http.client
import ipaddress
import json
import os
import re
import shutil
import socket
import ssl
import time
import urllib.parse

from .. import state as kstate
from .. import util
from ..errors import CONFLICT, ERROR, USAGE, KaskadError
from ..i18n import tr
from . import lists, rfmark, store

CUSTOM_DIR = "custom"
STATE_KEY = "rules_custom_lists"
SCHEMA = 1
META_FILE = "meta.json"
ENTRIES_FILE = "entries.json"
RAW_FILE = "raw.txt"
VERSIONS = "versions"
CURRENT = "current"
PREVIOUS = "previous"

MAX_LISTS = 64
MAX_NAME = 64
MAX_BYTES = 2 << 20                  # 2 MB cap per list payload
MAX_LINES = 50000                    # max lines per file
MAX_ENTRIES = 25000                  # max unique domains + CIDRs per list
MAX_REDIRECTS = 5
TIMEOUT = 15                         # s per socket op
DEADLINE = 45                        # s total per remote fetch
CHUNK = 64 << 10

_LIST_ID = re.compile(r"^cl-[0-9a-f]{8}$")
_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_LABEL = r"[a-z0-9_](?:[a-z0-9_-]{0,61}[a-z0-9_])?"
_TLD = re.compile(r"^(?:[a-z]{2,63}|xn--[a-z0-9]{2,59})$")
_STRICT_DOMAIN = re.compile(r"^(?=.{1,253}$)%s(?:\.%s)+$" % (_LABEL, _LABEL))

_NAT64 = (
    ipaddress.IPv6Network("64:ff9b::/96"),
    ipaddress.IPv6Network("64:ff9b:1::/48"),
)
_CGNAT4 = ipaddress.IPv4Network("100.64.0.0/10")
_RFC1918 = (
    ipaddress.IPv4Network("10.0.0.0/8"),
    ipaddress.IPv4Network("172.16.0.0/12"),
    ipaddress.IPv4Network("192.168.0.0/16"),
)
_TEST_NETS4 = (
    ipaddress.IPv4Network("192.0.2.0/24"),
    ipaddress.IPv4Network("198.51.100.0/24"),
    ipaddress.IPv4Network("203.0.113.0/24"),
)
_ULA6 = ipaddress.IPv6Network("fc00::/7")
_FORBIDDEN_DOMAINS = frozenset(("localhost", "localhost.localdomain", "broadcasthost"))
_FORBIDDEN_TLDS = frozenset(("local", "localhost", "internal", "invalid", "lan", "home", "arpa"))


def valid_list_id(lid):
    return isinstance(lid, str) and bool(_LIST_ID.match(lid))


def _require_id(lid):
    if not valid_list_id(lid):
        raise KaskadError(tr("rules.custom.bad_id", id=repr(lid)), code=USAGE)
    return lid


def clean_list_name(name):
    s = kstate.clean_name(name if isinstance(name, str) else "")
    if not s or len(s) > MAX_NAME:
        raise KaskadError(tr("rules.custom.bad_name", max=MAX_NAME), code=USAGE)
    return s


def _custom_root():
    return os.path.join(store.root(), CUSTOM_DIR)


def _list_dir(lid):
    _require_id(lid)
    return os.path.join(_custom_root(), lid)


def _fsync_dir(path):
    try:
        fd = os.open(path, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)


def _swap_link(base_dir, link_name, target_rel):
    link = os.path.join(base_dir, link_name)
    tmp = "%s.new-%s" % (link, os.urandom(3).hex())
    try:
        os.symlink(target_rel, tmp)
        os.rename(tmp, link)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


# ── Strict Domain / CIDR Entry Validation ──────────────────────────────────

def normalize_domain_token(token):
    """Validate a strict DNS domain name (2+ labels, valid TLD, no local/reserved suffixes). Returns lower-case domain
    or None."""
    if not isinstance(token, str):
        return None
    s = token.strip().lower()
    for prefix in ("domain:", "full:", "*.", "."):
        if s.startswith(prefix):
            s = s[len(prefix):]
            break
    if s.endswith("."):
        s = s[:-1]
    if not s or not _STRICT_DOMAIN.match(s):
        return None
    if s in _FORBIDDEN_DOMAINS:
        return None
    tld = s.rsplit(".", 1)[-1]
    if not _TLD.match(tld) or tld in _FORBIDDEN_TLDS:
        return None
    return s


def _normalize_cidr_token(token):
    """Validate an IPv4 or IPv6 address/CIDR for routing rules. Rejects private LAN, loopback, link-local, multicast,
    unspecified, and overly wide prefixes (< /8 IPv4, < /19 IPv6). Allows RFC 5737 TEST-NET ranges for offline tests."""
    if not isinstance(token, str) or "%" in token or any(c.isspace() for c in token):
        return None, None
    if ":" not in token and not re.match(r"^\d{1,3}(?:\.\d{1,3}){3}(?:/\d{1,2})?$", token):
        return None, None
    try:
        net = ipaddress.ip_network(token, strict=False)
    except ValueError:
        return None, None
    if net.version == 4:
        if net.prefixlen < lists.MIN_PREFIX4:
            return None, None
        na = net.network_address
        if na.is_loopback or na.is_link_local or na.is_multicast or na.is_unspecified:
            return None, None
        if any(net.overlaps(p) for p in _RFC1918) or net.overlaps(_CGNAT4):
            return None, None
        if not na.is_global and not any(net.subnet_of(t) for t in _TEST_NETS4):
            return None, None
        return 4, str(net)
    if net.prefixlen < lists.MIN_PREFIX6 or not net.subnet_of(lists.GLOBAL6):
        return None, None
    na6 = net.network_address
    if na6.is_loopback or na6.is_link_local or na6.is_multicast or na6.is_unspecified or net.overlaps(_ULA6):
        return None, None
    if getattr(na6, "ipv4_mapped", None) is not None or any(net.overlaps(n6) for n6 in _NAT64):
        return None, None
    return 6, str(net)


def _scan_rf_orgs(domains):
    try:
        reg = rfmark.default()
    except KaskadError:
        return []
    orgs = []
    seen = set()
    for d in domains:
        org = reg.org_of(d)
        if org and org not in seen:
            seen.add(org)
            orgs.append(org)
    return orgs


_JSON_STRUCT_KEYS = (
    "domains", "domain", "domain_suffix",
    "cidr4", "cidrs4", "cidr6", "cidrs6", "cidrs", "ip_cidr", "subnets",
    "ip4", "ip6", "ips",
    "entries", "items", "hosts",
)
_HTML_HEAD_RE = re.compile(r"^\s*(?:<!doctype\s+html|<html[\s>])", re.IGNORECASE)
_GH_BLOB_RE = re.compile(r"^/([^/]+)/([^/]+)/(?:blob|raw)/([^/]+)/(.+)$")


def normalize_remote_list_url(url):
    """Normalize friendly GitHub file links and OpenCCK locale paths into direct Raw / JSON API HTTPS URLs."""
    s = str(url or "").strip()
    if not s:
        return s
    if "://" not in s and not s.startswith("/") and "." in s.split("/", 1)[0]:
        s = "https://" + s
    try:
        u = urllib.parse.urlsplit(s)
    except ValueError:
        return s
    host = (u.hostname or "").lower()
    if host == "github.com" and u.scheme.lower() == "https":
        m = _GH_BLOB_RE.match(u.path or "")
        if m:
            raw_path = "/%s/%s/%s/%s" % (m.group(1), m.group(2), m.group(3), m.group(4))
            return urllib.parse.urlunsplit(("https", "raw.githubusercontent.com", raw_path, u.query, ""))
    if host == "iplist.opencck.org" and u.scheme.lower() == "https":
        path = u.path or "/"
        q_pairs = urllib.parse.parse_qsl(u.query, keep_blank_values=True)
        q_keys = {k.lower() for k, _v in q_pairs}
        if path.rstrip("/") in ("/ru", "/en"):
            path = "/"
        if q_pairs and "format" not in q_keys:
            q_pairs.insert(0, ("format", "json"))
        if path != (u.path or "/") or ("format" not in q_keys and q_pairs):
            return urllib.parse.urlunsplit(("https", u.netloc, path, urllib.parse.urlencode(q_pairs), ""))
    return s


def _collect_json_strings(obj, out, depth=0):
    if depth > 6:
        return
    if isinstance(obj, list):
        for item in obj:
            if isinstance(item, str):
                out.append(item)
            elif isinstance(item, dict):
                _collect_json_strings(item, out, depth + 1)
            else:
                raise KaskadError(tr("rules.custom.bad_entries"), code=USAGE)
        return
    if not isinstance(obj, dict):
        raise KaskadError(tr("rules.custom.bad_entries"), code=USAGE)

    # 1. sing-box rule-set JSON: {"version": 1, "rules": [{"domain": [...], "domain_suffix": [...], "ip_cidr": [...]}]}
    if isinstance(obj.get("rules"), list):
        for r in obj["rules"]:
            if isinstance(r, dict):
                for rk in ("domain", "domain_suffix", "ip_cidr"):
                    rv = r.get(rk)
                    if isinstance(rv, list):
                        _collect_json_strings(rv, out, depth + 1)
                    elif isinstance(rv, str):
                        out.append(rv)
        return

    # 2. Structured object (OpenCCK site dict or generic {"domains": [...], "cidr4": [...]}).
    # Prefer aggregated cidr4/cidr6 over unaggregated ip4/ip6 when cidr4/cidr6 is non-empty.
    has_struct = any(isinstance(obj.get(k), list) for k in _JSON_STRUCT_KEYS)
    if has_struct:
        has_c4 = bool(obj.get("cidr4") or obj.get("cidrs4"))
        has_c6 = bool(obj.get("cidr6") or obj.get("cidrs6"))
        for k in _JSON_STRUCT_KEYS:
            if k == "ip4" and has_c4:
                continue
            if k == "ip6" and has_c6:
                continue
            val = obj.get(k)
            if isinstance(val, list):
                _collect_json_strings(val, out, depth + 1)
        return

    # 3. OpenCCK site-map object: {"chatgpt.com": [...]} or {"youtube.com": {"domains": [...], "cidr4": [...]}}
    for val in obj.values():
        if isinstance(val, (list, dict)):
            _collect_json_strings(val, out, depth + 1)


def _expand_json_ip_tokens(token):
    """For structured JSON feeds (e.g. OpenCCK), split IPv4 /7 blocks into two /8 blocks and return ('skip', []) for
    out-of-range IP literals (such as upstream non-2000::/3 IPv6 typos) while leaving non-IP tokens for strict domain
    validation."""
    s = token.strip()
    if not s or "%" in s or any(c.isspace() for c in s):
        return ("check", [s])
    fam, cidr = _normalize_cidr_token(s)
    if fam in (4, 6):
        return ("ok", [(fam, cidr)])
    looks_ip = (":" in s) or bool(re.match(r"^\d{1,3}(?:\.\d{1,3}){3}(?:/\d{1,2})?$", s))
    if not looks_ip:
        return ("check", [s])
    try:
        net = ipaddress.ip_network(s, strict=False)
    except ValueError:
        return ("bad", [s])
    if net.version == 4 and net.prefixlen == 7:
        expanded = []
        for sub in net.subnets(new_prefix=8):
            sf, sc = _normalize_cidr_token(str(sub))
            if sf == 4:
                expanded.append((4, sc))
        if expanded:
            return ("ok", expanded)
    return ("skip", [])


def parse_entries(raw):
    """Parse and strictly validate custom list entries (bytes, multiline Raw str, list of str, or JSON array/object
    such as OpenCCK ``?format=json`` / GitHub JSON / sing-box rule-set JSON).
    Raises KaskadError(USAGE) on size/line overflow, invalid UTF-8, HTML page, malformed entry, or empty list.
    Returns {"domains": [...], "cidrs4": [...], "cidrs6": [...], "rf_orgs": [...], "raw": str, "sha256": str}."""
    if isinstance(raw, list):
        if not all(isinstance(x, str) for x in raw):
            raise KaskadError(tr("rules.custom.bad_entries"), code=USAGE)
        text = "\n".join(raw)
        raw_bytes = text.encode("utf-8")
    elif isinstance(raw, bytes):
        raw_bytes = raw
        if len(raw_bytes) > MAX_BYTES:
            raise KaskadError(tr("rules.custom.too_big", kb=MAX_BYTES >> 10), code=USAGE)
        try:
            text = raw_bytes.decode("utf-8")
        except UnicodeDecodeError:
            raise KaskadError(tr("rules.custom.not_utf8"), code=USAGE)
    elif isinstance(raw, str):
        raw_bytes = raw.encode("utf-8")
        if len(raw_bytes) > MAX_BYTES:
            raise KaskadError(tr("rules.custom.too_big", kb=MAX_BYTES >> 10), code=USAGE)
        text = raw
    else:
        raise KaskadError(tr("rules.custom.bad_entries"), code=USAGE)

    if "\x00" in text:
        raise KaskadError(tr("rules.custom.bad_line", line=1, text="NUL"), code=USAGE)
    if _HTML_HEAD_RE.match(text):
        raise KaskadError(tr("rules.custom.html_page"), code=USAGE)

    stripped_lead = text.lstrip()
    is_json_payload = not isinstance(raw, list) and stripped_lead.startswith(("{", "["))

    domains = set()
    cidrs4 = set()
    cidrs6 = set()
    clean_lines = []

    if is_json_payload:
        try:
            json_obj = json.loads(text)
        except ValueError as exc:
            raise KaskadError(tr("rules.custom.bad_line", line=1, text=("JSON: %s" % str(exc))[:64]), code=USAGE)
        tokens = []
        _collect_json_strings(json_obj, tokens)
        if len(tokens) > MAX_LINES * 2:
            raise KaskadError(tr("rules.custom.too_many_lines", max=MAX_LINES), code=USAGE)
        for idx, raw_tok in enumerate(tokens, 1):
            code_part = str(raw_tok or "").strip()
            if not code_part:
                continue
            if any(ord(ch) < 32 or ord(ch) == 127 or ch.isspace() for ch in code_part):
                raise KaskadError(tr("rules.custom.bad_line", line=idx, text=code_part[:64]), code=USAGE)
            status, ip_items = _expand_json_ip_tokens(code_part)
            if status == "ok":
                for fam, cidr in ip_items:
                    if fam == 4:
                        cidrs4.add(cidr)
                    else:
                        cidrs6.add(cidr)
                    clean_lines.append(cidr)
            elif status == "skip":
                continue
            elif status == "bad":
                raise KaskadError(tr("rules.custom.bad_line", line=idx, text=code_part[:64]), code=USAGE)
            else:
                dom = normalize_domain_token(code_part)
                if dom is None:
                    raise KaskadError(tr("rules.custom.bad_line", line=idx, text=code_part[:64]), code=USAGE)
                domains.add(dom)
                clean_lines.append(dom)
            if len(domains) + len(cidrs4) + len(cidrs6) > MAX_ENTRIES:
                raise KaskadError(tr("rules.custom.too_many_entries", max=MAX_ENTRIES), code=USAGE)
    else:
        lines = text.splitlines()
        if len(lines) > MAX_LINES:
            raise KaskadError(tr("rules.custom.too_many_lines", max=MAX_LINES), code=USAGE)
        for idx, raw_line in enumerate(lines, 1):
            code_part = raw_line.split("#", 1)[0].strip()
            if not code_part:
                continue
            if any(ord(ch) < 32 or ord(ch) == 127 or ch.isspace() for ch in code_part):
                raise KaskadError(tr("rules.custom.bad_line", line=idx, text=code_part[:64]), code=USAGE)
            fam, cidr = _normalize_cidr_token(code_part)
            if fam == 4:
                cidrs4.add(cidr)
                clean_lines.append(cidr)
            elif fam == 6:
                cidrs6.add(cidr)
                clean_lines.append(cidr)
            else:
                dom = normalize_domain_token(code_part)
                if dom is None:
                    raise KaskadError(tr("rules.custom.bad_line", line=idx, text=code_part[:64]), code=USAGE)
                domains.add(dom)
                clean_lines.append(dom)
            if len(domains) + len(cidrs4) + len(cidrs6) > MAX_ENTRIES:
                raise KaskadError(tr("rules.custom.too_many_entries", max=MAX_ENTRIES), code=USAGE)

    if not domains and not cidrs4 and not cidrs6:
        raise KaskadError(tr("rules.custom.empty"), code=USAGE)

    sorted_domains = lists.minimal(domains) if domains else []
    sorted_c4 = sorted(cidrs4, key=lambda c: (int(ipaddress.IPv4Network(c).network_address),
                                              ipaddress.IPv4Network(c).prefixlen))
    sorted_c6 = sorted(cidrs6, key=lambda c: (int(ipaddress.IPv6Network(c).network_address),
                                              ipaddress.IPv6Network(c).prefixlen))
    canonical_raw = "\n".join(clean_lines) + "\n"
    sha = hashlib.sha256(raw_bytes if isinstance(raw, bytes) else canonical_raw.encode("utf-8")).hexdigest()
    return {
        "domains": sorted_domains,
        "domains_total": len(domains),
        "cidrs4": sorted_c4,
        "cidrs6": sorted_c6,
        "rf_orgs": _scan_rf_orgs(sorted_domains),
        "raw": canonical_raw,
        "sha256": sha,
    }


# ── SSRF Guard & DNS-Pinned HTTPS Fetcher ──────────────────────────────────

def _resolve_host(host):
    infos = socket.getaddrinfo(host, 443, proto=socket.IPPROTO_TCP)
    out = []
    for ai in infos:
        addr = ai[4][0]
        if addr not in out:
            out.append(addr)
    return out


def validate_public_ip(addr_text):
    """Strictly verify that an IPv4 or IPv6 address is global public unicast (rejects private, loopback, link-local,
    cloud metadata 169.254.169.254 / 100.100.100.200 / fd00:ec2::254, CGNAT, NAT64, 6to4/teredo private, multicast)."""
    s = str(addr_text or "").strip()
    if not s or "%" in s:
        raise KaskadError(tr("rules.custom.ssrf_blocked", reason="invalid IP"), code=USAGE)
    try:
        ip = ipaddress.ip_address(s)
    except ValueError:
        raise KaskadError(tr("rules.custom.ssrf_blocked", reason="invalid IP"), code=USAGE)

    checks = [ip]
    mapped = getattr(ip, "ipv4_mapped", None)
    if mapped is not None:
        checks.append(mapped)
    sixtofour = getattr(ip, "sixtofour", None)
    if sixtofour is not None:
        checks.append(sixtofour)
    teredo = getattr(ip, "teredo", None)
    if teredo is not None:
        checks.extend(teredo)

    for candidate in checks:
        if (not candidate.is_global
                or candidate.is_private
                or candidate.is_loopback
                or candidate.is_link_local
                or candidate.is_multicast
                or candidate.is_reserved
                or candidate.is_unspecified):
            raise KaskadError(tr("rules.custom.ssrf_blocked", reason="non-global address"), code=USAGE)
        if candidate.version == 4 and candidate in _CGNAT4:
            raise KaskadError(tr("rules.custom.ssrf_blocked", reason="CGNAT/metadata address"), code=USAGE)
        if candidate.version == 6 and (any(candidate in n for n in _NAT64) or candidate in _ULA6):
            raise KaskadError(tr("rules.custom.ssrf_blocked", reason="NAT64/ULA address"), code=USAGE)
    return str(ip)


def validate_remote_url(url, resolve=None):
    """Validate an HTTPS URL and resolve + verify all its A/AAAA addresses against SSRF.
    Returns (normalized_url, host, port, validated_ips)."""
    resolve = resolve or _resolve_host
    s = str(url or "").strip()
    if not s or len(s) > 1024 or any(ord(c) < 33 or ord(c) >= 127 for c in s):
        raise KaskadError(tr("rules.custom.bad_url"), code=USAGE)
    try:
        u = urllib.parse.urlsplit(s)
        port = u.port
    except ValueError:
        raise KaskadError(tr("rules.custom.bad_url"), code=USAGE)
    if u.scheme.lower() != "https":
        raise KaskadError(tr("rules.custom.https_only"), code=USAGE)
    if u.username is not None or u.password is not None or "@" in u.netloc or not u.hostname:
        raise KaskadError(tr("rules.custom.bad_url"), code=USAGE)
    if port not in (None, 443):
        raise KaskadError(tr("rules.custom.bad_port"), code=USAGE)
    host = u.hostname
    if "%" in host or host.lower() in _FORBIDDEN_DOMAINS or host.lower().endswith(".local"):
        raise KaskadError(tr("rules.custom.ssrf_blocked", reason="local host"), code=USAGE)
    try:
        lit_ip = ipaddress.ip_address(host)
        raw_ips = [str(lit_ip)]
    except ValueError:
        if ":" in host or not _STRICT_DOMAIN.match(host.lower().rstrip(".")):
            raise KaskadError(tr("rules.custom.bad_url"), code=USAGE)
        try:
            raw_ips = resolve(host)
        except (OSError, UnicodeError, ValueError) as e:
            raise KaskadError(tr("rules.custom.fetch_failed", reason=str(e)[:120]), code=USAGE)
    if not raw_ips:
        raise KaskadError(tr("rules.custom.fetch_failed", reason="unresolved host"), code=USAGE)
    valid_ips = [validate_public_ip(a) for a in raw_ips]
    return s, host, 443, valid_ips


class PinnedHTTPSConnection(http.client.HTTPSConnection):
    """Connects raw TCP socket directly to SSRF-validated ``pinned_ip`` (eliminating DNS-rebinding TOCTOU) while
    verifying TLS certificate & SNI against original ``host``."""

    def __init__(self, host, pinned_ip, port=443, timeout=TIMEOUT, context=None):
        clean_ip = validate_public_ip(pinned_ip)
        super(PinnedHTTPSConnection, self).__init__(
            host, port=port, timeout=timeout, context=context or ssl.create_default_context()
        )
        self.pinned_ip = clean_ip
        self._pinned_ip = clean_ip
        self._sni_host = host

    def connect(self):
        af = socket.AF_INET6 if ":" in self.pinned_ip else socket.AF_INET
        raw_sock = socket.socket(af, socket.SOCK_STREAM)
        raw_sock.settimeout(self.timeout)
        try:
            raw_sock.connect((self.pinned_ip, self.port))
            self.sock = self._context.wrap_socket(raw_sock, server_hostname=self._sni_host)
        except BaseException:
            try:
                raw_sock.close()
            except OSError:
                pass
            raise


_PinnedHTTPSConnection = PinnedHTTPSConnection


def fetch_remote_bytes(url, resolve=None, opener=None, timeout=TIMEOUT, deadline=DEADLINE, max_bytes=MAX_BYTES):
    """Fetch HTTPS bytes with SSRF guard on initial URL and every redirect hop, size cap, and deadline.
    ``opener(url, host, pinned_ip, timeout)`` may be injected by unit tests; defaults to DNS-pinned HTTPS."""
    cur_url = str(url or "").strip()
    start = time.monotonic()
    for _hop in range(MAX_REDIRECTS + 1):
        norm_url, host, port, valid_ips = validate_remote_url(cur_url, resolve=resolve)
        u = urllib.parse.urlsplit(norm_url)
        path_q = (u.path or "/") + (("?" + u.query) if u.query else "")
        if opener is not None:
            status, headers, body_iter = opener(norm_url, host, valid_ips[0], timeout)
            out = bytearray()
            cl = headers.get("Content-Length") or headers.get("content-length")
            if cl and str(cl).isdigit() and int(cl) > max_bytes:
                raise KaskadError(tr("rules.custom.too_big", kb=max_bytes >> 10), code=USAGE)
            for chunk in body_iter:
                if not chunk:
                    continue
                out += chunk
                if len(out) > max_bytes:
                    raise KaskadError(tr("rules.custom.too_big", kb=max_bytes >> 10), code=USAGE)
                if time.monotonic() - start > deadline:
                    raise KaskadError(tr("rules.fetch.deadline", sec=deadline), code=USAGE)
            if status in (301, 302, 303, 307, 308):
                loc = headers.get("Location") or headers.get("location")
                if not loc:
                    raise KaskadError(tr("rules.custom.fetch_failed", reason="empty redirect"), code=USAGE)
                cur_url = urllib.parse.urljoin(norm_url, loc)
                continue
            if status != 200:
                raise KaskadError(tr("rules.custom.fetch_failed", reason="HTTP %d" % status), code=USAGE)
            return bytes(out), norm_url

        conn = None
        last_err = None
        for cand_ip in valid_ips:
            c = PinnedHTTPSConnection(host, cand_ip, port=port, timeout=timeout)
            try:
                c.connect()
                conn = c
                break
            except (OSError, ssl.SSLError) as e:
                last_err = e
                try:
                    c.close()
                except Exception:                   # noqa: BLE001
                    pass
        if conn is None:
            raise KaskadError(tr("rules.custom.fetch_failed", reason=str(last_err or "connect failed")[:120]),
                              code=USAGE)
        try:
            conn.request("GET", path_q, headers={
                "Host": host,
                "User-Agent": "Kaskad (rules-custom)",
                "Accept": "application/json, text/plain, */*",
                "Connection": "close",
            })
            resp = conn.getresponse()
            if resp.status in (301, 302, 303, 307, 308):
                loc = resp.getheader("Location")
                resp.read(1024)
                if not loc:
                    raise KaskadError(tr("rules.custom.fetch_failed", reason="empty redirect"), code=USAGE)
                cur_url = urllib.parse.urljoin(norm_url, loc)
                continue
            if resp.status != 200:
                raise KaskadError(tr("rules.custom.fetch_failed", reason="HTTP %d" % resp.status), code=USAGE)
            cl = resp.getheader("Content-Length")
            if cl and cl.isdigit() and int(cl) > max_bytes:
                raise KaskadError(tr("rules.custom.too_big", kb=max_bytes >> 10), code=USAGE)
            out = bytearray()
            while True:
                chunk = resp.read(CHUNK)
                if not chunk:
                    break
                out += chunk
                if len(out) > max_bytes:
                    raise KaskadError(tr("rules.custom.too_big", kb=max_bytes >> 10), code=USAGE)
                if time.monotonic() - start > deadline:
                    raise KaskadError(tr("rules.fetch.deadline", sec=deadline), code=USAGE)
            return bytes(out), norm_url
        except KaskadError:
            raise
        except (OSError, http.client.HTTPException, ssl.SSLError, ValueError) as e:
            raise KaskadError(tr("rules.custom.fetch_failed", reason=str(e)[:120]), code=USAGE)
        finally:
            try:
                conn.close()
            except Exception:                       # noqa: BLE001
                pass
    raise KaskadError(tr("rules.fetch.redirects"), code=USAGE)


def normalize_pin_sha256(val):
    if val is None or val == "":
        return None
    if not isinstance(val, str):
        raise KaskadError(tr("rules.custom.bad_sha"), code=USAGE)
    s = val.strip().lower()
    if s.startswith("sha256:"):
        s = s[7:].strip()
    if not _SHA256.match(s):
        raise KaskadError(tr("rules.custom.bad_sha"), code=USAGE)
    return s


# ── Atomic Versioned Store per Custom List (current -> previous) ───────────

def _valid_version_dir(vpath):
    raw_meta = util.read_text(os.path.join(vpath, META_FILE))
    if not raw_meta:
        return None
    try:
        meta = json.loads(raw_meta)
    except ValueError:
        return None
    if not isinstance(meta, dict) or meta.get("schema") != SCHEMA or not isinstance(meta.get("files"), dict):
        return None
    for fname, frec in meta["files"].items():
        if fname != os.path.basename(fname) or not isinstance(frec, dict):
            return None
        fpath = os.path.join(vpath, fname)
        try:
            with open(fpath, "rb") as f:
                data = f.read(MAX_BYTES + 65536)
        except OSError:
            return None
        if len(data) != frec.get("size") or hashlib.sha256(data).hexdigest() != frec.get("sha256"):
            return None
    return meta


def _load_link(lid, link_name):
    ldir = _list_dir(lid)
    link = os.path.join(ldir, link_name)
    try:
        target = os.readlink(link)
    except OSError:
        return None, None
    vpath = os.path.normpath(os.path.join(ldir, target))
    if os.path.dirname(vpath) != os.path.join(ldir, VERSIONS):
        return None, None
    meta = _valid_version_dir(vpath)
    if meta is None:
        return None, None
    return vpath, meta


def commit_list_version(lid, parsed):
    """Atomically write a new version of custom list ``lid`` and swap ``current`` (moving old valid ``current`` to
    ``previous``). Returns version metadata dict."""
    ldir = _list_dir(lid)
    vroot = os.path.join(ldir, VERSIONS)
    util.ensure_dir(vroot, 0o700)
    vid = "%s-%s" % (util.stamp(), os.urandom(3).hex())
    tmp = os.path.join(vroot, ".new-" + vid)
    final = os.path.join(vroot, vid)
    entries_doc = {
        "domains": parsed["domains"],
        "cidrs4": parsed["cidrs4"],
        "cidrs6": parsed["cidrs6"],
        "rf_orgs": parsed["rf_orgs"],
    }
    entries_bytes = (json.dumps(entries_doc, sort_keys=True, separators=(",", ":")) + "\n").encode("utf-8")
    raw_bytes = parsed["raw"].encode("utf-8")
    files = {ENTRIES_FILE: entries_bytes, RAW_FILE: raw_bytes}
    meta = {
        "schema": SCHEMA,
        "version": vid,
        "updated_at": util.now_iso(),
        "payload_sha256": parsed["sha256"],
        "domains_count": len(parsed["domains"]),
        "cidrs4_count": len(parsed["cidrs4"]),
        "cidrs6_count": len(parsed["cidrs6"]),
        "rf_orgs": list(parsed["rf_orgs"]),
        "files": {},
    }
    try:
        os.mkdir(tmp, 0o700)
        for fname, data in sorted(files.items()):
            util.atomic_write(os.path.join(tmp, fname), data, 0o600)
            meta["files"][fname] = {"size": len(data), "sha256": hashlib.sha256(data).hexdigest()}
        util.atomic_write(os.path.join(tmp, META_FILE), util.json_text(meta), 0o600)
        _fsync_dir(tmp)
        os.rename(tmp, final)
        _fsync_dir(vroot)
    except BaseException:
        shutil.rmtree(tmp, ignore_errors=True)
        raise

    old_rel = None
    try:
        old_rel = os.readlink(os.path.join(ldir, CURRENT))
    except OSError:
        pass
    if old_rel:
        old_path = os.path.normpath(os.path.join(ldir, old_rel))
        if os.path.dirname(old_path) == vroot and _valid_version_dir(old_path) is not None:
            _swap_link(ldir, PREVIOUS, old_rel)
    _swap_link(ldir, CURRENT, os.path.join(VERSIONS, vid))
    _fsync_dir(ldir)
    _gc_list_versions(ldir)
    return meta


def _gc_list_versions(ldir):
    keep = set()
    for name in (CURRENT, PREVIOUS):
        try:
            keep.add(os.path.basename(os.path.normpath(os.readlink(os.path.join(ldir, name)))))
        except OSError:
            pass
    vroot = os.path.join(ldir, VERSIONS)
    try:
        names = os.listdir(vroot)
    except OSError:
        return
    for n in names:
        if n not in keep:
            shutil.rmtree(os.path.join(vroot, n), ignore_errors=True)


def load_list_data(lid):
    """Load active payload of custom list ``lid`` (``current``, else fallback ``previous``).
    Returns {"domains", "cidrs4", "cidrs6", "rf_orgs", "raw", "meta", "fallback"} or None."""
    _require_id(lid)
    vpath, meta = _load_link(lid, CURRENT)
    fallback = False
    if vpath is None:
        vpath, meta = _load_link(lid, PREVIOUS)
        fallback = vpath is not None
    if vpath is None:
        return None
    try:
        entries_raw = util.read_text(os.path.join(vpath, ENTRIES_FILE))
        doc = json.loads(entries_raw) if entries_raw else {}
        raw_txt = util.read_text(os.path.join(vpath, RAW_FILE)) or ""
    except (OSError, ValueError):
        return None
    if not isinstance(doc, dict):
        return None
    return {
        "domains": list(doc.get("domains") or []),
        "cidrs4": list(doc.get("cidrs4") or []),
        "cidrs6": list(doc.get("cidrs6") or []),
        "rf_orgs": list(doc.get("rf_orgs") or []),
        "raw": raw_txt,
        "meta": meta,
        "fallback": fallback,
    }


def remove_list_store(lid):
    if not valid_list_id(lid):
        return
    shutil.rmtree(_list_dir(lid), ignore_errors=True)


# ── State Accessors & CRUD Helpers ─────────────────────────────────────────

def stored_lists(st):
    """Validated list of custom list records in ``st['gateway']['rules_custom_lists']``."""
    gw = (st or {}).get("gateway") if isinstance(st, dict) else None
    raw = gw.get(STATE_KEY) if isinstance(gw, dict) else None
    if not isinstance(raw, list):
        return []
    out = []
    seen = set()
    for item in raw:
        if not isinstance(item, dict):
            continue
        lid = item.get("id")
        if not valid_list_id(lid) or lid in seen:
            continue
        seen.add(lid)
        raw_kind = item.get("kind") or item.get("source")
        kind = "remote" if raw_kind in ("remote", "https") else "manual"
        pending_orgs = [str(o) for o in (item.get("rf_pending_orgs") or []) if isinstance(o, str)]
        out.append({
            "id": lid,
            "name": str(item.get("name") or lid)[:MAX_NAME],
            "kind": kind,
            "source": "https" if kind == "remote" else "manual",
            "url": str(item.get("url") or "") if kind == "remote" else None,
            "pin_sha256": item.get("pin_sha256") if isinstance(item.get("pin_sha256"), str) else None,
            "sha256": item.get("sha256") if isinstance(item.get("sha256"), str) else None,
            "auto_update": bool(item.get("auto_update", kind == "remote")),
            "domains_count": int(item.get("domains_count") or 0),
            "cidrs_count": int(item.get("cidrs_count") or 0),
            "rf_orgs": [str(o) for o in (item.get("rf_orgs") or []) if isinstance(o, str)],
            "rf_pending": bool(item.get("rf_pending")) or bool(pending_orgs),
            "rf_pending_orgs": pending_orgs,
            "preview": [str(x) for x in (item.get("preview") or [])[:8] if isinstance(x, str)],
            "updated_at": item.get("updated_at") if isinstance(item.get("updated_at"), str) else None,
            "last_error": item.get("last_error") if isinstance(item.get("last_error"), str) else None,
        })
    return out


def view_lists(st, include_entries=False):
    """Hydrated custom lists for API responses."""
    items = stored_lists(st)
    out = []
    for rec in items:
        data = load_list_data(rec["id"])
        row = dict(rec)
        if data is not None:
            meta = data["meta"]
            row["sha256"] = meta.get("payload_sha256") or row["sha256"]
            row["sha256_ok"] = bool(row["sha256"]) and (not row["pin_sha256"] or row["sha256"] == row["pin_sha256"])
            row["domains_count"] = len(data["domains"])
            row["cidrs_count"] = len(data["cidrs4"]) + len(data["cidrs6"])
            row["entries_count"] = row["domains_count"] + row["cidrs_count"]
            row["rf_orgs"] = list(data["rf_orgs"])
            row["preview"] = (data["domains"] + data["cidrs4"] + data["cidrs6"])[:8]
            row["fallback"] = bool(data["fallback"])
            row["updated_at"] = meta.get("updated_at") or row["updated_at"]
            if include_entries:
                row["entries"] = data["raw"]
                row["domains"] = data["domains"]
                row["cidrs4"] = data["cidrs4"]
                row["cidrs6"] = data["cidrs6"]
        else:
            row["sha256_ok"] = False
            row["entries_count"] = row["domains_count"] + row["cidrs_count"]
            row["fallback"] = False
            if include_entries:
                row["entries"] = ""
                row["domains"] = []
                row["cidrs4"] = []
                row["cidrs6"] = []
        row["rf_marked"] = bool(row["rf_orgs"])
        from . import priority as prio
        if row["rf_orgs"] and prio.list_has_active_nonblock_rule(st, row["id"]):
            uncov = prio.uncovered_rf_orgs(st, row["rf_orgs"])
            row["rf_pending_orgs"] = uncov
            row["rf_pending"] = bool(uncov)
        else:
            row["rf_pending_orgs"] = []
            row["rf_pending"] = False
        out.append(row)
    return out


def get_list(st, lid, include_entries=True):
    _require_id(lid)
    for row in view_lists(st, include_entries=include_entries):
        if row["id"] == lid:
            return row
    return None


def new_list_id(existing_ids):
    for _ in range(32):
        cand = "cl-" + os.urandom(4).hex()
        if cand not in existing_ids:
            return cand
    raise KaskadError("custom list id collision", code=ERROR)


def prepare_payload(kind, entries=None, url=None, pin_sha256=None, resolve=None, opener=None,
                    timeout=TIMEOUT, deadline=DEADLINE):
    """Validate and parse list payload BEFORE acquiring the state lock (no network I/O under state lock!)."""
    if kind == "https":
        kind = "remote"
    if kind not in ("manual", "remote"):
        raise KaskadError(tr("rules.custom.bad_kind"), code=USAGE)
    pin = normalize_pin_sha256(pin_sha256)
    if kind == "manual":
        if entries is None:
            raise KaskadError(tr("rules.custom.empty"), code=USAGE)
        parsed = parse_entries(entries)
        if pin and parsed["sha256"] != pin:
            raise KaskadError(tr("rules.custom.sha_mismatch"), code=USAGE)
        return {"kind": "manual", "url": None, "pin_sha256": pin, "parsed": parsed}

    if not isinstance(url, str) or not url.strip():
        raise KaskadError(tr("rules.custom.bad_url"), code=USAGE)
    norm_input_url = normalize_remote_list_url(url.strip())
    raw_bytes, _final_url = fetch_remote_bytes(norm_input_url, resolve=resolve, opener=opener,
                                               timeout=timeout, deadline=deadline)
    actual_sha = hashlib.sha256(raw_bytes).hexdigest()
    if pin and actual_sha != pin:
        raise KaskadError(tr("rules.custom.sha_mismatch"), code=USAGE)
    parsed = parse_entries(raw_bytes)
    parsed["sha256"] = actual_sha
    return {"kind": "remote", "url": norm_input_url, "pin_sha256": pin, "parsed": parsed}


def build_record(lid, name, prepared, auto_update=None, rf_pending=False, rf_pending_orgs=None):
    parsed = prepared["parsed"]
    kind = prepared["kind"]
    p_orgs = [str(o) for o in (rf_pending_orgs or []) if isinstance(o, str)]
    return {
        "id": lid,
        "name": name,
        "kind": kind,
        "source": "https" if kind == "remote" else "manual",
        "url": prepared["url"],
        "pin_sha256": prepared["pin_sha256"],
        "sha256": parsed["sha256"],
        "auto_update": bool(kind == "remote" if auto_update is None else auto_update),
        "domains_count": len(parsed["domains"]),
        "cidrs_count": len(parsed["cidrs4"]) + len(parsed["cidrs6"]),
        "rf_orgs": list(parsed["rf_orgs"]),
        "rf_pending": bool(rf_pending) or bool(p_orgs),
        "rf_pending_orgs": p_orgs,
        "preview": (parsed["domains"] + parsed["cidrs4"] + parsed["cidrs6"])[:8],
        "updated_at": util.now_iso(),
        "last_error": None,
    }
