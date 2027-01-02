"""Lightweight censorship/filtering diagnostic for ``role="abroad"`` exits.

When an exit passes the whitelisted control check (``http://cp.cloudflare.com/generate_204`` -> HTTP 204)
while two independent foreign domains (default ``instagram.com``, ``x.com``) both fail with DNS
``REFUSED``/``NXDOMAIN`` or connection drop through that exit, the exit is flagged as filtered (for
example, WhiteVPN or DNS/IP filtering running on the exit server).

Strictly avoids DoH (:443) and DoT (:853) resolver IPs per the 13.11 rule in ``probe_targets.json``:
DNS checks use plain TCP :53 only, control checks use plain HTTP :80, and TCP/TLS checks connect to
the resolved public web front on :443.
"""

import ipaddress
import os
import re
import socket
import ssl
import struct
import time
from urllib.parse import urlsplit

from .probe import fetch

DEFAULT_CONTROL_URL = "http://cp.cloudflare.com/generate_204"
DEFAULT_DOMAINS = ("instagram.com", "x.com")
SOCKS_HOST = "127.0.0.1"
_SINKHOLE_IPS = frozenset(("0.0.0.0", "127.0.0.1"))
DNS_BLOCK_REASONS = frozenset(("dns_refused", "dns_nxdomain", "dns_sinkhole"))
BLOCK_REASONS = frozenset(("dns_refused", "dns_nxdomain", "dns_sinkhole", "connect_drop"))
DNS_PORT = 53
DNS_TIMEOUT = 3.0
CONNECT_TIMEOUT = 3.0
CONTROL_TIMEOUT = 4.0
WORST_S = 22.0
FILTER_EVERY_S = 1800
FILTER_RETRY_S = 300
FILTER_PER_RUN = 2

_HOST_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+$")
_CGNAT = ipaddress.IPv4Network("100.64.0.0/10")
_ZERO = ipaddress.IPv4Network("0.0.0.0/8")


def _valid_domain(name):
    if not isinstance(name, str):
        return ""
    h = name.strip().rstrip(".").lower()
    if not h or len(h) > 253 or not _HOST_RE.match(h):
        return ""
    if h.endswith((".local", ".internal", ".localhost")):
        return ""
    try:
        ipaddress.ip_address(h)
        return ""
    except ValueError:
        return h


def _global_ipv4(addr):
    try:
        ip = ipaddress.IPv4Address(str(addr).strip())
    except ValueError:
        return False
    return (ip.is_global and not ip.is_private and not ip.is_loopback and not ip.is_link_local
            and not ip.is_multicast and not ip.is_unspecified and not ip.is_reserved
            and ip not in _CGNAT and ip not in _ZERO)


def _dns_targets(dns_targets=None):
    """Return validated ``[(ip, 53)]`` targets — strictly port 53, never DoH :443 or DoT :853."""
    if dns_targets is None:
        from . import exits
        dns_targets = exits.probe_targets("abroad").get("dns") or (("1.1.1.1", DNS_PORT), ("8.8.8.8", DNS_PORT))
    out = []
    for item in dns_targets:
        if not isinstance(item, (list, tuple)) or len(item) != 2:
            continue
        ip, port = str(item[0]).strip(), item[1]
        if isinstance(port, bool) or not isinstance(port, int) or port != DNS_PORT:
            continue
        if _global_ipv4(ip):
            out.append((ip, DNS_PORT))
    return out


def _clean_domains(domains=None):
    if domains is None:
        from . import exits
        raw = exits.probe_targets("abroad").get("filter_domains") or DEFAULT_DOMAINS
    else:
        raw = domains
    out = []
    for d in raw:
        c = _valid_domain(d)
        if c and c not in out:
            out.append(c)
    return tuple(out)


def classify(control_status, domain_results):
    """Pure classifier: -> ``{"filtered": True|False|None, "status", "control_status", "domains"}``."""
    doms = dict((str(k), str(v)) for k, v in (domain_results or {}).items())
    if control_status != 204:
        return {"filtered": None, "status": "control_failed", "control_status": control_status, "domains": doms}
    if len(doms) < 2:
        return {"filtered": None, "status": "insufficient", "control_status": control_status, "domains": doms}
    if all(v in BLOCK_REASONS for v in doms.values()):
        return {"filtered": True, "status": "filtered", "control_status": control_status, "domains": doms}
    if any(v == "ok" for v in doms.values()):
        return {"filtered": False, "status": "ok", "control_status": control_status, "domains": doms}
    return {"filtered": None, "status": "inconclusive", "control_status": control_status, "domains": doms}


