"""xray of the gateway: ``kaskad-gw-xray.service`` with /etc/kaskad/gw/xray.json (spec §1.3, §1.4, §3.7).

A separate xray (the bot's ``kaskad-egress`` is not touched) built from the same binary as the egress
(/etc/kaskad/egress/xray, copied to /opt/kaskad/gw/xray: /etc/kaskad is root-only). It runs only when
needed: the pool has exits, or an adapter adds an inbound (SOCKS5, VLESS Reality). The kernel decides the path; xray
carries what goes through VLESS and SOCKS5:

    inbounds   tproxy-in   127.0.0.1:12345 dokodemo-door, tcp+udp, sockopt.tproxy, followRedirect, no
                           sniffing of names (see IPOnDemand below) (mark 0x200 from gw_pre: the pool's VLESS legs)
               tproxy-<id> 127.0.0.1:12400+N, the same, one per VLESS exit (mark 0x300+N: route exit:<id>)
               dns-in      127.0.0.1:10853 dokodemo-door -> 1.1.1.1:53 (dnsmasq's upstream; through the pool)
               metrics-in  127.0.0.1:10852 -> the metrics outbound (/debug/vars: observatory for exits.probe)
               stats-in    127.0.0.1:10854 -> xray's StatsService (only while an adapter with ``xray_stats`` has users:
                           the VLESS inbound reads its per-user counters — sessions and traffic of «Обзор»)
               + what adapters give (``xray_inbounds``: gw-socks5 of the SOCKS5 adapter, gw-vless of VLESS Reality)
    outbounds  gx-<id> per enabled exit: VLESS from egress_parse.vless_outbound, AWG legs as freedom with
               sockopt.mark 256+N (egress_parse.awg_outbound) and domainStrategy ForceIPv4 (T-25, ``seal_legs``: a
               failed lookup fails the connection, never the node's resolver); direct (UseIPv4); block. A VLESS with
               Vision: sockopt.mark 0x401…0x4ff by its id, not its line (no ip rule — the node counts its bytes,
               gw/xcount.py)
    routing    (domainStrategy IPOnDemand)
               metrics-in -> metrics; gw-dns-int (xray's own DNS) -> balancer gw-all; dns-in -> gw-all
               stats-in -> the StatsService (first: nothing else ever sees it)
               every client inbound (tproxy-*, SOCKS5, VLESS) to this host, private/CGNAT/link-local/multicast
                      networks, ::1, fc00::/7, fe80::/10, the node's own addresses, ``localhost`` -> block
               tproxy-<id> -> gx-<id>
               wave 3 (``kaskad.rules.apply.xray_rules``), SOCKS5 users: ads/telemetry (torrents) -> block for all;
                      ru_direct users: «always through the exit» domains -> their route, then «directly» domains
                      and ``ext:roscomvpn-geoip.dat:direct`` -> direct (files next to the binary, copied by apply;
                      a code the file lacks is never named — xray would not start)
               adapters' rules (``xray_routing(st, sec, target)``: SOCKS5 and VLESS users) — ``target(route)`` maps
                      a device route to pool: gw-all | exit: gx-<id> | direct | block, fail=direct -> a
                      balancer with fallbackTag direct; then adapters' inbounds, anything else -> block
               tproxy-in (the pool's clients the kernel sent through a VLESS leg) -> gw-vless
    balancers  leastPing over the observatory (probe http 204 every 10 s), fallbackTag block (fail-closed)
    dns        tag gw-dns-int, IPv4 answers only: 1.1.1.1 and 1.0.0.1 THROUGH THE POOL (the routing rule
               above); ``localhost`` (the node's resolver) only for the hostnames of the pool's VLESS servers
               and of the observatory's probe — they must resolve before any leg is up; never a fallback
               for other names (nor the legs' own: ForceIPv4, ``LEG_DNS``). Without exits drawn (SOCKS5 alone, all
               off, all off by the quota) gw-dns-int goes direct only when a user of SOCKS5/VLESS goes directly (its
               route or last step), else block; then the other users of SOCKS5/VLESS -> fail-block above the block of
               addresses (no name of theirs is resolved off the node).

Why IPOnDemand (the spec text said IPIfNonMatch): with IPIfNonMatch xray resolves a name only when NO rule
matched it — a SOCKS5 user rule matches every request, so ``evil.example`` -> 127.0.0.1 would never meet
the block rule. IPOnDemand resolves when the first rule with IPs is evaluated: the block rule stands
first, so names pointing at private addresses are blocked too. The lookup goes through gw-dns-int
(through the pool). Client adapter inbounds (SOCKS5, VLESS, Hysteria2, the bridge of TrustTunnel) sniff
HTTP/TLS/QUIC domains with ``routeOnly: False`` (``CLIENT_SNIFF``, SPEC-TT Р-5 safe): a sniffed SNI/Host
replaces the dialed destination itself with ``domain:port`` (so a spoofed public SNI to a private/metadata IP
never dials the raw IP on the exit, while ``IPOnDemand`` + ``blocked_ips`` blocks names resolving to private
IPs, and raw-IP Russian YouTube GGC connections match ``geosite:youtube -> gx-<exit>``). Plain client DNS
(``port: 53`` TCP/UDP) on those inbounds is redirected above ``blocked_ips`` to the gateway's local dnsmasq
(``kaskad-gw-dnsru`` 10.77.0.1:5394 for ``ru_direct`` users when active, else ``kaskad-dns`` 10.77.0.1:5354).
TPROXY connections (``tproxy-*``) carry only their real destination IP (kernel nftables + dnsmasq already
routed them): no domain sniffing there, only protocol sniffing (``destOverride: []``) while «Торрент-трекеры
и раздачи» is on (``rules.apply.xray_sniff`` -> ``protocol: bittorrent`` -> block).

The config depends on the pool, the adapters' accounts and the node's addresses — NOT on liveness and NOT
on the routes of TPROXY devices, so a dead or revived leg or a device moved to another exit never
restarts xray (the kernel moves clients by gw_route instead).

Stage 1 (SPEC-stage1-exits §2.2–2.7, §5.2, §5.6; T5) — ``render(…, decision)``, ``apply(…, decision, seq, fp)``: a
user of VLESS / SOCKS5 goes to the exit its device is pinned to (``exits.target(st, device, decision)["xray"]``:
gx-<id>, direct, block by choice, ``fail-block`` — the last step of its group), one rule per user (``vl-``/``sk-``)
after the shared rules of the lists (``ls-``); every xray exit has ``tproxy-<id>`` and ``probe-<id>`` (127.0.0.1:
12700+N) with its own rules (``px-``); ``pool-socks`` 127.0.0.1:12699 -> gw-all; the API and the counters of the
outbounds always. The decision moves, deaths, the pool, the quota go through the API (``hot_plan``/``hot_apply``:
users, chains, ``ado``/``adi``/``rmo``/``rmi``, all the rules anew + ``bo``); a restart only for a block by choice, a
user leaving, a new SOCKS5 account, a changed base. The SOCKS bridge gw-tt of TrustTunnel (WHOLE, T-3318 С-2) is
replaced whole (``rmi`` + ``adi``) when its accounts change; one that left loses what it has open by ``ss -K``.
``render(…)`` without a decision is the config of 3.3.5 as it was.

The service runs as the system user ``kaskad-xray`` (created if missing) with CAP_NET_ADMIN (TPROXY,
SO_MARK of the AWG outbounds) and CAP_NET_BIND_SERVICE only, NoNewPrivileges; the config reaches it as a
systemd credential (``LoadCredential``: a private copy only the service can read — xray.json itself stays
root-only, it holds the SOCKS5 passwords). gw_out drops its sockets to 127.0.0.0/8 (and ::1) except DNS.
ExecStartPre (as root) refuses to start while the gw part of table ip kaskad is missing.

Deviation from spec §1.4 (reported): DNS of the clients goes to 1.1.1.1:53 through the pool as plain DNS
inside the tunnel, not DoH through xray's DNS module — the DNS module would also resolve the hostnames of
VLESS servers and of the observatory probe through the same pool (a cold start with only AWG legs never
comes alive). The node's ISP sees only the tunnel either way.
"""

import contextlib
import copy
import hashlib
import ipaddress
import json
import os
import re
import shutil
import socket
import ssl
import stat
import tempfile
import threading
import time
import urllib.error
import urllib.request
import zipfile
from urllib.parse import urlsplit

from .. import conflicts, paths, sysrun, util
from ..errors import USAGE, KaskadError, LockedError
from ..i18n import tr
from ..net import socks
from ..rules import apply as rules_apply
from . import exits, mip, model, net, proxy_exit, xcount
from . import sys as gsys

UNIT = exits.XRAY_UNIT
TPROXY_PORT = net.TPROXY_PORT
# F1 (finding 10): 3.1.0 had 5353 — mDNS, avahi-daemon holds *:5353 and xray would not start (VLESS, SOCKS5 and the
# DNS through the pool down). The next ``gw apply`` (install.sh runs it after an update) renders xray.json and
# dnsmasq.conf (``dns.POOL_SERVER``) with this port; the old pair keeps working until then.
DNS_PORT = 10853
DNS_PORT2 = 10855                   # dns-in2 -> 1.0.0.1:53 (secondary pool upstream for dnsmasq)
METRICS_PORT = 10852
STATS_PORT = 10854                  # the StatsService of the VLESS inbound (inbounds/vless.py STATS_PORT)
STATS_TAG = "gw-stats"
HOT_SERVICES = ("HandlerService", "RoutingService")      # users and their rules without a restart (127.0.0.1 only)
# ``xray_add_user`` of an inbound whose accounts change by replacing it whole through the API (``rmi`` + ``adi``) — the
# SOCKS bridge gw-tt of TrustTunnel (T-3318 С-2: socks is no UserManager, a restart cut the answer of the panel behind
# xray); its tags (``xray_inbound_tags``) are known without a state — it comes and goes as the inbounds of the pool
WHOLE = "inbound"
# ruleTag prefixes of the per-user chains: those of the adapters (``xray_hot_prefix``: "vl-" VLESS, "sk-" SOCKS5, "h2-"
# Hysteria2 by its SPEC) — ``hot_prefixes()``; these two are known even when an adapter is not registered (an old file)
HOT_PREFIX = ("vl-", "sk-")
LS_PREFIX = "ls-"                   # the shared rules of the lists with their users (§2.4): a change — all rules anew
PX_PREFIX = "px-"                   # the rules of one exit of the pool (its tproxy-<id>, probe-<id>): come and go with it
API_TIMEOUT = 10                    # s of the process; the call itself — ``-timeout 8`` (API_TIMEOUT - 2)
HOT_MAX_RULES = 200                 # simple rules per call of ``adrules``/``rmrules`` (T0 С0.9: 200 — 18 ms)
HOT_MAX_USERS = 20                  # users per call of ``adu``
HOT_MAX_EXT_RULES = 32              # rules with lists (≈ 100 KB each) — the gRPC limit of 4 MB; more — a restart (Р28)
HOT_MAX_TICK = 1000                 # operations of one apply; more — a restart (§2.5)
HOT_LOCK_S = 20                     # s: the calls of the API under the xray lock; more — a restart instead (§2.5)
RESTART_GAP_S = 60                  # the collector restarts xray once a minute at the most (the storm, §2.5)
AFTER_HOLD_S = 20                   # s: a restart owed to the answer of the panel holds the collector back so long
ANSWER = "answer"                   # ``defer_restart`` of a write of the panel: the restart after its answer
AFTER_ENV = "K3_XRAY_AFTER"         # T-3318-recheck Н-1: the token of a write of the panel its child process defers to
_AFTER_TOKEN = re.compile(r"[0-9a-f]{16}\Z")
STORM = "storm"                     # ``defer_restart`` of the collector: ``not restart_due()`` under the xray lock
REJECT_RETRY_S = 300                # the same config refused by ``xray -test`` is not tested again sooner (§2.7)
FAIL_BLOCK = "fail-block"           # the fallback block of a group (§2.2): Russia stays direct; a restart only by
                                    # a change of the owner (LV8, ``hot_plan`` owner), never by the collector
POOL_SOCKS_TAG = "pool-socks"       # 127.0.0.1:12699 -> gw-all («Проверить ссылку» through «Основная», §2.6)
POOL_SOCKS_PORT = 12699
POOL_PREFIXES = ("gx-", "gr-")      # the outbounds of the exits of the pool (exits.tag): they come and go live (§2.7)
PROBE_PORT_BASE = 12700             # probe-<id>: 127.0.0.1:12700+N -> gx-<id> (§5.2; gw/probe/fetch.py)
EGRESS_API_PORT = 10851             # the API of the bot's xray (install.sh EGRESS_API_PORT): root only too (§2.9, П5)
# the listeners of xray must bind 127.0.0.1:<port>: a socket of another program there, on 0.0.0.0/* or on [::]
# (dual stack) takes the port away from it
CLASH_ADDRS = ("127.0.0.1", "0.0.0.0", "*", "", "::", "::ffff:127.0.0.1")
_SS_PID = re.compile(r'\("([^"]+)",pid=(\d+)')
UPSTREAM_DNS = "1.1.1.1"
UPSTREAM_DNS2 = "1.0.0.1"
DNS_IN_TAG = "dns-in"
DNS_IN2_TAG = "dns-in2"
DNS_USER_LEVEL = 1
DNS_LEVEL_POLICY = {"connIdle": 15, "handshake": 4, "uplinkOnly": 1, "downlinkOnly": 2, "bufferSize": 16}
INT_DNS_TAG = "gw-dns-int"
INT_DNS_SERVERS = ("1.1.1.1", "1.0.0.1")
# T-25: how a ``freedom`` of the gateway resolves a name. One of xray 26.3.27 (proxy/freedom/freedom.go) whose
# domainStrategy is not Force* dials the DOMAIN itself when its lookup through xray's DNS fails (NXDOMAIN, no A record,
# a timeout of the pool): the Go resolver of the node — the hoster's DNS — answers past the exits, and a name with only
# AAAA goes out by IPv6. So every freedom but «direct» — the AmneziaWG legs ``gx-``/``gr-`` — is ForceIPv4
# (``seal_legs``): a failed lookup fails the connection. «direct» keeps UseIPv4: only the rules of those who go directly
# (their route, last step, list «напрямую») reach it, their traffic leaves the node anyway. The proxy exits (VLESS,
# Hysteria2, Trojan, SS, VMess, the socks of TrustTunnel) carry the name to their server — their ``sockopt`` ForceIPv4
# resolves the server.
LEG_DNS = "ForceIPv4"
DIRECT_TAG = "direct"
LOCAL_DNS_TAG = "gw-dns-local"      # freedom redirect -> 10.77.0.1:5354 (kaskad-dns) for Xray client :53
LOCAL_DNS_RU_TAG = "gw-dns-ru"      # freedom redirect -> 10.77.0.1:5394 (kaskad-gw-dnsru) for ru_direct Xray client :53
LOCAL_DNS_TAGS = (LOCAL_DNS_TAG, LOCAL_DNS_RU_TAG)
PIPE_BUFFER_KIB = 512               # policy.levels["0"].bufferSize (512 KiB internal transport/pipe vs 4 KiB default)
CLIENT_SNIFF = {"enabled": True, "destOverride": ["http", "tls", "quic"], "metadataOnly": False, "routeOnly": False}
_LAST_BO = {"gw_all": None}         # last applied gw-all target in this process (cross-checked with pins.json)
CREDENTIAL = "xray.json"
USER = net.XRAY_USER
NOLOGIN = ("/usr/sbin/nologin", "/sbin/nologin", "/bin/false")
FETCH_RETRY = 600                   # s: a download of xray that failed is not tried again sooner (people changes)
FETCH_TIMEOUT = 420
# 3.3.4: the xray of Kaskad is PINNED (as the cores of AmneziaWG, bin/VERSIONS.txt): the release EGRESS_XVER of install.sh,
# its file checked by SHA-256 (install.sh egress_xray_pin — the same sums; tests/test_334_xray.py keeps them equal). No
# xray of the server (/usr/local/bin, x-ui) and none from PATH: their version is not Kaskad's — a newer xray silently
# breaks keys (allowInsecure) and clients (REALITY minClientVer 26.3.27 cuts mihomo). Another version — only by
# changing these, install.sh and bin/VERSIONS.txt together, after a live check.
XRAY_VERSION = "26.3.27"
XRAY_SHA256 = {                     # uname -m -> SHA-256 of ``xray`` in Xray-linux-<arch>.zip of the release
    "x86_64": "8255dd939c34cf966cc91517b6324dd3c8d0bcf49ffac8beca049a38c46845ed",
    "aarch64": "c2d20a7045250497083afea0d79db0672f6c89a25aaaf37c92de034d6b764b04",
    "armv7l": "b7ea2a82185f0f7a59510b01b24a93cc3c45529dabbf3c97970ad66c49c6b882",
}
XRAY_PIN_ARCHES = ("x86_64", "aarch64", "armv7l")
XRAY_RELEASE_ASSETS = {
    "x86_64": "Xray-linux-64.zip",
    "aarch64": "Xray-linux-arm64-v8a.zip",
    "armv7l": "Xray-linux-arm32-v7a.zip",
}
GITHUB_LATEST_RELEASE_URL = "https://api.github.com/repos/XTLS/Xray-core/releases/latest"
GITHUB_DOWNLOAD_PREFIX = "https://github.com/XTLS/Xray-core/releases/download/"
XRAY_MAX_BINARY_BYTES = 120 * 1024 * 1024
XRAY_MAX_ZIP_BYTES = 120 * 1024 * 1024
XRAY_MAX_DGST_BYTES = 64 * 1024
XRAY_MAX_API_BYTES = 2 * 1024 * 1024
XRAY_FLAT_OUTBOUND_MIN = (26, 12, 0)
FLAT_OUTBOUND_PROTOS = ("vless", "vmess", "trojan", "shadowsocks", "socks", "http")
_VLESS_USER_KEYS = ("id", "encryption", "flow", "level", "email", "seed", "reverse", "testpre", "testseed")
_VMESS_USER_KEYS = ("id", "security", "level", "email", "experiments")
_TROJAN_SRV_KEYS = ("password", "level", "email")
_SS_SRV_KEYS = ("method", "password", "level", "email")
_PROXY_USER_KEYS = ("user", "pass", "level", "email")
EGRESS_UNIT = "kaskad-egress.service"
_SHA256_RE = re.compile(r"\A[0-9a-f]{64}\Z")
_STRICT_VER_RE = re.compile(r"\A[0-9]+\.[0-9]+\.[0-9]+\Z")
_TAG_VER_RE = re.compile(r"\Av?([0-9]+\.[0-9]+\.[0-9]+)\Z")
_DGST_SHA256_RE = re.compile(r"(?m)^\s*SHA2-256\s*=\s*([0-9a-fA-F]{64})\s*$")
_VER_RE = re.compile(r"(?:^|\b)v?(\d+)\.(\d+)\.(\d+)(?:\b|$)")
_ARCH = {"amd64": "x86_64", "arm64": "aarch64"}
_pinned_cache = {}
_ver_cache = {}
_NAME = re.compile(r"^(?=.{1,253}$)[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?(\.[A-Za-z0-9]([A-Za-z0-9-]{0,61}"
                   r"[A-Za-z0-9])?)+$")


def config_path():
    return os.path.join(paths.gw_dir(), "xray.json")


def egress_config_path():
    return os.path.join(paths.egress_dir(), "config.json")


def egress_built_path():
    return os.path.join(paths.egress_dir(), ".xray-built")


def run_binary():
    """The copy the service runs (a path its user can reach; /etc/kaskad is root-only)."""
    return os.path.join(paths.opt(), "gw", "xray")


def binary(runner):
    """Kaskad's own xray (/etc/kaskad/egress/xray); None if there is none. Never an xray of the server or of PATH."""
    p = paths.egress_xray()
    if os.path.isfile(p) and os.access(p, os.X_OK):
        return p
    return None


def arch():
    m = os.uname().machine
    return _ARCH.get(m, m)


def parse_version(text):
    """Extract (major, minor, patch) int tuple from an xray version string or ``xray version`` output, else None."""
    if not isinstance(text, str):
        return None
    m = _VER_RE.search(text.strip())
    if not m:
        return None
    return int(m.group(1)), int(m.group(2)), int(m.group(3))


def _supported_version(ver):
    return (isinstance(ver, str) and len(ver) <= 32 and bool(_STRICT_VER_RE.fullmatch(ver))
            and parse_version(ver) >= parse_version(XRAY_VERSION))


def file_sha256(path):
    """SHA-256 lowercase hex digest of ``path`` (cached by path, size, mtime_ns, inode), or None if unreadable."""
    try:
        st = os.stat(path)
    except OSError:
        return None
    key = (path, st.st_size, st.st_mtime_ns, st.st_ino)
    got = _pinned_cache.get(key)
    if got is None:
        h = hashlib.sha256()
        try:
            with open(path, "rb") as f:
                for chunk in iter(lambda: f.read(1 << 20), b""):
                    h.update(chunk)
        except OSError:
            return None
        got = h.hexdigest()
        if len(_pinned_cache) >= 16:
            _pinned_cache.clear()
        _pinned_cache[key] = got
    return got


def active_version_tuple(xray_path=None, runner=None):
    """Return (major, minor, patch) of ``xray_path`` (default ``paths.egress_xray()``), falling back to
    ``parse_version(XRAY_VERSION)`` when absent or unrecognized."""
    import subprocess
    default_vt = parse_version(XRAY_VERSION)
    p = paths.egress_xray() if xray_path is None else xray_path
    if not p or os.path.islink(p):
        return default_vt
    try:
        st = os.stat(p)
    except OSError:
        return default_vt
    if not stat.S_ISREG(st.st_mode):
        return default_vt
    cur_arch = arch()
    sha = file_sha256(p)
    base_sha = XRAY_SHA256.get(cur_arch) or ""
    if sha and base_sha and sha == base_sha:
        return default_vt
    cp = load_custom_pin(cur_arch)
    if cp and sha:
        if sha == cp["sha256"]:
            return parse_version(cp["version"]) or default_vt
        if cp.get("prev_sha256") and sha == cp["prev_sha256"] and cp.get("prev_version"):
            return parse_version(cp["prev_version"]) or default_vt
    key = (p, st.st_size, st.st_mtime_ns, st.st_ino)
    cached = _ver_cache.get(key)
    if cached is not None:
        return cached
    vt = None
    if os.access(p, os.X_OK):
        if runner is not None and not hasattr(runner, "unmatched"):
            try:
                res = runner.run([p, "version"], timeout=5)
                if res.ok:
                    vt = parse_version((res.out or "") + "\n" + (res.err or ""))
            except Exception:
                vt = None
        if vt is None:
            try:
                proc = subprocess.run([p, "version"], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                      text=True, timeout=5)
                if proc.returncode == 0:
                    vt = parse_version((proc.stdout or "") + "\n" + (proc.stderr or ""))
            except Exception:
                vt = None
    vt = vt or default_vt
    if len(_ver_cache) >= 16:
        _ver_cache.clear()
    _ver_cache[key] = vt
    return vt


def uses_flat_outbounds(version=None):
    """True when target Xray ``version`` (tuple, string, or None -> active binary) requires flat outbound ``settings``
    (Xray >= 26.12.0 removed ``settings.vnext`` and ``settings.servers`` and migrated ``mux`` to ``settings.multiplex``)."""
    if version is None:
        vt = active_version_tuple()
    elif isinstance(version, tuple) and len(version) >= 3:
        try:
            vt = (int(version[0]), int(version[1]), int(version[2]))
        except (TypeError, ValueError):
            vt = None
    elif isinstance(version, str):
        vt = parse_version(version)
    else:
        vt = None
    return bool(vt and vt >= XRAY_FLAT_OUTBOUND_MIN)


def _mux_to_multiplex(mux):
    """Convert pre-26.12 top-level outbound ``mux`` dict to Xray 26.12+ ``settings.multiplex`` dict (None when off)."""
    if not isinstance(mux, dict) or mux.get("enabled", True) is False:
        return None
    conc = mux.get("concurrency", 0)
    max_inner = int(conc) if isinstance(conc, int) and not isinstance(conc, bool) and conc > 0 else 0
    xudp = mux.get("xudpConcurrency", 0)
    xudp_max = int(xudp) if isinstance(xudp, int) and not isinstance(xudp, bool) and xudp > 0 else 0
    if max_inner == 0 and xudp_max == 0:
        return None
    mp = {"maxInnerConns": max_inner, "xudpMaxInnerConns": xudp_max}
    udp443 = mux.get("xudpProxyUDP443")
    if isinstance(udp443, str) and udp443:
        mp["xudpProxyUDP443"] = udp443
    for k in ("maxReuseTimes", "xudpMaxReuseTimes"):
        v = mux.get(k)
        if isinstance(v, int) and not isinstance(v, bool) and v > 0:
            mp[k] = v
    return mp


def _multiplex_to_mux(mp):
    """Convert Xray 26.12+ ``settings.multiplex`` dict back to pre-26.12 top-level outbound ``mux`` dict."""
    if not isinstance(mp, dict):
        return None
    max_inner = mp.get("maxInnerConns", 0)
    max_inner = int(max_inner) if isinstance(max_inner, int) and not isinstance(max_inner, bool) and max_inner > 0 else 0
    xudp_max = mp.get("xudpMaxInnerConns", 0)
    xudp_max = int(xudp_max) if isinstance(xudp_max, int) and not isinstance(xudp_max, bool) and xudp_max > 0 else 0
    if max_inner == 0 and xudp_max == 0:
        return {"enabled": False, "concurrency": -1, "xudpConcurrency": 0}
    mux = {
        "enabled": True,
        "concurrency": max_inner if max_inner > 0 else -1,
        "xudpConcurrency": xudp_max,
    }
    udp443 = mp.get("xudpProxyUDP443")
    if isinstance(udp443, str) and udp443:
        mux["xudpProxyUDP443"] = udp443
    return mux


def adapt_outbound(ob, flat=True):
    """Losslessly convert an Xray outbound dict between pre-26.12 nested ``vnext``/``servers`` (+ top-level ``mux``)
    and Xray 26.12+ flat ``settings`` (+ ``settings.multiplex``). Returns a deep copy."""
    if not isinstance(ob, dict):
        return ob
    out = copy.deepcopy(ob)
    proto = out.get("protocol")
    if proto not in FLAT_OUTBOUND_PROTOS:
        return out
    s = out.get("settings")
    if not isinstance(s, dict):
        return out
    if flat:
        if proto in ("vless", "vmess"):
            vnext = s.get("vnext")
            if isinstance(vnext, list) and vnext and isinstance(vnext[0], dict):
                vn = vnext[0]
                users = vn.get("users")
                u = users[0] if isinstance(users, list) and users and isinstance(users[0], dict) else {}
                ns = dict((k, v) for k, v in s.items() if k != "vnext")
                if "address" in vn:
                    ns["address"] = vn["address"]
                if "port" in vn:
                    ns["port"] = vn["port"]
                ukeys = _VLESS_USER_KEYS if proto == "vless" else _VMESS_USER_KEYS
                for k in ukeys:
                    if k in u:
                        ns[k] = u[k]
                if proto == "vless" and "encryption" not in ns:
                    ns["encryption"] = "none"
                s = ns
            elif "vnext" in s:
                s = dict((k, v) for k, v in s.items() if k != "vnext")
            if "mux" in out:
                raw_mux = out.pop("mux")
                if "multiplex" not in s:
                    mp = _mux_to_multiplex(raw_mux)
                    if mp is not None:
                        s["multiplex"] = mp
            out["settings"] = s
        else:
            servers = s.get("servers")
            if isinstance(servers, list) and servers and isinstance(servers[0], dict):
                srv = servers[0]
                ns = dict((k, v) for k, v in s.items() if k != "servers")
                if "address" in srv:
                    ns["address"] = srv["address"]
                if "port" in srv:
                    ns["port"] = srv["port"]
                if proto in ("trojan", "shadowsocks"):
                    skeys = _TROJAN_SRV_KEYS if proto == "trojan" else _SS_SRV_KEYS
                    for k in skeys:
                        if k in srv:
                            ns[k] = srv[k]
                else:
                    for k in ("level", "email"):
                        if k in srv:
                            ns[k] = srv[k]
                    users = srv.get("users")
                    if isinstance(users, list) and users and isinstance(users[0], dict):
                        u = users[0]
                        for k in _PROXY_USER_KEYS:
                            if k in u:
                                ns[k] = u[k]
                s = ns
            elif "servers" in s:
                s = dict((k, v) for k, v in s.items() if k != "servers")
            out["settings"] = s
    else:
        if proto in ("vless", "vmess"):
            mp = s.get("multiplex") if "multiplex" in s else None
            if "vnext" not in s and "address" in s:
                ukeys = _VLESS_USER_KEYS if proto == "vless" else _VMESS_USER_KEYS
                u = dict((k, s[k]) for k in ukeys if k in s and k != "reverse")
                if proto == "vless" and "encryption" not in u:
                    u["encryption"] = "none"
                vn = {"address": s["address"]}
                if "port" in s:
                    vn["port"] = s["port"]
                vn["users"] = [u]
                s = {"vnext": [vn]}
            elif "multiplex" in s:
                s = dict((k, v) for k, v in s.items() if k != "multiplex")
            if mp is not None and "mux" not in out:
                mux = _multiplex_to_mux(mp)
                if mux is not None:
                    out["mux"] = mux
            out["settings"] = s
        else:
            if "servers" not in s and "address" in s:
                srv = {"address": s["address"]}
                if "port" in s:
                    srv["port"] = s["port"]
                if proto in ("trojan", "shadowsocks"):
                    skeys = _TROJAN_SRV_KEYS if proto == "trojan" else _SS_SRV_KEYS
                    for k in skeys:
                        if k in s:
                            srv[k] = s[k]
                    s = {"servers": [srv]}
                else:
                    if "user" in s or "pass" in s:
                        u = dict((k, s[k]) for k in _PROXY_USER_KEYS if k in s)
                        srv["users"] = [u]
                    else:
                        for k in ("level", "email"):
                            if k in s:
                                srv[k] = s[k]
                    ns = {"servers": [srv]}
                    if "headers" in s:
                        ns["headers"] = s["headers"]
                    s = ns
            out["settings"] = s
    return out


