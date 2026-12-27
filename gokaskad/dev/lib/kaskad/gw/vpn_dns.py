"""Optional private TLS front ends for the gateway's existing, per-route dnsmasq instances.

Only the gateway's internal address. No public site routes or changes to the
VPN endpoint's DNS records. Clients need a separate bootstrap address and SNI.
"""
import http.client
import os
import socket
import ssl
import struct
import time

from .. import conflicts, paths, util
from ..errors import KaskadError, USAGE
from ..i18n import tr
from ..site import model as site
from . import addr, model
from . import sys as gsys

UNIT = "kaskad-gw-encrypted-dns.service"
BINARY = "/usr/bin/dnsdist"
# Per-backend sockets preserve gw_route, gw_rd, gw_rx and gw_aaaa. Never
# expose a choice of the direct upstream to a user of a pool-only route.
HTTPS, TLS = 443, 853
PORTS = (HTTPS, TLS)
CHECK_NAME = "health.kaskad.invalid"


def wanted(st):
    gw = st.get("gateway") if isinstance(st, dict) else None
    raw = gw.get("rules_doh") if isinstance(gw, dict) else None
    # Old versions persisted server_enabled=true on any guard toggle.
    return isinstance(raw, dict) and raw.get("vpn_tls") is True


def ready(st):
    if not model.enabled(st) or st.get("engine") != "nft" or not addr.rfc1918(addr.base(st)):
        return "gateway"
    info = site.active(st)
    if not info or info.get("staging") or site.peek(st).get("staging"):
        return "certificate"
    return ""


def prepare(st, runner):
    reason = ready(st)
    if reason:
        raise KaskadError(tr("rules.doh." + reason), code=USAGE)
    if not wanted(st):
        from . import dns
        ports = set(hidden_ports())
        ip = addr.dns_ip(st)
        # A wildcard listener would also accept DNAT for a failed/absent
        # frontend. Check all route variants before changing any rules.
        sockets = runner.run(["ss", "-Hltnup"])
        if not sockets.ok:
            raise KaskadError(tr("rules.doh.inspect"))
        for entry in conflicts.parse_ss(sockets.out):
            if (entry["proto"] == "tcp" and entry["port"] in ports
                    and (entry["addr"] == ip or dns._wildcard(entry["addr"]))):
                raise KaskadError(tr("rules.doh.busy", port=entry["port"]), code=USAGE)
    if not gsys.pkg_installed(runner, "dnsdist"):
        # Do not disable or modify an existing operator-managed dnsdist.
        if gsys.unit_active(runner, "dnsdist.service") or os.path.exists(paths.P(BINARY)):
            raise KaskadError(tr("rules.doh.conflict"))
        gsys.apt_install(runner, ["dnsdist"], mask=("dnsdist.service",))


def port(proto, backend):
    return backend + (20000 if proto == HTTPS else 10000)


def backends(six, ru, direct):
    from . import dns
    ports = [dns.PORT]
    if direct:
        ports.append(dns.PORT_DIRECT)
    if ru:
        ports.append(dns.PORT_RU)
    if six:
        ports.extend([dns.PORT6, dns.PORT_DIRECT6])
        if ru:
            ports.append(dns.PORT_RU6)
    return ports


def hidden_ports():
    return sorted(port(proto, backend) for proto in PORTS for backend in backends(True, True, True))


def conf(st, servers):
    ip = addr.dns_ip(st)
    lines = ["-- managed by K3", "setSecurityPollSuffix('')",
             "setACL({'%s'})" % addr.base(st),
             "setMaxTCPConnectionsPerClient(12)",
             "setMaxTCPConnectionDuration(30)",
             "local root = os.getenv('CREDENTIALS_DIRECTORY') .. '/'",
             "local cert, key = root .. 'cert.pem', root .. 'key.pem'"]
    for backend in servers:
        https, tls = (port(p, backend) for p in PORTS)
        # setUp: dnsmasq is local. Don't send artificial probes to the internet
        # or fail over from a blocked route to a different server.
        lines += ["addTLSLocal('%s:%d', cert, key)" % (ip, tls),
                  "addDOHLocal('%s:%d', cert, key, {'/dns-query'})" % (ip, https),
                  "newServer({address='%s:%d',pool='p%d'}):setUp()" % (ip, backend, backend),
                  "addAction(OrRule({DSTPortRule(%d),DSTPortRule(%d)}),PoolAction('p%d'))"
                  % (https, tls, backend)]
    return "\n".join(lines) + "\n"


def config_path():
    return os.path.join(paths.gw_dir(), "encrypted-dns.conf")


def unit_text(st):
    return "\n".join([
        "[Unit]", "Description=Kaskad 3: VPN-only DoH and DoT",
        "After=kaskad-net.service kaskad-dns.service", "",
        "[Service]", "Type=notify", "DynamicUser=yes", "NoNewPrivileges=yes",
        "PrivateTmp=yes", "PrivateDevices=yes", "ProtectHome=yes", "ProtectSystem=strict",
        "CapabilityBoundingSet=", "RestrictAddressFamilies=AF_INET AF_UNIX",
        "IPAddressDeny=any", "IPAddressAllow=%s" % addr.base(st),
        "LoadCredential=server.conf:%s" % config_path(),
        "LoadCredential=key.pem:%s" % site.privkey_path(),
        "LoadCredential=cert.pem:%s" % site.fullchain_path(),
        "ExecStartPre=%s --check-config -C %s" % (BINARY, "%d/server.conf"),
        "ExecStart=%s --supervised --disable-syslog -C %s" % (BINARY, "%d/server.conf"),
        "Restart=on-failure", "RestartSec=2", "TimeoutStartSec=12", "LimitNOFILE=16384",
        "", "[Install]", "WantedBy=multi-user.target", ""])


