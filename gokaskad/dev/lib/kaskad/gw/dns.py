"""DNS of the gateway: ``kaskad-dns.service`` — dnsmasq on 10.77.0.1, port 5354 (spec §1.4).

    /etc/kaskad/gw/dnsmasq.conf (the ONLY config of this instance: ``--conf-file=``, the distribution's
    /etc/dnsmasq.conf and /etc/dnsmasq.d are not read):
        port=5354               dnsmasq's own port. The clients keep DNS 10.77.0.1 (port 53): the chain gw_dns
                                of table ip kaskad (nat prerouting, ``net.dns_dnat_rules``) sends every query of
                                a client (source in the base, udp and tcp) to 10.77.0.1:5354; conntrack gives
                                the answers port 53 back. So a foreign resolver on *:53 of the node — AdGuard
                                Home, Pi-hole, dnsmasq or unbound with their default configs (a TCP listener on
                                the wildcard takes 10.77.0.1:53 too), bind9 picking up kgw0's address at boot —
                                neither stops kaskad-dns (EADDRINUSE every 5 s for ever, as in 3.1.0) nor
                                answers the clients past the pool and without filter-AAAA
        bind-interfaces + listen-address=10.77.0.1   only the gateway's address on kgw0 (no 127.0.0.1, no
                                                     other address) — no clash with systemd-resolved
                                                     (127.0.0.53) or a foreign DNS
        no-resolv, no-hosts, cache-size=1000, domain-needed, bogus-priv
        filter-AAAA             no IPv6 answers (dnsmasq 2.89+): the gateway carries IPv4 only, a client with
                                IPv6 of its own (PPP, IKEv2, OpenConnect) would go round the tunnel. An older
                                dnsmasq goes without it (``status`` says so)
        server=127.0.0.1#10853  when the pool has exits (dns-in of kaskad-gw-xray -> 1.1.1.1:53 through the pool)
        neither                 no upstream at all: DNS fails closed (nothing goes out in clear)
    kaskad-dns has NO direct upstream any more (3.3.7.2, SEC-3371 Б-2 / REV-s1-kt1a-sec Д-1): one dnsmasq for every
    client of the kernel gave 1.1.1.1 to all of them as soon as one device could go directly — the names of the people
    «всё через выход» left the node past the exits whenever the pool was silent. The direct upstream lives in a second
    dnsmasq, kaskad-gw-dnsdirect.service (/etc/kaskad/gw/dnsmasq-direct.conf, port PORT_DIRECT), the same config with
        strict-order + server=127.0.0.1#10853 (with the pool) + the node's own resolvers (``system_servers``:
        «напрямую» = as the server itself; КТ3-2 — a node in Russia may not reach 1.1.1.1 at all) + 1.1.1.1 / 1.0.0.1
        as the reserve
    and only while some device may go out directly (``exits.direct_needed``: route «direct», its fail policy or its
    group's last step «direct»). Which client asks which dnsmasq — the chain gw_dns by the mark of the client in
    gw_route NOW (``net.dns_dnat_rules``): 0x201 (out directly at this moment) -> PORT_DIRECT, anything else (an exit,
    «по соединениям», block, no element) -> PORT. The mark 0x201 is drawn only for a device whose route lets it go out
    directly (the invariant of tests/gw/test_ru_invariant.py), so the names of the others never meet a direct upstream.
    The unit runs ``dnsmasq --conf-file=...`` as ``Type=forking`` with ``PIDFile=``: dnsmasq binds its sockets
    BEFORE it forks (bind-interfaces), so a port it cannot take fails ``systemctl start`` itself — ``apply``
    says why (who holds the port, the error line of dnsmasq) instead of «started» and a unit that restarts
    every 5 s (Type=simple of 3.1.0 reported success, the watchdog saw it «active» between two restarts). After
    kaskad-net.service (whose ExecStartPost creates kgw0 with 10.77.0.1), restarts on failure.

Nothing on the node itself asks 10.77.0.1:53: xray's DNS goes to 1.1.1.1/1.0.0.1 (gw/xray.py), the settings
of the devices only carry the address. A query of the node's own (``dig @10.77.0.1``) is not DNATed (prerouting
only) and reaches whatever listens on :53.

Update 3.1.0 -> this version: ``gw apply`` (install.sh runs it after an update) puts the chain gw_dns into the
table and rewrites the config and the unit (restart). If it did not run, the minute watchdog (``check``, called
by ``gw check --repair``) finds the config or the unit of 3.1.0 and moves dnsmasq to the port the table sends
the queries to.

The binary comes from the package ``dnsmasq-base`` (no packaged service at all). Deviation from the
spec wording "dnsmasq.service выключена и замаскирована": with dnsmasq-base there is no such service to
start; a dnsmasq.service that already exists (the owner's own) is NOT masked — it is not ours.

Wave 3 (rules «Россия напрямую», ``kaskad.rules.apply.dnsmasq_lines``): ``address=/<domain>/`` of the block group
(ads, Windows telemetry, torrents by their switch: NXDOMAIN for every client); while some client of the kernel
path is ru_direct — ``max-cache-ttl=600`` and one ``nftset=/<domain>/4#ip#kaskad#gw_force`` (always through the
exit) or ``.../gw_ru_dns`` (directly) line per domain. nftset needs dnsmasq built with it (``Compile time options:
... nftset``, Debian 12/13 and Ubuntu 24.04+ are): without it no nftset line is written (the config would not
pass ``--test``), the networks of Russia still go directly (gw_ru), ``status`` says so. What ``--version``
said is kept in /run/kaskad/gw/dnsmasq.json for readers that must not fork (the panel). dnsmasq fills the sets
when it answers a client — whatever port the query reached it on.

V6T (k3/handoff/SPEC-V6T-2026-11-02.md §6, Р-6): while IPv6 of the devices is on (``v6net.on``), two more —
kaskad-gw-dns6 (/etc/kaskad/gw/dnsmasq6.conf, port PORT6, the pool only, as kaskad-dns) and kaskad-gw-dnsdirect6
(dnsmasq-direct6.conf, PORT_DIRECT6, as kaskad-gw-dnsdirect) — the same configs WITHOUT filter-AAAA, their nftset lines
filling the sets of IPv6 too (``6#ip6#kaskad6#gw_ru_dns6``, ``…#gw_force6``). They run all the time IPv6 is on; the DNAT
of gw_aaaa to them is written only once both run (``active6``; ``v6net.dns_rules`` by ``gateway.v6.dns6``, V5); off —
both go (``apply``, ``remove``). The queries still come by IPv4 to the gateway's address (Р-9).

3.3.7.25 (B1-a, variant В of SPEC-stage1-exit-groups §5, Р-Г9): the DNS of «Россия напрямую» BY PERSON. kaskad-dns asks the
pool only, so with every foreign exit dead (or off) no name resolved — the Russian sites of the people whose Russian
traffic goes out from the node itself did not open by name either. A fifth dnsmasq, kaskad-gw-dnsru.service
(/etc/kaskad/gw/dnsmasq-ru.conf, PORT_RU), is the config of kaskad-dns (the pool only or nothing, the same block / nftset
lines, filter-AAAA) plus ``strict-order`` and ``server=/<the names of the list «напрямую»>/<direct upstream>`` (``ru_lines``:
the node's own resolvers, 1.1.1.1 / 1.0.0.1, the pool last) — a name of the list resolves directly from the node, every
other name exactly as kaskad-dns resolves it; ``server=/<«always through the exit» under a direct parent>/#`` keeps such a
name on the default (the pool). Only the people whose Russian traffic goes out from the node NOW ask it — the chain gw_dns
by source address (``net.dnsru_rules``): gw_rd («Россия напрямую»), or gw_rx with 0x201 (the Russian group at its last step
«напрямую»); never by domain for everyone (variant Б, REV-s1-kt1a-sec С-1). The DNAT to it passes the gate gw_dnsru of the
table, filled (port 53) only while it runs NOW (``live_ru``): a dnsru that is down never takes their DNS away — they ask
kaskad-dns as before. It exists only while ``ru_wanted`` (some device of the kernel applies «Россия напрямую» and the lists
have names «напрямую»), by the settings, never by the exits; otherwise no unit, config, set or rule at all. With IPv6 of the
devices on, its twin without filter-AAAA, kaskad-gw-dnsru6 (dnsmasq-ru6.conf, PORT_RU6), serves the devices of gw_aaaa
(``v6net.dns_rules``) and joins ``live6`` / ``active6`` while its config exists.
"""

