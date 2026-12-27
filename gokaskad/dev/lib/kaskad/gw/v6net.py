"""V6T, step V1 — IPv6 inside the tunnel: the model, the prefix, the addresses, ``plan6`` and the text of nft
(k3/handoff/SPEC-V6T-2026-11-02.md §2–§4, §6, И-1…И-7). Nothing here switches IPv6 on: ``gateway.v6`` is written by V5
(the panel); until then ``on`` is False and every function below gives what makes the tables byte for byte as after V0
(``None``, ``[]``) — И-5.

The model (§3) — ``gateway.v6`` = {"on": bool, "prefix": "fdXX:XXXX:XXXX::/48", "off": [kind], "sticky": ["openvpn"],
"mid": "<16 hex>", "dns6": bool, "at": ISO}, every key optional. No key — off; a broken key — off with the reason
``bad``; ``mid`` (a keyed hash of /etc/machine-id, the id itself goes nowhere) of another server — off with the reason
``restored`` (a copy restored elsewhere: IPv6 is switched on again through the whole way, Зм-9). ``dns6`` — the two
dnsmasq with AAAA run (``is-active``, Зм-8): V5 sets it after them, clears it before it stops them; only then the DNAT
of gw_dns leads to them.

The addresses (Р-1, Р-2) — a ULA /48 of the gateway (``prefix``: the one of the record, else ``v6cap.prefix()`` — the
prefix of the capture of V0) and NAT66. A pool with the third octet N is ``P:NN00::/64`` (NN — N in hex), a host H of
it is ``P:NN00::<H in decimal digits>``: 10.77.1.37 -> P:100::37; the node on the inbound is ``P:NN00::1``. Only N and
H are taken: another base of IPv4 (F6) moves nothing. IKEv2 — the pool of strongSwan ``P:800::1:0/112`` (its leases —
V3, ``hooks.leases6_for``).

The paths (Р-3, Р-4) — IPv6 of a device goes the way of its IPv4 or is closed: the mark of its /128 in gw_route6 is
the mark of its IPv4 in gw_route (И-3, ``plan6``); a mark not in gw_open6 becomes 0x2fc — ``reject`` with ICMPv6
admin-prohibited in gw_fwd6, never «directly instead». Open: 0x201 while the server has a stable IPv6 out (``out6``,
Р-11), 0x300+N while exit N passed its probe of IPv6 within 2 h (``v6-exits.json``, V4 writes it, §8). Closed: the
legs of AmneziaWG, «по соединениям», the block, an exit not probed yet.

The table ``ip6 kaskad6`` while IPv6 is on (§4; besides gw_fwd6, gw_out6, gw_pre6 and gw_cap6)::

    set gw_nets6 { type ipv6_addr; flags interval; elements = { P::/48 } }
    set gw_live6 { type ipv6_addr; }                  the /128 of the addresses of gw_live
    set gw_priv6 { type ipv6_addr; flags interval; elements = { ::/127, ::ffff:0:0/96, 64:ff9b::/96, … } }
    set gw_open6 { type mark; }                       the marks of the paths with IPv6 (Р-4)
    map gw_route6 { type ipv6_addr : mark; }          /128 -> the mark of the SAME element of gw_route
    set gw_rd6, gw_ru6, gw_ru_dns6, gw_force6; map gw_rx6     as for IPv4 («Россия напрямую», the Russian group)
    chain gw_tun6 { type filter hook prerouting priority -151; policy accept;      before gw_pre6 of F11 (-150)
        iifname "lo" return
        iifname "kgw-*" ip6 saddr != @gw_nets6 drop
        iifname "kgw-*" fib saddr . iif oif missing drop
        ip6 saddr P:100::/64 iifname != "kgw-wg" drop                 a subnet only from its inbound (IKEv2: IPsec)
        ip6 daddr @gw_nets6 iifname != "kgw-*" meta ipsec missing drop
        ip6 daddr C iifname != "kgw-*" meta ipsec missing drop        a prefix of one's own: C of v6cap the same (Р-1)
        ip6 saddr != @gw_nets6 return
        ip6 saddr != @gw_live6 drop                    blocked, unknown, deleted — no IPv6 at all
        fib daddr type local drop                      the node itself (Р-9)
        ip6 daddr @gw_nets6 drop                       other devices (И-7)
        ip6 daddr @gw_priv6 drop                       private, NAT64, IPv4-mapped (И-7) — also before TPROXY
        (TORRENT-1, the switch on: rules.apply.nft_bt_rules, :53 dropped, nft_dns_guard("ip6") — plan6 ``bt``;
         TORRENT-2: the trackers of the downloaded list by address . port — plan6 ``bt6``, nft_tracker_ip_rules)
        ct state established,related ct mark and 0xffff == 0x301 meta l4proto udp meta mark set 0x301
            tproxy to [::1]:12401 accept               one per xray exit
        ct state established,related meta mark set ct mark and 0xffff return
        meta mark set 0x2ff
        meta mark set ip6 saddr map @gw_route6
        ip6 saddr @gw_rd6 ip6 daddr . ip6 nexthdr @gw_ru6 ip6 daddr != @gw_force6 meta mark set 0x201
        ip6 saddr @gw_rd6 ip6 daddr @gw_ru_dns6 ip6 daddr != @gw_force6 meta mark set 0x201
        ip6 daddr . ip6 nexthdr @gw_ru6 ip6 daddr != @gw_force6 meta mark set ip6 saddr map @gw_rx6   (Russian group)
        ip6 daddr @gw_ru_dns6 ip6 daddr != @gw_force6 meta mark set ip6 saddr map @gw_rx6               (the same)
        meta mark != @gw_open6 meta mark != 0x2ff meta mark set 0x2fc      a path without IPv6 — closed
        ct mark set meta mark or 0x4b000000
        meta mark 0x301 meta l4proto { tcp, udp } tproxy to [::1]:12401 accept   one per xray exit
        meta mark and 0xff00 == 0x300 drop }           TPROXY without a listener is no local delivery (Зм-5)

    ``tproxy`` of nft is not a verdict (nft_tproxy.c: a socket found — the rule goes on, none — NFT_BREAK, the next
    rule): without ``accept`` every new flow of xray would meet the closing drop. The text of SPEC §4 (its line «meta
    mark 0x301 … tproxy ip6 to [::1]:12401» with no verdict) is corrected here; IPv4 needs none — its tproxy is the last
    rule of gw_pre.

    chain gw_fwd6 (the new rules BEFORE the old drops of the interfaces and IPsec, which stay the last):
        ip6 saddr @gw_nets6 meta mark 0x2fc reject with icmpv6 type admin-prohibited
        ip6 saddr @gw_nets6 meta mark 0x2ff drop
        ip6 saddr @gw_nets6 ct mark and 0xffff != 0x201 drop          only «directly» is forwarded
        ip6 saddr @gw_nets6 ip6 daddr @gw_nets6 drop
        ip6 saddr @gw_nets6 ip6 daddr @gw_priv6 drop
        ip6 saddr @gw_nets6 tcp flags syn tcp option maxseg size set rt mtu
        iifname "kgw-wg" tcp flags syn tcp option maxseg size > 1220 … set 1220     (mtu.mss6_rules: MTU − 60)
        ip6 saddr @gw_nets6 ct mark and 0xffff == 0x201 accept
        ip6 daddr @gw_nets6 ct state established,related ct mark and 0xffff == 0x201 accept   these two — only when
        drop                                           forwarding was not 1 before V6T (v6sys.transit_closed)
    chain gw_post6 { type nat hook postrouting priority 100; policy accept;
        ip6 saddr @gw_nets6 ip6 daddr != @gw_nets6 ct mark and 0xffff == 0x201 snat to <out6> }   only with out6
    gw_out6 (one more rule): ip6 daddr ::1 tcp dport { <the ports of tproxy6-*> } meta skuid != 0 reject
    gw_cap6 (net.cap6_rules): the prefix and the interfaces of the protocols with IPv6 join the capture of V0, and
        ``meta mark and 0xff00 == 0x300 socket transparent 1 return`` lets TPROXY6 reach xray's listener alone

and in ``ip kaskad``: ``set gw_aaaa { type ipv4_addr; }`` — the IPv4 of the devices with at least one open path of
IPv6 (Р-6, Зм-11: the main path, «Россия напрямую» or the Russian group); with ``dns6`` the chain gw_dns sends their
queries to the dnsmasq with AAAA (5384 for 0x201, else 5374) before the old DNAT; their own ports are closed past
port 53 in gw_pre as those of the old two.

gw_route6, gw_live6, gw_rd6, gw_rx6, gw_open6 and gw_aaaa are filled in the same transaction as gw_route
(``update_map``, ``update_lines``); the collector compares the lines of IPv6 with the last written ones in its memory,
the live ip6 table is read by the minute watchdog only (``problems6``). A failed write of the lines of IPv6 never
takes gw_route with it: the map goes on with gw_live6 emptied (IPv6 of everyone closed), else alone (``run_map``).
"""

import calendar
import hashlib
import hmac
import ipaddress
import json
import os
import re
import time

from .. import nft, paths, util
from ..errors import USAGE, KaskadError
from ..i18n import tr, trn
from ..rules import apply as rules_apply
from . import addr, exits, model, v6cap
from . import mtu as gwmtu

KEY = "v6"                          # gateway.v6, and the key of the plan of IPv6 inside ``net.plan`` (``plan6``)
KINDS = ("wg", "awg1", "awg2", "awg3", "openvpn", "ocserv", "ikev2")       # the protocols that may carry IPv6 (§7.2)
PPP_KINDS = ("l2tp", "pptp", "sstp")                                       # never (Р-15)
STICKY_KINDS = ("openvpn",)         # server-ipv6 stays after the first switch-on (Р-14)
POOLS = {"wg": ("wg",), "awg1": ("awg1",), "awg2": ("awg2",), "awg3": ("awg3",), "openvpn": ("ovpn_u", "ovpn_t"),
         "ocserv": ("ocserv",), "ikev2": ("ikev2",)}                       # the /64 of each protocol
DERIVED = {"wg": "wg", "awg1": "awg1", "awg2": "awg2", "awg3": "awg3", "ovpn_u": "openvpn", "ovpn_t": "openvpn",
           "ocserv": "ocserv"}      # the static pools whose IPv6 is derived from IPv4 (Р-2); IKEv2 — its leases
ULA = ipaddress.IPv6Network("fd00::/8")
PREFIX_LEN = 48
MTU_MIN = 1280                      # IPv6 needs a link of 1280 (RFC 8200 §5); ``low`` of mtu.py is 1232 — not it (Зм-2)
MARK_CLOSED = 0x2fc                 # «IPv6 closed»: no ip rule, never in gw_route (``net._ALLOWED_MARKS``); 0x2fd is TT
OPEN_MAX_AGE = 7200                 # s: a probe of IPv6 of an exit older than that — closed (§8)
FUTURE_SKEW = 300                   # s: a probe «from the future» more than that — closed
DNS6_PORT = 5374                    # kaskad-gw-dns6 (through the pool), no filter-AAAA (V4: gw/dns.py)
DNS6_PORT_DIRECT = 5384             # kaskad-gw-dnsdirect6 (directly)
DNS6_PORT_RU = 5395                 # 3.3.7.25: kaskad-gw-dnsru6 («Россия напрямую» by person; dns.PORT_RU6)
DNS6_UNITS = ("kaskad-gw-dns6.service", "kaskad-gw-dnsdirect6.service")
EXITS_FILE = "v6-exits.json"        # /var/lib/kaskad/gw: {eid: {"v6", "addr6"?, "loc"?, "at", "err"?}} (V4, §8)
MID_MSG = b"kaskad-v6t"             # the keyed hash of machine-id(5) is per use: not the one of bench, not of v6cap