def _build_dns_query(domain, txid=None):
    tid = txid if isinstance(txid, (bytes, bytearray)) and len(txid) == 2 else os.urandom(2)
    labels = b"".join(bytes([len(p)]) + p.encode("ascii") for p in domain.split(".")) + b"\x00"
    hdr = tid + struct.pack("!HHHHH", 0x0100, 1, 0, 0, 0)
    pkt = hdr + labels + struct.pack("!HH", 1, 1)  # QTYPE=A, QCLASS=IN
    return tid, struct.pack("!H", len(pkt)) + pkt


def _skip_dns_name(buf, off):
    seen = set()
    jumped = False
    end = off
    for _ in range(64):
        if off >= len(buf):
            return None
        ln = buf[off]
        if ln == 0:
            return end if jumped else off + 1
        if (ln & 0xC0) == 0xC0:
            if off + 1 >= len(buf):
                return None
            ptr = ((ln & 0x3F) << 8) | buf[off + 1]
            if ptr in seen:
                return None
            seen.add(ptr)
            if not jumped:
                end = off + 2
                jumped = True
            off = ptr
            continue
        if (ln & 0xC0) != 0:
            return None
        off += 1 + ln
    return None


def parse_dns_response(pkt, txid):
    """Parse a DNS wire response -> ``("dns_refused"|"dns_nxdomain"|"dns_sinkhole"|"ok"|"inconclusive", ipv4|None)``."""
    if not isinstance(pkt, (bytes, bytearray)) or len(pkt) < 12:
        return "inconclusive", None
    if bytes(pkt[:2]) != bytes(txid):
        return "inconclusive", None
    flags, qdcount, ancount = struct.unpack("!HHH", pkt[2:8])
    if (flags & 0x8000) == 0:  # QR bit must indicate a response, never a query
        return "inconclusive", None
    rcode = flags & 0x0F
    if rcode == 5:
        return "dns_refused", None
    if rcode == 3:
        return "dns_nxdomain", None
    if rcode != 0 or ancount == 0:
        return "inconclusive", None
    off = 12
    for _ in range(qdcount):
        off = _skip_dns_name(pkt, off)
        if off is None or off + 4 > len(pkt):
            return "inconclusive", None
        off += 4
    saw_sinkhole = False
    for _ in range(ancount):
        off = _skip_dns_name(pkt, off)
        if off is None or off + 10 > len(pkt):
            return "inconclusive", None
        rtype, rclass, _ttl, rdlen = struct.unpack("!HHIH", pkt[off:off + 10])
        off += 10
        if off + rdlen > len(pkt):
            return "inconclusive", None
        if rtype == 1 and rclass == 1 and rdlen == 4:
            ip = socket.inet_ntop(socket.AF_INET, pkt[off:off + 4])
            if _global_ipv4(ip):
                return "ok", ip
            if ip in _SINKHOLE_IPS:
                saw_sinkhole = True
        off += rdlen
    return ("dns_sinkhole", None) if saw_sinkhole else ("inconclusive", None)


def _recv_exact(sock, n, deadline):
    out = b""
    while len(out) < n:
        left = deadline - time.monotonic()
        if left <= 0:
            raise socket.timeout("deadline")
        sock.settimeout(left)
        chunk = sock.recv(n - len(out))
        if not chunk:
            raise EOFError("closed")
        out += chunk
    return out


def _socks_connect_domain(port, host, dport, timeout):
    """Connect through a local xray SOCKS5 probe inbound using ATYP=0x03 (domain name)."""
    host = _valid_domain(host)
    if not host:
        raise fetch.FetchError("addr")
    deadline = time.monotonic() + max(0.1, float(timeout))
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        s.settimeout(max(0.1, deadline - time.monotonic()))
        s.connect((SOCKS_HOST, int(port)))
        s.sendall(b"\x05\x01\x00")
        if _recv_exact(s, 2, deadline) != b"\x05\x00":
            raise fetch.FetchError("socks", rep=255)
        hb = host.encode("ascii")
        s.sendall(b"\x05\x01\x00\x03" + bytes([len(hb)]) + hb + struct.pack("!H", int(dport)))
        head = _recv_exact(s, 4, deadline)
        if head[0] != 5 or head[1] != 0:
            raise fetch.FetchError("socks", rep=head[1])
        atyp = head[3]
        if atyp == 1:
            _recv_exact(s, 6, deadline)
        elif atyp == 4:
            _recv_exact(s, 18, deadline)
        elif atyp == 3:
            ln = _recv_exact(s, 1, deadline)[0]
            _recv_exact(s, ln + 2, deadline)
        else:
            raise fetch.FetchError("socks", rep=8)
        return s
    except Exception:
        fetch.drop(s)
        raise