import ipaddress
import json
import os
import re

from .. import conflicts, paths, snapshot, util
from ..errors import KaskadError
from ..i18n import tr
from ..rules import apply as rules_apply
from . import addr
from . import sys as gsys

UNIT = "kaskad-dns.service"
PACKAGE = "dnsmasq-base"
DNSMASQ_FALLBACK = "/usr/sbin/dnsmasq"
DIRECT_SERVERS = ("1.1.1.1", "1.0.0.1")        # the reserve of kaskad-gw-dnsdirect, after the node's own resolvers
# КТ3-2 (T-KT3): where the node's own resolvers are named. systemd-resolved's list of the real upstreams first:
# /etc/resolv.conf of such a node names only its stub 127.0.0.53 — a loop through the node's own resolver (never taken)
RESOLV_FILES = ("/run/systemd/resolve/resolv.conf", "/etc/resolv.conf")
SYSTEM_MAX = 3                                    # dnsmasq tries them in order (strict-order): a few are enough
POOL_SERVER = "127.0.0.1#10853"           # = xray.DNS_PORT (F1: 5353 is mDNS; a test keeps them equal)
POOL_SERVER2 = "127.0.0.1#10855"          # = xray.DNS_PORT2 (secondary pool upstream -> 1.0.0.1:53)
POOL_SERVERS = (POOL_SERVER, POOL_SERVER2)
CACHE_SIZE = 4096
FORWARD_MAX = 1024
FILTER_AAAA_SINCE = (2, 89)
NFTSET_SINCE = (2, 87)
PORT = 5354                         # dnsmasq's own port: the clients' 10.77.0.1:53 is DNATed here (gw_dns)
# 3.3.7.2 (SEC-3371 Б-2): the dnsmasq with the direct upstream — only for the clients whose mark is 0x201 now (gw_dns).
# Not 5355 (LLMNR of systemd-resolved listens on the wildcard there), not 5353 (mDNS)
UNIT_DIRECT = "kaskad-gw-dnsdirect.service"
PORT_DIRECT = 5364
PID_FILE_DIRECT = "/run/kaskad-gw-dnsdirect.pid"
CLIENT_PORT = 53                    # what the clients ask
PID_FILE = "/run/kaskad-dns.pid"
# V6T (SPEC-V6T §6, Р-6): two more dnsmasq WITHOUT filter-AAAA, all the time while IPv6 of the devices is on — the
# devices of gw_aaaa (an open path of IPv6) ask them (``v6net.dns_rules``: 5384 for 0x201, else 5374), everyone else
# keeps the two above. The names and ports are those of v6net (DNS6_UNITS, DNS6_PORT*; a test keeps them equal)
UNIT6 = "kaskad-gw-dns6.service"
PORT6 = 5374
PID_FILE6 = "/run/kaskad-gw-dns6.pid"
UNIT_DIRECT6 = "kaskad-gw-dnsdirect6.service"
PORT_DIRECT6 = 5384
PID_FILE_DIRECT6 = "/run/kaskad-gw-dnsdirect6.pid"
# 3.3.7.25 (B1-a): the dnsmasq of «Россия напрямую» by person — its twin without filter-AAAA for gw_aaaa (v6net.DNS6_PORT_RU,
# DNS6_UNITS; a test keeps them equal). Not 5404 (corosync), next to the others
UNIT_RU = "kaskad-gw-dnsru.service"
PORT_RU = 5394
PID_FILE_RU = "/run/kaskad-gw-dnsru.pid"
UNIT_RU6 = "kaskad-gw-dnsru6.service"
PORT_RU6 = 5395
PID_FILE_RU6 = "/run/kaskad-gw-dnsru6.pid"
# T-25 P1-1: the keys of the watchdog's repair lines (netcheck ``_Stamps``: one line per key per LOG_EVERY) — one per
# problem, so a repair of one never silences another: 3.1.0 moved to PORT, kaskad-gw-dnsru written again, the twins
# of V6T written again (kaskad-gw-dnsru6 alone — its own)
LOG_STALE = "gw_dns"
LOG_RU = "gw_dns_ru"
LOG_6 = "gw_dns6"
LOG_RU6 = "gw_dns_ru6"
# T-25 U-1: the units a new version adds — written by the watchdog's first run after the update (it may run before the
# update's ``gw apply``) as part of the planned work of the update (netcheck: «NET после обновления…»), not as a repair
UPDATE_KINDS = (LOG_RU, LOG_RU6)
RU_LINE_MAX = 800                   # chars of one ``server=/…/`` line: dnsmasq reads a line into a 1025-byte buffer
JOURNAL_LINES = 30
_DNSMASQ_ERROR = re.compile(r"(?:^|\s)dnsmasq(?:\[\d+\])?: .*(?:fail|error|cannot|unable|bad|unknown|denied|in use)",
                            re.I)


def conf_path():
    return os.path.join(paths.gw_dir(), "dnsmasq.conf")


def conf_path6(direct=False):
    """The config of kaskad-gw-dns6 (``direct``: kaskad-gw-dnsdirect6)."""
    return os.path.join(paths.gw_dir(), "dnsmasq-direct6.conf" if direct else "dnsmasq6.conf")


def conf_path_ru(aaaa=False):
    """The config of kaskad-gw-dnsru (``aaaa``: kaskad-gw-dnsru6)."""
    return os.path.join(paths.gw_dir(), "dnsmasq-ru6.conf" if aaaa else "dnsmasq-ru.conf")


def _inst(direct=False, aaaa=False, ru=False):
    """(unit, port, pid file, config) of one of the six dnsmasq (``ru``: kaskad-gw-dnsru / kaskad-gw-dnsru6)."""
    if ru:
        return (UNIT_RU6, PORT_RU6, PID_FILE_RU6, conf_path_ru(True)) if aaaa else \
            (UNIT_RU, PORT_RU, PID_FILE_RU, conf_path_ru(False))
    if aaaa:
        return (UNIT_DIRECT6, PORT_DIRECT6, PID_FILE_DIRECT6, conf_path6(True)) if direct else \
            (UNIT6, PORT6, PID_FILE6, conf_path6(False))
    return (UNIT_DIRECT, PORT_DIRECT, PID_FILE_DIRECT, conf_path_direct()) if direct else \
        (UNIT, PORT, PID_FILE, conf_path())


def conf_path_direct():
    return os.path.join(paths.gw_dir(), "dnsmasq-direct.conf")


def features_path():
    return os.path.join(paths.gw_run_dir(), "dnsmasq.json")


def binary(runner):
    return runner.which("dnsmasq")


def version(runner, dnsmasq=None):
    """(major, minor) of dnsmasq (``dnsmasq --version``), None if unknown."""
    return features(runner, dnsmasq)["version"]