NETS6, LIVE6, PRIV6, OPEN6, ROUTE6 = "gw_nets6", "gw_live6", "gw_priv6", "gw_open6", "gw_route6"
RD6, RU6, RU_DNS6, FORCE6, RX6 = "gw_rd6", "gw_ru6", "gw_ru_dns6", "gw_force6", "gw_rx6"
AAAA = "gw_aaaa"                    # in ip kaskad
CHAIN_TUN = "gw_tun6"
HOOK_TUN = "type filter hook prerouting priority -151; policy accept;"
CHAIN_POST = "gw_post6"
HOOK_POST = "type nat hook postrouting priority 100; policy accept;"
SETS6 = ((NETS6, "set", "type ipv6_addr; flags interval;"), (LIVE6, "set", "type ipv6_addr;"),
         (PRIV6, "set", "type ipv6_addr; flags interval;"), (OPEN6, "set", "type mark;"),
         (ROUTE6, "map", "type ipv6_addr : mark;"), (RD6, "set", "type ipv6_addr;"),
         (RU6, "set", "type ipv6_addr; flags interval; auto-merge;"),
         (RU_DNS6, "set", "type ipv6_addr; flags timeout; timeout 6h;"),
         (FORCE6, "set", "type ipv6_addr; flags timeout; timeout 6h;"), (RX6, "map", "type ipv6_addr : mark;"))
DYNAMIC6 = (LIVE6, OPEN6, ROUTE6, RD6, RX6)         # refilled with gw_route; gw_ru6 — its loader, the two timeout sets —
AAAA_SPEC = "type ipv4_addr;"                       # dnsmasq (never flushed here)
PRIVATE6 = ("::/127", "::ffff:0:0/96", "64:ff9b::/96", "64:ff9b:1::/48", "100::/64", "2001::/32", "2001:db8::/32",
            "2002::/16", "fc00::/7", "fe80::/10", "ff00::/8")
TPROXY6_ADDR = "::1"
CAP6_TPROXY = "meta mark and 0xff00 == 0x300 socket transparent 1 return"     # gw_cap6: TPROXY6 reaches xray alone
# the code of a reason (V5: GET, a row of a protocol) -> the key of its text
REASONS = {"exit_no_v6": "gw_v6.exit_no_v6", "exit_unknown": "gw_v6.exit_unknown", "node_no_v6": "gw_v6.node_no_v6",
           "leg": "gw_v6.leg", "spread": "gw_v6.spread", "kind_off": "gw_v6.kind_off", "ppp": "gw_v6.ppp",
           "cap_off": "gw_v6.cap_off", "mtu": "gw_v6.mtu", "kernel_off": "gw_v6.kernel_off",
           "sys_off": "gw_v6.sys_off", "lo_off": "gw_v6.lo_off", "block": "gw_v6.block",
           "restored": "gw_v6.restored", "no_mid": "gw_v6.no_mid", "prefix_bad": "gw_v6.prefix_bad",
           "prefix_taken": "gw_v6.prefix_taken", "bad": "gw_v6.bad"}
CODES = tuple(REASONS)
_ISO = re.compile(r"^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2}):(\d{2})Z$")
_MID = re.compile(r"^[0-9a-f]{16}$")

_SAVED = {}                         # (path, mtime, size) of state.json -> its gateway (the conntrack twins: no ``st``)
_LAST = {"lines": None, "open6": None, "out6": None, "err": None}   # what the collector wrote last (``run_map``)
CT_KASKAD = 0x4b000000              # the high byte of the ct mark of Kaskad (net.CT_KASKAD)


# ── the model ───────────────────────────────────────────────────────────────

def rec(st):
    g = (st or {}).get("gateway") if isinstance(st, dict) else None
    return g.get(KEY) if isinstance(g, dict) else None


def _kinds(v, allowed):
    """A list of known kinds -> (sorted list, ok); anything else -> (the known ones of it, False)."""
    if v is None:
        return [], True
    if not isinstance(v, list):
        return [], False
    good = [k for k in v if isinstance(k, str) and k in allowed]
    return sorted(set(good)), len(good) == len(v)


def conf(st):
    """``gateway.v6`` read field by field: {"on", "prefix", "off", "sticky", "mid", "dns6", "bad"}. A field of another
    type marks the record ``bad`` (IPv6 off, the reason in GET); ``sticky`` and ``prefix`` are still taken from what
    reads, so a broken record never gives OpenVPN back its ``block-ipv6`` nor moves the addresses."""
    r = rec(st)
    out = {"on": False, "prefix": v6cap.prefix(), "off": [], "sticky": [], "mid": None, "dns6": False, "bad": False}
    if r is None:
        return out
    if not isinstance(r, dict):
        out["bad"] = True
        return out
    on = r.get("on", False)
    out["on"] = on is True
    out["bad"] = not isinstance(on, bool)
    if r.get("prefix") is not None:
        try:
            out["prefix"] = parse_prefix(r["prefix"])
        except KaskadError:
            out["bad"] = True
    out["off"], ok = _kinds(r.get("off"), KINDS)
    out["bad"] = out["bad"] or not ok
    out["sticky"], ok = _kinds(r.get("sticky"), STICKY_KINDS)
    out["bad"] = out["bad"] or not ok
    mid = r.get("mid")
    if mid is not None and not (isinstance(mid, str) and _MID.match(mid)):
        out["bad"] = True
    out["mid"] = mid if isinstance(mid, str) and _MID.match(mid) else None
    dns6 = r.get("dns6", False)
    out["dns6"] = dns6 is True
    out["bad"] = out["bad"] or not isinstance(dns6, bool)
    return out


def mid_here(path=None):
    """The keyed hash of this server (16 hex) or None without a readable machine-id."""
    from ..bench import machine
    raw = machine.machine_id(path)
    return hmac.new(raw.encode("ascii"), MID_MSG, hashlib.sha256).hexdigest()[:16] if raw else None


def why_off(st):
    """None — IPv6 of the devices is on; else the code: "off" (not switched on, no record), "bad", "no_mid" (this server
    has no readable machine-id: a copy could not be told from it — never on), "restored" (``mid`` of another server or
    none, Зм-9), "kernel_off" / "sys_off" (``avail``)."""
    c = conf(st)
    if c["bad"]:
        return "bad"
    if not c["on"]:
        return "off"
    here = mid_here()
    if here is None:                                    # no machine-id here: a copy cannot be told apart (V5: no switch)
        return "no_mid"
    if c["mid"] != here:
        return "restored"
    a = avail()
    return None if a["ok"] else a["why"]


def on(st):
    return why_off(st) is None


def reason(code, **kw):
    """The text of a reason code (``why_off``, ``kind_why``, V5) in the language of the call; an unknown code as it is."""
    return tr(REASONS[code], **kw) if code in REASONS else str(code)


def _flag(path):
    try:
        with open(path, "r", encoding="ascii", errors="replace") as f:
            return int(f.read(32).strip()) != 0
    except (OSError, ValueError):
        return None


def _ext_dev():
    """The interface of the default route (IPv6 first) of «Адреса сервера» (files only), None — not known."""
    from . import addresses
    m = addresses.load_cache() or {}
    for key in ("route6", "route"):
        dev = (m.get(key) or {}).get("dev") if isinstance(m.get(key), dict) else None
        if isinstance(dev, str) and re.match(r"^[A-Za-z0-9_.@-]{1,15}$", dev):
            return dev
    return None


def avail():
    """{"ok": True} or {"ok": False, "why": "kernel_off"|"sys_off"|"lo_off"}: the kernel without IPv6,
    ``disable_ipv6=1`` on ``all``/``default`` (``v6cap.why_off``) or on the external interface (§4 «Система»), or on ``lo`` — no ``[::1]``
    for the twins of xray: the marks of the exits would go to no listener and IPv6 would be lost slowly instead of the
    quick ``reject`` (REV-3317-V6T-V4 З-5; ``v6x.lo_ok`` reads the same flag). Nothing is changed here."""
    why = v6cap.why_off()
    if why:
        return {"ok": False, "why": why}
    dev = _ext_dev()
    if dev and _flag(os.path.join(paths.P(v6cap.PROC_NET), "ipv6", "conf", dev, "disable_ipv6")) is True:
        return {"ok": False, "why": "sys_off"}
    if _flag(os.path.join(paths.P(v6cap.PROC_NET), "ipv6", "conf", "lo", "disable_ipv6")) is True:
        return {"ok": False, "why": "lo_off"}
    return {"ok": True}


def kind_why(st, kind, c=None):
    """Why ``kind`` gets no IPv6 while V6T is on: "ppp", "kind_off" (``off``), "mtu" (WireGuard/AmneziaWG with a
    server MTU below 1280 — the MTU a reissue «с меньшим MTU» left too, Зм-2); None — it gets it; a kind without a
    network of devices (VLESS, SOCKS5, …) — None too (``kinds_on`` leaves it out)."""
    c = conf(st) if c is None else c
    if kind in PPP_KINDS:
        return "ppp"
    if kind not in KINDS:
        return None
    if kind in c["off"]:
        return "kind_off"
    if kind in gwmtu.KINDS and gwmtu.server_for(st, kind) < MTU_MIN:
        return "mtu"
    return None


def kinds_on(st):
    """The enabled protocols that carry IPv6 now ([] while V6T is off)."""
    if not on(st):
        return []
    c = conf(st)
    return [k for k in model.enabled_kinds(st) if k in KINDS and kind_why(st, k, c) is None]


def kinds(st):
    """{kind: {"on", "net6": [/64], "net4": [/24], "why"?}} of the enabled protocols with a network of devices — for GET
    (V5). ``net4`` — the IPv4 networks of the same pools (V6: the row «Сеть IPv4» over «Сеть IPv6 · следует за IPv4» in
    the settings of the protocol; the panel does not derive them itself)."""
    c = conf(st)
    off = why_off(st)
    out = {}
    for k in model.enabled_kinds(st):
        if k not in KINDS and k not in PPP_KINDS:
            continue
        why = kind_why(st, k, c) or (off if k in KINDS else None)
        net4 = [addr.subnet(p, st) for p in addr.pools_of(k)] or ([addr.subnet(k, st)] if k in addr.KIND_SUBNET else [])
        row = {"on": why is None, "net6": [str(sub6(pool, pfx=c["prefix"])) for pool in POOLS.get(k, ())], "net4": net4}
        if why:
            row["why"] = why
        if why == "mtu":
            row["mtu"] = gwmtu.server_for(st, k)                # the text «MTU {mtu} меньше 1280» (V5)
        out[k] = row
    return out


# ── the prefix ──────────────────────────────────────────────────────────────

def parse_prefix(value):
    """Exactly a /48 inside fd00::/8 (``strict``: no host bits) -> its text; else KaskadError ``prefix_bad``."""
    try:
        n = ipaddress.IPv6Network(str(value).strip())     # strict by default: host bits refused
    except (ValueError, TypeError):
        raise KaskadError(tr("gw_v6.prefix_bad"), code=USAGE)
    if n.prefixlen != PREFIX_LEN or not n.subnet_of(ULA):
        raise KaskadError(tr("gw_v6.prefix_bad"), code=USAGE)
    return str(n)


def prefix(st):
    return conf(st)["prefix"]


_LINK = ipaddress.IPv6Network("fe80::/10")
_MCAST = ipaddress.IPv6Network("ff00::/8")


def _skip6(net):
    return net.prefixlen == 0 or net.is_loopback or net.subnet_of(_LINK) or net.subnet_of(_MCAST)


def node_networks6(runner):
    """[(IPv6Network, "where")] of the node: routes of every table and the addresses of the interfaces — not the
    default routes, the loopback, link-local and multicast, the gateway's own interfaces (kgw-*, kawgN, ppp, accel) and
    tables (199, 200, 220, the legs) — as ``addr.node_networks`` for IPv4 (Docker, a foreign VPN)."""
    out = []
    res = runner.run(["ip", "-6", "-o", "route", "show", "table", "all"])
    for line in (res.out if res.ok else "").splitlines():
        tok = line.split()
        if tok and tok[0] in addr._ROUTE_TYPES:
            tok = tok[1:]
        if not tok or tok[0] == "default":
            continue
        dev = tok[tok.index("dev") + 1] if "dev" in tok[:-1] else ""
        table = tok[tok.index("table") + 1] if "table" in tok[:-1] else "main"
        if addr._own_dev(dev) or dev == "lo" or table in addr.OWN_TABLES or \
                (table.isdigit() and 256 <= int(table) <= 511):
            continue
        try:
            net = ipaddress.IPv6Network(tok[0], strict=False)
        except ValueError:
            continue
        if _skip6(net):
            continue
        out.append((net, tr("gw_addr.why.route_dev", net=tok[0], dev=dev) if dev else tr("gw_addr.why.route",
                                                                                         net=tok[0])))
    res = runner.run(["ip", "-6", "-o", "addr", "show"])
    for line in (res.out if res.ok else "").splitlines():
        tok = line.split()
        if len(tok) < 4 or "inet6" not in tok:
            continue
        dev = tok[1].rstrip(":").split("@", 1)[0]
        if addr._own_dev(dev) or dev == "lo":
            continue
        cidr = tok[tok.index("inet6") + 1]
        try:
            net = ipaddress.IPv6Interface(cidr).network
        except ValueError:
            continue
        if _skip6(net):
            continue
        out.append((net, tr("gw_addr.why.address", cidr=cidr, dev=dev)))
    return out