def _via_connect(via, ip, port, timeout, deadline):
    if isinstance(via, fetch.Via):
        return via.connect(ip, port, timeout, deadline=deadline)
    return via.connect(ip, port, timeout)


def _dns_query_tcp(via, dns_ip, dport, domain, timeout=DNS_TIMEOUT):
    tid, frame = _build_dns_query(domain)
    deadline = time.monotonic() + max(0.1, float(timeout))
    s = None
    try:
        s = _via_connect(via, dns_ip, dport, max(0.1, deadline - time.monotonic()), deadline)
        left = deadline - time.monotonic()
        if left <= 0:
            return "inconclusive", None
        s.settimeout(max(0.05, left))
        s.sendall(frame)
        ln = struct.unpack("!H", _recv_exact(s, 2, deadline))[0]
        if ln < 12 or ln > 4096:
            return "inconclusive", None
        pkt = _recv_exact(s, ln, deadline)
        return parse_dns_response(pkt, tid)
    except (OSError, EOFError, fetch.FetchError):
        return "inconclusive", None
    finally:
        fetch.drop(s)


def _control_http_204(via, url, dns_targets, timeout=CONTROL_TIMEOUT):
    try:
        u = urlsplit(str(url or DEFAULT_CONTROL_URL))
        port = u.port or 80
        host = _valid_domain(u.hostname)
        path = (u.path or "/") + (("?" + u.query) if u.query else "")
        if (u.scheme != "http" or not host or port in (443, 853) or not (1 <= port <= 65535)
                or any(ord(ch) <= 32 or ord(ch) == 127 for ch in path)):
            raise ValueError("invalid control url")
    except ValueError:
        u = urlsplit(DEFAULT_CONTROL_URL)
        host = _valid_domain(u.hostname)
        port = u.port or 80
        path = (u.path or "/") + (("?" + u.query) if u.query else "")
    deadline = time.monotonic() + max(0.1, float(timeout))
    s = None
    try:
        # Resolve over the exit's own plain TCP :53 first for both awg and xray so xray
        # connects by IPv4 (ATYP=0x01) and bypasses IPOnDemand/gw-dns-int. Fall back to
        # SOCKS5 domain connect on xray only when TCP :53 did not yield an IP.
        ip = None
        for dip, dport in dns_targets:
            left = deadline - time.monotonic()
            if left <= 0.1:
                break
            st, got = _dns_query_tcp(via, dip, dport, host, timeout=min(left, 1.5, DNS_TIMEOUT))
            if st == "ok" and got:
                ip = got
                break
        if ip:
            left = deadline - time.monotonic()
            if left <= 0.05:
                return None
            s = _via_connect(via, ip, port, max(0.05, left), deadline)
        elif getattr(via, "kind", None) == "xray" and deadline - time.monotonic() > 0.1:
            s = _socks_connect_domain(via.port, host, port, max(0.1, deadline - time.monotonic()))
        else:
            return None
        req = ("GET %s HTTP/1.1\r\nHost: %s\r\nConnection: close\r\nUser-Agent: kaskad-probe\r\n\r\n"
               % (path, host)).encode("ascii")
        left = deadline - time.monotonic()
        if left <= 0:
            return None
        s.settimeout(max(0.05, left))
        s.sendall(req)
        data = b""
        while b"\n" not in data and len(data) < 512:
            left = deadline - time.monotonic()
            if left <= 0:
                break
            s.settimeout(left)
            chunk = s.recv(256)
            if not chunk:
                break
            data += chunk
        first = data.split(b"\n", 1)[0].decode("ascii", "replace").strip()
        parts = first.split()
        if len(parts) >= 2 and parts[0].startswith("HTTP/") and parts[1].isdigit():
            return int(parts[1])
        return None
    except (OSError, EOFError, fetch.FetchError):
        return None
    finally:
        fetch.drop(s)