def features(runner, dnsmasq=None):
    """{"version": (major, minor) or None, "nftset": True | False | None} from ``dnsmasq --version`` — nftset
    from its «Compile time options» line (``nftset`` / ``no-nftset``; None when the line is missing)."""
    dnsmasq = dnsmasq or binary(runner)
    if not dnsmasq:
        return {"version": None, "nftset": None}
    res = runner.run([dnsmasq, "--version"])
    text = (res.out or "") + (res.err or "")
    m = re.search(r"version (\d+)\.(\d+)", text)
    ver = (int(m.group(1)), int(m.group(2))) if m else None
    opts = re.search(r"Compile time options:(.*)", text)
    nftset = None
    if opts:
        words = opts.group(1).split()
        nftset = "nftset" in words and "no-nftset" not in words
        if nftset and ver is not None and ver < NFTSET_SINCE:
            nftset = False
    return {"version": ver, "nftset": nftset}


def saved_features():
    """What the last apply learned from ``dnsmasq --version`` ({"version": "2.90", "nftset": bool|None}) — read
    without a fork (the panel); {} before the first apply."""
    doc = snapshot.read_json(features_path(), {})
    return doc if isinstance(doc, dict) else {}


def _save_features(feats):
    ver = feats.get("version")
    doc = {"version": ".".join(str(x) for x in ver) if ver else None, "nftset": feats.get("nftset"),
           "at": util.now_iso()}
    try:
        util.atomic_write(features_path(), json.dumps(doc, sort_keys=True) + "\n", 0o600)
    except OSError:
        pass


def filter_aaaa_ok(ver):
    return ver is not None and tuple(ver) >= FILTER_AAAA_SINCE


# The header of the config and the Description of the unit stay as they are in every language: they are files on disk,
# compared byte for byte (``apply`` rewrites a changed config and restarts dnsmasq; ``stale`` takes a unit other in its
# hard lines for one of 3.1.0) — the language of one request must not rewrite them. The Description is plain English
# (3.3.2 №3: ``journalctl`` of an English server showed it in Russian).
HEADER = ("# Kaskad 3: DNS шлюза (kaskad-dns.service). Файл пишет kaskadctl, правки руками затрутся.\n"  # i18n: skip — config file on disk, compared byte for byte
          "# Клиенты спрашивают адрес шлюза, порт 53: nftables (цепочка gw_dns) переводит запросы на порт %d."  # i18n: skip — config file on disk
          % PORT)


_ZONE_RE = re.compile(r"[A-Za-z0-9._-]+")


def _system_ok(ip, st):
    """A resolver of the node that may be the direct upstream: not the loopback (the stub of systemd-resolved, a
    local dnsmasq — a loop), not a multicast or reserved address, not an address of the gateway's own nets (10.77.0.1
    is this very dnsmasq). IPv6 only global (so no fe80:: — that one would need the interface); its zone («%eth0»)
    only of ``[A-Za-z0-9._-]`` — anything else (``%x@eth0``: «@eth0» is a word of dnsmasq) and the address is dropped
    (REV-3372-2 П-2). IPv4 link-local (169.254.x.x) is kept: a cloud resolver such as 169.254.169.254 / .253 is
    reached by the plain route, no interface needed (REV-3372-2 П-3)."""
    if ip.is_loopback or ip.is_multicast or ip.is_unspecified or ip.is_reserved:
        return False
    if ip.version == 6:
        zone = getattr(ip, "scope_id", None)              # Python 3.9+; 3.8 does not read «%…» at all
        if zone is not None and not _ZONE_RE.fullmatch(zone):
            return False
        return ip.is_global
    try:
        return not addr.in_base(st, str(ip))
    except (KaskadError, ValueError):
        return True


def system_servers(st=None):
    """КТ3-2: the node's own upstream resolvers (``RESOLV_FILES`` — the first file that names a usable one), at most
    ``SYSTEM_MAX``, as dnsmasq ``server=`` values (``ipaddress`` reads them: ASCII digits only, nothing else reaches
    the config). [] — none (then the reserve 1.1.1.1 / 1.0.0.1 alone)."""
    for path in RESOLV_FILES:
        found = []
        for ln in (util.read_text(paths.P(path)) or "").split("\n"):
            f = ln.split("#", 1)[0].split(";", 1)[0].split()
            if len(f) != 2 or f[0] != "nameserver":
                continue
            try:
                ip = ipaddress.ip_address(f[1])
            except ValueError:
                continue
            if _system_ok(ip, st) and str(ip) not in found:
                found.append(str(ip))
        if found:
            return found[:SYSTEM_MAX]
    return []


def direct_servers(st=None):
    """The direct upstream of kaskad-gw-dnsdirect in order: the node's own resolvers, then the reserve."""
    out = system_servers(st)
    return out + [s for s in DIRECT_SERVERS if s not in out]


# REV-3372 П-3: the config of kaskad-gw-dnsdirect names its own service and port (not «kaskad-dns … 5354»)
HEADER_DIRECT = ("# Kaskad 3: DNS шлюза для устройств «напрямую» (kaskad-gw-dnsdirect.service). Файл пишет kaskadctl, правки руками затрутся.\n"  # i18n: skip — config file on disk, compared byte for byte
                 "# nftables (цепочка gw_dns) переводит сюда, на порт %d, запросы устройств, которые сейчас идут напрямую."  # i18n: skip — config file on disk
                 % PORT_DIRECT)
HEADER6 = ("# Kaskad 3: DNS шлюза с ответами IPv6 (kaskad-gw-dns6.service). Файл пишет kaskadctl, правки руками затрутся.\n"  # i18n: skip — config file on disk, compared byte for byte
           "# nftables (цепочка gw_dns) переводит сюда, на порт %d, запросы устройств с открытым путём IPv6 (набор gw_aaaa)."  # i18n: skip — config file on disk
           % PORT6)
HEADER_DIRECT6 = ("# Kaskad 3: DNS шлюза с ответами IPv6 для устройств «напрямую» (kaskad-gw-dnsdirect6.service). Файл пишет kaskadctl, правки руками затрутся.\n"  # i18n: skip — config file on disk, compared byte for byte
                  "# nftables (цепочка gw_dns) переводит сюда, на порт %d, запросы устройств с открытым путём IPv6, которые сейчас идут напрямую."  # i18n: skip — config file on disk
                  % PORT_DIRECT6)
HEADER_RU = ("# Kaskad 3: DNS шлюза для устройств «Россия напрямую» (kaskad-gw-dnsru.service). Файл пишет kaskadctl, правки руками затрутся.\n"  # i18n: skip — config file on disk, compared byte for byte
             "# nftables (цепочка gw_dns) переводит сюда, на порт %d, запросы устройств, чьи российские сайты идут напрямую: "  # i18n: skip — config file on disk
             "домены списка «напрямую» — напрямую с сервера, остальные — как в kaskad-dns."  # i18n: skip — config file on disk
             % PORT_RU)
HEADER_RU6 = ("# Kaskad 3: DNS шлюза с ответами IPv6 для устройств «Россия напрямую» (kaskad-gw-dnsru6.service). Файл пишет kaskadctl, правки руками затрутся.\n"  # i18n: skip — config file on disk, compared byte for byte
              "# nftables (цепочка gw_dns) переводит сюда, на порт %d, запросы устройств с открытым путём IPv6, чьи российские сайты идут напрямую."  # i18n: skip — config file on disk
              % PORT_RU6)
_HEADERS = {PORT_DIRECT: HEADER_DIRECT, PORT6: HEADER6, PORT_DIRECT6: HEADER_DIRECT6, PORT_RU: HEADER_RU,
            PORT_RU6: HEADER_RU6}