def taken(runner, net, nets=None):
    """What of the node overlaps the /48 ``net`` ([] — free)."""
    n = ipaddress.IPv6Network(net)
    nets = node_networks6(runner) if nets is None else nets
    return [why for other, why in nets if other.overlaps(n)]


def check_prefix(runner, value, nets=None):
    """A prefix a person typed (V5 PUT): ``parse_prefix``, then no overlap with the node — else KaskadError
    ``prefix_bad`` / ``prefix_taken``. -> its text."""
    p = parse_prefix(value)
    why = taken(runner, p, nets)
    if why:
        raise KaskadError(tr("gw_v6.prefix_taken", net=p, who="; ".join(why[:3])), code=USAGE)
    return p


# ── the addresses (Р-2) ─────────────────────────────────────────────────────

def sub6(pool, st=None, pfx=None):
    """``P:NN00::/64`` of a pool of addr.POOL_OCTET (N = its third octet, in hex)."""
    if pool not in addr.POOL_OCTET:
        raise KaskadError(tr("gw_addr.err.unknown_pool", pool=repr(pool)))
    base = int(ipaddress.IPv6Network(pfx or prefix(st)).network_address)
    return ipaddress.IPv6Network((base | ((addr.POOL_OCTET[pool] << 8) << 64), 64))


def host6(net, h):
    """The host ``h`` (1..255) of a /64 in decimal digits: 37 -> ``…::37``; None outside 1..255."""
    if isinstance(h, bool) or not isinstance(h, int) or not 1 <= h <= 255:
        return None
    return str(ipaddress.IPv6Address(int(net.network_address) | int(str(h), 16)))


def addr6(st, ip4, pfx=None):
    """The IPv6 of a device address of a pool (any pool of addr.POOL_OCTET, Р-2), None — not an address of a pool."""
    pool = addr.pool_of_ip(st, ip4)
    if pool is None:
        return None
    h = int(ipaddress.IPv4Address(str(ip4))) - int(ipaddress.IPv4Network(addr.subnet(pool, st)).network_address)
    return host6(sub6(pool, pfx=pfx or prefix(st)), h)


def node6(pool, st=None, pfx=None):
    """``P:NN00::1/64`` — the node on the inbound (V3: ADDR6 of WireGuard/AmneziaWG, server-ipv6 of OpenVPN)."""
    n = sub6(pool, st, pfx)
    return "%s/64" % ipaddress.IPv6Address(int(n.network_address) | 1)


def ikev2_pool6(st=None, pfx=None):
    """``P:800::1:0/112`` — the pool of IKEv2 (as ``v6cap.ikev2_pool`` of the capture)."""
    n = sub6("ikev2", st, pfx)
    return str(ipaddress.IPv6Network((int(n.network_address) | (1 << 16), 112)))


def canon(ip):
    try:
        return str(ipaddress.IPv6Address(str(ip).strip()))
    except (ValueError, TypeError):
        return None


# ── the paths out (Р-4, Р-11, §8) ───────────────────────────────────────────

def out6(m=None):
    """The address of SNAT of «directly» (Р-11): the source the default IPv6 route takes (``route6.src`` of «Адреса
    сервера»), if it is among ``addresses6`` global, not deprecated and with ``route_ok6``; else a stable one (static
    first, then the lowest) of the same /64; None — «directly» by IPv6 is closed (no role «Для выхода» for IPv6)."""
    from . import addresses
    m = addresses.load_cache() if m is None else m
    m = m if isinstance(m, dict) else {}
    route = m.get("route6") if isinstance(m.get("route6"), dict) else {}
    src = canon(route.get("src") or "")
    good = []
    for a in m.get("addresses6") or []:
        ip = canon(a.get("ip")) if isinstance(a, dict) else None
        if ip and addresses.is_public6(ip) and a.get("deprecated") is not True and a.get("route_ok6") is True:
            good.append((a.get("dynamic") is True, int(ipaddress.IPv6Address(ip)), ip))
    if not src:
        return None
    if any(ip == src for _, _, ip in good):
        return src
    net = ipaddress.IPv6Network((int(ipaddress.IPv6Address(src)) >> 64 << 64, 64))
    same = sorted(g for g in good if ipaddress.IPv6Address(g[2]) in net)
    return same[0][2] if same else None


def exits_path():
    return os.path.join(paths.gw_var_dir(), EXITS_FILE)


def load_exits6():
    """{eid: record} of the probes of IPv6 (V4), {} — no file or a broken one (every exit closed)."""
    raw = util.read_text(exits_path())
    try:
        doc = json.loads(raw) if raw else None
    except ValueError:
        doc = None
    return dict((k, v) for k, v in doc.items() if isinstance(k, str) and isinstance(v, dict)) \
        if isinstance(doc, dict) else {}


def _ts(text):
    m = _ISO.match(text) if isinstance(text, str) else None
    if not m:
        return None
    try:
        return calendar.timegm(tuple(int(x) for x in m.groups()) + (0, 0, 0))
    except (ValueError, OverflowError):
        return None


def exit_open(r, now=None):
    """The probe says IPv6 goes through the exit: ``v6`` True and ``at`` within 2 h (not more than 5 min «ahead»)."""
    if not isinstance(r, dict) or r.get("v6") is not True:
        return False
    at = _ts(r.get("at"))
    now = time.time() if now is None else now
    return at is not None and -FUTURE_SKEW <= now - at <= OPEN_MAX_AGE


def _xray_marks(st, runner, vless):
    """{mark: exit id} of the xray exits of the plan (``vless`` of it), from the pool as ``net.plan`` reads it."""
    want = set(m for m, _ in vless)
    pool_exits, _ = exits.current(st, runner)
    return dict((e["mark"], e["id"]) for e in exits.xray_exits(st, pool_exits) if e.get("mark") in want)


def open_marks(st, vless, o6, runner=None, now=None):
    """gw_open6 (Р-4): 0x201 with ``out6``, 0x300+N of an exit with a fresh probe of IPv6; nothing else ever."""
    out = set([exits.MARK_DIRECT]) if o6 else set()
    recs = load_exits6()
    for mark, eid in _xray_marks(st, runner, vless).items():
        if exit_open(recs.get(eid), now):
            out.add(mark)
    return sorted(out)


# ── the plan of IPv6 (И-3) ──────────────────────────────────────────────────

def _ike6(st, kinds_):
    """[(IPv6, IPv4 of the same device)] of the leases of IKEv2 IPv6 (V3: ``hooks.leases6_for(st)`` -> [(ip6,
    device)], ``leases6.json``): an address inside the pool of V6T only, the device with an IPv4 lease (its mark)."""
    if "ikev2" not in kinds_:
        return []
    from . import hooks
    get = getattr(hooks, "leases6_for", None)
    if get is None:
        return []
    v4 = {}
    for ip4, d in hooks.leases_for(st):
        v4.setdefault((d or {}).get("id"), []).append(ip4)
    pool = ipaddress.IPv6Network(ikev2_pool6(st))
    out = []
    for ip6, d in get(st) or []:
        a = canon(ip6)
        ips = sorted(v4.get((d or {}).get("id")) or [], key=lambda x: int(ipaddress.IPv4Address(x)))
        if a and ipaddress.IPv6Address(a) in pool and ips:
            out.append((a, ips[0]))
    return out


def plan6(st, p, runner=None, now=None):
    """The plan of IPv6 next to the plan of IPv4 ``p`` (``net.plan``: "elems", "rd", "ruonly", "rx", "vless"), kept in
    ``p["v6"]`` (one answer per plan: the script, its check and the boot file see the same). None while V6T is off —
    ``p`` stays as it is. -> {"prefix", "kinds", "subnets" {/64: {"ifaces", "ipsec"}}, "elems6" {ip6: mark}, "m46"
    {ip4: [ip6]}, "live6", "rd6", "rx6" ({ip6: mark} | None without a Russian group), "out6", "open6", "aaaa"
    [ip4] (``reach`` while both dnsmasq of AAAA run — З-4), "reach" [ip4] (an open path of IPv6, Зм-11), "vless",
    "dns6"}. Every address of IPv6 comes from an address of IPv4 of the plan: its mark is that of the same
    element (И-3), it is live only when that one is (И-1), PPP and the excluded protocols have none."""
    if not isinstance(p, dict):
        return None
    if KEY in p:
        return p[KEY]
    if not on(st):
        return None
    from . import net as gnet
    c = conf(st)
    pfx = c["prefix"]
    ks = kinds_on(st)
    elems = p.get("elems") or {}
    checked = gnet._check_elements(st, elems)
    marks = dict(checked)
    m46 = {}
    for ip4, _ in checked:
        pool = addr.pool_of_ip(st, ip4)
        if DERIVED.get(pool) in ks:
            a = addr6(st, ip4, pfx)
            if a:
                m46.setdefault(ip4, []).append(a)
    for a, ip4 in _ike6(st, ks):
        if ip4 in marks:
            m46.setdefault(ip4, []).append(a)
    elems6 = {}
    for ip4, ips in m46.items():
        for a in ips:
            elems6[a] = marks[ip4]

    def six(ips4):
        return sorted(set(a for ip in ips4 for a in m46.get(ip, ())), key=lambda x: int(ipaddress.IPv6Address(x)))
    live4 = gnet.live_ips(st, elems, p.get("ruonly") or ())
    rd4 = gnet.rd_addresses(st, p)
    rx4 = gnet.rx_elements(st, p) if p.get("rx") is not None else None
    vless = gnet._vless(p)
    o6 = out6()
    opened = open_marks(st, vless, o6, runner, now)
    rx_of = dict(rx4 or ())
    rd_set = set(rd4)

    def ru_mark(ip):                    # as gw_tun6 decides Russia: gw_rx6 over gw_rd6 over the route (a miss keeps it)
        return rx_of[ip] if ip in rx_of else exits.MARK_DIRECT if ip in rd_set else marks.get(ip)
    reach = [ip for ip in live4 if m46.get(ip) and (marks.get(ip) in opened or ru_mark(ip) in opened)]
    aaaa = reach
    if aaaa and c["dns6"]:
        from . import dns as dnsd
        if not dnsd.live6():            # REV-3317-V6T-V4 З-4: the DNAT of gw_aaaa only to dnsmasq that run NOW
            aaaa = []
    out = {"prefix": pfx, "kinds": ks, "subnets": subnets6(st, ks, pfx), "elems6": elems6, "m46": m46,
           "live6": six(live4), "rd6": six(rd4),
           "rx6": None if rx4 is None else dict((a, m) for ip, m in rx4 for a in m46.get(ip, ())),
           "out6": o6, "open6": opened, "aaaa": sorted(aaaa, key=lambda x: int(ipaddress.IPv4Address(x))),
           "reach": reach, "vless": vless, "dns6": c["dns6"], "bt": rules_apply.torrent_on(st),
           "bt6": rules_apply.trackers.ip_ports("ip6") if rules_apply.torrent_on(st) else []}      # TORRENT-2
    if rules_apply.doh_block_on(st):
        out["doh"] = True
    prio6 = rules_apply.nft_priority_sets_and_rules(st, "ip6", decision=p.get("prio_dec"),
                                                    leases=p.get("prio_leases") or ())
    if prio6["customized"]:
        out["prio6"] = prio6
    p[KEY] = out
    return out


def subnets6(st, ks, pfx):
    """{/64: {"ifaces": set of patterns, "ipsec": bool}} of the protocols with IPv6 (as ``net._subnet_sources``)."""
    from . import net as gnet
    names = {}
    for kind, n in gnet._adapter_ifaces(st):
        names.setdefault(kind, []).append(n)
    out = {}
    for kind in ks:
        for pool in POOLS.get(kind, ()):
            r = out.setdefault(str(sub6(pool, pfx=pfx)), {"ifaces": set(), "ipsec": False})
            if kind in gnet.IPSEC_KINDS:
                r["ipsec"] = True
            for n in names.get(kind, []):
                if n is not None and gnet._IFACE.match(str(n)):
                    r["ifaces"].add(str(n))
    return out


