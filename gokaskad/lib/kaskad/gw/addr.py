"""Addresses of the gateway (docs/k3/SPEC-wave2-gateway.md §1.5).

The base is ``10.77.0.0/16``; if it overlaps routes or addresses of the node, the first free one of
``10.78.0.0/16``, ``10.79.0.0/16``, ``172.27.0.0/16`` (``choose_base``; the choice is kept in
``st["gateway"]["net"]["base"]``). Subnets are fixed /24 offsets inside the base::

    pool     third octet   inbound kinds               interface
    wg       1             wg                          kgw-wg
    awg1-3   2, 3, 4       awg1, awg2, awg3            kgw-awg1..3
    ppp      5             l2tp, pptp, sstp (one pool) ppp* (accel-ppp)
    ikev2    8             ikev2 (dynamic, strongSwan) xfrm, no interface
    ovpn_u   9             openvpn (udp)               kgw-ovpn-u
    ovpn_t   10            openvpn (tcp)               kgw-ovpn-t
    ocserv   11            ocserv                      kgw-oc*

``.1`` of every subnet is the node, the DNS of the gateway is ``.0.1`` (on the dummy ``kgw0``). A device
gets ``.10`` and up once per pool and keeps it: ``device["ips"][pool]`` (spec §2 example: ``"ppp"``,
``"ovpn_u"``). IKEv2 addresses come from strongSwan's pool and reach gw_route through ``gw hook``.

Adapters (work package 5) call ``subnet(kind)`` without the state and ``allocate(st, device, kind)`` with
a pool key (wg, awg1-3, ovpn_u, ovpn_t, ocserv) and get the address string. Without ``st`` the base is
the one of the state being applied (``using(st)`` — the core wraps every adapter call in it), else the
saved state.json.

3.3.7.18 Г (SPEC-R1 F5, «сеть протокола»): a pool may have its own /24 — ``gateway.net.pools = {pool: "10.77.142.0/24"}``,
an absolute CIDR, only for the pools that are not at their octet above (no field — the table above, the state of every
version before). Its own /24 is always INSIDE the base: the kill switch (ip rules ``from <base>``), ``gw_nets``, the
client-ip-range of accel-ppp and the DNS .0.1 stay as they are — nothing of nft or routing knows a pool. Read softly
(``pool_nets``): a /24 outside the base, the /24 of the DNS (.0.x) or one overlapping another pool is not taken — the
pool keeps its octet and ``rejected_pools`` names it. A /24 of a pool with no own one (its octet) is never given to
another pool. A NEW inbound gets a random free /24 (``pick_pool``, the generator ``POOL_RNG`` — tests replace it); the
environment ``KASKAD_POOL_PICK=standard`` keeps the octets (the old layout: the tests of before, a stand that wants it).
"""

import contextlib
import ipaddress
import os
import random

from .. import paths
from ..errors import KaskadError, StateError
from ..i18n import tr

DEFAULT_BASE = "10.77.0.0/16"
BASE_CANDIDATES = ("10.77.0.0/16", "10.78.0.0/16", "10.79.0.0/16", "172.27.0.0/16")
POOL_OCTET = {"wg": 1, "awg1": 2, "awg2": 3, "awg3": 4, "ppp": 5, "ikev2": 8, "ovpn_u": 9, "ovpn_t": 10,
              "ocserv": 11}
DYNAMIC_POOLS = ("ikev2",)
KIND_POOLS = {"wg": ("wg",), "awg1": ("awg1",), "awg2": ("awg2",), "awg3": ("awg3",), "l2tp": ("ppp",),
              "pptp": ("ppp",), "sstp": ("ppp",), "ikev2": (), "openvpn": ("ovpn_u", "ovpn_t"),
              "ocserv": ("ocserv",), "socks5": (), "vless": (), "hy2": ()}
KIND_SUBNET = {"wg": "wg", "awg1": "awg1", "awg2": "awg2", "awg3": "awg3", "l2tp": "ppp", "pptp": "ppp",
               "sstp": "ppp", "ikev2": "ikev2", "openvpn": "ovpn_u", "ocserv": "ocserv"}
FIRST_HOST = 10
LAST_HOST = 254
# interfaces (prefixes) of the gateway and the egress legs: their routes are ours, not overlaps
OWN_IFACES = ("kgw", "kawg", "ppp", "vpns")    # kgw-* inbounds (ocserv: kgw-oc*), kawgN legs, accel-ppp
OWN_TABLES = ("199", "200", "220")  # kill switch, TPROXY table, strongSwan's table

