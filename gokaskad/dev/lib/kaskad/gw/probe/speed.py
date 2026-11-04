"""The speed test of one exit (docs/k3/SPEC-stage1-exits §5.3; stage 1, T6).

The target by default — ``https://speed.cloudflare.com/__down?bytes=<max>``; a group may set its own ``https://`` link
(``checks.speed.url``, checked as any link of §5.4). The download goes through ``fetch.safe_get`` (the name through the
exit, the checked IP, the limits) and stops at ``max_mb`` or ``max_s`` with a reset. Metrics: ``ttfb``, ``tls``, the
speed = the bytes after one second of warm-up / the time of that window. The time of the connection through SOCKS is not
measured (xray says «success» before it connects).

The result is a row of ``metrics.db.speed`` (§3.5): {"mbps", "ttfb_ms", "tls_ms", "bytes", "host", "ok", "why"} and
``rx`` — every byte received through the exit for the test (DoH too: the traffic of the probes, §5.6, §6), ``why_args``
— the details of a failure for its text.

The upload (03.11, «↑ рядом с ↓»; ``run_up``) — a POST of noise to ``https://speed.cloudflare.com/__up`` by the same
limits (``fetch.safe_post``): {"up_mbps", "up_bytes" (the body sent), "up_tx", "up_rx" (every byte both ways — the
budget), "up_why" (None — measured), "up_why_args", "up_code"}. A group with its own link of the download — no upload
(``own_url``: its server may not take a POST; nothing is sent elsewhere).
"""

from . import fetch

DEFAULT = "default"
DEFAULT_URL = "https://speed.cloudflare.com/__down?bytes=%d"
UP_URL = "https://speed.cloudflare.com/__up"
PLAN_UP = 0.25              # a planned test uploads at most this share of its download (coordinator 03.11, REV С1);
                            # the manual one and «Измерить скорость всех» — the whole volume


def target(url, max_bytes):
    """The URL of the test: the group's own link, or Cloudflare's for ``max_bytes`` (the cap of one test)."""
    if isinstance(url, str) and url.startswith("https://"):
        return url
    return DEFAULT_URL % int(max_bytes)


def worst_s(max_mb, max_s):
    """The longest a test of these limits may take (the deadline of its request)."""
    return fetch.total_s(fetch.limits(max_mb=max_mb, max_s=max_s))


def failed(out, e):
    """``out`` of a failure: the code and its details of a FetchError, the bytes received; anything else — ``error``."""
    if isinstance(e, fetch.FetchError):
        out["why"] = e.code
        if e.args_:
            out["why_args"] = dict(e.args_)
        out["rx"] = int(getattr(e, "rx", 0) or 0)
    else:
        out["why"] = "error"
        out["why_args"] = {"what": type(e).__name__}
    return out


def run(via, url, max_mb, max_s, guard=None, deadline=None, progress=None):
    """One test through ``via``. Never raises: a failure is ``ok: False`` with ``why`` (a code of ``gw_probe.why``).
    ``progress(phase, bytes, seconds)`` — the live numbers (``fetch._body``); its FetchError ``stopped`` ends it."""
    lim = fetch.limits(max_mb=max_mb, max_s=max_s)
    u = target(url, lim["max_bytes"])
    out = {"mbps": None, "ttfb_ms": None, "tls_ms": None, "bytes": 0, "rx": 0, "host": fetch.shown(u), "ok": False,
           "why": None}
    try:
        kw = {"progress": progress} if progress is not None else {}
        r = fetch.safe_get(u, via, lim, guard, deadline=deadline, **kw)
    except Exception as e:                              # noqa: BLE001 — one test never breaks the run
        return failed(out, e)
    out.update(host=r["shown"], bytes=r["bytes"], rx=r["rx"], ttfb_ms=r["ttfb_ms"], tls_ms=r["tls_ms"], mbps=r["mbps"])
    if r["status"] != 200:
        out["why"] = "status"
        out["code"] = r["status"]
    elif not r["bytes"] or r["mbps"] is None:
        out["why"] = "empty"
    else:
        out["ok"] = True
    return out


def up_target(url):
    """The URL of the upload: Cloudflare's ``__up`` beside the default download; None — the group's own link."""
    return None if isinstance(url, str) and url.startswith("https://") else UP_URL


def up_none(why, **args):
    """The upload fields of a test whose upload did not run: ``why`` — a code of ``gw_probe.why`` (``down_failed``,
    ``own_url``, ``time``, ``budget_day``, ``budget_month``, ``stopped``)."""
    out = {"up_mbps": None, "up_bytes": 0, "up_tx": 0, "up_rx": 0, "up_why": why}
    if args:
        out["up_why_args"] = args
    return out


def up_failed(out, e):
    """``out`` of a failed upload: the code of a FetchError and the bytes both ways; anything else — ``error``."""
    if isinstance(e, fetch.FetchError):
        out["up_why"] = e.code
        if e.args_:
            out["up_why_args"] = dict(e.args_)
        out["up_rx"] = int(getattr(e, "rx", 0) or 0)
        out["up_tx"] = int(getattr(e, "tx", 0) or 0)
    else:
        out["up_why"] = "error"
        out["up_why_args"] = {"what": type(e).__name__}
    return out


def run_up(via, url, max_mb, max_s, guard=None, deadline=None, progress=None):
    """The upload of one test through ``via`` (the same limits as its download). Never raises."""
    u = up_target(url)
    if u is None:
        return up_none("own_url")
    lim = fetch.limits(max_mb=max_mb, max_s=max_s)
    out = up_none(None)
    try:
        r = fetch.safe_post(u, via, lim, guard, deadline=deadline, progress=progress)
    except Exception as e:                              # noqa: BLE001 — one upload never breaks the run
        return up_failed(out, e)
    out.update(up_bytes=r["sent"], up_tx=r["tx"], up_rx=r["rx"], up_mbps=r["mbps"])
    if r["status"] is not None and r["status"] != 200:
        out.update(up_why="status", up_code=r["status"], up_mbps=None)
    elif not r["sent"] or r["mbps"] is None:
        out.update(up_why="empty", up_mbps=None)
    elif r.get("short"):
        out["up_short"] = True          # REV-groups-exits-all З2: shorter than the warm-up — with the TCP/TLS start, «≈»
    return out
