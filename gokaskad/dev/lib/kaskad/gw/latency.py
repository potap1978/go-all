"""Live exit latency. A TCP connect to the node is independent of the route health probe."""
from collections import deque
import hashlib
import ipaddress
import socket
import statistics
import threading
import time

from . import exits


PERIOD = 60
MAX_ACTIVE = 4


def endpoint(e):
    """Only the TCP destination already configured for this outbound. Never guess a port for UDP."""
    ob = e.get("outbound") or {}
    if not exits.is_xray(e) or e.get("problem") or not isinstance(ob, dict):
        return None
    if e.get("proto") == exits.TT_PROTO:
        # The local SOCKS port is not the server. A sidecar with several destinations can pick any of them.
        eps = e.get("tt_eps") or []
        return eps[0] if e.get("tt_protocol") == "http2" and len(eps) == 1 else None
    if ob.get("protocol") not in ("vless", "vmess", "trojan", "shadowsocks"):
        return None
    stream = ob.get("streamSettings") or {}
    if not isinstance(stream, dict) or isinstance(stream.get("tlsSettings"), dict) and \
            (stream.get("tlsSettings") or {}).get("alpn") == ["h3"]:
        return None
    net = stream.get("network") or "tcp"
    if net not in ("tcp", "raw", "ws", "grpc", "http", "h2", "httpupgrade", "xhttp", "splithttp"):
        return None
    host, port = exits.outbound_server(ob)
    if host and port and 0 < port <= 65535:
        return host.strip("[]"), port
    return None


def _sample_target(e, dials=None):
    """Probe the path selected by the running gateway, even after a DNS change."""
    dest = endpoint(e)
    if not dest or e.get("proto") == exits.TT_PROTO:
        return dest
    from . import xcount
    if dials is None:
        dials = xcount.config_dials()
    ob = e["outbound"]
    active = dials.get(e.get("id"))
    family, source = active or (None, ob.get("sendThrough"))
    # A literal needs no DNS preference. K3 binds foreign Xray exits to IPv4 sources only.
    if source:
        try:
            return dest + (4, str(ipaddress.IPv4Address(str(source))))
        except ValueError:
            return None
    if ":" in dest[0] or dest[0].replace(".", "").isdigit():
        return dest
    if family:
        return dest + (family,)
    opt = (ob.get("streamSettings") or {}).get("sockopt") or {}
    strategy = opt.get("domainStrategy") if isinstance(opt, dict) else None
    if strategy in ("ForceIPv6", "UseIPv6"):
        return dest + (6,)
    if strategy in ("ForceIPv4", "UseIPv4"):
        # Before the initial render an unbound foreign name can still be changed to IPv6 by xray._outbound_for.
        return dest + (4 if exits.role_of(e) == "ru" else "auto",)
    return dest


def identity(e, dials=None):
    """Do not mix samples across endpoint, address family or source changes."""
    return _fingerprint(_sample_target(e, dials))


def _fingerprint(dest):
    if not dest:
        return None
    return hashlib.sha256(":".join(map(str, dest)).encode("utf-8")).hexdigest()[:24]


def matches(e, target):
    """Guard snapshot readers during an edit. Lightweight pool rows may only carry a protocol."""
    if e and (e.get("kind") in ("awg", "bad") or e.get("proto") in ("hysteria", "hysteria2", "hy2")):
        return False
    if e and (e.get("outbound") or e.get("tt_eps")):
        return bool(target) and identity(e) == target
    if e and e.get("id") and target:
        # Public and fallback rows omit outbounds. Their ID stays the same across a
        # sendThrough or DNS strategy change, even before the next collector tick.
        from . import xcount
        active = xcount.config_targets()
        return e["id"] not in active or active[e["id"]] == target
    return True


def valid(ms):
    return isinstance(ms, (float, int)) and not isinstance(ms, bool) and 0 < ms < 60000


def fresh(ts, now, ttl=2 * PERIOD):
    return isinstance(ts, (float, int)) and not isinstance(ts, bool) and 0 <= now - ts <= ttl


def connect_ms(target):
    """Exclude DNS, TLS and application time. Connect to the validated numeric address only."""
    infos = socket.getaddrinfo(*target[:2], type=socket.SOCK_STREAM, proto=socket.IPPROTO_TCP)
    if len(target) > 2:
        # Match exits.server_family before limiting attempts. A working AAAA must never mask a failed A.
        use4 = target[2] == 4 or target[2] == "auto" and any(r[0] == socket.AF_INET for r in infos)
        wanted = socket.AF_INET if use4 else socket.AF_INET6
        infos = [r for r in infos if r[0] == wanted]
    for family, typ, proto, _, address in infos[:4]:
        if family not in (socket.AF_INET, socket.AF_INET6) or not exits._probe_ip_ok(address[0], ipv4_only=False):
            continue
        try:
            with socket.socket(family, typ, proto) as sock:
                sock.settimeout(1.5)
                if len(target) > 3:
                    sock.bind((target[3], 0))
                start = time.monotonic()
                sock.connect(address)
                return max(1, round((time.monotonic() - start) * 1000))
        except OSError:
            continue
    return None