def remove(runner):
    if os.path.exists(gsys.unit_path(UNIT)):
        gsys.remove_unit(runner, UNIT)
    try:
        os.unlink(config_path())
    except FileNotFoundError:
        pass


def apply(st, runner, direct, six, ru):
    if not wanted(st) or ready(st):
        remove(runner)
        return
    text = conf(st, backends(six, ru, direct))
    changed = util.read_text(config_path()) != text
    if changed:
        util.atomic_write(config_path(), text)
    return gsys.ensure_unit(runner, UNIT, unit_text(st), restart=changed)


def _read(sock, size, deadline=None):
    buf = bytearray()
    while len(buf) < size:
        if deadline is not None:
            left = deadline - time.monotonic()
            if left <= 0:
                raise socket.timeout("DNS probe deadline")
            sock.settimeout(max(0.01, left))
        data = sock.recv(size - len(buf))
        if not data:
            raise ValueError("short DNS response")
        buf.extend(data)
    return bytes(buf)


def probe(ip, name, proto, backend, context=None, timeout=0.8):
    """Verify SNI, trust, protocol framing and the local-only answer, without public DNS."""
    labels = b"".join(bytes([len(s)]) + s.encode("ascii") for s in CHECK_NAME.split("."))
    question = labels + b"\0\0\1\0\1"
    query = os.urandom(2) + struct.pack("!5H", 256, 1, 0, 0, 0) + question
    deadline = time.monotonic() + max(0.05, float(timeout))
    try:
        ctx = context or ssl.create_default_context()
        if proto == HTTPS:
            ctx.set_alpn_protocols(["http/1.1"])
        with socket.create_connection((ip, port(proto, backend)), max(0.05, deadline - time.monotonic())) as conn:
            left = deadline - time.monotonic()
            if left <= 0:
                return False
            conn.settimeout(max(0.01, left))
            with ctx.wrap_socket(conn, server_hostname=name) as sock:
                left = deadline - time.monotonic()
                if left <= 0:
                    return False
                sock.settimeout(max(0.01, left))
                if proto == TLS:
                    sock.sendall(struct.pack("!H", len(query)) + query)
                    size = struct.unpack("!H", _read(sock, 2, deadline))[0]
                    if size < 12 or size > 4096:
                        return False
                    data = _read(sock, size, deadline)
                else:
                    headers = ("POST /dns-query HTTP/1.1\r\nHost: %s\r\n"
                               "Content-Type: application/dns-message\r\nAccept: application/dns-message\r\n"
                               "Content-Length: %d\r\nConnection: close\r\n\r\n" % (name, len(query)))
                    sock.sendall(headers.encode("ascii") + query)
                    with http.client.HTTPResponse(sock) as resp:
                        resp.begin()
                        if resp.status != 200 or resp.headers.get_content_type() != "application/dns-message":
                            return False
                        chunks = bytearray()
                        while len(chunks) < 4096:
                            left = deadline - time.monotonic()
                            if left <= 0:
                                return False
                            sock.settimeout(max(0.01, left))
                            part = resp.read1(min(4096 - len(chunks), 4096)) if hasattr(resp, "read1") else resp.read(4096 - len(chunks))
                            if not part:
                                break
                            chunks.extend(part)
                        data = bytes(chunks)
        return (len(data) >= 12 + len(question) + 16 and data[:2] == query[:2]
                and data[2] & 128 and not data[3] & 15 and data[4:8] == b"\0\1\0\1"
                and data[12:12 + len(question)] == question
                and data[12 + len(question):18 + len(question)] == b"\xc0\x0c\0\1\0\1"
                and data[22 + len(question):28 + len(question)] == b"\0\4" + socket.inet_aton(ip))
    except (OSError, ValueError, http.client.HTTPException):
        return False


def status(st):
    from . import dns
    name, ip = site.domain_of(st), addr.dns_ip(st)
    enabled = wanted(st)
    reason = ready(st)
    check = enabled and not reason and os.path.isfile(gsys.unit_path(UNIT))
    https = bool(check and probe(ip, name, HTTPS, dns.PORT))
    tls = bool(check and probe(ip, name, TLS, dns.PORT))
    return {"server_enabled": enabled, "vpn_only": True, "bootstrap_ip": ip,
            "server_error": reason or ("unavailable" if enabled and not (https and tls) else ""),
            "has_domain": bool(name), "domain": name, "doh_active": https, "dot_active": tls,
            "doh_url": "https://%s/dns-query" % name if https else "",
            "doh_display": "%s/dns-query" % name if https else "",
            "dot_url": "tls://%s:853" % name if tls else "",
            "dot_display": "%s:853" % name if tls else "",
            "ports": [p for p, ok in ((HTTPS, https), (TLS, tls)) if ok]}