# ── the text of nft (§4) ────────────────────────────────────────────────────

def _hex(n):
    return "0x%x" % n


def _sort6(ips):
    return sorted(ips, key=lambda x: int(ipaddress.IPv6Address(x)))


def spoof6(p6):
    out = []
    for net in sorted(p6["subnets"], key=lambda s: ipaddress.IPv6Network(s)):
        r = p6["subnets"][net]
        conds = ['iifname != "%s"' % n for n in sorted(r["ifaces"])] + (["meta ipsec missing"] if r["ipsec"] else [])
        out.append(" ".join(["ip6 saddr %s" % net] + conds + ["drop"]))
    return out


def tun_rules(p6):
    """gw_tun6 (§4): the order is the invariant — spoofing, then the live devices, the node, other devices and the
    private ranges, then the marks; the last rule drops a mark of an xray exit that no TPROXY took (Зм-5)."""
    from . import net as gnet, v6route
    C, A, O = gnet.CLIENT_IFACES, nft.AND, nft.OR
    tp = [(m, port) for m, port in p6["vless"]]
    out = ['iifname "lo" return', 'iifname "%s" ip6 saddr != @%s drop' % (C, NETS6),
           'iifname "%s" fib saddr . iif oif missing drop' % C]
    out += spoof6(p6)
    out += ['ip6 daddr @%s iifname != "%s" meta ipsec missing drop' % (NETS6, C)]
    cap = v6route.cap_of(p6.get("prefix"))           # REV-V2 З-2, Р-1: the capture of V0 on its own prefix — the same
    if cap:
        out.append('ip6 daddr %s iifname != "%s" meta ipsec missing drop' % (cap, C))
    out += ["ip6 saddr != @%s return" % NETS6, "ip6 saddr != @%s drop" % LIVE6, "fib daddr type local drop",
            "ip6 daddr @%s drop" % NETS6, "ip6 daddr @%s drop" % PRIV6]
    if p6.get("bt"):            # TORRENT-1 (rules.apply): the protocol; DNS — the gateway has none by IPv6, IPv4 asks it
        out += rules_apply.nft_bt_rules() + ["meta l4proto { tcp, udp } th dport 53 drop"] \
            + rules_apply.nft_dns_guard("ip6") + rules_apply.nft_tracker_ip_rules("ip6", pairs=p6.get("bt6") or ())
    elif p6.get("doh"):
        out += ["meta l4proto { tcp, udp } th dport 53 drop"] + rules_apply.nft_dns_guard("ip6")
    out += ["ct state established,related ct mark %s 0xffff == %s meta l4proto udp meta mark set %s tproxy to [%s]:%d "
            "accept" % (A, _hex(m), _hex(m), TPROXY6_ADDR, port) for m, port in tp]
    out += ["ct state established,related meta mark set ct mark %s 0xffff return" % A,
            "meta mark set %s" % _hex(exits.MARK_BLOCK), "meta mark set ip6 saddr map @%s" % ROUTE6]
    tail = "ip6 daddr != @%s meta mark set" % FORCE6
    out += ["ip6 saddr @%s ip6 daddr . ip6 nexthdr @%s %s %s" % (RD6, RU6, tail, _hex(exits.MARK_DIRECT)),
            "ip6 saddr @%s ip6 daddr @%s %s %s" % (RD6, RU_DNS6, tail, _hex(exits.MARK_DIRECT))]
    if p6.get("rx6") is not None:
        out += ["ip6 daddr . ip6 nexthdr @%s %s ip6 saddr map @%s" % (RU6, tail, RX6),
                "ip6 daddr @%s %s ip6 saddr map @%s" % (RU_DNS6, tail, RX6)]
    if (p6.get("prio6") or {}).get("jump"):
        out.append(p6["prio6"]["jump"])
    out += ["meta mark != @%s meta mark != %s meta mark set %s" % (OPEN6, _hex(exits.MARK_BLOCK), _hex(MARK_CLOSED)),
            "ct mark set meta mark %s %s" % (O, nft.MARK)]
    out += ["meta mark %s meta l4proto { tcp, udp } tproxy to [%s]:%d accept" % (_hex(m), TPROXY6_ADDR, port)
            for m, port in tp]                          # accept: ``tproxy`` is no verdict (the drop below, Зм-5)
    out.append("meta mark %s 0xff00 == %s drop" % (A, _hex(exits.VLESS_MARK_BASE)))
    return out


def fwd_rules(st, p6):
    """The head of gw_fwd6 (§4): ahead of the old drops of the interfaces and IPsec, which stay the last."""
    from . import net as gnet, v6sys
    A, D = nft.AND, _hex(exits.MARK_DIRECT)
    out = ["ip6 saddr @%s meta mark %s reject with icmpv6 type admin-prohibited" % (NETS6, _hex(MARK_CLOSED)),
           "ip6 saddr @%s meta mark %s drop" % (NETS6, _hex(exits.MARK_BLOCK)),
           "ip6 saddr @%s ct mark %s 0xffff != %s drop" % (NETS6, A, D),
           "ip6 saddr @%s ip6 daddr @%s drop" % (NETS6, NETS6),
           "ip6 saddr @%s ip6 daddr @%s drop" % (NETS6, PRIV6),
           "ip6 saddr @%s tcp flags syn tcp option maxseg size set rt mtu" % NETS6]
    tunnels = {}
    for kind, name in gnet._adapter_ifaces(st):
        if kind in gwmtu.KINDS and kind in p6["kinds"] and name is not None and gnet._IFACE.match(str(name)) \
                and not str(name).endswith("*"):
            tunnels.setdefault(kind, []).append(str(name))
    out += gwmtu.mss6_rules(st, tunnels)
    out.append("ip6 saddr @%s ct mark %s 0xffff == %s accept" % (NETS6, A, D))
    if v6sys.transit_closed():                         # REV-V2 З-2: forwarding was off before us — only ours goes
        out += ["ip6 daddr @%s ct state established,related ct mark %s 0xffff == %s accept" % (NETS6, A, D), "drop"]
    return out


def out_rules(p6):
    """gw_out6: the twins ``tproxy6-<id>`` on [::1] open for root only (as the ports of xray on 127.0.0.1)."""
    ports = sorted(set(port for _, port in p6["vless"]))
    if not ports:
        return []
    return ["ip6 daddr %s tcp dport { %s } meta skuid != 0 reject" % (TPROXY6_ADDR, ", ".join(str(x) for x in ports))]


def post_rules(p6):
    if not p6.get("out6"):
        return []
    return ["ip6 saddr @%s ip6 daddr != @%s ct mark %s 0xffff == %s snat to %s"
            % (NETS6, NETS6, nft.AND, _hex(exits.MARK_DIRECT), p6["out6"])]


def _elements6(p6):
    """{set: elements text} of the plan (gw_nets6 and gw_priv6 included; gw_ru6 and the timeout sets — never)."""
    route = ", ".join("%s : %s" % (a, _hex(m)) for a, m in sorted(p6["elems6"].items(),
                                                                  key=lambda x: int(ipaddress.IPv6Address(x[0]))))
    rx = ", ".join("%s : %s" % (a, _hex(m)) for a, m in sorted((p6.get("rx6") or {}).items(),
                                                               key=lambda x: int(ipaddress.IPv6Address(x[0]))))
    return {NETS6: p6["prefix"], LIVE6: ", ".join(p6["live6"]), PRIV6: ", ".join(PRIVATE6),
            OPEN6: ", ".join(_hex(m) for m in p6["open6"]), ROUTE6: route, RD6: ", ".join(p6["rd6"]), RX6: rx}


def _is_prio6_set(name):
    return name in ("gw_block_cidr6", "gw_ru_custom6", "gw_ru_cdns6") or str(name).startswith("gw_pr6_")


def table6(st, p, runner=None):
    """The pieces of IPv6 for ``net._table6_text`` (the boot file, a re-creation, the repair): {"sets": [lines],
    "fwd": [head rules of gw_fwd6], "out": [rules of gw_out6], "chains": [(name, hook, rules)]}; None while off."""
    p6 = plan6(st, p, runner)
    if p6 is None:
        return None
    el = _elements6(p6)
    sets = []
    for name, kind, spec in SETS6:
        sets.append("%s %s {" % (kind, name))
        sets += ["\t" + x.strip() for x in spec.split(";") if x.strip()]
        if el.get(name):
            sets.append("\telements = { %s }" % el[name])
        sets.append("}")
    prio6 = p6.get("prio6") or {}
    sets += list(prio6.get("set_blocks") or [])
    chains = [(CHAIN_TUN, HOOK_TUN, tun_rules(p6)), (CHAIN_POST, HOOK_POST, post_rules(p6))]
    if prio6.get("rules"):
        chains.insert(0, (prio6["chain"], "", prio6["rules"]))  # create the jump target before gw_tun6
    return {"sets": sets, "fwd": fwd_rules(st, p6), "out": out_rules(p6), "chains": chains}


def refill6(p6, static=False):
    """flush + add of the dynamic sets of IPv6 (and gw_nets6, gw_priv6 with ``static``) — lines of a script."""
    from . import net as gnet
    T = gnet.TABLE6
    el = _elements6(p6)
    out = []
    for name, kind, _ in SETS6:
        if name in DYNAMIC6 or (static and name in (NETS6, PRIV6)):
            out.append("flush %s %s %s" % (kind, T, name))
            if el.get(name):
                out.append("add element %s %s { %s }" % (T, name, el[name]))
    return out


def aaaa_lines(p6):
    T = nft.TABLE
    out = ["flush set %s %s" % (T, AAAA)]
    if p6["aaaa"]:
        out.append("add element %s %s { %s }" % (T, AAAA, ", ".join(p6["aaaa"])))
    return out


def ip_sets(st, p, prefix="\t"):
    """The block of gw_aaaa for the full text of ip kaskad (``net._table_lines``); [] while off."""
    p6 = plan6(st, p)
    if p6 is None:
        return []
    out = [prefix + "set %s {" % AAAA, prefix + "\t" + AAAA_SPEC.rstrip(";")]
    if p6["aaaa"]:
        out.append(prefix + "\telements = { %s }" % ", ".join(p6["aaaa"]))
    return out + [prefix + "}"]


def ip_lines(st, p, info):
    """``update_lines`` of ip kaskad (after the chains are flushed): gw_aaaa created and refilled while on; off and
    still in the live table (``info`` — its set_info) — deleted (no rule uses it any more)."""
    p6 = plan6(st, p)
    if p6 is not None:
        return ["add set %s %s { %s }" % (nft.TABLE, AAAA, AAAA_SPEC)] + aaaa_lines(p6)
    return ["delete set %s %s" % (nft.TABLE, AAAA)] if AAAA in (info or {}) else []


def _ru6_type_ok(info):
    """Live gw_ru6 uses plain ``ipv6_addr`` (Ubuntu 6.8.0-151 / 7.0.0-44 reject concat+interval); unknown shape keeps
    it intact."""
    t = (info or {}).get("type")
    if isinstance(t, list):
        t = " . ".join(str(x) for x in t)
    return not isinstance(t, str) or " ".join(t.split()) == "ipv6_addr"


def ip6_head(st, p, live6=None):
    """``update_lines`` of ip6 kaskad6 before the rules of gw_fwd6/gw_out6: the sets made, refilled (static too).
    Migrates an old concat ``gw_ru6`` after flushing ``gw_tun6``."""
    from . import net as gnet
    p6 = plan6(st, p)
    if p6 is None:
        return []
    info = (live6 or {}).get("set_info6") or {}
    chains = (live6 or {}).get("chains6") or {}
    migrate = RU6 in info and not _ru6_type_ok(info[RU6])
    out = []
    if migrate:
        if CHAIN_TUN in chains:
            out.append("flush chain %s %s" % (gnet.TABLE6, CHAIN_TUN))
        out.append("delete set %s %s" % (gnet.TABLE6, RU6))
    out += ["add %s %s %s { %s }" % (kind, gnet.TABLE6, name, spec) for name, kind, spec in SETS6]
    prio6 = p6.get("prio6") or {}
    for sname in sorted(prio6.get("sets") or {}):
        srec = prio6["sets"][sname]
        out.append("add set %s %s { %s }" % (gnet.TABLE6, sname, srec["spec"]))
        if not srec.get("dynamic"):
            out.append("flush set %s %s" % (gnet.TABLE6, sname))
            if srec.get("elements"):
                out.append("add element %s %s { %s }" % (gnet.TABLE6, sname, ", ".join(srec["elements"])))
    return out + refill6(p6, static=True)