def conf_text(st, via_pool, direct=None, filter_aaaa=True, rules=None, port=PORT, pid=PID_FILE, split=None):
    """``via_pool`` — the pool has exits (xray's dns-in); ``direct`` — the direct upstream in this config (since
    3.3.7.2 only the config of kaskad-gw-dnsdirect: ``port``/``pid`` of it; None: as before item 8 — direct only
    without a pool); ``rules`` — the lines of the rules «Россия напрямую» (``kaskad.rules.apply.dnsmasq_lines``);
    ``split`` — the ``server=/…/`` lines of kaskad-gw-dnsru (``ru_lines``, 3.3.7.25): their order is the order of the
    upstreams of a name, so ``strict-order``."""
    if direct is None:
        direct = not via_pool
    lines = _HEADERS.get(port, HEADER).split("\n") + [
        "port=%d" % port,
        "bind-interfaces",
        "listen-address=%s" % addr.dns_ip(st),
        "no-resolv",
        "no-hosts",
        "domain-needed",
        "bogus-priv",
        "cache-size=%d" % CACHE_SIZE,
        "dns-forward-max=%d" % FORWARD_MAX,
        "pid-file=%s" % pid]
    from . import vpn_dns
    if vpn_dns.wanted(st):
        lines.append("host-record=%s,%s" % (vpn_dns.CHECK_NAME, addr.dns_ip(st)))
    if filter_aaaa:
        lines.append("filter-AAAA")
    if (via_pool and direct) or split:
        lines.append("strict-order")
    if via_pool:
        lines.extend("server=%s" % s for s in POOL_SERVERS)
    if direct:
        lines.extend("server=%s" % s for s in direct_servers(st))
    if not via_pool and not direct:
        lines.append("# нет выходов в пуле и маршрутов «напрямую»: верхнего DNS нет, запросы не уходят")  # i18n: skip — config file on disk
    lines.extend(split or [])
    lines.extend(rules or [])
    return "\n".join(lines) + "\n"


def unit_text(dnsmasq, direct=False, aaaa=False, ru=False):
    """The unit of kaskad-dns, or (``direct``) of kaskad-gw-dnsdirect — the dnsmasq with the direct upstream; ``aaaa``
    — of their twins without filter-AAAA (V6T): kaskad-gw-dns6, kaskad-gw-dnsdirect6; ``ru`` — kaskad-gw-dnsru (``aaaa``:
    kaskad-gw-dnsru6), 3.3.7.25."""
    _, port, pid, conf = _inst(direct, aaaa, ru)
    if ru:
        desc = ("Kaskad 3: gateway DNS with IPv6 answers for the devices with Russian sites direct (dnsmasq on the "
                "gateway address, port %d)" % port) if aaaa else \
            "Kaskad 3: gateway DNS for the devices with Russian sites direct (dnsmasq on the gateway address, port %d)" \
            % port
    elif aaaa:
        desc = ("Kaskad 3: gateway DNS with IPv6 answers for the devices going out directly (dnsmasq on the gateway "
                "address, port %d)" % port) if direct else \
            "Kaskad 3: gateway DNS with IPv6 answers (dnsmasq on the gateway address, port %d)" % port
    else:
        desc = ("Kaskad 3: gateway DNS for the devices going out directly (dnsmasq on the gateway address, port %d)"
                % PORT_DIRECT) if direct else "Kaskad 3: gateway DNS (dnsmasq on the gateway address, port %d)" % PORT
    return "\n".join([
        "[Unit]",
        "Description=%s" % desc,
        "After=network.target kaskad-net.service",
        "",
        "[Service]",
        "Type=forking",
        "PIDFile=%s" % pid,
        "ExecStart=%s --conf-file=%s" % (dnsmasq, conf),
        "ExecReload=/bin/kill -HUP $MAINPID",
        "Restart=on-failure",
        "RestartSec=5",
        "",
        "[Install]",
        "WantedBy=multi-user.target",
        "",
    ])


def ensure_installed(runner):
    """dnsmasq-base if there is no dnsmasq binary (apt under policy-rc.d). Returns installed packages."""
    if binary(runner):
        return []
    return gsys.apt_install(runner, [PACKAGE])


def _write_conf(runner, dnsmasq, text, path=None):
    """The config through ``dnsmasq --test`` (a temp file, then rename). Raises KaskadError if refused."""
    path = path or conf_path()
    tmp = path + ".new"
    util.atomic_write(tmp, text, 0o644)
    res = runner.run([dnsmasq, "--test", "--conf-file=%s" % tmp])
    if not res.ok:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise KaskadError(tr("gw_dns.conf_refused", error=(res.err or res.out).strip()[:200]))
    os.rename(tmp, path)


def _start(runner, dnsmasq, restart, direct=False, aaaa=False, ru=False):
    """ensure_unit; a unit that does not start -> KaskadError saying why (``why_down``)."""
    unit = _inst(direct, aaaa, ru)[0]
    try:
        return gsys.ensure_unit(runner, unit, unit_text(dnsmasq, direct, aaaa, ru), restart=restart)
    except KaskadError as e:
        why = why_down(runner, direct=direct, aaaa=aaaa, ru=ru)
        raise KaskadError(tr("gw_dns.not_started_ru" if ru else "gw_dns.not_started", unit=unit, why=why or str(e)))


def text_of(st, via_pool, direct=None, filter_aaaa=True, nftset=True):
    """(the text of the config of kaskad-dns ``apply`` writes, the lines of the rules in it) — one composition for
    ``apply`` and for the invariant of «Россия напрямую» (tests/gw/test_ru_invariant.py reads what goes on the disk,
    REV-s1-kt1a-sec С-4). ``direct`` (some device may go out directly) does not reach this config since 3.3.7.2: the
    pool only, or nothing — ``direct_text_of`` is the config of kaskad-gw-dnsdirect."""
    rl = rules_apply.dnsmasq_lines(st, nftset=nftset)
    return conf_text(st, via_pool, False, filter_aaaa, rl), rl


def direct_text_of(st, via_pool, filter_aaaa=True, nftset=True):
    """The config of kaskad-gw-dnsdirect (3.3.7.2): the same rules, its port and pid, the pool first (strict-order)
    then the node's own resolvers and the reserve 1.1.1.1 / 1.0.0.1 (``direct_servers``, КТ3-2) — for the clients
    gw_dns sends there (mark 0x201: out directly now)."""
    rl = rules_apply.dnsmasq_lines(st, nftset=nftset)
    return conf_text(st, via_pool, True, filter_aaaa, rl, port=PORT_DIRECT, pid=PID_FILE_DIRECT)


def text_of6(st, via_pool, direct=False, nftset=True):
    """V6T: the config of kaskad-gw-dns6 (the pool only, as kaskad-dns) or — ``direct`` — of kaskad-gw-dnsdirect6 (as
    kaskad-gw-dnsdirect): no filter-AAAA, the nftset lines fill the sets of IPv6 too (``dnsmasq_lines(aaaa=True)``)."""
    rl = rules_apply.dnsmasq_lines(st, nftset=nftset, aaaa=True)
    _, port, pid, _ = _inst(direct, True)
    return conf_text(st, via_pool, bool(direct), False, rl, port=port, pid=pid)


# ── 3.3.7.25 (B1-a): kaskad-gw-dnsru — the names of the list «напрямую» directly, by person ──────────

