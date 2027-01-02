#!/usr/bin/env python3
"""goDNS pro — Zero-MITM :443 Async SNI Multiplexer & Proxy Daemon.

100% Python 3 stdlib (`asyncio`). Inspects only the cleartext TLS ClientHello
SNI extension (never terminates or decrypts user TLS):
  - Own domain / IP / empty SNI -> forwards raw TCP stream to internal dnsdist
    DoH listener (`127.0.0.1:<internal_doh_port>`) with HAProxy PROXY Protocol
    v2 header bound from `127.83.78.73` so dnsdist sees real client IPs.
  - Matched target SNI -> verifies strict Client ACL (authorized DNS client
    prefixes from `/run/godns-sni/authorized_clients.json` or `allow_cidrs`),
    resolves real upstream IPs via local `dnsdist` (`127.0.0.1:53`) bound from
    anti-loop source `127.83.78.74` (encrypted DoT/DoH upstream), applies strict
    SSRF filtering, dials direct (Happy Eyeballs) or via optional SOCKS5/WARP
    exit, replays buffered ClientHello, and splices bidirectionally.
  - Unmatched SNI or unauthorized client -> increments `conns_denied` and closes.

Nothing is auto-started on module import; run via CLI `--config` or call
`SNIProxyServer.start()` explicitly in tests.
"""

from __future__ import annotations

import argparse
import asyncio
import collections
import dataclasses
import ipaddress
import json
import logging
import math
import os
import re
import secrets
import signal
import socket
import stat
import struct
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Awaitable, Callable, Mapping, Sequence

# Ensure sibling module `sni_catalog` resolves when launched directly or imported by path
_THIS_DIR = str(Path(__file__).resolve().parent)
if _THIS_DIR not in sys.path:
    sys.path.insert(0, _THIS_DIR)

import sni_catalog  # noqa: E402

LOG = logging.getLogger("godns.sni")

# ── Constants ───────────────────────────────────────────────────────────
MAX_CLIENT_HELLO_BYTES = 65536
MAX_TLS_RECORD_LEN = 18432
TLS_CONTENT_HANDSHAKE = 0x16
TLS_HANDSHAKE_CLIENT_HELLO = 0x01
TLS_EXT_SNI = 0x0000
TLS_EXT_ALPN = 0x0010
TLS_EXT_ECH = 0xFE0D

PROXY_V2_SIG = b"\x0d\x0a\x0d\x0a\x00\x0d\x0aQUIT\n"
PROXY_V2_VER_CMD_PROXY = 0x21
PROXY_V2_FAM_TCP4 = 0x11
PROXY_V2_FAM_TCP6 = 0x21

SPLICE_BUF_BYTES = 65536
WRITE_BUFFER_HIGH = SPLICE_BUF_BYTES * 4
WRITE_BUFFER_LOW = SPLICE_BUF_BYTES
TCP_KEEPALIVE_IDLE_S = 60
TCP_KEEPALIVE_INTVL_S = 15
TCP_KEEPALIVE_CNT = 4
_HAS_ASYNCIO_TIMEOUT = hasattr(asyncio, "timeout")
STATS_COALESCE_BYTES = 262144
STATS_COALESCE_INTERVAL_S = 0.25
DEFAULT_HELLO_TIMEOUT = 10.0
DEFAULT_DIAL_TIMEOUT = 8.0
DEFAULT_IDLE_TIMEOUT = 300.0
DEFAULT_HALF_CLOSE_TIMEOUT = 60.0

DEFAULT_MAX_CONNS = 4096
DEFAULT_MAX_CONNS_PER_CLIENT = 256
DEFAULT_RATE_LIMIT_PER_MIN = 120
RATE_LIMIT_MAX_IPS = 8192
DEFAULT_CGNAT_V4_PREFIXLEN = 24
DEFAULT_CGNAT_MAX_AGE_S = 14400.0
DEFAULT_CGNAT_WIDE_PREFIXLEN = 16
DEFAULT_CGNAT_WIDE_MAX_AGE_S = 1800.0

DNS_CACHE_MAX = 4096
SNI_ROUTE_CACHE_MAX = 4096
DNS_TTL_MIN = 30.0
DNS_TTL_MAX = 600.0
DNS_QUERY_TIMEOUT = 2.5
DEFAULT_DNS_CONCURRENCY = 64

TOP_HOSTS_TRACKED = 200
TOP_HOSTS_EXPORTED = 30
CLIENTS_TRACKED = 500
PRESET_USERS_TRACKED = 100
DIM_SLOT_KEYS_MAX = 2000
BUCKETS_1M_COUNT = 60
BUCKETS_30M_COUNT = 48
BUCKETS_1H_COUNT = 720
DIM_1M_COUNT = 60
DIM_1H_COUNT = 720
LIVE_FLUSH_INTERVAL_S = 0.5
LIVE_HEARTBEAT_INTERVAL_S = 60.0
PERSIST_FLUSH_INTERVAL_S = 30.0
SUMMARY_WINDOWS: tuple[str, ...] = ("1h", "24h", "7d", "30d")
SUMMARY_WINDOW_SECS: dict[str, int] = {
    "1h": 3600,
    "24h": 86400,
    "7d": 604800,
    "30d": 2592000,
}

_SNI_HOST_RE = re.compile(r"^[a-z0-9._-]{1,253}$")

# Explicit SSRF networks (defensive superset across Python versions)
_FORBIDDEN_V4_NETS: tuple[ipaddress.IPv4Network, ...] = (
    ipaddress.IPv4Network("0.0.0.0/8"),
    ipaddress.IPv4Network("10.0.0.0/8"),
    ipaddress.IPv4Network("100.64.0.0/10"),     # CGNAT (RFC 6598)
    ipaddress.IPv4Network("127.0.0.0/8"),
    ipaddress.IPv4Network("169.254.0.0/16"),
    ipaddress.IPv4Network("172.16.0.0/12"),
    ipaddress.IPv4Network("192.0.0.0/24"),
    ipaddress.IPv4Network("192.0.2.0/24"),      # TEST-NET-1
    ipaddress.IPv4Network("192.168.0.0/16"),
    ipaddress.IPv4Network("198.18.0.0/15"),     # Benchmarking (RFC 2544)
    ipaddress.IPv4Network("198.51.100.0/24"),   # TEST-NET-2
    ipaddress.IPv4Network("203.0.113.0/24"),    # TEST-NET-3
    ipaddress.IPv4Network("224.0.0.0/4"),       # Multicast
    ipaddress.IPv4Network("240.0.0.0/4"),       # Reserved / Broadcast
)

_FORBIDDEN_V6_NETS: tuple[ipaddress.IPv6Network, ...] = (
    ipaddress.IPv6Network("::/96"),             # Deprecated IPv4-compatible (covers ::/128, ::1/128)
    ipaddress.IPv6Network("::/128"),
    ipaddress.IPv6Network("::1/128"),
    ipaddress.IPv6Network("64:ff9b::/96"),      # NAT64 well-known
    ipaddress.IPv6Network("64:ff9b:1::/48"),    # NAT64 local-use
    ipaddress.IPv6Network("100::/64"),          # Discard-only
    ipaddress.IPv6Network("2001::/32"),         # Teredo
    ipaddress.IPv6Network("2001:2::/48"),       # Benchmarking (RFC 5180)
    ipaddress.IPv6Network("2001:10::/28"),      # ORCHID (RFC 4843)
    ipaddress.IPv6Network("2001:20::/28"),      # ORCHIDv2 (RFC 7343)
    ipaddress.IPv6Network("2001:db8::/32"),     # Documentation
    ipaddress.IPv6Network("2002::/16"),         # 6to4 (prevents embedded loopback/RFC1918/self IPs)
    ipaddress.IPv6Network("fc00::/7"),          # ULA
    ipaddress.IPv6Network("fe80::/10"),         # Link-local
    ipaddress.IPv6Network("fec0::/10"),         # Site-local (RFC 3879)
    ipaddress.IPv6Network("ff00::/8"),          # Multicast
)


class InvalidClientHello(ValueError):
    """Raised when initial client bytes are not a valid TLS ClientHello."""


@dataclasses.dataclass(frozen=True)
class ClientHelloInfo:
    sni: str
    alpn: tuple[str, ...] = ()
    ech: bool = False
    raw_len: int = 0


