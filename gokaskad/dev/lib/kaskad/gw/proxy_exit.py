"""SOCKS5 and HTTP CONNECT exits of the gateway and the egress parser.

Only a pool line and an Xray outbound contain authentication data. The peer
identifier is stable across password rotation, renaming and UDP mode changes.
"""

import hashlib

PROTOS = ("socks5", "http")


def _record(line):
    from .proxy_import import parse_link
    try:
        rec = parse_link(line)
    except ValueError:
        return None
    if rec["proto"] not in PROTOS or (rec["proto"] == "http" and rec.get("udp")):
        return None
    return rec


def _address(rec):
    host = rec["host"].lower()
    return "%s:%d" % ("[%s]" % host if ":" in host else host, rec["port"])


def peer_key(line):
    """Same account at the same endpoint. No plain user or password in comparisons."""
    rec = _record(line)
    if not rec:
        return ""
    user = hashlib.sha256((rec.get("user") or "").encode("utf-8")).hexdigest()
    return "%s|%s|%s" % (rec["proto"], user, _address(rec))


def pool_label(line):
    rec = _record(line)
    if not rec:
        return {}
    addr = _address(rec)
    return {"host": addr, "name": rec.get("name") or addr, "sec": "none", "net": "tcp",
            "udp": rec.get("udp") is True}


def outbound(line, tag, mss=0):
    """Xray v26.3.27 always attempts UDP ASSOCIATE for a SOCKS datagram.
    Its 'udp' switch belongs to inbounds. The router enforces TCP-only exits.
    """
    rec = _record(line)
    if not rec:
        return None
    server = {"address": rec["host"], "port": rec["port"]}
    if rec.get("user"):
        server["users"] = [{"user": rec["user"], "pass": rec["password"]}]
    opts = {"domainStrategy": "ForceIPv6" if ":" in rec["host"] else "ForceIPv4"}
    if mss:
        opts["tcpMaxSeg"] = int(mss)
    return {"protocol": "socks" if rec["proto"] == "socks5" else "http", "tag": tag,
            "settings": {"servers": [server]}, "streamSettings": {"network": "tcp", "sockopt": opts}}


def rewrite(line, host=None, port=None, udp=None):
    """Re-encode the same credentials and label after editing the endpoint or UDP setting."""
    from .proxy_import import to_link
    rec = _record(line)
    if not rec or (udp is not None and (rec["proto"] != "socks5" or type(udp) is not bool)):
        raise ValueError("invalid proxy settings")
    for key, value in (("host", host), ("port", port), ("udp", udp)):
        if value is not None:
            rec[key] = value
    new = to_link(rec)
    if not _record(new):
        raise ValueError("invalid proxy endpoint")
    return new


UDP_PERIOD = 60
UDP_FRESH = 360


def features(proto, row, rec=None, now=None):
    """Public protocol fields. A successful TCP probe says nothing about UDP."""
    capable = proto == "socks5"
    enabled = capable and row.get("udp") is True
    status = "unknown" if enabled else "off" if capable else "unsupported"
    probe = (rec or {}).get("proxy_udp")
    if enabled and isinstance(probe, dict) and now is not None:
        ts = probe.get("at")
        if isinstance(ts, (int, float)) and 0 <= now - ts <= UDP_FRESH and type(probe.get("ok")) is bool:
            status = "ok" if probe["ok"] else "failed"
    return {"udp": enabled, "udp_capable": capable, "udp_status": status}


def tcp_only(e):
    """No implicit UDP for old or partial records."""
    return e.get("proto") == "http" or (e.get("proto") == "socks5" and e.get("udp") is not True)


def tcp_dns(drawn, gateway):
    """Only the DNS route picked for the node (gw-all) needs a TCP resolver.
    Before the first decision any foreign exit could be picked by leastPing.
    """
    foreign = {e["tag"]: tcp_only(e) for e in drawn if e.get("role", "abroad") == "abroad"}
    return foreign.get(gateway, gateway not in ("block", "direct") and any(foreign.values()))