def ru_wanted(st):
    """kaskad-gw-dnsru is needed: some active device of the kernel or Xray client path applies «Россия напрямую» (the
    lists, the consent — ``rules.apply.dnsru_clients``) and the lists have names «напрямую». By the settings, never by
    the state of the exits (as kaskad-gw-dnsdirect)."""
    if not rules_apply.dnsru_clients(st):
        return False
    g = rules_apply.groups(st)
    return bool(g and g.get("direct"))


def _has_parent(name, names):
    """A proper parent of ``name`` is in ``names`` (``a.b.c`` -> ``b.c``, ``c``)."""
    parts = name.split(".")
    return any(".".join(parts[i:]) in names for i in range(1, len(parts)))


def _chunks(names, room):
    """``names`` in groups whose ``/``-joined text stays within ``room`` chars (one name per group at least)."""
    out, cur, size = [], [], 0
    for n in names:
        if cur and size + len(n) + 1 > room:
            out.append(cur)
            cur, size = [], 0
        cur.append(n)
        size += len(n) + 1
    if cur:
        out.append(cur)
    return out


def ru_lines(st, via_pool, g=None):
    """The ``server=/…/`` lines of kaskad-gw-dnsru: every name of the list «напрямую» (``rules.apply.groups``: minimal,
    never under a name of the block or of «всегда через выход») to the direct upstream — the node's own resolvers and the
    reserve (``direct_servers``, as kaskad-gw-dnsdirect), then the pool (``via_pool``) as the last resort; a name of
    «всегда через выход» whose parent is «напрямую» to ``#`` (the default servers: the pool, or none — as kaskad-dns).
    dnsmasq takes the longest match: a blocked name under a direct one (``address=/…/``) stays blocked. Lines of at most
    RU_LINE_MAX chars, the upstreams of a group in their order (``strict-order``). [] — no names «напрямую»."""
    g = rules_apply.groups(st) if g is None else g
    direct = list((g or {}).get("direct") or [])
    if not direct:
        return []
    ups = direct_servers(st) + (list(POOL_SERVERS) if via_pool else [])
    dset = set(direct)
    force = [n for n in (g.get("force") or []) if _has_parent(n, dset)]
    room = RU_LINE_MAX - len("server=//") - max(len(u) for u in ups + ["#"])
    out = ["# Kaskad: домены «напрямую» %d — напрямую с сервера, остальные — как в kaskad-dns" % len(direct)]  # i18n: skip — dnsmasq.conf
    for chunk in _chunks(direct, room):
        out.extend("server=/%s/%s" % ("/".join(chunk), u) for u in ups)
    for chunk in _chunks(force, room):
        out.append("server=/%s/#" % "/".join(chunk))
    return out


def ru_text_of(st, via_pool, filter_aaaa=True, nftset=True, aaaa=False):
    """The config of kaskad-gw-dnsru (``aaaa``: of its twin kaskad-gw-dnsru6 — no filter-AAAA, the nftset lines fill the
    sets of IPv6 too): that of kaskad-dns (the pool only or nothing, the same rule lines) plus ``ru_lines``."""
    rl = rules_apply.dnsmasq_lines(st, nftset=nftset, aaaa=aaaa)
    _, port, pid, _ = _inst(False, aaaa, True)
    return conf_text(st, via_pool, False, bool(filter_aaaa) and not aaaa, rl, port=port, pid=pid,
                     split=ru_lines(st, via_pool))


def _runs(pid, conf):
    """The dnsmasq of ``conf`` runs NOW — by its pid file and /proc, no command. systemd removes a PIDFile= of a unit that
    stopped; a pid of a process that is gone or of another program (its command line has not our config) — not running."""
    try:
        with open(paths.P(pid), "r", encoding="ascii", errors="replace") as f:
            n = int(f.read(32).strip())
        if n <= 1:
            return False
        with open(paths.P("/proc/%d/cmdline" % n), "rb") as f:
            args = f.read(65536).split(b"\0")
    except (OSError, ValueError):
        return False
    return ("--conf-file=%s" % conf).encode("utf-8") in args


def live_ru(six=False):
    """The gate of gw_dns (``net.plan`` -> gw_dnsru): kaskad-gw-dnsru runs NOW, and — ``six``: the DNAT of gw_aaaa is in the
    table (``v6net.dns_rules``: IPv6 of the devices on, ``dns6``) — its twin kaskad-gw-dnsru6 too. Asked on every round of
    the collector — no command. False: the people of «Россия напрямую» ask kaskad-dns / kaskad-gw-dns6 as before — never a
    port nobody listens on (a dnsru that failed, crashed, or is not started yet)."""
    for aaaa in ((False, True) if six else (False,)):
        _, _, pid, conf = _inst(False, aaaa, True)
        if not _runs(pid, conf):
            return False
    return True


def ru_ports(wanted, v6):
    """The own ports closed to the devices past port 53 (gw_pre, ``net.rules``) for kaskad-gw-dnsru: 5394 while it is
    wanted, 5395 (its twin) while wanted with IPv6 of the devices on (``v6``) — and each while its unit is on disk even
    when not wanted (REV-25 Z2: an apply that stopped before ``dns.apply``, the watchdog's minute): a device out of
    «Россия напрямую» never asks it directly. Nobody wanted and no unit — [] (the table of 3.3.7.24)."""
    out = []
    if wanted or os.path.exists(gsys.unit_path(UNIT_RU)):
        out.append(PORT_RU)
    if (wanted and v6) or os.path.exists(gsys.unit_path(UNIT_RU6)):
        out.append(PORT_RU6)
    return out


def _remove_ru(runner, aaaa=False):
    """kaskad-gw-dnsru (``aaaa``: kaskad-gw-dnsru6) away: its unit and config. True if there was one."""
    unit, _, _, path = _inst(False, aaaa, True)
    had = os.path.exists(gsys.unit_path(unit)) or os.path.exists(path)
    if os.path.exists(gsys.unit_path(unit)):
        gsys.remove_unit(runner, unit)
    try:
        os.unlink(path)
    except OSError:
        pass
    return had


def _apply_ru(st, runner, dnsmasq, via_pool, nftset, fa=True, aaaa=False):
    """Write and start kaskad-gw-dnsru (``aaaa``: its twin). A failure is said in "error" (logged), never raised: the
    gate (``live_ru``) keeps its people on kaskad-dns. -> {"changed", "port", "started"?, "restarted"?, "error"?}."""
    _, port, _, path = _inst(False, aaaa, True)
    text = ru_text_of(st, via_pool, fa, nftset, aaaa)
    changed = util.read_text(path) != text
    out = {"changed": changed, "port": port}
    try:
        if changed:
            _write_conf(runner, dnsmasq, text, path)
        r = _start(runner, dnsmasq, changed, aaaa=aaaa, ru=True)
        out.update(started=r["started"], restarted=r["restarted"])
    except KaskadError as e:
        out["error"] = str(e)
        util.log_action("GW DNS: %s" % str(e)[:300])
    return out


def _on6(st):
    from . import v6net
    return v6net.on(st)