def _tls_connect_check(via, domain, ip=None, timeout=CONNECT_TIMEOUT):
    """Attempt a TCP+TLS handshake to ``domain:443`` through ``via`` -> ``"ok"|"connect_drop"|"inconclusive"``."""
    deadline = time.monotonic() + max(0.1, float(timeout))
    s = None
    wrapped = None
    try:
        if ip is not None:
            if not _global_ipv4(ip):
                return "inconclusive"
            s = _via_connect(via, ip, 443, max(0.05, deadline - time.monotonic()), deadline)
        elif getattr(via, "kind", None) == "xray":
            s = _socks_connect_domain(via.port, domain, 443, max(0.05, deadline - time.monotonic()))
        else:
            return "inconclusive"
        left = deadline - time.monotonic()
        if left <= 0:
            return "connect_drop"
        s.settimeout(max(0.05, left))
        ctx = ssl.create_default_context()
        wrapped = ctx.wrap_socket(s, server_hostname=domain)
        s = None
        return "ok"
    except ssl.SSLCertVerificationError:
        return "inconclusive"
    except fetch.FetchError as e:
        if e.code == "socks" and e.args_.get("rep") in (1, 2, 3, 4, 5):
            return "connect_drop"
        if e.code in ("connect", "timeout"):
            return "connect_drop"
        return "inconclusive"
    except (ConnectionResetError, ConnectionRefusedError, BrokenPipeError, TimeoutError,
            socket.timeout, EOFError, ssl.SSLZeroReturnError, ssl.SSLEOFError, OSError):
        return "connect_drop"
    finally:
        fetch.drop(wrapped)
        fetch.drop(s)


def check_exit(via, control_url=None, domains=None, dns_targets=None,
               control_fn=None, dns_fn=None, tls_fn=None, deadline=None):
    """Run the lightweight filtering diagnostic through ``via`` (never raises)."""
    if via is None:
        return classify(None, {})
    ctrl_url = control_url or DEFAULT_CONTROL_URL
    doms = _clean_domains(domains)
    if len(doms) < 2:
        return classify(None, {})
    dt = _dns_targets(dns_targets)
    if not dt and getattr(via, "kind", None) != "xray":
        return classify(None, {})

    def time_left(cap):
        if deadline is None:
            return cap
        return max(0.2, min(cap, deadline - time.monotonic()))

    try:
        if control_fn is not None:
            ctrl = control_fn(via, ctrl_url)
        else:
            ctrl = _control_http_204(via, ctrl_url, dt, timeout=time_left(CONTROL_TIMEOUT))
    except Exception:  # noqa: BLE001 — diagnostic never crashes a probe run
        ctrl = None

    if ctrl != 204:
        return classify(ctrl, {})

    results = {}
    for dom in doms:
        if deadline is not None and time.monotonic() >= deadline - 0.2:
            results[dom] = "inconclusive"
            continue
        reason = "inconclusive"
        got_ip = None
        if dns_fn is not None:
            try:
                reason, got_ip = dns_fn(via, dom)
            except Exception:  # noqa: BLE001
                reason, got_ip = "inconclusive", None
        else:
            for dip, dport in dt:
                if deadline is not None and time.monotonic() >= deadline - 0.2:
                    break
                st, ip = _dns_query_tcp(via, dip, dport, dom, timeout=time_left(DNS_TIMEOUT))
                if st in DNS_BLOCK_REASONS:
                    reason = st
                    break
                if st == "ok" and ip:
                    reason = "ok"
                    got_ip = ip
                    break
        if reason in DNS_BLOCK_REASONS:
            results[dom] = reason
            continue
        if reason == "ok" and got_ip:
            try:
                if tls_fn is not None:
                    results[dom] = tls_fn(via, dom, got_ip)
                else:
                    results[dom] = _tls_connect_check(via, dom, got_ip, timeout=time_left(CONNECT_TIMEOUT))
            except Exception:  # noqa: BLE001
                results[dom] = "inconclusive"
            continue
        if getattr(via, "kind", None) == "xray":
            try:
                if tls_fn is not None:
                    results[dom] = tls_fn(via, dom, None)
                else:
                    results[dom] = _tls_connect_check(via, dom, None, timeout=time_left(CONNECT_TIMEOUT))
            except Exception:  # noqa: BLE001
                results[dom] = "inconclusive"
        else:
            results[dom] = "inconclusive"

    return classify(ctrl, results)


def probe_pool(pool_exits, snap=None, check_fn=None, budget_s=60.0):
    """Run ``check_exit`` for alive enabled ``role="abroad"`` exits -> ``{eid: result}``."""
    from . import exits
    ex_snap = (snap or {}).get("exits") if isinstance(snap, dict) else {}
    deadline = time.monotonic() + float(budget_s) if budget_s is not None else None
    out = {}
    for e in pool_exits or ():
        if deadline is not None and time.monotonic() >= deadline - 0.2:
            break
        if exits.role_of(e) != "abroad":
            continue
        if e.get("enabled") is False:
            continue
        rec = (ex_snap or {}).get(e.get("id")) if isinstance(ex_snap, dict) else None
        if isinstance(rec, dict) and not exits.usable_rec(rec):
            continue
        via = fetch.via_of(e)
        if via is None:
            continue
        if check_fn is not None:
            out[e["id"]] = check_fn(via)
        else:
            out[e["id"]] = check_exit(via, deadline=deadline)
    return out