class Sampler:
    """Bound both concurrent and per-tick work. DNS and connect never hold the collector or state lock."""
    def __init__(self):
        self.lock = threading.Lock()
        self.active = set()
        self.pending = deque()
        self.results = {}

    def _measure(self, target):
        ms = None
        try:
            ms = connect_ms(target)
        except (OSError, ValueError, OverflowError):
            pass
        finally:
            with self.lock:
                self.results[target] = (time.monotonic(), ms, int(time.time()))
                self.active.discard(target)

    def _drain(self, target):
        # A large pool cannot wait a full collector tick between batches of four connections.
        # poll() replaces the pending queue each round, including when an exit is disabled.
        while True:
            self._measure(target)
            with self.lock:
                if not self.pending or len(self.active) >= MAX_ACTIVE:
                    return
                target = self.pending.popleft()
                self.active.add(target)

    def poll(self, pool, skip, targets_out=None):
        from . import xcount
        # A source selected in Addresses lives in the rendered config, not in the original pool key.
        dials = xcount.config_dials()
        by_id = {e["id"]: _sample_target(e, dials) for e in pool if e["id"] not in skip}
        if targets_out is not None:
            targets_out.update({eid: _fingerprint(target) for eid, target in by_id.items()})
        targets = set(by_id.values()) - {None}
        now = time.monotonic()
        with self.lock:
            self.results = {k: v for k, v in self.results.items() if k in targets}
            due = sorted(targets - self.active, key=lambda k: self.results.get(k, (0,))[0])
            todo = [k for k in due if k not in self.results or now - self.results[k][0] >= PERIOD]
            slots = MAX_ACTIVE - len(self.active)
            self.pending = deque(todo[slots:])
            todo = todo[:slots]
            self.active.update(todo)
            ready = {k: (ms, ts) for k, (at, ms, ts) in self.results.items() if now - at < 2 * PERIOD}
        for target in todo:
            try:
                threading.Thread(target=self._drain, args=(target,), daemon=True).start()
            except RuntimeError:
                with self.lock:
                    self.active.discard(target)
        return {eid: ready[k] for eid, k in by_id.items() if k in ready}


def update(records, pr, off, now, reset=()):
    """The window lives only in /run. Keep an infrequent AWG HTTP sample between scheduled attempts."""
    plan = pr.get("plan") or {}
    own = set(plan.get("socks") or ()) | set(plan.get("rechecked") or ())
    http = {eid for eid, _, _ in plan.get("http") or ()}
    from . import xcount
    dials = xcount.config_dials()
    for e in pr["pool"]:
        eid = e["id"]
        rec = records.get(eid)
        if rec is None:
            continue
        if eid in off or eid in plan.get("off", ()):
            rec.pop("latency", None)
            continue
        p = pr["probed"].get(eid) or {}
        win = rec["latency"] if isinstance(rec.get("latency"), dict) else {}
        target = identity(e, dials)
        # The sampler may repeat the previous attempt for a minute. Keep the cutoff
        # even if this individual exit comes back later than the node itself.
        after = int(now) if eid in reset else win.get("tcp_after")
        if not rec.get("alive"):
            rec.pop("latency", None)
            if target and fresh(after, now):
                rec["latency"] = {"target": target, "tcp_after": after, "http_since": after}
            continue
        rec["latency"] = win
        if eid in reset or target != win.get("target"):
            changed = "target" in win or eid in reset
            win.clear()
            if changed:
                # A previous observatory reading can be returned again after a path change.
                win["http_since"] = int(now)
            if target and fresh(after, now):
                win["tcp_after"] = after
        win["target"] = target
        if not target or eid in (plan.get("idle") or ()):
            win["tcp_ms"], win["tcp_ts"] = None, None
        elif eid in (pr.get("tcp") or {}) and pr.get("tcp_targets", {}).get(eid, target) == target:
            # A completed attempt can fail (None, ts). An empty queue after restart has no verdict yet.
            ms, ts = pr["tcp"][eid]
            if not fresh(after, now) or (isinstance(ts, (float, int)) and ts > after):
                win.pop("tcp_after", None)
                win["tcp_ms"], win["tcp_ts"] = ms, ts
        elif not fresh(win.get("tcp_ts"), now):
            win["tcp_ms"], win["tcp_ts"] = None, None
        # A failed route may still accept TCP. Do not present a previous HTTP
        # success alongside "no response" while the failure is being confirmed.
        if p and not p.get("alive"):
            win["http_ms"], win["http_ts"] = None, None
        # Own SOCKS/DNS checks, handshakes and connections to third-party targets are not HTTP.
        elif eid in http or (exits.is_xray(e) and eid not in own and p):
            ts = p.get("try_at") or int(now)
            since = win.get("http_since")
            if not isinstance(since, (float, int)) or since > now or ts >= since:
                win.pop("http_since", None)
                win["http_ms"] = p.get("rtt") if p.get("alive") else None
                win["http_ts"] = ts


