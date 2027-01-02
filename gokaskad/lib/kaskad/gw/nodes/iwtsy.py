"""An advisory SSH availability check for the IPv4 of a verified VPS.

Only the IPv4 and the node's configured SSH port go to iwtsy.com. No panel cookies, node keys or
provider headers. There is no generic URL or target parameter in the panel.
"""
from collections import OrderedDict
import http.client
import ipaddress
import json
import re
import threading
import time

_VERDICTS = frozenset(("ok", "lossy", "trouble", "mostly_down", "banned", "closed", "unknown"))
_LOCK = threading.Lock()
_BUSY = set()
# A second independent measurement can corroborate an outage. Keep no log
# of probe locations or banners. Restarting the panel forgets this evidence.
_RECENT = OrderedDict()


def _valid(value):
    if not value:
        raise ValueError("invalid reachability response")


def _result(data, cached):
    total, ok, verdict = data["total"], data["ok"], data["verdict"]
    _valid(type(total) is int and type(ok) is int and 0 < total <= 10000 and 0 <= ok <= total)
    _valid(verdict in _VERDICTS)
    pct = round(100 * ok / total)
    if cached:
        pct = data["pct"]  # average of percentages, not ratio of rounded averages
        _valid(type(pct) is int and 0 <= pct <= 100)
    else:
        _valid(data.get("timed_out") is False and data["pct"] == pct)
        _valid(verdict != "ok" or ok / total >= .8)
        _valid(verdict != "banned" or ok / total < .2)
    return dict(verdict=verdict, total=total, ok=ok, pct=pct, cached=cached, ts=int(time.time()))


def _request(method, path, body, deadline, read):
    remaining = deadline - time.monotonic()
    _valid(remaining > 0)
    conn = http.client.HTTPSConnection("iwtsy.com", timeout=min(12, remaining))
    try:
        conn.request(method, path, body, {"Accept": "application/json" if body else "text/event-stream",
                                          "Content-Type": "application/json", "Accept-Encoding": "identity",
                                          "Cookie": "iwtsy_consent=yes"})
        response = conn.getresponse()
        _valid(response.status == 200)
        return read(response)
    finally:
        conn.close()


def _check(host, port):
    deadline = time.monotonic() + 65
    body = json.dumps({"target": host, "port": port}).encode("ascii")
    start = _request("POST", "/api/check", body, deadline, lambda r: json.loads(r.read(131073)))
    masked = ".".join(host.split(".")[:2]) + ".•••.•••"
    _valid(start.get("target") in (host, masked) and start.get("port") == port)
    if start.get("cached") is True:
        return _result(start, True)
    cid = start["check_id"]
    _valid(isinstance(cid, str) and re.fullmatch("[A-Za-z0-9_-]{1,100}", cid))
    nodes = start["nodes"]
    _valid(isinstance(nodes, list) and 0 < len(nodes) <= 1000)
    expected = {n["id"] for n in nodes}
    _valid(len(expected) == len(nodes))
    regions = {n["id"]: n.get("region") for n in nodes if isinstance(n.get("region"), str)
               and n["region"].strip() and len(n["region"]) <= 128}

    def events(response):
        size = 0
        answers = {}
        while time.monotonic() < deadline:
            line = response.readline(16385)
            size += len(line)
            _valid(line and len(line) <= 16384 and size <= 2097152)
            if not line.startswith(b"data:"):
                continue
            item = json.loads(line[5:])
            if item.get("t") not in ("node_result", "check_done"):
                continue
            _valid(item.get("cid") == cid)
            if item["t"] == "node_result" and item.get("final") is True:
                nid = item["node"]["id"]
                _valid(nid in expected and item.get("tone") in ("ok", "warn", "bad", "crit"))
                answers[nid] = item.get("tone") == "ok"
            elif item.get("t") == "check_done":
                result = _result(item, False)
                _valid(len(expected) == len(answers) == result["total"] and sum(answers.values()) == result["ok"])
                result["regions"] = len({regions[k].casefold().strip() for k in regions if answers[k]})
                return result
        raise TimeoutError

    return _request("GET", "/api/check/" + cid + "/events", None, deadline, events)


def _compare(key, result):
    # Only use fresh, completed measurements, separated in time. A cache
    # hit or a partial SSE stream must never turn into replacement advice.
    if result["cached"] or result["verdict"] == "unknown":
        return
    now = time.monotonic()
    with _LOCK:
        previous = _RECENT.pop(key, None)
        if previous and 0 <= now - previous[0] <= 1800:
            result["previous"] = previous[1]
        bad = result["verdict"] == "banned" and result["total"] >= 3
        first = now
        if bad and "previous" in result and previous[2] is not None:
            first = previous[2]
            result["repeated"] = now - first >= 60
        _RECENT[key] = (now, {k: result[k] for k in ("pct", "ts")}, first if bad else None)
        if len(_RECENT) > 256:
            _RECENT.popitem(last=False)


def check(host, port=22, *, consent=False, node_id=None):
    """No result must ever be interpreted as an IP block or authorize a purchase."""
    unavailable = dict(verdict="unavailable", ts=int(time.time()))
    try:
        _valid(consent is True and type(port) is int and 1 <= port <= 65535)
        ip = ipaddress.IPv4Address(host)
        _valid(str(ip) == host and ip.is_global and not ip.is_reserved and not ip.is_multicast)
        with _LOCK:
            if host in _BUSY:
                return dict(unavailable, verdict="busy")
            _BUSY.add(host)
        try:
            result = _check(host, port)
            if node_id:
                _compare((node_id, host, port), result)
            return result
        finally:
            with _LOCK:
                _BUSY.discard(host)
    except (OSError, http.client.HTTPException, ValueError, TypeError, KeyError, AttributeError, RecursionError):
        return unavailable