def ip6_tail(st, p, live6=None):
    """``update_lines`` of ip6 kaskad6 at the end: gw_tun6 and gw_post6 made and refilled while on; off — what the
    live table (``live6`` — ``net.read_ip6``) still has of them goes: the chains flushed and deleted, then the sets
    (gw_fwd6 and gw_out6 were refilled without them above)."""
    from . import net as gnet
    T = gnet.TABLE6
    t = table6(st, p)
    live6 = live6 or {}
    if t is not None:
        out = []
        want_chains = set(name for name, _, _ in t["chains"])
        for name, hook, rules in t["chains"]:
            out += ["add chain %s %s { %s }" % (T, name, hook) if hook else "add chain %s %s" % (T, name),
                    "flush chain %s %s" % (T, name)]
            out += ["add rule %s %s %s" % (T, name, r) for r in rules]
        if "gw_prio6" not in want_chains and "gw_prio6" in (live6.get("chains6") or {}):
            out += ["flush chain %s gw_prio6" % T, "delete chain %s gw_prio6" % T]
        p6 = plan6(st, p) or {}
        want_p6_sets = (p6.get("prio6") or {}).get("sets") or {}
        for sname in sorted(live6.get("sets6") or {}):
            if _is_prio6_set(sname) and sname not in want_p6_sets:
                out.append("delete set %s %s" % (T, sname))
        return out
    out = []
    for name in (CHAIN_TUN, CHAIN_POST, "gw_prio6"):
        if name in (live6.get("chains6") or {}):
            out += ["flush chain %s %s" % (T, name), "delete chain %s %s" % (T, name)]
    have = live6.get("sets6") or {}
    prio6_sets = tuple((n, have[n], "") for n in sorted(have) if _is_prio6_set(n))
    for name, kind, _ in SETS6 + prio6_sets:
        if name in have:
            out.append("delete %s %s %s" % (have[name], T, name))
    return out


def fwd_head(st, p):
    p6 = plan6(st, p)
    return fwd_rules(st, p6) if p6 is not None else []


def out_tail(st, p):
    p6 = plan6(st, p)
    return out_rules(p6) if p6 is not None else []


def cap6_more(st):
    """What V6T adds to the capture of gw_cap6 (``net.cap6_from``): ([interfaces], [prefix]) of the protocols with
    IPv6 — and of OpenVPN while its server-ipv6 stays (``sticky``, Р-14: off or excluded, its devices still have an
    address). ([], []) — nothing."""
    from . import net as gnet
    c = conf(st)
    enabled = model.enabled_kinds(st)
    want = set(kinds_on(st)) | set(k for k in c["sticky"] if k in enabled)
    if not want or not v6cap.on():
        return [], []
    names = [n for kind, n in gnet._adapter_ifaces(st) if kind in want and n is not None and gnet._IFACE.match(str(n))]
    return names, [c["prefix"]]


def cap6_allow(st):
    """What V6T adds to CAP6_ALLOW: the delivery of TPROXY6 to the transparent listener of xray (``socket
    transparent``: the listener of ``tproxy6-<id>`` or its connection, never another socket of the node — an
    established flow whose listener is gone does not reach a wildcard socket)."""
    return [CAP6_TPROXY] if on(st) else []


def dns_ports(st, p=None):
    """The own ports of the two dnsmasq with AAAA, closed to the devices past port 53 in gw_pre (SEC-3372 З-1); 3.3.7.25:
    of kaskad-gw-dnsru6 too while the plan ``p`` closes it ("dnsru_ports", ``dns.ru_ports``: wanted, or its unit
    there)."""
    if not on(st):
        return []
    ru = (p or {}).get("dnsru_ports") or ()
    return [DNS6_PORT, DNS6_PORT_DIRECT] + ([DNS6_PORT_RU] if DNS6_PORT_RU in ru else [])


def dns_rules(st, p=None):
    """gw_dns (Р-6, Зм-8): the queries of gw_aaaa to the dnsmasq with AAAA — 0x201 directly (5384), else through the
    pool (5374), ahead of the old DNAT; only once they run (``dns6``). 3.3.7.25: between the two, while the plan ``p``
    has "dnsru", the people of «Россия напрямую» to kaskad-gw-dnsru6 (``net.dnsru_rules`` scoped to gw_aaaa: the mark
    read from gw_rx stays inside this block — its catch-all to 5374 takes every query of gw_aaaa, udp and tcp)."""
    if not on(st) or not conf(st)["dns6"]:
        return []
    from . import net as gnet
    ip = addr.dns_ip(st)
    dst = gnet.dns_match(st)                           # TORRENT-1: any :53 of a client while the switch is on
    out = ["ip saddr @%s %smeta mark %s %s dport 53 meta mark set 0x0 dnat to %s:%d"
           % (AAAA, dst, _hex(exits.MARK_DIRECT), proto, ip, DNS6_PORT_DIRECT) for proto in ("udp", "tcp")]
    out += gnet.dnsru_rules(st, p, DNS6_PORT_RU, scope="ip saddr @%s " % AAAA)
    out += ["ip saddr @%s %s%s dport 53 meta mark set 0x0 dnat to %s:%d" % (AAAA, dst, proto, ip, DNS6_PORT)
            for proto in ("udp", "tcp")]
    return out


def probe_text(table="kaskad6_gwprobe"):
    """``nft -c`` of every construct of IPv6 (V5 before it switches IPv6 on; never part of the gateway's probe — a
    kernel without TPROXY6 or the socket expression must not close the gateway with IPv6 off)."""
    from . import net as gnet
    pfx = "fd00:0:1::/48"
    a = "fd00:0:1:100::10"
    p6 = {"prefix": pfx, "kinds": ["wg", "ikev2"], "elems6": {a: 0x301}, "m46": {}, "live6": [a], "rd6": [a],
          "rx6": {a: 0x301}, "out6": "2001:db8::1", "open6": [exits.MARK_DIRECT, 0x301], "aaaa": [],
          "vless": [(0x301, exits.VLESS_PORT_BASE + 1)], "dns6": False,
          "subnets": {"fd00:0:1:100::/64": {"ifaces": set(["kgw-probe"]), "ipsec": False},
                      "fd00:0:1:800::/64": {"ifaces": set(), "ipsec": True}}}
    el = _elements6(p6)
    sets = []
    for name, kind, spec in SETS6:
        sets += ["%s %s {" % (kind, name)] + ["\t" + x.strip() for x in spec.split(";") if x.strip()]
        sets += (["\telements = { %s }" % el[name]] if el.get(name) else []) + ["}"]
    fwd = fwd_rules({}, p6) + ['iifname "kgw-probe" tcp flags syn tcp option maxseg size > 1220 '
                               'tcp option maxseg size set 1220']
    text = gnet._table6_text(table, ['iifname "kgw-probe" drop'], gnet.rules6_out(1),
                             cap6=['iifname "lo" return', "ip6 saddr != %s return" % pfx, CAP6_TPROXY, "drop"],
                             v6={"sets": sets, "fwd": fwd, "out": out_rules(p6),
                                 "chains": [(CHAIN_TUN, HOOK_TUN, tun_rules(p6)),
                                            (CHAIN_POST, HOOK_POST, post_rules(p6))]})
    return text + "add element ip6 %s %s { 2a00:1450::/32 }\n" % (table, RU6) + \
        "add element ip6 %s %s { 2a00:1450::1 }\n" % (table, RU_DNS6)


def probe6(runner):
    """(ok, error text) of ``nft -c`` of ``probe_text``. Read-only."""
    return nft.check(probe_text(), runner)


# ── the watchdog (``net.ip6_problems``) and the verification of ip kaskad ─────

def fwd_head_len(st, p):
    return len(fwd_head(st, p))


def read6(out, it):
    """``net.read_ip6``, one item of ``nft -j list table ip6 kaskad6``: "chains6" {gw_tun6|gw_post6: {"hook", "n",
    "snat": [the addresses of its SNAT]}}, "sets6" {name: set|map} and "set_info6" {name: the object} of the table."""
    if not isinstance(it, dict):
        return
    ch = it.get("chain")
    if isinstance(ch, dict) and ch.get("name") in (CHAIN_TUN, CHAIN_POST, "gw_prio6"):
        out["chains6"].setdefault(ch["name"], {"n": 0})["hook"] = (ch.get("type"), ch.get("hook"), ch.get("prio"))
    r = it.get("rule")
    if isinstance(r, dict) and r.get("chain") in (CHAIN_TUN, CHAIN_POST, "gw_prio6"):
        c = out["chains6"].setdefault(r["chain"], {"n": 0, "hook": None})
        c["n"] += 1
        for e in r.get("expr") or []:
            sn = e.get("snat") if isinstance(e, dict) else None
            if isinstance(sn, dict):
                c.setdefault("snat", []).append(canon(sn.get("addr")) or repr(sn.get("addr")))
    for kind in ("set", "map"):
        s = it.get(kind)
        if isinstance(s, dict) and isinstance(s.get("name"), str):
            out["sets6"][s["name"]] = kind
            out["set_info6"][s["name"]] = s


def _live_elems(live6, name):
    info = ((live6 or {}).get("set_info6") or {}).get(name) or {}
    from . import net as gnet
    out = {}
    for x in info.get("elem") or []:
        x = gnet._unwrap(x) if not isinstance(x, list) else x
        if isinstance(x, (list, tuple)) and len(x) == 2:
            out[canon(gnet._unwrap(x[0])) or repr(x[0])] = gnet._mark_value(x[1])
        else:
            v = gnet._unwrap(x)
            out[canon(v) if canon(v) else (gnet._mark_value(v) if name == OPEN6 else repr(v))] = None
    return out


def problems6(st, live6, p):
    """The ip6 part of V6T against the plan: gw_tun6 and gw_post6 with their hooks and numbers of rules, every set,
    gw_route6, gw_live6 and gw_open6 = the plan; off — no gw_tun6/gw_post6 left (a rollback, a failed apply). [] — as it
    should be (the repair: ``net.apply_ip6`` draws the table anew)."""
    from . import net as gnet
    t = table6(st, p)
    chains = (live6 or {}).get("chains6") or {}
    if t is None:
        left = [n for n in (CHAIN_TUN, CHAIN_POST) if n in chains]
        return [tr("gw_v6.ip6.left", chains=", ".join(left))] if left else []
    probs = []
    for name, hook, rules in t["chains"]:
        ci = chains.get(name)
        hook_bad = (tuple(ci.get("hook") or ()) != gnet._hook_of(hook)) if (ci is not None and hook) else \
            bool(ci is not None and ci.get("hook") not in (None, (None, None, None)))
        if ci is None or hook_bad or ci.get("n") != len(rules):
            probs.append(tr("gw_v6.ip6.chain", chain=name, n=(ci or {}).get("n") or 0, want=len(rules)))
    p6 = plan6(st, p)
    got = (chains.get(CHAIN_POST) or {}).get("snat") or []
    if CHAIN_POST in chains and got != ([p6["out6"]] if p6["out6"] else []):        # Р-11: the address, not the number
        probs.append(tr("gw_v6.ip6.snat", got=", ".join(got) or "—", want=p6["out6"] or "—"))
    have = (live6 or {}).get("sets6") or {}
    info6 = (live6 or {}).get("set_info6") or {}
    want_p6_sets = sorted(((p6.get("prio6") or {}).get("sets") or {}).keys())
    missing = [n for n, _, _ in SETS6 if n not in have] + [n for n in want_p6_sets if n not in have]
    if RU6 in info6 and not _ru6_type_ok(info6[RU6]) and RU6 not in missing:
        missing.append(RU6)
    if missing:
        probs.append(tr("gw_v6.ip6.sets", sets=", ".join(missing)))
    for name, want in ((ROUTE6, p6["elems6"]), (LIVE6, dict((a, None) for a in p6["live6"])),
                       (OPEN6, dict((m, None) for m in p6["open6"]))):
        if name in have and _live_elems(live6, name) != want:
            probs.append(tr("gw_v6.ip6.elems", set=name))
    return probs