def view(rec, now, keep, route, e=None):
    """A labelled diagnostic fallback for scripts. Only tcp_ms can enter a latency decision."""
    win = rec.get("latency") if isinstance(rec.get("latency"), dict) else {}

    def recent(kind, ttl):
        ts, ms = win.get(kind + "_ts"), win.get(kind + "_ms")
        return ms if fresh(ts, now, ttl) and valid(ms) else None

    current = matches(e, win.get("target"))
    tcp = recent("tcp", 2 * PERIOD) if current else None
    http = recent("http", keep) if current or not win.get("target") else None
    route = route if valid(route) else None
    ms, kind = (tcp, "tcp") if tcp is not None else (http, "http") if http is not None else (route, "route")
    return dict(tcp_ms=tcp, http_ms=http, route_ms=route, rtt_ms=ms, rtt_kind=kind if ms is not None else None)


def observe(h, win, now):
    """Consume each successful TCP connect once. The window is volatile. Only hourly norms and the
    endpoint fingerprint persist. Neither the route series nor its old norm is a TCP sample."""
    target = win.get("target")
    if target != h.get("tcp_target"):
        h.update(tcp_target=target, tcp={}, norm_tcp=[])
    tcp = h.setdefault("tcp", {})
    ms, ts = win.get("tcp_ms"), win.get("tcp_ts")
    if not target or not valid(ms) or not fresh(ts, now):
        tcp.pop("ms", None)
        return False
    if ts == tcp.get("ts"):
        return False
    if not fresh(tcp.get("ts"), ts) or not isinstance(tcp.get("samples"), list):
        tcp.pop("samples", None)
    tcp.update(ms=ms, ts=ts)
    tcp["samples"] = (tcp.get("samples") or [])[-9:] + [ms]
    hr = tcp.get("hour")
    if not (isinstance(hr, list) and len(hr) == 2 and fresh(hr[0], ts, 7200) and isinstance(hr[1], list)):
        hr = None
    if not hr or ts - hr[0] >= 3600:
        vals = [v for v in hr[1] if valid(v)] if hr else []
        if hr and ts - hr[0] < 7200 and len(vals) >= 3:
            previous = h["norm_tcp"] if isinstance(h.get("norm_tcp"), list) else []
            h["norm_tcp"] = previous[-23:] + [statistics.median(vals)]
        tcp["hour"] = [ts, [ms]]
    else:
        hr[1].append(ms)
    return True


def norm(h):
    vals = [v for v in h.get("norm_tcp") or [] if valid(v)] if isinstance(h.get("norm_tcp"), list) else []
    return statistics.median(vals) if vals and h.get("tcp_target") else None


def _window(h):
    return h["h_win"] if isinstance(h.get("h_win"), dict) else h


def loss(h):
    """Percent of failed route probes in the short decision window, independent of the TCP sampler."""
    samples = _window(h).get("samples")
    if isinstance(samples, list):
        ss = [s for s in samples[-10:] if isinstance(s, list) and len(s) >= 2]
        if ss:
            return round(100.0 * sum(not s[1] for s in ss) / len(ss), 1)
    return None


def metrics(h, now, e=None):
    """Shared by the collector, snapshot readers and the proxy. Missing TCP never falls back to HTTP."""
    tcp = _window(h).get("tcp") or {}
    samples = tcp.get("samples") if isinstance(tcp, dict) else None
    if (h.get("tcp_target") and matches(e, h["tcp_target"]) and isinstance(samples, list) and samples
            and valid(tcp.get("ms")) and fresh(tcp.get("ts"), now)):
        vals = [v for v in samples[-10:] if valid(v)]
        if vals:
            rtt, base = statistics.median(vals), norm(h)
            return {"rtt": rtt, "rtt_kind": "tcp", "rtt_ts": tcp["ts"], "x_norm": rtt / base if base else None}
    return {"rtt": None, "rtt_kind": None, "rtt_ts": None, "x_norm": None}


def text(row, lang=None):
    """Short, source-labelled live readings for the CLI and Telegram."""
    if row.get("enabled") is False or row.get("gw_off") or row.get("problem"):
        return ""
    from ..i18n import tr
    if not any(valid(row.get(k)) for k in ("tcp_ms", "http_ms", "route_ms")):
        return ""
    parts = []
    for key, label in (("tcp_ms", "TCP"), ("http_ms", "HTTP")):
        v = row.get(key)
        if valid(v):
            parts.append(label + " " + tr("gw_cli.groups.rtt", lang, ms=round(v)))
        elif key in row:
            parts.append(label + " —")
    if row.get("rtt_kind") == "route" and valid(row.get("route_ms")):
        parts.append(tr("gw_cli.groups.route_rtt", lang, ms=round(row["route_ms"])))
    return " · ".join(parts)