# ── IP Helpers & SSRF Defense ───────────────────────────────────────────
def normalize_ip(raw: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address:
    """Parse an IP string and unwrap IPv4-mapped IPv6 (`::ffff:x.x.x.x` -> IPv4)."""
    ip = ipaddress.ip_address((raw or "").strip().strip("[]"))
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        return ip.ipv4_mapped
    return ip


def client_prefix(raw_ip: str) -> str:
    """Normalize a client IP to `/32` (IPv4) or `/64` (IPv6) prefix string."""
    ip = normalize_ip(raw_ip)
    if isinstance(ip, ipaddress.IPv4Address):
        return f"{ip}/32"
    net6 = ipaddress.IPv6Network((ip, 64), strict=False)
    return str(net6)


def is_forbidden_ip(raw_ip: str, self_ips: Sequence[str] = ()) -> bool:
    """Strict SSRF filter: return True if IP is private, special, doc, invalid, or own server IP."""
    try:
        ip = normalize_ip(raw_ip)
    except ValueError:
        return True

    for own in self_ips or ():
        if not own:
            continue
        try:
            if ip == normalize_ip(own):
                return True
        except ValueError:
            continue

    if (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_unspecified
        or ip.is_reserved
        or getattr(ip, "is_site_local", False)
        or not ip.is_global
    ):
        return True

    if isinstance(ip, ipaddress.IPv4Address):
        return any(ip in net for net in _FORBIDDEN_V4_NETS)
    return any(ip in net for net in _FORBIDDEN_V6_NETS)


def parse_hostport(raw: str, default_port: int = 443) -> tuple[str, int]:
    """Parse `host:port` or `[ipv6]:port` safely."""
    s = (raw or "").strip()
    if not s:
        return "", 0
    if s.startswith("["):
        end = s.find("]")
        if end < 0:
            return "", 0
        host = s[1:end]
        rest = s[end + 1:]
        if rest.startswith(":") and rest[1:].isdigit():
            port = int(rest[1:])
        elif not rest:
            port = default_port
        else:
            return "", 0
        return host, port if 1 <= port <= 65535 else 0
    if s.count(":") == 1:
        host, pstr = s.rsplit(":", 1)
        if not pstr.isdigit():
            return "", 0
        port = int(pstr)
        return host.strip(), port if 1 <= port <= 65535 else 0
    return s, default_port


# ── RFC TLS ClientHello Parser ──────────────────────────────────────────
def _validate_sni_host(raw_bytes: bytes) -> str:
    try:
        text = raw_bytes.decode("ascii")
    except UnicodeDecodeError as exc:
        raise InvalidClientHello("non-ASCII SNI") from exc
    host = text.lower()
    if host.endswith(".") and not host.endswith(".."):
        host = host[:-1]
    if (
        not host
        or len(host) > 253
        or ".." in host
        or host[0] in ".-"
        or host[-1] in ".-"
        or not _SNI_HOST_RE.fullmatch(host)
    ):
        raise InvalidClientHello(f"invalid SNI hostname: {text!r}")
    return host


def parse_client_hello(buf: bytes) -> ClientHelloInfo | None:
    """Parse a single or multi-record TLS ClientHello from `buf`.

    Returns `ClientHelloInfo` once a complete ClientHello is present,
    returns `None` when more bytes are needed, and raises `InvalidClientHello`
    on malformed or non-TLS input.
    """
    if not buf:
        return None
    if len(buf) > MAX_CLIENT_HELLO_BYTES:
        raise InvalidClientHello("ClientHello buffer exceeds 64 KiB limit")

    hs_chunks: list[bytes] = []
    hs_total = 0
    hs_expected: int | None = None
    pos = 0
    n = len(buf)

    while pos < n:
        if n - pos < 5:
            return None
        ctype = buf[pos]
        vmaj = buf[pos + 1]
        vmin = buf[pos + 2]
        rlen = (buf[pos + 3] << 8) | buf[pos + 4]

        if ctype != TLS_CONTENT_HANDSHAKE:
            raise InvalidClientHello(f"unexpected TLS content type 0x{ctype:02x}")
        if vmaj != 0x03 or vmin > 0x04:
            raise InvalidClientHello(f"unsupported TLS record version {vmaj}.{vmin}")
        if rlen == 0 or rlen > MAX_TLS_RECORD_LEN:
            raise InvalidClientHello(f"invalid TLS record length {rlen}")
        if pos + 5 + rlen > n:
            return None

        frag = buf[pos + 5 : pos + 5 + rlen]
        pos += 5 + rlen
        hs_chunks.append(frag)
        hs_total += rlen

        if hs_expected is None and hs_total >= 4:
            head = b"".join(hs_chunks)[:4]
            if head[0] != TLS_HANDSHAKE_CLIENT_HELLO:
                raise InvalidClientHello(f"expected ClientHello (0x01), got 0x{head[0]:02x}")
            hs_expected = (head[1] << 16) | (head[2] << 8) | head[3]
            if hs_expected > MAX_CLIENT_HELLO_BYTES:
                raise InvalidClientHello(f"ClientHello message too large: {hs_expected}")

        if hs_expected is not None and hs_total >= 4 + hs_expected:
            break

    if hs_expected is None or hs_total < 4 + hs_expected:
        return None

    hs_payload = b"".join(hs_chunks)
    body = hs_payload[4 : 4 + hs_expected]
    blen = len(body)

    # client_version (2) + random (32) + session_id_len (1)
    if blen < 35:
        raise InvalidClientHello("truncated ClientHello header")
    off = 34

    # Session ID
    sid_len = body[off]
    off += 1 + sid_len
    if off + 2 > blen:
        raise InvalidClientHello("truncated ClientHello cipher suites")

    # Cipher Suites
    cs_len = (body[off] << 8) | body[off + 1]
    off += 2 + cs_len
    if cs_len == 0 or (cs_len & 1) != 0 or off + 1 > blen:
        raise InvalidClientHello("invalid ClientHello cipher suites")

    # Compression Methods
    cm_len = body[off]
    off += 1 + cm_len
    if cm_len == 0 or off > blen:
        raise InvalidClientHello("invalid ClientHello compression methods")

    sni = ""
    alpn: list[str] = []
    ech = False

    if off < blen:
        if off + 2 > blen:
            raise InvalidClientHello("truncated ClientHello extensions length")
        ext_len_total = (body[off] << 8) | body[off + 1]
        off += 2
        ext_end = off + ext_len_total
        if ext_end > blen:
            raise InvalidClientHello("truncated ClientHello extensions payload")

        seen_exts: set[int] = set()
        while off < ext_end:
            if off + 4 > ext_end:
                raise InvalidClientHello("truncated TLS extension header")
            etype = (body[off] << 8) | body[off + 1]
            elen = (body[off + 2] << 8) | body[off + 3]
            off += 4
            if off + elen > ext_end:
                raise InvalidClientHello("truncated TLS extension body")
            if etype in seen_exts:
                raise InvalidClientHello(f"duplicate TLS extension 0x{etype:04x}")
            seen_exts.add(etype)
            edata = body[off : off + elen]
            off += elen

            if etype == TLS_EXT_SNI:
                if elen < 2:
                    raise InvalidClientHello("truncated SNI extension")
                sni_list_len = (edata[0] << 8) | edata[1]
                if sni_list_len == 0 or 2 + sni_list_len != elen:
                    raise InvalidClientHello("invalid SNI list length")
                epos = 2
                sni_end = 2 + sni_list_len
                seen_host_name = False
                while epos < sni_end:
                    if epos + 3 > sni_end:
                        raise InvalidClientHello("truncated SNI entry")
                    ntype = edata[epos]
                    nlen = (edata[epos + 1] << 8) | edata[epos + 2]
                    epos += 3
                    if epos + nlen > sni_end:
                        raise InvalidClientHello("truncated SNI hostname bytes")
                    if ntype == 0:
                        if seen_host_name:
                            raise InvalidClientHello("duplicate SNI host_name entry")
                        seen_host_name = True
                        sni = _validate_sni_host(edata[epos : epos + nlen])
                    epos += nlen
            elif etype == TLS_EXT_ALPN:
                if elen >= 2:
                    alpn_len = (edata[0] << 8) | edata[1]
                    if 2 + alpn_len <= elen:
                        apos = 2
                        aend = 2 + alpn_len
                        while apos < aend:
                            plen = edata[apos]
                            apos += 1
                            if plen == 0 or apos + plen > aend:
                                break
                            proto = edata[apos : apos + plen].decode("ascii", "ignore")
                            if proto:
                                alpn.append(proto)
                            apos += plen
            elif etype == TLS_EXT_ECH:
                ech = True

    return ClientHelloInfo(sni=sni, alpn=tuple(alpn), ech=ech, raw_len=pos)


async def read_client_hello(
    reader: asyncio.StreamReader,
    timeout: float = DEFAULT_HELLO_TIMEOUT,
) -> tuple[bytes, ClientHelloInfo]:
    """Read raw bytes from `reader` until a complete TLS ClientHello arrives (max 64 KiB).

    Rejects non-TLS prefixes on the very first byte/header without waiting for timeout
    and avoids copying/re-parsing partial records under fragmented slowloris input.
    """
    buf = bytearray()
    deadline = time.monotonic() + max(0.1, float(timeout))
    first_rec_end = 0
    while True:
        rem = deadline - time.monotonic()
        if rem <= 0:
            raise asyncio.TimeoutError("TLS ClientHello read timed out")
        room = MAX_CLIENT_HELLO_BYTES - len(buf)
        if room <= 0:
            raise InvalidClientHello("ClientHello exceeded 64 KiB without completing")
        chunk = await asyncio.wait_for(reader.read(min(16384, room)), timeout=rem)
        if not chunk:
            raise InvalidClientHello("EOF before complete TLS ClientHello")
        buf.extend(chunk)
        n = len(buf)
        # Immediate non-TLS rejection on byte 1 / record header (zero slowloris wait)
        if buf[0] != TLS_CONTENT_HANDSHAKE:
            raise InvalidClientHello(f"unexpected TLS content type 0x{buf[0]:02x}")
        if n < 5:
            continue
        if first_rec_end == 0:
            vmaj, vmin = buf[1], buf[2]
            if vmaj != 0x03 or vmin > 0x04:
                raise InvalidClientHello(f"unsupported TLS record version {vmaj}.{vmin}")
            rlen = (buf[3] << 8) | buf[4]
            if rlen == 0 or rlen > MAX_TLS_RECORD_LEN:
                raise InvalidClientHello(f"invalid TLS record length {rlen}")
            first_rec_end = 5 + rlen
        if n < first_rec_end:
            continue
        raw = bytes(buf)
        info = parse_client_hello(raw)
        if info is not None:
            return raw, info


# ── HAProxy PROXY Protocol v2 Binary Encoder ────────────────────────────
def build_proxy_v2_header(src_ip: str, src_port: int, dst_ip: str, dst_port: int) -> bytes:
    """Build a binary PROXY Protocol v2 TCP4 or TCP6 header (unwrapping ::ffff:x.x.x.x)."""
    if not (0 <= int(src_port) <= 65535 and 0 <= int(dst_port) <= 65535):
        raise ValueError("port out of range 0..65535")
    src = normalize_ip(src_ip)
    dst = normalize_ip(dst_ip)
    if isinstance(src, ipaddress.IPv4Address) and isinstance(dst, ipaddress.IPv4Address):
        return (
            PROXY_V2_SIG
            + bytes((PROXY_V2_VER_CMD_PROXY, PROXY_V2_FAM_TCP4))
            + struct.pack(">H", 12)
            + src.packed
            + dst.packed
            + struct.pack(">HH", int(src_port), int(dst_port))
        )
    # Coerce mixed family cleanly to IPv6 (IPv4-mapped)
    if isinstance(src, ipaddress.IPv4Address):
        src = ipaddress.IPv6Address(f"::ffff:{src}")
    if isinstance(dst, ipaddress.IPv4Address):
        dst = ipaddress.IPv6Address(f"::ffff:{dst}")
    return (
        PROXY_V2_SIG
        + bytes((PROXY_V2_VER_CMD_PROXY, PROXY_V2_FAM_TCP6))
        + struct.pack(">H", 36)
        + src.packed
        + dst.packed
        + struct.pack(">HH", int(src_port), int(dst_port))
    )


# ── Stdlib Async DNS Client (anti-loop via local source IP) + TTL Cache ─
def _build_dns_query(host: str, qtype: int, txid: int) -> bytes:
    hdr = struct.pack(">HHHHHH", txid & 0xFFFF, 0x0100, 1, 0, 0, 0)
    parts: list[bytes] = []
    for label in host.strip(".").split("."):
        enc = label.encode("ascii")
        if not enc or len(enc) > 63:
            raise ValueError(f"invalid DNS label: {label!r}")
        parts.append(bytes((len(enc),)) + enc)
    qname = b"".join(parts) + b"\x00"
    return hdr + qname + struct.pack(">HH", qtype, 1)


def _decode_dns_name(msg: bytes, off: int) -> tuple[str, int]:
    """Decode an RFC 1035 DNS name with compression pointer loop/hop guards."""
    n = len(msg)
    labels: list[str] = []
    cur = off
    next_off: int | None = None
    jumps = 0
    seen_ptrs: set[int] = set()
    total_len = 0

    while True:
        if cur >= n:
            raise ValueError("unterminated DNS name")
        length = msg[cur]
        if length == 0:
            if next_off is None:
                next_off = cur + 1
            break
        if (length & 0xC0) == 0xC0:
            if cur + 2 > n:
                raise ValueError("truncated DNS compression pointer")
            ptr = ((length & 0x3F) << 8) | msg[cur + 1]
            if ptr >= n or ptr in seen_ptrs:
                raise ValueError("invalid or cyclic DNS compression pointer")
            seen_ptrs.add(ptr)
            if next_off is None:
                next_off = cur + 2
            cur = ptr
            jumps += 1
            if jumps > 64:
                raise ValueError("DNS compression pointer hop limit exceeded")
            continue
        if (length & 0xC0) != 0:
            raise ValueError("invalid DNS label bits")
        if cur + 1 + length > n:
            raise ValueError("truncated DNS label")
        raw_lbl = msg[cur + 1 : cur + 1 + length]
        try:
            lbl = raw_lbl.decode("ascii").lower()
        except UnicodeDecodeError as exc:
            raise ValueError("non-ASCII DNS label") from exc
        total_len += length + 1
        if total_len > 255:
            raise ValueError("DNS name exceeds 255 octets")
        labels.append(lbl)
        cur += 1 + length
        if len(labels) > 128:
            raise ValueError("too many DNS labels")

    return ".".join(labels), (next_off if next_off is not None else cur + 1)


def _skip_dns_name(msg: bytes, off: int) -> int:
    _, next_off = _decode_dns_name(msg, off)
    return next_off


def _parse_dns_response(
    msg: bytes,
    expected_txid: int,
    want_host: str,
    want_qtype: int,
) -> tuple[list[str], float, bool]:
    """Validate question + CNAME-chained answers from a DNS response; returns `(ips, min_ttl, truncated)`."""
    if len(msg) < 12:
        raise ValueError("DNS response too short")
    txid, flags, qdcount, ancount, _nscount, _arcount = struct.unpack_from(">HHHHHH", msg, 0)
    if txid != (expected_txid & 0xFFFF):
        raise ValueError("DNS transaction ID mismatch")
    if (flags & 0x8000) == 0:
        raise ValueError("DNS packet is not a response")
    truncated = bool(flags & 0x0200)
    if qdcount != 1:
        raise ValueError(f"unexpected DNS question count {qdcount}")

    want_host_lc = (want_host or "").strip().lower().rstrip(".")
    qname, off = _decode_dns_name(msg, 12)
    if off + 4 > len(msg):
        raise ValueError("truncated DNS question")
    qtype, qclass = struct.unpack_from(">HH", msg, off)
    off += 4
    if qname != want_host_lc or qtype != want_qtype or qclass != 1:
        raise ValueError(f"DNS question mismatch ({qname!r}, {qtype}, {qclass})")

    rcode = flags & 0x000F
    if rcode != 0:
        return [], DNS_TTL_MIN, truncated

    cname_map: dict[str, str] = {}
    addr_rrs: list[tuple[str, str, int]] = []
    for _ in range(ancount):
        if off >= len(msg):
            if truncated:
                break
            raise ValueError("truncated DNS answer section")
        try:
            owner, off = _decode_dns_name(msg, off)
        except ValueError:
            if truncated:
                break
            raise
        if off + 10 > len(msg):
            if truncated:
                break
            raise ValueError("truncated DNS answer RR header")
        rtype, rclass, ttl, rdlen = struct.unpack_from(">HHIH", msg, off)
        off += 10
        if off + rdlen > len(msg):
            if truncated:
                break
            raise ValueError("truncated DNS answer RR rdata")
        rdata_off = off
        rdata = msg[off : off + rdlen]
        off += rdlen
        if rclass != 1:
            continue
        if rtype == 5:  # CNAME
            target_name, _ = _decode_dns_name(msg, rdata_off)
            if target_name and owner not in cname_map:
                cname_map[owner] = target_name
        elif rtype == want_qtype:
            if rtype == 1 and rdlen == 4:
                addr_rrs.append((owner, str(ipaddress.IPv4Address(rdata)), ttl))
            elif rtype == 28 and rdlen == 16:
                addr_rrs.append((owner, str(ipaddress.IPv6Address(rdata)), ttl))

    # Build valid owner chain starting at want_host_lc via CNAMEs (max 16 hops)
    allowed_owners: set[str] = {want_host_lc}
    cur_owner = want_host_lc
    for _ in range(16):
        nxt = cname_map.get(cur_owner)
        if not nxt or nxt in allowed_owners:
            break
        allowed_owners.add(nxt)
        cur_owner = nxt

    ips: list[str] = []
    min_ttl: float | None = None
    for owner, ip_s, ttl in addr_rrs:
        if owner not in allowed_owners:
            continue
        if ip_s not in ips:
            ips.append(ip_s)
        if min_ttl is None or ttl < min_ttl:
            min_ttl = float(ttl)

    eff_ttl = max(DNS_TTL_MIN, min(DNS_TTL_MAX, min_ttl if min_ttl is not None else DNS_TTL_MIN))
    return ips, eff_ttl, truncated


class _OneShotUDPProtocol(asyncio.DatagramProtocol):
    def __init__(self, fut: asyncio.Future[bytes]) -> None:
        self._fut = fut

    def datagram_received(self, data: bytes, addr: Any) -> None:
        if not self._fut.done():
            self._fut.set_result(data)

    def error_received(self, exc: Exception) -> None:
        if not self._fut.done():
            self._fut.set_exception(exc)

    def connection_lost(self, exc: Exception | None) -> None:
        if exc is not None and not self._fut.done():
            self._fut.set_exception(exc)


class UpstreamDNSResolver:
    """Bounded TTL-cached async DNS resolver querying local dnsdist via bypass source IP."""

    def __init__(
        self,
        server_host: str = "127.0.0.1",
        server_port: int = 53,
        source_ip: str = "127.83.78.74",
        timeout: float = DNS_QUERY_TIMEOUT,
        max_cache: int = DNS_CACHE_MAX,
        query_aaaa: bool = True,
        max_concurrent: int = DEFAULT_DNS_CONCURRENCY,
    ) -> None:
        self.server_host = server_host
        self.server_port = int(server_port)
        self.source_ip = (source_ip or "").strip()
        self.timeout = float(timeout)
        self.max_cache = max(64, int(max_cache))
        self.query_aaaa = bool(query_aaaa)
        self.max_concurrent = max(4, int(max_concurrent))
        self._cache: collections.OrderedDict[str, tuple[float, tuple[str, ...]]] = collections.OrderedDict()
        self._inflight: dict[str, asyncio.Task[list[str]]] = {}
        self._sem_loop: asyncio.AbstractEventLoop | None = None
        self._sem: asyncio.Semaphore | None = None

    def _get_semaphore(self) -> asyncio.Semaphore:
        loop = asyncio.get_running_loop()
        if self._sem is None or self._sem_loop is not loop:
            self._sem_loop = loop
            self._sem = asyncio.Semaphore(self.max_concurrent)
        return self._sem

    def clear_cache(self) -> None:
        self._cache.clear()

    async def _udp_query(self, payload: bytes) -> bytes:
        loop = asyncio.get_running_loop()
        fam = socket.AF_INET6 if ":" in self.server_host else socket.AF_INET
        local_addr = (self.source_ip, 0) if self.source_ip else None
        fut: asyncio.Future[bytes] = loop.create_future()
        transport, _proto = await loop.create_datagram_endpoint(
            lambda: _OneShotUDPProtocol(fut),
            remote_addr=(self.server_host, self.server_port),
            local_addr=local_addr,
            family=fam,
        )
        try:
            transport.sendto(payload)
            return await asyncio.wait_for(fut, timeout=self.timeout)
        finally:
            transport.close()

    async def _tcp_query(self, payload: bytes) -> bytes:
        local_addr = (self.source_ip, 0) if self.source_ip else None
        reader, writer = await asyncio.wait_for(
            asyncio.open_connection(self.server_host, self.server_port, local_addr=local_addr),
            timeout=self.timeout,
        )
        _tune_tcp_socket(writer)
        try:
            writer.write(struct.pack(">H", len(payload)) + payload)
            await asyncio.wait_for(writer.drain(), timeout=self.timeout)
            hdr = await asyncio.wait_for(reader.readexactly(2), timeout=self.timeout)
            rlen = struct.unpack(">H", hdr)[0]
            if rlen == 0 or rlen > 65535:
                raise ValueError("invalid TCP DNS length")
            return await asyncio.wait_for(reader.readexactly(rlen), timeout=self.timeout)
        finally:
            writer.close()
            try:
                await asyncio.wait_for(writer.wait_closed(), timeout=1.0)
            except Exception:
                pass

    async def _query_qtype(self, host: str, qtype: int) -> tuple[list[str], float]:
        txid = secrets.randbits(16)
        pkt = _build_dns_query(host, qtype, txid)
        last_exc: Exception | None = None
        for attempt in range(2):
            try:
                raw = await self._udp_query(pkt)
                ips, ttl, tc = _parse_dns_response(raw, txid, host, qtype)
                if tc:
                    raw_tcp = await self._tcp_query(pkt)
                    ips, ttl, _ = _parse_dns_response(raw_tcp, txid, host, qtype)
                return ips, ttl
            except Exception as exc:
                last_exc = exc
                if attempt == 0:
                    continue
        if last_exc is not None:
            raise last_exc
        return [], DNS_TTL_MIN

    async def _resolve_uncached(self, key: str) -> list[str]:
        async with self._get_semaphore():
            qtypes = (1, 28) if self.query_aaaa else (1,)
            tasks = [asyncio.create_task(self._query_qtype(key, qt)) for qt in qtypes]
            results = await asyncio.gather(*tasks, return_exceptions=True)

        v4: list[str] = []
        v6: list[str] = []
        min_ttl: float | None = None
        any_ok = False
        for qt, res in zip(qtypes, results):
            if isinstance(res, Exception):
                continue
            any_ok = True
            ips_q, ttl_q = res
            # Ignore empty NODATA answers (e.g. IPv4-only hosts with no AAAA) when computing
            # cache TTL so a synthetic 30s empty-AAAA TTL never clamps a valid 300s A TTL.
            if ips_q and (min_ttl is None or ttl_q < min_ttl):
                min_ttl = ttl_q
            if qt == 1:
                for ip in ips_q:
                    if ip not in v4:
                        v4.append(ip)
            else:
                for ip in ips_q:
                    if ip not in v6:
                        v6.append(ip)

        # Interleave IPv4 & IPv6 for Happy Eyeballs (IPv4 first for VPS reliability)
        merged: list[str] = []
        for idx in range(max(len(v4), len(v6))):
            if idx < len(v4):
                merged.append(v4[idx])
            if idx < len(v6):
                merged.append(v6[idx])

        if any_ok and merged:
            now = time.monotonic()
            ttl = max(DNS_TTL_MIN, min(DNS_TTL_MAX, min_ttl if min_ttl is not None else DNS_TTL_MIN))
            cache = self._cache
            cache[key] = (now + ttl, tuple(merged))
            cache.move_to_end(key)
            if len(cache) > self.max_cache:
                # Purge expired oldest entries first, then enforce strict LRU bound.
                while cache:
                    _ok, (oldest_exp, _) = next(iter(cache.items()))
                    if oldest_exp <= now:
                        cache.popitem(last=False)
                    else:
                        break
                while len(cache) > self.max_cache:
                    cache.popitem(last=False)
        return merged

    async def resolve(self, host: str) -> list[str]:
        """Resolve `host` to a deduplicated list of IPv4/IPv6 strings (cancellation-safe coalescing)."""
        if not host:
            return []
        cache = self._cache
        cached = cache.get(host)
        if cached is not None:
            exp, ips = cached
            if time.monotonic() < exp:
                cache.move_to_end(host)
                return list(ips)
            cache.pop(host, None)
            key = host
        else:
            key = host.strip().lower().rstrip(".")
            if not key:
                return []
            if key != host:
                cached = cache.get(key)
                if cached is not None:
                    exp, ips = cached
                    if time.monotonic() < exp:
                        cache.move_to_end(key)
                        return list(ips)
                    cache.pop(key, None)

        task = self._inflight.get(key)
        if task is None or task.done():
            task = asyncio.create_task(self._resolve_uncached(key))
            self._inflight[key] = task

            def _on_done(t: asyncio.Task[list[str]], k: str = key) -> None:
                if self._inflight.get(k) is t:
                    self._inflight.pop(k, None)
                if not t.cancelled():
                    t.exception()

            task.add_done_callback(_on_done)

        return list(await asyncio.shield(task))


# ── Strict Client ACL ───────────────────────────────────────────────────
class ClientACL:
    """Enforces client authorization via live `/run/godns-sni/authorized_clients.json`, CIDRs & blocked_devices."""

    def __init__(
        self,
        mode: str = "authorized",
        authorized_path: str | Path = "/run/godns-sni/authorized_clients.json",
        auth_ttl_hours: float = 24.0,
        allow_cidrs: Sequence[str] = (),
        allow_loopback: bool = True,
        blocked_devices: Sequence[str] = (),
        cgnat_v4_prefixlen: int = DEFAULT_CGNAT_V4_PREFIXLEN,
    ) -> None:
        self.mode = (mode or "authorized").strip().lower()
        self.authorized_path = Path(authorized_path) if authorized_path else None
        self.auth_ttl_s = max(0.0, float(auth_ttl_hours)) * 3600.0
        self.allow_loopback = bool(allow_loopback)
        self.cgnat_v4_prefixlen = self._norm_cgnat_prefixlen(cgnat_v4_prefixlen)
        self._cidrs: list[ipaddress.IPv4Network | ipaddress.IPv6Network] = []
        self._blocked_devices: list[ipaddress.IPv4Network | ipaddress.IPv6Network] = []
        self._set_cidrs(allow_cidrs)
        self._set_blocked_devices(blocked_devices)
        self._file_stamp: tuple[int, int, int] = (-1, -1, -1)
        self._entries: dict[str, dict[str, Any]] = {}
        self._cgnat_v4: dict[str, list[dict[str, Any]]] = {}
        self._cgnat_v4_wide: dict[str, list[dict[str, Any]]] = {}

    @staticmethod
    def _norm_cgnat_prefixlen(val: Any) -> int:
        if isinstance(val, bool) or val is None:
            return DEFAULT_CGNAT_V4_PREFIXLEN
        try:
            n = int(val)
        except (TypeError, ValueError):
            return DEFAULT_CGNAT_V4_PREFIXLEN
        if n <= 0 or n >= 32:
            return 0
        return max(16, min(31, n))

    def _set_cidrs(self, cidrs: Sequence[str]) -> None:
        parsed: list[ipaddress.IPv4Network | ipaddress.IPv6Network] = []
        if isinstance(cidrs, (str, bytes)):
            LOG.warning("ignoring non-list allow_cidrs value")
            self._cidrs = []
            return
        for raw in cidrs or ():
            if not isinstance(raw, str) or not raw.strip():
                continue
            try:
                net = ipaddress.ip_network(raw.strip(), strict=False)
            except ValueError:
                continue
            # Reject /0 unconditionally; enforce safe prefix floors on non-private/global CIDRs
            if net.prefixlen == 0:
                LOG.warning("rejecting /0 CIDR in allow_cidrs: %r", raw)
                continue
            is_priv = net.is_private or net.is_loopback
            min_plen = 8 if net.version == 4 else 32
            if not is_priv and net.prefixlen < min_plen:
                LOG.warning("rejecting overly broad global CIDR %s (min /%d)", net, min_plen)
                continue
            parsed.append(net)
        self._cidrs = parsed

    def _set_blocked_devices(self, devices: Sequence[str]) -> None:
        parsed: list[ipaddress.IPv4Network | ipaddress.IPv6Network] = []
        if isinstance(devices, (str, bytes)):
            LOG.warning("ignoring non-list blocked_devices value")
            self._blocked_devices = []
            return
        seen: set[str] = set()
        for raw in devices or ():
            if not isinstance(raw, str):
                continue
            s = raw.strip()
            if not s:
                continue
            net: ipaddress.IPv4Network | ipaddress.IPv6Network
            try:
                if "/" in s:
                    raw_net = ipaddress.ip_network(s, strict=False)
                    if raw_net.prefixlen == 0:
                        LOG.warning("rejecting /0 CIDR in blocked_devices: %r", raw)
                        continue
                    if isinstance(raw_net, ipaddress.IPv6Network) and raw_net.network_address.ipv4_mapped is not None:
                        v4 = raw_net.network_address.ipv4_mapped
                        plen = max(1, min(32, raw_net.prefixlen - 96)) if raw_net.prefixlen >= 96 else 32
                        net = ipaddress.IPv4Network((v4, plen), strict=False)
                    elif isinstance(raw_net, ipaddress.IPv6Network) and raw_net.prefixlen > 64:
                        net = ipaddress.IPv6Network((raw_net.network_address, 64), strict=False)
                    else:
                        net = raw_net
                else:
                    ip_obj = normalize_ip(s)
                    if isinstance(ip_obj, ipaddress.IPv4Address):
                        net = ipaddress.IPv4Network((ip_obj, 32), strict=False)
                    else:
                        net = ipaddress.IPv6Network((ip_obj, 64), strict=False)
            except ValueError:
                continue
            key = str(net)
            if key not in seen:
                seen.add(key)
                parsed.append(net)
        self._blocked_devices = parsed

    def reload_config(
        self,
        mode: str,
        authorized_path: str | Path,
        auth_ttl_hours: float,
        allow_cidrs: Sequence[str],
        allow_loopback: bool = True,
        blocked_devices: Sequence[str] = (),
        cgnat_v4_prefixlen: int = DEFAULT_CGNAT_V4_PREFIXLEN,
    ) -> None:
        self.mode = (mode or "authorized").strip().lower()
        self.authorized_path = Path(authorized_path) if authorized_path else None
        self.auth_ttl_s = max(0.0, float(auth_ttl_hours)) * 3600.0
        self.allow_loopback = bool(allow_loopback)
        self.cgnat_v4_prefixlen = self._norm_cgnat_prefixlen(cgnat_v4_prefixlen)
        self._set_cidrs(allow_cidrs)
        self._set_blocked_devices(blocked_devices)
        self._file_stamp = (-1, -1, -1)

    def _maybe_reload_file(self) -> None:
        if self.authorized_path is None:
            self._entries = {}
            self._cgnat_v4 = {}
            self._cgnat_v4_wide = {}
            return
        if self.authorized_path.parent.is_symlink():
            self._entries = {}
            self._cgnat_v4 = {}
            self._cgnat_v4_wide = {}
            self._file_stamp = (-1, -1, -1)
            return
        try:
            st = os.lstat(self.authorized_path)
        except OSError:
            self._entries = {}
            self._cgnat_v4 = {}
            self._cgnat_v4_wide = {}
            self._file_stamp = (-1, -1, -1)
            return
        if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode):
            self._entries = {}
            self._cgnat_v4 = {}
            self._cgnat_v4_wide = {}
            self._file_stamp = (-1, -1, -1)
            return
        stamp = (st.st_ino, st.st_mtime_ns, st.st_size)
        if stamp == self._file_stamp:
            return
        try:
            doc = json.loads(self.authorized_path.read_text(encoding="utf-8"))
        except Exception:
            # Fail CLOSED on corrupt/truncated JSON (never retain stale authorized entries)
            self._entries = {}
            self._cgnat_v4 = {}
            self._cgnat_v4_wide = {}
            self._file_stamp = stamp
            return
        if not isinstance(doc, dict):
            self._entries = {}
            self._cgnat_v4 = {}
            self._cgnat_v4_wide = {}
            self._file_stamp = stamp
            return
        entries: dict[str, dict[str, Any]] = {}
        raw_clients = doc.get("clients")
        if isinstance(raw_clients, dict):
            for k, v in raw_clients.items():
                if not isinstance(v, dict):
                    continue
                norm_k = self._norm_entry_key(k)
                if norm_k:
                    entries[norm_k] = v
        elif isinstance(raw_clients, list):
            for v in raw_clients:
                if not isinstance(v, dict):
                    continue
                k = str(v.get("prefix") or v.get("ip") or "")
                norm_k = self._norm_entry_key(k)
                if norm_k:
                    entries[norm_k] = v
        else:
            for k, v in doc.items():
                if not isinstance(v, dict):
                    continue
                norm_k = self._norm_entry_key(k)
                if norm_k:
                    entries[norm_k] = v
        cgnat_v4: dict[str, list[dict[str, Any]]] = {}
        cgnat_v4_wide: dict[str, list[dict[str, Any]]] = {}
        if 16 <= self.cgnat_v4_prefixlen < 32:
            build_wide = self.cgnat_v4_prefixlen > DEFAULT_CGNAT_WIDE_PREFIXLEN
            for norm_k, v in entries.items():
                try:
                    net = ipaddress.ip_network(norm_k, strict=False)
                except ValueError:
                    continue
                if not isinstance(net, ipaddress.IPv4Network) or net.prefixlen != 32:
                    continue
                ip4 = net.network_address
                # Never bucket private, loopback, link-local, RFC 6598, doc nets, multicast, reserved or blocked IPs
                if not ip4.is_global:
                    continue
                if any(bnet.version == 4 and ip4 in bnet for bnet in self._blocked_devices):
                    continue
                bucket = str(ipaddress.IPv4Network((ip4, self.cgnat_v4_prefixlen), strict=False))
                cgnat_v4.setdefault(bucket, []).append(v)
                if build_wide:
                    wide_bucket = str(ipaddress.IPv4Network((ip4, DEFAULT_CGNAT_WIDE_PREFIXLEN), strict=False))
                    cgnat_v4_wide.setdefault(wide_bucket, []).append(v)
            if cgnat_v4 or cgnat_v4_wide:
                def _freshness(rec: Mapping[str, Any]) -> float:
                    ls = self._parse_finite_ts(rec.get("last_seen"))
                    if ls is not None:
                        return ls
                    exp = self._parse_finite_ts(rec.get("expires_at"))
                    return exp if exp is not None else 0.0

                for bucket_recs in cgnat_v4.values():
                    if len(bucket_recs) > 1:
                        bucket_recs.sort(key=_freshness, reverse=True)
                for bucket_recs in cgnat_v4_wide.values():
                    if len(bucket_recs) > 1:
                        bucket_recs.sort(key=_freshness, reverse=True)
        self._entries = entries
        self._cgnat_v4 = cgnat_v4
        self._cgnat_v4_wide = cgnat_v4_wide
        self._file_stamp = stamp

    @staticmethod
    def _parse_finite_ts(val: Any) -> float | None:
        if isinstance(val, bool) or val is None:
            return None
        try:
            f = float(val)
        except (TypeError, ValueError):
            return None
        return f if math.isfinite(f) else None

    @staticmethod
    def _norm_entry_key(raw: str) -> str:
        s = (raw or "").strip()
        if not s:
            return ""
        if "/" in s:
            try:
                net = ipaddress.ip_network(s, strict=False)
                if isinstance(net, ipaddress.IPv4Network):
                    return str(net)
                return str(ipaddress.IPv6Network((net.network_address, 64), strict=False))
            except ValueError:
                return ""
        try:
            return client_prefix(s)
        except ValueError:
            return ""

    def is_blocked(self, raw_ip: str) -> bool:
        """Return True iff `raw_ip` parses and matches any entry in `blocked_devices`."""
        try:
            ip = normalize_ip(raw_ip)
        except ValueError:
            return False
        for bnet in self._blocked_devices:
            if ip.version == bnet.version and ip in bnet:
                return True
        return False

    def _entry_valid(
        self,
        rec: Mapping[str, Any],
        ts: float,
        *,
        max_age_s: float | None = None,
    ) -> bool:
        if "expires_at" in rec and rec["expires_at"] is not None:
            exp_f = self._parse_finite_ts(rec["expires_at"])
            if exp_f is None or ts > exp_f:
                return False
        elif self.auth_ttl_s > 0 and "last_seen" in rec and rec["last_seen"] is not None:
            ls_f = self._parse_finite_ts(rec["last_seen"])
            if ls_f is None or ts > ls_f + self.auth_ttl_s:
                return False
        if max_age_s is not None and "last_seen" in rec and rec["last_seen"] is not None:
            ls_f = self._parse_finite_ts(rec["last_seen"])
            if ls_f is None or (ts - ls_f) > max_age_s:
                return False
        return True

    def _match_authorized_entry(
        self,
        ip: ipaddress.IPv4Address | ipaddress.IPv6Address,
        pref: str,
        ts: float,
    ) -> tuple[bool, str, str]:
        """Match `ip`/`pref` against exact entries, primary CGNAT (/24, 4h), or wide carrier CGNAT (/16, 30m)."""
        rec = self._entries.get(pref)
        if rec is not None and self._entry_valid(rec, ts):
            uid = str(rec.get("user_id") or pref)
            uname = str(rec.get("user_name") or uid)
            return True, uid, uname
        if (
            isinstance(ip, ipaddress.IPv4Address)
            and 16 <= self.cgnat_v4_prefixlen < 32
            and ip.is_global
        ):
            # Primary CGNAT sibling (/24 default, <=4h freshness cap)
            bucket = str(ipaddress.IPv4Network((ip, self.cgnat_v4_prefixlen), strict=False))
            cgnat_max_age = (
                min(self.auth_ttl_s, DEFAULT_CGNAT_MAX_AGE_S)
                if self.auth_ttl_s > 0
                else DEFAULT_CGNAT_MAX_AGE_S
            )
            for cand in self._cgnat_v4.get(bucket, ()):
                if self._entry_valid(cand, ts, max_age_s=cgnat_max_age):
                    uid = str(cand.get("user_id") or pref)
                    uname = str(cand.get("user_name") or uid)
                    return True, uid, uname
            # Wide carrier CGNAT sibling (/16, <=30m freshness cap) for ISP/mobile NAT pools
            # where DoT :853 and HTTPS :443 egress across adjacent /24 subnets.
            if self.cgnat_v4_prefixlen > DEFAULT_CGNAT_WIDE_PREFIXLEN:
                wide_bucket = str(ipaddress.IPv4Network((ip, DEFAULT_CGNAT_WIDE_PREFIXLEN), strict=False))
                wide_max_age = (
                    min(self.auth_ttl_s, DEFAULT_CGNAT_WIDE_MAX_AGE_S)
                    if self.auth_ttl_s > 0
                    else DEFAULT_CGNAT_WIDE_MAX_AGE_S
                )
                for cand in self._cgnat_v4_wide.get(wide_bucket, ()):
                    if self._entry_valid(cand, ts, max_age_s=wide_max_age):
                        uid = str(cand.get("user_id") or pref)
                        uname = str(cand.get("user_name") or uid)
                        return True, uid, uname
        return False, "", ""

    def check(self, raw_ip: str, now: float | None = None) -> tuple[bool, str, str]:
        """Check whether `raw_ip` is authorized; returns `(allowed, user_id, user_name)`."""
        try:
            ip = normalize_ip(raw_ip)
            pref = client_prefix(str(ip))
        except ValueError:
            return False, "", ""

        if self.allow_loopback and ip.is_loopback:
            return True, "_local", "Local"

        # blocked_devices always takes precedence over allow_cidrs, open mode, and authorized_clients.json
        for bnet in self._blocked_devices:
            if ip.version == bnet.version and ip in bnet:
                return False, "", ""

        for net in self._cidrs:
            if ip.version == net.version and ip in net:
                return True, f"cidr:{net}", str(net)

        if self.mode in ("authorized", "open"):
            self._maybe_reload_file()
            ts = now if now is not None else time.time()
            ok_auth, uid, uname = self._match_authorized_entry(ip, pref, ts)
            if ok_auth:
                return True, uid, uname
            if self.mode == "open":
                return True, pref, pref
            return False, "", ""

        return False, "", ""