def verify_ip(st, live, p):
    """``net._verify_rules``: gw_aaaa of the live ip kaskad = the plan (while on)."""
    from . import net as gnet
    p6 = plan6(st, p)
    if p6 is None:
        return []
    sets = (live or {}).get("set_info") or {}
    if AAAA not in sets:
        return [tr("gw_net.verify.no_set", set=AAAA)]
    got, want = gnet.set_elems(live, AAAA), set(p6["aaaa"])
    return [tr("gw_v6.verify.aaaa", diffs=trn("gw_net.diffs", len(got ^ want)))] if got != want else []


# ── the collector: the lines of IPv6 with gw_route (``update_map``) ──────────

def post_lines(p6):
    """gw_post6 written anew — the SNAT follows ``out6`` (Р-11) in the transaction that puts 0x201 into gw_open6 or
    takes it out: never «directly» without its NAT66, never a NAT66 to an address the server lost."""
    from . import net as gnet
    T = gnet.TABLE6
    return ["flush chain %s %s" % (T, CHAIN_POST)] + ["add rule %s %s %s" % (T, CHAIN_POST, r) for r in post_rules(p6)]


def map_lines(st, p):
    """The lines of IPv6 for the transaction of gw_route (the dynamic sets of ip6 kaskad6, gw_post6 and gw_aaaa):
    {"lines", "changed" (they differ from the ones written last), "open6", "out6"}; empty and unchanged while off."""
    p6 = plan6(st, p)
    if p6 is None:
        forget()
        return {"lines": [], "changed": False, "open6": [], "out6": None}
    lines = refill6(p6) + post_lines(p6) + aaaa_lines(p6)
    return {"lines": lines, "changed": lines != _LAST["lines"], "open6": list(p6["open6"]), "out6": p6["out6"]}


def run_map(runner, script, six):
    """``nft -f`` of ``script`` with the lines of IPv6 (``map_lines``) in one transaction; refused — with gw_live6 and
    gw_aaaa emptied instead (IPv6 of everyone closed, no AAAA to lure a device to it, never another mark than IPv4's),
    then the script alone (IPv4 never waits for IPv6). The lines are remembered only when they went in; a mark that
    left gw_open6 since the last write — its connections of IPv6 are forgotten (§8), and those of 0x201 when the
    address of its SNAT changed (bound to the old one by conntrack). A refusal is told once until it changes or the
    lines go in (no line per tick of the collector). -> the result of the last run."""
    lines = (six or {}).get("lines") or []
    if not lines:
        return runner.run([nft.NFT, "-f", nft.STDIN], input=script)
    from . import net as gnet
    # Replacements refer to live handles and are one-shot, not part of the cached map snapshot.
    batch = lines + (six.get("prio") or [])
    res = runner.run([nft.NFT, "-f", nft.STDIN], input=script + "\n".join(batch) + "\n")
    if res.ok:
        was, was_out = _LAST["open6"], _LAST["out6"]
        _LAST["lines"], _LAST["open6"], _LAST["out6"], _LAST["err"] = list(lines), list(six["open6"]), six.get("out6"), \
            None
        gone = set(was or ()) - set(six["open6"])
        if was_out and six.get("out6") != was_out:
            gone.add(exits.MARK_DIRECT)
        gone = sorted(gone)
        if gone and runner.which("conntrack"):
            for m in gone:
                _ct(runner, ["-D", "-f", "ipv6", "--mark", "0x%x/0xff00ffff" % (CT_KASKAD | m)])
        return res
    _LAST["lines"] = None
    err = (res.err or res.out or "").strip()[:200]
    if err != _LAST["err"]:
        _LAST["err"] = err
        util.log_action("GW: IPv6: %s" % err)
    res = runner.run([nft.NFT, "-f", nft.STDIN], input=script + "flush set %s %s\nflush set %s %s\n"
                     % (gnet.TABLE6, LIVE6, nft.TABLE, AAAA))
    if res.ok or not script.strip():
        return res
    return runner.run([nft.NFT, "-f", nft.STDIN], input=script)


def forget():
    _LAST["lines"] = _LAST["open6"] = _LAST["out6"] = _LAST["err"] = None


def live_state(st, live, ctx):
    """What ``ip6 kaskad6`` holds when ``gw_aaaa`` is already in ``ip kaskad`` or V6T is on (read once per apply via
    ``ctx``): used both to tear down V6T when off and to migrate ``gw_ru6`` when on."""
    if (not on(st) and AAAA not in ((live or {}).get("set_info") or {})) or not isinstance(ctx, dict):
        return None
    from . import net as gnet
    if "ip6_live" not in ctx:
        r = ctx.get("runner")
        ctx["ip6_live"] = gnet.read_ip6(r) if r is not None else None
    return ctx["ip6_live"]


# ── conntrack (С-2) ─────────────────────────────────────────────────────────

def _saved():
    """The saved state (state.json), read again only when the file changed — for the conntrack twins called
    without ``st``. None — not read."""
    p = paths.state()
    try:
        s = os.stat(p)
    except OSError:
        return None
    key = (p, s.st_mtime_ns, s.st_size)
    if key not in _SAVED:
        from .. import state
        try:
            got = state.load()
        except Exception:                               # noqa: BLE001 — not read: no twin (IPv6 off is the default)
            got = None
        _SAVED.clear()
        _SAVED[key] = got
    return _SAVED[key]


def _ct(runner, argv, timeout=30):
    res = runner.run(["conntrack"] + argv, timeout=timeout)
    got = re.search(r"(\d+) flow entr", (res.err or "") + (res.out or ""))
    return int(got.group(1)) if got else 0


def ct_marks(runner, marks, st=None):
    """The twin of ``net.flush_marks``: ``conntrack -D -f ipv6 --mark …`` while IPv6 is on."""
    st = _saved() if st is None else st
    if not marks or st is None or not on(st):
        return 0
    return sum(_ct(runner, ["-D", "-f", "ipv6", "--mark", "0x%x/0xff00ffff" % (CT_KASKAD | int(m))])
               for m in sorted(set(int(x) for x in marks)))


def v6_of(st, ips4):
    """The IPv6 of the addresses of IPv4 of devices (derived, the protocol carrying IPv6; IKEv2 — its leases)."""
    ks = kinds_on(st)
    pfx = prefix(st)
    ike = {}
    for a, ip4 in _ike6(st, ks):
        ike.setdefault(ip4, []).append(a)
    out = []
    for ip4 in ips4 or ():
        try:
            ipaddress.IPv4Address(str(ip4))
        except ValueError:
            continue
        if DERIVED.get(addr.pool_of_ip(st, ip4)) in ks:
            a = addr6(st, ip4, pfx)
            if a:
                out.append(a)
        out += ike.get(str(ip4), [])
    return _sort6(set(out))


def ct_devices(runner, addrs, mark, st=None, budget_s=None):
    """The twin of ``net.flush_devices``: the /128 of those devices, ``-f ipv6``, while IPv6 is on."""
    st = _saved() if st is None else st
    if not addrs or not isinstance(mark, int) or st is None or not on(st):
        return 0
    deadline = None if budget_s is None else (time.monotonic() + max(0.2, float(budget_s)))
    dropped = 0
    for a in v6_of(st, addrs):
        if deadline is not None:
            rem = deadline - time.monotonic()
            if rem <= 0.05:
                break
            per = min(5.0, max(0.2, rem))
        else:
            per = 30
        dropped += _ct(
            runner,
            ["-D", "-f", "ipv6", "-s", a, "--mark", "0x%x/0xff00ffff" % (CT_KASKAD | mark)],
            timeout=per,
        )
    return dropped


def ct_base(runner, st):
    """The twin of ``net.flush_conntrack``: ``conntrack -D -f ipv6 -s P::/48`` while IPv6 is on."""
    if not on(st):
        return 0
    return _ct(runner, ["-D", "-f", "ipv6", "-s", prefix(st)])


_CT_SRC = re.compile(r"\bsrc=(\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3})\b")


def _flows(runner, proto, port):
    """The IPv4 sources of the flows to the dnsmasq on ``port`` (the queries go by IPv4 only, Р-9)."""
    res = runner.run(["conntrack", "-L", "-p", proto, "--reply-port-src", str(port)], timeout=10)
    out = set()
    for ln in (res.out or "").splitlines():
        m = _CT_SRC.search(ln)
        if m:
            out.add(m.group(1))
    return out


def flush_dns6(runner, st, elems, split=None):
    """``net.flush_direct_dns`` while IPv6 is on (С-2): (1) flows to kaskad-gw-dnsdirect6 (5384) of a source whose mark
    is not 0x201 now; (2) a source out of gw_aaaa — its flows to 5374 and 5384; in it — its flows to 5354 and 5364 (the
    dnsmasq of its answer changed). gw_aaaa — as the live table has it; (2) only while the DNAT of gw_aaaa runs
    (``dns6``: without it a device of gw_aaaa asks 5354/5364 as before). 3.3.7.25: ``split`` (``net.ru_split``, only
    while kaskad-gw-dnsru is there) — the flows to kaskad-gw-dnsru6 (5395) of a source no more «Россия напрямую» or out
    of gw_aaaa, and those to kaskad-gw-dnsru (5394) of a source in gw_aaaa, go too. -> deleted entries."""
    if not on(st) or not runner.which("conntrack"):
        return 0
    from . import dns as dnsd, peek
    from . import net as gnet
    b = addr.base(st)
    live = None
    if conf(st)["dns6"]:
        try:
            live = peek.read(runner, sets=(AAAA,), counters=False)
        except Exception:                               # noqa: BLE001 — not read: only the pass by the mark
            live = None
    aaaa = gnet.set_elems(live, AAAA) if live and AAAA in (live.get("set_info") or {}) else None
    n = 0
    for proto in ("udp", "tcp"):
        stale = {}
        for port in (DNS6_PORT, DNS6_PORT_DIRECT, dnsd.PORT, dnsd.PORT_DIRECT) + \
                ((DNS6_PORT_RU, dnsd.PORT_RU) if split is not None else ()):
            if aaaa is None and port not in (DNS6_PORT_DIRECT, DNS6_PORT_RU):
                continue
            for a in _flows(runner, proto, port):
                try:
                    if ipaddress.IPv4Address(a) not in b:
                        continue
                except ValueError:
                    continue
                inside = aaaa is not None and a in aaaa
                if (port == DNS6_PORT_DIRECT and (elems or {}).get(a) != exits.MARK_DIRECT) or \
                        (port == DNS6_PORT_RU and not split(a)) or \
                        (aaaa is not None and port in (DNS6_PORT, DNS6_PORT_DIRECT, DNS6_PORT_RU) and not inside) or \
                        (port in (dnsd.PORT, dnsd.PORT_DIRECT, dnsd.PORT_RU) and inside):
                    stale.setdefault(port, set()).add(a)
        for port in sorted(stale):
            for a in sorted(stale[port]):
                n += _ct(runner, ["-D", "-s", a, "-p", proto, "--reply-port-src", str(port)])
    return n



# ── V5: the switch (§9, §10), «Что изменится», the view of GET ───────────────
#
# ``switch`` — one function for the panel, the CLI and MCP, under the lock of the state. The switch-on goes step by
# step (§9): «sys» — the record of the system values, RA, the kill switch, the rules, forwarding (``v6route.ensure``,
# raising), «nft» — the table, «inbounds» — the protocols, «xray» — the twins (a hot plan), «dns» — the two dnsmasq
# with AAAA, ``is-active``, then ``dns6`` and the table again (the DNAT of gw_aaaa). A step that fails: the steps done
# (the failed one with them) are undone in the reverse order with the state of before, that state stays on the disk,
# the answer says the step and why — nothing is left half on (the state is saved only after the last step). The
# switch-off goes the reverse way (the DNAT of gw_aaaa first: no query goes to a dnsmasq that is gone) and is never
# undone: «off» is the safe side (a cut is better than a leak) — its state is saved first, a step that fails is said
# and the watchdog finishes it (``v6route.check`` «gw_ip6_left», ``dns.check``).