def adapt_config_for_version(cfg, version=None):
    """Adapt all outbounds in ``cfg`` in place to the schema expected by ``version`` (flat ``settings`` +
    ``settings.multiplex`` for Xray >= 26.12.0; ``vnext``/``servers`` + top-level ``mux`` for < 26.12.0).
    Returns True if any outbound was modified."""
    if not isinstance(cfg, dict):
        return False
    obs = cfg.get("outbounds")
    if not isinstance(obs, list):
        return False
    flat = uses_flat_outbounds(version)
    changed = False
    for idx, ob in enumerate(obs):
        if isinstance(ob, dict) and ob.get("protocol") in FLAT_OUTBOUND_PROTOS:
            new_ob = adapt_outbound(ob, flat=flat)
            if new_ob != ob:
                obs[idx] = new_ob
                changed = True
    return changed


def custom_pin_path():
    """Admin-approved Xray core override metadata (/etc/kaskad/egress/xray-pin.json, mode 0o600)."""
    return os.path.join(os.path.dirname(paths.egress_xray()), "xray-pin.json")


def prev_binary_path():
    """Backup of previous Xray binary before update_core (/etc/kaskad/egress/xray.prev)."""
    return paths.egress_xray() + ".prev"


def load_custom_pin(cur_arch=None):
    """Read and strictly validate custom Xray pin metadata for ``cur_arch`` (default ``arch()``), or None."""
    want_arch = arch() if cur_arch is None else cur_arch
    p = custom_pin_path()
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(p, flags)
    except OSError:
        return None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_size <= 0 or st.st_size > 4096:
            return None
        with os.fdopen(fd, "r", encoding="utf-8") as f:
            fd = -1
            doc = json.loads(f.read(4097))
    except (OSError, ValueError, UnicodeError):
        return None
    finally:
        if fd >= 0:
            try:
                os.close(fd)
            except OSError:
                pass
    if not isinstance(doc, dict):
        return None
    ver = doc.get("version")
    a = doc.get("arch")
    sha = doc.get("sha256")
    if (not _supported_version(ver) or
            not isinstance(a, str) or a != want_arch or a not in XRAY_PIN_ARCHES or
            not isinstance(sha, str) or not _SHA256_RE.match(sha)):
        return None
    prev_sha = doc.get("prev_sha256")
    if prev_sha is not None and (not isinstance(prev_sha, str) or (prev_sha and not _SHA256_RE.match(prev_sha))):
        prev_sha = ""
    prev_ver = doc.get("prev_version")
    if prev_ver is not None and (not isinstance(prev_ver, str) or (prev_ver and not _STRICT_VER_RE.match(prev_ver))):
        prev_ver = ""
    upd = doc.get("updated_at")
    return {
        "version": ver,
        "arch": a,
        "sha256": sha,
        "prev_sha256": prev_sha or "",
        "prev_version": prev_ver or "",
        "updated_at": upd if isinstance(upd, str) and len(upd) <= 64 else "",
    }


def is_pinned(path):
    """The file is the xray of the pinned release (or admin-approved custom pin) for this machine."""
    cur_arch = arch()
    want = XRAY_SHA256.get(cur_arch)
    cp = load_custom_pin(cur_arch)
    if not want and not cp:
        return False
    got = file_sha256(path)
    if not got:
        return False
    return (bool(want) and got == want) or (bool(cp) and got == cp["sha256"])


def verify_pins():
    """Validate pinned Xray release metadata: well-formed XRAY_VERSION and 64-hex SHA-256 digests for required arches,
    plus any valid admin-approved custom pin for the current architecture."""
    vt = parse_version(XRAY_VERSION)
    missing = [a for a in XRAY_PIN_ARCHES if a not in XRAY_SHA256]
    invalid = {}
    for a, digest in XRAY_SHA256.items():
        if not isinstance(digest, str) or not _SHA256_RE.match(digest):
            invalid[a] = digest
    cur_arch = arch()
    cp = load_custom_pin(cur_arch)
    accepted = [s for s in dict.fromkeys([XRAY_SHA256.get(cur_arch), cp["sha256"] if cp else None]) if s]
    return {
        "ok": bool(vt) and not missing and not invalid,
        "version": XRAY_VERSION,
        "version_tuple": vt,
        "arches": sorted(XRAY_SHA256),
        "missing": missing,
        "invalid": invalid,
        "custom_pin": cp,
        "accepted_sha256": accepted,
    }


def pin_info(path=None):
    """Structured pinned-release & binary verification metadata for diagnostics and tests (q08)."""
    cur_arch = arch()
    want = XRAY_SHA256.get(cur_arch) or ""
    cp = load_custom_pin(cur_arch)
    p = paths.egress_xray() if path is None else path
    got = file_sha256(p) if p else None
    present = got is not None
    custom_active = bool(cp and present and got == cp["sha256"])
    pinned = bool(present and ((want and got == want) or custom_active))
    active_ver = cp["version"] if custom_active else XRAY_VERSION
    return {
        "version": active_ver,
        "pinned_version": XRAY_VERSION,
        "version_tuple": parse_version(active_ver),
        "arch": cur_arch,
        "expected_sha256": cp["sha256"] if custom_active else want,
        "supported": bool(want),
        "pins_valid": verify_pins()["ok"],
        "path": p,
        "present": present,
        "sha256": got or "",
        "pinned": pinned,
        "custom_active": custom_active,
        "mismatch": bool(present and want and not pinned),
    }