# ── Bounded Per-IP Rate Limiter ─────────────────────────────────────────
class ConnRateLimiter:
    """Sliding-window per-IP connection rate limiter with strict LRU memory bound."""

    def __init__(
        self,
        max_per_min: int = DEFAULT_RATE_LIMIT_PER_MIN,
        max_ips: int = RATE_LIMIT_MAX_IPS,
        window_s: float = 60.0,
    ) -> None:
        self.max_per_min = max(1, int(max_per_min))
        self.max_ips = max(64, int(max_ips))
        self.window_s = float(window_s)
        self._hits: collections.OrderedDict[str, collections.deque[float]] = collections.OrderedDict()

    def allow(self, client_key: str, now: float | None = None) -> bool:
        ts = now if now is not None else time.monotonic()
        cutoff = ts - self.window_s
        q = self._hits.get(client_key)
        if q is None:
            while len(self._hits) >= self.max_ips:
                self._hits.popitem(last=False)
            q = collections.deque()
            self._hits[client_key] = q
        else:
            self._hits.move_to_end(client_key)
        while q and q[0] <= cutoff:
            q.popleft()
        if len(q) >= self.max_per_min:
            return False
        q.append(ts)
        return True


# ── Async SOCKS5 Client (RFC 1928 + optional RFC 1929 auth) ─────────────
async def dial_socks5(
    proxy_host: str,
    proxy_port: int,
    target_host: str,
    target_port: int,
    timeout: float = DEFAULT_DIAL_TIMEOUT,
    username: str = "",
    password: str = "",
) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
    """Connect through a SOCKS5 proxy using ATYP=0x03 (domain name resolved at exit)."""
    host_b = target_host.encode("ascii")
    if not host_b or len(host_b) > 255:
        raise ValueError("invalid SOCKS5 target host length")
    if not (1 <= int(target_port) <= 65535):
        raise ValueError("invalid SOCKS5 target port")

    deadline = time.monotonic() + max(0.2, float(timeout))

    def _rem() -> float:
        r = deadline - time.monotonic()
        if r <= 0:
            raise asyncio.TimeoutError("SOCKS5 handshake timed out")
        return r

    reader, writer = await asyncio.wait_for(
        asyncio.open_connection(proxy_host, int(proxy_port), limit=SPLICE_BUF_BYTES),
        timeout=_rem(),
    )
    _tune_tcp_socket(writer)
    try:
        use_auth = bool(username)
        if use_auth:
            writer.write(b"\x05\x02\x00\x02")
        else:
            writer.write(b"\x05\x01\x00")
        await asyncio.wait_for(writer.drain(), timeout=_rem())

        greet = await asyncio.wait_for(reader.readexactly(2), timeout=_rem())
        if greet[0] != 0x05:
            raise OSError(f"SOCKS5 bad version: 0x{greet[0]:02x}")
        method = greet[1]
        if method == 0x02 and use_auth:
            ub = username.encode("utf-8")[:255]
            pb = password.encode("utf-8")[:255]
            writer.write(b"\x01" + bytes((len(ub),)) + ub + bytes((len(pb),)) + pb)
            await asyncio.wait_for(writer.drain(), timeout=_rem())
            aresp = await asyncio.wait_for(reader.readexactly(2), timeout=_rem())
            if aresp[1] != 0x00:
                raise OSError("SOCKS5 authentication failed")
        elif method != 0x00:
            raise OSError(f"SOCKS5 unsupported auth method: 0x{method:02x}")

        # CONNECT (0x01), RSV (0x00), ATYP=DOMAINNAME (0x03)
        req = b"\x05\x01\x00\x03" + bytes((len(host_b),)) + host_b + struct.pack(">H", int(target_port))
        writer.write(req)
        await asyncio.wait_for(writer.drain(), timeout=_rem())

        rep_hdr = await asyncio.wait_for(reader.readexactly(4), timeout=_rem())
        if rep_hdr[0] != 0x05 or rep_hdr[1] != 0x00:
            raise OSError(f"SOCKS5 CONNECT rejected (rep=0x{rep_hdr[1]:02x})")
        atyp = rep_hdr[3]
        if atyp == 0x01:
            await asyncio.wait_for(reader.readexactly(6), timeout=_rem())
        elif atyp == 0x03:
            alen = (await asyncio.wait_for(reader.readexactly(1), timeout=_rem()))[0]
            await asyncio.wait_for(reader.readexactly(alen + 2), timeout=_rem())
        elif atyp == 0x04:
            await asyncio.wait_for(reader.readexactly(18), timeout=_rem())
        else:
            raise OSError(f"SOCKS5 unknown ATYP 0x{atyp:02x}")
        return reader, writer
    except Exception:
        writer.close()
        try:
            await asyncio.wait_for(writer.wait_closed(), timeout=1.0)
        except Exception:
            pass
        raise


# ── Happy Eyeballs Direct Dialer ────────────────────────────────────────
async def dial_happy_eyeballs(
    ips: Sequence[str],
    port: int,
    timeout: float = DEFAULT_DIAL_TIMEOUT,
    stagger_s: float = 0.15,
) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
    """Attempt up to 4 target IPs with staggered concurrent Happy Eyeballs dialing."""
    targets = list(ips)[:4]
    if not targets:
        raise OSError("no dialable upstream IPs")

    deadline = time.monotonic() + max(0.2, float(timeout))
    winner: tuple[asyncio.StreamReader, asyncio.StreamWriter] | None = None
    tasks: list[asyncio.Task[tuple[asyncio.StreamReader, asyncio.StreamWriter]]] = []
    last_exc: Exception | None = None

    async def _dial_one(ip: str, delay: float) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
        if delay > 0:
            await asyncio.sleep(delay)
        rem = deadline - time.monotonic()
        if rem <= 0:
            raise asyncio.TimeoutError("dial timeout exceeded")
        r, w = await asyncio.wait_for(
            asyncio.open_connection(ip, int(port), limit=SPLICE_BUF_BYTES),
            timeout=rem,
        )
        _tune_tcp_socket(w)
        return r, w

    try:
        for idx, ip in enumerate(targets):
            tasks.append(asyncio.create_task(_dial_one(ip, idx * stagger_s)))

        pending: set[asyncio.Task[tuple[asyncio.StreamReader, asyncio.StreamWriter]]] = set(tasks)
        while pending:
            rem = deadline - time.monotonic()
            if rem <= 0:
                raise asyncio.TimeoutError("all Happy Eyeballs dial attempts timed out")
            done, pending = await asyncio.wait(
                pending,
                timeout=rem,
                return_when=asyncio.FIRST_COMPLETED,
            )
            if not done:
                raise asyncio.TimeoutError("all Happy Eyeballs dial attempts timed out")
            for t in done:
                try:
                    res = t.result()
                except asyncio.CancelledError:
                    continue
                except Exception as exc:
                    last_exc = exc
                    continue
                if winner is None:
                    winner = res
                else:
                    # Close extra simultaneous winner immediately
                    _r, w = res
                    w.close()
            if winner is not None:
                return winner

        raise last_exc or OSError("all dial attempts failed")
    finally:
        for t in tasks:
            if not t.done():
                t.cancel()
        if tasks:
            done_res = await asyncio.gather(*tasks, return_exceptions=True)
            for item in done_res:
                if isinstance(item, tuple) and item is not winner:
                    item[1].close()