def _proxy_dns(cfg, dns_tag, ips):
    """Translate dnsmasq requests to DoH on the same resolvers through Xray routing.
    Keep the node resolver only for the existing explicit bootstrap names. Never
    let the DNS outbound forward a non-IP question to a direct socket.
    """
    dns = cfg["dns"]
    dns["servers"] = [s for s in dns["servers"] if isinstance(s, dict) and s.get("address") == "localhost"]
    dns["servers"].extend("https://%s/dns-query" % ip for ip in ips)
    dns["queryStrategy"] = "UseIP"       # AAAA for the IPv6 instance of dnsmasq too
    cfg["outbounds"].append({"tag": "proxy-dns", "protocol": "dns", "settings": {"nonIPQuery": "reject"}})
    for rule in cfg["routing"]["rules"]:
        if rule.get("inboundTag") == ["dns-in"]:
            rule.pop("balancerTag", None)
            rule["outboundTag"] = "proxy-dns"
        elif rule.get("inboundTag") == [dns_tag]:
            rule["network"] = "tcp"


def filter_udp(cfg, drawn, gateway, dns_tag, ips):
    """Enforce UDP mode after all routes have been generated, before the IPv6 twins.

    Preserve every predicate (inbound, user, domain/IP list, priority). For
    per-connection routing narrow the same selector to UDP-capable exits. For
    gw-all respect the collector's override and never borrow an unrelated exit.
    """
    closed = {e["tag"] for e in drawn if tcp_only(e)}
    if not closed:
        return cfg
    if tcp_dns(drawn, gateway):
        _proxy_dns(cfg, dns_tag, ips)
    routing = cfg["routing"]
    udp = {}
    for b in list(routing.get("balancers") or ()):
        tag = b["tag"]
        selector = tuple(b["selector"])
        if not any(t.startswith(selector) for t in closed):
            continue
        allowed = [e["tag"] for e in drawn if e["tag"] not in closed and e["tag"].startswith(selector)]
        if tag == "gw-all":
            if gateway == "direct":
                # assign.gw_all explicitly selected the owner's direct fallback.
                # Keep the existing balancer override, never invent a direct route.
                continue
            udp[tag] = {"outboundTag": gateway if gateway in allowed else "block"}
        elif allowed:
            udp[tag] = {"balancerTag": tag + "-udp"}
            routing["balancers"].append(dict(b, tag=tag + "-udp", selector=allowed, fallbackTag="block"))
        else:
            udp[tag] = {"outboundTag": "block"}
    rules = []
    for rule in routing["rules"]:
        target = udp.get(rule.get("balancerTag"))
        if rule.get("outboundTag") in closed:
            target = {"outboundTag": "block"}
        if target is None or rule.get("network") == "tcp":
            rules.append(rule)
            continue
        # The old ruleTag must change with the guard. Hot apply compares tags
        # and would otherwise append the guard *after* an existing catch-all.
        guard = dict(rule, network="udp")
        guard.pop("outboundTag", None)
        guard.pop("balancerTag", None)
        guard.update(target)
        if rule.get("ruleTag"):
            guard["ruleTag"] += "-udp-" + (target.get("outboundTag") or target["balancerTag"])
        rules.append(guard)
        if rule.get("network") != "udp":
            tcp = dict(rule, network="tcp")
            if rule.get("ruleTag"):
                tcp["ruleTag"] += "-tcp"
            rules.append(tcp)
    return dict(cfg, routing=dict(routing, rules=rules))


def udp_probe(e):
    return e.get("proto") == "socks5" and e.get("udp") is True