class _GitHubHTTPSRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Allow HTTPS redirects only to official GitHub release hosts (blocks http:// and SSRF redirects)."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        u = urlsplit(newurl)
        host = (u.hostname or "").lower()
        if u.scheme != "https" or not (host == "github.com" or host == "api.github.com" or
                                       host.endswith(".githubusercontent.com")):
            raise urllib.error.URLError("disallowed redirect origin: %s" % host)
        new_req = super().redirect_request(req, fp, code, msg, headers, newurl)
        if new_req is not None and hasattr(req, "_kaskad_deadline"):
            new_req._kaskad_deadline = req._kaskad_deadline
        return new_req


def _default_urlopen(req, timeout=10.0):
    ctx = ssl.create_default_context()
    end = getattr(req, "_kaskad_deadline", None)
    if type(end) not in (int, float):
        end = time.monotonic() + max(0.5, float(timeout))
    left = end - time.monotonic()
    if left <= 0:
        raise socket.timeout("timed out")
    opener = urllib.request.build_opener(
        socks.deadline_https_handler(end, context=ctx),
        _GitHubHTTPSRedirectHandler(),
    )
    return opener.open(req, timeout=max(0.05, min(float(timeout), left)))


def _read_bounded(resp, max_bytes, deadline=None):
    chunks = []
    total = 0
    read_fn = socks._pick_read(resp)
    has_deadline = type(deadline) in (int, float)
    while True:
        if has_deadline and time.monotonic() > deadline:
            raise socket.timeout("timed out")
        chunk = read_fn(min(65536, max_bytes - total + 1))
        if not chunk:
            break
        if isinstance(chunk, str):
            chunk = chunk.encode("utf-8")
        total += len(chunk)
        if total > max_bytes:
            raise KaskadError("Xray download exceeded size limit (%d bytes)" % max_bytes)
        chunks.append(chunk)
    return b"".join(chunks)


def parse_dgst_sha256(dgst_text):
    """Strictly extract lowercase 64-hex SHA2-256 digest from official Xray ``.dgst`` text."""
    if isinstance(dgst_text, bytes):
        try:
            dgst_text = dgst_text.decode("utf-8")
        except UnicodeDecodeError:
            raise KaskadError("Invalid UTF-8 in Xray .dgst file")
    if not isinstance(dgst_text, str):
        raise KaskadError("Invalid Xray .dgst payload")
    matches = [m.group(1).lower() for m in _DGST_SHA256_RE.finditer(dgst_text.replace("\r\n", "\n"))]
    if not matches or len(set(matches)) != 1:
        raise KaskadError("Missing or ambiguous SHA2-256 entry in Xray .dgst")
    digest = matches[0]
    if not _SHA256_RE.match(digest):
        raise KaskadError("Malformed SHA2-256 digest in Xray .dgst")
    return digest


def core_status(runner=None):
    """Return structured Xray core status, active version, custom pin state, and rollback availability."""
    cur_arch = arch()
    p = paths.egress_xray()
    present = os.path.isfile(p) and not os.path.islink(p) and os.access(p, os.X_OK)
    sha = file_sha256(p) if present else None
    cp = load_custom_pin(cur_arch)
    base_sha = XRAY_SHA256.get(cur_arch) or ""
    custom_active = bool(cp and sha and sha == cp["sha256"])
    if custom_active:
        cur_ver = cp["version"]
    elif sha and base_sha and sha == base_sha:
        cur_ver = XRAY_VERSION
    elif present:
        r = runner or sysrun.default_runner()
        res = r.run([p, "version"], timeout=5)
        vt = parse_version((res.out or "") + "\n" + (res.err or "")) if res.ok else None
        cur_ver = ("%d.%d.%d" % vt) if vt else ""
    else:
        cur_ver = ""
    prev = prev_binary_path()
    prev_sha = (file_sha256(prev) if (os.path.isfile(prev) and not os.path.islink(prev)) else None)
    rollback_ver = _rollback_version(prev_sha, cp, base_sha, sha)
    activation = core_activation()
    return {
        "ok": True,
        "current_version": cur_ver,
        "pinned_version": XRAY_VERSION,
        "custom_active": custom_active,
        "can_rollback": bool(rollback_ver),
        "rollback_version": rollback_ver,
        "sha256_verified": bool(custom_active or (sha and sha == base_sha)),
        "restart_pending": activation.get("state") == "pending",
        "restart_id": activation.get("id", ""),
        "restart_warning": core_warning(activation),
        "arch": cur_arch,
        "sha256": sha or "",
        "binary_present": bool(present),
        "updated_at": (cp.get("updated_at") or None) if custom_active else None,
    }


def check_latest_release(timeout=10.0, urlopen=None, with_releases=False):
    """Check official XTLS/Xray-core latest release over HTTPS and verify matching arch asset + .dgst.
    ``with_releases`` — also ``releases``: the last stable ones for the version picker (``recent_releases``)."""
    cur_arch = arch()
    asset_name = XRAY_RELEASE_ASSETS.get(cur_arch)
    if not asset_name:
        raise KaskadError("Unsupported architecture for Xray core update: %s" % cur_arch)
    open_fn = urlopen or _default_urlopen
    end = time.monotonic() + max(0.5, float(timeout))
    req = urllib.request.Request(
        GITHUB_LATEST_RELEASE_URL,
        headers={"Accept": "application/vnd.github+json", "User-Agent": "Kaskad-GW"},
    )
    req._kaskad_deadline = end
    try:
        with open_fn(req, timeout=timeout) as resp:
            raw = _read_bounded(resp, XRAY_MAX_API_BYTES, deadline=end)
    except KaskadError:
        raise
    except Exception as e:
        raise KaskadError("Failed to query Xray releases: %s" % e)
    try:
        doc = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as e:
        raise KaskadError("Invalid JSON from GitHub releases API: %s" % e)
    if not isinstance(doc, dict):
        raise KaskadError("Unexpected GitHub release payload")
    tag = str(doc.get("tag_name") or "").strip()
    m = _TAG_VER_RE.match(tag)
    if not m:
        raise KaskadError("Invalid Xray release tag: %r" % tag[:32])
    ver = m.group(1)
    if not _supported_version(ver):
        raise KaskadError(tr("gw_xray.core.minimum", v=XRAY_VERSION), code=USAGE)
    assets = doc.get("assets") if isinstance(doc.get("assets"), list) else []
    by_name = {}
    for item in assets:
        if isinstance(item, dict) and isinstance(item.get("name"), str) and isinstance(item.get("browser_download_url"), str):
            by_name[item["name"]] = item["browser_download_url"]
    dgst_name = asset_name + ".dgst"
    zip_url = by_name.get(asset_name) or ""
    dgst_url = by_name.get(dgst_name) or ""
    if (not zip_url.startswith(GITHUB_DOWNLOAD_PREFIX) or not dgst_url.startswith(GITHUB_DOWNLOAD_PREFIX)):
        raise KaskadError("Official release assets %s / %s not found for v%s" % (asset_name, dgst_name, ver))
    st = core_status()
    cur = st["current_version"] or XRAY_VERSION
    vt_latest = parse_version(ver)
    vt_cur = parse_version(cur) or (0, 0, 0)
    return {
        "ok": True,
        "latest_version": ver,
        "current_version": cur,
        "update_available": bool(vt_latest and vt_latest > vt_cur),
        "asset_name": asset_name,
        "published_at": str(doc.get("published_at") or ""),
        **({"releases": recent_releases(timeout=timeout, urlopen=open_fn)} if with_releases else {}),
    }


GITHUB_RELEASES_URL = "https://api.github.com/repos/XTLS/Xray-core/releases?per_page=10"
XRAY_MAX_LIST_BYTES = 8 * 1024 * 1024
RECENT_RELEASES = 5


def recent_releases(timeout=10.0, urlopen=None, limit=RECENT_RELEASES):
    """The last ``limit`` stable (not draft, not prerelease) releases carrying this arch's zip + .dgst, newest first:
    [{"version", "published_at"}]; [] on any failure — the picker only offers, ``update_core`` still verifies the
    .dgst SHA-256 and runs ``xray run -test`` for whatever version is picked."""
    asset_name = XRAY_RELEASE_ASSETS.get(arch())
    if not asset_name:
        return []
    end = time.monotonic() + max(0.5, float(timeout))
    req = urllib.request.Request(GITHUB_RELEASES_URL,
                                 headers={"Accept": "application/vnd.github+json", "User-Agent": "Kaskad-GW"})
    req._kaskad_deadline = end
    try:
        with (urlopen or _default_urlopen)(req, timeout=timeout) as resp:
            doc = json.loads(_read_bounded(resp, XRAY_MAX_LIST_BYTES, deadline=end).decode("utf-8"))
    except Exception:                                    # KaskadError, network, JSON: no list, the check still answers
        return []
    out = []
    for rel in doc if isinstance(doc, list) else ():
        if not isinstance(rel, dict) or rel.get("draft") or rel.get("prerelease"):
            continue
        m = _TAG_VER_RE.match(str(rel.get("tag_name") or "").strip())
        assets = rel.get("assets")
        if not m or not _supported_version(m.group(1)) or not isinstance(assets, list):
            continue
        names = {a["name"] for a in assets if isinstance(a, dict) and isinstance(a.get("name"), str)}
        if asset_name in names and asset_name + ".dgst" in names:
            out.append({"version": m.group(1), "published_at": str(rel.get("published_at") or "")[:32]})
        if len(out) >= limit:
            break
    return out


# The owner's switch «Проверять обновления ядра раз в неделю» (решение владельца 11.12): off by default (no calls to
# GitHub nobody asked for). /etc/kaskad/egress/xray-prefs.json, 0600: {"auto_check", "last_check", "latest", "notified"}.
WEEK = 7 * 86400
_PREFS_DEFAULT = {"auto_check": False, "last_check": 0, "latest": "", "notified": ""}


def prefs_path():
    return os.path.join(os.path.dirname(paths.egress_xray()), "xray-prefs.json")


def load_prefs():
    """The switch and the last weekly check, read softly (a broken file — the defaults)."""
    out = dict(_PREFS_DEFAULT)
    try:
        fd = os.open(prefs_path(), os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
        with os.fdopen(fd, "r", encoding="utf-8") as f:
            doc = json.loads(f.read(4097)[:4096])
    except (OSError, ValueError, UnicodeError):
        return out
    if isinstance(doc, dict):
        out["auto_check"] = doc.get("auto_check") is True
        lc = doc.get("last_check")
        out["last_check"] = int(lc) if isinstance(lc, (int, float)) and not isinstance(lc, bool) and lc > 0 else 0
        for k in ("latest", "notified"):
            v = doc.get(k)
            out[k] = v if isinstance(v, str) and _STRICT_VER_RE.match(v) else ""
    return out


def save_prefs(**kw):
    """Write the known keys over the current ones (0600, atomic). -> the prefs now."""
    cur = load_prefs()
    cur.update((k, v) for k, v in kw.items() if k in _PREFS_DEFAULT)
    folder = os.path.dirname(prefs_path())
    if os.path.islink(folder):
        raise KaskadError("Refusing symlinked egress directory")
    os.makedirs(folder, 0o700, exist_ok=True)
    util.atomic_write(prefs_path(), util.json_text(cur), 0o600)
    return cur


def weekly_news(now=None, urlopen=None):
    """The weekly check of the switch: -> (new version, current version) once per new version, else (None, None).
    The week is claimed before the network (two rounds never check twice); a failed check waits a week too."""
    p = load_prefs()
    now = time.time() if now is None else now
    if not p["auto_check"] or 0 <= now - p["last_check"] < WEEK:
        return None, None
    save_prefs(last_check=int(now))
    try:
        rel = check_latest_release(urlopen=urlopen)
    except KaskadError:
        return None, None
    ver = rel["latest_version"] if rel.get("update_available") else ""
    save_prefs(latest=ver)
    if ver and ver != p["notified"]:
        return ver, rel.get("current_version") or XRAY_VERSION
    return None, None


def mark_notified(ver):
    save_prefs(notified=ver)


def _sync_run_binary_from(src_path):
    """Atomically sync ``run_binary()`` (/opt/kaskad/gw/xray) if its parent directory or file exists."""
    dst = run_binary()
    folder = os.path.dirname(dst)
    if not os.path.isdir(folder) and not os.path.lexists(dst):
        return False
    src_st = os.stat(src_path)
    os.makedirs(folder, 0o755, exist_ok=True)
    tmp = dst + ".new"
    shutil.copyfile(src_path, tmp)
    os.chmod(tmp, 0o755)
    os.utime(tmp, (src_st.st_atime, src_st.st_mtime))
    os.replace(tmp, dst)
    return True


@contextlib.contextmanager
def _core_lock(finishing=False):
    """Serialize with gateway apply AND install.sh's egress_ensure_xray. Never wait on a shell download."""
    import fcntl
    lock = _lock(60)
    if lock is None:
        raise LockedError(tr("gw_xray.core.busy"))
    try:
        folder = os.path.dirname(paths.egress_xray())
        if os.path.islink(folder):
            raise KaskadError("Refusing symlinked egress directory")
        os.makedirs(folder, 0o700, exist_ok=True)
        with os.fdopen(os.open(os.path.join(folder, ".xray.lock"), os.O_RDWR | os.O_CREAT |
                               getattr(os, "O_NOFOLLOW", 0), 0o600), "r+") as guard:
            try:
                fcntl.flock(guard, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise LockedError(tr("gw_xray.core.busy"))
            if not finishing and core_activation().get("state") == "pending":
                raise LockedError(tr("gw_xray.core.busy"))
            yield
    finally:
        _unlock(lock)


def core_activation_path():
    return os.path.join(paths.gw_run_dir(), "xray-core-activation.json")


def core_activation():
    """The most recent core switch. A panel killed before its callback must not leave a permanent lock."""
    doc = _read_config(core_activation_path()) or {}
    if doc.get("state") == "pending" and not 0 <= time.time() - doc.get("at", 0) < 180:
        doc["state"] = "failed"
    return doc


def core_warning(doc):
    if doc.get("state") == "restored":
        return tr("gw_xray.core.restored", v=doc["version"])
    if doc.get("state") == "failed":
        return tr("gw_xray.core.failed")
    return ""


def _save_activation(doc):
    util.ensure_run_dir(paths.gw_run_dir())
    util.atomic_write(core_activation_path(), util.json_text(doc), 0o600)


def _restart_xray_units(runner, units):
    # Try every originally live unit, even when another one failed and systemd now calls it inactive.
    failed = []
    for unit in units:
        res = runner.run(["systemctl", "restart", unit])
        if not res.ok or not gsys.unit_active(runner, unit):
            failed.append(unit)
        elif unit == UNIT:
            _LAST_BO["gw_all"] = ""
            _front().after_xray(runner)
    if failed:
        raise KaskadError("Failed to restart " + ", ".join(failed))


def _finish_core_locked(runner, doc):
    units = [unit for unit in (UNIT, EGRESS_UNIT) if gsys.unit_active(runner, unit)]
    fallback = doc.pop("rollback_source", None)
    try:
        _restart_xray_units(runner, units)
    except Exception as err:
        util.log_action("Xray core restart failed (%s)" % type(err).__name__)
        doc["state"] = "failed"
        if doc["update"] or fallback:
            try:
                if doc["update"]:
                    doc["version"] = _restore_core_locked()
                else:
                    _install_rollback_copy(_rollback_source_path(), fallback["sha256"], fallback["pin"])
                    doc["version"] = fallback["version"]
                _sync_configs_for_core_locked(runner, paths.egress_xray(), doc["version"], test=False)
                _restart_xray_units(runner, units)
                doc["state"] = "restored"
            except Exception as recovery:
                util.log_action("Xray core recovery failed (%s)" % type(recovery).__name__)
        _save_activation(doc)
        message = core_warning(doc)
        util.log_action(message)
        raise KaskadError(message) from err
    finally:
        if fallback:
            with contextlib.suppress(FileNotFoundError):
                os.unlink(_rollback_source_path())
    if not doc["update"]:
        # A failed rollback leaves the same verified target available for another attempt.
        with contextlib.suppress(FileNotFoundError):
            os.unlink(prev_binary_path())
    doc["state"] = "ok"
    _save_activation(doc)
    return UNIT in units, EGRESS_UNIT in units


def _activate_core_locked(runner, restart, update, rollback_source=None):
    doc = {"id": os.urandom(12).hex(), "state": "pending", "update": update,
           "at": time.time(), "sha256": file_sha256(paths.egress_xray())}
    if rollback_source:
        doc["rollback_source"] = rollback_source
    _save_activation(doc)
    return _finish_core_locked(runner, doc) if restart else (None, None)


def finish_core_restart(runner, restart_id):
    """The HTTPS response has left. An old or repeated callback must never roll back a newer installation."""
    with _core_lock(finishing=True):
        doc = core_activation()
        if not restart_id or doc.get("id") != restart_id or doc.get("state") != "pending":
            return
        if not doc.get("sha256") or doc["sha256"] != file_sha256(paths.egress_xray()):
            doc["state"] = "failed"
            _save_activation(doc)
            raise KaskadError(core_warning(doc))
        _finish_core_locked(runner, doc)


def ensure_reality_min_client_ver(inbounds):
    """Ensure ``"minClientVer": ""`` is explicitly present on server REALITY inbounds so Xray > 26.3.27
    never cuts off mihomo (FlClash / Clash Verge / Karing sending 1.8.2)."""
    changed = False
    for ib in inbounds or ():
        if not isinstance(ib, dict):
            continue
        ss = ib.get("streamSettings")
        if not isinstance(ss, dict) or ss.get("security") != "reality":
            continue
        rs = ss.get("realitySettings")
        if isinstance(rs, dict) and "minClientVer" not in rs:
            rs["minClientVer"] = ""
            changed = True
    return changed


def update_core(runner=None, target_version=None, timeout=120.0, urlopen=None, restart=True):
    """Safely download, verify (.dgst SHA2-256), zip-bomb-guard extract, config-test, backup, and activate Xray core."""
    r = runner or sysrun.default_runner()
    cur_arch = arch()
    asset_name = XRAY_RELEASE_ASSETS.get(cur_arch)
    if not asset_name:
        raise KaskadError("Unsupported architecture for Xray core update: %s" % cur_arch)
    open_fn = urlopen or _default_urlopen
    if target_version is None or (isinstance(target_version, str) and not target_version.strip()):
        rel = check_latest_release(timeout=min(float(timeout), 15.0), urlopen=open_fn)
        ver = rel["latest_version"]
    else:
        if not isinstance(target_version, str):
            raise KaskadError("Invalid target_version", code=USAGE)
        raw_ver = target_version.strip()
        if raw_ver.startswith("v"):
            raw_ver = raw_ver[1:]
        if not _STRICT_VER_RE.match(raw_ver):
            raise KaskadError("Invalid Xray target version: %r" % target_version[:32], code=USAGE)
        ver = raw_ver
    if not _supported_version(ver):
        raise KaskadError(tr("gw_xray.core.minimum", v=XRAY_VERSION), code=USAGE)
    zip_url = "%sv%s/%s" % (GITHUB_DOWNLOAD_PREFIX, ver, asset_name)
    dgst_url = zip_url + ".dgst"
    for u in (zip_url, dgst_url):
        sp = urlsplit(u)
        if (not u.startswith(GITHUB_DOWNLOAD_PREFIX) or sp.scheme != "https" or
                sp.netloc != "github.com" or ".." in sp.path):
            raise KaskadError("Disallowed Xray download URL", code=USAGE)
    eg_dir = os.path.dirname(paths.egress_xray())
    if os.path.islink(eg_dir):
        raise KaskadError("Refusing symlinked egress directory")
    os.makedirs(eg_dir, 0o700, exist_ok=True)
    td = tempfile.mkdtemp(prefix=".xray-upd-", dir=eg_dir)
    tmp_cfg = None
    try:
        dgst_t = min(float(timeout), 30.0)
        dgst_end = time.monotonic() + max(0.5, dgst_t)
        req_dgst = urllib.request.Request(dgst_url, headers={"User-Agent": "Kaskad-GW"})
        req_dgst._kaskad_deadline = dgst_end
        try:
            with open_fn(req_dgst, timeout=dgst_t) as resp:
                dgst_raw = _read_bounded(resp, XRAY_MAX_DGST_BYTES, deadline=dgst_end)
        except KaskadError:
            raise
        except Exception as e:
            raise KaskadError("Failed to download Xray .dgst: %s" % e)
        expected_zip_sha = parse_dgst_sha256(dgst_raw)

        zip_path = os.path.join(td, asset_name)
        zip_end = time.monotonic() + max(1.0, float(timeout))
        req_zip = urllib.request.Request(zip_url, headers={"User-Agent": "Kaskad-GW"})
        req_zip._kaskad_deadline = zip_end
        h_zip = hashlib.sha256()
        total_zip = 0
        try:
            with open_fn(req_zip, timeout=float(timeout)) as resp, open(zip_path, "wb") as zout:
                read_fn = socks._pick_read(resp)
                while True:
                    if time.monotonic() > zip_end:
                        raise socket.timeout("timed out")
                    chunk = read_fn(65536)
                    if not chunk:
                        break
                    total_zip += len(chunk)
                    if total_zip > XRAY_MAX_ZIP_BYTES:
                        raise KaskadError("Xray archive exceeded %d MB limit" % (XRAY_MAX_ZIP_BYTES >> 20))
                    h_zip.update(chunk)
                    zout.write(chunk)
        except KaskadError:
            raise
        except Exception as e:
            raise KaskadError("Failed to download Xray archive: %s" % e)
        got_zip_sha = h_zip.hexdigest()
        if got_zip_sha != expected_zip_sha:
            raise KaskadError("Xray archive SHA-256 mismatch (expected %s, got %s)" % (expected_zip_sha, got_zip_sha))

        tmp_xray = os.path.join(td, "xray")
        h_bin = hashlib.sha256()
        total_bin = 0
        try:
            with zipfile.ZipFile(zip_path, "r") as zf:
                infos = [zi for zi in zf.infolist() if zi.filename == "xray"]
                if len(infos) != 1:
                    raise KaskadError("Archive does not contain a top-level xray binary")
                zi = infos[0]
                unix_mode = (zi.external_attr >> 16) & 0o170000
                if unix_mode == 0o120000:
                    raise KaskadError("Refusing symlinked xray entry in archive")
                if zi.file_size <= 0 or zi.file_size > XRAY_MAX_BINARY_BYTES:
                    raise KaskadError("Invalid xray binary size in archive: %d" % zi.file_size)
                with zf.open(zi, "r") as src, open(tmp_xray, "wb") as dst:
                    while True:
                        chunk = src.read(65536)
                        if not chunk:
                            break
                        total_bin += len(chunk)
                        if total_bin > XRAY_MAX_BINARY_BYTES:
                            raise KaskadError("Extracted xray binary exceeded 120 MB cap")
                        h_bin.update(chunk)
                        dst.write(chunk)
                    dst.flush()
                    os.fsync(dst.fileno())
        except KaskadError:
            raise
        except (zipfile.BadZipFile, OSError) as e:
            raise KaskadError("Invalid Xray zip archive: %s" % e)
        if total_bin <= 0:
            raise KaskadError("Extracted xray binary is empty")
        os.chmod(tmp_xray, 0o755)
        bin_sha = h_bin.hexdigest()

        ver_res = r.run([tmp_xray, "version"], timeout=15)
        if not ver_res.ok:
            raise KaskadError("Downloaded xray failed 'version' check (rc=%d)" % ver_res.rc)
        reported_vt = parse_version((ver_res.out or "") + "\n" + (ver_res.err or ""))
        if not reported_vt:
            raise KaskadError("Downloaded xray did not report a version")
        if reported_vt != parse_version(ver):
            raise KaskadError("Downloaded xray reported version %s instead of %s" % (
                "%d.%d.%d" % reported_vt, ver))

        with _core_lock():
            cfg_p = config_path()
            eg_cfg_p = egress_config_path()
            if os.path.islink(cfg_p) or os.path.islink(eg_cfg_p):
                raise KaskadError("Refusing symlinked Xray config path")
            patched_cfg_text = None
            tmp_eg_cfg = None
            patched_eg_text = None
            asset_folder = os.path.dirname(run_binary())
            test_env = {"XRAY_LOCATION_ASSET": asset_folder} if os.path.isdir(asset_folder) else None
            if os.path.isfile(cfg_p):
                cfg_doc = _read_config(cfg_p)
                c_min = ensure_reality_min_client_ver(cfg_doc.get("inbounds")) if isinstance(cfg_doc, dict) else False
                c_ob = adapt_config_for_version(cfg_doc, reported_vt) if isinstance(cfg_doc, dict) else False
                if c_min or c_ob:
                    patched_cfg_text = util.json_text(cfg_doc)
                    tmp_cfg = os.path.join(td, "test.json")
                    util.atomic_write(tmp_cfg, patched_cfg_text, 0o600)
                test_res = r.run([tmp_xray, "run", "-test", "-c", tmp_cfg or cfg_p], timeout=30, env=test_env)
                if not test_res.ok:
                    lines = [ln.strip() for ln in ((test_res.out or "") + "\n" + (test_res.err or "")).splitlines() if ln.strip()]
                    why = util.redact(" | ".join(lines[-3:]) or ("rc=%d" % test_res.rc))
                    raise KaskadError("New Xray %s rejected current config: %s" % (ver, why))
            if os.path.isfile(eg_cfg_p):
                eg_doc = _read_config(eg_cfg_p)
                eg_active = gsys.unit_active(r, EGRESS_UNIT)
                eg_ob = adapt_config_for_version(eg_doc, reported_vt) if isinstance(eg_doc, dict) else False
                if eg_ob or eg_active:
                    if eg_ob:
                        patched_eg_text = json.dumps(eg_doc, indent=2) + "\n"
                        tmp_eg_cfg = os.path.join(td, "egress-test.json")
                        util.atomic_write(tmp_eg_cfg, patched_eg_text, 0o600)
                    eg_res = r.run([tmp_xray, "run", "-test", "-c", tmp_eg_cfg or eg_cfg_p], timeout=30, env=test_env)
                    if not eg_res.ok:
                        if eg_active:
                            lines = [ln.strip() for ln in ((eg_res.out or "") + "\n" + (eg_res.err or "")).splitlines() if ln.strip()]
                            why = util.redact(" | ".join(lines[-3:]) or ("rc=%d" % eg_res.rc))
                            raise KaskadError("New Xray %s rejected egress config: %s" % (ver, why))
                        patched_eg_text = None

            cur_p = paths.egress_xray()
            prev_p = prev_binary_path()
            if os.path.islink(cur_p) or os.path.islink(prev_p) or os.path.islink(custom_pin_path()):
                raise KaskadError("Refusing symlinked Xray binary or pin path")
            prev_sha, prev_ver = "", ""
            if os.path.isfile(cur_p):
                prev_sha = file_sha256(cur_p) or ""
                old_cp = load_custom_pin(cur_arch)
                if old_cp and prev_sha == old_cp["sha256"]:
                    prev_ver = old_cp["version"]
                elif prev_sha == XRAY_SHA256.get(cur_arch):
                    prev_ver = XRAY_VERSION
                if prev_sha == bin_sha:
                    # A repeat installation must not replace the last distinct release with itself.
                    prev_sha = file_sha256(prev_p) or ""
                    prev_ver = _rollback_version(prev_sha, old_cp, XRAY_SHA256.get(cur_arch), bin_sha)
                    if not prev_ver:
                        prev_sha = ""
                else:
                    tmp_prev = os.path.join(td, "prev")
                    shutil.copyfile(cur_p, tmp_prev)
                    os.chmod(tmp_prev, 0o755)
                    os.replace(tmp_prev, prev_p)
            if tmp_cfg and patched_cfg_text is not None and os.path.isfile(tmp_cfg):
                os.replace(tmp_cfg, cfg_p)
                tmp_cfg = None
            if tmp_eg_cfg and patched_eg_text is not None and os.path.isfile(tmp_eg_cfg):
                os.replace(tmp_eg_cfg, eg_cfg_p)
                tmp_eg_cfg = None
            os.replace(tmp_xray, cur_p)
            _pinned_cache.clear()
            _ver_cache.clear()
            _sync_run_binary_from(cur_p)
            bp = egress_built_path()
            if os.path.isfile(eg_cfg_p) and os.path.isfile(bp) and not os.path.islink(bp):
                with contextlib.suppress(OSError):
                    util.atomic_write(bp, bin_sha + "\n", 0o644)
            pin_doc = {
                "version": ver,
                "arch": cur_arch,
                "sha256": bin_sha,
                "prev_version": prev_ver,
                "prev_sha256": prev_sha,
                "updated_at": util.now_iso(),
            }
            util.atomic_write(custom_pin_path(), util.json_text(pin_doc), 0o600)
            gw_restarted, egress_restarted = _activate_core_locked(r, restart, update=True)
            st = core_status(r)
    finally:
        if tmp_cfg:
            try:
                os.unlink(tmp_cfg)
            except OSError:
                pass
        shutil.rmtree(td, ignore_errors=True)
    st.update(restarted=gw_restarted, egress_restarted=egress_restarted, previous_version=prev_ver)
    return st


def _rollback_version(prev_sha, cp, base_sha, current_sha):
    if prev_sha == current_sha:
        return ""
    if prev_sha and prev_sha == base_sha:
        return XRAY_VERSION
    if prev_sha and cp and prev_sha == cp["prev_sha256"] and _supported_version(cp["prev_version"]):
        return cp["prev_version"]
    return ""


def _rollback_source_path():
    return paths.egress_xray() + ".rollback"


def _install_rollback_copy(source, expected_sha, pin):
    """Verify the staged bytes again, including when resuming after an HTTPS response."""
    cur_p, pin_p = paths.egress_xray(), custom_pin_path()
    if os.path.islink(source) or not os.path.isfile(source) or os.path.islink(cur_p) or os.path.islink(pin_p):
        raise KaskadError("Invalid Xray rollback path")
    with tempfile.TemporaryDirectory(prefix=".xray-rb-", dir=os.path.dirname(cur_p)) as td:
        tmp_rb = os.path.join(td, "xray")
        shutil.copyfile(source, tmp_rb)
        os.chmod(tmp_rb, 0o755)
        if file_sha256(tmp_rb) != expected_sha:
            raise KaskadError("Xray rollback copy failed SHA-256 verification")
        os.replace(tmp_rb, cur_p)
    _pinned_cache.clear()
    _ver_cache.clear()
    _sync_run_binary_from(cur_p)
    if pin:
        util.atomic_write(pin_p, util.json_text(pin), 0o600)
    else:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(pin_p)


def _sync_configs_for_core_locked(runner, xray_bin, target_ver, test=True, err_prefix="Rollback Xray"):
    """Adapt gateway ``xray.json`` and bot ``egress/config.json`` to ``target_ver`` under ``_core_lock``, running
    ``xray -test`` when ``test`` is True and any outbound changed before atomically replacing the config files."""
    cfg_p = config_path()
    eg_p = egress_config_path()
    if os.path.islink(cfg_p) or os.path.islink(eg_p):
        raise KaskadError("Refusing symlinked Xray config path")
    eg_dir = os.path.dirname(paths.egress_xray())
    os.makedirs(eg_dir, 0o700, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".xray-cfg-", dir=eg_dir) as td:
        tmp_gw = None
        tmp_eg = None
        asset_folder = os.path.dirname(run_binary())
        test_env = {"XRAY_LOCATION_ASSET": asset_folder} if os.path.isdir(asset_folder) else None
        if os.path.isfile(cfg_p):
            cfg_doc = _read_config(cfg_p)
            if isinstance(cfg_doc, dict):
                c1 = ensure_reality_min_client_ver(cfg_doc.get("inbounds"))
                c2 = adapt_config_for_version(cfg_doc, target_ver)
                if c1 or c2:
                    tmp_gw = os.path.join(td, "gw-sync.json")
                    util.atomic_write(tmp_gw, util.json_text(cfg_doc), 0o600)
                    if test:
                        res = runner.run([xray_bin, "-test", "-c", tmp_gw], timeout=30, env=test_env)
                        if not res.ok:
                            lines = [ln.strip() for ln in ((res.out or "") + "\n" + (res.err or "")).splitlines() if ln.strip()]
                            why = util.redact(" | ".join(lines[-3:]) or ("rc=%d" % res.rc))
                            raise KaskadError("%s %s rejected current config: %s" % (err_prefix, target_ver, why))
        if os.path.isfile(eg_p):
            eg_doc = _read_config(eg_p)
            if isinstance(eg_doc, dict) and adapt_config_for_version(eg_doc, target_ver):
                tmp_eg = os.path.join(td, "eg-sync.json")
                util.atomic_write(tmp_eg, json.dumps(eg_doc, indent=2) + "\n", 0o600)
                if test:
                    res = runner.run([xray_bin, "-test", "-c", tmp_eg], timeout=30, env=test_env)
                    if not res.ok:
                        if gsys.unit_active(runner, EGRESS_UNIT):
                            lines = [ln.strip() for ln in ((res.out or "") + "\n" + (res.err or "")).splitlines() if ln.strip()]
                            why = util.redact(" | ".join(lines[-3:]) or ("rc=%d" % res.rc))
                            raise KaskadError("%s %s rejected egress config: %s" % (err_prefix, target_ver, why))
                        tmp_eg = None
        if tmp_gw and os.path.isfile(tmp_gw):
            os.replace(tmp_gw, cfg_p)
        if tmp_eg and os.path.isfile(tmp_eg):
            os.replace(tmp_eg, eg_p)
        bsha = file_sha256(xray_bin)
        bp = egress_built_path()
        if bsha and os.path.isfile(eg_p) and os.path.isfile(bp) and not os.path.islink(bp):
            with contextlib.suppress(OSError):
                util.atomic_write(bp, bsha + "\n", 0o644)


def _restore_core_locked(rollback_source=None):
    """Only restore a verified baseline or a previously approved version. Called with both locks held."""
    cur_arch = arch()
    cur_p = paths.egress_xray()
    prev_p = prev_binary_path()
    pin_p = custom_pin_path()
    if os.path.islink(prev_p) or not os.path.isfile(prev_p):
        raise KaskadError("No previous Xray binary available for rollback")
    if os.path.islink(cur_p) or os.path.islink(pin_p):
        raise KaskadError("Refusing symlinked Xray binary or pin path")
    prev_sha = file_sha256(prev_p)
    base_sha = XRAY_SHA256.get(cur_arch) or ""
    cp = load_custom_pin(cur_arch)
    cur_sha = file_sha256(cur_p)
    version = _rollback_version(prev_sha, cp, base_sha, cur_sha)
    if not version:
        raise KaskadError("Previous Xray binary failed SHA-256 verification")
    if rollback_source is not None and cur_sha:
        # Keep a link to the running inode until *both* restarts succeed. Only a trusted
        # source may be reactivated if the target fails; never approve an unknown binary.
        active_pin = cp if cp and cur_sha == cp["sha256"] else None
        if active_pin or cur_sha == base_sha:
            with contextlib.suppress(FileNotFoundError):
                os.unlink(_rollback_source_path())
            os.link(cur_p, _rollback_source_path())
            rollback_source.update(sha256=cur_sha, pin=active_pin,
                                   version=active_pin["version"] if active_pin else XRAY_VERSION)
    pin_doc = None
    if prev_sha != base_sha:
        pin_doc = {"version": version, "arch": cur_arch, "sha256": prev_sha, "prev_version": "",
                   "prev_sha256": "", "updated_at": util.now_iso()}
    _install_rollback_copy(prev_p, prev_sha, pin_doc)
    if rollback_source is None:
        os.unlink(prev_p)
    return version


def rollback_core(runner=None, restart=True):
    r = runner or sysrun.default_runner()
    with _core_lock():
        source = {}
        restored_ver = _restore_core_locked(source)
        try:
            _sync_configs_for_core_locked(r, paths.egress_xray(), restored_ver, test=True)
        except Exception:
            if source.get("sha256") and os.path.isfile(_rollback_source_path()):
                with contextlib.suppress(Exception):
                    _install_rollback_copy(_rollback_source_path(), source["sha256"], source.get("pin"))
                with contextlib.suppress(FileNotFoundError):
                    os.unlink(_rollback_source_path())
            raise
        gw_restarted, egress_restarted = _activate_core_locked(r, restart, update=False, rollback_source=source)
        st = core_status(r)
    st.update(restarted=gw_restarted, egress_restarted=egress_restarted)
    return st


def _fetch_stamp():
    return os.path.join(paths.gw_run_dir(), "xray-fetch.stamp")


def ensure_binary(runner, force=False):
    """xray for the gateway — SOCKS5 and the VLESS exits need it — even on a server where «Прокси для API
    Telegram» never ran (no pool, no /etc/kaskad/egress): Kaskad's own xray of the pinned release (XRAY_SHA256), else
    the egress downloader ``gokaskad --egress-ensure-xray`` (the pinned release of XTLS/Xray-core, SHA-256 checked;
    into /etc/kaskad/egress/xray; an own xray of another version is replaced only if the new one accepts the current
    settings — else it stays). A download that failed is tried again after FETCH_RETRY (``force``: now). Returns the
    path (an own xray of another version when the pinned one could not come); KaskadError — for people — when there
    is no own xray at all."""
    b = binary(runner)
    if b and is_pinned(b):
        return b
    stamp = _fetch_stamp()
    try:
        age = time.time() - os.stat(stamp).st_mtime
    except OSError:
        age = None
    why = ("gw_xray.why.recent", {}, None)     # (key, kw, words of the script): the journal and the person, each in its own
    if b and not force and age is not None and age < FETCH_RETRY:
        return b                                # tried a moment ago: the own xray of another version goes on
    if force or age is None or age >= FETCH_RETRY:
        res = runner.run([exits._script(runner), "--egress-ensure-xray"], timeout=FETCH_TIMEOUT)
        had, b = b, binary(runner)
        if b and is_pinned(b):
            try:
                os.unlink(stamp)
            except OSError:
                pass
            util.log_tr("gw_xray.log.fetched", path=b)
            return b
        if b:                                   # the own xray stays (no network, or the new one refused the settings)
            try:
                util.atomic_write(stamp, "%d\n" % res.rc, 0o600)
            except OSError:
                pass
            if not had:
                util.log_tr("gw_xray.log.fetched", path=b)
            return b
        lines = [ln.strip() for ln in (res.err + "\n" + res.out).splitlines() if ln.strip()]
        why = (None, None, util.redact(lines[-1][:200])) if lines else ("gw_xray.why.code", {"rc": res.rc}, None)
        try:
            util.atomic_write(stamp, "%d\n" % res.rc, 0o600)
        except OSError:
            pass
        with util.journal_lang():
            util.log_action(tr("gw_xray.log.fetch_failed", why=_words(why)))
    raise KaskadError(tr("gw_xray.no_xray_fetch", why=_words(why)))


def _words(why):
    """The words of a reason (key, kw, words of a program) in the language of the moment."""
    key, kw, raw = why
    return raw if key is None else tr(key, **kw) if kw else tr(key)


def install_binary(runner):
    """Copy the xray binary to /opt/kaskad/gw/xray (0755 root) when it differs (size, mtime). Returns the
    path. A running xray keeps its old file (rename); ``apply`` restarts it on a new copy (``_install_binary``)."""
    return _install_binary(runner)[0]


def _install_binary(runner):
    """-> (path, copied): ``copied`` — the file of the service changed now (the own xray was replaced: 3.3.4 pinned
    version; install.sh tested the current settings with it before)."""
    src = binary(runner)
    if not src:
        raise KaskadError(tr("gw_xray.no_xray"))
    dst = run_binary()
    try:
        s = os.stat(src)
        try:
            d = os.stat(dst)
            if (d.st_size, int(d.st_mtime)) == (s.st_size, int(s.st_mtime)) and (d.st_mode & 0o777) == 0o755:
                return dst, False
        except OSError:
            pass
        had = os.path.exists(dst)
        folder = os.path.dirname(dst)
        if not os.path.isdir(folder):
            os.makedirs(folder, 0o755)
        os.chmod(folder, 0o755)
        tmp = dst + ".new"
        shutil.copyfile(src, tmp)
        os.chmod(tmp, 0o755)
        os.utime(tmp, (s.st_atime, s.st_mtime))
        os.rename(tmp, dst)
    except OSError as e:
        raise KaskadError(tr("gw_xray.copy_failed", path=dst, err=e))
    return dst, had


def ensure_user(runner):
    """The system user ``kaskad-xray`` (no home, no shell); created if missing. Returns its uid."""
    uid = net.xray_uid()
    if uid is not None:
        return uid
    shell = next((s for s in NOLOGIN if os.path.exists(s)), NOLOGIN[0])
    res = runner.run(["useradd", "--system", "--user-group", "--no-create-home", "--home-dir", "/nonexistent",
                      "--shell", shell, USER])
    uid = net.xray_uid()
    if uid is None:
        raise KaskadError(tr("gw_xray.user_failed", user=USER,
                             err=(res.err or res.out or tr("gw_xray.why.code", rc=res.rc)).strip()[:200]))
    util.log_tr("gw_xray.log.user", user=USER, uid=uid)
    return uid


def _adapters(st):
    from . import registry
    for kind in model.enabled_kinds(st):
        ad = registry.get(kind)
        if ad is not None:
            yield kind, ad


def adapter_inbounds(st, sec):
    """Inbounds that enabled adapters add to xray (SOCKS5, VLESS)."""
    out = []
    for _, ad in _adapters(st):
        out.extend(copy.deepcopy(ad.xray_inbounds(st, sec) or []))
    ensure_reality_min_client_ver(out)
    from . import sni443                               # SPEC-TT §5.2 (С1): VLESS of 443 behind the router; off — as is
    return sni443.patch_xray(st, out)


def stats_wanted(st, sec):
    """An adapter that reads xray's per-user counters (``xray_stats``: VLESS) has an inbound in the config now."""
    return any(getattr(ad, "xray_stats", False) and ad.xray_inbounds(st, sec) for _, ad in _adapters(st))


def hot_tags(st, sec):
    """Tags of the inbounds whose users come and go through xray's API (``xray_hot``: VLESS) — in the config now."""
    out = []
    for _, ad in _adapters(st):
        if getattr(ad, "xray_hot", False):
            out.extend(ib.get("tag") for ib in ad.xray_inbounds(st, sec) or [] if ib.get("tag"))
    return out


def _usable(st, pool_exits):
    return [e for e in pool_exits if exits.parsed(e) and e.get("outbound")
            and model.exit_pref(st, e["id"])["enabled"]]


def dns_via_pool(st, pool_exits):
    """dnsmasq of the node asks xray's dns-in (``dns.apply(via_pool=…)``) only when xray draws dns-in: a usable FOREIGN
    exit (T15 Q4, REV-s1-q4 З1: a node with Russian keys only has no dns-in — the DNS of the node goes as without a
    pool, never to a port nobody listens on)."""
    return any(exits.role_of(e) == "abroad" for e in _usable(st, pool_exits))


def needed(st, sec, pool_exits):
    return bool(_usable(st, pool_exits)) or bool(adapter_inbounds(st, sec))


def _tproxy_inbound(tag, port, sniff=None):
    # no sniffing of names: with IPOnDemand a sniffed domain (SNI, Host) would be resolved and checked INSTEAD of
    # the real destination — a fake SNI would open a private address, and every TLS connection would
    # cost a DNS lookup. No rule of ours routes TPROXY traffic by domain. ``sniff`` (TORRENT-1, the switch
    # «Торрент-трекеры и раздачи»: ``rules.apply.xray_sniff``) names the protocol only — an empty destOverride.
    ib = {"tag": tag, "listen": net.TPROXY_ADDR, "port": port, "protocol": "dokodemo-door",
          "settings": {"network": "tcp,udp", "followRedirect": True},
          "streamSettings": {"sockopt": {"tproxy": "tproxy"}}}
    if sniff:
        ib["sniffing"] = dict(sniff)
    return ib


def _sniffed(inbounds, sniff=None):
    """Attach HTTP/TLS/QUIC domain sniffing with ``routeOnly: False`` (``CLIENT_SNIFF``, SPEC-TT Р-5 safe) to every
    client adapter inbound (SOCKS5, VLESS, Hysteria2, the bridge of TrustTunnel); BitTorrent protocol sniffing runs
    under ``enabled: True`` as well whenever ``sniff`` (TORRENT-1) adds ``xray_bt_rule``."""
    for ib in inbounds:
        if isinstance(ib, dict) and ib.get("protocol") in rules_apply.XRAY_PROTOCOLS:
            ib["sniffing"] = dict(CLIENT_SNIFF, destOverride=list(CLIENT_SNIFF["destOverride"]))
    return inbounds


def _local_dns_outbound(tag, dns_ip, port):
    return {
        "tag": tag,
        "protocol": "freedom",
        "settings": {
            "redirect": "%s:%d" % (dns_ip, port),
            "domainStrategy": LEG_DNS,
            "userLevel": DNS_USER_LEVEL,
            "finalRules": [{"action": "allow", "ip": ["%s/32" % dns_ip], "port": str(port)}],
        },
    }


def _client_dns_outbounds(st):
    """Hardcoded freedom redirects to the gateway's own dnsmasq instances on ``addr.dns_ip(st)`` (10.77.0.1:5354 and
    10.77.0.1:5394): destination IP and port are overwritten unconditionally, never dialing the client's target IP.
    ``finalRules`` explicitly allows the single /32 + port for Xray 26.11+ private-IP guards."""
    from . import dns as dnsd
    dns_ip = net.addr.dns_ip(st)
    return [
        _local_dns_outbound(LOCAL_DNS_TAG, dns_ip, dnsd.PORT),
        _local_dns_outbound(LOCAL_DNS_RU_TAG, dns_ip, dnsd.PORT_RU),
    ]


def _rule_has_open_target(r):
    if not isinstance(r, dict):
        return False
    if r.get("balancerTag"):
        return True
    ot = r.get("outboundTag")
    return ot is not None and ot not in ("block", FAIL_BLOCK)


def _client_dns_plan(st, sec, adapters, extra_tags, pool_tags, target, ru_out,
                     shared_rules=(), users_rules=(), decision=None):
    """Compute plain client ``port: 53`` routing rules (placed above ``blocked_ips``) and whether ``gw-dns-int`` may
    safely route to ``kaskad-gw-dnsru`` (``use_ru_int_dns``) without ever leaking an ``all_exit`` user's domain to
    direct Russian DNS or blackholing ``:53`` / multi-group priority failover rules."""
    if not extra_tags:
        return [], False, []
    from . import dns as dnsd
    extra_set = set(extra_tags)
    ru_ok_node = bool(dnsd.ru_wanted(st) and rules_apply._why(st) is None)
    found = rules_apply.socks_users(st, sec, adapters)
    ru_users = set()
    open_non_ru = False
    chosen_block = {}
    fail_closed = {}
    for t_list, users in found:
        ins = tuple(sorted(t for t in t_list if t in extra_set))
        if not ins:
            continue
        for u, d in users:
            if not model.device_active(st, d):
                continue
            tgt = target(model.route_of(st, d), d)
            if tgt == {"outboundTag": "block"}:
                chosen_block.setdefault(ins, set()).add(u)
                continue
            if ru_ok_node and rules_apply.ru_ok(st, device=d, why=None) and ru_out(d) == "direct":
                ru_users.add(u)
                continue
            if tgt == {"outboundTag": "direct"}:
                continue
            if tgt == {"outboundTag": FAIL_BLOCK}:
                fail_closed.setdefault(ins, set()).add(u)
                continue
            open_non_ru = True
    if fail_closed and (shared_rules or users_rules):
        check_rules = list(shared_rules or ()) + list(users_rules or ())
        for ins in list(fail_closed):
            ins_set = set(ins)
            still_closed = set()
            for u in fail_closed[ins]:
                has_open = any(
                    _rule_has_open_target(r)
                    and u in (r.get("user") or ())
                    and (not r.get("inboundTag") or bool(ins_set & set(r.get("inboundTag") or ())))
                    for r in check_rules
                )
                if has_open:
                    open_non_ru = True
                else:
                    still_closed.add(u)
            if still_closed:
                fail_closed[ins] = still_closed
            else:
                del fail_closed[ins]
    out = []
    if pool_tags and chosen_block:
        for ins, us in sorted(chosen_block.items()):
            if us:
                out.append({"type": "field", "inboundTag": list(ins), "user": sorted(us),
                            "port": 53, "outboundTag": "block"})
    if ru_users:
        out.append({"type": "field", "inboundTag": list(extra_tags), "user": sorted(ru_users),
                    "port": 53, "outboundTag": LOCAL_DNS_RU_TAG})
        ru_udp = []
        for _, ad in adapters:
            udp_fn = getattr(ad, "udp_target", None)
            if not callable(udp_fn):
                continue
            try:
                ibs = ad.xray_inbounds(st, sec) or []
                ut = udp_fn(st, sec, target)
            except Exception:                   # noqa: BLE001 — adapters are other work packages
                continue
            if ut is None or ut in ({"outboundTag": "block"}, {"outboundTag": "direct"}):
                continue
            s_tags = [ib.get("tag") for ib in ibs if isinstance(ib, dict) and ib.get("protocol") == "socks"
                      and ib.get("tag") in extra_set]
            if not s_tags:
                continue
            accs = [u for t_list, us in found if set(s_tags) & set(t_list)
                    for u, dv in us if model.device_active(st, dv)]
            if accs and all(u in ru_users for u in accs):
                ru_udp.extend(s_tags)
        if ru_udp:
            out.append({"type": "field", "inboundTag": sorted(set(ru_udp)), "network": "udp",
                        "port": 53, "outboundTag": LOCAL_DNS_RU_TAG})
    if pool_tags:
        out.append({"type": "field", "inboundTag": list(extra_tags), "port": 53, "outboundTag": LOCAL_DNS_TAG})
    closed_rules = [{"type": "field", "inboundTag": list(ins), "user": sorted(us), "outboundTag": "block"}
                    for ins, us in sorted(chosen_block.items()) if us]
    has_fail_closed = any(bool(us) for us in fail_closed.values())
    closed_rules += [{"type": "field", "inboundTag": list(ins), "user": sorted(us), "outboundTag": FAIL_BLOCK}
                     for ins, us in sorted(fail_closed.items()) if us]
    if ru_users and not open_non_ru:
        for _, ad in adapters:
            udp_fn = getattr(ad, "udp_target", None)
            if not callable(udp_fn):
                continue
            try:
                ibs = ad.xray_inbounds(st, sec) or []
                ut = udp_fn(st, sec, target)
            except Exception:                   # noqa: BLE001 — adapters are other work packages
                continue
            s_tags = [ib.get("tag") for ib in ibs if isinstance(ib, dict) and ib.get("protocol") == "socks"
                      and ib.get("tag") in extra_set and (ib.get("settings") or {}).get("udp")]
            if not s_tags:
                continue
            accs = [u for t_list, us in found if set(s_tags) & set(t_list)
                    for u, dv in us if model.device_active(st, dv)]
            if accs and not all(u in ru_users for u in accs):
                if ut in ({"outboundTag": FAIL_BLOCK}, {"outboundTag": "block"}):
                    closed_rules.append({"type": "field", "inboundTag": sorted(set(s_tags)),
                                         "network": "udp", "outboundTag": ut["outboundTag"]})
                    if ut == {"outboundTag": FAIL_BLOCK}:
                        has_fail_closed = True
                elif ut is not None:
                    open_non_ru = True
    all_xray_ru = bool(ru_users and not open_non_ru)
    gw_all_live = bool(pool_tags and (decision or {}).get("gw_all") not in (None, "block", FAIL_BLOCK))
    use_ru_int_dns = bool(all_xray_ru and (not has_fail_closed or not gw_all_live))
    return out, use_ru_int_dns, (closed_rules if use_ru_int_dns else [])


def _client_dns_rules(st, sec, adapters, extra_tags, pool_tags, target, ru_out):
    return _client_dns_plan(st, sec, adapters, extra_tags, pool_tags, target, ru_out)[0]


def _server_name(e):
    """The hostname of an xray exit's server (None for an IP address or anything odd) — ``exits.outbound_server``:
    ``vnext`` (vless, vmess), ``servers`` (trojan, shadowsocks), ``address`` (hysteria)."""
    host, _ = exits.outbound_server(e.get("outbound"))
    if not host:
        return None
    host = host.strip().lower().rstrip(".")
    return host if _NAME.match(host) and not host.replace(".", "").isdigit() else None


def local_names(usable):
    """Names xray resolves with the node's own resolver: the servers of the xray exits and the observatory's probe
    host — before any leg is up they cannot go through the pool."""
    names = set(n for n in (_server_name(e) for e in usable if exits.is_xray(e)) if n)
    probe = (urlsplit(exits.primary_probe_url()).hostname or "").lower()
    if probe and _NAME.match(probe):
        names.add(probe)
    return sorted(names)


def _v4_addr(v):
    try:
        return bool(v) and ipaddress.ip_address(str(v).strip("[]")).version == 4
    except ValueError:
        return False


def _check_endpoint_family(e):
    """SOCKS and HTTP proxies can have an IPv6-only endpoint in either pool."""
    return exits.is_xray(e) and e.get("proto") != mip.TT_PROTO and (
        exits.role_of(e) == "abroad" or e.get("proto") in proxy_exit.PROTOS)


def _aaaa_only_names(usable, mp=None):
    out = set()
    xsrc = (mp or {}).get("xsrc") or {}
    for e in usable or ():
        if not _check_endpoint_family(e):
            continue
        ob = e.get("outbound")
        src = xsrc.get(e.get("id")) or (ob.get("sendThrough") if isinstance(ob, dict) else None)
        if _v4_addr(src):
            continue
        name = _server_name(e)
        if name and exits.server_family(name) == 6:
            out.add(name)
    return sorted(out)


def vless_xudp_mux(flow=""):
    """XUDP mux config for VLESS outbounds: ``concurrency: -1`` keeps all TCP un-muxed (preserving Vision zero-copy splice
    and ``xcount``), ``xudpConcurrency: 64`` multiplexes UDP ``:53`` bursts over warm streams without worker-rollover
    packet loss, and ``xudpProxyUDP443`` MUST be ``"reject"`` on ``xtls-rprx-vision`` so QUIC ``UDP :443`` remains
    rejected per Vision DPI/congestion specification."""
    return {
        "enabled": True,
        "concurrency": -1,
        "xudpConcurrency": 64,
        "xudpProxyUDP443": "reject" if flow == "xtls-rprx-vision" else "allow",
    }


def _vless_flow(ob):
    s = ob.get("settings") if isinstance(ob, dict) else None
    if not isinstance(s, dict):
        return ""
    if isinstance(s.get("flow"), str):
        return s["flow"]
    vnext = s.get("vnext") or ()
    users = (vnext[0].get("users") if vnext and isinstance(vnext[0], dict) else None) or ()
    flow = users[0].get("flow") if users and isinstance(users[0], dict) else ""
    return str(flow or "")


_UNSAFE_RANDOM_FPS = frozenset(("randomized", "random", "randomizednoalpn"))


def normalize_outbound_fp(ob):
    """Normalize unsafe random uTLS fingerprints (randomized/random) and empty/missing values
    to 'safari' (owner policy; never 'chrome') on outbound realitySettings/tlsSettings."""
    if not isinstance(ob, dict):
        return ob
    ss = ob.get("streamSettings")
    if not isinstance(ss, dict):
        return ob
    proto = str(ob.get("protocol") or "").lower()
    for key in ("realitySettings", "tlsSettings"):
        sec = ss.get(key)
        if not isinstance(sec, dict):
            continue
        if key == "tlsSettings" and proto == "hysteria":
            continue
        raw = sec.get("fingerprint")
        fp = raw.strip() if isinstance(raw, str) else ""
        if not fp or fp.lower() in _UNSAFE_RANDOM_FPS:
            sec["fingerprint"] = "safari"
    return ob


def _outbound_for(e, mp):
    ob = normalize_outbound_fp(copy.deepcopy(xcount.outbound(mip.xray_outbound(e, mp), e)))
    if (isinstance(ob, dict) and ob.get("protocol") == "vless" and "mux" not in ob
            and "multiplex" not in (ob.get("settings") if isinstance(ob.get("settings"), dict) else {})):
        ob["mux"] = vless_xudp_mux(_vless_flow(ob))
    if not isinstance(ob, dict) or not _check_endpoint_family(e):
        return ob
    if _v4_addr(ob.get("sendThrough")):
        return ob
    host, _ = exits.outbound_server(ob)
    if exits.server_family(host) == 6:
        ss = ob.get("streamSettings")
        if isinstance(ss, dict):
            opt = ss.get("sockopt")
            if isinstance(opt, dict) and opt.get("domainStrategy") in ("ForceIPv4", "UseIPv4", None):
                opt["domainStrategy"] = "ForceIPv6"
            elif opt is None:
                ss["sockopt"] = {"domainStrategy": "ForceIPv6"}
    return ob


def dns_config(usable, mp=None):
    servers = []
    names = local_names(usable) if usable else []
    v6_names = _aaaa_only_names(usable, mp=mp)
    if v6_names:
        v6_set = set(v6_names)
        v4_names = [n for n in names if n not in v6_set]
        servers.append({"address": "localhost", "domains": ["full:" + n for n in v6_names],
                        "skipFallback": True, "queryStrategy": "UseIPv6"})
        if v4_names:
            servers.append({"address": "localhost", "domains": ["full:" + n for n in v4_names],
                            "skipFallback": True, "queryStrategy": "UseIPv4"})
        for a in INT_DNS_SERVERS:
            servers.append({"address": a, "queryStrategy": "UseIPv4"})
        return {"tag": INT_DNS_TAG, "queryStrategy": "UseIP", "disableFallbackIfMatch": True, "servers": servers}
    if names:
        servers.append({"address": "localhost", "domains": ["full:" + n for n in names], "skipFallback": True})
    servers.extend(INT_DNS_SERVERS)
    return {"tag": INT_DNS_TAG, "queryStrategy": "UseIPv4", "disableFallbackIfMatch": True, "servers": servers}


# NAT64 and the unspecified address. No ``::ffff:0:0/96`` here (T-M6-qs330b №1): xray takes an IPv4-mapped prefix for
# IPv4 with the mask 96 and refuses the whole config («invalid network mask for router: 96»). It is not needed either:
# xray turns every IPv4-mapped destination into plain IPv4 before routing (common/net.IPAddress), so
# ``[::ffff:127.0.0.1]`` — the API of xray on the loopback — is caught by 127.0.0.0/8 like 127.0.0.1 itself.
MAPPED6 = ("64:ff9b::/96", "::/128")


def _xray_cidr(c):
    """A CIDR xray's router accepts: no IPv4-mapped IPv6 (see MAPPED6) — xray reads it as IPv4 with a mask over 32."""
    return not str(c).lower().startswith("::ffff:")


def blocked_ips(node_addrs=()):
    """Destinations no client of xray may open: private, CGNAT, link-local, multicast, loopback (v4 and v6; IPv4 in
    IPv6 such as ``[::ffff:127.0.0.1]`` is matched by its IPv4 range — xray unmaps it), NAT64 and the node's own
    addresses."""
    out = list(net.PRIVATE) + list(net.PRIVATE6) + [m for m in MAPPED6 if m not in net.PRIVATE6]
    out += [a for a in node_addrs if a not in out]
    return [a for a in out if _xray_cidr(a)]


def render(st, sec, pool_exits, node_addrs=(), decision=None, xray_version=None):
    """The config dict of stage 1 (deterministic for the same input; ``_render_s1``: users pinned to exits, fail-block,
    the API always, probe-<id>, pool-socks, the shared lists ``ls-``). ``decision`` — the Decision of the tick
    (gw/assign.py, the collector); None — ``exits.decision(st)`` (pins.json and the snapshot, §2.4): every caller gets
    the config of stage 1, never the one of 3.3.5 (REV-s1-t5 С1). ``xray_version`` — target Xray version (None ->
    active ``paths.egress_xray()`` core) so Xray >= 26.12.0 receives flat outbound ``settings`` + ``multiplex``."""
    if decision is None:
        decision = exits.decision(st, pool_exits=pool_exits)
    from . import v6x                            # V6T (SPEC-V6T §5): the twins tproxy6-<id>; off — the same dict
    cfg = v6x.patch(_render_s1(st, sec, pool_exits, node_addrs, decision), st)
    adapt_config_for_version(cfg, xray_version)
    return cfg


def _freedom_dns(ob):
    s = ob.get("settings") if isinstance(ob, dict) else None
    ds = s.get("domainStrategy") if isinstance(s, dict) else None
    if not ds and isinstance(ob, dict):
        ss = ob.get("streamSettings")
        so = ss.get("sockopt") if isinstance(ss, dict) else None
        ds = so.get("domainStrategy") if isinstance(so, dict) else None
    return str(ds or "AsIs")


def seal_legs(cfg):
    """T-25: every ``freedom`` of ``cfg`` but «direct» resolves names through xray's DNS alone (``LEG_DNS``: no lookup —
    no connection, never the node's resolver); one already Force* keeps its own. The settings get a new dict (an
    outbound shared with a record of the pool is never changed). -> ``cfg``."""
    for ob in (cfg.get("outbounds") or []) if isinstance(cfg, dict) else ():
        if isinstance(ob, dict) and ob.get("protocol") == "freedom" and ob.get("tag") != DIRECT_TAG \
                and not _freedom_dns(ob).startswith("ForceIP"):
            s = ob.get("settings")
            ob["settings"] = dict(s if isinstance(s, dict) else {}, domainStrategy=LEG_DNS)
    return cfg


def freedom_leaks(cfg):
    """T-25, a check of the gateway's xray CONFIG only: no ``freedom`` but «direct» may resolve a name itself, and no
    balancer may pick «direct». -> sorted strings, [] — none: "outbound:<tag>" — a ``freedom`` but «direct» without
    Force*; "balancer:<tag>" — a balancer that may take «direct» (a prefix of its selector or its ``fallbackTag``).
    Not checked here: which rules reach «direct» (``_render_s1`` and ``rules.apply`` draw it for those who go
    directly; xray's default outbound only with no exit drawn and no hot inbound), and a runtime override of a
    balancer to «direct» (``bo -b gw-all direct`` by ``assign.gw_all`` when «Основная» has fail=direct and no exit
    works — the owner's choice: xray's own DNS lookups then leave the node directly)."""
    out = set()
    obs = [ob for ob in (cfg.get("outbounds") or []) if isinstance(ob, dict)] if isinstance(cfg, dict) else []
    for ob in obs:
        if ob.get("protocol") == "freedom" and ob.get("tag") != DIRECT_TAG \
                and not _freedom_dns(ob).startswith("ForceIP"):
            out.add("outbound:%s" % ob.get("tag"))
    routing = cfg.get("routing") if isinstance(cfg, dict) else None
    for b in (routing.get("balancers") or []) if isinstance(routing, dict) else ():
        if isinstance(b, dict) and (b.get("fallbackTag") == DIRECT_TAG
                                    or any(DIRECT_TAG.startswith(str(p)) for p in b.get("selector") or [])):
            out.add("balancer:%s" % b.get("tag"))
    return sorted(out)


def _render_335(st, sec, pool_exits, node_addrs=()):
    """The config of 3.3.5 — ONLY for the reference of T1 (tests/fixtures/gw/s1_t1_node_335.json: «Как раньше» against
    the code of 3.3.5); no caller of the gateway draws it (REV-s1-t5 С1)."""
    extra = adapter_inbounds(st, sec)
    usable = _usable(st, pool_exits)
    # the exits a route «exit:<id>» of a foreign inbound may name: foreign ones only, as exits.usable of the core does
    # (a Russian exit there is unfit — fail; its own chain is T15); the tag is the record's own (gx-/gr-, §10.1а)
    routable = dict((e["id"], e) for e in usable if exits.role_of(e) == "abroad")
    tags = [e["tag"] for e in usable]
    vless = [e for e in usable if exits.is_xray(e) and e.get("mark")]
    # gw-vless — the pool's balancer of the foreign xray exits only: a Russian exit (T15) never carries the pool
    vless_tags = [e["tag"] for e in vless if exits.role_of(e) == "abroad"]
    inbounds = [_tproxy_inbound("tproxy-in", TPROXY_PORT)]
    inbounds += [_tproxy_inbound(exits.tproxy_tag(e["id"]), exits.tproxy_port(e)) for e in vless]
    if tags:
        inbounds.append({"tag": "dns-in", "listen": "127.0.0.1", "port": DNS_PORT, "protocol": "dokodemo-door",
                         "settings": {"address": UPSTREAM_DNS, "port": 53, "network": "tcp,udp"}})
        inbounds.append({"tag": "metrics-in", "listen": "127.0.0.1", "port": METRICS_PORT,
                         "protocol": "dokodemo-door", "settings": {"address": "127.0.0.1"}})
    stats = bool(extra) and stats_wanted(st, sec)
    hot = hot_tags(st, sec) if extra else []
    if stats:
        inbounds.append({"tag": "stats-in", "listen": "127.0.0.1", "port": STATS_PORT, "protocol": "dokodemo-door",
                         "settings": {"address": "127.0.0.1"}})
    inbounds.extend(extra)
    extra_tags = [ib.get("tag") for ib in extra if ib.get("tag")]
    clients = ["tproxy-in"] + [exits.tproxy_tag(e["id"]) for e in vless] + extra_tags
    outbounds = [copy.deepcopy(e["outbound"]) for e in usable]
    outbounds += [{"tag": "direct", "protocol": "freedom", "settings": {"domainStrategy": "UseIPv4"}},
                  {"tag": "block", "protocol": "blackhole"}]
    if hot:          # xray's default outbound (the first) is block: a hot user between its rules and its chain goes nowhere
        outbounds = outbounds[-1:] + outbounds[:-1]
    balancers = {}

    def bal(name, selector, fallback):
        balancers.setdefault(name, {"tag": name, "selector": list(selector), "strategy": {"type": "leastPing"},
                                    "fallbackTag": fallback})
        return name

    def target(route, device=None):
        """A device route -> where its xray traffic goes (adapters' ``xray_routing`` call it; the device is not
        needed here — the pool is a balancer)."""
        if not isinstance(route, dict):
            route = {"via": route}
        via = str(route.get("via") or "pool")
        fail_out = "direct" if route.get("fail") == "direct" else "block"
        if via in ("block", "direct"):
            return {"outboundTag": via}
        if via.startswith("exit:"):
            eid = via[5:]
            e = routable.get(eid)
            if e is None:
                return {"outboundTag": fail_out}
            if fail_out == "direct":
                return {"balancerTag": bal("b-%s-direct" % eid, [e["tag"]], "direct")}
            return {"outboundTag": e["tag"]}
        if via != "pool" or not tags:
            return {"outboundTag": fail_out if via == "pool" else "block"}
        return {"balancerTag": bal("gw-all" if fail_out == "block" else "gw-all-direct", [exits.ABROAD_PREFIX], fail_out)}

    if hot and tags:           # every balancer a route of a hot user may name, used or not: a new user, a new route of
        target({"via": "pool", "fail": "block"})            # one — no new balancer, no restart (hot_plan)
        target({"via": "pool", "fail": "direct"})
        for e in usable:
            target({"via": "exit:" + e["id"], "fail": "direct"})
    rules = []
    if stats:
        rules.append({"type": "field", "inboundTag": ["stats-in"], "outboundTag": STATS_TAG})
    if tags:
        rules.append({"type": "field", "inboundTag": ["metrics-in"], "outboundTag": "metrics"})
        rules.append({"type": "field", "inboundTag": [INT_DNS_TAG], "balancerTag": bal("gw-all", [exits.ABROAD_PREFIX], "block")})
        rules.append({"type": "field", "inboundTag": ["dns-in"], "balancerTag": bal("gw-all", [exits.ABROAD_PREFIX], "block")})
    else:
        rules.append({"type": "field", "inboundTag": [INT_DNS_TAG], "outboundTag": "direct"})
    rules.append({"type": "field", "inboundTag": list(clients), "ip": blocked_ips(node_addrs), "outboundTag": "block"})
    rules.append({"type": "field", "inboundTag": list(clients), "domain": ["full:localhost"], "outboundTag": "block"})
    for e in vless:
        rules.append({"type": "field", "inboundTag": [exits.tproxy_tag(e["id"])], "outboundTag": e["tag"]})
    # wave 3, SOCKS5 and VLESS users: block -> always through the exit -> Russia directly, before their route rules (the
    # files roscomvpn-*.dat next to the binary; none there — no such rule, xray still starts)
    rules.extend(rules_apply.xray_rules(st, sec, target, list(_adapters(st)), chained=hot))
    chains = []
    for _, ad in _adapters(st):
        got = copy.deepcopy(ad.xray_routing(st, sec, target) or [])
        (chains if getattr(ad, "xray_hot", False) else rules).extend(got)
    closed = [t for t in extra_tags if t not in hot]
    if closed:                               # whatever an adapter's rules did not route: blocked
        rules.append({"type": "field", "inboundTag": closed, "outboundTag": "block"})
    if vless_tags:
        rules.append({"type": "field", "inboundTag": ["tproxy-in"], "balancerTag": bal("gw-vless", vless_tags, "block")})
    elif tags:
        rules.append({"type": "field", "inboundTag": ["tproxy-in"], "balancerTag": bal("gw-all", [exits.ABROAD_PREFIX], "block")})
    else:
        rules.append({"type": "field", "inboundTag": ["tproxy-in"], "outboundTag": "block"})
    rules.extend(chains)                     # the per-user chains last: the API appends new ones there too
    routing = {"domainStrategy": "IPOnDemand", "rules": rules}
    if balancers:
        routing["balancers"] = [balancers[k] for k in sorted(balancers)]
    # access "none": no line per connection in the journal — neither the panel's polls of the API every 10 s nor the
    # sites of the clients (T-M6 №9); errors and warnings stay. Nothing reads the access log of xray.
    cfg = {"log": {"loglevel": "warning", "access": "none"}, "dns": dns_config(usable), "inbounds": inbounds, "outbounds": outbounds,
           "routing": routing,
           "policy": {"levels": {"0": {"connIdle": 300, "handshake": 4, "uplinkOnly": 2, "downlinkOnly": 5}}}}
    if tags:
        cfg["observatory"] = {"subjectSelector": [exits.ABROAD_PREFIX], "probeURL": exits.primary_probe_url(), "probeInterval": "10s",
                              "enableConcurrency": True}
        cfg["metrics"] = {"tag": "metrics"}
    if stats:                                  # per-user counters (users = devices of VLESS by their login)
        cfg["stats"] = {}
        cfg["api"] = {"tag": STATS_TAG, "services": ["StatsService"] + (list(HOT_SERVICES) if hot else [])}
        cfg["policy"]["levels"]["0"].update({"statsUserUplink": True, "statsUserDownlink": True})
        from . import limits
        if limits.needs_xray_online(st):
            cfg["policy"]["levels"]["0"]["statsUserOnline"] = True
    return cfg


def quota_off(decision):
    """Ids of the exits taken off by their quota with ``action: remove`` — not in the config of xray until the day of
    the reset (§2.7, §5.6, О8): ``decision["quota_off"]`` (the collector fills it from the health, T4)."""
    got = (decision or {}).get("quota_off") if isinstance(decision, dict) else None
    return set(str(x) for x in got or () if x)


def probe_port(e):
    """127.0.0.1:<port> of ``probe-<id>`` — 12700+N by the number of the line of the exit (§5.2)."""
    return PROBE_PORT_BASE + int(e["index"])


def probe_tag(eid):
    return "probe-" + eid


def _socks_inbound(tag, port):
    """A SOCKS inbound of the node itself (probe-<id>, pool-socks): no password (nft lets only root in, §5.2), no UDP."""
    return {"tag": tag, "listen": "127.0.0.1", "port": port, "protocol": "socks",
            "settings": {"auth": "noauth", "udp": False}}


def _rule_tags(prefix, key, rules):
    h = hashlib.sha256(util.json_text(rules).encode("utf-8")).hexdigest()[:10]
    return ["%s%s-%s-%d" % (prefix, key, h, i) for i in range(len(rules))]


def _drawn(st, pool_exits, decision):
    """(usable exits drawn now, xray exits among them with their TPROXY and probe inbounds): the exits of every group
    (gx-/gr-) but those off by the quota (§2.7)."""
    off = quota_off(decision)
    drawn = [e for e in _usable(st, pool_exits) if e["id"] not in off]
    return drawn, [e for e in drawn if exits.is_xray(e) and e.get("mark") and e.get("index") is not None]


def _vless_live(st, pool_exits, decision, xr):
    """«по соединениям»: the tags of the xray exits of «Основная» a new connection may take now — those among the
    candidates of the kernel's spread (``assign.spread_cands``: the active tier, its best class; КТ1 Н7: xray and the
    kernel on one tier). [] — none (AmneziaWG only there, the xray ones dead or in another tier) or not the mode."""
    from . import assign, policy as P
    main = P.group(P.load(st, pool_exits), P.MAIN)
    if not (main and main.get("per_connection")):
        return []
    cands = set(assign.spread_cands((decision or {}).get("states") or {}, main))
    ids = P.exits_of(main)
    return [e["tag"] for e in xr if exits.role_of(e) == "abroad" and e["id"] in ids and e["id"] in cands]


def _vless_selector(st, pool_exits, decision, xr, live=None):
    """The selector of ``gw-vless`` (the balancer of 0x200, tproxy-in): with «по соединениям» (§4.5, SPEC-groups §2.6)
    — the xray exits of «Основная» a new connection may take now (``_vless_live``; all of «Основная» when none is:
    the kernel gives 0x200 to nobody then, the users of xray go to gw-all).
    Without the mode nobody goes through it (§2.8: the devices are pinned, 0x300+N) — the prefix ``gx-``, as gw-all:
    a list of tags here would make every change of the pool a change of the balancers — all the rules anew instead
    of the rules of one exit (§2.7). [] — no foreign xray exit."""
    from . import policy as P
    doc = P.load(st, pool_exits)
    main = P.group(doc, P.MAIN)
    if not any(exits.role_of(e) == "abroad" for e in xr):
        return []
    if not (main and main.get("per_connection")):
        return [exits.ABROAD_PREFIX]
    ids = P.exits_of(main)
    mine = [e for e in xr if exits.role_of(e) == "abroad" and e["id"] in ids]
    got = _vless_live(st, pool_exits, decision, xr) if live is None else live
    return got or [e["tag"] for e in mine] or [exits.ABROAD_PREFIX]


def _goes_direct(rules, balancers):
    """Some rule of the users (an adapter's ``xray_routing``: the route of a device or the last step of its group)
    sends its traffic out from the node itself — ``direct`` or a balancer falling back to it. The lists of «Россия
    напрямую» are not here: they let Russia go directly, never the names of everyone (Р-Г9; dnsmasq alike —
    ``exits.direct_needed``)."""
    for r in rules or []:
        if not isinstance(r, dict) or r.get("domain") or r.get("ip"):
            continue                         # a list of a chain (stage 1: shared, never here) — Russia, not the route
        if r.get("outboundTag") == "direct":
            return True
        b = balancers.get(r.get("balancerTag")) if r.get("balancerTag") else None
        if b and b.get("fallbackTag") == "direct":
            return True
    return False


def _not_direct(rules, balancers):
    """[(inboundTag, users)] of the plain rules of the users (no domain, no ip) that do not go out from the node — the
    users of «всё через выход»: with no exit drawn and someone «напрямую» (``gw-dns-int`` direct) they get a fail-block
    above every rule with IPs, so IPOnDemand never resolves their names past the exits (REV-337-last-sec Д-1)."""
    direct, out = set(), {}
    for r in rules or []:
        if not isinstance(r, dict) or r.get("domain") or r.get("ip") or not r.get("user"):
            continue
        ins = tuple(sorted(str(t) for t in r.get("inboundTag") or []))
        users = set(str(u) for u in r["user"])
        if _goes_direct([r], balancers):
            direct.update((t, u) for t in ins for u in users)
        else:
            out.setdefault(ins, set()).update(users)
    got = []
    for ins in sorted(out):
        users = sorted(u for u in out[ins] if not any((t, u) in direct for t in ins))
        if ins and users:
            got.append((list(ins), users))
    return got


def observatory_selector(drawn):
    """The ``subjectSelector`` of the observatory for the exits ``drawn``: «gx-» while a foreign exit is drawn, else []
    (no observatory). Never «gr-» (T-q круг 3, З-2; SPEC-groups §2.2): its probe is a FOREIGN one (cp.cloudflare.com) —
    a home router whose provider cuts Cloudflare would be «не отвечает» while it carries the Russian sites; «gr-» also
    took every Russian AmneziaWG leg (freedom with its mark) every 10 s and restarted xray on the first and the last
    Russian VLESS. A Russian xray exit is checked by its own probe through ``probe-<id>`` to the Russian targets of its
    group (``collect.probe_plan`` «socks», ``exits.socks_probe``)."""
    return [exits.ABROAD_PREFIX] if any(exits.role_of(e) == "abroad" for e in drawn or ()) else []


def _observatory_s(st, pool_exits):
    from . import policy as P
    return P.observatory_s(P.load(st, pool_exits), pool_exits) or 10


def _mip(st, pool_exits):
    """gw/mip.py ``plan`` (the cache of «Адреса сервера», files only); a failure — nothing of it (the config as before)."""
    try:
        return mip.plan(st, pool_exits)
    except Exception:                                   # noqa: BLE001 — the addresses never break the render
        return {}


def _render_s1(st, sec, pool_exits, node_addrs, decision):
    """The config of stage 1 (SPEC-stage1-exits §2.2–2.7, §5.2, §5.6):

    * a user of a hot inbound (VLESS, SOCKS5) — a chain of one rule to the target of its device:
      ``exits.target(st, device, decision)["xray"]`` — the exit it is pinned to (``gx-<id>``), ``direct``, ``block``
      (by choice) or ``fail-block`` (the last step of its group); no balancer per user (gw-all-direct, b-<eid>-direct
      are gone);
    * the lists of «Россия напрямую» / «всегда через выход» — shared rules ``ls-<hash>`` by target with the users
      (``rules.apply.xray_rules(shared)``), above the chains;
    * ``fail-block`` — a second blackhole before ``block`` (``block`` stays the last: the first of the hot inbounds);
    * per xray exit of any group: its outbound, ``tproxy-<id>``, ``probe-<id>`` (127.0.0.1:12700+N) and their rules
      ``px-<id>-…`` (blocked destinations, then the exit) — an exit comes and goes through the API (§2.7);
      an exit off by its quota (``decision["quota_off"]``) is not drawn at all;
    * ``pool-socks`` 127.0.0.1:12699 -> gw-all; the API (Handler, Routing, Stats) and ``stats`` always with exits or a
      hot inbound; ``statsOutbound*`` for the counters of the quotas (never ``statsInbound*``: T0 С0.13);
    * ``gw-vless`` — the xray exits of «Основная» (narrowed with «по соединениям»); the observatory at the interval of
      the policy (``policy.observatory_s``)."""
    sniff = rules_apply.xray_sniff(st)        # TORRENT-1: the protocol of the clients' traffic, only while the switch is on
    extra = _sniffed(adapter_inbounds(st, sec), sniff)
    drawn, xr = _drawn(st, pool_exits, decision)
    tags = [e["tag"] for e in drawn]
    known = set(tags)
    # T15 Q4: the pool (gw-all, pool-socks, the DNS of xray and of the node, the observatory, «tproxy-in») — the foreign
    # exits only; a Russian exit (gr-, upstream-ru.txt) is drawn with its own inbounds but never makes «there are exits
    # of the pool» (SPEC-groups §2.2, §5, §7: DNS and «Проверить ссылку» — «Основная» only)
    pool_tags = [e["tag"] for e in drawn if exits.role_of(e) == "abroad"]
    routable = dict((e["id"], e) for e in drawn if exits.role_of(e) == "abroad")
    # the observatory — the foreign exits only (T-q круг 3, З-2): a Russian xray exit has its own probe (probe-<id>)
    obs_sel = observatory_selector(drawn)
    # the counters (/debug/vars) are read through metrics-in: the observatory's, and the traffic of a Russian xray
    # exit too (its quota, the statistics, the «busy» of «Лениво») — a node with Russian xray exits only (REV-q-r3 З-2)
    metrics_on = bool(obs_sel) or any(exits.role_of(e) == "ru" for e in xr)
    vless_live = _vless_live(st, pool_exits, decision, xr)
    vless_tags = _vless_selector(st, pool_exits, decision, xr, vless_live)
    hot = hot_tags(st, sec) if extra else []
    stats_users = bool(extra) and stats_wanted(st, sec)
    api = bool(tags) or bool(hot) or stats_users
    inbounds = [_tproxy_inbound("tproxy-in", TPROXY_PORT, sniff)]
    inbounds += [_tproxy_inbound(exits.tproxy_tag(e["id"]), exits.tproxy_port(e), sniff) for e in xr]
    if pool_tags:
        inbounds.append({"tag": DNS_IN_TAG, "listen": "127.0.0.1", "port": DNS_PORT, "protocol": "dokodemo-door",
                         "settings": {"address": UPSTREAM_DNS, "port": 53, "network": "tcp,udp",
                                      "userLevel": DNS_USER_LEVEL}})
        inbounds.append({"tag": DNS_IN2_TAG, "listen": "127.0.0.1", "port": DNS_PORT2, "protocol": "dokodemo-door",
                         "settings": {"address": UPSTREAM_DNS2, "port": 53, "network": "tcp,udp",
                                      "userLevel": DNS_USER_LEVEL}})
    if metrics_on:
        inbounds.append({"tag": "metrics-in", "listen": "127.0.0.1", "port": METRICS_PORT,
                         "protocol": "dokodemo-door", "settings": {"address": "127.0.0.1"}})
    if api:
        inbounds.append({"tag": "stats-in", "listen": "127.0.0.1", "port": STATS_PORT, "protocol": "dokodemo-door",
                         "settings": {"address": "127.0.0.1"}})
    if pool_tags:
        inbounds.append(_socks_inbound(POOL_SOCKS_TAG, POOL_SOCKS_PORT))
    inbounds += [_socks_inbound(probe_tag(e["id"]), probe_port(e)) for e in xr]
    if any(proxy_exit.udp_probe(e) for e in xr):
        from . import policy as P
        pol = (decision or {}).get("policy") or P.load(st, pool_exits)
        inbounds.extend(proxy_exit.udp_inbound(e, probe_port(e), pol) for e in xr if proxy_exit.udp_probe(e))
    inbounds.extend(extra)
    extra_tags = [ib.get("tag") for ib in extra if ib.get("tag")]
    clients = ["tproxy-in"] + ([POOL_SOCKS_TAG] if pool_tags else []) + extra_tags
    mp = _mip(st, pool_exits)                # Ш4: the address of each xray exit (sendThrough), Н4 — of «direct»
    # 3.3.7.23: a VLESS with Vision — SO_MARK of its slot (``e["xmark"]``, by its id), the node counts its bytes
    # (gw/xcount.py; xray's own counter of a spliced connection moves only when it ends)
    outbounds = [_outbound_for(e, mp) for e in drawn]
    if extra_tags:
        outbounds += _client_dns_outbounds(st)
    direct = {"tag": "direct", "protocol": "freedom", "settings": {"domainStrategy": "UseIPv4"}}
    if mip.direct_send(mp):
        direct["sendThrough"] = mip.direct_send(mp)
    outbounds += [direct,
                  {"tag": FAIL_BLOCK, "protocol": "blackhole"},
                  {"tag": "block", "protocol": "blackhole"}]
    # xray's default outbound (the first) is block: a hot user between its rules and its chain goes nowhere; and never
    # a Russian exit (SEC-s1-q4 П-4: the home router of someone as the default of the gateway — only Russian ones drawn,
    # or the foreign ones off by the quota). A node without Russian exits keeps its first outbound as before.
    if hot or (drawn and (exits.role_of(drawn[0]) != "abroad" or proxy_exit.tcp_only(drawn[0]))):
        outbounds = outbounds[-1:] + outbounds[:-1]
    balancers = {}

    def bal(name, selector):
        balancers.setdefault(name, {"tag": name, "selector": list(selector), "strategy": {"type": "leastPing"},
                                    "fallbackTag": "block"})
        return name

    def target(route, device=None):
        """A route (and the device) -> where its xray traffic goes: the pin of the device by the decision (T4:
        ``exits.target``); without a device — the route alone (the pool: gw-all)."""
        if not isinstance(route, dict):
            route = {"via": route}
        via = str(route.get("via") or "pool")
        if via in ("block", "direct"):
            return {"outboundTag": via}
        if isinstance(device, dict) and device.get("id"):
            t = (exits.target(st, device, decision) or {}).get("xray") or {}
            got = t.get("outboundTag")
            if got in ("direct", "block", FAIL_BLOCK) or got in known:
                return {"outboundTag": got}
            if t.get("balancerTag") == "gw-all" and pool_tags:
                return {"balancerTag": bal("gw-all", [exits.ABROAD_PREFIX])}
            if t.get("balancerTag") == exits.VLESS_BALANCER and pool_tags:
                # «по соединениям» (§4.5; КТ1 Н7, REV-s1-kt1a С1): gw-vless only with an xray exit a new connection
                # may take now (the kernel's tier and class); else — AmneziaWG only alive there, the xray ones dead or
                # in a reserve tier — gw-all, put by the collector on the best of «Основная» (§2.6): never a balancer
                # of dead legs falling back to block, never another tier than the kernel's
                if vless_live:
                    return {"balancerTag": bal("gw-vless", vless_tags)}
                return {"balancerTag": bal("gw-all", [exits.ABROAD_PREFIX])}
            return {"outboundTag": FAIL_BLOCK}            # an exit this config does not have: closed, never a leak
        fail = "direct" if route.get("fail") == "direct" else FAIL_BLOCK
        if via == model.ALL_RU_GROUP:
            if not model.resolve_all_ru_group(st):
                return {"outboundTag": fail}
            t = (exits.target(st, {"id": "prio", "route": {"via": model.ALL_RU_GROUP,
                                                           "fail": route.get("fail") or "block"}}, decision) or {}).get("xray") or {}
            got = t.get("outboundTag")
            return {"outboundTag": got if (got in ("direct", "block", FAIL_BLOCK) or got in known) else fail}
        if via.startswith("exit:"):
            e = routable.get(via[5:])
            return {"outboundTag": e["tag"] if e else fail}
        if via.startswith("group:"):         # a group, never block (REV-s1-t5 С1): its own exits drawn, else its fail
            from . import policy as P
            gid, grp, _ = exits.route_group(st, route, decision)
            if (grp or {}).get("fail") == "direct":
                fail = "direct"
            mine = sorted(routable[x]["tag"] for x in P.exits_of(grp or {}) if x in routable)
            if gid == P.MAIN and pool_tags:
                return {"balancerTag": bal("gw-all", [exits.ABROAD_PREFIX])}
            return {"balancerTag": bal("gw-g-" + gid, mine)} if mine else {"outboundTag": fail}
        return {"balancerTag": bal("gw-all", [exits.ABROAD_PREFIX])} if pool_tags else {"outboundTag": fail}

    def ru_out(device):
        """Q2 (SPEC-groups §4.1): the outbound of the Russian lists «напрямую» of ``device`` — ``exits.ru_target``:
        «direct», «gr-<id>» of its Russian exit, «fail-block» on the last step «блок» of its group; an exit this config
        does not have — «fail-block» (closed, never a leak); None — no Russian rule for it."""
        t = exits.ru_target(st, device, decision)
        if t is None:
            return None
        got = t["xray"].get("outboundTag")
        return got if got in ("direct", FAIL_BLOCK) or got in known else FAIL_BLOCK

    target.shared_lists = True
    target.ru = ru_out
    target.decision = decision
    target.known = known
    rules = []
    adapters = list(_adapters(st))
    shared_rules = rules_apply.xray_rules(st, sec, target, adapters, chained=hot)
    chains = []
    adapter_plain_rules = []
    users_rules = []
    for _, ad in adapters:
        got = copy.deepcopy(ad.xray_routing(st, sec, target) or [])
        users_rules.extend(got)
        (chains if getattr(ad, "xray_hot", False) else adapter_plain_rules).extend(got)
    cdns_rules, use_ru_int_dns, fail_closed_rules = _client_dns_plan(
        st, sec, adapters, extra_tags, pool_tags, target, ru_out,
        shared_rules=shared_rules, users_rules=users_rules, decision=decision)
    tcp_proxy_dns = bool(pool_tags and proxy_exit.tcp_dns(drawn, (decision or {}).get("gw_all")))
    use_local_int_dns = bool(extra_tags and not tcp_proxy_dns and (pool_tags or use_ru_int_dns))
    if api:
        rules.append({"type": "field", "inboundTag": ["stats-in"], "outboundTag": STATS_TAG})
    if metrics_on:
        rules.append({"type": "field", "inboundTag": ["metrics-in"], "outboundTag": "metrics"})
    if pool_tags:
        if use_local_int_dns:
            dns_int = {"type": "field", "inboundTag": [INT_DNS_TAG],
                       "outboundTag": LOCAL_DNS_RU_TAG if use_ru_int_dns else LOCAL_DNS_TAG}
            rules.append(dns_int)
        else:
            dns_int = {"type": "field", "inboundTag": [INT_DNS_TAG],
                       "balancerTag": bal("gw-all", [exits.ABROAD_PREFIX])}
            rules.append(dns_int)
        rules.append({"type": "field", "inboundTag": [DNS_IN_TAG], "balancerTag": bal("gw-all", [exits.ABROAD_PREFIX])})
        rules.append({"type": "field", "inboundTag": [DNS_IN2_TAG], "balancerTag": bal("gw-all", [exits.ABROAD_PREFIX])})
    else:
        # no exit drawn (none, all off by the owner, all off by the quota «remove»): xray's own DNS is silent (Р-Г9,
        # REV-337-final-sec З-1/Д-2) — «direct» only when some user of SOCKS5/VLESS really goes directly (below), or
        # ``gw-dns-ru`` when every open Xray user applies «Россия напрямую» (3.4.12)
        dns_int = {"type": "field", "inboundTag": [INT_DNS_TAG],
                   "outboundTag": LOCAL_DNS_RU_TAG if use_local_int_dns and use_ru_int_dns else "block"}
        rules.append(dns_int)
    blocked = blocked_ips(node_addrs)
    first_ip = len(rules)                    # the fail-block of «всё через выход» goes here (no exit, someone direct)
    rules.extend(cdns_rules)
    rules.append({"type": "field", "inboundTag": list(clients), "ip": blocked, "outboundTag": "block"})
    rules.append({"type": "field", "inboundTag": list(clients), "domain": ["full:localhost"], "outboundTag": "block"})
    if sniff:                    # TORRENT-1: a sniffed handshake of BitTorrent — before every route of the clients
        rules.append(rules_apply.xray_bt_rule([t for t in clients if t != POOL_SOCKS_TAG]))
    for e in xr:                 # one exit — its own rules: it comes and goes through the API without the others
        own = [exits.tproxy_tag(e["id"]), probe_tag(e["id"])]
        if proxy_exit.udp_probe(e):
            own.append("probe-udp-" + e["id"])
        px = [{"type": "field", "inboundTag": list(own), "ip": blocked, "outboundTag": "block"},
              {"type": "field", "inboundTag": list(own), "domain": ["full:localhost"], "outboundTag": "block"}]
        if sniff:                # its tproxy-<id> (the probe never sniffs): the rule comes and goes with the exit
            px.append(rules_apply.xray_bt_rule([exits.tproxy_tag(e["id"])]))
        target_rule = {"type": "field", "inboundTag": list(own), "outboundTag": e["tag"]}
        if proxy_exit.tcp_only(e):
            # Preserve the px-<id>-<hash>-<n> tags used by hot apply and v6x.
            px.append(dict(target_rule, network="udp", outboundTag="block"))
            target_rule["network"] = "tcp"
        px.append(target_rule)
        for r, t in zip(px, _rule_tags(PX_PREFIX, e["id"], px)):
            r["ruleTag"] = t
        rules.extend(px)
    if pool_tags:
        rules.append({"type": "field", "inboundTag": [POOL_SOCKS_TAG], "balancerTag": bal("gw-all", [exits.ABROAD_PREFIX])})
    rules.extend(shared_rules)
    rules.extend(adapter_plain_rules)
    users_direct = _goes_direct(users_rules, balancers)
    if not pool_tags and users_direct:            # a route or a last step «напрямую» of a user: its names must resolve
        use_local_int_dns = False
        dns_int["outboundTag"] = "direct"
        # …and only theirs: everyone else is closed before the first rule with IPs (IPOnDemand would resolve the names
        # of their requests through the direct DNS — off the node past the exits; REV-337-last-sec Д-1). Their own
        # rules already end in fail-block or block; a change of the list goes live as a change of the routing
        rules[first_ip:first_ip] = [{"type": "field", "inboundTag": ins, "user": users, "outboundTag": FAIL_BLOCK}
                                    for ins, users in _not_direct(users_rules, balancers)]
    elif use_local_int_dns and use_ru_int_dns and fail_closed_rules:
        # Mixed node with all foreign exits down: close failed-closed all_exit users before ip:blocked so IPOnDemand never
        # resolves their names through kaskad-gw-dnsru (Р-Г9)
        rules[first_ip:first_ip] = fail_closed_rules
    closed = [t for t in extra_tags if t not in hot]
    if closed:                               # whatever an adapter's rules did not route: blocked
        rules.append({"type": "field", "inboundTag": closed, "outboundTag": "block"})
    if vless_tags:
        rules.append({"type": "field", "inboundTag": ["tproxy-in"], "balancerTag": bal("gw-vless", vless_tags)})
    elif pool_tags:
        rules.append({"type": "field", "inboundTag": ["tproxy-in"], "balancerTag": bal("gw-all", [exits.ABROAD_PREFIX])})
    else:
        rules.append({"type": "field", "inboundTag": ["tproxy-in"], "outboundTag": "block"})
    rules.extend(chains)                     # the per-user chains last: the API appends new ones there too
    for r in rules:                          # З9: a rule of the lists without users is a rule for EVERY user
        if str(r.get("ruleTag") or "").startswith(LS_PREFIX) and not r.get("user"):
            raise AssertionError("xray rule %s without users" % r.get("ruleTag"))
    routing = {"domainStrategy": "IPOnDemand", "rules": rules}
    if balancers:
        routing["balancers"] = [balancers[k] for k in sorted(balancers)]
    # the names of every usable exit, the ones off by the quota too: their return must not change the DNS of xray (a
    # restart) — a name resolved locally for an exit not drawn costs nothing
    usable_all = _usable(st, pool_exits)
    xsrc = (mp or {}).get("xsrc") or {}
    usable_dns = [dict(e, outbound=mip.xray_outbound(e, mp)) if xsrc.get(e.get("id")) else e for e in usable_all]
    dns_cfg = dns_config(usable_dns, mp=mp) if xsrc or _aaaa_only_names(usable_dns, mp=mp) else dns_config(usable_dns)
    levels = {"0": {"connIdle": 300, "handshake": 4, "uplinkOnly": 2, "downlinkOnly": 5,
                    "bufferSize": PIPE_BUFFER_KIB}}
    if pool_tags or extra_tags:
        levels[str(DNS_USER_LEVEL)] = dict(DNS_LEVEL_POLICY)
    cfg = {"log": {"loglevel": "warning", "access": "none"},
           "dns": dns_cfg,
           "inbounds": inbounds,
           "outbounds": outbounds, "routing": routing,
           "policy": {"levels": levels}}
    if obs_sel:
        cfg["observatory"] = {"subjectSelector": obs_sel, "probeURL": exits.primary_probe_url(),
                              "probeInterval": "%ds" % _observatory_s(st, pool_exits), "enableConcurrency": True}
    if metrics_on:
        cfg["metrics"] = {"tag": "metrics"}
    if api:                                  # the API always (bo of gw-all, the users, the pool), the counters of gx-
        cfg["stats"] = {}
        cfg["api"] = {"tag": STATS_TAG, "services": ["StatsService"] + list(HOT_SERVICES)}
        cfg["policy"]["system"] = {"statsOutboundUplink": True, "statsOutboundDownlink": True}
    if stats_users:                          # per-user counters (users = devices of VLESS by their login)
        cfg["policy"]["levels"]["0"].update({"statsUserUplink": True, "statsUserDownlink": True})
        from . import limits
        if limits.needs_xray_online(st):
            cfg["policy"]["levels"]["0"]["statsUserOnline"] = True
    cfg = proxy_exit.filter_udp(cfg, drawn, (decision or {}).get("gw_all"), INT_DNS_TAG, INT_DNS_SERVERS)
    if any(isinstance(ob, dict) and ob.get("tag") == "proxy-dns" for ob in cfg.get("outbounds") or ()):
        patched_rules = []
        for r in (cfg.get("routing") or {}).get("rules") or ():
            if r.get("inboundTag") == [DNS_IN2_TAG]:
                if r.get("network") == "udp":
                    continue
                r = dict(r)
                r.pop("balancerTag", None)
                r.pop("network", None)
                r["outboundTag"] = "proxy-dns"
            patched_rules.append(r)
        cfg["routing"] = dict(cfg["routing"], rules=patched_rules)
    return seal_legs(cfg)                    # T-25: the AmneziaWG legs ForceIPv4 (v6x.patch adds no outbound)


def gate_line(runner):
    """ExecStartPre (as root, ``+``) that fails while chain gw_pre of table ip kaskad is missing: no client
    is let in by a service of the gateway without the gw part of the table (gw/gate.py: the inbounds)."""
    nft_bin = runner.which("nft") or "/usr/sbin/nft"
    return "+/bin/sh -c 'exec %s list chain ip kaskad gw_pre >/dev/null'" % nft_bin


def unit_text(xray, runner=None, gate=None):
    gate = gate or ("+/bin/sh -c 'exec /usr/sbin/nft list chain ip kaskad gw_pre >/dev/null'"
                    if runner is None else gate_line(runner))
    return "\n".join([
        "[Unit]",
        "Description=Kaskad 3: gateway xray (VLESS exits, DNS, SOCKS5)",
        "After=network-online.target kaskad-net.service",
        "Wants=network-online.target",
        "StartLimitIntervalSec=0",
        "",
        "[Service]",
        "Type=simple",
        "User=%s" % USER,
        "Group=%s" % USER,
        "AmbientCapabilities=CAP_NET_ADMIN CAP_NET_BIND_SERVICE",
        "CapabilityBoundingSet=CAP_NET_ADMIN CAP_NET_BIND_SERVICE",
        "NoNewPrivileges=yes",
        "LoadCredential=%s:%s" % (CREDENTIAL, config_path()),
        "ExecStartPre=%s" % gate,
        "ExecStart=%s run -c %%d/%s" % (xray, CREDENTIAL),
        "Restart=always",
        "RestartSec=5",
        "LimitNOFILE=1048576",
        "",
        "[Install]",
        "WantedBy=multi-user.target",
        "",
    ])


def apply(st, sec, runner, pool_exits=None, decision=None, seq=None, fp=None, defer_restart=False, lock_wait=60,
          skip_rejected=False, cut_ru=False, owner=False):
    """Bring kaskad-gw-xray to the config of ``st`` (``render(…, decision)``): through the API when only what the API
    changes differs (``hot_plan``), else ``xray -test`` and a restart; stop the service when xray is not needed.

    Under the xray lock (``paths.xray_apply_lock()``, flock; ``lock_wait`` s — the collector 5, ``ops._apply`` 60): the
    comparison with the file, ``xray -test``, the file, the calls of the API or the restart — two processes never mix
    their changes (§2.5). The state lock is never taken here (its order: the state first, then xray).

    ``seq`` — the number of the render (``next_seq`` under the state lock); lower than the ``seq`` of the applied one
    (``xray.decision``) -> dropped, {"stale": True}: xray runs a fresher one. ``fp`` — the fingerprint of the decision
    the config is drawn by. After an applied change (or none needed) ``xray.decision`` = {"fp", "seq"} (§2.7).
    ``decision`` None — ``exits.decision(st)`` (§2.4; a change under the state lock — ``apply_now``). ``defer_restart`` — a restart is needed but must wait (the storm, §2.5): the file is NOT replaced,
    {"deferred": True}; a later call does it (ANSWER — a write of the panel: only a config ``xray -test`` takes, the
    restart right after its answer, ``after_answer``; STORM — the collector: ``not restart_due()``, asked under the
    xray lock, so a mark set by a write it waited for counts). ``skip_rejected`` — a text ``xray -test`` refused less
    than REJECT_RETRY_S ago is refused again without the test (the collector, §2.7). ``owner`` — a change of the owner
    (``apply_now``): a user it takes from an exit to the last step «блок» of its group restarts xray as a block by
    choice does (LV8, ``hot_plan``; the bridge of TrustTunnel never); the collector and a refresh of a subscription
    never do (their fallback block cuts the kernel only, the card says so).

    Returns {"needed", "changed", "started", "restarted", "stopped"} + "hot" {kind: n}, "tested", "deferred", "stale",
    "lock_timeout", "xports_missing" (no gw_xports in the live table: the file is not replaced — the table first, REV-s1-b1
    З1), "warnings", "notes", "restart_owed" + "ru_open" (B7: the mark ``pending`` stays — not noted as applied, the next
    call restarts or closes again). Raises KaskadError (nothing replaced) if xray refuses the config or the file cannot be
    written; any failure closes «Россия напрямую» first (``_close_ru``) — one before the xray lock too (the binary,
    the user, the render: ``_failed_before``, круг 2 -sec Н-2), and a config with direct Russia without the permission
    ⚠РФ is never applied (``ru_guard``, D-136: ``data["ru_guard"]``). «Not needed» — the stop under the xray lock too
    (``_stop_locked``)."""
    pool_exits = exits.pool(runner, roles=exits.ROLES) if pool_exits is None else pool_exits
    out = {"needed": needed(st, sec, pool_exits), "changed": False, "started": False, "restarted": False,
           "stopped": False}
    if not out["needed"]:
        return _stop_locked(runner, out, seq, fp, lock_wait)
    cfg = None
    try:                                       # B7 круг 2 (-sec Н-2): a failure before the lock closes too
        xray, copied = _install_binary(runner)
        ensure_user(runner)
        try:                                   # wave 3: the lists of RoscomVPN for SOCKS5 users (before -test)
            out["assets"] = rules_apply.sync_assets(st, sec, list(_adapters(st)))
        except OSError as e:
            out["assets_error"] = str(e)
        if decision is None:                   # one decision for the render and its redraw after a healed pool
            decision = exits.decision(st, pool_exits=pool_exits)
        cfg = render(st, sec, pool_exits, net.node_addresses(runner, st), decision)
        ru_guard(st, cfg)                      # D-136: the last line — no direct Russia without the consent ⚠РФ
        text = util.json_text(cfg)
    except Exception as e:                     # noqa: BLE001
        raise _failed_before(st, sec, runner, pool_exits, decision, cfg, out, e, lock_wait)
    lock = _lock(lock_wait)
    if lock is None:
        out["lock_timeout"] = True             # the table and the state are applied; the collector catches up (§2.5)
        out.setdefault("warnings", []).append(tr("gw_ops.warn.xray_deferred"))
        util.log_tr("gw_xray.log.lock_timeout", s=lock_wait)
        return out
    try:
        done = applied()
        if seq is not None and done.get("seq") is not None and int(seq) < int(done["seq"]):
            out["stale"] = True                # a fresher render is in xray already: draw anew on the next tick
            return out
        ran = {}
        try:
            done = _apply_locked(st, sec, runner, cfg, text, xray, copied, decision, defer_restart, skip_rejected,
                                 out, ran, cut_ru=cut_ru, owner=owner)
        except Exception as e:                 # noqa: BLE001 — B7 (REV-s1-b6 Б1, -sec П-1): ANY failure closes
            # REV-s1-b5 З2: against what RAN before the file was written (``ran["running"]``) as well as the disk — a
            # failure between the rename and the restart (enable, daemon-reload) leaves the old process running; an
            # OSError (ENOSPC, EROFS of the file, the rename) closes as a refusal does
            _drop_tmp()
            n = _close_ru(runner, ran.get("want", cfg), out, ran)
            if isinstance(e, OSError):
                e = KaskadError(tr("gw_xray.write_failed", err=e))
            if n:
                e.data = dict(getattr(e, "data", None) or {}, ru_closed=n)     # said by ops._apply with the error
            elif out.get("ru_open"):
                e.data = dict(getattr(e, "data", None) or {}, ru_open=out["ru_open"])
            raise e
        if not done:
            if out.get("xports_missing"):
                _close_ru(runner, ran.get("want", cfg), out, ran, why="xports")     # REV-s1-b6-sec П-2
            return out
        if "cfg" in ran:                       # the ports xray dropped leave gw_xports only now (REV-s1-t45 П2)
            net.xports_settle(runner, guarded_ports(ran["cfg"]))
        if pending() is not None:
            out["restart_owed"] = True         # B7: what runs is not known to be the file — drawn again next tick
            _narrow(ru_direct_paths(ran.get("cfg", cfg)))
            n = ru_open()
            if n:
                out["ru_open"] = n
        elif fp is not None or seq is not None:
            note_applied(fp, seq)
        return out
    finally:
        _unlock(lock)


def ru_guard(st, cfg):
    """D-136, the last line (B7 круг 2): a config that sends anyone directly by the lists of Russia — or by any other
    matcher (``direct_matched``, REV-s1-b7-sec-2 Н-1) — while «Россия
    напрямую» is not allowed on the node (``rfgate.allowed``: no consent ⚠РФ, no mark of an updated node) is never
    applied — whatever code drew it. Raises KaskadError with ``data["ru_guard"]`` (the number of such paths); the
    caller closes (``_failed_before``: nothing direct is wanted) and the owner gets the event ``ru_guard``."""
    from . import ruguard
    from ..rules import priority as rprio
    allow_all_ru_prio = bool(model.resolve_all_ru_group(st)) and any(
        it.get("enabled") and it.get("action") == model.ALL_RU_GROUP and rprio.is_schedule_active(it.get("schedule"))
        for it in rprio.stored_priority_items(st)
    )
    bad = ru_direct_paths(cfg, include_ru_exits=not allow_all_ru_prio) | direct_matched(
        cfg, include_ru_exits=not allow_all_ru_prio)
    if bad and not ruguard.allowed(st):
        ruguard.trip("xray", len(bad))
        raise KaskadError(tr("gw_xray.ru_guard", n=len(bad)), data={"ru_guard": len(bad)})


def _failed_before(st, sec, runner, pool_exits, decision, cfg, out, e, lock_wait):
    """A failure before the xray lock (the binary, the user, the decision, the render, the guard of D-136) closes
    «Россия напрямую» as one under the lock does (-sec Н-2): what is wanted is the render when it was drawn and passed
    the guard, else nothing direct. -> the exception to raise (a KaskadError with ``data`` ru_closed / ru_open)."""
    guard = isinstance(getattr(e, "data", None), dict) and e.data.get("ru_guard")
    want = cfg if cfg is not None and not guard else None
    if cfg is None:
        try:                                   # the binary or the user failed: the render still says what is wanted
            want = render(st, sec, pool_exits, net.node_addresses(runner, st), decision)
            ru_guard(st, want)
        except Exception:                      # noqa: BLE001 — not known: nothing direct is wanted
            want = None
    if not isinstance(e, KaskadError):
        e = KaskadError(tr("gw_xray.prepare_failed", err=e))
    lock = _lock(lock_wait)
    if lock is None:                           # another apply holds xray: it closes (it draws the same state)
        return e
    try:
        n = _close_ru(runner, want, out)
    finally:
        _unlock(lock)
    data = dict(getattr(e, "data", None) or {})
    if n:
        data["ru_closed"] = n
    elif out.get("ru_open"):
        data["ru_open"] = out["ru_open"]
    e.data = data
    return e


def _drop_tmp():
    """No ``xray.new.json`` is left by any failure (a test of the next call would see a stranger)."""
    try:
        os.unlink(os.path.join(os.path.dirname(config_path()), "xray.new.json"))
    except OSError:
        pass


def ru_direct_paths(cfg, include_ru_exits=True):
    """{(inbound tag, user)} the config ``cfg`` sends DIRECTLY by the lists of Russia (the rules «direct» of
    ``rules.apply`` naming ``ext:roscomvpn-…``: the direct group and the networks of Russia) — or to a RUSSIAN exit
    («gr-<id>», Q2: the home router of a Russian group is «Россия напрямую» for D-136 as the node's own address is;
    SEC-s1-q2 С-1). A route «напрямую» chosen for a device is not here: it names no list."""
    out = set()
    rules = ((cfg or {}).get("routing") or {}).get("rules") if isinstance(cfg, dict) else None
    marks = tuple("ext:%s:" % a for a in (rules_apply.GEOSITE_ASSET, rules_apply.GEOIP_ASSET))
    for r in rules if isinstance(rules, list) else ():
        if not isinstance(r, dict) or not _ru_out_tag(r.get("outboundTag"), include_ru_exits=include_ru_exits):
            continue
        names = [x for x in list(r.get("domain") or []) + list(r.get("ip") or []) if isinstance(x, str)]
        if not any(x.startswith(marks) for x in names):
            continue
        users = r.get("user") if isinstance(r.get("user"), list) else [None]
        for tag in r.get("inboundTag") or [None]:
            for u in users:
                out.add((tag, u))
    return out


def _ru_out_tag(t, include_ru_exits=True):
    """«direct» or the outbound of a Russian exit («gr-<id>», any protocol): where «Россия напрямую» goes (D-136)."""
    return t == "direct" or (include_ru_exits and isinstance(t, str) and t.startswith(exits.RU_PREFIX))


def _is_local_dns_redirect(ob):
    """True when ``ob`` is one of the gateway's local dnsmasq freedom redirects (``gw-dns-local``, ``gw-dns-ru``):
    hardcoded ``settings.redirect`` to a private/loopback IPv4 on a gateway dnsmasq port — never leaves the node."""
    if not isinstance(ob, dict) or ob.get("protocol") != "freedom" or ob.get("tag") not in LOCAL_DNS_TAGS:
        return False
    redir = ((ob.get("settings") or {}).get("redirect") if isinstance(ob.get("settings"), dict) else None) or ""
    host, sep, port_s = str(redir).rpartition(":")
    if not sep or not port_s.isdigit():
        return False
    from . import dns as dnsd
    if int(port_s) not in (dnsd.PORT, dnsd.PORT_RU):
        return False
    try:
        ip = ipaddress.IPv4Address(host)
    except ValueError:
        return False
    return ip.is_private or ip.is_loopback


def _direct_tags(cfg, include_ru_exits=True):
    """The tags of the outbounds that go out from the node itself — ``freedom`` without a mark or an interface (a
    freedom with ``sockopt.mark`` is a leg of an AWG exit; ``gw-dns-local``/``gw-dns-ru`` redirect to local dnsmasq) —
    and every outbound of a RUSSIAN exit («gr-<id>»: the
    freedom with the mark of its AWG leg or a vless; SEC-s1-q2 С-1 — Russia through a home router needs the consent
    ⚠РФ as Russia from the node's address does)."""
    out = set()
    for ob in (cfg or {}).get("outbounds") or [] if isinstance(cfg, dict) else ():
        if include_ru_exits and isinstance(ob, dict) and isinstance(ob.get("tag"), str) and ob["tag"].startswith(exits.RU_PREFIX):
            out.add(ob["tag"])
            continue
        if not isinstance(ob, dict) or ob.get("protocol") != "freedom" or not isinstance(ob.get("tag"), str):
            continue
        if _is_local_dns_redirect(ob):
            continue
        ss = ob.get("streamSettings")
        so = (ss.get("sockopt") or {}) if isinstance(ss, dict) else {}
        if not (isinstance(so, dict) and (so.get("mark") or so.get("interface"))):
            out.add(ob["tag"])
    return out


def direct_matched(cfg, include_ru_exits=True):
    """{(inbound tag, user)} of EVERY rule that sends some destinations (any ``domain`` / ``ip`` matcher, not only the
    lists of Russia) straight out of the node (``_direct_tags``) — REV-s1-b7-sec-2 Н-1: the last line knows no form of
    «Россия напрямую» but this. Without the permission ⚠РФ the render draws no such rule at all (the lists rules of
    ``rules.apply`` are the only ones, and the route «напрямую» of a device is a rule without a matcher); ``None`` —
    a rule without ``inboundTag`` / ``user`` (every inbound, every user)."""
    out = set()
    tags = _direct_tags(cfg, include_ru_exits=include_ru_exits)
    rules = ((cfg or {}).get("routing") or {}).get("rules") if isinstance(cfg, dict) else None
    for r in rules if isinstance(rules, list) else ():
        if not isinstance(r, dict) or r.get("outboundTag") not in tags:
            continue
        if not (r.get("domain") or r.get("ip")):
            continue
        users = r.get("user") if isinstance(r.get("user"), list) and r.get("user") else [None]
        inb = r.get("inboundTag") if isinstance(r.get("inboundTag"), list) and r.get("inboundTag") else [None]
        for tag in inb:
            for u in users:
                out.add((tag, u))
    return out


def _close_ru(runner, cfg, out, ran=None, why=None):
    """The new config ``cfg`` was NOT put in place (xray refused it, nginx of the site, no gw_xports, a failure between
    the file and the restart) while the config that RUNS (``ran["running"]`` — taken before the file was written,
    REV-s1-b5 З2) or the one on the disk (what a reboot or ``gw check --repair`` starts) sends Russia directly to
    someone ``cfg`` no longer does (the choice «Россия напрямую» or the consent ⚠РФ went, the device or the person is
    off or gone, another route; SEC-s1-r2 З2): xray is stopped and that file goes. SOCKS5 and VLESS stop until xray
    takes a config of the state — never «Россия напрямую» without the choice. Under the xray lock.

    xray still running after ``disable --now`` (REV-s1-b5 П1): ``stop``, then ``kill``. «Stopped» is only a KNOWN
    ``inactive`` / ``failed`` (``gsys.unit_stopped``, REV-s1-b6-sec Н-1); else, or when the file of direct rules could
    not be removed — ``out["ru_open"]`` and an honest warning instead of «stopped». What may run is kept in the mark
    (``pending``, B7): the next call closes again even when the file on the disk already is the new one (REV-s1-b6 №1)
    and the render is not noted as applied. ``why`` "xports" — no gw_xports: one text instead of «not updated …
    catches up» next to «stopped» (П3).
    -> the number of paths closed (0 — nothing was closed)."""
    ran = ran or {}
    want = ru_direct_paths(cfg)
    may = ru_direct_paths(_read_config(config_path())) | (pending() or set())
    if "running" in ran:
        may |= ru_direct_paths(ran["running"])
    gone = may - want
    if not gone:
        _narrow(want)                          # the choice came back: the mark no longer says «open» (придирка 2)
        return 0
    # B7 (REV-s1-b6-sec Н-1): the mark first — what may run stays known to the next call whatever happens below; then
    # the file goes BEFORE the stop, so neither a reboot nor the watchdog (``net check --repair``, ``restart`` of a
    # needed xray without the xray lock, gw/ops.py) starts xray with it in between (LoadCredential fails without it).
    # The mark is no point of failure (круг 2, -sec С-1): no place took it — the file is renamed, its paths the mark
    marked = _note_pending(may, open_n=len(gone))
    left = not _take_file(keep=not marked)
    left = left and bool(ru_direct_paths(_read_config(config_path())) - want)
    stop(runner)
    for argv in (["systemctl", "stop", UNIT], ["systemctl", "kill", "--signal=SIGKILL", UNIT]):
        if gsys.unit_stopped(runner, UNIT):
            break
        runner.run(argv)
    stopped = _wait_stopped(runner)
    if left or not stopped:
        # KNOWN stopped only (inactive / failed): «activating», an unreachable bus, a timeout — Russia may still go
        # directly; the mark stays, the next call closes again and the render is not noted as applied
        out["ru_open"] = len(gone)
        if stopped:
            text = tr("gw_xray.warn.ru_stopped_left")
        else:
            text = tr("gw_xray.warn.ru_open") + (" " + tr("gw_xray.warn.ru_file_left") if left else "")
        out.setdefault("warnings", []).append(text)
        util.log_tr("gw_xray.log.ru_open" if not stopped else "gw_xray.log.ru_left", n=len(gone))
        return 0
    _clear_pending()                           # nothing runs, no file of direct rules: the next start reads the state
    net.xports_settle(runner, ())                  # its ports leave gw_xports only now (REV-s1-t45 П2)
    out["ru_closed"] = len(gone)
    warns = out.setdefault("warnings", [])
    if why == "xports":
        warns[:] = [w for w in warns if w != tr("gw_xray.warn.no_xports")]
        warns.append(tr("gw_xray.warn.ru_closed_xports"))
    else:
        warns.append(tr("gw_xray.warn.ru_closed"))
    util.log_tr("gw_xray.log.ru_closed", n=len(gone))
    return len(gone)


def _take_file(keep=False):
    """The file of the config off the name the unit reads (``LoadCredential``): removed, or renamed to
    ``xray.closed.json`` when ``keep`` (no mark was written: the file is the mark) or when it cannot be removed. -> True
    when no file is left under that name."""
    p = config_path()
    if not os.path.lexists(p):
        return True
    rename = (lambda: os.replace(p, closed_path()))
    remove = (lambda: os.unlink(p))
    hows = (rename, remove) if keep else (remove, rename)
    if os.path.lexists(closed_path()) and \
            ru_direct_paths(_read_config(p)) <= ru_direct_paths(_read_config(closed_path())):
        hows = (remove,)                       # the closed file already says what may run (придирка 1): kept as it is
    for how in hows:
        try:
            how()
            return True
        except FileNotFoundError:
            return True
        except OSError as e:
            util.log_tr("gw_xray.log.api_file", err=e)
    return False


KILL_WAIT_S = 5.0                      # ``systemctl kill`` does not wait for the process (придирка 1 REV-s1-b7)


def _wait_stopped(runner, wait=None):
    """The unit KNOWN stopped, asked again for up to KILL_WAIT_S s: after SIGKILL ``ActiveState`` is still ``active`` /
    ``deactivating`` for a moment."""
    end = time.monotonic() + (KILL_WAIT_S if wait is None else wait)
    while True:
        if gsys.unit_stopped(runner, UNIT):
            return True
        if time.monotonic() >= end:
            return False
        time.sleep(0.2)


def _stop_locked(runner, out, seq, fp, lock_wait):
    """«xray не нужен» under the xray lock (REV-s1-b1 П2, SEC-s1-b1 П-1): a render older than the applied one never stops
    the xray a fresher one runs (``ops._apply`` started it with exits a moment ago), and gw_xports shrinks only while no
    other process opens its ports."""
    lock = _lock(lock_wait)
    if lock is None:
        out["lock_timeout"] = True             # the collector catches up (§2.5)
        out.setdefault("warnings", []).append(tr("gw_ops.warn.xray_deferred"))
        util.log_tr("gw_xray.log.lock_timeout", s=lock_wait)
        return out
    try:
        if not _fresher(seq):
            out["stale"] = True                # a fresher render is in xray already: it is not stopped
            return out
        out["stopped"] = stop(runner)
        if not gsys.unit_stopped(runner, UNIT):
            # B7 (REV-s1-b6-sec Н-1): not KNOWN stopped — what may run sends Russia directly: stop, kill, the mark
            _close_ru(runner, None, out)
        if gsys.unit_stopped(runner, UNIT):
            _clear_pending()
            net.xports_settle(runner, ())              # its ports leave gw_xports only now (REV-s1-t45 П2)
            if fp is not None or seq is not None:
                note_applied(fp, seq)                  # REV-s1-t45 П1: not drawn again (and stopped) every tick
        return out
    finally:
        _unlock(lock)


def _fresher(seq):
    """``seq`` is not older than the number of the render xray runs (``applied``)."""
    done = applied()
    try:
        return seq is None or done.get("seq") is None or int(seq) >= int(done["seq"])
    except (TypeError, ValueError):
        return True


def applied_ok(res):
    """The result of ``apply`` says xray of the gateway runs the config drawn from its pool now (or is not needed):
    no error, nothing deferred, stale, waiting for its lock or for gw_xports, no restart owed (REV-s1-q4-2 С-1)."""
    return isinstance(res, dict) and not any(res.get(k) for k in (
        "error", "lock_timeout", "stale", "deferred", "xports_missing", "restart_owed", "ru_open"))


def apply_now(st, sec, runner, pool_exits, lock_wait=60, answer=True, owner=True):
    """``apply`` of a change made under the STATE lock (``gw/ops._apply``, ``rules/ops.apply``; §2.4, §2.5): the
    decision as the collector left it (``exits.decision``: pins.json and the snapshot — no move is undone), the number
    of the render taken now (the state lock orders the numbers) and its fingerprint (``collect.fingerprint``: the
    collector does not draw the same again). Under ``after_answer`` (a write of the panel) a restart waits for its
    answer (ANSWER; the mark of it is set under the xray lock); ``answer`` False — never (T-3318-recheck Н-1: a line of
    the pool holds another exit now, ``ops._apply``). ``owner`` False — not a change of the owner (``gw apply --auto``:
    a refresh of a subscription) — the last step «блок» it brings stays live, as the collector's (LV8).
    -> (the result of ``apply``, the decision)."""
    from . import collect
    dec = exits.decision(st, pool_exits=pool_exits)
    seq = next_seq()
    fp = collect.fingerprint(st, dec, pool_exits)
    ans = answer and getattr(_AFTER, "box", None) is not None
    return apply(st, sec, runner, pool_exits, decision=dec, seq=seq, fp=fp, lock_wait=lock_wait, cut_ru=True,
                 owner=bool(owner), defer_restart=ANSWER if ans else False), dec


def _apply_locked(st, sec, runner, cfg, text, xray, copied, decision, defer_restart, skip_rejected, out, ran=None,
                  cut_ru=False, owner=False):
    """The steps under the xray lock. -> False when nothing may be noted as applied (deferred). ``ran`` (a dict) gets
    "cfg" — the config xray runs after it (the one on the disk; redrawn when a healed pool changed it)."""
    ran = {} if ran is None else ran
    path = config_path()
    restart = False
    later = False                              # REV-3318-post-stand З-1: a restart found AFTER the file — may wait too
    active = gsys.unit_active(runner, UNIT)
    owed = pending() is not None               # B7: what runs is not known to be the file (REV-s1-b6 №1, Б2)
    try:
        if util.read_text(path) != text:
            old = _read_config(path)
            ran["running"] = old               # what runs (and boots) before the file changes (REV-s1-b5 З2)
            tags = hot_tags(st, sec)
            whole = whole_tags()               # T-3318 С-2: the bridge gw-tt — replaced whole, never a restart for it
            why = {}                           # 3.3.7.26: the reason of a restart for the journal (``restart_line``)
            plan = hot_plan(old, cfg, tags, modes=add_modes(st, sec), seen=_hy2_seen(runner), whole=whole,
                            owner=owner, why=why) if (active and not owed
                                                      and core_activation().get("state") != "pending") else None   # owed: the running config is not ``old``
            refused = None                     # ANSWER: the refusal of ``xray -test`` — not asked a second time below
            # under the xray lock (П3 З-2); an address it sends from gone — no window of the storm (П6); back — the
            # window as any change (П7, REV-3315-p256 З-1: a flapping address restarted xray every round)
            defer = (not restart_due(sends=sends_changed(old, cfg))) if defer_restart == STORM else defer_restart
            if plan is None and defer and active and not owed and isinstance(old, dict) \
                    and not ru_direct_paths(old) - ru_direct_paths(cfg):
                # never deferred when the new config takes direct rules of Russia away (REV-s1-b5 П4); after the
                # answer of the panel (ANSWER) — only a config xray takes: a refusal goes the usual way, in the answer
                refused = _takes(runner, xray, path, text) if defer == ANSWER else None
                if refused is None:
                    out["deferred"] = True     # file on disk = what runs: the next call restarts once the gap passed
                    if defer == ANSWER:
                        _after_owe(getattr(_AFTER, "box", None))    # under this lock: the collector waiting sees it
                        note = cut_note(old, cfg, tags, owner=owner, whole=whole)
                        if note:
                            out["notes"] = [note]      # said in the answer: the restart still comes
                    return False
            pure = plan is not None and _strip(old, tags) == _strip(cfg, tags)
            tmp = os.path.join(os.path.dirname(path), "xray.new.json")      # xray picks the format by extension
            util.atomic_write(tmp, text, 0o600)
            if not pure:                       # the base changed: the second xray with the geo files checks it first
                recent = skip_rejected and _refused_recently(text) is not None
                try:
                    if refused is not None and not isinstance(refused, _NotTested):
                        raise refused          # П3 З-4: this very text was refused a moment ago — straight to healing
                    _test(runner, xray, tmp, text, skip_rejected)
                except KaskadError:
                    if recent or not _healed(runner, xray):  # refused a moment ago: no test, no healing again
                        raise
                    # REV-s1-t11-2 С2-2: a line of the pool xray refuses no longer «poisons» the config — built
                    # again (by the same decision) without it (or in the form of 3.3.5) and asked once more; the API
                    # plan was drawn against the poisoned config — xray restarts instead
                    cfg = render(st, sec, exits.pool(runner, roles=exits.ROLES), net.node_addresses(runner, st), decision)
                    ru_guard(st, cfg)          # D-136: the redrawn config passes the last line too
                    ran["want"] = cfg
                    text = util.json_text(cfg)
                    util.atomic_write(tmp, text, 0o600)
                    plan = None
                    why.setdefault("code", "healed")   # a plan there was: the healing is why it restarts
                    _test(runner, xray, tmp, text, False)
                out["tested"] = True
            try:
                _front().before_xray(runner, cfg)      # nginx of the site behind xray before xray takes 443
            except KaskadError as e:
                os.unlink(tmp)
                raise KaskadError(tr("gw_xray.site_failed", err=e))
            guard = guarded_ports(cfg)
            need_local_dns = any(isinstance(ob, dict) and ob.get("tag") in LOCAL_DNS_TAGS
                                 for ob in cfg.get("outbounds") or ())
            if (guard and not net.xports_add(runner, guard)) or (
                    need_local_dns and not net.xray_dns_ready(runner, st)):  # its new ports/fences settled BEFORE open
                # REV-s1-b1 З1, SEC-s1-b1 З-1: no gw_xports in the live table (3.3.5, ``nft.apply`` failed) or nft
                # refused — the config of stage 1 would open pool-socks and probe-<id> to every user of the node: the
                # file stays as it is (and what runs with it), the number stays wanted; the table comes first
                os.unlink(tmp)
                out["xports_missing"] = True
                out.setdefault("warnings", []).append(tr("gw_xray.warn.no_xports"))
                util.log_tr("gw_xray.log.no_xports")
                return False
            # B7: the mark BEFORE the file changes — a failure after the rename (enable, daemon-reload, the restart)
            # leaves the old process running a config the disk no longer has; the next call restarts, not «equal».
            # A mark no place takes is no failure (круг 2, -sec С-1): the closing below has ``ran["running"]``
            if not _note_pending(ru_direct_paths(old)) and ru_direct_paths(old) and not os.path.lexists(closed_path()):
                # REV-s1-b7-2 придирка 1: no place took the mark — the file that RUNS becomes the mark
                # (``xray.closed.json`` = ``old``), not the new one a later closing would rename; an OSError here
                # closes below (``ran["running"]``)
                os.replace(path, closed_path())
            os.rename(tmp, path)
            out["changed"] = True
            out["before"] = True
            if plan is not None:
                plan["adapters"] = hot_adapters(st, sec)
                from . import pins as PN
                want_bo = (decision or {}).get("gw_all")
                prev_bo = _LAST_BO["gw_all"]
                if prev_bo is None:
                    prev_bo = (PN.read() or {}).get("gw_all")
                rm_obs = set(plan.get("rm_outbounds") or ())
                plan["bo_changed"] = bool(want_bo and ((prev_bo is not None and prev_bo != str(want_bo))
                                                       or (prev_bo in rm_obs)))
            want_bo = (decision or {}).get("gw_all")
            if plan is not None and hot_apply(runner, xray, plan, bo=want_bo):
                if want_bo and (plan.get("routing") is not None and _has_bal(plan["routing"], "gw-all")
                                or (plan.get("has_gw_all") and plan.get("bo_changed"))):
                    _LAST_BO["gw_all"] = str(want_bo)
                elif plan.get("routing") is not None and not _has_bal(plan["routing"], "gw-all"):
                    _LAST_BO["gw_all"] = None
                ran["running"] = cfg           # the running xray took it through the API
                _clear_pending()
                out["hot"] = dict((k, len(v)) for k, v in plan.items() if isinstance(v, list) and v)
                if plan.get("routing") is not None:
                    out["hot"]["routing"] = 1
                _hy2_note(runner, cfg)
                left = whole_left(old, cfg, whole) if isinstance(old, dict) else []
                if left:                       # T-3318 С-2: an account of the bridge left — what it has open goes now
                    out["whole_cut"] = cut_whole_conns(runner, old, left)
                    if out["whole_cut"] is None:
                        restart = later = True     # not known to be cut: the restart of before cuts it (and says so)
                        out["notes"] = [tr("gw_xray.cut_note")]
                lost = ru_lost(old, cfg) if cut_ru and isinstance(old, dict) else set()
                if lost:                       # T-q Н-5x: what went through the old Russian router goes, as the kernel's
                    out["ru_cut"] = cut_ru_conns(runner, old, lost)
            else:
                restart = True
                if plan is None and active and not owed:
                    restart_line(why.get("code"))
                # the API refused what it was asked, or a restart is owed already (another write a moment ago)
                later = plan is not None or owed
                note = cut_note(old, cfg, tags, owner=owner, whole=whole) if isinstance(old, dict) else None
                if note:
                    out["notes"] = [note]
            if later and defer_restart == ANSWER and _answer_later(runner, xray, path, text, old, cfg, out, active):
                return False
        elif owed:
            # REV-3318-post-stand З-1: the restart a write of the panel owes to its answer (``_answer_later``: the mark
            # «owed» with nothing of Russia the config does not allow) — the collector waits for it, AFTER_HOLD_S at
            # most; another write of the panel meanwhile owes it to its own answer
            if defer_restart == STORM and _after_held() and not (pending() or set()) - ru_direct_paths(cfg):
                out["deferred"] = True
                return False
            if defer_restart == ANSWER and _answer_later(runner, xray, path, text, cfg, cfg, out, active):
                return False
            restart = True                             # the file is the render, the process may not be: run the file
        if copied and not restart and active:
            restart = True                             # a new xray (the pinned version came): run it, not the old file
            out["binary"] = True
            restart_line("binary")                     # REV-26-rest F3: this restart says why too
        if not out.pop("before", False):
            try:                                       # the same config, xray (re)starting: 443 free for it first
                _front().before_xray(runner, cfg)
            except KaskadError as e:                   # the same words as for a new config (REV-3316-tls П-2)
                raise KaskadError(tr("gw_xray.site_failed", err=e))
        r = gsys.ensure_unit(runner, UNIT, unit_text(xray, gate=gate_line(runner)), restart=restart)
        ran["cfg"] = cfg
        if r["started"] or r["restarted"]:
            ran["running"] = cfg               # runs the file on the disk now
            _clear_pending()
        out["started"], out["restarted"] = r["started"], r["restarted"]
        if r["started"] or r["restarted"]:
            _restarted(runner, cfg)
            _LAST_BO["gw_all"] = "" if r["restarted"] else (
                str((decision or {}).get("gw_all")) if (decision or {}).get("gw_all") else None
            )
    finally:
        w = _front().after_xray(runner)                # nginx follows what xray runs now
        if w:
            out.setdefault("warnings", []).append(w)
    return True


def restart_line(code):
    """3.3.7.26 (stand 3.3.7.25 6-1): a running xray restarted for a new config logs why — ``gw exit-del`` restarted it
    without a word (the devices of a group left without exits go to «блок»: LV8 cuts what they have open), while a hot
    apply always says what it did. ``code`` — of ``hot_plan(why=…)``; unknown or None — "other". One line per restart
    decided (a restart waiting for the answer of the panel or for the storm window is told when it is decided)."""
    code = code if code in RESTART_WHY else "other"
    with util.journal_lang():
        util.log_action(tr("gw_xray.log.restart", why=tr("gw_xray.restart_why." + code)))


RESTART_WHY = ("base", "user_left", "user_block", "group_block", "socks_new", "hy2_seen", "ext_rules", "too_many",
               "no_api", "healed", "binary", "other")


def _answer_later(runner, xray, path, text, old, cfg, out, active=True):
    """REV-3318-post-stand З-1: ANSWER (a write of the panel, ``after_answer``) and a restart found only AFTER the file
    was replaced and the API was asked — what an account of the bridge gw-tt left open not known to be cut
    (``cut_whole_conns`` None: no ``ss``, a kernel without INET_DIAG_DESTROY), the API refused the plan, or a restart
    owed already (``pending``: another write a moment ago) — waits for the answer as well: the mark «a restart owed»
    (the call after the answer and, the panel gone, the collector after AFTER_HOLD_S restart the file on the disk) and
    the mark of the answer (``_after_owe``: a new token — this write owns the restart). Never for a config that takes
    direct rules of Russia away (REV-s1-b5 П4) — from the file before (``old``) or from what the running process may
    still send (``pending``) —, nor for one ``xray -test`` refuses (the usual way: the refusal in the answer), nor when
    xray is not running (a start cuts no answer); no place for the mark — the restart now. -> True when deferred."""
    box = getattr(_AFTER, "box", None)
    if box is None or not active or not isinstance(old, dict):
        return False
    allowed = ru_direct_paths(cfg)
    if ru_direct_paths(old) - allowed or (pending() or set()) - allowed:
        return False
    if not out.get("tested") and _takes(runner, xray, path, text) is not None:
        return False
    if pending() is None and not _note_pending(set()):
        return False
    _after_owe(box)                            # under the xray lock: the collector waiting for it sees it
    out["deferred"] = True
    return True


def _takes(runner, xray, path, text):
    """ANSWER (``after_answer``): ``xray -test`` of the config ``text`` (its file removed either way) -> None — taken,
    else the refusal (KaskadError) for the usual path; the file not written — a KaskadError the usual path does not
    reuse (it writes and tests itself)."""
    tmp = os.path.join(os.path.dirname(path), "xray.new.json")
    try:
        util.atomic_write(tmp, text, 0o600)
        _test(runner, xray, tmp, text, False)
        return None
    except KaskadError as e:
        return e
    except OSError as e:
        return _NotTested(str(e))
    finally:
        _drop_tmp()


class _NotTested(KaskadError):
    """``_takes`` could not even write the file: no refusal of xray — the usual path writes and tests again."""


def _refused_recently(text):
    """The record of ``xray.rejected`` when this very text was refused less than REJECT_RETRY_S ago, else None."""
    h = hashlib.sha1(text.encode("utf-8")).hexdigest()
    rej = rejected_info()
    if rej.get("hash") == h and time.time() - float(rej.get("at") or 0) < REJECT_RETRY_S:
        return rej
    return None


def _test(runner, xray, tmp, text, skip_rejected):
    """``xray -test`` of the new file; a refusal is remembered (``xray.rejected``) and raised for people."""
    h = hashlib.sha1(text.encode("utf-8")).hexdigest()
    rej = rejected_info()
    recent = _refused_recently(text) if skip_rejected else None
    if recent is not None:
        os.unlink(tmp)
        raise KaskadError(tr("gw_xray.config_refused", err=recent.get("error") or "?"))
    res = runner.run([xray, "-test", "-c", tmp], timeout=30)
    if res.ok:
        return
    try:
        os.unlink(tmp)
    except OSError:
        pass
    lines = [ln.strip() for ln in (res.out + "\n" + res.err).splitlines() if ln.strip()]
    err = util.redact(" | ".join(lines[-3:]) or tr("gw_xray.why.code", rc=res.rc))
    try:
        util.ensure_run_dir(os.path.dirname(paths.xray_rejected()))     # /run/kaskad: 0711, never 0700
        first = rej.get("first_at") if rej.get("hash") == h else None
        util.atomic_write(paths.xray_rejected(), util.json_text(
            {"hash": h, "at": int(time.time()), "first_at": first or int(time.time()), "error": err}), 0o600)
    except OSError:
        pass
    raise KaskadError(tr("gw_xray.config_refused", err=err))


def rejected_info():
    """{"hash", "at", "first_at", "error"} of the last config ``xray -test`` refused ({} — none)."""
    doc = _read_config(paths.xray_rejected())
    return doc if isinstance(doc, dict) else {}


# ── the order of the renders (§2.5, §2.7) ──────────────────────────────────

def read_seq():
    """The number of the last render taken (0 — none yet)."""
    try:
        return int(util.read_text(paths.xray_seq()).strip() or 0)
    except (TypeError, ValueError, AttributeError):
        return 0


def next_seq():
    """Take the next number of a render — under the STATE lock (the collector in its tick, ``ops._apply``): the lock
    orders the numbers, a bigger one is drawn by a fresher state."""
    n = read_seq() + 1
    os.makedirs(os.path.dirname(paths.xray_seq()), exist_ok=True)
    util.atomic_write(paths.xray_seq(), "%d\n" % n, 0o600)
    return n


def applied():
    """{"fp", "seq"} of the render xray runs now ({} — not known)."""
    doc = _read_config(paths.xray_decision())
    return doc if isinstance(doc, dict) else {}


def note_applied(fp, seq):
    try:
        util.atomic_write(paths.xray_decision(), util.json_text({"fp": fp, "seq": seq}), 0o600)
    except OSError as e:
        util.log_tr("gw_xray.log.api_file", err=e)
    _after_failed_clear()                      # П3 З-1: xray runs the state now — a failure after an answer is over


def render_wanted(fp):
    """The collector draws anew: another fingerprint than the applied one, or a number taken and not applied (a
    timeout of the lock, a deferred restart, a failure) — §2.5, §2.7."""
    done = applied()
    if done.get("fp") != fp:
        return True
    try:
        return read_seq() > int(done.get("seq") or 0)
    except (TypeError, ValueError):
        return True


def restart_due(now=None, sends=False):
    """The collector may restart xray now: its last restart was RESTART_GAP_S ago or more (the storm, §2.5) and no
    write of the panel owes a restart after its answer (``after_answer``, AFTER_HOLD_S at most). ``sends`` — the
    address an outbound sends from is gone from the render (``sends_changed``: an address of «Адреса сервера» gone from
    the machine — 3.3.7.15 П6, T-3315 п. 2.6): no window of the storm — nft took its SNAT away in the same round, and
    what xray sends from a gone address is dead anyway; the restart owed to the answer of the panel still holds it
    back. An address back keeps the window (П7, REV-3315-p256 З-1): xray sends from the main address meanwhile."""
    if _after_held(now):
        return False
    if sends:
        return True
    try:
        age = (time.time() if now is None else now) - os.stat(_restart_stamp()).st_mtime
    except OSError:
        return True
    return age >= RESTART_GAP_S or age < 0


def _sends(cfg):
    """{tag: sendThrough} of the outbounds of ``cfg`` (Ш4: the xray exits; Н4: «direct»)."""
    return dict((o.get("tag"), o.get("sendThrough")) for o in (cfg or {}).get("outbounds") or []
                if isinstance(o, dict) and o.get("tag"))


def sends_changed(old, new):
    """An outbound of both configs no longer sends from the address it sent from (``sendThrough`` gone or changed) —
    what an address of the machine gone does to the render (``mip.plan``). The address back (no ``sendThrough`` before)
    is not that (3.3.7.15 П7, REV-3315-p256 З-1): xray sends from the main address meanwhile and nothing is cut, so it
    waits for the window of the storm — a flapping address restarts xray once a window, not every round. An outbound
    that comes or goes (an exit added, removed, off by its quota) is not that either: the storm keeps its window."""
    if not isinstance(old, dict) or not isinstance(new, dict):
        return False
    a, b = _sends(old), _sends(new)
    return any(a[t] and a[t] != b[t] for t in set(a) & set(b))


def _restart_stamp():
    return os.path.join(paths.gw_run_dir(), "xray-restart.stamp")


# ── a restart after the answer of the panel (3.3.7.15 П3; stand T-3315 п. 1.7) ──
# The panel on the domain on 443 sits behind this xray (VLESS TLS in front of the site: its fallback to nginx): a
# write of the panel that restarted xray inside the request lost its own answer («Empty reply from server», the
# change applied). Under ``after_answer()`` (the thread of that request) a restart its apply needs is deferred the
# way the storm defers it (``defer_restart``: the file is not replaced, nothing noted — anyone's next call draws it
# again), but only after ``xray -test`` took the new config; the mark ``xray-after.json`` {token, at}, set under the
# xray lock, holds the restarts of the collector back for AFTER_HOLD_S at most (``restart_due``, asked by the collector
# under the same lock — STORM); the panel calls ``ops.xray_after_answer`` right after its answer has left
# (``Request.after``). A dead panel — the collector restarts after the hold; a reboot takes the mark away with /run.
# A restart found only after the file was replaced and the API asked (the bridge gw-tt, the API refused) — the file
# stays, the mark «owed» (``pending``) makes that call restart it (``_answer_later``, REV-3318-post-stand З-1).
# A failure of that call stays as ``xray-after-failed.json`` until a render is applied (``after_failed``): the
# warning of ``GET /api/status`` (the overview), ``kaskadctl summary`` and ``gw status`` (З-2).
# T-3318-recheck Н-1: a write whose apply is a child process — ``gokaskad --egress-add`` / ``--egress-del`` /
# ``--egress-replace`` / ``--egress-ru-apply`` and their ``kaskadctl gw apply`` — is out of reach of the thread-local
# scope: the child restarted xray itself and cut the answer. The scope hands its own token to the child
# (``after_env``: AFTER_ENV in the environment of ``ops.script_env``), every kaskadctl under it runs its command
# under ``after_answer`` with that token (``after_child``, ``kaskad.cli.main``) — the same deferral, the mark of the
# same token; back in the panel the mark of that token makes the restart this write's (``after_adopt``). Without the
# token (SSH, the menu, the bot, MCP, the timers, the tunnel of the panel) — nothing changes.

_AFTER = threading.local()


@contextlib.contextmanager
def after_answer():
    """The scope of one write of the panel (its thread) -> {"token": None | str}: a token — a restart is owed, the
    caller runs ``ops.xray_after_answer(runner, token)`` once its answer has left."""
    prev = getattr(_AFTER, "box", None)
    box = {"token": None}
    _AFTER.box = box
    try:
        yield box
    finally:
        _AFTER.box = prev


def after_env():
    """T-3318-recheck Н-1: the environment of a child process of a write of the panel (``ops.script_env``) —
    {AFTER_ENV: the token of this write} under ``after_answer``, {} outside it (the CLI, the tunnel of the panel). One
    token per write, however many children it runs (``box["child"]``); a child that runs a child of its own
    (``after_child``) hands on the token of the panel (``box["as"]``) — the panel finds it in the mark."""
    box = getattr(_AFTER, "box", None)
    if box is None:
        return {}
    if not box.get("child"):
        box["child"] = box.get("as") or os.urandom(8).hex()
    return {AFTER_ENV: box["child"]}


def after_adopt(box):
    """T-3318-recheck Н-1, back in the panel after its children: the mark holds the token a child of this write owed
    (its ``gw apply`` deferred the restart to this answer, ``after_child``) — the restart is this write's
    (``box["token"]``). Another token in the mark — a later write owns the restart; no mark — nothing owed. -> True
    when adopted."""
    child = box.get("child") if isinstance(box, dict) else None
    if child and after_token() == child:
        box["token"] = child
        return True
    return False


@contextlib.contextmanager
def after_child(environ=None):
    """T-3318-recheck Н-1, the other side: kaskadctl started by a child of a write of the panel (AFTER_ENV — its token,
    16 hex) runs its command under ``after_answer`` with that token — ``_after_owe`` writes it, not a new one, so the
    panel finds its own token in the mark (``after_adopt``) and restarts right after its answer. No token or not
    16 hex (SSH, the menu, the bot, MCP, the timers) -> None: nothing changes."""
    tok = str((os.environ if environ is None else environ).get(AFTER_ENV) or "")
    if not _AFTER_TOKEN.match(tok):
        yield None
        return
    with after_answer() as box:
        box["as"] = tok
        yield box


def _after_path():
    return os.path.join(paths.gw_run_dir(), "xray-after.json")


def _after_owe(box):
    """The mark of a restart owed to the answer (under the state lock of the write and the xray lock of its apply): a
    new token each write (a later write owns the restart, the call of an earlier one does nothing). A mark that can't
    be written holds nothing back — the call after the answer comes anyway. A child of a write of the panel
    (``after_child``) — the token of that write (``box["as"]``): the panel restarts by it."""
    if box is None:
        return
    box["token"] = box.get("as") or os.urandom(8).hex()
    try:
        util.ensure_run_dir(paths.gw_run_dir())
        util.atomic_write(_after_path(), util.json_text({"token": box["token"], "at": int(time.time())}), 0o600)
    except OSError as e:
        util.log_action("GW xray: the mark of the restart after the answer not written (%s)" % type(e).__name__)


def _after_doc():
    doc = _read_config(_after_path())
    return doc if isinstance(doc, dict) else {}


def after_token():
    """The token of the restart a write of the panel owes to its answer now (None — none)."""
    t = _after_doc().get("token")
    return t if isinstance(t, str) else None


def _after_held(now=None):
    at = _after_doc().get("at")
    if isinstance(at, bool) or not isinstance(at, (int, float)):
        return False
    age = (time.time() if now is None else now) - at
    return 0 <= age < AFTER_HOLD_S


def _after_failed_path():
    return os.path.join(paths.gw_run_dir(), "xray-after-failed.json")


def after_failed_note(err):
    """П3 З-1: the restart after the answer of the panel failed — {at, err} (redacted, short) until a render is applied
    (``note_applied``); ``after_failed_text`` says it while it is there (З-2: not «Адреса сервера» only)."""
    try:
        util.ensure_run_dir(paths.gw_run_dir())
        util.atomic_write(_after_failed_path(), util.json_text({"at": int(time.time()), "err": str(err)[:300]}), 0o600)
    except OSError as e:
        util.log_action("GW xray: the mark of the failed restart after the answer not written (%s)" % type(e).__name__)


def after_failed():
    """{"at", "err"} of the restart after the answer that failed and is not made good yet (None — none)."""
    doc = _read_config(_after_failed_path())
    return doc if isinstance(doc, dict) and isinstance(doc.get("err"), str) else None


def after_failed_path():
    """The file of ``after_failed`` (a dependency of the cached overview of the panel)."""
    return _after_failed_path()


def after_failed_text():
    """REV-3318-post-stand З-2: the words of ``after_failed`` where the owner looks — the overview of the panel
    («Требует внимания»), ``kaskadctl summary`` (the header of the SSH menu), ``gw status``, the bot (in the language
    bound now). Files only. -> "" when none."""
    failed = after_failed()
    if not failed:
        return ""
    return tr("gw_xray.warn.after_failed", err=util.redact(failed["err"]).strip() or "?")


def _after_failed_clear():
    if os.path.lexists(_after_failed_path()):
        try:
            os.unlink(_after_failed_path())
        except OSError:
            pass


def after_done(token):
    """The owed restart is made or failed (the collector catches up): the mark of ``token`` goes, another stays.
    Called under the state lock — the only one that writes a mark."""
    if after_token() == token:
        try:
            os.unlink(_after_path())
        except OSError:
            pass


def restart_owed():
    """T-3318-recheck-fix2 №1: the running xray may not run what the last apply drew (and the snapshot of the pool
    remembers) — a write of the panel owes it a restart after its answer (the mark ``xray-after.json``, no restart of
    xray a whole second after it: the call after the answer takes the mark away, a restart of anyone runs the file)
    or what runs is not known to be the file (``pending``). Files only (the clock of the mark and of the stamp — the
    same ``time.time``)."""
    if pending() is not None:
        return True
    doc = _after_doc()
    if not isinstance(doc.get("token"), str):
        return False
    at = doc.get("at")
    if isinstance(at, bool) or not isinstance(at, (int, float)):
        return True
    try:
        return int((util.read_text(_restart_stamp()) or "").strip()) <= at
    except ValueError:
        return True


# ── «what runs may not be the file» (B7: REV-s1-b6 №1, Б2; REV-s1-b6-sec Н-1) ──
# A mark in /run (gone with a reboot — and so is every process that could hold an older config): put BEFORE the file
# changes under a running xray and before a closing; taken away only when xray is KNOWN to run the file on the disk
# (started, restarted, took it by the API) or KNOWN to be stopped with no file of direct rules left. While it is there:
# the next ``apply`` restarts even when the file equals the render, its paths count in what ``_close_ru`` closes, the
# render is not noted as applied (the collector draws again next tick), and ``ru_open`` says Russia may go directly.
# The mark is never a point of failure (B7 круг 2, REV-s1-b7 №1, -sec С-1): /run that takes no write — the same mark in
# /etc/kaskad/gw (a reboot leaves it: one restart owed, harmless); neither — the file of a closing is not removed but
# renamed to ``xray.closed.json`` (no space needed) and its paths are the mark. Every reader takes all three.

def _pending_path():
    return os.path.join(paths.gw_run_dir(), "xray-pending.json")


def _pending_paths():
    """The places of the mark: /run first, /etc/kaskad/gw when /run takes no write."""
    return (_pending_path(), os.path.join(paths.gw_dir(), "xray-pending.json"))


def closed_path():
    """The file of a closing renamed out of the way of the unit (LoadCredential reads ``config_path`` only) when no mark
    could be written: it remembers what may run."""
    return os.path.join(os.path.dirname(config_path()), "xray.closed.json")


def _marks():
    """[(path, doc)] of the marks that exist (a doc that cannot be read — {}: still a mark)."""
    out = []
    for p in _pending_paths():
        if os.path.lexists(p):
            doc = _read_config(p)
            out.append((p, doc if isinstance(doc, dict) else {}))
    return out


def _rows(doc):
    out = set()
    rows = doc.get("paths") if isinstance(doc, dict) else None
    for r in rows if isinstance(rows, list) else ():
        if isinstance(r, list) and len(r) == 2:
            out.add((r[0], r[1]))
    return out


def pending():
    """None — xray runs the file on the disk, or nothing runs; else the set of {(inbound tag, user)} the running process
    may still send directly by the lists of Russia (empty — a restart is owed, nothing of Russia known). A mark that
    cannot be read counts as a mark (a restart owed); so does ``xray.closed.json`` (its paths)."""
    marks = _marks()
    closed = os.path.lexists(closed_path())
    if not marks and not closed:
        return None
    out = set()
    for _p, doc in marks:
        out |= _rows(doc)
    if closed:
        out |= ru_direct_paths(_read_config(closed_path()))
    return out


def _int(v):
    return v if isinstance(v, int) and not isinstance(v, bool) and v > 0 else 0


def _note_pending(ru, open_n=None, told=None):
    """Put (or widen) the mark: ``ru`` — the paths the running process may send directly; ``open_n`` — how many of them
    a closing could not stop (None — as the mark says); ``told`` — the number the collector told the owner (None — as
    the mark says: a restarted collector does not tell the same again). /run, else /etc/kaskad/gw. -> True when a
    mark was written; never raises (False — no place took it: the caller renames the file instead)."""
    old = dict(_marks())
    doc = {}
    for d in old.values():
        doc = d or doc
    ru = set(ru) | (pending() or set())
    rows = sorted([[t, u] for t, u in ru], key=lambda r: (str(r[0]), str(r[1])))
    n = _int(doc.get("open")) if open_n is None else _int(open_n)
    t = _int(doc.get("told")) if told is None else _int(told)
    text = util.json_text({"paths": rows, "open": n, "told": t, "at": int(time.time())})
    for p in _pending_paths():
        try:
            if p == _pending_path():
                util.ensure_run_dir(os.path.dirname(p))
            util.atomic_write(p, text, 0o600)
        except OSError as e:
            util.log_tr("gw_xray.log.api_file", err=e)
            continue
        for q in old:                          # one mark: the other place goes (it would say an older number)
            if q != p:
                _unlink(q)
        return True
    return False


def _unlink(p):
    try:
        os.unlink(p)
    except FileNotFoundError:
        pass
    except OSError as e:                       # stays: the next call restarts once more — never the other way round
        util.log_tr("gw_xray.log.api_file", err=e)


def _clear_pending():
    for p in _pending_paths() + (closed_path(),):
        _unlink(p)


def _narrow(want):
    """The mark says how many paths are open WITHOUT the choice: when the choice came back (the consent ⚠РФ, «Россия
    напрямую»), fewer (REV-s1-b7 придирка 2). The paths stay: the process may still hold them."""
    may = pending()
    if may is None:
        return
    n = len(may - set(want))
    if n != ru_open():
        # REV-s1-b7-2 №2: all of it allowed again — the number told goes too: a second opening is told again
        _note_pending(set(), open_n=n, told=0 if n == 0 else None)


def ru_open(runner=None, st=None, sec=None, pool_exits=None):
    """How many paths xray may still send directly to Russia without the choice: the last closing could not stop it
    (0 — none known). For the check of the node and the collector (REV-s1-b6-sec Н-2). No mark but
    ``xray.closed.json`` (no place took the mark) — its paths while the unit is not KNOWN stopped (``runner`` given);
    with the state ``st`` only those the state does not give (REV-s1-b7-2 придирка 2: not the allowed ones too)."""
    marks = _marks()
    if marks:
        return max(_int(d.get("open")) for _p, d in marks)
    if runner is not None and os.path.lexists(closed_path()) and not gsys.unit_stopped(runner, UNIT):
        cfg = _read_config(closed_path())
        if st is None:
            return len(ru_direct_paths(cfg))
        if sec is None:
            from .. import secrets
            sec = secrets.load()
        return len(_unsafe(st, sec, runner, exits.pool(runner, roles=exits.ROLES) if pool_exits is None else pool_exits, cfg))
    return 0


def narrowed(runner=None):
    """The process may still hold direct paths of Russia, but none of them is open WITHOUT the choice any longer: the
    choice or the consent came back (``_narrow``; the mark stays with ``open`` 0) — xray was neither restarted nor
    stopped (REV-s1-b7-2 №2: the words of the closing). No mark: ``xray.closed.json`` while the unit is not KNOWN
    stopped."""
    marks = _marks()
    if marks:
        return any(_rows(d) for _p, d in marks) and not any(_int(d.get("open")) for _p, d in marks)
    return runner is not None and os.path.lexists(closed_path()) and not gsys.unit_stopped(runner, UNIT)


def ru_told():
    """The number of open paths the collector last told the owner (kept in the mark: a restart of the collector does
    not tell it again — REV-s1-b7 придирка 3)."""
    return max([_int(d.get("told")) for _p, d in _marks()] or [0])


def note_told(n):
    if _marks():
        _note_pending(set(), told=n)


def unsafe_file(st, sec, runner, pool_exits):
    """{(inbound tag, user)} the file on the disk sends directly to Russia that the state does not give (no consent ⚠РФ:
    every such path; else what the render of the state does not have; a render that fails — every path). The watchdog
    never starts xray with such a file (B7 круг 2, -sec С-1): the collector draws the file first."""
    return _unsafe(st, sec, runner, pool_exits, _read_config(config_path()))


def _unsafe(st, sec, runner, pool_exits, cfg):
    """The paths of ``cfg`` the state does not give: without the permission every direct one (any matcher —
    ``direct_matched``); with it, the direct paths by the lists the render of the state does not have."""
    from . import ruguard
    if not ruguard.allowed(st):
        return ru_direct_paths(cfg) | direct_matched(cfg)
    have = ru_direct_paths(cfg)
    if not have:
        return set()
    try:
        want = ru_direct_paths(render(st, sec, pool_exits, net.node_addresses(runner, st)))
    except Exception:                          # noqa: BLE001 — not known safe: not started
        return have
    return have - want


def _restarted(runner, cfg):
    try:
        util.ensure_run_dir(paths.gw_run_dir())
        util.atomic_write(_restart_stamp(), "%d\n" % int(time.time()), 0o600)
    except OSError:
        pass
    _hy2_note(runner, cfg, fresh=True)


def _lock(wait):
    """flock of ``paths.xray_apply_lock()`` within ``wait`` s -> the open file, None on a timeout."""
    import fcntl
    p = paths.xray_apply_lock()
    util.ensure_run_dir(os.path.dirname(p))             # /run/kaskad: 0711, never 0700 (nginx → panel socket)
    fd = os.open(p, os.O_RDWR | os.O_CREAT, 0o600)     # SEC-s1-t45 З-3: 0600 as every lock (umask gave 0644: anyone
    try:                                                # could hold the flock and freeze xray)
        os.fchmod(fd, 0o600)                            # a file of an older version
    except OSError:
        pass
    f = os.fdopen(fd, "r+")
    end = time.monotonic() + max(0.0, float(wait or 0))
    while True:
        try:
            fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            return f
        except OSError:
            if time.monotonic() >= end:
                f.close()
                return None
            time.sleep(0.05)


def _unlock(f):
    import fcntl
    try:
        fcntl.flock(f.fileno(), fcntl.LOCK_UN)
    finally:
        f.close()


# ── Hysteria2 exits: a server is known to xray by its address (T0) ─────────

def _hy2_path():
    return os.path.join(paths.gw_run_dir(), "xray-hy2.json")


def _hy2_eps(cfg):
    """{"host:port": sha of the outbound} of the Hysteria2 outbounds of a config."""
    out = {}
    for ob in (cfg or {}).get("outbounds") or []:
        if isinstance(ob, dict) and ob.get("protocol") in ("hysteria", "hysteria2"):
            host, port = exits.outbound_server(ob)
            if host:
                out["%s:%s" % (host, port)] = hashlib.sha1(util.json_text(ob).encode("utf-8")).hexdigest()
    return out


def _healed(runner, xray):
    """True — the pool has a line xray refused that its config no longer carries as it did (exits.heal)."""
    r = exits.heal(runner, xray)
    return bool(r and (r.get("new") or r.get("legacy")))


def _hy2_seen(runner):
    """The Hysteria2 servers this run of xray has met ({"host:port": sha}) — the record is of its MainPID."""
    doc = _read_config(_hy2_path()) or {}
    pid = _own_pid(runner)
    return dict(doc.get("eps") or {}) if pid and doc.get("pid") == pid else {}


def _hy2_note(runner, cfg, fresh=False):
    pid = _own_pid(runner)
    if not pid:
        return
    eps = {} if fresh else _hy2_seen(runner)
    eps.update(_hy2_eps(cfg))
    try:
        util.ensure_run_dir(paths.gw_run_dir())
        util.atomic_write(_hy2_path(), util.json_text({"pid": pid, "eps": eps}), 0o600)
    except OSError:
        pass


def _front():
    from ..site import front
    return front


def _read_config(path):
    try:
        import json
        with open(path, encoding="utf-8") as f:
            doc = json.load(f)
        return doc if isinstance(doc, dict) else None
    except (OSError, ValueError):
        return None


# ── live changes through the API (HandlerService, RoutingService) ──────────

def hot_prefixes():
    """The ruleTag prefixes of the per-user chains: HOT_PREFIX + ``xray_hot_prefix`` of every adapter (§2.4)."""
    from . import registry
    out = set(HOT_PREFIX)
    for ad in registry.all_adapters().values():
        p = getattr(ad, "xray_hot_prefix", None)
        if p:
            out.add(str(p))
    return tuple(sorted(out))


def add_modes(st, sec):
    """{tag of a hot inbound: "cli" | "grpc" | None} — how a new user of it comes live (``xray_add_user``)."""
    out = {}
    for _, ad in _adapters(st):
        if getattr(ad, "xray_hot", False):
            for ib in ad.xray_inbounds(st, sec) or []:
                if ib.get("tag"):
                    out[ib["tag"]] = getattr(ad, "xray_add_user", None)
    return out


def whole_tags():
    """The tags of the inbounds that go live whole (``xray_add_user`` WHOLE: ``rmi`` + ``adi``, accounts included) —
    named by their adapters (``xray_inbound_tags``), so an old config and a new one alike: the bridge that comes with the
    first account and goes with the last (or with the inbound off) is no change of the base."""
    from . import registry
    out = set()
    for ad in registry.all_adapters().values():
        if getattr(ad, "xray_hot", False) and getattr(ad, "xray_add_user", None) == WHOLE:
            out.update(str(t) for t in getattr(ad, "xray_inbound_tags", ()) or ())
    return tuple(sorted(out))


def hot_adapters(st, sec):
    """{tag of a hot inbound: its adapter} — ``xray_account`` of the "grpc" ones."""
    out = {}
    for _, ad in _adapters(st):
        if getattr(ad, "xray_hot", False):
            for ib in ad.xray_inbounds(st, sec) or []:
                if ib.get("tag"):
                    out[ib["tag"]] = ad
    return out


def _user_key(ib):
    """(list, key) of the users of an inbound: ``clients``/``email`` (VLESS, Hysteria2), ``accounts``/``user`` (SOCKS5)."""
    s = ib.get("settings") if isinstance(ib.get("settings"), dict) else {}
    return ("accounts", "user") if "accounts" in s else ("clients", "email")


def _is_chain(rule, prefixes):
    return str((rule or {}).get("ruleTag") or "").startswith(tuple(prefixes))


def _strip(cfg, tags, prefixes=None):
    """The config without what the API changes for the users: the users of the hot inbounds and their chains — equal
    for two configs: only users and chains differ, the base ``xray -test`` checked stays (§2.5)."""
    prefixes = hot_prefixes() if prefixes is None else prefixes
    c = copy.deepcopy(cfg)
    for ib in c.get("inbounds") or []:
        if isinstance(ib, dict) and ib.get("tag") in tags and isinstance(ib.get("settings"), dict):
            ib["settings"][_user_key(ib)[0]] = []
    r = c.get("routing") or {}
    r["rules"] = [x for x in r.get("rules") or [] if not _is_chain(x, prefixes)]
    return c


def _clients(cfg, tags):
    """{(tag, email | user): client} of the hot inbounds — VLESS ``clients`` and SOCKS5 ``accounts`` alike."""
    out = {}
    for ib in cfg.get("inbounds") or []:
        if isinstance(ib, dict) and ib.get("tag") in tags:
            key, name = _user_key(ib)
            for c in (ib.get("settings") or {}).get(key) or []:
                out[(ib["tag"], c.get(name))] = c
    return out


def _chains(cfg, prefixes=None):
    prefixes = hot_prefixes() if prefixes is None else prefixes
    return [x for x in (cfg.get("routing") or {}).get("rules") or [] if _is_chain(x, prefixes)]


def _pool_out(ob):
    return isinstance(ob, dict) and str(ob.get("tag") or "").startswith(POOL_PREFIXES)


def _pool_in(ib):
    t = str((ib or {}).get("tag") or "")
    return (t.startswith("tproxy-") and t != "tproxy-in") or t.startswith(("probe-", "tproxy6-"))   # V6T: v6x.TWIN


def _base(cfg, tags, whole=()):
    """What only a restart changes: the config without the routing (rules and balancers go live as a whole), the users
    of the hot inbounds, the exits of the pool (their outbounds and inbounds come and go through the API, §2.7) and the
    inbounds replaced whole (``whole``: WHOLE, the bridge gw-tt)."""
    c = _strip(cfg, tags, ())
    c.pop("routing", None)
    c["outbounds"] = [o for o in c.get("outbounds") or [] if not _pool_out(o)]
    c["inbounds"] = [i for i in c.get("inbounds") or [] if not _pool_in(i) and not _whole_in(i, whole)]
    return c


def _whole_in(ib, whole):
    return isinstance(ib, dict) and bool(whole) and ib.get("tag") in whole


def whole_left(old, new, whole):
    """The tags of ``whole`` an account of which leaves between ``old`` and ``new`` (revoked, paused, a new password,
    the inbound gone): the connections it has open must go — ``cut_whole_conns`` (the API takes it out of new ones)."""
    out = []
    for t in sorted(whole or ()):
        a, b = _clients(old, [t]), _clients(new, [t])
        if any(b.get(k) != a[k] for k in a):
            out.append(t)
    return out


def __getattr__(name):
    if name == "CUT_NOTE":                      # the words of the restart that cuts a device: the language of the moment
        return tr("gw_xray.cut_note")
    if name == "CUT_NOTE_GROUP":                # … that cuts the devices of a group the owner left without exits (LV8)
        return tr("gw_xray.cut_note_group")
    raise AttributeError("module %r has no attribute %r" % (__name__, name))


def _plain_block(cfg):
    """Users a plain rule sends to ``block`` (no domain, no ip): blocked by choice — a route «block», never the lists."""
    out = set()
    for x in (cfg.get("routing") or {}).get("rules") or []:
        if isinstance(x, dict) and x.get("outboundTag") == "block" and "domain" not in x and "ip" not in x \
                and x.get("network") != "udp":
            out.update(str(u) for u in x.get("user") or [])
    return out


def _plain_users(cfg, tags, pred):
    """Users of the plain rules (no domain, no ip) of the inbounds ``tags`` whose rule passes ``pred``."""
    out, tags = set(), set(tags or ())
    for x in (cfg.get("routing") or {}).get("rules") or []:
        if isinstance(x, dict) and "domain" not in x and "ip" not in x and tags & set(x.get("inboundTag") or ()) \
                and pred(x):
            out.update(str(u) for u in x.get("user") or [])
    return out


def _plain_fail(cfg, tags):
    """Users of ``tags`` a plain rule sends to ``fail-block``: the last step «блок» of their group (LV8)."""
    return _plain_users(cfg, tags, lambda x: x.get("outboundTag") == FAIL_BLOCK)


def _plain_exit(cfg, tags):
    """Users of ``tags`` a plain rule sends to an exit: a balancer (a group, the pool, a pinned exit with «direct» as
    its fail) or an outbound of the pool (``gx-``/``gr-``) — never «direct», «block», «fail-block»."""
    return _plain_users(cfg, tags, lambda x: bool(x.get("balancerTag"))
                        or str(x.get("outboundTag") or "").startswith(POOL_PREFIXES))


def _owner_fail(old, new, tags):
    """LV8 (decided 14.11, B; narrowed 15.11): the users of ``tags`` a change of the owner takes from an exit to the last
    step «блок» of their group (the group emptied, its last exit off, the device routed from an exit into a group
    without exits) — cut as a block by choice is. Not: one going there from «напрямую» (KT3-7: a route change with
    every exit off stays live), one there or blocked by choice before. ``tags`` — the hot inbounds whose users come one
    by one: never the bridge of TrustTunnel (``whole_tags``), its users live on until they reconnect (README)."""
    return ((_plain_fail(new, tags) - _plain_fail(old, tags) - _plain_block(old)) & _plain_exit(old, tags)
            & _known_users(old, tags))


def _known_users(cfg, tags):
    out = set(str(k[1]) for k in _clients(cfg, tags))
    for x in (cfg.get("routing") or {}).get("rules") or []:
        if isinstance(x, dict):
            out.update(str(u) for u in x.get("user") or [])
    return out


def _cut_why(old, new, tags, owner=False, whole=()):
    """"leave" — a user of a hot inbound leaves (revoked, paused, a new UUID or password) or goes to «block» by choice;
    "group" — ``owner``: a user of ``tags`` but ``whole`` taken from an exit to the last step «блок» (``_owner_fail``,
    LV8); None — nobody cut on purpose."""
    a, b = _clients(old, tags), _clients(new, tags)
    if any(b.get(k) != a[k] for k in a):
        return "leave"
    if (_plain_block(new) - _plain_block(old)) & _known_users(old, tags):
        return "leave"
    if owner and _owner_fail(old, new, [t for t in tags if t not in set(whole or ())]):
        return "group"
    return None


def leaves(old, new, tags, owner=False, whole=()):
    """A user of a hot inbound leaves (revoked, paused, a new UUID or password) or goes to «block» between ``old`` and
    ``new`` (``owner`` — a change of the owner: from an exit to the last step «блок» too, LV8; ``whole`` — the bridges
    that never restart for it): the restart is on purpose — its open connections are cut (``hot_plan`` refuses the API
    for it)."""
    return _cut_why(old, new, tags, owner, whole) is not None


def cut_note(old, new, tags, owner=False, whole=()):
    """The words of a restart that cuts on purpose (``leaves``) in the language of the moment, None — nobody: CUT_NOTE
    for a user who leaves or is blocked by choice, CUT_NOTE_GROUP for one whose group the owner left without exits."""
    why = _cut_why(old, new, tags, owner, whole)
    if why is None:
        return None
    return tr("gw_xray.cut_note_group") if why == "group" else tr("gw_xray.cut_note")


def _ru_routes(cfg):
    """{("user", login) | ("in", inbound tag): {«gr-<id>»}} — who the rules of ``cfg`` send to a Russian exit (an
    ``outboundTag`` «gr-…»): a rule with users — each of them, without — each of its inbounds."""
    out = {}
    for x in (cfg.get("routing") or {}).get("rules") or [] if isinstance(cfg, dict) else ():
        t = x.get("outboundTag") if isinstance(x, dict) else None
        if not (isinstance(t, str) and t.startswith(exits.RU_PREFIX)):
            continue
        keys = [("user", str(u)) for u in x.get("user") or []] or [("in", str(i)) for i in x.get("inboundTag") or []]
        for k in keys:
            out.setdefault(k, set()).add(t)
    return out


def ru_lost(old, new):
    """T-q Н-5x: the Russian exits («gr-<id>») some user or inbound of ``old`` went to and does not in ``new`` —
    ``ru_via`` changed, the exit moved out of its group or was deleted, the consent withdrawn. -> set of tags."""
    a, b = _ru_routes(old), _ru_routes(new)
    out = set()
    for k, tags in a.items():
        out |= tags - b.get(k, set())
    return out


SS_KILL = ["ss", "-K", "-n", "-t", "-u"]
SS_LIST = ["ss", "-H", "-n", "-t", "-u", "-p"]   # the same sockets as ``ss -K`` takes (no listening ones), with owners
CUT_CHUNK = 40                   # local ports in one ``ss -K`` filter (``sport = :a or …``)
RESOLVE_S = 2.5                  # П-4: the name of a router's server under the xray lock — at most this long


def _resolve4(host, port, wait=RESOLVE_S):
    """The IPv4 addresses of ``host`` by the node's resolver, within ``wait`` s (T-q круг 3, П-4: it runs under the
    locks of xray and of the state — a bad DNS of the node must not hold the panel). [] — none or too slow."""
    import socket
    import threading
    got = []

    def ask():
        try:
            got.extend(sorted(set(a[4][0] for a in socket.getaddrinfo(host, port, socket.AF_INET, socket.SOCK_STREAM))))
        except (OSError, UnicodeError):
            pass
    th = threading.Thread(target=ask, daemon=True)
    th.start()
    th.join(wait)
    if th.is_alive():
        util.log_action("GW: the server %s of a domestic exit not resolved in %.1f s — its connections not cut"
                        % (host, wait))
        return []
    return list(got)


def _cut_filters(ob):
    """The ``ss`` filters of the sockets xray opened through the outbound ``ob``: an AmneziaWG leg — its
    ``sockopt.mark`` (a freedom), any other — the address and the port of its server (a name — its IPv4 addresses by
    the node's resolver, as xray resolves it, ``_resolve4``). [] — nothing to tell them by; None — the name of the
    server did not resolve (REV-q-r3 П-2: not «nothing to cut» — the connections live on, ``cut_ru_conns``)."""
    ss = (ob or {}).get("streamSettings") if isinstance(ob, dict) else None
    so = (ss.get("sockopt") or {}) if isinstance(ss, dict) else {}
    mark = so.get("mark") if isinstance(so, dict) else None
    if ob.get("protocol") == "freedom":
        if isinstance(mark, int) and not isinstance(mark, bool) and mark > 0:
            return [["fwmark", "=", "0x%x" % mark]]
        return []                       # «direct» and its kin: never cut by this
    host, port = exits.outbound_server(ob)
    if not host or not port:
        return []
    import ipaddress
    try:
        ips = [str(ipaddress.IPv4Address(host))]
    except ValueError:
        ips = _resolve4(host, port)
        if not ips:
            return None
    return [["dst", ip, "and", "dport", "=", ":%d" % int(port)] for ip in ips]


def _ss_sockets(runner, flt, pid):
    """({(netid, local, peer): local port}, anon) — the sockets ``flt`` takes, of the process ``pid`` only (0 — of
    any); ``anon`` — there were sockets and ``ss`` told no owners: taken by the filter alone, any process. None —
    ``ss`` failed."""
    res = runner.run(SS_LIST + flt, timeout=15)
    if not res.ok:
        return None
    out = {}
    lines = [x for x in (res.out or "").splitlines() if len(x.split()) >= 6 and x.split()[0] != "Netid"]
    anon = False
    if not any("users:" in x for x in lines):
        anon = bool(pid and lines)
        pid = 0                         # ``ss`` tells no owners here: the address filter alone, as before
    for line in lines:
        p = line.split()
        if pid and not re.search(r"\bpid=%d\b" % pid, line):
            continue
        port = p[4].rsplit(":", 1)[-1]
        if port.isdigit():
            out[(p[0], p[4], p[5])] = port
    return out, anon


def _cut_one(runner, flt, pid):
    """-> (sockets of xray the filter took before, of them gone after ``ss -K``, ``anon`` of ``_ss_sockets``) or
    None — ``ss`` failed. With ``pid``
    (the MainPID of xray) the kill is narrowed to the local ports of ITS sockets (T-q круг 3, П-1: another program's
    connections to the same address:port stay)."""
    got = _ss_sockets(runner, flt, pid)
    if got is None:
        return None
    before, anon = got
    if not before:
        return 0, 0, anon
    ports = sorted(set(before.values()), key=int)       # exactly the sockets counted (a new one is not taken)
    for i in range(0, len(ports), CUT_CHUNK):
        sport = []
        for j, p in enumerate(ports[i:i + CUT_CHUNK]):
            sport += (["or"] if j else []) + ["sport", "=", ":" + p]
        runner.run(SS_KILL + flt + ["and", "("] + sport + [")"], timeout=15)
    got = _ss_sockets(runner, flt, pid)
    if got is None:
        return None
    return len(before), len(set(before) - set(got[0])), anon


def cut_ru_conns(runner, old, tags):
    """T-q Н-5x: close the open connections of xray through the Russian exits ``tags`` (the outbounds of ``old``) —
    ``ss -K`` on the sockets of xray to that router: the client of VLESS/SOCKS5/Hysteria2 sees its connection end and
    comes again by its new way, as the kernel's devices do (``net.flush_revoked``), xray NOT restarted. The sockets of
    the other users of the same router go too (a socket tells no user) — they come back the same way at once; so do
    the connections of a FOREIGN exit on the same server (one server in two roles: the same address and port —
    SPEC-groups §2.6, a limit of stage 1).

    The result is the FACT (T-q круг 3, З-1): the sockets of xray the filter took before the kill and those of them
    gone after (``ss`` without -K, the same filter) — an old kernel without CONFIG_INET_DIAG_DESTROY makes ``ss -K``
    skip a socket silently (rc 0, no words), so its answer proves nothing. -> the number closed; None — ``ss`` missing
    or failed, or there were sockets and not one of them went, or the name of a router did not resolve: the old
    connections live until they end (journal)."""
    obs = dict((o.get("tag"), o) for o in (old or {}).get("outbounds") or [] if isinstance(o, dict))
    if not runner.which("ss"):
        util.log_action("GW: domestic exits %s left — no ss: the connections of xray not cut"
                        % ", ".join(sorted(tags or ())))
        return None
    pid = _own_pid(runner)
    seen, gone, failed, anon, unresolved = 0, 0, False, False, False
    for t in sorted(tags or ()):
        flts = _cut_filters(obs.get(t)) if obs.get(t) else []
        if flts is None:                # the server's name did not resolve: its connections are not cut (REV-q-r3 П-2)
            unresolved = True
            continue
        for f in flts:
            got = _cut_one(runner, f, pid)
            if got is None:
                failed = True
                continue
            seen += got[0]
            gone += got[1]
            anon = anon or got[2]
    failed = failed or bool(seen and not gone)
    ok = not failed and not unresolved
    how = " (any process: no MainPID)" if not pid else " (any process: ss shows no owners)" if anon else ""
    why = [w for w, on in (("the name of a router not resolved", unresolved),
                           ("ss failed or the kernel cannot: CONFIG_INET_DIAG_DESTROY", failed)) if on]
    why = " — NOT cut (%s)" % "; ".join(why) if why else ""
    util.log_action("GW: domestic exits %s left — %d of %d connections of xray closed%s%s"
                    % (", ".join(sorted(tags or ())), gone, seen, how, why))
    return gone if ok else None


def cut_whole_conns(runner, old, tags):
    """T-3318 С-2: an account left an inbound replaced whole through the API (``whole_left``) — the connections xray
    accepted on it (its listen address and port in ``old``) closed by ``ss -K``, as the restart of before closed them:
    the API takes the account out of new ones only. The others of the same inbound go too (a socket tells no account) and
    come again at once (the bridge gw-tt: the server of TrustTunnel opens each stream anew, the new inbound takes theirs).
    By the fact, xray's sockets only (``_cut_one``). -> the number closed; None — no ``ss``, it failed, a port not told,
    or a socket it took stayed (a kernel without CONFIG_INET_DIAG_DESTROY): the caller restarts xray instead."""
    ibs = _by_tag((old or {}).get("inbounds"), lambda i: i.get("tag") in (tags or ()))
    if not ibs:
        return 0
    names = ", ".join(sorted(ibs))
    if not runner.which("ss"):
        util.log_action("GW xray: %s replaced through the API — no ss: its connections not cut" % names)
        return None
    pid = _own_pid(runner)
    seen = gone = 0
    for t in sorted(ibs):
        port, listen = ibs[t].get("port"), str(ibs[t].get("listen") or "")
        if isinstance(port, bool) or not isinstance(port, int) or not 0 < port < 65536:
            util.log_action("GW xray: %s replaced through the API — its port not known: not cut" % t)
            return None
        flt = (["src", listen, "and"] if listen not in ("", "*", "0.0.0.0", "::") else []) + ["sport", "=", ":%d" % port]
        got = _cut_one(runner, flt, pid)
        if got is None:
            util.log_action("GW xray: %s replaced through the API — ss failed: its connections not cut" % names)
            return None
        seen += got[0]
        gone += got[1]
    ok = gone >= seen
    util.log_action("GW xray: %s replaced through the API — %d of %d connections closed%s"
                    % (names, gone, seen, "" if ok else " — NOT all (ss -K: CONFIG_INET_DIAG_DESTROY)"))
    return gone if ok else None


def _ext_rule(x):
    return any("ext:" in str(v) for k in ("domain", "ip") for v in (x.get(k) or []))


def _by_tag(items, pred):
    return dict((i["tag"], i) for i in items or [] if isinstance(i, dict) and i.get("tag") and pred(i))


def hot_plan(old, new, tags, modes=None, seen=None, whole=(), owner=False, why=None):
    """What the API must do to bring a running xray from ``old`` to ``new`` without a restart, or None (a restart).

    Live: users of the hot inbounds (``tags``) coming (``adu`` — "cli", ``xraygrpc`` — "grpc"; ``modes`` {tag: mode},
    None: by the protocol), their chains (``rmrules`` + ``adrules -append``, whole), the exits of the pool (``ado``/
    ``adi`` + their rules, ``rmrules``/``rmi``/``rmo``), the inbounds of ``whole`` (WHOLE: the bridge gw-tt — new,
    changed in any way, its accounts too, or gone: ``rmi``/``adi`` as an inbound of the pool; who left among its accounts
    — ``whole_left``, the caller cuts what it had open), any other change of the routing — all the rules and balancers
    in one ``adrules`` without ``-append`` (then ``bo`` anew: it is lost, T0), when its rules with lists are not more
    than HOT_MAX_EXT_RULES. A restart: the base changed (``_base``), a user leaves or goes to «block» by choice (its open
    connections must go; ``owner`` — from an exit to the last step «блок» of its group as well, LV8), a new user of an
    inbound without a live way (SOCKS5), a Hysteria2 exit on a server this run of xray met with another key (``seen``),
    more than HOT_MAX_TICK operations, an xray without the services.

    -> {"add_outbounds", "rm_outbounds", "add_inbounds", "rm_inbounds", "add_rules", "rm_rules", "routing",
        "add_users", "rm_users", "inbounds", "modes"}

    ``why`` (a dict) — 3.3.7.26 (stand 3.3.7.25 6-1: ``gw exit-del`` restarted xray without a word): gets "code", the
    reason of a None (the key ``gw_xray.restart_why.<code>`` of the journal line of the restart, ``restart_line``)."""
    why = {} if why is None else why
    if not isinstance(old, dict) or not isinstance(new, dict):
        why["code"] = "other"
        return None
    for c in (old, new):
        if not set(HOT_SERVICES) <= set((c.get("api") or {}).get("services") or []):
            why["code"] = "no_api"
            return None
    whole = set(whole or ())
    if _base(old, tags, whole) != _base(new, tags, whole):
        why["code"] = "base"
        return None
    prefixes = hot_prefixes()
    utags = [t for t in tags if t not in whole]      # whose users come one by one (the inbounds of ``whole`` — whole)
    a, b = _clients(old, utags), _clients(new, utags)
    if any(b.get(k) != a[k] for k in a):
        # a user leaves (revoked, paused, a new UUID or password): only a restart cuts the connections it has open —
        # the API takes it out of new ones only (and ``rmu`` is never called for it)
        why["code"] = "user_left"
        return None
    if (_plain_block(new) - _plain_block(old)) & _known_users(old, utags):
        why["code"] = "user_block"
        return None                  # a user moved to «block» by choice: its open connections must go too — a restart
    if owner and _owner_fail(old, new, utags):
        why["code"] = "group_block"
        return None                  # LV8: the owner's change took it from an exit to «блок» — the same, one restart;
        #                              the collector's fallback block (owner False) stays live: no restart storms
    if owner and proxy_exit.closes_udp(old, new):
        why["code"] = "other"
        return None                  # adrules leaves an existing UDP association on its old exit
    modes = dict(modes or {})
    proto = dict((ib.get("tag"), ib.get("protocol")) for ib in new.get("inbounds") or [] if isinstance(ib, dict))
    add_users = [(k[0], b[k]) for k in sorted(b, key=lambda k: (str(k[0]), str(k[1]))) if a.get(k) != b[k]]
    for tag, _ in add_users:
        mode = modes.get(tag) if tag in modes else {"vless": "cli", "hysteria": "grpc"}.get(proto.get(tag))
        if mode not in ("cli", "grpc"):
            why["code"] = "socks_new"
            return None              # SOCKS5: «proxy is not a UserManager» (T0 С0.7) — a new account restarts xray
        modes[tag] = mode
    oo, no = _by_tag(old.get("outbounds"), _pool_out), _by_tag(new.get("outbounds"), _pool_out)
    live_in = lambda i: _pool_in(i) or _whole_in(i, whole)                     # noqa: E731
    oi, ni = _by_tag(old.get("inbounds"), live_in), _by_tag(new.get("inbounds"), live_in)
    add_outbounds = [no[t] for t in sorted(no) if oo.get(t) != no[t]]
    rm_outbounds = sorted(t for t in oo if no.get(t) != oo[t])
    add_inbounds = [ni[t] for t in sorted(ni) if oi.get(t) != ni[t]]
    rm_inbounds = sorted(t for t in oi if ni.get(t) != oi[t])
    hy = dict((k, v) for k, v in (seen or {}).items())
    hy.update(_hy2_eps(old))
    for k, v in _hy2_eps(dict(new, outbounds=add_outbounds)).items():
        if k in hy and hy[k] != v:
            why["code"] = "hy2_seen"
            return None              # T0: xray keeps a Hysteria2 client by its address — another key there restarts
    ro, rn = old.get("routing") or {}, new.get("routing") or {}
    live = lambda x: _is_chain(x, prefixes) or _is_chain(x, (PX_PREFIX,))      # noqa: E731
    common_o = [x for x in ro.get("rules") or [] if not live(x)]
    common_n = [x for x in rn.get("rules") or [] if not live(x)]
    routing = None
    add_rules, rm_rules = [], []
    if common_o != common_n or (ro.get("balancers") or []) != (rn.get("balancers") or []) \
            or ro.get("domainStrategy") != rn.get("domainStrategy"):
        if sum(1 for x in rn.get("rules") or [] if _ext_rule(x)) > HOT_MAX_EXT_RULES:
            why["code"] = "ext_rules"
            return None              # Р28: more rules with lists than one gRPC call carries — a restart
        routing = copy.deepcopy(rn)
    else:
        old_tags = set(x["ruleTag"] for x in ro.get("rules") or [] if live(x))
        new_rules = [x for x in rn.get("rules") or [] if live(x)]
        new_tags = set(x["ruleTag"] for x in new_rules)
        add_rules = [x for x in new_rules if x["ruleTag"] not in old_tags]
        rm_rules = sorted(old_tags - new_tags)
        if sum(1 for bt in _batches(add_rules) if any(_ext_rule(x) for x in bt)) > 4:
            why["code"] = "ext_rules"
            return None              # more calls with lists than HOT_LOCK_S carries (T0: 20 s — 4 of them)
    ops = len(add_rules) + len(rm_rules) + len(add_users) + len(add_outbounds) + len(rm_outbounds) + \
        len(add_inbounds) + len(rm_inbounds) + (1 if routing is not None else 0)
    if not ops or ops > HOT_MAX_TICK:
        why["code"] = "too_many" if ops else "other"
        return None                  # nothing the API does (a restart re-reads the file) / a mass move over the limit
    return {"add_outbounds": add_outbounds, "rm_outbounds": rm_outbounds, "add_inbounds": add_inbounds,
            "rm_inbounds": rm_inbounds, "add_rules": add_rules, "rm_rules": rm_rules, "routing": routing,
            "has_gw_all": _has_bal(rn, "gw-all"),
            "add_users": add_users, "rm_users": [], "modes": modes,
            "inbounds": dict((ib["tag"], ib) for ib in new.get("inbounds") or [] if ib.get("tag") in tags)}


def _batches(rules):
    """Calls of ``adrules``: HOT_MAX_RULES rules, of them HOT_MAX_EXT_RULES with lists at the most."""
    out, cur, ext = [], [], 0
    for x in rules:
        e = 1 if _ext_rule(x) else 0
        if cur and (len(cur) >= HOT_MAX_RULES or ext + e > HOT_MAX_EXT_RULES):
            out.append(cur)
            cur, ext = [], 0
        cur.append(x)
        ext += e
    if cur:
        out.append(cur)
    return out


def _chunks(items, n):
    items = list(items)
    return [items[i:i + n] for i in range(0, len(items), n)] if items else []


_mono = time.monotonic                 # tests move the clock of HOT_LOCK_S


def hot_apply(runner, xray_bin, plan, bo=None):
    """Run ``plan`` through ``xray api`` on 127.0.0.1 — in batches, within HOT_LOCK_S: new exits first (outbounds,
    then inbounds), the routing (all of it — then ``bo`` of gw-all anew — or the new rules), the users, the old rules,
    the old exits; no moment when a user or a TPROXY inbound has no rule. Secrets (UUIDs, passwords, auth) go in files
    (0600, root-only directory) or through stdin, never in argv. ``bo`` — the target of gw-all (``decision.gw_all``).
    -> True when every call succeeded (False: the caller restarts xray — the file is already the new one)."""
    import json
    server = "--server=127.0.0.1:%d" % STATS_PORT
    env = {"XRAY_LOCATION_ASSET": rules_apply.asset_dir()}         # adrules reads the ext: lists itself (§2.4)
    tmp = []
    t0 = _mono()

    def put(doc):
        p = os.path.join(paths.gw_dir(), ".xray-api-%d.json" % len(tmp))
        tmp.append(p)
        util.atomic_write(p, json.dumps(doc), 0o600)
        return p

    def call(args):
        if _mono() - t0 > HOT_LOCK_S:
            util.log_tr("gw_xray.log.api_slow", s=HOT_LOCK_S)
            return False                       # the lock is held too long: a restart instead (§2.5)
        args = args[:1] + ["-timeout", str(API_TIMEOUT - 2)] + args[1:]
        res = runner.run([xray_bin, "api"] + args, timeout=API_TIMEOUT, env=env)
        if not res.ok:
            lines = [ln.strip() for ln in (res.err + "\n" + res.out).splitlines() if ln.strip()]
            with util.journal_lang():
                util.log_action(tr("gw_xray.log.api_refused", cmd=args[0], err=util.redact(
                    " | ".join(lines[-2:]) or tr("gw_xray.why.code", rc=res.rc))))
        return res.ok

    def grpc(tag, client):
        from . import xraygrpc
        ad = (plan.get("adapters") or {}).get(tag)
        acc = ad.xray_account(client) if ad is not None else None
        if not acc or _mono() - t0 > HOT_LOCK_S:
            return False
        ok = xraygrpc.add_user("127.0.0.1:%d" % STATS_PORT, tag, client.get("email"), acc,
                               timeout=API_TIMEOUT - 2)
        if not ok:
            with util.journal_lang():
                util.log_action(tr("gw_xray.log.api_refused", cmd="AlterInbound", err=tag))
        return ok

    try:
        vt = active_version_tuple(xray_bin, runner=runner)
        return _hot_calls(plan, server, put, call, grpc, bo, xray_version=vt)
    except OSError as e:
        util.log_tr("gw_xray.log.api_file", err=e)
        return False
    finally:
        for p in tmp:
            try:
                os.unlink(p)
            except OSError:
                pass


def _hot_calls(plan, server, put, call, grpc=None, bo=None, xray_version=None):
    changed_o = [o["tag"] for o in plan.get("add_outbounds") or [] if o["tag"] in (plan.get("rm_outbounds") or [])]
    changed_i = [i["tag"] for i in plan.get("add_inbounds") or [] if i["tag"] in (plan.get("rm_inbounds") or [])]
    if changed_i and not call(["rmi", server] + changed_i):
        return False
    if changed_o and not call(["rmo", server] + changed_o):
        return False
    if plan.get("add_outbounds"):
        flat = uses_flat_outbounds(xray_version)
        obs = [adapt_outbound(o, flat=flat) for o in plan["add_outbounds"]]
        if not call(["ado", server, put({"outbounds": obs})]):
            return False
    if plan.get("add_inbounds") and not call(["adi", server, put({"inbounds": plan["add_inbounds"]})]):
        return False
    if plan.get("routing") is not None:
        if not call(["adrules", server, put({"routing": plan["routing"]})]):
            return False
        # the override is lost with the rules (T0) — put again; no gw-all in the new routing (no exit drawn: all off,
        # none) — nothing to put: xray answers «cannot find tag» and the live change became a restart (KT3-7)
        if bo and _has_bal(plan["routing"], "gw-all") and not call(["bo", server, "-b", "gw-all", str(bo)]):
            return False
    elif bo and plan.get("has_gw_all") and plan.get("bo_changed"):
        if not call(["bo", server, "-b", "gw-all", str(bo)]):
            return False
    for batch in _batches(plan.get("add_rules") or []):
        if not call(["adrules", server, "-append", put({"routing": {"rules": batch}})]):
            return False
    by_tag = {}
    for tag, c in plan.get("add_users") or []:
        by_tag.setdefault(tag, []).append(c)
    modes = plan.get("modes") or {}
    for tag in sorted(by_tag):
        if modes.get(tag) == "grpc":
            for c in by_tag[tag]:
                if grpc is None or not grpc(tag, c):
                    return False
            continue
        for part in _chunks(by_tag[tag], HOT_MAX_USERS):
            ib = copy.deepcopy(plan["inbounds"][tag])
            ib["settings"][_user_key(ib)[0]] = part
            ib["settings"].pop("fallbacks", None)
            if not call(["adu", server, put({"inbounds": [ib]})]):
                return False
    rm = {}
    for tag, email in plan.get("rm_users") or []:
        rm.setdefault(tag, []).append(email)
    for tag in sorted(rm):
        if not call(["rmu", server, "-tag=%s" % tag] + rm[tag]):
            return False
    for part in _chunks(plan.get("rm_rules") or [], HOT_MAX_RULES):
        if not call(["rmrules", server] + part):
            return False
    gone_i = [t for t in plan.get("rm_inbounds") or [] if t not in changed_i]
    gone_o = [t for t in plan.get("rm_outbounds") or [] if t not in changed_o]
    if gone_i and not call(["rmi", server] + gone_i):
        return False
    if gone_o and not call(["rmo", server] + gone_o):
        return False
    _log_hot(plan)
    return True


def _log_hot(plan):
    """The line of a hot apply. B6-1 (3.3.7.25): the whole routing replaced (``routing``) says so — «правил +0 −0» read
    as «nothing applied»; exits put or taken without a restart — their counts too (a key of an exit replaced: the same
    tag in add and rm, no rule changed)."""
    au, ru = len(plan.get("add_users") or []), len(plan.get("rm_users") or [])
    with util.journal_lang():
        if plan.get("routing") is not None:
            line = tr("gw_xray.log.hot_routing", n=len((plan["routing"] or {}).get("rules") or []), au=au, ru=ru)
        else:
            line = tr("gw_xray.log.hot", au=au, ru=ru, ar=len(plan.get("add_rules") or []), rr=len(plan.get("rm_rules") or []))
        # 3.3.7.26: a tag taken and put back (a live leg swap: the key or address of an exit changed) is one exit
        # replaced, not one removed and one added — «выходов +4 −4» read as «exits removed»
        added = set(o.get("tag") for o in plan.get("add_outbounds") or [] if isinstance(o, dict))
        gone = set(plan.get("rm_outbounds") or [])
        n = len(added & gone)
        ao, ro = len(added - gone), len(gone - added)
        if n and (ao or ro):
            line += tr("gw_xray.log.hot_exits_both", ao=ao, ro=ro, n=n)
        elif n:
            line += tr("gw_xray.log.hot_exits_repl", n=n)
        elif ao or ro:
            line += tr("gw_xray.log.hot_exits", ao=ao, ro=ro)
        util.log_action(line)


def _has_bal(routing, tag):
    if not isinstance(routing, dict):
        return False
    return any(isinstance(b, dict) and b.get("tag") == tag for b in routing.get("balancers") or [])


_bal_seen = {"key": None, "tags": None}


def has_balancer(tag="gw-all"):
    """Is the balancer ``tag`` in the config on the disk (what the gateway xray runs: the hot path writes the file
    before the API, a restart reads it)? None — not known (no file, unreadable). Read again only when the file
    changed (the collector asks every tick; KT3-8: ``bo`` of an absent gw-all — «cannot find tag» every 5–10 s)."""
    p = config_path()
    try:
        st = os.stat(p)
    except OSError:
        return None
    key = (st.st_mtime_ns, st.st_size, st.st_ino)
    if _bal_seen["key"] != key:
        import json
        try:
            with open(p, encoding="utf-8") as f:
                cfg = json.load(f)
        except (OSError, ValueError):
            return None
        routing = cfg.get("routing") if isinstance(cfg, dict) else None
        _bal_seen.update(key=key, tags=set(b.get("tag") for b in (routing or {}).get("balancers") or []
                                           if isinstance(b, dict)))
    return tag in _bal_seen["tags"]


def balancer_override(runner, target=None, balancer="gw-all", port=STATS_PORT, xray_bin=None):
    """``xray api bo``: the balancer ``balancer`` sends every new connection to ``target`` (a tag: gx-<id>, block,
    direct — T0 С0.1–С0.2); None — the override removed (``-r``: leastPing again). ``port`` — 10851 for the bot's
    xray. -> bool."""
    xray_bin = xray_bin or run_binary()
    args = ["bo", "-timeout", str(API_TIMEOUT - 2), "--server=127.0.0.1:%d" % port, "-b", balancer]
    args += ["-r"] if target is None else [str(target)]
    res = runner.run([xray_bin, "api"] + args, timeout=API_TIMEOUT)
    if not res.ok:
        with util.journal_lang():
            util.log_action(tr("gw_xray.log.api_refused", cmd="bo", err=util.redact(
                (res.err or res.out or "").strip()[-200:] or tr("gw_xray.why.code", rc=res.rc))))
    if res.ok and port == STATS_PORT and balancer == "gw-all":
        _LAST_BO["gw_all"] = None if target is None else str(target)
    return res.ok


_OVERRIDE_HDR = re.compile(r"Selecting\s+Override:\s*(.*)\Z", re.I)


def _parse_balancer_override(text):
    """Parse ``xray api bi`` output across real Xray 26.x table rows (``- Selecting Override:\\n    1   <tag>`` or
    blank column ``    1`` when cleared) and single-line ``Selecting Override: <tag>``."""
    lines = (text or "").splitlines()
    for idx, line in enumerate(lines):
        m = _OVERRIDE_HDR.search(line)
        if not m:
            continue
        inline = m.group(1).strip()
        if inline:
            return inline.split()[0]
        if idx + 1 < len(lines):
            nxt = lines[idx + 1].strip()
            if not nxt or nxt.startswith("-"):
                return ""
            parts = nxt.split()
            if parts[0].isdigit():
                return parts[1] if len(parts) >= 2 else ""
            return parts[0]
        return ""
    return ""


def balancer_info(runner, balancer="gw-all", port=STATS_PORT, xray_bin=None):
    """``xray api bi``: the override of the balancer now — the tag, "" (none) or None (the API did not answer)."""
    xray_bin = xray_bin or run_binary()
    res = runner.run([xray_bin, "api", "bi", "-timeout", str(API_TIMEOUT - 2), "--server=127.0.0.1:%d" % port,
                      balancer], timeout=API_TIMEOUT)
    if not res.ok:
        return None
    return _parse_balancer_override(res.out or "")


def stop(runner):
    """Stop and disable the unit if it exists (the file stays). True if it was running. The site behind xray (VLESS +
    TLS on 443) comes back on 443 (site.front)."""
    if not os.path.exists(gsys.unit_path(UNIT)):
        return False
    was = gsys.unit_active(runner, UNIT)
    runner.run(["systemctl", "disable", "--now", UNIT])
    _front().after_xray(runner, stopped=True)
    return was


def remove(runner):
    """The unit, the config, the binary copy — and /opt/kaskad/gw when it is empty then (gw purge)."""
    gone = gsys.remove_unit(runner, UNIT)
    _front().after_xray(runner, stopped=True)
    _front().drop_sock_dir()
    for p in (config_path(), run_binary(), run_binary() + ".new"):
        try:
            os.unlink(p)
        except OSError:
            pass
    rules_apply.remove_assets()                         # roscomvpn-*.dat next to the binary (wave 3)
    try:
        os.rmdir(os.path.dirname(run_binary()))         # only if empty: never someone else's files
    except OSError:
        pass
    return gone


def status(runner):
    return {"active": gsys.unit_active(runner, UNIT), "enabled": gsys.unit_enabled(runner, UNIT),
            "config": os.path.exists(config_path()), "user": net.xray_uid() is not None}


# ── the internal ports (F1, finding 10) ────────────────────────────────────

def internal_ports(st=None, pool_exits=None, runner=None, decision=None):
    """[(proto, port, what)] xray of the gateway listens on at 127.0.0.1: TPROXY of the pool, the DNS of dnsmasq,
    the metrics of the observatory, the TPROXY of each VLESS exit of the pool (when it can be read) and the node's own
    inbounds of the config of stage 1 (§5.2) — exactly those ``render`` draws (``guarded_ports``): the API 10854 by the
    same condition as the config (exits, a hot inbound or the counters of users — REV-s1-t5 З2), the pool inbound 12699,
    ``probe-<id>`` 12700+N of each xray exit drawn. ``decision`` None — ``exits.decision(st)`` (§2.4)."""
    out = [(pr, TPROXY_PORT, tr("gw_xray.port.tproxy")) for pr in ("tcp", "udp")]
    out += [(pr, DNS_PORT, tr("gw_xray.port.dns")) for pr in ("tcp", "udp")]
    out += [(pr, DNS_PORT2, tr("gw_xray.port.dns")) for pr in ("tcp", "udp")]
    out += [("tcp", METRICS_PORT, tr("gw_xray.port.metrics"))]
    try:
        if st is None:
            from .. import state
            st = state.load()
        pool_exits = exits.pool(runner, roles=exits.ROLES) if pool_exits is None else pool_exits
        if "vless" in model.installed_kinds(st):      # as 3.3.5: the API of the VLESS inbound, even while it is off
            out.append(("tcp", STATS_PORT, tr("gw_xray.port.stats")))
        for e in exits.xray_exits(st, pool_exits):
            out += [(pr, exits.tproxy_port(e), tr("gw_xray.port.vless_exit", id=e["id"])) for pr in ("tcp", "udp")]
        from .. import secrets
        sec = secrets.load()
        if needed(st, sec, pool_exits):
            cfg = render(st, sec, pool_exits, (), decision)
            names = dict((ib.get("port"), str(ib.get("tag") or "")) for ib in cfg.get("inbounds") or []
                         if isinstance(ib, dict))
            for ib in cfg.get("inbounds") or ():
                if ib.get("tag", "").startswith("probe-udp-"):
                    eid = ib["tag"][len("probe-udp-"):]
                    names[ib["port"]] = probe_tag(eid)
                    out.append(("udp", ib["port"], tr("gw_xray.port.probe", id=eid)))
            for port in guarded_ports(cfg):
                if ("tcp", port) in [(pr, p) for pr, p, _ in out]:
                    continue
                tag = names.get(port, "")
                if tag == "stats-in":
                    what = tr("gw_xray.port.stats")
                elif tag == POOL_SOCKS_TAG:
                    what = tr("gw_xray.port.pool_socks")
                else:
                    what = tr("gw_xray.port.probe", id=tag[len("probe-"):])
                out.append(("tcp", port, what))
    except (KaskadError, OSError, ValueError, KeyError, TypeError):
        pass                                           # no state or pool yet: the fixed ports are checked
    return out


def guarded_ports(cfg):
    """TCP ports of the node's own inbounds of a config of xray that only root may open (nft ``gw_out``, §5.2): the
    API, the metrics, the pool inbound, ``probe-<id>`` — exactly those drawn (never the whole range; not the DNS
    10853 dnsmasq goes to)."""
    out = set()
    for ib in (cfg or {}).get("inbounds") or []:
        if not isinstance(ib, dict) or ib.get("listen") != "127.0.0.1":
            continue
        t = str(ib.get("tag") or "")
        if t in ("stats-in", "metrics-in", POOL_SOCKS_TAG) or t.startswith("probe-"):
            try:
                out.add(int(ib.get("port")))
            except (TypeError, ValueError):
                continue
    return sorted(out)


def _own_pid(runner):
    res = runner.run(["systemctl", "show", "-p", "MainPID", "--value", UNIT])
    try:
        return int((res.out or "").strip() or 0) if res.ok else 0
    except ValueError:
        return 0


def port_conflicts(runner, st=None, pool_exits=None, decision=None):
    """[text] — internal ports of xray held by another program (``ss -Hltnup``; xray of the gateway itself — the
    MainPID of its unit — is no conflict): what holds the port and what to do. ``gw probe`` / ``gw enable`` refuse
    with it (redsocks takes 12345 by default)."""
    if not runner.which("ss"):
        return []
    res = runner.run(["ss", "-Hltnup"])
    if not res.ok:
        return []
    want = dict(((pr, port), what) for pr, port, what in internal_ports(st, pool_exits, runner, decision))
    from . import v6x
    six = v6x.ports(st, pool_exits)                     # V6T (REV-3317-V6T-V4 З-1): the twins tproxy6-<id> on [::1]
    own = _own_pid(runner)
    out = []
    for line in res.out.splitlines():
        got = conflicts.parse_ss(line)
        key = (got[0]["proto"], got[0]["port"]) if got else None
        if not got or key not in want or not (got[0]["addr"] in CLASH_ADDRS or
                                              (got[0]["addr"] == v6x.LISTEN6 and key in six)):
            continue
        procs = [(name, int(pid)) for name, pid in _SS_PID.findall(line)]
        if own and any(pid == own for _, pid in procs):
            continue
        who = ", ".join("%s (pid %d)" % p for p in procs) or tr("gw_xray.port.unknown")
        text = tr("gw_xray.port.busy", addr=got[0]["addr"] or "*", port=got[0]["port"], proto=got[0]["proto"],
                  what=want[(got[0]["proto"], got[0]["port"])], who=who)
        if text not in out:
            out.append(text)
    return out