STEPS = ("sys", "nft", "inbounds", "xray", "dns")
WG_FAMILY = ("wg", "awg1", "awg2", "awg3")         # the address of IPv6 is in the file: a soft mark when it has none
LIVE_KINDS = WG_FAMILY + ("ikev2",)                 # IPv6 comes and goes live, nobody is cut (Р-8)
RELOAD_KINDS = ("ocserv",)                          # a reload: the sessions stay
PREFIX_TRIES = 8                                    # «Новая случайная»: another one if this one is taken


class StepFailed(KaskadError):
    """A step of the switch-on failed and the steps done were undone: ``step`` (STEPS), ``undo`` — what the undo could
    not do ([] — all undone; the watchdog finishes the rest). ``was`` — the prefix when IPv6 was on before (a new
    prefix or other exclusions refused): it works as before, with that prefix (REV-3317-V6T-V5 З-1); an undo not done
    — never «всё возвращено». The code ERROR (failed, the state of before restored); the panel — 409 ``v6_step``
    (``key``/``status`` as ``policy_ops.Refused``; ``data.on`` — IPv6 of the devices on, as before)."""

    key, status = "v6_step", 409

    def __init__(self, step, err, undo=None, was=None):
        self.step, self.err, self.undo, self.was = step, str(err), list(undo or []), was
        kw = {"step": tr("gw_v6.step." + step), "err": self.err}
        if was and self.undo:
            text = tr("gw_v6.err.change_part", prefix=was, **kw)
        elif was:
            text = tr("gw_v6.err.change", prefix=was, **kw)
        elif self.undo:
            text = tr("gw_v6.err.step_part", **kw)
        else:
            text = tr("gw_v6.err.step", **kw)
        if self.undo:
            text += " " + tr("gw_v6.err.undo", what="; ".join(self.undo))
        KaskadError.__init__(self, text, code=1, data={"reason": "v6_step", "step": step, "undo": self.undo,
                                                       "on": bool(was)})


class _Fail(Exception):
    def __init__(self, step, err):
        Exception.__init__(self, str(err))
        self.step, self.err = step, str(err)


def ver(st):
    """``ver`` of «IPv6 для устройств» (``PUT /api/gw/v6``): the record ``gateway.v6`` as it is in the state."""
    from .policy_ops import ver_of
    return ver_of({"v6": rec(st)})


def new_prefix(rand=None):
    """A ULA /48 of RFC 4193: fd and 40 random bits of the global ID."""
    b = (rand or os.urandom)(5)
    return str(ipaddress.IPv6Network(((0xfd << 40 | int.from_bytes(b, "big")) << 80, PREFIX_LEN)))


def _refused(key, text, status=409, data=None):
    from .policy_ops import Refused
    from ..errors import CONFLICT
    return Refused(text, key, status, CONFLICT if status == 409 else USAGE, dict(data or {}, reason=key))


def off_list(value):
    """``off`` of a write: a list of the protocols of KINDS (anything else — 400 ``field``)."""
    from .policy_ops import bad_field
    if not isinstance(value, list) or len(value) > len(KINDS) or not all(isinstance(k, str) and k in KINDS
                                                                          for k in value):
        raise bad_field("off")
    return sorted(set(value))


def _prefix_for(runner, st, value, turning_on):
    """The prefix of the write: ``keep``/None — the one now; ``new`` — a fresh one no network of the node overlaps;
    else one of a person (``check_prefix``: /48 inside fd00::/8, not taken). The one now when IPv6 goes on — checked
    for an overlap too (a Docker or a VPN may have come since)."""
    c = conf(st)
    if value in (None, "keep"):
        p = c["prefix"]
        if turning_on:
            why = taken(runner, p)
            if why:
                raise _refused("prefix_taken", tr("gw_v6.prefix_taken", net=p, who="; ".join(why[:3])))
        return p
    if value == "new":
        nets = node_networks6(runner)
        for _ in range(PREFIX_TRIES):
            p = new_prefix()
            if p != c["prefix"] and not taken(runner, p, nets):
                return p
        raise _refused("prefix_taken", tr("gw_v6.prefix_taken", net=p, who="—"))
    if not isinstance(value, str) or len(value) > 64:
        from .policy_ops import bad_field
        raise bad_field("prefix")
    try:
        p = parse_prefix(value)
    except KaskadError as e:
        raise _refused("prefix_bad", str(e), 400)
    why = taken(runner, p)
    if why:
        raise _refused("prefix_taken", tr("gw_v6.prefix_taken", net=p, who="; ".join(why[:3])))
    return p