def _apply6(st, runner, dnsmasq, via_pool, nftset, ru=False):
    """Both dnsmasq without filter-AAAA, all the time while IPv6 of the devices is on (Р-6: the DNAT of gw_aaaa leads
    to them only after both run — V5 sets ``dns6`` after ``active6``). A failure is said in "error" and the IPv4 DNS
    stays as it is. ``ru`` (3.3.7.25, ``ru_wanted``): kaskad-gw-dnsru6 too, after them — its failure is "ru" {"error"},
    never "error" (V5 does not fail for it: ``live_ru`` keeps its people on kaskad-gw-dns6); else it goes.
    -> {"changed", "ports", "error"?, "ru"?}."""
    out = {"changed": False, "ports": [PORT6, PORT_DIRECT6]}
    for direct in (False, True):
        text = text_of6(st, via_pool, direct, nftset)
        path = _inst(direct, True)[3]
        changed = util.read_text(path) != text
        try:
            if changed:
                _write_conf(runner, dnsmasq, text, path)
            _start(runner, dnsmasq, changed, direct=direct, aaaa=True)
        except KaskadError as e:
            out["error"] = str(e)
            util.log_action("GW DNS: %s" % str(e)[:300])
            return out
        out["changed"] = out["changed"] or changed
    if ru:
        out["ru"] = _apply_ru(st, runner, dnsmasq, via_pool, nftset, aaaa=True)
        out["ports"].append(PORT_RU6)
        out["changed"] = out["changed"] or out["ru"]["changed"]
    elif _remove_ru(runner, aaaa=True):
        out["changed"] = True
    return out


def _remove6(runner):
    """IPv6 of the devices off: the dnsmasq without filter-AAAA away (units and configs; kaskad-gw-dnsru6 too). True if
    there was one."""
    had = _remove_ru(runner, aaaa=True)
    for direct in (False, True):
        unit, _, _, path = _inst(direct, True)
        if os.path.exists(gsys.unit_path(unit)):
            gsys.remove_unit(runner, unit)
            had = True
        try:
            os.unlink(path)
            had = True
        except OSError:
            pass
    return had


def live6():
    """Both dnsmasq without filter-AAAA run NOW — by their pid files and /proc, no command: ``v6net.plan6`` asks it on
    every round of the collector and leaves gw_aaaa empty while one of them does not run, so the DNAT of gw_dns never
    sends a query to a port nobody listens on (REV-3317-V6T-V4 З-4: stopped, failed, removed after a short «off» or a
    refused ``_apply6`` — the devices ask kaskad-dns / kaskad-gw-dnsdirect as before, with filter-AAAA; their IPv4 DNS
    is never lost). systemd removes a PIDFile= of a unit that stopped; a pid of a process that is gone or of another
    program (its command line has not our config) — not running."""
    for direct in (False, True):
        _, _, pid, conf = _inst(direct, True)
        if not _runs(pid, conf):
            return False
    return True


def _restore6(st, runner):
    """The two dnsmasq of AAAA written and started again from the state (the watchdog: IPv6 of the devices on and a
    unit of them gone — a short «off» of ``avail`` took them away, REV-3317-V6T-V4 З-4) with the upstream kaskad-dns
    has now (the pool or none); kaskad-gw-dnsru6 too while ``ru_wanted``. -> the result of ``_apply6`` ({"error"} — not
    restored)."""
    dnsmasq = binary(runner)
    if not dnsmasq:
        return {"error": tr("gw_dns.no_dnsmasq_short", package=PACKAGE)}
    nftset = saved_features().get("nftset")
    if nftset is None:
        nftset = features(runner, dnsmasq)["nftset"]
    via = ("server=%s" % POOL_SERVER) in (util.read_text(conf_path()) or "").splitlines()
    return _apply6(st, runner, dnsmasq, via, bool(nftset), ru=ru_wanted(st))


def _restore_ru(st, runner):
    """kaskad-gw-dnsru written and started again from the state (the watchdog, REV-25 P1: wanted and its unit gone) with
    what kaskad-dns has now: the pool or none, filter-AAAA or not. -> the result of ``_apply_ru`` ({"error"} — not
    restored; never raises)."""
    dnsmasq = binary(runner)
    if not dnsmasq:
        return {"error": tr("gw_dns.no_dnsmasq_short", package=PACKAGE)}
    nftset = saved_features().get("nftset")
    if nftset is None:
        nftset = features(runner, dnsmasq)["nftset"]
    main = (util.read_text(conf_path()) or "").splitlines()
    return _apply_ru(st, runner, dnsmasq, ("server=%s" % POOL_SERVER) in main, bool(nftset), "filter-AAAA" in main)


def active6(runner):
    """Both dnsmasq without filter-AAAA run (V5: only then ``dns6`` — the DNAT of gw_aaaa, Зм-8)."""
    return all(gsys.unit_active(runner, _inst(d, True)[0]) for d in (False, True))


def apply(st, runner, via_pool, direct=None):
    """Write the config (``dnsmasq --test`` first) and the unit; restart when something changed (SIGHUP does not
    re-read nftset lines). Returns {"changed", "started", "restarted", "filter_aaaa", "servers", "nftset",
    "rules", "port"} (``rules`` — how many lines the rules added). A dnsmasq that cannot start (its port is
    taken) raises KaskadError naming the reason."""
    dnsmasq = binary(runner)
    if not dnsmasq:
        raise KaskadError(tr("gw_dns.no_dnsmasq", package=PACKAGE))
    feats = features(runner, dnsmasq)
    _save_features(feats)
    fa = filter_aaaa_ok(feats["version"])
    if direct is None:
        direct = not via_pool
    ru = ru_wanted(st)
    # 3.3.7.25: no device of «Россия напрямую» any more — kaskad-gw-dnsru (and its twin) go FIRST, before anything here
    # may raise: its port is closed to the devices (gw_pre) only while it is wanted
    gone_ru = False if ru else (_remove_ru(runner) | _remove_ru(runner, aaaa=True))
    text, rl = text_of(st, via_pool, direct, fa, bool(feats["nftset"]))
    changed = util.read_text(conf_path()) != text
    if changed:
        _write_conf(runner, dnsmasq, text)
    r = _start(runner, dnsmasq, changed)
    out = {"changed": changed or gone_ru, "started": r["started"], "restarted": r["restarted"], "filter_aaaa": fa,
           "servers": _servers(text), "direct_servers": [],
           "nftset": feats["nftset"], "rules": len([ln for ln in rl if not ln.startswith("#")]), "port": PORT}
    # the second dnsmasq: only while some device may go out directly (by the settings — not touched when an exit falls)
    if direct:
        dtext = direct_text_of(st, via_pool, fa, bool(feats["nftset"]))
        dchanged = util.read_text(conf_path_direct()) != dtext
        if dchanged:
            _write_conf(runner, dnsmasq, dtext, conf_path_direct())
        dr = _start(runner, dnsmasq, dchanged, direct=True)
        out["direct_servers"] = _servers(dtext)
        out["changed"] = out["changed"] or dchanged
        out["direct"] = {"changed": dchanged, "started": dr["started"], "restarted": dr["restarted"],
                         "port": PORT_DIRECT}
    elif _remove_direct(runner):
        out["changed"] = True
    # 3.3.7.25: the dnsmasq of «Россия напрямую» by person — its failure is said ("ru" {"error"}), never raised: the gate
    # gw_dnsru stays empty and its people ask kaskad-dns as before
    if ru:
        out["ru"] = _apply_ru(st, runner, dnsmasq, via_pool, bool(feats["nftset"]), fa)
        out["changed"] = out["changed"] or out["ru"]["changed"]
    if _on6(st):                                         # V6T: after the IPv4 DNS, never in its way
        out["aaaa"] = _apply6(st, runner, dnsmasq, via_pool, bool(feats["nftset"]), ru=ru)
        out["changed"] = out["changed"] or out["aaaa"]["changed"]
    elif _remove6(runner):
        out["changed"] = True
    from . import vpn_dns
    if vpn_dns.wanted(st) or os.path.exists(gsys.unit_path(vpn_dns.UNIT)):
        out["encrypted"] = vpn_dns.apply(st, runner, direct, _on6(st), ru)
    return out