# ── Traffic Accounting & Atomic Snapshot Writer ─────────────────────────
class TrafficStats:
    """In-memory connection/byte accounting with active gauges, 1h/24h/7d/30d rollups & atomic snapshots."""

    def __init__(self) -> None:
        self.started_at: float = time.time()
        self.active_conns: int = 0
        self.active_by_user: dict[str, int] = {}
        self.active_by_preset: dict[str, int] = {}
        self.active_by_device: dict[str, int] = {}
        self.own_conns_total: int = 0
        self.conns_total: int = 0
        self.conns_denied: int = 0
        self.conns_denied_acl: int = 0
        self.conns_denied_sni: int = 0
        self.conns_denied_rate: int = 0
        self.conns_denied_ssrf: int = 0
        self.dial_errors: int = 0
        self.bytes_up: int = 0
        self.bytes_down: int = 0
        self.by_preset: dict[str, dict[str, int]] = {}
        self.by_preset_users: dict[str, dict[str, dict[str, Any]]] = {}
        self.top_hosts: dict[str, dict[str, Any]] = {}
        self.by_client: dict[str, dict[str, Any]] = {}
        self.by_device: dict[str, dict[str, Any]] = {}
        self.buckets_1m: dict[int, dict[str, int]] = {}
        self.buckets_30m: dict[int, dict[str, int]] = {}
        self.buckets_1h: dict[int, dict[str, int]] = {}
        self.dim_1m: dict[int, dict[str, list[int]]] = {}
        self.dim_1h: dict[int, dict[str, list[int]]] = {}
        self._dirty_gen: int = 1
        self._persist_gen: int = 0
        self._flushed_live_gen: int = 0
        self._flushed_persist_gen: int = 0

    @property
    def dirty_gen(self) -> int:
        return self._dirty_gen

    @property
    def persist_gen(self) -> int:
        return self._persist_gen

    @property
    def dirty(self) -> bool:
        return self._dirty_gen != self._flushed_live_gen

    @dirty.setter
    def dirty(self, val: bool) -> None:
        if val:
            self._dirty_gen += 1
        else:
            self._flushed_live_gen = self._dirty_gen

    @property
    def persist_dirty(self) -> bool:
        return self._persist_gen != self._flushed_persist_gen

    @persist_dirty.setter
    def persist_dirty(self, val: bool) -> None:
        if val:
            self._persist_gen += 1
        else:
            self._flushed_persist_gen = self._persist_gen

    def flush_stats(
        self,
        stats_path: str | Path = "",
        persist_path: str | Path = "",
        *,
        persist: bool = False,
        force_live: bool = False,
        force: bool = False,
    ) -> bool:
        """Atomically flush stats JSON, gated by dirty-generation counters unless forced."""
        sp = str(stats_path or "").strip()
        pp = str(persist_path or "").strip()
        live_gen = self._dirty_gen
        persist_gen = self._persist_gen
        live_dirty = live_gen != self._flushed_live_gen
        persist_dirty = persist_gen != self._flushed_persist_gen

        need_live = bool(sp) and (live_dirty or force_live or force or (persist and not Path(sp).exists()))
        need_persist = bool(persist and pp) and (persist_dirty or force or not Path(pp).exists())
        if not need_live and not need_persist:
            return False

        snap = self.snapshot()
        wrote_live = False
        if need_live:
            try:
                _atomic_write_json(Path(sp), snap, mode=0o640, do_fsync=False)
                self._flushed_live_gen = live_gen
                wrote_live = True
            except OSError as exc:
                LOG.warning("failed writing stats %s: %s", sp, exc)
        if need_persist:
            try:
                _atomic_write_json(Path(pp), snap, mode=0o640, do_fsync=True)
                self._flushed_persist_gen = persist_gen
            except OSError as exc:
                LOG.warning("failed persisting stats %s: %s", pp, exc)
        return wrote_live

    def inc_active(self, user_id: str, preset: str, device_prefix: str = "") -> None:
        cid = user_id or "unknown"
        pid = preset or "custom"
        self.active_by_user[cid] = self.active_by_user.get(cid, 0) + 1
        self.active_by_preset[pid] = self.active_by_preset.get(pid, 0) + 1
        if device_prefix:
            self.active_by_device[device_prefix] = self.active_by_device.get(device_prefix, 0) + 1
        self.dirty = True

    def dec_active(self, user_id: str, preset: str, device_prefix: str = "") -> None:
        cid = user_id or "unknown"
        pid = preset or "custom"
        for mapping, key in (
            (self.active_by_user, cid),
            (self.active_by_preset, pid),
            (self.active_by_device, device_prefix),
        ):
            if not key:
                continue
            nxt = mapping.get(key, 0) - 1
            if nxt <= 0:
                mapping.pop(key, None)
            else:
                mapping[key] = nxt
        self.dirty = True

    def _touch_bucket(self, mapping: dict[int, dict[str, int]], step: int, keep: int,
                      now: float, conns: int = 0, up: int = 0, down: int = 0) -> None:
        slot = int(now // step) * step
        rec = mapping.get(slot)
        if rec is None:
            rec = {"ts": slot, "conns": 0, "bytes_up": 0, "bytes_down": 0}
            mapping[slot] = rec
        rec["conns"] += conns
        rec["bytes_up"] += up
        rec["bytes_down"] += down
        cutoff = slot - step * keep
        if len(mapping) > keep + 4:
            for old_k in [k for k in mapping if k < cutoff]:
                mapping.pop(old_k, None)

    def _touch_dim(
        self,
        mapping: dict[int, dict[str, list[int]]],
        step: int,
        keep: int,
        now: float,
        dim_key: str,
        conns: int = 0,
        up: int = 0,
        down: int = 0,
    ) -> None:
        if conns <= 0 and up <= 0 and down <= 0:
            return
        slot = int(now // step) * step
        slot_map = mapping.get(slot)
        if slot_map is None:
            slot_map = {}
            mapping[slot] = slot_map
        vals = slot_map.get(dim_key)
        if vals is None:
            if len(slot_map) >= DIM_SLOT_KEYS_MAX:
                return
            slot_map[dim_key] = [conns, up, down]
        else:
            vals[0] += conns
            vals[1] += up
            vals[2] += down
        cutoff = slot - step * keep
        if len(mapping) > keep + 4:
            for old_k in [k for k in mapping if k < cutoff]:
                mapping.pop(old_k, None)

    def record_own_conn(self) -> None:
        self.own_conns_total += 1
        self.dirty = True

    def record_denied(self, reason: str) -> None:
        self.conns_denied += 1
        if reason == "acl":
            self.conns_denied_acl += 1
        elif reason == "sni":
            self.conns_denied_sni += 1
        elif reason == "rate":
            self.conns_denied_rate += 1
        elif reason == "ssrf":
            self.conns_denied_ssrf += 1
        self.dirty = True
        self.persist_dirty = True

    def record_dial_error(self) -> None:
        self.dial_errors += 1
        self.dirty = True
        self.persist_dirty = True

    def record_target_start(
        self,
        host: str,
        preset: str,
        user_id: str,
        user_name: str,
        now: float | None = None,
        *,
        device_prefix: str = "",
        client_ip: str = "",
    ) -> None:
        ts = now if now is not None else time.time()
        pid = preset or "custom"
        cid = user_id or "unknown"
        uname = user_name or cid
        self.conns_total += 1

        p_rec = self.by_preset.setdefault(pid, {"conns": 0, "bytes_up": 0, "bytes_down": 0})
        p_rec["conns"] += 1

        pu_map = self.by_preset_users.setdefault(pid, {})
        pu_rec = pu_map.get(cid)
        if pu_rec is None:
            if len(pu_map) >= PRESET_USERS_TRACKED:
                victim = min(
                    pu_map,
                    key=lambda k: (pu_map[k]["bytes_down"] + pu_map[k]["bytes_up"], pu_map[k]["last_seen"]),
                )
                pu_map.pop(victim, None)
            pu_rec = {
                "user_id": cid,
                "user_name": uname,
                "conns": 0,
                "bytes_up": 0,
                "bytes_down": 0,
                "last_seen": int(ts),
            }
            pu_map[cid] = pu_rec
        pu_rec["conns"] += 1
        if user_name:
            pu_rec["user_name"] = user_name
        pu_rec["last_seen"] = int(ts)

        h_rec = self.top_hosts.get(host)
        if h_rec is None:
            if len(self.top_hosts) >= TOP_HOSTS_TRACKED:
                victim = min(
                    self.top_hosts,
                    key=lambda k: (self.top_hosts[k]["bytes_down"] + self.top_hosts[k]["bytes_up"],
                                   self.top_hosts[k]["conns"]),
                )
                self.top_hosts.pop(victim, None)
            h_rec = {"host": host, "preset": pid, "conns": 0,
                     "bytes_up": 0, "bytes_down": 0, "last_seen": int(ts)}
            self.top_hosts[host] = h_rec
        h_rec["conns"] += 1
        h_rec["preset"] = preset or h_rec.get("preset") or "custom"
        h_rec["last_seen"] = int(ts)

        c_rec = self.by_client.get(cid)
        if c_rec is None:
            if len(self.by_client) >= CLIENTS_TRACKED:
                victim = min(self.by_client, key=lambda k: self.by_client[k].get("last_seen", 0))
                self.by_client.pop(victim, None)
            c_rec = {"user_id": cid, "user_name": uname, "conns": 0,
                     "bytes_up": 0, "bytes_down": 0, "last_seen": int(ts)}
            self.by_client[cid] = c_rec
        c_rec["conns"] += 1
        if user_name:
            c_rec["user_name"] = user_name
        c_rec["last_seen"] = int(ts)

        if device_prefix:
            d_rec = self.by_device.get(device_prefix)
            if d_rec is None:
                if len(self.by_device) >= CLIENTS_TRACKED:
                    victim = min(self.by_device, key=lambda k: self.by_device[k].get("last_seen", 0))
                    self.by_device.pop(victim, None)
                d_rec = {
                    "prefix": device_prefix,
                    "ip": client_ip or device_prefix.split("/", 1)[0],
                    "user_id": cid,
                    "user_name": uname,
                    "conns": 0,
                    "bytes_up": 0,
                    "bytes_down": 0,
                    "last_seen": int(ts),
                    "last_host": host,
                }
                self.by_device[device_prefix] = d_rec
            d_rec["conns"] += 1
            if client_ip:
                d_rec["ip"] = client_ip
            d_rec["user_id"] = cid
            if user_name:
                d_rec["user_name"] = user_name
            d_rec["last_seen"] = int(ts)
            if host:
                d_rec["last_host"] = host

        dim_key = f"{cid}\t{pid}"
        self._touch_bucket(self.buckets_1m, 60, BUCKETS_1M_COUNT, ts, conns=1)
        self._touch_bucket(self.buckets_30m, 1800, BUCKETS_30M_COUNT, ts, conns=1)
        self._touch_bucket(self.buckets_1h, 3600, BUCKETS_1H_COUNT, ts, conns=1)
        self._touch_dim(self.dim_1m, 60, DIM_1M_COUNT, ts, dim_key, conns=1)
        self._touch_dim(self.dim_1h, 3600, DIM_1H_COUNT, ts, dim_key, conns=1)
        self.dirty = True
        self.persist_dirty = True

    def record_target_bytes(
        self,
        host: str,
        preset: str,
        user_id: str,
        up: int,
        down: int,
        now: float | None = None,
        *,
        device_prefix: str = "",
        client_ip: str = "",
    ) -> None:
        if up <= 0 and down <= 0:
            return
        ts = now if now is not None else time.time()
        pid = preset or "custom"
        cid = user_id or "unknown"
        self.bytes_up += up
        self.bytes_down += down

        p_rec = self.by_preset.setdefault(pid, {"conns": 0, "bytes_up": 0, "bytes_down": 0})
        p_rec["bytes_up"] += up
        p_rec["bytes_down"] += down

        pu_map = self.by_preset_users.get(pid)
        if pu_map is not None:
            pu_rec = pu_map.get(cid)
            if pu_rec is not None:
                pu_rec["bytes_up"] += up
                pu_rec["bytes_down"] += down
                pu_rec["last_seen"] = int(ts)

        h_rec = self.top_hosts.get(host)
        if h_rec is not None:
            h_rec["bytes_up"] += up
            h_rec["bytes_down"] += down
            h_rec["last_seen"] = int(ts)

        c_rec = self.by_client.get(cid)
        if c_rec is not None:
            c_rec["bytes_up"] += up
            c_rec["bytes_down"] += down
            c_rec["last_seen"] = int(ts)

        if device_prefix:
            d_rec = self.by_device.get(device_prefix)
            if d_rec is not None:
                d_rec["bytes_up"] += up
                d_rec["bytes_down"] += down
                d_rec["last_seen"] = int(ts)
                if client_ip:
                    d_rec["ip"] = client_ip
                if host:
                    d_rec["last_host"] = host

        dim_key = f"{cid}\t{pid}"
        self._touch_bucket(self.buckets_1m, 60, BUCKETS_1M_COUNT, ts, up=up, down=down)
        self._touch_bucket(self.buckets_30m, 1800, BUCKETS_30M_COUNT, ts, up=up, down=down)
        self._touch_bucket(self.buckets_1h, 3600, BUCKETS_1H_COUNT, ts, up=up, down=down)
        self._touch_dim(self.dim_1m, 60, DIM_1M_COUNT, ts, dim_key, up=up, down=down)
        self._touch_dim(self.dim_1h, 3600, DIM_1H_COUNT, ts, dim_key, up=up, down=down)
        self.dirty = True
        self.persist_dirty = True

    def _export_buckets(self, mapping: dict[int, dict[str, int]], step: int, count: int, now: float) -> list[dict[str, int]]:
        cur_slot = int(now // step) * step
        start_slot = cur_slot - step * (count - 1)
        out: list[dict[str, int]] = []
        for idx in range(count):
            slot = start_slot + idx * step
            rec = mapping.get(slot)
            if rec is not None:
                out.append({
                    "ts": slot,
                    "conns": int(rec["conns"]),
                    "bytes_up": int(rec["bytes_up"]),
                    "bytes_down": int(rec["bytes_down"]),
                })
            else:
                out.append({"ts": slot, "conns": 0, "bytes_up": 0, "bytes_down": 0})
        return out

    def _export_sparse_buckets(self, mapping: dict[int, dict[str, int]], step: int, count: int, now: float) -> list[dict[str, int]]:
        cur_slot = int(now // step) * step
        start_slot = cur_slot - step * (count - 1)
        out: list[dict[str, int]] = []
        for slot in sorted(mapping):
            if slot < start_slot:
                continue
            rec = mapping[slot]
            if rec["conns"] or rec["bytes_up"] or rec["bytes_down"]:
                out.append({
                    "ts": int(slot),
                    "conns": int(rec["conns"]),
                    "bytes_up": int(rec["bytes_up"]),
                    "bytes_down": int(rec["bytes_down"]),
                })
        return out

    def _export_dim(self, mapping: dict[int, dict[str, list[int]]], step: int, count: int, now: float) -> dict[str, dict[str, list[int]]]:
        cur_slot = int(now // step) * step
        start_slot = cur_slot - step * (count - 1)
        out: dict[str, dict[str, list[int]]] = {}
        for slot in sorted(mapping):
            if slot < start_slot:
                continue
            smap = mapping[slot]
            if not smap:
                continue
            clean_smap: dict[str, list[int]] = {}
            for dk, vals in smap.items():
                if vals[0] or vals[1] or vals[2]:
                    clean_smap[dk] = [int(vals[0]), int(vals[1]), int(vals[2])]
            if clean_smap:
                out[str(int(slot))] = clean_smap
        return out

    def snapshot(self, now: float | None = None) -> dict[str, Any]:
        ts = now if now is not None else time.time()
        top_h = sorted(
            self.top_hosts.values(),
            key=lambda x: (x["bytes_down"] + x["bytes_up"], x["conns"]),
            reverse=True,
        )[:TOP_HOSTS_EXPORTED]
        clients = sorted(
            self.by_client.values(),
            key=lambda x: (x["bytes_down"] + x["bytes_up"], x["conns"]),
            reverse=True,
        )
        devices = sorted(
            self.by_device.values(),
            key=lambda x: (x["bytes_down"] + x["bytes_up"], x["conns"]),
            reverse=True,
        )
        by_preset_users_out: dict[str, dict[str, dict[str, Any]]] = {}
        for pid, umap in sorted(self.by_preset_users.items()):
            by_preset_users_out[pid] = {uid: dict(urec) for uid, urec in umap.items()}
        return {
            "version": 2,
            "updated_at": int(ts),
            "updated_at_ms": int(ts * 1000),
            "started_at": int(self.started_at),
            "uptime_s": max(0, int(ts - self.started_at)),
            "active_conns": self.active_conns,
            "active_by_user": {k: int(v) for k, v in self.active_by_user.items() if v > 0},
            "active_by_preset": {k: int(v) for k, v in self.active_by_preset.items() if v > 0},
            "active_by_device": {k: int(v) for k, v in self.active_by_device.items() if v > 0},
            "own_conns_total": self.own_conns_total,
            "conns_total": self.conns_total,
            "conns_denied": self.conns_denied,
            "conns_denied_acl": self.conns_denied_acl,
            "conns_denied_sni": self.conns_denied_sni,
            "conns_denied_rate": self.conns_denied_rate,
            "conns_denied_ssrf": self.conns_denied_ssrf,
            "dial_errors": self.dial_errors,
            "bytes_up": self.bytes_up,
            "bytes_down": self.bytes_down,
            "by_preset": {k: dict(v) for k, v in sorted(self.by_preset.items())},
            "by_preset_users": by_preset_users_out,
            "top_hosts": [dict(x) for x in top_h],
            "by_client": [dict(x) for x in clients],
            "by_device": [dict(x) for x in devices],
            "buckets_1m": self._export_buckets(self.buckets_1m, 60, BUCKETS_1M_COUNT, ts),
            "buckets_30m": self._export_buckets(self.buckets_30m, 1800, BUCKETS_30M_COUNT, ts),
            "buckets_1h": self._export_sparse_buckets(self.buckets_1h, 3600, BUCKETS_1H_COUNT, ts),
            "dim_1m": self._export_dim(self.dim_1m, 60, DIM_1M_COUNT, ts),
            "dim_1h": self._export_dim(self.dim_1h, 3600, DIM_1H_COUNT, ts),
        }

    def load_persisted(self, path: str | Path) -> None:
        p = Path(path)
        _assert_no_symlink(p)
        if not p.is_file():
            return
        try:
            doc = json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            return
        if not isinstance(doc, dict):
            return
        for k in (
            "own_conns_total", "conns_total", "conns_denied",
            "conns_denied_acl", "conns_denied_sni", "conns_denied_rate",
            "conns_denied_ssrf", "dial_errors", "bytes_up", "bytes_down",
        ):
            val = doc.get(k)
            if isinstance(val, int) and not isinstance(val, bool) and val >= 0:
                setattr(self, k, val)
        if isinstance(doc.get("by_preset"), dict):
            for k, v in doc["by_preset"].items():
                if isinstance(k, str) and isinstance(v, dict):
                    self.by_preset[k] = {
                        "conns": int(v.get("conns") or 0),
                        "bytes_up": int(v.get("bytes_up") or 0),
                        "bytes_down": int(v.get("bytes_down") or 0),
                    }
        if isinstance(doc.get("by_preset_users"), dict):
            for pid, umap in doc["by_preset_users"].items():
                if not isinstance(pid, str) or not isinstance(umap, dict):
                    continue
                dest = self.by_preset_users.setdefault(pid, {})
                for uid, urec in list(umap.items())[:PRESET_USERS_TRACKED]:
                    if not isinstance(uid, str) or not isinstance(urec, dict):
                        continue
                    dest[uid] = {
                        "user_id": str(urec.get("user_id") or uid),
                        "user_name": str(urec.get("user_name") or uid),
                        "conns": int(urec.get("conns") or 0),
                        "bytes_up": int(urec.get("bytes_up") or 0),
                        "bytes_down": int(urec.get("bytes_down") or 0),
                        "last_seen": int(urec.get("last_seen") or 0),
                    }
        if isinstance(doc.get("top_hosts"), list):
            for item in doc["top_hosts"][:TOP_HOSTS_TRACKED]:
                if isinstance(item, dict) and item.get("host"):
                    h = str(item["host"])
                    self.top_hosts[h] = {
                        "host": h,
                        "preset": str(item.get("preset") or "custom"),
                        "conns": int(item.get("conns") or 0),
                        "bytes_up": int(item.get("bytes_up") or 0),
                        "bytes_down": int(item.get("bytes_down") or 0),
                        "last_seen": int(item.get("last_seen") or 0),
                    }
        if isinstance(doc.get("by_client"), list):
            for item in doc["by_client"][:CLIENTS_TRACKED]:
                if isinstance(item, dict) and item.get("user_id"):
                    cid = str(item["user_id"])
                    self.by_client[cid] = {
                        "user_id": cid,
                        "user_name": str(item.get("user_name") or cid),
                        "conns": int(item.get("conns") or 0),
                        "bytes_up": int(item.get("bytes_up") or 0),
                        "bytes_down": int(item.get("bytes_down") or 0),
                        "last_seen": int(item.get("last_seen") or 0),
                    }
        raw_devs = doc.get("by_device")
        dev_items: list[dict[str, Any]] = []
        if isinstance(raw_devs, list):
            dev_items = [x for x in raw_devs[:CLIENTS_TRACKED] if isinstance(x, dict)]
        elif isinstance(raw_devs, dict):
            for pref_k, v in list(raw_devs.items())[:CLIENTS_TRACKED]:
                if isinstance(v, dict):
                    item = dict(v)
                    item.setdefault("prefix", str(pref_k))
                    dev_items.append(item)
        for item in dev_items:
            pref = str(item.get("prefix") or "").strip()
            if not pref:
                continue
            cid = str(item.get("user_id") or "unknown")
            self.by_device[pref] = {
                "prefix": pref,
                "ip": str(item.get("ip") or pref.split("/", 1)[0]),
                "user_id": cid,
                "user_name": str(item.get("user_name") or cid),
                "conns": int(item.get("conns") or 0),
                "bytes_up": int(item.get("bytes_up") or 0),
                "bytes_down": int(item.get("bytes_down") or 0),
                "last_seen": int(item.get("last_seen") or 0),
                "last_host": str(item.get("last_host") or ""),
            }
        now = time.time()
        for attr, step, count in (
            ("buckets_1m", 60, BUCKETS_1M_COUNT),
            ("buckets_30m", 1800, BUCKETS_30M_COUNT),
            ("buckets_1h", 3600, BUCKETS_1H_COUNT),
        ):
            raw_b = doc.get(attr)
            if isinstance(raw_b, list):
                cutoff = int(now // step) * step - step * count
                target = getattr(self, attr)
                for b in raw_b:
                    if isinstance(b, dict) and isinstance(b.get("ts"), int) and b["ts"] >= cutoff:
                        if b.get("conns") or b.get("bytes_up") or b.get("bytes_down"):
                            target[b["ts"]] = {
                                "ts": int(b["ts"]),
                                "conns": int(b.get("conns") or 0),
                                "bytes_up": int(b.get("bytes_up") or 0),
                                "bytes_down": int(b.get("bytes_down") or 0),
                            }
        for attr, step, count in (("dim_1m", 60, DIM_1M_COUNT), ("dim_1h", 3600, DIM_1H_COUNT)):
            raw_d = doc.get(attr)
            if isinstance(raw_d, dict):
                cutoff = int(now // step) * step - step * count
                target_d = getattr(self, attr)
                for slot_k, smap in raw_d.items():
                    try:
                        slot_i = int(slot_k)
                    except (TypeError, ValueError):
                        continue
                    if slot_i < cutoff or not isinstance(smap, dict):
                        continue
                    clean_s: dict[str, list[int]] = {}
                    for dk, vals in list(smap.items())[:DIM_SLOT_KEYS_MAX]:
                        if isinstance(dk, str) and isinstance(vals, (list, tuple)) and len(vals) >= 3:
                            c0, u0, d0 = int(vals[0] or 0), int(vals[1] or 0), int(vals[2] or 0)
                            if c0 > 0 or u0 > 0 or d0 > 0:
                                clean_s[dk] = [c0, u0, d0]
                    if clean_s:
                        target_d[slot_i] = clean_s

        # [S1] One-time legacy migration for v1.3.4 persisted snapshots lacking buckets_1h / dim_1h:
        # backfill hourly buckets & dimensional rollups so the first post-upgrade connection never
        # shadows historical traffic.
        migrated_legacy = False
        cutoff_1h = int(now // 3600) * 3600 - 3600 * (BUCKETS_1H_COUNT - 1)
        if not self.buckets_1h and (self.buckets_30m or self.buckets_1m):
            src_bkts = self.buckets_30m if self.buckets_30m else self.buckets_1m
            for bts, brec in src_bkts.items():
                h_slot = int(bts // 3600) * 3600
                if h_slot < cutoff_1h:
                    continue
                dst = self.buckets_1h.get(h_slot)
                if dst is None:
                    dst = {"ts": h_slot, "conns": 0, "bytes_up": 0, "bytes_down": 0}
                    self.buckets_1h[h_slot] = dst
                dst["conns"] += int(brec.get("conns") or 0)
                dst["bytes_up"] += int(brec.get("bytes_up") or 0)
                dst["bytes_down"] += int(brec.get("bytes_down") or 0)
            if self.buckets_1h:
                migrated_legacy = True

        if not self.dim_1h and (self.by_client or self.by_preset):
            doc_upd = int(doc.get("updated_at") or 0)
            max_cli_ls = max((int(c.get("last_seen") or 0) for c in self.by_client.values()), default=0)
            fallback_ls = max(doc_upd, max_cli_ls) or int(now)

            preset_ls: dict[str, int] = {}
            for hrec in self.top_hosts.values():
                pid_h = str(hrec.get("preset") or "custom").strip() or "custom"
                hls = int(hrec.get("last_seen") or 0)
                if hls > preset_ls.get(pid_h, 0):
                    preset_ls[pid_h] = hls

            clients_active: list[tuple[str, str, int, int, int, int]] = []
            for uid, crec in self.by_client.items():
                cn, up, dn = int(crec.get("conns") or 0), int(crec.get("bytes_up") or 0), int(crec.get("bytes_down") or 0)
                if cn > 0 or up > 0 or dn > 0:
                    cls = int(crec.get("last_seen") or fallback_ls)
                    clients_active.append((uid, str(crec.get("user_name") or uid), cn, up, dn, cls))

            presets_active: list[tuple[str, int, int, int, int]] = []
            for pid, prec in self.by_preset.items():
                cn, up, dn = int(prec.get("conns") or 0), int(prec.get("bytes_up") or 0), int(prec.get("bytes_down") or 0)
                if cn > 0 or up > 0 or dn > 0:
                    pls = preset_ls.get(pid) or fallback_ls
                    presets_active.append((pid, cn, up, dn, pls))

            attributed: list[tuple[str, str, str, int, int, int, int]] = []
            used_clients: set[str] = set()
            unmatched_presets: list[tuple[str, int, int, int, int]] = []
            cli_by_id = {c[0]: c for c in clients_active}

            for pid, cn, up, dn, pls in presets_active:
                pu_existing = self.by_preset_users.get(pid)
                if pu_existing:
                    for uid, urec in pu_existing.items():
                        uc, uu, ud = int(urec.get("conns") or 0), int(urec.get("bytes_up") or 0), int(urec.get("bytes_down") or 0)
                        if uc > 0 or uu > 0 or ud > 0:
                            uls = int(urec.get("last_seen") or pls)
                            attributed.append((uid, str(urec.get("user_name") or uid), pid, uc, uu, ud, uls))
                            used_clients.add(uid)
                    continue
                if len(clients_active) == 1:
                    c0 = clients_active[0]
                    attributed.append((c0[0], c0[1], pid, cn, up, dn, c0[5] or pls))
                    used_clients.add(c0[0])
                    continue
                exact = next(
                    (c for c in clients_active if c[0] not in used_clients and c[4] == dn and c[3] == up and c[2] == cn),
                    None,
                )
                if exact is None:
                    exact = next(
                        (c for c in clients_active if c[0] not in used_clients and c[4] == dn and c[3] == up),
                        None,
                    )
                if exact is not None:
                    attributed.append((exact[0], exact[1], pid, cn, up, dn, exact[5] or pls))
                    used_clients.add(exact[0])
                else:
                    unmatched_presets.append((pid, cn, up, dn, pls))

            rem_clients = [c for c in clients_active if c[0] not in used_clients]
            if len(unmatched_presets) == 1 and len(rem_clients) == 1:
                pid, cn, up, dn, pls = unmatched_presets[0]
                rc0 = rem_clients[0]
                attributed.append((rc0[0], rc0[1], pid, cn, up, dn, rc0[5] or pls))
                used_clients.add(rc0[0])
                unmatched_presets = []
                rem_clients = []

            for pid, cn, up, dn, pls in unmatched_presets:
                attributed.append(("unknown", "unknown", pid, cn, up, dn, pls))
            for uid, uname, cn, up, dn, cls in rem_clients:
                if uid not in used_clients:
                    attributed.append((uid, uname, "custom", cn, up, dn, cls))

            cur_m_cut = int(now // 60) * 60 - 60 * (DIM_1M_COUNT - 1)
            had_buckets_1h = bool(self.buckets_1h)
            for uid, uname, pid, cn, up, dn, els in attributed:
                if els <= 0:
                    els = fallback_ls
                h_slot = int(els // 3600) * 3600
                if h_slot >= cutoff_1h:
                    dk = f"{uid}\t{pid}"
                    self._touch_dim(self.dim_1h, 3600, DIM_1H_COUNT, float(h_slot), dk, conns=cn, up=up, down=dn)
                    if not had_buckets_1h:
                        self._touch_bucket(self.buckets_1h, 3600, BUCKETS_1H_COUNT, float(h_slot), conns=cn, up=up, down=dn)
                    m_slot = int(els // 60) * 60
                    if m_slot >= cur_m_cut and (now - els) < 3600.0:
                        self._touch_dim(self.dim_1m, 60, DIM_1M_COUNT, float(m_slot), dk, conns=cn, up=up, down=dn)
                    if uid != "unknown":
                        pu_map = self.by_preset_users.setdefault(pid, {})
                        if uid not in pu_map and len(pu_map) < PRESET_USERS_TRACKED:
                            pu_map[uid] = {
                                "user_id": uid,
                                "user_name": (cli_by_id[uid][1] if uid in cli_by_id else uname),
                                "conns": cn,
                                "bytes_up": up,
                                "bytes_down": dn,
                                "last_seen": int(els),
                            }
                    migrated_legacy = True

        if migrated_legacy:
            self.persist_dirty = True
        self.dirty = True


def _empty_win_stat() -> dict[str, int]:
    return {"conns": 0, "bytes_up": 0, "bytes_down": 0, "bytes_total": 0}


def _add_win_stat(dst: dict[str, int], conns: int, up: int, down: int) -> None:
    dst["conns"] += conns
    dst["bytes_up"] += up
    dst["bytes_down"] += down
    dst["bytes_total"] += up + down


def summarize_windows(stats_doc: Mapping[str, Any], now: float | None = None) -> dict[str, Any]:
    """Compute 1h/24h/7d/30d totals, by_user, by_preset (with top-20 users), by_device & live gauges (<1ms)."""
    doc = stats_doc if isinstance(stats_doc, Mapping) else {}
    ts = float(now) if now is not None else time.time()
    cur_m = int(ts // 60) * 60
    cur_h = int(ts // 3600) * 3600
    cut_1m = cur_m - 60 * (DIM_1M_COUNT - 1)
    cut_24h = cur_h - 3600 * 23
    cut_7d = cur_h - 3600 * (168 - 1)
    cut_30d = cur_h - 3600 * (DIM_1H_COUNT - 1)

    totals: dict[str, dict[str, int]] = {w: _empty_win_stat() for w in SUMMARY_WINDOWS}
    by_user: dict[str, dict[str, dict[str, int]]] = {}
    user_series: dict[str, dict[str, list[int]]] = {}
    by_preset_tot: dict[str, dict[str, dict[str, int]]] = {}
    by_preset_usr: dict[str, dict[str, dict[str, dict[str, int]]]] = {}
    user_names: dict[str, str] = {}

    _SERIES_LEN: dict[str, int] = {"1h": 30, "24h": 24, "7d": 28, "30d": 30}

    def _ensure_user_series(uid: str) -> dict[str, list[int]]:
        ser = user_series.get(uid)
        if ser is None:
            ser = {w: [0] * n for w, n in _SERIES_LEN.items()}
            user_series[uid] = ser
        return ser

    def _ensure_user(uid: str) -> dict[str, dict[str, int]]:
        rec = by_user.get(uid)
        if rec is None:
            rec = {w: _empty_win_stat() for w in SUMMARY_WINDOWS}
            by_user[uid] = rec
            _ensure_user_series(uid)
        return rec

    def _ensure_preset(pid: str) -> tuple[dict[str, dict[str, int]], dict[str, dict[str, dict[str, int]]]]:
        pt = by_preset_tot.get(pid)
        if pt is None:
            pt = {w: _empty_win_stat() for w in SUMMARY_WINDOWS}
            by_preset_tot[pid] = pt
            by_preset_usr[pid] = {w: {} for w in SUMMARY_WINDOWS}
        return pt, by_preset_usr[pid]

    # Collect known user_name labels from by_client, by_preset_users, and by_device
    raw_clients = doc.get("by_client")
    clients_list: list[dict[str, Any]] = [c for c in raw_clients if isinstance(c, dict)] if isinstance(raw_clients, list) else []
    for c in clients_list:
        uid = str(c.get("user_id") or "").strip()
        if uid:
            uname = str(c.get("user_name") or "").strip()
            if uname:
                user_names[uid] = uname
            _ensure_user(uid)

    raw_pu = doc.get("by_preset_users")
    if isinstance(raw_pu, dict):
        for pid, umap in raw_pu.items():
            if not isinstance(pid, str) or not isinstance(umap, dict):
                continue
            _ensure_preset(pid)
            for uid, urec in umap.items():
                if isinstance(uid, str) and isinstance(urec, dict):
                    uname = str(urec.get("user_name") or "").strip()
                    if uname and uid not in user_names:
                        user_names[uid] = uname

    # Normalize by_device (supports list or dict)
    by_device: dict[str, dict[str, Any]] = {}
    raw_devs = doc.get("by_device")
    dev_iter: list[dict[str, Any]] = []
    if isinstance(raw_devs, list):
        dev_iter = [d for d in raw_devs if isinstance(d, dict)]
    elif isinstance(raw_devs, dict):
        for pk, dv in raw_devs.items():
            if isinstance(dv, dict):
                cp = dict(dv)
                cp.setdefault("prefix", str(pk))
                dev_iter.append(cp)
    for d in dev_iter:
        pref = str(d.get("prefix") or "").strip()
        if not pref:
            continue
        uid = str(d.get("user_id") or "unknown")
        uname = str(d.get("user_name") or user_names.get(uid) or uid)
        if uid and uname and uid not in user_names:
            user_names[uid] = uname
        up = int(d.get("bytes_up") or 0)
        dn = int(d.get("bytes_down") or 0)
        by_device[pref] = {
            "prefix": pref,
            "ip": str(d.get("ip") or pref.split("/", 1)[0]),
            "user_id": uid,
            "user_name": uname,
            "conns": int(d.get("conns") or 0),
            "bytes_up": up,
            "bytes_down": dn,
            "bytes_total": up + dn,
            "last_seen": int(d.get("last_seen") or 0),
            "last_host": str(d.get("last_host") or ""),
        }

    raw_dim_1m = doc.get("dim_1m")
    raw_dim_1h = doc.get("dim_1h")
    has_dim_1m = isinstance(raw_dim_1m, dict) and bool(raw_dim_1m)
    has_dim_1h = isinstance(raw_dim_1h, dict) and bool(raw_dim_1h)

    def _record_dim_entry(w: str, uid: str, pid: str, c: int, u: int, d: int) -> None:
        _add_win_stat(totals[w], c, u, d)
        _add_win_stat(_ensure_user(uid)[w], c, u, d)
        pt, pu_w = _ensure_preset(pid)
        _add_win_stat(pt[w], c, u, d)
        urec = pu_w[w].get(uid)
        if urec is None:
            urec = _empty_win_stat()
            pu_w[w][uid] = urec
        _add_win_stat(urec, c, u, d)

    if has_dim_1m or has_dim_1h:
        if has_dim_1m:
            for slot_k, smap in raw_dim_1m.items():
                try:
                    slot_i = int(slot_k)
                except (TypeError, ValueError):
                    continue
                if slot_i < cut_1m or not isinstance(smap, dict):
                    continue
                idx_1h = min(29, max(0, (slot_i - cut_1m) // 120))
                for dk, vals in smap.items():
                    if not isinstance(dk, str) or "\t" not in dk or not isinstance(vals, (list, tuple)) or len(vals) < 3:
                        continue
                    c, u, d = int(vals[0] or 0), int(vals[1] or 0), int(vals[2] or 0)
                    if c <= 0 and u <= 0 and d <= 0:
                        continue
                    uid, pid = dk.split("\t", 1)
                    bt = u + d
                    _record_dim_entry("1h", uid, pid, c, u, d)
                    user_series[uid]["1h"][idx_1h] += bt
                    if not has_dim_1h:
                        for w_ext in ("24h", "7d", "30d"):
                            _record_dim_entry(w_ext, uid, pid, c, u, d)
                            user_series[uid][w_ext][-1] += bt

        if has_dim_1h:
            for slot_k, smap in raw_dim_1h.items():
                try:
                    slot_i = int(slot_k)
                except (TypeError, ValueError):
                    continue
                if slot_i < cut_30d or not isinstance(smap, dict):
                    continue
                idx_30d = min(29, max(0, (slot_i - cut_30d) // 86400))
                in_7d = slot_i >= cut_7d
                idx_7d = min(27, max(0, (slot_i - cut_7d) // 21600)) if in_7d else -1
                in_24h = slot_i >= cut_24h
                idx_24h = min(23, max(0, (slot_i - cut_24h) // 3600)) if in_24h else -1
                in_1h = (not has_dim_1m) and (slot_i >= cur_h)
                for dk, vals in smap.items():
                    if not isinstance(dk, str) or "\t" not in dk or not isinstance(vals, (list, tuple)) or len(vals) < 3:
                        continue
                    c, u, d = int(vals[0] or 0), int(vals[1] or 0), int(vals[2] or 0)
                    if c <= 0 and u <= 0 and d <= 0:
                        continue
                    uid, pid = dk.split("\t", 1)
                    bt = u + d
                    _record_dim_entry("30d", uid, pid, c, u, d)
                    user_series[uid]["30d"][idx_30d] += bt
                    if in_7d:
                        _record_dim_entry("7d", uid, pid, c, u, d)
                        user_series[uid]["7d"][idx_7d] += bt
                    if in_24h:
                        _record_dim_entry("24h", uid, pid, c, u, d)
                        user_series[uid]["24h"][idx_24h] += bt
                    if in_1h:
                        _record_dim_entry("1h", uid, pid, c, u, d)
                        user_series[uid]["1h"][29] += bt
    else:
        # Upgrade fallback for v1.3.4 persisted stats_doc without dim_1m/dim_1h
        doc_upd = int(doc.get("updated_at") or 0)
        max_client_ls = max((int(c.get("last_seen") or 0) for c in clients_list), default=0)
        fallback_ls = max(doc_upd, max_client_ls)

        # 1) Populate by_user from by_client entries whose last_seen falls inside each window
        active_clients_by_win: dict[str, list[tuple[str, int, int, int]]] = {w: [] for w in SUMMARY_WINDOWS}
        for c in clients_list:
            uid = str(c.get("user_id") or "").strip()
            if not uid:
                continue
            cn, up, dn = int(c.get("conns") or 0), int(c.get("bytes_up") or 0), int(c.get("bytes_down") or 0)
            if cn <= 0 and up <= 0 and dn <= 0:
                continue
            ls = int(c.get("last_seen") or fallback_ls)
            if ls <= 0:
                continue
            age = max(0.0, ts - ls)
            bt = up + dn
            ser = _ensure_user_series(uid)
            for w in SUMMARY_WINDOWS:
                if age <= SUMMARY_WINDOW_SECS[w]:
                    _add_win_stat(_ensure_user(uid)[w], cn, up, dn)
                    active_clients_by_win[w].append((uid, cn, up, dn))
                    n_bkts = _SERIES_LEN[w]
                    step_s = SUMMARY_WINDOW_SECS[w] / n_bkts
                    b_idx = min(n_bkts - 1, max(0, n_bkts - 1 - int(age // step_s)))
                    ser[w][b_idx] += bt

        # 2) Compute per-preset last_seen and aggregate from by_preset / top_hosts
        preset_ls: dict[str, int] = {}
        hosts_by_preset: dict[str, list[int]] = {}
        raw_hosts = doc.get("top_hosts")
        if isinstance(raw_hosts, list):
            for h in raw_hosts:
                if not isinstance(h, dict):
                    continue
                pid = str(h.get("preset") or "custom").strip() or "custom"
                hls = int(h.get("last_seen") or 0)
                if hls > preset_ls.get(pid, 0):
                    preset_ls[pid] = hls
                acc = hosts_by_preset.setdefault(pid, [0, 0, 0])
                acc[0] += int(h.get("conns") or 0)
                acc[1] += int(h.get("bytes_up") or 0)
                acc[2] += int(h.get("bytes_down") or 0)

        preset_totals_src: dict[str, tuple[int, int, int]] = {}
        raw_bp = doc.get("by_preset")
        if isinstance(raw_bp, dict):
            for pid, prec in raw_bp.items():
                if not isinstance(pid, str) or not isinstance(prec, dict):
                    continue
                cn, up, dn = int(prec.get("conns") or 0), int(prec.get("bytes_up") or 0), int(prec.get("bytes_down") or 0)
                if cn > 0 or up > 0 or dn > 0:
                    preset_totals_src[pid] = (cn, up, dn)
        for pid, acc in hosts_by_preset.items():
            if pid not in preset_totals_src and (acc[0] > 0 or acc[1] > 0 or acc[2] > 0):
                preset_totals_src[pid] = (acc[0], acc[1], acc[2])

        for w in SUMMARY_WINDOWS:
            win_presets: list[tuple[str, int, int, int]] = []
            for pid, (cn, up, dn) in preset_totals_src.items():
                pls = preset_ls.get(pid) or fallback_ls
                if pls <= 0 or max(0.0, ts - pls) > SUMMARY_WINDOW_SECS[w]:
                    continue
                pt, _pu_w = _ensure_preset(pid)
                _add_win_stat(pt[w], cn, up, dn)
                win_presets.append((pid, cn, up, dn))

            # Attribute presets to users in fallback mode (prefer by_preset_users, then exact byte/conn match, then 1:1 remaining)
            used_clients: set[str] = set()
            unmatched_presets: list[tuple[str, int, int, int]] = []
            win_clients = active_clients_by_win[w]
            for pid, cn, up, dn in win_presets:
                pu_w = by_preset_usr[pid][w]
                if isinstance(raw_pu, dict) and isinstance(raw_pu.get(pid), dict) and raw_pu[pid]:
                    for uid, urec in raw_pu[pid].items():
                        if isinstance(uid, str) and isinstance(urec, dict):
                            uc, uu, ud = int(urec.get("conns") or 0), int(urec.get("bytes_up") or 0), int(urec.get("bytes_down") or 0)
                            if uc > 0 or uu > 0 or ud > 0:
                                pu_w[uid] = {"conns": uc, "bytes_up": uu, "bytes_down": ud, "bytes_total": uu + ud}
                                used_clients.add(uid)
                    continue
                if len(win_clients) == 1:
                    only_uid = win_clients[0][0]
                    pu_w[only_uid] = {"conns": cn, "bytes_up": up, "bytes_down": dn, "bytes_total": up + dn}
                    used_clients.add(only_uid)
                    continue
                exact = next(
                    (uid for uid, cc, cu, cd in win_clients if uid not in used_clients and cd == dn and cu == up and cc == cn),
                    None,
                )
                if exact is None:
                    exact = next(
                        (uid for uid, _cc, cu, cd in win_clients if uid not in used_clients and cd == dn and cu == up),
                        None,
                    )
                if exact is not None:
                    pu_w[exact] = {"conns": cn, "bytes_up": up, "bytes_down": dn, "bytes_total": up + dn}
                    used_clients.add(exact)
                else:
                    unmatched_presets.append((pid, cn, up, dn))

            rem_clients = [c for c in win_clients if c[0] not in used_clients]
            if len(unmatched_presets) == 1 and len(rem_clients) == 1:
                pid, cn, up, dn = unmatched_presets[0]
                only_uid = rem_clients[0][0]
                by_preset_usr[pid][w][only_uid] = {"conns": cn, "bytes_up": up, "bytes_down": dn, "bytes_total": up + dn}

            # Compute totals[w] from active clients (or active presets if by_client absent)
            if win_clients:
                for _uid, cn, up, dn in win_clients:
                    _add_win_stat(totals[w], cn, up, dn)
            else:
                for _pid, cn, up, dn in win_presets:
                    _add_win_stat(totals[w], cn, up, dn)

    # Finalize by_preset with top-20 users per window sorted by bytes_total DESC, conns DESC
    by_preset_out: dict[str, dict[str, dict[str, Any]]] = {}
    for pid in sorted(by_preset_tot):
        p_entry: dict[str, dict[str, Any]] = {}
        for w in SUMMARY_WINDOWS:
            st_w = by_preset_tot[pid][w]
            u_map = by_preset_usr[pid][w]
            users_ranked = [
                {
                    "user_id": uid,
                    "user_name": user_names.get(uid) or uid,
                    "conns": int(u["conns"]),
                    "bytes_up": int(u["bytes_up"]),
                    "bytes_down": int(u["bytes_down"]),
                    "bytes_total": int(u["bytes_total"]),
                }
                for uid, u in sorted(
                    u_map.items(),
                    key=lambda kv: (-int(kv[1]["bytes_total"]), -int(kv[1]["conns"]), kv[0]),
                )[:20]
            ]
            p_entry[w] = {
                "conns": int(st_w["conns"]),
                "bytes_up": int(st_w["bytes_up"]),
                "bytes_down": int(st_w["bytes_down"]),
                "bytes_total": int(st_w["bytes_total"]),
                "users": users_ranked,
            }
        by_preset_out[pid] = p_entry

    def _norm_active_map(raw: Any) -> dict[str, int]:
        if not isinstance(raw, Mapping):
            return {}
        out_m: dict[str, int] = {}
        for k, v in raw.items():
            if isinstance(k, str) and not isinstance(v, bool):
                try:
                    iv = int(v)
                except (TypeError, ValueError):
                    continue
                if iv > 0:
                    out_m[k] = iv
        return out_m

    # Synthesize combined `_admin_all` (`_admin` + `_dot`) sparkline series across all windows
    adm_ser = user_series.get("_admin")
    dot_ser = user_series.get("_dot")
    admin_all_ser: dict[str, list[int]] = {}
    for w, n_bkts in _SERIES_LEN.items():
        if adm_ser is not None and dot_ser is not None:
            a_arr, d_arr = adm_ser[w], dot_ser[w]
            admin_all_ser[w] = [a_arr[i] + d_arr[i] for i in range(n_bkts)]
        elif adm_ser is not None:
            admin_all_ser[w] = list(adm_ser[w])
        elif dot_ser is not None:
            admin_all_ser[w] = list(dot_ser[w])
        else:
            admin_all_ser[w] = [0] * n_bkts
    user_series["_admin_all"] = admin_all_ser

    return {
        "totals": totals,
        "by_user": by_user,
        "user_series": user_series,
        "by_preset": by_preset_out,
        "by_device": by_device,
        "active_by_user": _norm_active_map(doc.get("active_by_user")),
        "active_by_preset": _norm_active_map(doc.get("active_by_preset")),
        "active_by_device": _norm_active_map(doc.get("active_by_device")),
    }


def _assert_no_symlink(path: Path) -> None:
    if path.is_symlink() or path.parent.is_symlink():
        raise OSError(f"refusing symlink path: {path}")


def _atomic_write_json(path: Path, payload: Mapping[str, Any], mode: int = 0o640, do_fsync: bool = False) -> None:
    _assert_no_symlink(path)
    if not path.parent.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(path.parent, 0o750)
        except OSError:
            pass
    fd, tmp_str = tempfile.mkstemp(dir=str(path.parent), prefix="." + path.name + ".")
    try:
        os.chmod(tmp_str, mode)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False, separators=(",", ":"))
            fh.write("\n")
            fh.flush()
            if do_fsync:
                os.fsync(fh.fileno())
        os.chmod(tmp_str, mode)
        os.replace(tmp_str, path)
    except Exception:
        try:
            os.unlink(tmp_str)
        except OSError:
            pass
        raise


# ── Bidirectional TCP Splice ────────────────────────────────────────────
def _tune_tcp_socket(writer: asyncio.StreamWriter) -> None:
    transport = writer.transport
    if transport is not None:
        try:
            transport.set_write_buffer_limits(high=WRITE_BUFFER_HIGH, low=WRITE_BUFFER_LOW)
        except Exception:
            pass
    sock = writer.get_extra_info("socket")
    if sock is None:
        return
    try:
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    except OSError:
        pass
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
    except OSError:
        return
    # Tune keepalive timers where supported (Linux TCP_KEEPIDLE / macOS TCP_KEEPALIVE)
    # so dead NAT/mobile peers clear in ~2 min instead of OS default 2 hours.
    idle_opt = getattr(socket, "TCP_KEEPIDLE", getattr(socket, "TCP_KEEPALIVE", None))
    if idle_opt is not None:
        try:
            sock.setsockopt(socket.IPPROTO_TCP, idle_opt, TCP_KEEPALIVE_IDLE_S)
        except OSError:
            pass
    intvl_opt = getattr(socket, "TCP_KEEPINTVL", None)
    if intvl_opt is not None:
        try:
            sock.setsockopt(socket.IPPROTO_TCP, intvl_opt, TCP_KEEPALIVE_INTVL_S)
        except OSError:
            pass
    cnt_opt = getattr(socket, "TCP_KEEPCNT", None)
    if cnt_opt is not None:
        try:
            sock.setsockopt(socket.IPPROTO_TCP, cnt_opt, TCP_KEEPALIVE_CNT)
        except OSError:
            pass


async def _close_writer(writer: asyncio.StreamWriter) -> None:
    try:
        if not writer.is_closing():
            writer.close()
        await asyncio.wait_for(writer.wait_closed(), timeout=0.5)
    except Exception:
        transport = getattr(writer, "transport", None)
        if transport is not None:
            try:
                transport.abort()
            except Exception:
                pass


async def splice_bidirectional(
    client_reader: asyncio.StreamReader,
    client_writer: asyncio.StreamWriter,
    upstream_reader: asyncio.StreamReader,
    upstream_writer: asyncio.StreamWriter,
    idle_timeout: float = DEFAULT_IDLE_TIMEOUT,
    half_close_timeout: float = DEFAULT_HALF_CLOSE_TIMEOUT,
    on_bytes: Callable[[int, int], None] | None = None,
    on_activity: Callable[[], None] | None = None,
) -> tuple[int, int]:
    """Splice two TCP streams with idle/half-close timeouts, backpressure & coalesced accounting."""
    totals = [0, 0]  # [up, down]
    half_closed = [False]

    async def _pump(
        src: asyncio.StreamReader,
        dst: asyncio.StreamWriter,
        direction: int,  # 0 = up (client->upstream), 1 = down (upstream->client)
    ) -> None:
        pending_bytes = 0
        mono = time.monotonic
        last_report = mono()
        last_activity = last_report
        read_fn = src.read
        write_fn = dst.write
        drain_fn = dst.drain
        buf_sz = SPLICE_BUF_BYTES
        write_high = WRITE_BUFFER_HIGH
        coal_sz = STATS_COALESCE_BYTES
        coal_iv = STATS_COALESCE_INTERVAL_S
        use_timeout_cm = _HAS_ASYNCIO_TIMEOUT

        def _flush_pending(now_m: float | None = None) -> None:
            nonlocal pending_bytes, last_report
            if pending_bytes > 0 and on_bytes is not None:
                n_rep = pending_bytes
                pending_bytes = 0
                last_report = now_m if now_m is not None else mono()
                if direction == 0:
                    on_bytes(n_rep, 0)
                else:
                    on_bytes(0, n_rep)

        try:
            if use_timeout_cm:
                loop_time = asyncio.get_running_loop().time
                set_deadline = 0.0
                idle_step = min(0.5, idle_timeout * 0.05)
                half_step = min(0.5, half_close_timeout * 0.05)
                async with asyncio.timeout(None) as timeout_cm:
                    reschedule = timeout_cm.reschedule
                    while True:
                        if half_closed[0]:
                            to = half_close_timeout
                            step = half_step
                        else:
                            to = idle_timeout
                            step = idle_step
                        now_m = loop_time()
                        want = now_m + to
                        if set_deadline == 0.0 or want < set_deadline or (want - set_deadline) >= step:
                            reschedule(want)
                            set_deadline = want
                        chunk = await read_fn(buf_sz)
                        if not chunk:
                            break
                        write_fn(chunk)
                        transport = dst.transport
                        if transport is None or transport.get_write_buffer_size() >= write_high:
                            now_m = loop_time()
                            want = now_m + to
                            if want < set_deadline or (want - set_deadline) >= step:
                                reschedule(want)
                                set_deadline = want
                            await drain_fn()
                        nbytes = len(chunk)
                        totals[direction] += nbytes
                        if on_bytes is not None:
                            pending_bytes += nbytes
                            if pending_bytes >= coal_sz or (now_m - last_report) >= coal_iv:
                                _flush_pending(now_m)
                        if on_activity is not None:
                            if (now_m - last_activity) >= 0.05 or nbytes < buf_sz:
                                last_activity = now_m
                                on_activity()
                    # Ensure buffered tail bytes flush cleanly before signaling EOF
                    transport = dst.transport
                    if transport is not None and transport.get_write_buffer_size() > 0 and not dst.is_closing():
                        reschedule(loop_time() + half_close_timeout)
                        await drain_fn()
                    reschedule(None)
            else:
                while True:
                    to = half_close_timeout if half_closed[0] else idle_timeout
                    chunk = await asyncio.wait_for(read_fn(buf_sz), timeout=to)
                    if not chunk:
                        break
                    write_fn(chunk)
                    transport = dst.transport
                    if transport is None or transport.get_write_buffer_size() >= write_high:
                        await asyncio.wait_for(drain_fn(), timeout=to)
                    nbytes = len(chunk)
                    totals[direction] += nbytes
                    now_m_fb: float | None = None
                    if on_bytes is not None:
                        pending_bytes += nbytes
                        if pending_bytes >= coal_sz:
                            now_m_fb = mono()
                            _flush_pending(now_m_fb)
                        else:
                            now_m_fb = mono()
                            if (now_m_fb - last_report) >= coal_iv:
                                _flush_pending(now_m_fb)
                    if on_activity is not None:
                        if now_m_fb is None:
                            now_m_fb = mono()
                        if (now_m_fb - last_activity) >= 0.05 or nbytes < buf_sz:
                            last_activity = now_m_fb
                            on_activity()
                transport = dst.transport
                if transport is not None and transport.get_write_buffer_size() > 0 and not dst.is_closing():
                    await asyncio.wait_for(drain_fn(), timeout=half_close_timeout)
            half_closed[0] = True
            if not dst.is_closing() and dst.can_write_eof():
                try:
                    dst.write_eof()
                except OSError:
                    pass
        except (asyncio.TimeoutError, ConnectionError, OSError, asyncio.CancelledError):
            half_closed[0] = True
            raise
        finally:
            _flush_pending()

    t_up = asyncio.create_task(_pump(client_reader, upstream_writer, 0))
    t_dn = asyncio.create_task(_pump(upstream_reader, client_writer, 1))
    try:
        done, pending = await asyncio.wait({t_up, t_dn}, return_when=asyncio.FIRST_COMPLETED)
        # If the first completed direction errored/timed out, cancel the sibling immediately
        first_err = any((not t.cancelled() and t.exception() is not None) for t in done)
        if first_err:
            for t in pending:
                t.cancel()
        elif pending:
            # First side cleanly half-closed; wait up to half_close_timeout for peer to finish
            done2, still = await asyncio.wait(pending, timeout=half_close_timeout)
            _ = done2
            for t in still:
                t.cancel()
        await asyncio.gather(t_up, t_dn, return_exceptions=True)
    finally:
        await asyncio.gather(_close_writer(upstream_writer), _close_writer(client_writer), return_exceptions=True)

    return totals[0], totals[1]


# ── Main SNI Multiplexer Server ─────────────────────────────────────────
_SECOND_LEVEL_CCTLD = frozenset({"co", "com", "org", "net", "gov", "edu", "ac"})


def _parent_zone(host: str) -> str:
    """Return registrable parent zone for HTTP/2 wildcard-coalescing isolation (e.g. `openai.com`)."""
    clean = (host or "").strip().lower().rstrip(".")
    if not clean or "." not in clean:
        return ""
    labels = clean.split(".")
    if len(labels) >= 3 and len(labels[-1]) == 2 and labels[-2] in _SECOND_LEVEL_CCTLD:
        return ".".join(labels[-3:])
    return ".".join(labels[-2:])


@dataclasses.dataclass(eq=False)
class _ActiveRelay:
    writer: asyncio.StreamWriter
    upstream_writer: asyncio.StreamWriter
    sni: str
    zone: str
    last_io_mono: float


def _default_config() -> dict[str, Any]:
    return {
        "listen_ips": ["0.0.0.0"],
        "listen_port": 443,
        "own_domain": "",
        "own_ips": [],
        "internal_doh_host": "127.0.0.1",
        "internal_doh_port": 10443,
        "use_proxy_protocol": True,
        "proxy_protocol_src_ip": os.getenv("GODNS_SNI_PROXY_SRC_IP", "127.83.78.73"),
        "dns_server": "127.0.0.1",
        "dns_port": 53,
        "dns_bypass_src_ip": os.getenv("GODNS_SNI_DNS_SRC_IP", "127.83.78.74"),
        "presets": list(sni_catalog.DEFAULT_PRESETS),
        "custom_blocks": [],
        "custom_domains": [],
        "exclude_domains": [],
        "default_excludes_enabled": True,
        "external_lists": [],
        "external_lists_cache_dir": sni_catalog.DEFAULT_EXTERNAL_LISTS_CACHE_DIR,
        "isolate_domains": list(sni_catalog.DEFAULT_ISOLATE_DOMAINS),
        "domains_file": "/etc/godns/sni-domains.list",
        "acl_mode": "authorized",
        "authorized_clients_path": "/run/godns-sni/authorized_clients.json",
        "auth_ttl_hours": 24.0,
        "cgnat_v4_prefixlen": DEFAULT_CGNAT_V4_PREFIXLEN,
        "allow_cidrs": [],
        "blocked_devices": [],
        "allow_loopback": True,
        "exit_mode": "direct",
        "warp_presets": [],
        "warp_domains": [],
        "warp_socks5": "127.0.0.1:40000",
        "socks5_addr": "",
        "socks5_user": "",
        "socks5_pass": "",
        "max_conns": DEFAULT_MAX_CONNS,
        "max_conns_per_client": DEFAULT_MAX_CONNS_PER_CLIENT,
        "rate_limit_per_min": DEFAULT_RATE_LIMIT_PER_MIN,
        "hello_timeout_s": DEFAULT_HELLO_TIMEOUT,
        "dial_timeout_s": DEFAULT_DIAL_TIMEOUT,
        "idle_timeout_s": DEFAULT_IDLE_TIMEOUT,
        "half_close_timeout_s": DEFAULT_HALF_CLOSE_TIMEOUT,
        "stats_path": "/run/godns-sni/stats.json",
        "persist_stats_path": "/var/lib/godns/sni-stats.json",
        "target_port": 443,
    }


def _as_str_list(val: Any) -> list[str]:
    if not isinstance(val, (list, tuple)):
        return []
    return [x.strip() for x in val if isinstance(x, str) and x.strip()]


def _finite_float(val: Any, default: float, lo: float, hi: float) -> float:
    if isinstance(val, bool) or val is None:
        return default
    try:
        f = float(val)
    except (TypeError, ValueError):
        return default
    if not math.isfinite(f):
        return default
    return max(lo, min(hi, f))


def _bounded_int(val: Any, default: int, lo: int, hi: int) -> int:
    if isinstance(val, bool) or val is None:
        return default
    try:
        f = float(val)
    except (TypeError, ValueError):
        return default
    if not math.isfinite(f):
        return default
    return max(lo, min(hi, int(f)))


def _discover_local_ips() -> set[str]:
    """Best-effort discovery of local non-loopback host IPs without sending network packets."""
    found: set[str] = set()
    for fam, probe in ((socket.AF_INET, ("198.51.100.1", 53)), (socket.AF_INET6, ("2001:db8::1", 53))):
        s = None
        try:
            s = socket.socket(fam, socket.SOCK_DGRAM)
            s.connect(probe)
            local_ip = s.getsockname()[0]
            ip_obj = normalize_ip(local_ip)
            if not (ip_obj.is_loopback or ip_obj.is_unspecified or ip_obj.is_link_local):
                found.add(str(ip_obj))
        except OSError:
            pass
        finally:
            if s is not None:
                try:
                    s.close()
                except OSError:
                    pass
    proc_v6 = Path("/proc/net/if_inet6")
    if proc_v6.is_file():
        try:
            for line in proc_v6.read_text(encoding="utf-8", errors="ignore").splitlines():
                parts = line.split()
                if parts and len(parts[0]) == 32:
                    raw_hex = parts[0]
                    ip_obj = ipaddress.IPv6Address(int(raw_hex, 16))
                    if not (ip_obj.is_loopback or ip_obj.is_unspecified or ip_obj.is_link_local):
                        found.add(str(ip_obj))
        except OSError:
            pass
    return found


class SNIProxyServer:
    """Async TLS SNI multiplexer & zero-MITM relay server."""

    def __init__(
        self,
        config: Mapping[str, Any] | None = None,
        config_path: str | Path | None = None,
        lookup_fn: Callable[[str], Awaitable[Sequence[str]]] | None = None,
        *,
        allow_unsafe_test_targets: bool = False,
    ) -> None:
        self.config_path = Path(config_path) if config_path else None
        self.config: dict[str, Any] = _default_config()
        self._explicit_domain_keys: bool = False
        if config:
            self._explicit_domain_keys = (
                ("presets" in config)
                or ("custom_blocks" in config)
                or ("custom_domains" in config)
                or ("external_lists" in config)
            )
            self.config.update(dict(config))
        elif self.config_path and self.config_path.is_file():
            self._load_config_file()

        self._lookup_fn = lookup_fn
        self._allow_unsafe_test_targets = bool(allow_unsafe_test_targets)
        self.stats = TrafficStats()
        self._servers: list[asyncio.AbstractServer] = []
        self._conn_tasks: set[asyncio.Task[Any]] = set()
        self._flush_task: asyncio.Task[Any] | None = None
        self._stop_event: asyncio.Event | None = None
        self._per_client_active: dict[str, int] = {}
        self._active_relays: dict[str, set[_ActiveRelay]] = {}

        self.matcher: sni_catalog.DomainMatcher = sni_catalog.DomainMatcher()
        self._warp_presets: set[str] = set()
        self._warp_matcher: sni_catalog.DomainMatcher = sni_catalog.DomainMatcher(default_excludes_enabled=False)
        self._isolate_matcher: sni_catalog.DomainMatcher = sni_catalog.DomainMatcher(default_excludes_enabled=False)
        self._sni_route_cache: dict[str, tuple[str, str, str, bool]] = {}
        self._exit_mode_cache: dict[tuple[str, str], str] = {}
        self._route_cache_exit_mode: Any = None
        self.acl: ClientACL = ClientACL()
        self.rate_limiter: ConnRateLimiter = ConnRateLimiter()
        self.resolver: UpstreamDNSResolver = UpstreamDNSResolver()
        self._own_domain: str = ""
        self._own_ips: set[str] = set()
        self._self_ips_list: list[str] = []

        self._apply_config_runtime()

    def _load_config_file(self) -> None:
        if not self.config_path:
            return
        _assert_no_symlink(self.config_path)
        if not self.config_path.is_file():
            return
        loaded = json.loads(self.config_path.read_text(encoding="utf-8"))
        if isinstance(loaded, dict):
            self._explicit_domain_keys = (
                ("presets" in loaded)
                or ("custom_blocks" in loaded)
                or ("custom_domains" in loaded)
                or ("external_lists" in loaded)
            )
            merged = _default_config()
            merged.update(loaded)
            self.config = merged

    def _apply_config_runtime(self) -> None:
        c = self.config
        self._own_domain = str(c.get("own_domain") or "").strip().lower().rstrip(".")
        own_ips: set[str] = set()
        for raw in _as_str_list(c.get("own_ips")):
            try:
                own_ips.add(str(normalize_ip(raw)))
            except ValueError:
                pass
        for raw in _as_str_list(c.get("listen_ips")):
            if raw in {"0.0.0.0", "::", "*"}:
                continue
            try:
                own_ips.add(str(normalize_ip(raw)))
            except ValueError:
                pass
        self._own_ips = set(own_ips)
        self_ips = set(own_ips) | _discover_local_ips()
        self._self_ips_list = sorted(self_ips)

        # Build DomainMatcher; fall back to domains_file only when no explicit domain sources were supplied
        presets = _as_str_list(c.get("presets"))
        custom = _as_str_list(c.get("custom_domains"))
        exclude = _as_str_list(c.get("exclude_domains"))
        def_excl = bool(c.get("default_excludes_enabled", True))
        raw_ext_lists = c.get("external_lists")
        ext_lists = list(raw_ext_lists) if isinstance(raw_ext_lists, (list, tuple)) else []
        raw_custom_blocks = c.get("custom_blocks")
        custom_blocks = list(raw_custom_blocks) if isinstance(raw_custom_blocks, (list, tuple)) else []
        ext_cache_dir = str(c.get("external_lists_cache_dir") or sni_catalog.DEFAULT_EXTERNAL_LISTS_CACHE_DIR)
        domains_file = str(c.get("domains_file") or "")
        if not self._explicit_domain_keys and not presets and not custom_blocks and not custom and not ext_lists and domains_file and Path(domains_file).is_file():
            self.matcher = sni_catalog.DomainMatcher.from_domain_list_file(
                domains_file,
                exclude_domains=exclude,
                presets=presets,
                custom_blocks=custom_blocks,
                default_excludes_enabled=def_excl,
            )
        else:
            self.matcher = sni_catalog.DomainMatcher(
                presets=presets,
                custom_domains=custom,
                exclude_domains=exclude,
                custom_blocks=custom_blocks,
                default_excludes_enabled=def_excl,
                external_lists=ext_lists,
                external_lists_cache_dir=ext_cache_dir,
            )

        self._warp_presets = set(_as_str_list(c.get("warp_presets")))
        warp_domains = _as_str_list(c.get("warp_domains"))
        self._warp_matcher = sni_catalog.DomainMatcher(
            custom_domains=warp_domains,
            default_excludes_enabled=False,
        )
        raw_iso = c.get("isolate_domains")
        iso_domains = (
            _as_str_list(raw_iso)
            if isinstance(raw_iso, (list, tuple))
            else list(sni_catalog.DEFAULT_ISOLATE_DOMAINS)
        )
        self._isolate_matcher = sni_catalog.DomainMatcher(
            custom_domains=iso_domains,
            default_excludes_enabled=False,
        )

        self.acl.reload_config(
            mode=str(c.get("acl_mode") or "authorized"),
            authorized_path=str(c.get("authorized_clients_path") or ""),
            auth_ttl_hours=_finite_float(c.get("auth_ttl_hours"), 24.0, 0.0, 8760.0),
            allow_cidrs=_as_str_list(c.get("allow_cidrs")),
            allow_loopback=bool(c.get("allow_loopback", True)),
            blocked_devices=_as_str_list(c.get("blocked_devices")),
            cgnat_v4_prefixlen=_bounded_int(c.get("cgnat_v4_prefixlen"), DEFAULT_CGNAT_V4_PREFIXLEN, 0, 32),
        )
        self.rate_limiter.max_per_min = _bounded_int(c.get("rate_limit_per_min"), DEFAULT_RATE_LIMIT_PER_MIN, 1, 100000)
        dns_host = str(c.get("dns_server") or "127.0.0.1")
        dns_port = _bounded_int(c.get("dns_port"), 53, 1, 65535)
        dns_src = str(c.get("dns_bypass_src_ip") if c.get("dns_bypass_src_ip") is not None else "127.83.78.74")
        if (
            self.resolver.server_host != dns_host
            or self.resolver.server_port != dns_port
            or self.resolver.source_ip != dns_src
        ):
            self.resolver = UpstreamDNSResolver(
                server_host=dns_host,
                server_port=dns_port,
                source_ip=dns_src,
            )
        self.clear_route_cache()

    def clear_route_cache(self) -> None:
        """Clear bounded SNI hostname & route-decision memoization caches."""
        self._sni_route_cache.clear()
        self._exit_mode_cache.clear()
        self._route_cache_exit_mode = self.config.get("exit_mode")
        self.matcher.clear_cache()
        self._warp_matcher.clear_cache()
        self._isolate_matcher.clear_cache()

    def reload(self) -> None:
        """Hot-reload configuration and domain matcher in place (SIGHUP-safe)."""
        if self.config_path and self.config_path.is_file():
            try:
                self._load_config_file()
            except Exception as exc:
                LOG.error("reload failed reading %s: %s", self.config_path, exc)
                return
        self._apply_config_runtime()
        stats_p = str(self.config.get("stats_path") or "").strip()
        if self._servers or (stats_p and Path(stats_p).exists()):
            self.flush_stats(persist=False, force=True)
        LOG.info("reloaded SNI config: rules=%d acl=%s exit=%s",
                 self.matcher.rule_count, self.acl.mode, self.config.get("exit_mode"))

    def is_own_sni(self, sni: str) -> bool:
        """Return True if SNI belongs to our own goDNS pro DoH endpoint."""
        if not sni:
            return True
        clean = sni.strip().lower().rstrip(".")
        if self._own_domain and (clean == self._own_domain or clean.endswith("." + self._own_domain)):
            return True
        if clean in self._own_ips:
            return True
        return False

    def _compute_exit_mode(self, sni: str, preset_id: str, raw_exit: Any) -> str:
        exit_mode = str(raw_exit or "direct").strip().lower()
        if exit_mode == "direct":
            if preset_id and preset_id in self._warp_presets:
                return "warp"
            if self._warp_matcher.rule_count > 0 and self._warp_matcher.match(sni)[0]:
                return "warp"
        return exit_mode

    def effective_exit_mode(self, sni: str, preset_id: str) -> str:
        """Return effective exit mode (`direct` / `warp` / `socks5`) honoring hybrid WARP rules."""
        raw_exit = self.config.get("exit_mode")
        if raw_exit != self._route_cache_exit_mode:
            self._sni_route_cache.clear()
            self._exit_mode_cache.clear()
            self._route_cache_exit_mode = raw_exit
        key = (sni, preset_id)
        cache = self._exit_mode_cache
        hit = cache.get(key)
        if hit is not None:
            return hit
        res = self._compute_exit_mode(sni, preset_id, raw_exit)
        if len(cache) >= SNI_ROUTE_CACHE_MAX:
            cache.pop(next(iter(cache)))
        cache[key] = res
        return res

    def classify_sni(self, sni: str) -> tuple[str, str, str, bool]:
        """Bounded O(1) memoized SNI route classifier: returns `(kind, preset_id, exit_mode, is_isolated)`.

        `kind` is `'own'`, `'target'`, or `'deny'`. Cleared on every `reload()` and whenever
        `config['exit_mode']` changes.
        """
        raw_exit = self.config.get("exit_mode")
        if raw_exit != self._route_cache_exit_mode:
            self._sni_route_cache.clear()
            self._exit_mode_cache.clear()
            self._route_cache_exit_mode = raw_exit
        cache = self._sni_route_cache
        hit = cache.get(sni)
        if hit is not None:
            return hit
        if self.is_own_sni(sni):
            res = ("own", "", "", False)
        else:
            matched, preset_id = self.matcher.match(sni)
            if not matched:
                res = ("deny", "", "", False)
            else:
                exit_mode = self._compute_exit_mode(sni, preset_id, raw_exit)
                isolated = self._is_isolated(sni)
                res = ("target", preset_id, exit_mode, isolated)
        if len(cache) >= SNI_ROUTE_CACHE_MAX:
            cache.pop(next(iter(cache)))
        cache[sni] = res
        return res

    def _is_isolated(self, sni: str) -> bool:
        return self._isolate_matcher.rule_count > 0 and self._isolate_matcher.match(sni)[0]

    def _evict_isolated_siblings(
        self,
        client_bucket: str,
        sni: str,
        *,
        is_isolated: bool | None = None,
    ) -> int:
        """Close idle same-zone HTTP/2 sibling relays for `client_bucket` to prevent Cloudflare 1016/421."""
        isolated = self._is_isolated(sni) if is_isolated is None else is_isolated
        if not client_bucket or not isolated:
            return 0
        zone = _parent_zone(sni)
        if not zone:
            return 0
        relays = self._active_relays.get(client_bucket)
        if not relays:
            return 0
        clean_sni = sni.strip().lower().rstrip(".")
        now_mono = time.monotonic()
        evicted = 0
        for other in list(relays):
            if other.zone == zone and other.sni != clean_sni and (now_mono - other.last_io_mono) >= 0.15:
                evicted += 1
                for w in (other.writer, other.upstream_writer):
                    try:
                        if not w.is_closing():
                            w.close()
                    except Exception:
                        pass
        return evicted

    def flush_stats(self, persist: bool = False, force_live: bool = False, force: bool = False) -> bool:
        return self.stats.flush_stats(
            stats_path=str(self.config.get("stats_path") or "").strip(),
            persist_path=str(self.config.get("persist_stats_path") or "").strip(),
            persist=persist,
            force_live=force_live,
            force=force,
        )

    async def _flush_loop(self) -> None:
        last_live = time.monotonic()
        last_persist = last_live
        while True:
            await asyncio.sleep(LIVE_FLUSH_INTERVAL_S)
            now = time.monotonic()
            need_persist = (now - last_persist) >= PERSIST_FLUSH_INTERVAL_S and self.stats.persist_dirty
            need_heartbeat = (not self.stats.dirty) and ((now - last_live) >= LIVE_HEARTBEAT_INTERVAL_S)
            if self.stats.dirty or need_persist or need_heartbeat:
                wrote_live = self.flush_stats(persist=need_persist, force_live=need_heartbeat)
                if wrote_live:
                    last_live = now
                if need_persist:
                    last_persist = now

    async def _handle_client(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        _tune_tcp_socket(writer)
        peer = writer.get_extra_info("peername")
        local = writer.get_extra_info("sockname")
        src_ip_raw = str(peer[0]) if isinstance(peer, tuple) and len(peer) >= 2 else "127.0.0.1"
        src_port = int(peer[1]) if isinstance(peer, tuple) and len(peer) >= 2 else 0
        dst_ip_raw = str(local[0]) if isinstance(local, tuple) and len(local) >= 2 else "127.0.0.1"
        dst_port = int(local[1]) if isinstance(local, tuple) and len(local) >= 2 else int(self.config.get("listen_port") or 443)

        try:
            client_key = str(normalize_ip(src_ip_raw))
        except ValueError:
            client_key = src_ip_raw

        max_conns = _bounded_int(self.config.get("max_conns"), DEFAULT_MAX_CONNS, 1, 65536)
        max_per_cli = _bounded_int(self.config.get("max_conns_per_client"), DEFAULT_MAX_CONNS_PER_CLIENT, 1, 16384)
        if self.stats.active_conns >= max_conns or self._per_client_active.get(client_key, 0) >= max_per_cli:
            self.stats.record_denied("rate")
            await _close_writer(writer)
            return

        self.stats.active_conns += 1
        self._per_client_active[client_key] = self._per_client_active.get(client_key, 0) + 1
        try:
            hello_to = _finite_float(self.config.get("hello_timeout_s"), DEFAULT_HELLO_TIMEOUT, 0.2, 60.0)
            try:
                raw_hello, info = await read_client_hello(reader, timeout=hello_to)
            except (InvalidClientHello, asyncio.TimeoutError, ConnectionError, OSError):
                await _close_writer(writer)
                return

            # Cached O(1) SNI classification & route decision (own vs target/direct|warp vs deny)
            route_kind, preset_id, exit_mode, is_isolated = self.classify_sni(info.sni)

            # Route 1: Own SNI (or empty SNI) -> internal dnsdist DoH listener
            if route_kind == "own":
                await self._relay_own(reader, writer, raw_hello, src_ip_raw, src_port, dst_ip_raw, dst_port)
                return

            # Route 2: Target SNI -> matcher -> rate limit -> strict ACL -> dial -> splice
            if route_kind != "target":
                self.stats.record_denied("sni")
                await _close_writer(writer)
                return

            if not self.rate_limiter.allow(client_key):
                self.stats.record_denied("rate")
                await _close_writer(writer)
                return

            allowed, user_id, user_name = self.acl.check(src_ip_raw)
            if not allowed and self.acl.mode == "authorized" and not self.acl.is_blocked(src_ip_raw):
                # DoT SpoofAction replies in <0.1 ms, which can outrun the async
                # querydb socket / Ubuntu 26.04 250 ms TSV drain updating authorized_clients.json.
                for retry_delay in (0.05, 0.18, 0.35):
                    await asyncio.sleep(retry_delay)
                    allowed, user_id, user_name = self.acl.check(src_ip_raw)
                    if allowed or self.acl.is_blocked(src_ip_raw):
                        break
            if not allowed:
                self.stats.record_denied("acl")
                await _close_writer(writer)
                return

            try:
                dev_prefix = client_prefix(src_ip_raw)
            except ValueError:
                dev_prefix = ""
            if is_isolated:
                self._evict_isolated_siblings(dev_prefix or client_key, info.sni, is_isolated=True)
            await self._relay_target(
                reader, writer, raw_hello, info.sni, preset_id, user_id, user_name,
                dst_ip=dst_ip_raw,
                src_ip=client_key,
                device_prefix=dev_prefix,
                exit_mode=exit_mode,
            )
        finally:
            self.stats.active_conns = max(0, self.stats.active_conns - 1)
            rem_c = self._per_client_active.get(client_key, 1) - 1
            if rem_c <= 0:
                self._per_client_active.pop(client_key, None)
            else:
                self._per_client_active[client_key] = rem_c
            await _close_writer(writer)

    async def _relay_own(
        self,
        client_reader: asyncio.StreamReader,
        client_writer: asyncio.StreamWriter,
        raw_hello: bytes,
        src_ip: str,
        src_port: int,
        dst_ip: str,
        dst_port: int,
    ) -> None:
        doh_host = str(self.config.get("internal_doh_host") or "127.0.0.1")
        doh_port = _bounded_int(self.config.get("internal_doh_port"), 10443, 1, 65535)
        use_pp = bool(self.config.get("use_proxy_protocol", True))
        src_bind = str(self.config.get("proxy_protocol_src_ip") or "").strip()
        dial_to = _finite_float(self.config.get("dial_timeout_s"), DEFAULT_DIAL_TIMEOUT, 0.2, 60.0)
        local_addr = (src_bind, 0) if src_bind else None

        try:
            u_reader, u_writer = await asyncio.wait_for(
                asyncio.open_connection(doh_host, doh_port, local_addr=local_addr, limit=SPLICE_BUF_BYTES),
                timeout=dial_to,
            )
        except Exception as exc:
            self.stats.record_dial_error()
            LOG.warning("own DoH dial failed (%s:%d): %s", doh_host, doh_port, exc)
            return

        _tune_tcp_socket(u_writer)
        self.stats.record_own_conn()
        try:
            if use_pp:
                pp_hdr = build_proxy_v2_header(src_ip, src_port, dst_ip, dst_port)
                u_writer.write(pp_hdr + raw_hello)
            else:
                u_writer.write(raw_hello)
            await asyncio.wait_for(u_writer.drain(), timeout=dial_to)
        except Exception:
            await _close_writer(u_writer)
            return

        await splice_bidirectional(
            client_reader, client_writer, u_reader, u_writer,
            idle_timeout=_finite_float(self.config.get("idle_timeout_s"), DEFAULT_IDLE_TIMEOUT, 1.0, 86400.0),
            half_close_timeout=_finite_float(self.config.get("half_close_timeout_s"), DEFAULT_HALF_CLOSE_TIMEOUT, 1.0, 3600.0),
        )

    async def _dial_target(
        self,
        sni: str,
        preset_id: str = "",
        extra_self_ip: str = "",
        *,
        exit_mode: str | None = None,
    ) -> tuple[asyncio.StreamReader, asyncio.StreamWriter] | None:
        eff_exit = exit_mode if exit_mode is not None else self.effective_exit_mode(sni, preset_id)
        # Production strictly locks target port to 443; custom ports only allowed in Python unit tests
        target_port = (
            _bounded_int(self.config.get("target_port"), 443, 1, 65535)
            if self._allow_unsafe_test_targets
            else 443
        )
        dial_to = _finite_float(self.config.get("dial_timeout_s"), DEFAULT_DIAL_TIMEOUT, 0.2, 60.0)

        if eff_exit in {"warp", "socks5"}:
            raw_addr = (
                str(self.config.get("warp_socks5") or "127.0.0.1:40000")
                if eff_exit == "warp"
                else str(self.config.get("socks5_addr") or "")
            )
            phost, pport = parse_hostport(raw_addr, default_port=1080)
            if not phost or pport <= 0:
                self.stats.record_dial_error()
                return None
            try:
                use_auth = eff_exit == "socks5"
                return await dial_socks5(
                    phost,
                    pport,
                    sni,
                    target_port,
                    timeout=dial_to,
                    username=str(self.config.get("socks5_user") or "") if use_auth else "",
                    password=str(self.config.get("socks5_pass") or "") if use_auth else "",
                )
            except Exception as exc:
                self.stats.record_dial_error()
                LOG.debug("SOCKS5 dial failed for %s: %s", sni, exc)
                return None

        # Direct exit: resolve upstream IPs (bypassing spoof) + strict SSRF filter + Happy Eyeballs
        try:
            if self._lookup_fn is not None:
                raw_ips = list(await self._lookup_fn(sni))
            else:
                raw_ips = await self.resolver.resolve(sni)
        except Exception as exc:
            self.stats.record_dial_error()
            LOG.debug("DNS resolve failed for %s: %s", sni, exc)
            return None

        if not raw_ips:
            self.stats.record_dial_error()
            return None

        if not self._allow_unsafe_test_targets:
            eff_self_ips = self._self_ips_list + ([extra_self_ip] if extra_self_ip else [])
            safe_ips = [ip for ip in raw_ips if not is_forbidden_ip(ip, eff_self_ips)]
            if not safe_ips:
                self.stats.record_denied("ssrf")
                LOG.warning("SSRF filter blocked all resolved IPs for %s: %s", sni, raw_ips)
                return None
        else:
            safe_ips = raw_ips

        try:
            return await dial_happy_eyeballs(safe_ips, target_port, timeout=dial_to)
        except Exception as exc:
            self.stats.record_dial_error()
            LOG.debug("Direct dial failed for %s (%s): %s", sni, safe_ips[:2], exc)
            return None

    async def _relay_target(
        self,
        client_reader: asyncio.StreamReader,
        client_writer: asyncio.StreamWriter,
        raw_hello: bytes,
        sni: str,
        preset_id: str,
        user_id: str,
        user_name: str,
        dst_ip: str = "",
        src_ip: str = "",
        device_prefix: str = "",
        exit_mode: str | None = None,
    ) -> None:
        dialed = await self._dial_target(sni, preset_id=preset_id, extra_self_ip=dst_ip, exit_mode=exit_mode)
        if dialed is None:
            return
        u_reader, u_writer = dialed
        _tune_tcp_socket(u_writer)

        dial_to = _finite_float(self.config.get("dial_timeout_s"), DEFAULT_DIAL_TIMEOUT, 0.2, 60.0)
        relay_bucket = device_prefix or src_ip
        clean_sni = sni.strip().lower().rstrip(".")
        relay_rec: _ActiveRelay | None = None
        if relay_bucket:
            relay_rec = _ActiveRelay(
                writer=client_writer,
                upstream_writer=u_writer,
                sni=clean_sni,
                zone=_parent_zone(clean_sni),
                last_io_mono=time.monotonic(),
            )
            self._active_relays.setdefault(relay_bucket, set()).add(relay_rec)

        self.stats.inc_active(user_id, preset_id, device_prefix)
        try:
            self.stats.record_target_start(
                sni, preset_id, user_id, user_name,
                device_prefix=device_prefix, client_ip=src_ip,
            )
            try:
                u_writer.write(raw_hello)
                await asyncio.wait_for(u_writer.drain(), timeout=dial_to)
                if relay_rec is not None:
                    relay_rec.last_io_mono = time.monotonic()
                self.stats.record_target_bytes(
                    sni, preset_id, user_id, up=len(raw_hello), down=0,
                    device_prefix=device_prefix, client_ip=src_ip,
                )
            except Exception:
                await _close_writer(u_writer)
                return

            def _on_bytes(up: int, down: int) -> None:
                self.stats.record_target_bytes(
                    sni, preset_id, user_id, up=up, down=down,
                    device_prefix=device_prefix, client_ip=src_ip,
                )

            def _on_activity() -> None:
                if relay_rec is not None:
                    relay_rec.last_io_mono = time.monotonic()

            await splice_bidirectional(
                client_reader, client_writer, u_reader, u_writer,
                idle_timeout=_finite_float(self.config.get("idle_timeout_s"), DEFAULT_IDLE_TIMEOUT, 1.0, 86400.0),
                half_close_timeout=_finite_float(self.config.get("half_close_timeout_s"), DEFAULT_HALF_CLOSE_TIMEOUT, 1.0, 3600.0),
                on_bytes=_on_bytes,
                on_activity=_on_activity if relay_rec is not None else None,
            )
        finally:
            if relay_rec is not None and relay_bucket:
                rset = self._active_relays.get(relay_bucket)
                if rset is not None:
                    rset.discard(relay_rec)
                    if not rset:
                        self._active_relays.pop(relay_bucket, None)
            self.stats.dec_active(user_id, preset_id, device_prefix)

    def _on_conn_task_done(self, task: asyncio.Task[Any]) -> None:
        self._conn_tasks.discard(task)
        if not task.cancelled():
            exc = task.exception()
            if exc is not None:
                LOG.debug("connection task ended with error: %s", exc)

    def _spawn_handler(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        task = asyncio.create_task(self._handle_client(reader, writer))
        self._conn_tasks.add(task)
        task.add_done_callback(self._on_conn_task_done)

    @property
    def bound_addresses(self) -> list[tuple[str, int]]:
        addrs: list[tuple[str, int]] = []
        for srv in self._servers:
            for sock in srv.sockets or ():
                sn = sock.getsockname()
                addrs.append((str(sn[0]), int(sn[1])))
        return addrs

    async def start(self) -> None:
        """Bind configured listener sockets and start background stats flush loop."""
        persist_p = str(self.config.get("persist_stats_path") or "").strip()
        if persist_p:
            self.stats.load_persisted(persist_p)

        listen_ips = _as_str_list(self.config.get("listen_ips")) or ["0.0.0.0"]
        listen_port = _bounded_int(self.config.get("listen_port"), 443, 0, 65535)

        self._servers = []
        try:
            for raw_ip in listen_ips:
                host = str(raw_ip or "").strip().strip("[]")
                if not host:
                    continue
                is_v6 = ":" in host
                sock = socket.socket(socket.AF_INET6 if is_v6 else socket.AF_INET, socket.SOCK_STREAM)
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                try:
                    sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                except OSError:
                    pass
                if is_v6:
                    try:
                        sock.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
                    except OSError:
                        pass
                sock.bind((host, listen_port))
                sock.listen(512)
                sock.setblocking(False)
                srv = await asyncio.start_server(self._spawn_handler, sock=sock, limit=SPLICE_BUF_BYTES)
                self._servers.append(srv)
        except Exception:
            await self.stop()
            raise

        self.flush_stats(persist=False, force=True)
        self._flush_task = asyncio.create_task(self._flush_loop())
        self._stop_event = asyncio.Event()
        LOG.info("SNI proxy listening on %s (rules=%d, acl=%s, exit=%s)",
                 self.bound_addresses, self.matcher.rule_count, self.acl.mode, self.config.get("exit_mode"))

    async def stop(self) -> None:
        """Stop listeners without hanging on Python 3.12+ keepalive sockets, persisting stats safely."""
        # Persist current stats immediately so an abrupt SIGKILL can never lose counters
        self.flush_stats(persist=True, force=True)

        servers = list(self._servers)
        self._servers = []
        for srv in servers:
            try:
                srv.close()
            except Exception:
                pass

        if self._flush_task is not None:
            self._flush_task.cancel()
            try:
                await self._flush_task
            except asyncio.CancelledError:
                pass
            self._flush_task = None

        # Cancel and drain active connection tasks BEFORE Server.wait_closed() (Python 3.12+ blocks wait_closed on open clients)
        if self._conn_tasks:
            tasks = list(self._conn_tasks)
            for t in tasks:
                t.cancel()
            done, pending = await asyncio.wait(tasks, timeout=1.0)
            _ = done
            if pending:
                for t in pending:
                    t.cancel()
                await asyncio.gather(*pending, return_exceptions=True)

        for srv in servers:
            close_cli = getattr(srv, "close_clients", None)
            if callable(close_cli):
                try:
                    close_cli()
                except Exception:
                    pass

        if servers:
            async def _wait_one(s: asyncio.AbstractServer) -> None:
                try:
                    await asyncio.wait_for(s.wait_closed(), timeout=1.5)
                except Exception:
                    abort_cli = getattr(s, "abort_clients", None)
                    if callable(abort_cli):
                        try:
                            abort_cli()
                        except Exception:
                            pass

            await asyncio.gather(*(_wait_one(s) for s in servers), return_exceptions=True)

        self.flush_stats(persist=True, force=True)

    async def serve_forever(self) -> None:
        await self.start()
        loop = asyncio.get_running_loop()
        assert self._stop_event is not None

        def _on_sighup() -> None:
            self.reload()

        def _on_stop() -> None:
            assert self._stop_event is not None
            self._stop_event.set()

        for sig, cb in ((signal.SIGHUP, _on_sighup), (signal.SIGTERM, _on_stop), (signal.SIGINT, _on_stop)):
            try:
                loop.add_signal_handler(sig, cb)
            except (NotImplementedError, RuntimeError):
                pass
        try:
            await self._stop_event.wait()
        finally:
            await self.stop()


def _cli(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="goDNS pro Zero-MITM :443 SNI Multiplexer Daemon")
    parser.add_argument("--config", default="/etc/godns/sni-config.json", help="Path to SNI JSON config")
    parser.add_argument("--log-level", default="INFO", help="Logging level (DEBUG, INFO, WARNING, ERROR)")
    args = parser.parse_args(list(argv) if argv is not None else None)

    logging.basicConfig(
        level=getattr(logging, args.log_level.upper(), logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    server = SNIProxyServer(config_path=args.config)
    asyncio.run(server.serve_forever())
    return 0


if __name__ == "__main__":
    raise SystemExit(_cli())