_CURRENT = []                       # states being applied (innermost last)
_SAVED = {}                         # (mtime, size) -> {"base", "pools"} of state.json
_NETS = {}                          # (base, raw pools) -> (the nets of every pool, the own /24 not taken)
POOL_RNG = random.SystemRandom()    # the generator of ``pick_pool`` (a test puts random.Random(seed) here)
POOL_PICK_ENV = "KASKAD_POOL_PICK"  # "standard" — a new inbound keeps the octet of its pool


@contextlib.contextmanager
def using(st):
    """``with addr.using(st):`` — calls without ``st`` (adapters) resolve the base of ``st``."""
    _CURRENT.append(st)
    try:
        yield st
    finally:
        _CURRENT.pop()


def parse_base(value):
    """A base must be a /16 inside RFC 1918 (it carries the /24 offsets above)."""
    try:
        net = ipaddress.IPv4Network(str(value or "").strip())     # strict by default
    except ValueError:
        raise StateError(tr("gw_addr.err.base_format", value=repr(value)))
    if net.prefixlen != 16 or not net.is_private:
        raise StateError(tr("gw_addr.err.base_private", net=net))
    return net


RFC1918 = (ipaddress.IPv4Network("10.0.0.0/8"), ipaddress.IPv4Network("172.16.0.0/12"),
           ipaddress.IPv4Network("192.168.0.0/16"))
WIDE_HOME = ipaddress.IPv4Network("192.168.0.0/16")     # В10: the home networks of many clients — a warning, ``yes``
# Е2: /24 of the home routers met most often (192.168.0/1/8/31/88/100, 10.0.0/1, 10.1.1, 172.16.0) — a /24 of the
# gateway equal to one of them: the client at home loses its own network or the tunnel (a warning, never a ban)
HOME_NETS = tuple(ipaddress.IPv4Network(n) for n in (
    "192.168.0.0/24", "192.168.1.0/24", "192.168.8.0/24", "192.168.31.0/24", "192.168.88.0/24", "192.168.100.0/24",
    "10.0.0.0/24", "10.0.1.0/24", "10.1.1.0/24", "172.16.0.0/24"))


def rfc1918(net):
    """F6 (SPEC-R1 3.3.7.15): ``net`` (an IPv4Network) lies inside 10.0.0.0/8, 172.16.0.0/12 or 192.168.0.0/16.
    ``parse_base`` takes anything ``is_private`` (127.x, 169.254.x, 198.18.x, 240.x, 0.x too) — kept for reading the
    state as it is; a NEW base (``ops.net_base``, ``gw enable --base``) must pass this as well."""
    return any(net.subnet_of(r) for r in RFC1918)


def new_base(value):
    """A base about to be written: ``parse_base`` and ``rfc1918`` — else StateError with the words of the networks
    that can be chosen."""
    net = parse_base(value)
    if not rfc1918(net):
        raise StateError(tr("gw_addr.err.base_rfc1918", net=net))
    return net