def closes_udp(old, new):
    """Hot rule replacement does not disconnect a running UDP association.

    On an owner's change, cut a previously open client path that now has a UDP
    guard. Editing the exit key also changes its ID, so match the existing
    transparent proxy slot by port when UDP is turned off on that exit.
    """
    def paths(rule):
        for inbound in rule.get("inboundTag") or ():
            for user in rule.get("user") or (None,):
                yield inbound, user

    def blocked(cfg):
        return {path for rule in (cfg.get("routing") or {}).get("rules") or ()
                if rule.get("network") == "udp" and rule.get("outboundTag") == "block"
                for path in paths(rule)}

    denied = blocked(new)
    if not any(tag.startswith("probe-") for tag, _ in denied):
        return False  # no TCP-only proxy in this configuration
    denied.difference_update(blocked(old))
    if not denied:
        return False
    ports = {i.get("port") for i in new.get("inbounds") or () if (i.get("tag"), None) in denied}
    if any(i.get("tag", "").startswith("probe-udp-") and i.get("port") in ports
           for i in old.get("inbounds") or ()):
        return True
    for rule in (old.get("routing") or {}).get("rules") or ():
        if rule.get("network") == "tcp" or rule.get("outboundTag") in ("block", "fail-block"):
            continue
        if not denied.isdisjoint(paths(rule)):
            return True
    return False


def probe_target(e, policy):
    """The same DNS target selected by the group for a TCP check."""
    from . import exits, policy as P
    group = P.group_of(policy, e["id"]) or {}
    role = (group.get("checks") or {}).get("targets") or group.get("role") or exits.role_of(e)
    tg = exits.probe_targets(role)
    ip, port = tg["dns"][0]
    return ip, int(port), tg["dns_name"]


def udp_inbound(e, port, policy):
    """A private, fixed-destination UDP probe on the TCP probe's port.

    No SOCKS listener accepting arbitrary destinations, even if an older
    firewall is still loaded. No client-supplied host or port.
    """
    ip, dest, _ = probe_target(e, policy)
    return {"tag": "probe-udp-" + e["id"], "listen": "127.0.0.1", "port": port, "protocol": "dokodemo-door",
            "settings": {"network": "udp", "address": ip, "port": dest}}


def check_udp(items, timeout=None):
    """{id: (port, domain)} -> {id: bool} via the running per-exit Xray probes.
    A single deadline for the pool. Check both the unpredictable DNS ID and
    the echoed question. A missing local listener is an unknown result.
    """
    import os
    import selectors
    import socket
    import time
    from contextlib import ExitStack
    from . import exits

    # UDP ASSOCIATE negotiates a TCP connection before forwarding the first
    # datagram. Give the whole batch the same budget as other exit probes.
    if timeout is None:
        timeout = exits.PROBE_TIMEOUT
    results = {}
    with ExitStack() as stack:
        pending = stack.enter_context(selectors.DefaultSelector())
        for eid, (port, name) in items.items():
            try:
                packet = exits.dns_query(name, int.from_bytes(os.urandom(2), "big"))[2:]
                s = stack.enter_context(socket.socket(socket.AF_INET, socket.SOCK_DGRAM))
                s.setblocking(False)
                s.connect(("127.0.0.1", port))
                s.send(packet)
                pending.register(s, selectors.EVENT_READ, (eid, packet))
                results[eid] = False
            except (OSError, ValueError, UnicodeError):
                continue
        end = time.monotonic() + timeout
        retry_at = end - timeout / 2
        while pending.get_map() and time.monotonic() < end:
            # One lost datagram should not mark the proxy unavailable for a
            # full minute. Reuse the association and DNS ID, never extend end.
            if retry_at is not None and time.monotonic() >= retry_at:
                retry_at = None
                for key in list(pending.get_map().values()):
                    try:
                        key.fileobj.send(key.data[1])
                    except OSError:
                        # An answer to the first query can still arrive.
                        pass
            until = end if retry_at is None else retry_at
            for key, _ in pending.select(max(0, until - time.monotonic())):
                eid, q = key.data
                try:
                    a = key.fileobj.recv(4096)
                except OSError:
                    results.pop(eid, None)
                else:
                    results[eid] = (len(a) >= len(q) and a[:2] == q[:2] and bool(a[2] & 0x80)
                                    and a[4:6] == q[4:6] and a[12:len(q)].lower() == q[12:].lower())
                pending.unregister(key.fileobj)
    return results
