"""IPv6 through an xray exit (k3/handoff/SPEC-V6T-2026-11-02.md §8, Р-10; V6T, step V4).

``GET https://[2606:4700:4700::1111]/cdn-cgi/trace`` through ``probe-<id>`` (SOCKS5, CONNECT ATYP=IPv6): the
certificate of 1.1.1.1 has the IP SAN ``2606:4700:4700::1111`` (``server_hostname`` is the literal, nothing is
resolved), ``trace`` names the IPv6 the exit went out with and its country. The body — at most ``BODY_MAX`` bytes of
``key=value`` lines; ``ip`` must be a global IPv6 (outside gw_priv6), else the answer is not believed.

``check(via, guard)`` -> {"v6": bool, "addr6"?, "loc"?, "err"?, "bytes"}: "v6" True only for such an answer; "err" —
``no_route`` (the exit or its SOCKS refused the address, no IPv6 there), ``timeout``, ``tls`` (the handshake or the
certificate), ``bad_body`` (another status, a body without a global IPv6). Never raises. ``run.do_v6`` writes it
into ``v6-exits.json``; gw_open6 opens the mark of the exit only with "v6" True not older than 2 h
(``v6net.exit_open``). The legs of AmneziaWG are never probed: IPv6 through them stays closed in 3.3.7.17.
"""

import ipaddress

from . import fetch, geo

TRACE_URL6 = "https://[2606:4700:4700::1111]/cdn-cgi/trace"
BODY_MAX = 4096
CODES = ("no_route", "timeout", "tls", "bad_body")
_ROUTE = ("socks", "connect", "addr", "ipv6", "mark")
_TIME = ("timeout", "ttfb")
_TLS = ("tls", "cert")


def limits():
    return fetch.limits(max_mb=BODY_MAX / float(fetch.MB), max_s=5)


WORST_S = fetch.total_s(limits())       # the longest one probe may take (the deadline of its request)


def code_of(e):
    """The code of a failure of ``safe_get`` for v6-exits.json (one of CODES)."""
    c = getattr(e, "code", None)
    if c == "connect" and (getattr(e, "args_", None) or {}).get("what") == "timeout":
        return "timeout"
    if c in _TIME:
        return "timeout"
    if c in _TLS:
        return "tls"
    if c in _ROUTE:
        return "no_route"
    return "bad_body"


def parse(text):
    """{"addr6", "loc"} of a body of ``trace`` — ``addr6`` only a global IPv6 outside gw_priv6, else None."""
    from .. import v6net
    got = geo.parse(text)
    ip = got.get("ip")
    try:
        a = ipaddress.IPv6Address(ip) if ip and "%" not in ip else None
    except ValueError:
        a = None
    if a is not None and (not a.is_global or a.ipv4_mapped is not None
                          or any(a in ipaddress.IPv6Network(n) for n in v6net.PRIVATE6)):
        a = None
    return {"addr6": str(a) if a is not None else None, "loc": got.get("loc")}


def check(via, guard=None, deadline=None):
    """IPv6 through ``via`` (an xray exit: ``fetch.Via("xray")``). -> {"v6", "addr6"?, "loc"?, "err"?, "bytes"}."""
    if via is None or getattr(via, "kind", None) != "xray":
        return {"v6": False, "err": "no_route", "bytes": 0}
    g = (guard or fetch.Guard()).with6()
    try:
        r = fetch.safe_get(TRACE_URL6, via, limits(), g, keep=BODY_MAX, deadline=deadline)
    except Exception as e:                              # noqa: BLE001 — one probe never breaks the run
        return {"v6": False, "err": code_of(e), "bytes": int(getattr(e, "rx", 0) or 0)}
    if r.get("status") != 200:
        return {"v6": False, "err": "bad_body", "bytes": r.get("rx") or 0}
    got = parse((r.get("body") or b"")[:BODY_MAX].decode("utf-8", "replace"))
    if not got["addr6"]:
        return {"v6": False, "err": "bad_body", "bytes": r.get("rx") or 0}
    out = {"v6": True, "addr6": got["addr6"], "bytes": r.get("rx") or 0}
    if got["loc"]:
        out["loc"] = got["loc"]
    return out