def ru_error(res):
    """The error of kaskad-gw-dnsru (or of its twin) in a result of ``apply`` — for the warnings of the callers; ""."""
    res = res if isinstance(res, dict) else {}
    for part in ((res.get("ru") or {}), ((res.get("aaaa") or {}).get("ru") or {})):
        if part.get("error"):
            return str(part["error"])
    return ""


def _servers(text):
    return [ln.split("=", 1)[1] for ln in text.splitlines() if ln.startswith("server=")]


def _remove_direct(runner):
    """No device may go out directly: kaskad-gw-dnsdirect away (its unit and config). True if there was one."""
    had = os.path.exists(gsys.unit_path(UNIT_DIRECT)) or os.path.exists(conf_path_direct())
    if os.path.exists(gsys.unit_path(UNIT_DIRECT)):
        gsys.remove_unit(runner, UNIT_DIRECT)
    try:
        os.unlink(conf_path_direct())
    except OSError:
        pass
    return had


def stop(runner):
    from . import vpn_dns
    for unit in (vpn_dns.UNIT, UNIT_RU6, UNIT_DIRECT6, UNIT6, UNIT_RU, UNIT_DIRECT):
        if os.path.exists(gsys.unit_path(unit)):
            runner.run(["systemctl", "disable", "--now", unit])
    if not os.path.exists(gsys.unit_path(UNIT)):
        return False
    was = gsys.unit_active(runner, UNIT)
    runner.run(["systemctl", "disable", "--now", UNIT])
    return was


def remove(runner):
    from . import vpn_dns
    vpn_dns.remove(runner)
    _remove6(runner)
    _remove_ru(runner)
    _remove_direct(runner)
    gone = gsys.remove_unit(runner, UNIT)
    try:
        os.unlink(conf_path())
    except OSError:
        pass
    return gone


def status(runner):
    """{"active", "enabled", "port", "filter_aaaa": bool, "note"?: why AAAA answers are not filtered, "nftset": what
    the last apply learned (bool or None), "rules_lines": nftset/address lines in the config}."""
    out = {"active": gsys.unit_active(runner, UNIT), "enabled": gsys.unit_enabled(runner, UNIT), "port": PORT}
    text = util.read_text(conf_path()) or ""
    out["filter_aaaa"] = "\nfilter-AAAA\n" in text
    if text and not out["filter_aaaa"]:
        ver = version(runner)
        out["note"] = tr("gw_dns.note_old",
                         version=".".join(str(x) for x in ver) if ver else tr("gw_dns.version_unknown"))
    out["nftset"] = saved_features().get("nftset")
    out["rules_lines"] = {"nftset": text.count("\nnftset=/"), "address": text.count("\naddress=/")}
    if os.path.exists(gsys.unit_path(UNIT_DIRECT)):          # 3.3.7.2: the DNS of the devices going out directly
        out["direct"] = {"active": gsys.unit_active(runner, UNIT_DIRECT), "port": PORT_DIRECT,
                         "servers": _servers(util.read_text(conf_path_direct()) or "")}
    if os.path.exists(gsys.unit_path(UNIT_RU)):              # 3.3.7.25: the DNS of «Россия напрямую» by person
        rtext = util.read_text(conf_path_ru()) or ""
        out["ru"] = {"active": gsys.unit_active(runner, UNIT_RU), "port": PORT_RU,
                     "servers": [s for s in _servers(rtext) if not s.startswith("/")],
                     "direct_names": len(set(n for ln in rtext.splitlines()
                                             if ln.startswith("server=/") and not ln.endswith("/#")
                                             for n in ln[len("server=/"):].rsplit("/", 1)[0].split("/")))}
    return out


# ── why the DNS of the gateway does not work (F2) ──────────────────────────

def _wildcard(a):
    return a in ("", "*", "0.0.0.0", "::")


def holders(runner, port=PORT, st=None):
    """Listeners that take ``port`` of the gateway's address: on 10.77.0.1 itself or on a wildcard (``ss -Hltnup``)
    -> [{"proto", "addr", "port", "procs"}]. Our own dnsmasq is among them when kaskad-dns runs."""
    if not runner.which("ss"):
        return []
    res = runner.run(["ss", "-Hltnup"])
    ip = addr.dns_ip(st)
    return [l for l in (conflicts.parse_ss(res.out) if res.ok else [])
            if l["port"] == port and (_wildcard(l["addr"]) or l["addr"] == ip)]


def _holders_text(found):
    out = []
    for l in found:
        who = ", ".join(l["procs"]) or tr("gw_dns.process_unknown")
        item = "%s (%s:%d/%s)" % (who, l["addr"] or "*", l["port"], l["proto"])
        if item not in out:
            out.append(item)
    return "; ".join(out)


def _journal_error(runner, unit=UNIT):
    """The last error line dnsmasq left in the journal of kaskad-dns (``failed to create listening socket for
    10.77.0.1: Address already in use``), or ""."""
    res = runner.run(["journalctl", "-u", unit, "-n", str(JOURNAL_LINES), "--no-pager", "-o", "cat"], timeout=10)
    if not res.ok:
        return ""
    found = [ln.strip() for ln in (res.out or "").splitlines() if _DNSMASQ_ERROR.search(ln)]
    return util.redact(found[-1][:200]) if found else ""


def why_down(runner, st=None, direct=False, aaaa=False, ru=False):
    """Why kaskad-dns (``direct``: kaskad-gw-dnsdirect; ``aaaa``: their twins of V6T; ``ru``: kaskad-gw-dnsru and its
    twin) does not run, for people: who holds its port on the gateway's address (it is not running, so nobody there is
    ours), else the last error line of dnsmasq; "" when unknown."""
    unit, port, _, _ = _inst(direct, aaaa, ru)
    found = holders(runner, port, st)
    if found:
        return tr("gw_dns.port_busy", port=port, ip=addr.dns_ip(st), holders=_holders_text(found))
    return _journal_error(runner, unit)


def probe(runner, st=None):
    """``gw probe`` (read-only): can dnsmasq of the gateway take its port here — {"port", "busy": [listeners
    that are not our running kaskad-dns], "warning"}. Port 53 of the node does not matter any more (DNAT)."""
    found = holders(runner, PORT, st)
    if found and gsys.unit_active(runner, UNIT):
        found = [l for l in found if l["procs"] and set(l["procs"]) != set(["dnsmasq"])]
    out = {"port": PORT, "busy": found, "warning": ""}
    if found:
        out["warning"] = tr("gw_dns.probe_busy", port=PORT, holders=_holders_text(found))
    # REV-3372 П-4: the port of kaskad-gw-dnsdirect too — taken, the devices «напрямую» would have no names
    fd = holders(runner, PORT_DIRECT, st)
    if fd and gsys.unit_active(runner, UNIT_DIRECT):
        fd = [l for l in fd if l["procs"] and set(l["procs"]) != set(["dnsmasq"])]
    if fd:
        out["busy_direct"] = fd
        out["warning"] = " ".join(x for x in (out["warning"], tr("gw_dns.probe_busy", port=PORT_DIRECT,
                                                                  holders=_holders_text(fd))) if x)
    # 3.3.7.25: the port of kaskad-gw-dnsru while it is there — taken, «Россия напрямую» keeps the DNS of kaskad-dns
    if os.path.exists(gsys.unit_path(UNIT_RU)):
        fr = holders(runner, PORT_RU, st)
        if fr and gsys.unit_active(runner, UNIT_RU):
            fr = [l for l in fr if l["procs"] and set(l["procs"]) != set(["dnsmasq"])]
        if fr:
            out["busy_ru"] = fr
            out["warning"] = " ".join(x for x in (out["warning"], tr("gw_dns.probe_busy", port=PORT_RU,
                                                                      holders=_holders_text(fr))) if x)
    return out