def _record(st, runner, on_, pfx, off, now=None):
    """The record ``gateway.v6`` the write makes: the fields of now (``conf``: a broken record — what reads of it),
    ``on``/``prefix``/``off`` of the write, ``sticky`` as it is (Р-14), ``mid`` of this server when on (Зм-9), ``dns6``
    false (the step «dns» sets it once both run), ``at``. A write without ``on`` never switches IPv6 on: a record of
    another server (``restored``) or a broken one (``bad``) is not on here, so a new prefix or exceptions alone write
    it off (REV-3317-V6T-V6 С-1) — on again is only an explicit ``on``."""
    c = conf(st)
    want = (c["on"] and why_off(st) not in ("restored", "bad")) if on_ is None else on_
    r = {"on": bool(want), "prefix": _prefix_for(runner, st, pfx, bool(want))}
    off_ = c["off"] if off is None else off
    if off_:
        r["off"] = list(off_)
    if c["sticky"]:
        r["sticky"] = list(c["sticky"])
    mid = mid_here() if want else c["mid"]
    if mid:
        r["mid"] = mid
    r["dns6"] = False
    r["at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() if now is None else now))
    return r


def _with(st, r):
    import copy
    out = copy.deepcopy(st)
    out.setdefault("gateway", {})[KEY] = r
    return out


def _same(st, new):
    """The write changes nothing: the same switch, prefix, exceptions and ``sticky`` as read now (no record and «off»
    of the prefix of now are the same), IPv6 working (or not) as it would after, and — on — both dnsmasq of AAAA led
    to (``dns6``). A record of another server (``restored``) is never the same: on again is the whole way."""
    a, b = conf(st), conf(new)
    keys = ("on", "prefix", "off", "sticky", "bad")
    return all(a[k] == b[k] for k in keys) and on(st) == on(new) and (not on(st) or a["dns6"])


def _preflight(st, new, runner):
    """What stands in the way of IPv6 on (§9, §10): the gateway off, ``why_off`` of the record it would have (the
    kernel, disable_ipv6, ``lo``, no machine-id), the tables 199/200 of IPv6, an interface sysctl cannot name
    (``v6route.preflight``), nft without the constructs of IPv6 (``probe6``), a port of a twin of xray held on [::1]
    (REV-3317-V6T-V4 З-1: xray would not start, IPv4 of everyone with it). A refusal 409 with the reason."""
    from . import v6route, xray
    if not model.enabled(st) or st.get("engine") != "nft":
        raise _refused("gw_off", tr("gw_v6.err.gw_off"))
    why = why_off(new)
    if why is not None:
        raise _refused(why, reason(why), data={"why": why})
    busy = v6route.preflight(runner)
    if busy:
        raise _refused("busy", tr("gw_v6.err.busy", what="; ".join(busy)), data={"busy": busy})
    ok, err = probe6(runner)
    if not ok:
        raise _refused("nft", tr("gw_v6.err.nft", err=(err or "").strip()[:300]))
    held = xray.port_conflicts(runner, new)
    if held:
        raise _refused("port", tr("gw_v6.err.busy", what="; ".join(held)), data={"busy": held})


def _confirm(ch, yes, hint):
    """A restart (OpenVPN at the first switch-on) without ``yes`` — 409 ``need: "confirm"`` with the list."""
    from ..errors import ConflictError
    from . import registry
    items = [tr("gw_v6.chg.restart", what=registry.title(k)) for k in ch.get("restart") or []]
    if items and not yes:
        raise ConflictError(tr("gw_v6.err.confirm", what="; ".join(items), how=hint),
                            data={"reason": "confirm", "need": "confirm", "consequences": items})
    return items


# ── the view: the exits, the devices, «Что изменится» ─────────────────────

def _exit_why(m, by_mark, recs):
    if m == exits.MARK_DIRECT:
        return "node_no_v6"
    if exits.VLESS_MARK_BASE <= m < exits.VLESS_MARK_BASE + 0x100:
        r = recs.get(by_mark.get(m))
        return "exit_no_v6" if isinstance(r, dict) and r.get("v6") is False else "exit_unknown"
    if exits.AWG_MARK_BASE <= m < exits.MARK_XRAY:
        return "leg"
    if m == exits.MARK_BLOCK:
        return "block"
    return "spread"


def exits6(st, runner=None, now=None):
    """[{id, name, v6: True|False|None, addr6?, loc?, at?, err?}] of the xray exits of the pool: True — the probe of
    IPv6 within 2 h said yes, False — it said no, None — not checked yet (or the answer is old)."""
    pool_exits, _ = exits.current(st, runner)
    recs = load_exits6()
    out = []
    for e in exits.xray_exits(st, pool_exits):
        r = recs.get(e["id"]) or {}
        v6 = True if exit_open(r, now) else False if r.get("v6") is False else None
        row = {"id": e["id"], "name": exits.label(st, e), "v6": v6}
        for k in ("addr6", "loc", "at", "err"):
            if isinstance(r.get(k), str):
                row[k] = r[k]
        out.append(row)
    return out


def devices6(st, runner=None, now=None):
    """{"open", "closed", "why": {code: n}} of the active devices with a protocol of a network (§9 ``devices``,
    ``closed``) while IPv6 is on: open — one of their addresses has a path with IPv6 (the rule of gw_aaaa: the main
    path, «Россия напрямую» or the Russian group, Зм-11); closed — the reason of the protocol (``ppp``, ``kind_off``,
    ``mtu``) or of the path of the first address (``exit_unknown``, ``exit_no_v6``, ``node_no_v6``, ``leg``,
    ``spread``, ``block``). A device of IKEv2 without a lease now is not counted. Off — nothing."""
    out = {"open": 0, "closed": 0, "why": {}}
    if not on(st):
        return out
    from . import hooks
    from . import net as gnet
    p = gnet.plan(st, runner, ports=False)
    p6 = plan6(st, p, runner, now)
    if p6 is None:
        return out
    marks = dict(gnet._check_elements(st, p.get("elems") or {}))
    reach = set(p6.get("reach") or ())
    by_mark = _xray_marks(st, runner, p6["vless"])
    recs = load_exits6()
    enabled = set(model.enabled_kinds(st))
    c = conf(st)
    leases = {}
    if "ikev2" in enabled:
        for ip4, d in hooks.leases_for(st):
            leases.setdefault((d or {}).get("id"), []).append(ip4)
    for d in model.devices(st):
        if not model.device_active(st, d):
            continue
        ks = [k for k in d.get("access") or [] if k in enabled and (k in KINDS or k in PPP_KINDS)]
        if not ks:
            continue
        ips = sorted(set(model.device_ips(d)) | set(leases.get(d.get("id")) or ()),
                     key=lambda x: int(ipaddress.IPv4Address(x)))
        six = [ip for ip in ips if p6["m46"].get(ip)]
        if any(ip in reach for ip in six):
            out["open"] += 1
            continue
        if six:
            why = _exit_why(marks.get(six[0]), by_mark, recs)
        else:
            why = next((kind_why(st, k, c) for k in ks if kind_why(st, k, c)), None)
            if why is None:
                continue
        out["closed"] += 1
        out["why"][why] = out["why"].get(why, 0) + 1
    return out


def cap_view(st):
    """The capture of V0 (§7.1): OpenConnect and IKEv2 take the device's own IPv6 into the tunnel; ``why`` cap_off —
    the server has no IPv6 (the device's own IPv6 may go past it)."""
    enabled = model.enabled_kinds(st)
    ok = v6cap.on()
    out = {"oc": ok and "ocserv" in enabled, "ikev2": ok and "ikev2" in enabled}
    if not ok:
        out["why"] = "cap_off"
    return out


def ovpn6(st):
    """[{id, name}] of the devices whose .ovpn has IPv6 (issued without ``block-ipv6``, ``issued.json``): after a
    rollback of the version they get a .ovpn again (§10.2, С-1)."""
    from . import issued
    doc = issued.load()
    out = []
    for d in model.devices(st):
        if ((doc.get(d.get("id")) or {}).get("openvpn") or {}).get("v6"):
            out.append({"id": d["id"], "name": d.get("name") or d["id"]})
    return out


def view(st, runner=None, now=None):
    """GET /api/gw/v6 (§9): {on, want, why?, prefix, off, sticky, avail {ok, why?}, direct {ok, addr6?, why?}, kinds
    {kind: {on, net6, why?}}, exits [...], closed {code: n}, devices {open, closed}, cap {oc, ikev2, why?}, ovpn6
    [{id, name}], ver}. ``on`` — IPv6 of the devices works now; ``want`` — it is switched on in the record; ``why`` —
    why not while it is (``restored``, ``bad``, ``kernel_off``, ``sys_off``, ``lo_off``, ``no_mid``)."""
    c = conf(st)
    why = why_off(st)
    a = avail()
    if a["ok"] and mid_here() is None:
        a = {"ok": False, "why": "no_mid"}
    o6 = out6()
    try:
        d6 = devices6(st, runner, now)
    except (KaskadError, OSError, ValueError, KeyError, TypeError) as e:     # the page opens, the numbers wait
        util.log_action("GW v6: devices: %s" % util.redact(e))
        d6 = {"open": 0, "closed": 0, "why": {}}
    out = {"on": why is None, "want": c["on"], "prefix": c["prefix"], "off": c["off"], "sticky": c["sticky"],
           "avail": a, "direct": {"ok": True, "addr6": o6} if o6 else {"ok": False, "why": "node_no_v6"},
           "kinds": kinds(st), "exits": exits6(st, runner, now), "closed": d6["why"],
           "devices": {"open": d6["open"], "closed": d6["closed"]}, "cap": cap_view(st), "ovpn6": ovpn6(st),
           "ver": ver(st)}
    if why not in (None, "off"):
        out["why"] = why
    return out


def changes(st, new, runner=None, now=None):
    """«Что изменится» (§9, Р-8) of a write from ``st`` to ``new``: {"on": [before, after], "prefix": [before, after],
    "restart": [kind] (OpenVPN when server-ipv6 comes, goes or moves — its devices reconnect), "reload": [kind]
    (ocserv: the sessions stay), "live": [kind] (WireGuard, AmneziaWG, IKEv2: nobody is cut), "soft": {kind: n} (the
    devices whose file has no IPv6 of the prefix after: «выдать заново для IPv6», a soft mark), "dns": "start" |
    "stop" | None (two dnsmasq, 5374 and 5384), "xray": "hot" | None (the twins without a restart), "probe": bool (the
    probe of IPv6 of the exits at once, then every 30 min), "devices": {open, closed}, "closed": {code: n} (after)}."""
    from . import issued, registry
    b, a = on(st), on(new)
    kb, ka = set(kinds_on(st)), set(kinds_on(new))
    pb, pa = prefix(st), prefix(new)
    enabled = model.enabled_kinds(new)
    moved = set(k for k in enabled if k in KINDS and ((k in kb) != (k in ka) or (k in ka and pb != pa)))
    restart, reload_, live = [], [], []
    ovpn = registry.get("openvpn") if "openvpn" in enabled else None
    if ovpn is not None and hasattr(ovpn, "v6_server") and ovpn.v6_server(st) != ovpn.v6_server(new):
        restart.append("openvpn")
    for k in sorted(moved):
        if k in RELOAD_KINDS:
            reload_.append(k)
        elif k in LIVE_KINDS:
            live.append(k)
    soft = {}
    doc = issued.load()
    for k in sorted(moved & ka):
        if k in WG_FAMILY or k == "openvpn":
            ids = sorted(d["id"] for d in model.devices_for(new, k))
            n = len(issued.without6(k, ids, pfx=pa if k in WG_FAMILY else None, doc=doc))
            if n:
                soft[k] = n
    d6 = devices6(new, runner, now) if a else {"open": 0, "closed": 0, "why": {}}
    return {"on": [b, a], "prefix": [pb, pa], "restart": restart, "reload": reload_, "live": live, "soft": soft,
            "dns": "start" if a and not b else "stop" if b and not a else None, "xray": "hot" if a != b else None,
            "probe": a and not b, "devices": {"open": d6["open"], "closed": d6["closed"]}, "closed": d6["why"]}


# ── the steps ─────────────────────────────────────────────────────────────

def _steps(runner, st, sec, up, names, prev=None, done=None, errors=None, warns=None):
    """The steps ``names`` bringing the system to ``st``, in the order of the switch-on (``up``) or the reverse; each
    goes into ``done`` before it runs (a step cut half way is undone too). ``errors`` None — the first failure raises
    _Fail; a list — every failure goes there and the rest still run (the undo, the switch-off). ``prev`` — the state
    the system has now (the switch-off: the DNAT of gw_aaaa goes by it before the dnsmasq it leads to)."""
    import copy
    from .. import nft as knft
    from . import dns, ops, v6route, xray
    box = {}

    def pool():
        if "pool" not in box:
            box["pool"] = exits.pool(runner, roles=exits.ROLES)
        return box["pool"]

    def s_sys():
        v6route.ensure(runner, st, raising=True)

    def s_nft():
        knft.apply(st, runner)

    def s_inbounds():
        res = {"warnings": []}
        ops._apply_adapters(st, sec, runner, res)            # every installed protocol, as ``gw apply`` (ops._apply)
        sec.save(keep_deleted=True)
        bad = sorted(k for k, v in (res.get("inbounds") or {}).items() if v == "error" and k in KINDS)
        if bad:                                              # a protocol of IPv6 failed; another one — its warning
            from . import registry
            raise KaskadError("; ".join(w for w in res["warnings"] if any(registry.title(k) in w for k in bad))
                              or ", ".join(registry.titles(bad)))
        if warns is not None:
            warns.extend(res["warnings"])

    def s_xray():
        res, _ = xray.apply_now(st, sec, runner, pool(), lock_wait=60)
        if isinstance(res, dict) and res.get("error"):
            raise KaskadError(str(res["error"]))

    def s_dns():
        from . import net as gnet
        pe = pool()
        if not up and prev is not None and on(prev) and conf(prev)["dns6"]:
            mid = copy.deepcopy(prev)                       # the DNAT of gw_aaaa away while both still run
            rec(mid)["dns6"] = False
            knft.apply(mid, runner)
        dec = exits.decision(st, pool_exits=pe)
        res = dns.apply(st, runner, via_pool=xray.dns_via_pool(st, pe),
                        direct=exits.direct_needed(st, (dec or {}).get("policy")))
        if not on(st):
            try:
                gnet.sync_dnsru_gate(runner, st, res)
            except KaskadError:
                pass
            return
        err = (res.get("aaaa") or {}).get("error")
        if err:
            raise KaskadError(err)
        if not dns.active6(runner):
            raise KaskadError(tr("gw_v6.err.dns6"))
        rec(st)["dns6"] = True                              # Зм-8: only now the DNAT of gw_aaaa
        knft.apply(st, runner)
        try:
            gnet.sync_dnsru_gate(runner, st, res)
        except KaskadError:
            pass

    fns = {"sys": s_sys, "nft": s_nft, "inbounds": s_inbounds, "xray": s_xray, "dns": s_dns}
    for name in (STEPS if up else tuple(reversed(STEPS))):
        if name not in names:
            continue
        if done is not None:
            done.append(name)
        try:
            fns[name]()
        except Exception as e:                              # noqa: BLE001 — a bug is a failed step too: undone
            if not isinstance(e, KaskadError):
                util.log_action("GW v6: %s: %r" % (name, e))
            if errors is None:
                raise _Fail(name, e)
            errors.append((name, str(e)))


def switch(runner, on_=None, prefix=None, off=None, want_ver=None, dry=False, yes=False, panel=False, now=None):
    """«IPv6 для устройств» (§9): ``on_`` True/False/None (as it is; a record of another server or a broken one —
    off, never on: ``_record``), ``prefix`` "keep" | "new" | "fd…/48", ``off``
    [kind] (None — as it is). ``want_ver`` — ``ver`` of GET (another — 409 ``object_changed``; None — the CLI and MCP).
    ``dry`` — {"ok", "dry", "ver", "changes", "confirm"}, nothing written. A restart without ``yes`` — 409 ``need:
    "confirm"``. The switch-on refused by ``_preflight`` — 409 with the reason; a step failed — StepFailed (the state
    of before, everything undone). -> {"ok", "on", "prefix", "changed", "changes", "warnings", "text", "ver"}."""
    import contextlib
    from .. import secrets, state
    from . import sys as gsys
    from .policy_ops import bad_field, check_ver
    if on_ is not None and not isinstance(on_, bool):
        raise bad_field("on")
    off_ = None if off is None else off_list(off)
    hint = tr("gw_mip.confirm.panel") if panel else tr("gw_mip.confirm.cli", cmd="kaskadctl gw v6 off --yes")
    with state.locked(), (contextlib.nullcontext() if dry else gsys.hold()):
        st = state.load()
        if not dry:
            check_ver(ver(st), want_ver)
        new = _with(st, _record(st, runner, on_, prefix, off_, now))
        up = rec(new)["on"]
        if up:
            _preflight(st, new, runner)
        ch = changes(st, new, runner, now)
        if dry:
            return {"ok": True, "dry": True, "ver": ver(st), "changes": ch, "confirm": _confirm(ch, True, hint)}
        if _same(st, new):
            return {"ok": True, "on": on(st), "prefix": prefix_of(st), "changed": False, "changes": ch,
                    "warnings": [], "text": tr("gw_v6.done.same"), "ver": ver(st)}
        warns = _confirm(ch, yes, hint)
        sec = secrets.load()
        work = _with(new, rec(new))
        from . import v6sys
        if not (model.enabled(st) and st.get("engine") == "nft") or (not up and not on(st) and not v6sys.recorded()):
            state.save(work)                                # the gateway off, or nothing of IPv6 on: the record only
        elif up:
            done = []
            try:
                _steps(runner, work, sec, True, STEPS, done=done, warns=warns)
            except _Fail as f:
                undo = []
                import copy
                _steps(runner, copy.deepcopy(st), sec, on(st), done, prev=work, errors=undo)
                sec.save()
                was = prefix_of(st) if on(st) else None     # З-1: a change refused — IPv6 stays on as it was
                err = util.redact(f.err)
                left = ["%s: %s" % (tr("gw_v6.step." + n), util.redact(e)) for n, e in undo]
                if undo:
                    util.log_tr("gw_v6.log.failed_part", step=f.step, err=err,
                                what="; ".join("%s: %s" % (n, util.redact(e)) for n, e in undo))
                elif was:
                    util.log_tr("gw_v6.log.failed_change", step=f.step, err=err, prefix=was)
                else:
                    util.log_tr("gw_v6.log.failed", step=f.step, err=err)
                raise StepFailed(f.step, err, left, was=was)
            state.save(work)                                # dns6 and ``sticky`` as the steps wrote them
            sec.save()
            _after_on(runner, work)
        else:
            state.save(work)                                # off first: what a step leaves the watchdog finishes
            errs = []
            _steps(runner, work, sec, False, STEPS, prev=st, errors=errs)
            sec.save()
            if util.json_text(work) != util.json_text(state.load()):
                state.save(work)
            warns += [tr("gw_v6.warn.off_step", step=tr("gw_v6.step." + n), err=e) for n, e in errs]
        util.log_tr("gw_v6.log.on" if on(work) else "gw_v6.log.off", prefix=prefix_of(work))
    return {"ok": True, "on": on(work), "prefix": prefix_of(work), "changed": True, "changes": ch, "warnings": warns,
            "text": tr("gw_v6.done.on", prefix=prefix_of(work)) if on(work) else tr("gw_v6.done.off"),
            "ver": ver(work)}


def prefix_of(st):
    return conf(st)["prefix"]


def _after_on(runner, st):
    """Not to wait for the timers: «Россия напрямую» by IPv6 loaded now (``ensure_ru6``), the first probe of IPv6 of
    the exits now (until it answers gw_open6 has no exit — closed, no leak). A failure — the journal only."""
    try:
        from ..rules import apply as rules_apply
        rules_apply.ensure_ru6(runner, st)
    except Exception as e:                                  # noqa: BLE001
        util.log_action("GW v6: ru6: %s" % util.redact(e))
    try:
        from .probe import unit as probe_unit
        probe_unit.kick(runner)
    except Exception as e:                                  # noqa: BLE001
        util.log_action("GW v6: probe: %s" % util.redact(e))