def home_clash(base, st=None):
    """Е2: the /24 of the gateway in ``base`` (its DNS .0.x and every pool) equal to a popular home network ->
    [str /24], in the order of the third octet. ``st`` — the pools at the offsets they have in it (their own /24 moved
    with the base as ``rebase`` moves them); without — at their octets."""
    b = parse_base(base) if not isinstance(base, ipaddress.IPv4Network) else base
    offs = list(POOL_OCTET.values())
    if st is not None:
        try:
            cur = parse_base(_net_raw(st).get("base") or DEFAULT_BASE)      # ``base`` is the argument here
            offs = [(int(n.network_address) - int(cur.network_address)) // 256 for n in pool_nets(st).values()]
        except StateError:                              # a hint never raises: the octets
            pass
    nets = [ipaddress.IPv4Network((int(b.network_address) + o * 256, 24)) for o in sorted(set([0] + offs))]
    return [str(n) for n in nets if n in HOME_NETS]


def _saved_net():
    """{"base", "pools"} of the saved state.json (cached by its mtime and size)."""
    p = paths.state()
    try:
        s = os.stat(p)
    except OSError:
        return {}
    key = (p, s.st_mtime_ns, s.st_size)
    if key not in _SAVED:
        from .. import state
        try:
            net = ((state.load().get("gateway") or {}).get("net") or {})
        except StateError:
            net = {}
        net = net if isinstance(net, dict) else {}
        _SAVED.clear()
        _SAVED[key] = {"base": net.get("base"), "pools": dict(_raw_pools(net))}
    return _SAVED[key]


def _net_raw(st=None):
    """``gateway.net`` of ``st``; without it — of the state being applied (``using``), else of the saved state."""
    if st is None and _CURRENT:
        st = _CURRENT[-1]
    if st is None:
        return _saved_net()
    net = (((st or {}).get("gateway") or {}).get("net"))
    return net if isinstance(net, dict) else {}


def _raw_pools(net):
    """{pool: text} of ``gateway.net.pools`` — known pools and strings only (anything else is not read)."""
    p = net.get("pools") if isinstance(net, dict) else None
    if not isinstance(p, dict):
        return {}
    return dict((k, v) for k, v in p.items() if k in POOL_OCTET and isinstance(v, str))


def base(st=None):
    """IPv4Network of the gateway's base: of ``st``; without it — of the state being applied
    (``using``), else of the saved state; the default if none says."""
    return parse_base(_net_raw(st).get("base") or DEFAULT_BASE)


def _std_net(b, pool):
    """The /24 of ``pool`` at its octet in the base ``b`` (the table of the module)."""
    return ipaddress.IPv4Network((int(b.network_address) + POOL_OCTET[pool] * 256, 24))


def dns_net(b):
    """The /24 of the DNS of the gateway (.0.x of the base: kgw0, .0.1) — never a pool."""
    return ipaddress.IPv4Network((int(b.network_address), 24))


def _parse24(text):
    try:
        n = ipaddress.IPv4Network(str(text).strip())
    except ValueError:
        return None
    return n if n.prefixlen == 24 else None


def _compute(b, raw):
    """(nets {pool: IPv4Network}, rejected {pool: text}): an own /24 is taken while it is a /24 inside ``b``, not the
    /24 of the DNS and overlapping no other pool (the octet of a pool without its own, or an own one taken before it in
    the order of POOL_OCTET); a /24 not taken — the pool is at its octet. A pool put back at its octet that overlaps an
    own one taken — that own one is dropped as well, until nothing overlaps (an octet never overlaps another)."""
    d24 = dns_net(b)
    cand, bad = {}, {}
    for p in POOL_OCTET:
        if p not in raw:
            continue
        n = _parse24(raw[p])
        if n is None or not n.subnet_of(b) or n.overlaps(d24):
            bad[p] = raw[p]
        else:
            cand[p] = n
    while True:
        nets = dict((p, _std_net(b, p)) for p in POOL_OCTET if p not in cand)
        drop = None
        for p in POOL_OCTET:
            if p not in cand:
                continue
            if any(cand[p].overlaps(x) for x in nets.values()):
                drop = p
                break
            nets[p] = cand[p]
        if drop is None:
            return nets, bad
        bad[drop] = raw[drop]
        del cand[drop]


def _resolved(st=None):
    net = _net_raw(st)
    b = parse_base(net.get("base") or DEFAULT_BASE)
    raw = _raw_pools(net)
    key = (str(b), tuple(sorted(raw.items())))
    got = _NETS.get(key)
    if got is None:
        if len(_NETS) > 256:
            _NETS.clear()
        got = _NETS[key] = _compute(b, raw)
    return got


def pool_nets(st=None):
    """{pool: IPv4Network} — the /24 of every pool now (its own one when taken, else its octet)."""
    return dict(_resolved(st)[0])


def own_pools(st=None):
    """{pool: "a.b.c.0/24"} — the pools on an own /24 that is taken (not at their octet)."""
    nets, bad = _resolved(st)
    raw = _raw_pools(_net_raw(st))
    return dict((p, str(nets[p])) for p in raw if p not in bad)


def rejected_pools(st=None):
    """{pool: text} — the own /24 of the state that is not taken (the pool works at its octet)."""
    return dict(_resolved(st)[1])


def standard_net(pool, st=None):
    """The /24 of ``pool`` at its octet in the base of ``st``."""
    if pool not in POOL_OCTET:
        raise KaskadError(tr("gw_addr.err.unknown_pool", pool=repr(pool)))
    return _std_net(base(st), pool)


def _pool_net(pool, st=None):
    if pool not in POOL_OCTET:
        raise KaskadError(tr("gw_addr.err.unknown_pool", pool=repr(pool)))
    return _resolved(st)[0][pool]


def pools_of(kind):
    """Address pools a device of this inbound kind holds (``()`` — dynamic or none)."""
    return KIND_POOLS.get(kind, ())


def subnet(kind, st=None):
    """``10.77.1.0/24`` — subnet of an inbound kind (or of a pool key: ``ovpn_t``, ``ppp``)."""
    pool = kind if kind in POOL_OCTET else KIND_SUBNET.get(kind)
    if pool is None:
        raise KaskadError(tr("gw_addr.err.no_subnet", kind=kind))
    return str(_pool_net(pool, st))


def server_ip(kind, st=None):
    """``.1`` of the kind's subnet — the node's address on that inbound."""
    return str(ipaddress.IPv4Network(subnet(kind, st)).network_address + 1)


def dns_ip(st=None):
    """``10.77.0.1`` — the DNS (and dummy kgw0 address) of the gateway."""
    return str(base(st).network_address + 1)


def in_base(st, ip):
    try:
        return ipaddress.IPv4Address(str(ip)) in base(st)
    except ValueError:
        return False


def pool_of_ip(st, ip):
    """Which pool an address belongs to (or None)."""
    try:
        a = ipaddress.IPv4Address(str(ip))
    except ValueError:
        return None
    nets = _resolved(st)[0]
    for pool in POOL_OCTET:
        if a in nets[pool]:
            return pool
    return None


def valid_client_ip(st, ip, pool=None):
    """A device address: inside the base, in a pool (or the given pool), host .10-.254."""
    try:
        a = ipaddress.IPv4Address(str(ip))
    except ValueError:
        return False
    p = pool_of_ip(st, a)
    if p is None or (pool is not None and p != pool):
        return False
    host = int(a) - int(_resolved(st)[0][p].network_address)
    return FIRST_HOST <= host <= LAST_HOST


def used_ips(st, pool):
    out = set()
    for d in ((st.get("gateway") or {}).get("devices") or []):
        ip = (d.get("ips") or {}).get(pool)
        if ip:
            out.add(ip)
    return out


def _allocate_pool(st, device, pool):
    ips = device.setdefault("ips", {})
    cur = ips.get(pool)
    if cur and valid_client_ip(st, cur, pool):
        return cur
    net = _pool_net(pool, st)
    used = used_ips(st, pool)
    for host in range(FIRST_HOST, LAST_HOST + 1):
        ip = str(net.network_address + host)
        if ip not in used:
            ips[pool] = ip
            return ip
    raise KaskadError(tr("gw_addr.err.pool_full", net=net, count=LAST_HOST - FIRST_HOST + 1))


def _pools(kind):
    if kind in POOL_OCTET:
        return () if kind in DYNAMIC_POOLS else (kind,)
    return pools_of(kind)


def allocate(st, device, kind):
    """The address of ``device`` in the pool of ``kind`` — a pool key (wg, awg1-3, ppp, ovpn_u, ovpn_t,
    ocserv) or an inbound kind (its first pool; every pool of the kind is filled). ``.10`` and up, the
    lowest free one; an existing address never changes. Returns the address string, None for kinds
    without a pool of their own (ikev2 — dynamic, socks5, vless and hy2 — users of xray)."""
    pools = _pools(kind)
    got = [_allocate_pool(st, device, p) for p in pools]
    return got[0] if got else None


def allocate_kind(st, device, kind):
    """Every pool of an inbound kind -> {pool: ip} (openvpn holds two)."""
    return dict((p, _allocate_pool(st, device, p)) for p in _pools(kind))


def release(st, device, kind):
    """Free the addresses of ``kind``'s pools (an inbound kind or a pool key) that no other inbound in
    ``device["access"]`` still uses (l2tp, pptp and sstp share the pool "ppp"). Returns the addresses."""
    keep = set()
    for other in device.get("access") or []:
        if other != kind:
            keep.update(pools_of(other))
    ips = device.get("ips") or {}
    gone = []
    for pool in _pools(kind):
        if pool not in keep and pool in ips:
            gone.append(ips.pop(pool))
    return gone


def rebase(st, old, new):
    """Move every device address from base ``old`` to ``new`` (same offsets). Used when the base changes. The own /24
    of the pools (``gateway.net.pools``) inside ``old`` move by the same shift (3.3.7.18 Г)."""
    o, n = parse_base(old), parse_base(new)
    for d in ((st.get("gateway") or {}).get("devices") or []):
        ips = d.get("ips") or {}
        for pool, ip in list(ips.items()):
            try:
                a = ipaddress.IPv4Address(ip)
            except ValueError:
                continue
            if a in o:
                ips[pool] = str(n.network_address + (int(a) - int(o.network_address)))
    net = ((st.get("gateway") or {}).get("net"))
    pools = net.get("pools") if isinstance(net, dict) else None
    if isinstance(pools, dict):
        for pool, text in list(pools.items()):
            p = _parse24(text) if isinstance(text, str) else None
            if p is not None and p.subnet_of(o):
                pools[pool] = str(ipaddress.IPv4Network((int(n.network_address) + int(p.network_address)
                                                         - int(o.network_address), 24)))


# ── the own /24 of a pool (3.3.7.18 Г, SPEC-R1 F5) ─────────────────────────

def raw_pools(st):
    """{pool: text} of ``gateway.net.pools`` of ``st`` as written (``own_pools`` — the ones taken)."""
    return _raw_pools(_net_raw(st) if st is not None else {})


def parse_pool(value, st):
    """A /24 asked for a pool (foreign input): «10.77.42.0/24» or «10.77.42.0» (a /24); inside 10/8, 172.16/12 or
    192.168/16 (as the network of the gateway, F6); inside the network of the gateway of ``st``; not its /24 of the DNS
    (.0.x). -> IPv4Network; else StateError in words (the network of another range — «Сеть шлюза»)."""
    text = str(value if value is not None else "").strip()
    if not text or len(text) > 32:
        raise StateError(tr("gw_addr.err.pool_format", value=repr(text[:32])))
    if "/" not in text:
        text += "/24"
    try:
        n = ipaddress.IPv4Network(text)
    except ValueError:
        try:
            loose = ipaddress.IPv4Network(text, strict=False)
        except ValueError:
            raise StateError(tr("gw_addr.err.pool_format", value=repr(text)))
        raise StateError(tr("gw_addr.err.pool_host", value=text, net=loose))
    if n.prefixlen != 24:
        raise StateError(tr("gw_addr.err.pool_size", net=n))
    b = base(st)
    if not rfc1918(n):
        raise StateError(tr("gw_addr.err.pool_private", net=n))
    if not n.subnet_of(b):
        raise StateError(tr("gw_addr.err.pool_outside", net=n, base=b))
    if n.overlaps(dns_net(b)):
        raise StateError(tr("gw_addr.err.pool_dns", net=n, dns=dns_ip(st)))
    return n


def pool_conflict(st, pool, net):
    """The pool (another one) whose /24 overlaps ``net`` now — its own or its octet (an octet of a pool without its own
    is never given away) -> (pool, standard: bool) or None."""
    nets = _resolved(st)[0]
    own = own_pools(st)
    for p in POOL_OCTET:
        if p != pool and nets[p].overlaps(net):
            return p, p not in own
    return None


def set_pool(st, pool, net):
    """The own /24 of ``pool`` in ``st`` (its octet — the field goes; no field left — ``pools`` goes: the state of a
    gateway at its octets is the state of the versions before)."""
    g = st.setdefault("gateway", {})
    n = g.setdefault("net", {})
    pools = n.get("pools") if isinstance(n.get("pools"), dict) else {}
    if net == _std_net(base(st), pool):
        pools.pop(pool, None)
    else:
        pools[pool] = str(net)
    if pools:
        n["pools"] = pools
    else:
        n.pop("pools", None)


def repool(st, pool, old, new):
    """The addresses of the devices in ``pool`` from the /24 ``old`` to ``new`` — the same host (.37 -> .37). -> n."""
    moved = 0
    for d in ((st.get("gateway") or {}).get("devices") or []):
        ips = d.get("ips") or {}
        ip = ips.get(pool)
        try:
            a = ipaddress.IPv4Address(str(ip))
        except ValueError:
            continue
        if a in old:
            ips[pool] = str(new.network_address + (int(a) - int(old.network_address)))
            moved += 1
    return moved


def free_pools(st, pool, nets=(), keys=()):
    """[IPv4Network] — the /24 inside the base ``pool`` may take: not the /24 of the DNS, no octet of a pool (an octet
    of a pool without its own is reserved, and a new inbound never looks like the old layout), not the /24 of another
    pool, nothing of the node in it (``nets`` of ``node_networks``), no Address of a key of an exit (``keys``: [ip] or
    [(ip, name)] of ``ops._exit_addrs``), not a popular home /24 (Е2)."""
    keys = [k[0] if isinstance(k, tuple) else k for k in keys]
    b = base(st)
    cur = _resolved(st)[0]
    taken = [dns_net(b)] + [_std_net(b, p) for p in POOL_OCTET] + [n for p, n in cur.items() if p != pool]
    taken += [n for n, _ in nets]
    out = []
    for i in range(b.num_addresses // 256):
        n = ipaddress.IPv4Network((int(b.network_address) + i * 256, 24))
        if n in HOME_NETS or any(n.overlaps(t) for t in taken) or any(k in n for k in keys):
            continue
        out.append(n)
    return out


def pick_pool(st, pool, nets=(), keys=(), rng=None):
    """A random free /24 for a NEW inbound's ``pool`` (``free_pools``) or None (keep the octet: none free, or
    ``KASKAD_POOL_PICK=standard``). ``rng`` — else ``POOL_RNG``."""
    if os.environ.get(POOL_PICK_ENV, "").strip() == "standard":
        return None
    free = free_pools(st, pool, nets, keys)
    if not free:
        return None
    return (rng or POOL_RNG).choice(free)


# ── overlap with the node's own routes ─────────────────────────────────────

_ROUTE_TYPES = ("unicast", "local", "broadcast", "multicast", "throw", "unreachable", "prohibit",
                "blackhole", "nat", "anycast")


def _own_dev(dev):
    return any(dev.startswith(p) for p in OWN_IFACES)


def node_networks(runner):
    """[(network, "where")] of the node: routes of every table and interface addresses, except the
    default routes, loopback, the gateway's own interfaces/tables and the egress legs. The address of a leg kawgN is
    taken (as a /32): the kernel holds it as «local» (3.3.6, SEC-336-awgaddr З-4 — a key of a device of another node
    Kaskad, 10.77.x.y, is a good exit; a gateway enabled later takes another base)."""
    out = []
    res = runner.run(["ip", "-4", "-o", "route", "show", "table", "all"])
    for line in (res.out if res.ok else "").splitlines():
        tok = line.split()
        if not tok:
            continue
        if tok[0] in _ROUTE_TYPES:
            tok = tok[1:]
        if not tok or tok[0] == "default":
            continue
        dev = tok[tok.index("dev") + 1] if "dev" in tok[:-1] else ""
        table = tok[tok.index("table") + 1] if "table" in tok[:-1] else "main"
        if _own_dev(dev) or dev == "lo" or table in OWN_TABLES or (table.isdigit() and 256 <= int(table) <= 511):
            continue
        try:
            net = ipaddress.IPv4Network(tok[0], strict=False)
        except ValueError:
            continue
        if net.prefixlen == 0 or net.is_loopback:
            continue
        why = tr("gw_addr.why.route_dev", net=tok[0], dev=dev) if dev else tr("gw_addr.why.route", net=tok[0])
        out.append((net, why))
    res = runner.run(["ip", "-4", "-o", "addr", "show"])
    for line in (res.out if res.ok else "").splitlines():
        tok = line.split()
        if len(tok) < 4 or "inet" not in tok:
            continue
        dev = tok[1].rstrip(":")
        cidr = tok[tok.index("inet") + 1]
        if dev.startswith("kawg"):
            try:
                ip = ipaddress.IPv4Interface(cidr).ip
            except ValueError:
                continue
            out.append((ipaddress.IPv4Network(ip), tr("gw_addr.why.address", cidr="%s/32" % ip, dev=dev)))
            continue
        if _own_dev(dev) or dev == "lo":
            continue
        try:
            net = ipaddress.IPv4Interface(cidr).network
        except ValueError:
            continue
        out.append((net, tr("gw_addr.why.address", cidr=cidr, dev=dev)))
    return out


def overlaps(runner, net, nets=None):
    """What of the node overlaps ``net`` (list of descriptions; empty — free)."""
    n = parse_base(net) if not isinstance(net, ipaddress.IPv4Network) else net
    nets = node_networks(runner) if nets is None else nets
    return [why for other, why in nets if other.overlaps(n)]


def choose_base(runner, current=None):
    """``current`` if still free, else the first free candidate. Returns (base, [why candidates were
    skipped]). Raises KaskadError if every candidate overlaps."""
    nets = node_networks(runner)
    skipped = []
    order = ([str(parse_base(current))] if current else []) + [c for c in BASE_CANDIDATES if c != current]
    for cand in order:
        why = overlaps(runner, cand, nets)
        if not why:
            return cand, skipped
        skipped.append(tr("gw_addr.why.taken", net=cand, why="; ".join(why[:3])))
    raise KaskadError(tr("gw_addr.err.no_free", why=" | ".join(skipped)))