def _with_port(text):
    """A config of 3.1.0 (dnsmasq on :53) with this version's header and port; the rest as it was."""
    body = [ln for ln in (text or "").splitlines()
            if not ln.startswith("port=") and not ln.startswith("# Kaskad 3: DNS шлюза")  # i18n: skip — the header of our own config file
            and not ln.startswith("# Клиенты спрашивают адрес шлюза")]  # i18n: skip — the header of our own config file
    return "\n".join(HEADER.split("\n") + ["port=%d" % PORT] + body) + "\n"


def stale(runner):
    """What of kaskad-dns is still of 3.1.0 (dnsmasq on :53 while the table sends the queries to PORT): ["config"],
    ["unit"], both or none. Nothing before the first apply wrote them."""
    out = []
    text = util.read_text(conf_path())
    if text is not None and ("\nport=%d\n" % PORT) not in text:
        out.append("config")
    unit = util.read_text(gsys.unit_path(UNIT))
    dnsmasq = binary(runner)
    # a unit of 3.1.0 differs in its lines that matter (Type=, ExecStart=…); another Description= alone (3.3.2: the
    # caption in English) is not «old» — the next apply rewrites it without a restart of dnsmasq
    if unit is not None and dnsmasq and gsys.unit_needs_restart(unit, unit_text(dnsmasq)):
        out.append("unit")
    return out


def migrate(runner):
    """Move a kaskad-dns of 3.1.0 to PORT: the config keeps its upstreams and rule lines (``dnsmasq --test``), the
    unit becomes Type=forking; restart. Raises KaskadError (``_start``: the reason when it does not start)."""
    dnsmasq = binary(runner)
    if not dnsmasq:
        raise KaskadError(tr("gw_dns.no_dnsmasq_short", package=PACKAGE))
    text = util.read_text(conf_path())
    if text is not None and ("\nport=%d\n" % PORT) not in text:
        _write_conf(runner, dnsmasq, _with_port(text))
    return _start(runner, dnsmasq, True)


def check(st, runner, repair=False, log=None):
    """The DNS part of ``gw check`` (ops.check, after the services; never during boot): a config or unit of 3.1.0
    (``stale``) is moved to PORT with ``repair``; a kaskad-dns that does not run gets a problem saying why (who
    holds its port, the error of dnsmasq) — the restart itself is the services' check. Returns problems
    ``{"kind": "gw_dns", "detail", "repaired", "error"?}``."""
    if not os.path.exists(gsys.unit_path(UNIT)):
        return []
    log = log or (lambda kind, text: util.log_action(text))
    probs = []
    old = stale(runner)
    if old:
        p = {"kind": "gw_dns", "repaired": False, "detail": _stale_detail(old)}
        probs.append(p)
        if repair:
            try:
                migrate(runner)
                p["repaired"] = True
                with util.journal_lang():                    # the journal speaks the language of the server
                    line = tr("gw_dns.log.moved", detail=_stale_detail(old), port=PORT)
                log(LOG_STALE, line)
            except KaskadError as e:
                p["error"] = str(e)
            return probs
    if not gsys.unit_active(runner, UNIT):
        why = why_down(runner, st)
        if why:
            probs.append({"kind": "gw_dns", "repaired": False,
                          "detail": tr("gw_dns.down", unit=UNIT, why=why)})
    if os.path.exists(gsys.unit_path(UNIT_DIRECT)) and not gsys.unit_active(runner, UNIT_DIRECT):
        why = why_down(runner, st, direct=True)
        if why:
            probs.append({"kind": "gw_dns", "repaired": False,
                          "detail": tr("gw_dns.down", unit=UNIT_DIRECT, why=why)})
    want_ru = ru_wanted(st)
    if repair and os.path.exists(gsys.unit_path(UNIT_RU)) and not want_ru:
        _remove_ru(runner)                               # 3.3.7.25: left by an apply that failed — not wanted, so it
        _remove_ru(runner, aaaa=True)                    # goes, never restarted (its port stays closed while it is there)
    if want_ru and not os.path.exists(gsys.unit_path(UNIT_RU)):    # REV-25 P1: wanted and gone (lost, an apply that
        p = {"kind": "gw_dns", "repaired": False,                    # failed before writing it) — written again
             "detail": tr("gw_dns.gone_ru", units=UNIT_RU)}
        if repair:
            r = _restore_ru(st, runner)
            if r.get("error"):
                p["error"] = r["error"]
            else:
                p["repaired"] = True
                with util.journal_lang():
                    log(LOG_RU, tr("gw_ops.log.repaired", detail=p["detail"]))
        probs.append(p)
    elif os.path.exists(gsys.unit_path(UNIT_RU)) and not gsys.unit_active(runner, UNIT_RU):     # 3.3.7.25: restarted by
        why = why_down(runner, st, ru=True)                                                  # the services' check
        if why:
            probs.append({"kind": "gw_dns", "repaired": False,
                          "detail": tr("gw_dns.down_ru", unit=UNIT_RU, why=why)})
    six = _on6(st)
    if not six and repair:                               # V6T off: what is left of its two goes (never restarted)
        _remove6(runner)
    ru6 = [(False, True)] if six and want_ru else []      # 3.3.7.25: (direct, ru) of kaskad-gw-dnsru6
    kinds6 = [(False, False), (True, False)] + ru6
    gone = [_inst(d, True, r)[0] for d, r in kinds6 if not os.path.exists(gsys.unit_path(_inst(d, True, r)[0]))] \
        if six else []
    if gone:                                             # V6T on, a unit gone (З-4): written again, gw_aaaa waits
        # REV-25 P2: the twin's own words — without it the people of «Россия напрямую» (both families: one gate) ask
        # the shared DNS of the gateway; the devices still get AAAA from kaskad-gw-dns6
        said = [tr("gw_dns.gone6", units=", ".join(u for u in gone if u != UNIT_RU6))] if gone != [UNIT_RU6] else []
        said += [tr("gw_dns.gone_ru", units=UNIT_RU6)] if UNIT_RU6 in gone else []
        p = {"kind": "gw_dns", "repaired": False, "detail": "; ".join(said)}
        if repair:
            r = _restore6(st, runner)
            err = r.get("error") or (r.get("ru") or {}).get("error")
            if err:
                p["error"] = err
            else:
                p["repaired"] = True
                with util.journal_lang():
                    log(LOG_RU6 if gone == [UNIT_RU6] else LOG_6, tr("gw_ops.log.repaired", detail=p["detail"]))
        probs.append(p)
        return probs
    for direct, ru in kinds6:                            # V6T on: those without filter-AAAA — no services' check
        unit = _inst(direct, True, ru)[0]                # knows them: told and restarted here
        if six and os.path.exists(gsys.unit_path(unit)) and not gsys.unit_active(runner, unit):
            why = why_down(runner, st, direct=direct, aaaa=True, ru=ru)
            p = {"kind": "gw_dns", "repaired": False,
                 "detail": tr("gw_dns.down", unit=unit, why=why) if why else
                 tr("gw_ops.check.unit_down", what=tr("gw_ops.unit.dns"), unit=unit)}
            if repair:
                try:
                    gsys.systemd(runner, "restart", unit, no_block=True)
                    p["repaired"] = True
                except KaskadError as e:
                    p["error"] = str(e)
            probs.append(p)
    return probs


def _stale_detail(old):
    """«DNS шлюза в прежнем виде (конфиг и служба): …» of ``stale``."""
    return tr("gw_dns.stale", what=tr("gw_dns.and").join(tr("gw_dns.part." + x) for x in old), port=PORT)
