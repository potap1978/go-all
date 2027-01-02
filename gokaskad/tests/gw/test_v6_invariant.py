"""V6T, test 4 (SPEC-V6T §11, И-1–И-4, И-7, Зм-11): random plans of IPv4 (exits with IPv6, without it and unknown, a
block, «Россия напрямую», the Russian group, PPP, an excluded protocol, «по соединениям», the legs of AmneziaWG, the
listeners of xray up and down, an out of IPv6 or none) -> the text of ``ip6 kaskad6`` V6T draws -> a small evaluator of
that text (the forms of gw_tun6, gw_fwd6, gw_post6; ``tproxy`` as the kernel does it: no verdict, a miss — the next
rule) -> every packet of a device is compared with what the invariants say: out only through TPROXY6 to an open exit or
«directly» with SNAT to the out, by the mark of its IPv4 (Russia — as IPv4 decides it); never to the node, another device,
a private range; gw_aaaa — exactly the devices with at least one open path. The model of the invariants here is written
from the SPEC, not from gw/v6net.py."""

import ipaddress
import random
import re
from unittest import mock

from kaskad.gw import exits, net, ruguard, v6net
from tests.gw.v6t_case import OUT6, OUT6_TMP, V6Case

R_X = exits.VLESS_MARK_BASE + exits.RU_INDEX_BASE + 1          # an xray exit of the Russian group
R_A = exits.AWG_MARK_BASE + exits.RU_INDEX_BASE + 1            # a leg of the Russian group
VLESS = [(0x301, 12401), (0x302, 12402), (R_X, 12601)]
MARKS = [0x201, 0x201, 0x2ff, 0x102, 0x103, 0x301, 0x301, 0x302, 0x2fe, R_X]
RX_MARKS = [0x201, 0x2ff, R_X, R_A]
RU6 = [(ipaddress.IPv6Network("2a00:1450::/32"), 0, 255)]
RU_DNS6 = ["2a02:6b8::53"]
FORCE6 = ["2a00:1450::f"]
DSTS = {"pub": "2606:4700::1111", "ru": "2a00:1450::1", "ru_dns": "2a02:6b8::53", "forced": "2a00:1450::f",
        "node": OUT6, "node_tmp": OUT6_TMP, "loop": "::1", "nat64": "64:ff9b::808:808", "mapped": "::ffff:8.8.8.8",
        "ula": "fd00:1::1", "doc": "2001:db8::1"}
IFACE = {"wg": "kgw-wg", "awg2": "kgw-awg2"}
POOL_N = {"wg": 1, "awg2": 3}


# ── the evaluator ──────────────────────────────────────────────────────────

class Break(Exception):
    """The rule stops here (a match failed, a map without the key, tproxy without a socket): the next rule."""


_HEX = r"(0x[0-9a-f]+)"
_FORMS = []


def form(rx):
    def deco(fn):
        _FORMS.append((re.compile(rx), fn))
        return fn
    return deco


def _in(world, name, addr):
    a = ipaddress.IPv6Address(addr)
    for e in world["sets"][name]:
        if isinstance(e, ipaddress.IPv6Network) and a in e or e == a:
            return True
    return False


@form(r'iifname (!= )?"([^"]+)"')
def _iif(pk, w, neg, pat):
    hit = pk["iif"].startswith(pat[:-1]) if pat.endswith("*") else pk["iif"] == pat
    if hit == bool(neg):
        raise Break


@form(r'oifname (!= )?"([^"]+)"')
def _oif(pk, w, neg, pat):
    oif = pk.get("oif", "eth0")                               # forwarded: out by the default route
    hit = oif.startswith(pat[:-1]) if pat.endswith("*") else oif == pat
    if hit == bool(neg):
        raise Break


@form(r'ip6 (saddr|daddr) (!= )?@(\w+)')
def _addr_set(pk, w, key, neg, name):
    if _in(w, name, pk[key]) == bool(neg):
        raise Break


@form(r'ip6 saddr (!= )?([0-9a-f:]+/\d+)')
def _saddr_net(pk, w, neg, net6):
    if (ipaddress.IPv6Address(pk["saddr"]) in ipaddress.IPv6Network(net6)) == bool(neg):
        raise Break


@form(r'icmpv6 type \{ ([a-z, -]+) \}')
def _icmp_type(pk, w, types):
    if pk["l4"] != "icmpv6" or pk.get("icmp", "echo-request") not in [t.strip() for t in types.split(",")]:
        raise Break


@form(r'socket transparent 1')
def _sock(pk, w):
    if not pk.get("sock"):                                    # a transparent socket of xray took the packet
        raise Break


@form(r'ip6 daddr (?:\. meta l4proto|\. ip6 nexthdr) @(\w+)')
def _concat(pk, w, name):
    a = ipaddress.IPv6Address(pk["daddr"])
    proto = {"tcp": 6, "udp": 17, "icmpv6": 58}[pk["l4"]]
    if not any(a in n and lo <= proto <= hi for n, lo, hi in w["concat"][name]):
        raise Break


@form(r'meta ipsec missing')
def _ipsec(pk, w):
    if pk.get("ipsec"):
        raise Break


@form(r'fib saddr \. iif oif missing')
def _rpf(pk, w):
    a = ipaddress.IPv6Address(pk["saddr"])
    via = [i for n, i in w["routes"] if a in n]
    if via and via[0] == pk["iif"]:
        raise Break


@form(r'fib daddr type local')
def _local(pk, w):
    if pk["daddr"] not in w["local"]:
        raise Break


@form(r'ct state established,related')
def _est(pk, w):
    if pk["ct"] != "established":
        raise Break


@form(r'ct mark and %s (==|!=) %s' % (_HEX, _HEX))
def _ctm(pk, w, mask, op, v):
    if ((pk["ctmark"] & int(mask, 16)) == int(v, 16)) != (op == "=="):
        raise Break


@form(r'meta l4proto udp')
def _udp(pk, w):
    if pk["l4"] != "udp":
        raise Break


@form(r'meta l4proto \{ tcp, udp \}')
def _tcpudp(pk, w):
    if pk["l4"] not in ("tcp", "udp"):
        raise Break


@form(r'meta mark and %s == %s' % (_HEX, _HEX))
def _mm_and(pk, w, mask, v):
    if pk["mark"] & int(mask, 16) != int(v, 16):
        raise Break


@form(r'meta mark != @(\w+)')
def _mm_notin(pk, w, name):
    if pk["mark"] in w["marks"][name]:
        raise Break


@form(r'meta mark set ip6 saddr map @(\w+)')
def _set_map(pk, w, name):
    a = str(ipaddress.IPv6Address(pk["saddr"]))
    if a not in w["maps"][name]:
        raise Break
    pk["mark"] = w["maps"][name][a]


@form(r'meta mark set ct mark and %s' % _HEX)
def _set_from_ct(pk, w, mask):
    pk["mark"] = pk["ctmark"] & int(mask, 16)


@form(r'meta mark set %s' % _HEX)
def _set_mark(pk, w, v):
    pk["mark"] = int(v, 16)


@form(r'meta mark != %s' % _HEX)
def _mm_ne(pk, w, v):
    if pk["mark"] == int(v, 16):
        raise Break


@form(r'meta mark %s' % _HEX)
def _mm_eq(pk, w, v):
    if pk["mark"] != int(v, 16):
        raise Break


@form(r'ct mark set meta mark or %s' % _HEX)
def _ct_set(pk, w, v):
    pk["ctmark"] = pk["mark"] | int(v, 16)


@form(r'tproxy to \[::1\]:(\d+)')
def _tproxy(pk, w, port):
    if int(port) not in w["listen"]:                         # no socket: NFT_BREAK (nft_tproxy.c)
        raise Break
    pk["tproxy"] = int(port)                                  # a socket assigned — no verdict: the rule goes on


@form(r'tcp flags syn')
def _syn(pk, w):
    if pk["l4"] != "tcp":
        raise Break


@form(r'tcp option maxseg size > \d+')
def _mss_gt(pk, w):
    if pk["l4"] != "tcp":
        raise Break


@form(r'tcp option maxseg size set (rt mtu|\d+)')
def _mss_set(pk, w, v):
    pass


@form(r'snat to ([0-9a-f:]+)')
def _snat(pk, w, addr):
    pk["snat"] = addr


for _v in ("accept", "drop", "return"):
    _FORMS.append((re.compile(_v), (lambda v: lambda pk, w: v)(_v)))
_FORMS.append((re.compile(r"reject with icmpv6 type admin-prohibited"), lambda pk, w: "reject"))


def parse_rule(text):
    """[(fn, args)] of a rule; an unknown piece — AssertionError (the evaluator knows every form V6T draws)."""
    ops, pos = [], 0
    while pos < len(text):
        for rx, fn in _FORMS:
            m = rx.match(text, pos)
            if m and (m.end() == len(text) or text[m.end()] == " "):
                ops.append((fn, m.groups()))
                pos = m.end() + 1
                break
        else:
            raise AssertionError("the evaluator does not know %r (in %r)" % (text[pos:], text))
    return ops


def run_chain(rules, pk, w):
    """-> "accept" / "drop" / "reject" / "return" / None (the end: policy accept)."""
    for ops in rules:
        try:
            for fn, args in ops:
                v = fn(pk, w, *args)
                if v is not None:
                    return v
        except Break:
            continue
    return None


def parse_table(text):
    """{"chains": {name: [ops]}, "sets": {name: [elements]}} of ``ip6 kaskad6`` as _table6_text draws it."""
    chains, sets, cur, kind = {}, {}, None, None
    for ln in text.splitlines():
        s = ln.strip()
        m = re.match(r"^(chain|set|map) (\w+) \{$", s)
        if m:
            kind, cur = m.group(1), m.group(2)
            if kind == "chain":
                chains[cur] = []
            else:
                sets[cur] = []
            continue
        if s == "}":
            cur = None
            continue
        if cur is None or s.startswith(("type ", "flags ", "timeout ")):
            continue
        if kind == "chain":
            chains[cur].append(s)
        elif s.startswith("elements = { "):
            sets[cur] = [x.strip() for x in s[len("elements = { "):-2].split(",") if x.strip()]
    return chains, sets


def world_of(text, aaaa_lines, listen, routes, local):
    chains, raw = parse_table(text)
    w = {"chains": dict((n, [parse_rule(r) for r in chains[n]]) for n in ("gw_tun6", "gw_fwd6", "gw_post6", "gw_cap6")
                        if n in chains),
         "text": chains,
         "sets": {}, "maps": {}, "marks": {}, "concat": {"gw_ru6": RU6}, "listen": listen, "routes": routes,
         "local": local}
    for name, els in raw.items():
        if name in ("gw_route6", "gw_rx6"):
            w["maps"][name] = dict((str(ipaddress.IPv6Address(k.split(" : ")[0])), int(k.split(" : ")[1], 16))
                                   for k in els)
        elif name == "gw_open6":
            w["marks"][name] = set(int(x, 16) for x in els)
        elif name != "gw_ru6":
            w["sets"][name] = [ipaddress.IPv6Network(x) if "/" in x else ipaddress.IPv6Address(x) for x in els]
    w["sets"]["gw_ru6"] = [n for n, _, _ in RU6]
    w["maps"].setdefault("gw_rx6", {})
    w["sets"]["gw_ru_dns6"] = [ipaddress.IPv6Address(x) for x in RU_DNS6]
    w["sets"]["gw_force6"] = [ipaddress.IPv6Address(x) for x in FORCE6]
    w["aaaa"] = set()
    for ln in aaaa_lines:
        s = ln.strip()
        if s.startswith("elements = { "):
            w["aaaa"] = set(x.strip() for x in s[len("elements = { "):-2].split(","))
    return w


def send(w, pk):
    """The way of a packet through the node -> ("xray", mark, port) / ("out", ct mark, snat) / "drop" / "reject" /
    ("node",) / ("local", mark)."""
    pk = dict(pk, mark=0, tproxy=None, snat=None)
    v = run_chain(w["chains"]["gw_tun6"], pk, w)
    if v in ("drop", "reject"):
        return v
    if pk["tproxy"] is not None:                              # local delivery: the input hook (gw_cap6) next
        if run_chain(w["chains"].get("gw_cap6", []), dict(pk, sock=True), w) == "drop":
            return ("input_drop", pk["mark"])
        return ("xray", pk["mark"], pk["tproxy"])
    if pk["daddr"] in w["local"]:
        return ("node",)
    if pk["mark"] & 0xff00 == exits.VLESS_MARK_BASE:              # V2: 0x300/0xff00 -> table 200 (local)
        return ("local", pk["mark"])
    v = run_chain(w["chains"]["gw_fwd6"], pk, w)
    if v in ("drop", "reject"):
        return v
    run_chain(w["chains"]["gw_post6"], pk, w)
    return ("out", pk["ctmark"] & 0xffff, pk["snat"])


# ── the model of the invariants ───────────────────────────────────────────

def a6_of(pfx, kind, ip4):
    """Р-2 written out: P:NN00::<H in decimal digits>."""
    h = int(ip4.split(".")[3])
    head = ipaddress.IPv6Network(pfx).network_address.exploded.split(":")[:3]
    return str(ipaddress.IPv6Address("%s:%x00::%d" % (":".join(head), POOL_N[kind], h)))


class InvariantTest(V6Case):
    N = 160

    def make(self, rng):
        st = self.base_st
        rec = {"on": True, "mid": v6net.mid_here()}
        off = rng.choice([[], [], [], ["wg"], ["awg2"]])
        if off:
            rec["off"] = off
        st["gateway"]["v6"] = rec
        devs = []
        for kind, hosts in (("wg", range(10, 22)), ("awg2", range(10, 16))):
            for h in hosts:
                ip4 = "10.77.%d.%d" % (POOL_N[kind], h)
                devs.append({"kind": kind, "ip4": ip4, "in": rng.random() < 0.85, "m4": rng.choice(MARKS)})
        elems = dict((d["ip4"], d["m4"]) for d in devs if d["in"])
        for ip in ("10.77.5.10", "10.77.11.10", "10.77.8.10"):   # PPP, OpenConnect, IKEv2: none of them on here
            elems[ip] = rng.choice(MARKS)
        blocked = [ip for ip, m in elems.items() if m == exits.MARK_BLOCK]
        rd = [ip for ip in elems if rng.random() < 0.25]
        rx = dict((ip, rng.choice(RX_MARKS)) for ip in elems if rng.random() < 0.3) if rng.random() < 0.6 else None
        ruonly = [ip for ip in blocked if rng.random() < 0.5]
        vless = [v for v in VLESS if rng.random() < 0.75]
        probes, self.status = {}, {}
        for m, _ in VLESS:
            r = self.status[m] = rng.choice(["fresh", "fresh", "no", "old", "ahead", "none"])
            if r != "none":
                age = {"old": 9000, "ahead": -900}.get(r, 60)
                probes.update(self.fresh("e%x" % m, v6=(r != "no"), age=age))
        out = rng.random() < 0.7
        listen_up = rng.random() < 0.85
        p = {"elems": elems, "rd": rd, "ruonly": ruonly, "vless": vless}
        if rx is not None:
            p["rx"] = rx
        return st, devs, p, probes, out, listen_up, off

    def open_marks(self, vless, out):
        """Р-4 and §8 written out: 0x201 with an out; an xray exit of the plan whose probe says «v6: true» and is not
        older than 2 h nor more than 5 min «ahead»."""
        got = set([0x201]) if out else set()
        for m, _ in vless:
            if self.status[m] == "fresh":
                got.add(m)
        return got

    def test_random_plans(self):
        self.base_st = self.v6_on()
        pfx = v6net.prefix(self.base_st)
        nets = dict((k, ipaddress.IPv6Network("%s:%x00::/64" % (":".join(ipaddress.IPv6Network(pfx).network_address
                                                                                .exploded.split(":")[:3]), n)))
                    for k, n in POOL_N.items())
        seen = {"xray": 0, "out": 0, "reject": 0, "drop": 0, "aaaa": 0}
        with mock.patch.object(ruguard, "rd", lambda st, ips: list(ips)), \
                mock.patch.object(v6net, "_xray_marks", lambda st, runner, vless: dict((m, "e%x" % m)
                                                                                      for m, _ in vless)):
            for seed in range(self.N):
                rng = random.Random(seed)
                st, devs, p, probes, out, listen_up, off = self.make(rng)
                self.addresses(src=OUT6 if out else None)
                self.probes(probes)
                t = v6net.table6(st, p)
                text = net._table6_text(net.TABLE6_NAME, net.rules6(st), net.rules6_out(None), (), net.cap6_rules(st), t)
                listen = set(port for _, port in p["vless"]) if listen_up else set()
                routes = [(nets[k], IFACE[k]) for k in nets]
                local = set([OUT6, OUT6_TMP, "::1"] + [str(n.network_address + 1) for n in nets.values()])
                w = world_of(text, v6net.ip_sets(st, p), listen, routes, local)
                opened = self.open_marks(p["vless"], out)
                self.assertEqual(w["marks"]["gw_open6"], opened, seed)
                port_of = dict(p["vless"])
                rd, rx = set(p["rd"]), p.get("rx")
                live4 = set(ip for ip, m in p["elems"].items() if m != 0x2ff or ip in p["ruonly"])
                want_aaaa = set()
                for d in devs:
                    a6 = a6_of(pfx, d["kind"], d["ip4"])
                    has6 = d["in"] and d["kind"] not in off
                    live = has6 and d["ip4"] in live4
                    m4 = d["m4"] if d["in"] else None
                    ru = (rx[d["ip4"]] if rx is not None and d["ip4"] in rx else 0x201 if d["ip4"] in rd else m4)
                    if live and (m4 in opened or ru in opened):
                        want_aaaa.add(d["ip4"])

                    def want(dst, l4):
                        if not live or dst not in ("pub", "ru", "ru_dns", "forced"):
                            return "drop"
                        m = ru if dst in ("ru", "ru_dns") else m4
                        if m == 0x2ff:
                            return "drop"
                        if m not in opened:
                            return "reject"
                        if m == 0x201:
                            return ("out", 0x201, OUT6)
                        if l4 == "icmpv6" or not listen_up:
                            return "drop"                                   # Зм-5: no listener — no delivery
                        return ("xray", m, port_of[m])
                    for dst, daddr in DSTS.items():
                        for l4 in ("tcp", "udp", "icmpv6"):
                            pk = {"saddr": a6, "daddr": daddr, "iif": IFACE[d["kind"]], "l4": l4, "ct": "new",
                                  "ctmark": 0}
                            got = send(w, pk)
                            exp = want(dst, l4)
                            self.assertEqual(got, exp, (seed, d, dst, l4, p))
                            k = got if isinstance(got, str) else got[0]
                            seen[k] = seen.get(k, 0) + 1
                            if isinstance(got, tuple):                        # the same flow, established
                                ct = dict(pk, ct="established", ctmark=(got[1] | 0x4b000000))
                                e = send(w, ct)
                                if l4 == "tcp" and e == ("local", got[1]):   # V2: table 200, its socket of xray
                                    e = ("xray", got[1], got[2])
                                self.assertEqual(e, got, (seed, d, dst, l4, "established"))
                        # spoofed: the address of the device from another interface, from the outside
                        for iif in ("kgw-wg", "kgw-awg2", "eth0"):
                            if iif != IFACE[d["kind"]]:
                                pk = {"saddr": a6, "daddr": DSTS["pub"], "iif": iif, "l4": "tcp", "ct": "new",
                                      "ctmark": 0}
                                self.assertEqual(send(w, pk), "drop", (seed, d, iif))
                    # nobody from outside reaches the device, new or with a forged ct mark of «directly»
                    for ct, ctm in (("new", 0), ("established", 0x4b000201)):
                        pk = {"saddr": DSTS["pub"], "daddr": a6, "iif": "eth0", "l4": "tcp", "ct": ct, "ctmark": ctm}
                        self.assertEqual(send(w, pk), "drop", (seed, d, "inbound", ct))
                    # an established flow of a device no longer live (blocked, removed) never goes on
                    if not live:
                        for ctm in (0x4b000201, 0x4b000301):
                            pk = {"saddr": a6, "daddr": DSTS["pub"], "iif": IFACE[d["kind"]], "l4": "udp",
                                  "ct": "established", "ctmark": ctm}
                            self.assertEqual(send(w, pk), "drop", (seed, d, "stale"))
                self.assertEqual(w["aaaa"] - set([""]), want_aaaa, (seed, p))
                # gw_cap6 alone (the input hook, a layer of its own): a device reaches of the node only ICMPv6 and a
                # transparent socket of TPROXY6 by the mark of an xray exit (REV-3317-V6T-V1 С-1)
                self.assertIn("gw_cap6", w["chains"], seed)
                for d in devs[:3]:
                    base = {"saddr": a6_of(pfx, d["kind"], d["ip4"]), "daddr": OUT6, "iif": IFACE[d["kind"]],
                            "ct": "new", "ctmark": 0}
                    for l4, mark, sock, want in (("tcp", 0, False, "drop"), ("udp", 0, False, "drop"),
                                                 ("tcp", 0x301, False, "drop"), ("tcp", 0x201, True, "drop"),
                                                 ("tcp", 0x301, True, "return"), ("icmpv6", 0, False, "return")):
                        pk = dict(base, l4=l4, mark=mark, sock=sock)
                        self.assertEqual(run_chain(w["chains"]["gw_cap6"], pk, w), want, (seed, d, l4, mark, sock))
                # gw_fwd6 alone (a layer of its own, whatever gw_tun6 let through): only «directly» is forwarded
                for d in devs[:3]:
                    for m in (0, 0x102, R_A, 0x200, 0x202, 0x2fe, 0x301, R_X, 0x2fc, 0x2ff, 0x201):
                        pk = {"saddr": a6_of(pfx, d["kind"], d["ip4"]), "daddr": DSTS["pub"], "iif": IFACE[d["kind"]],
                              "l4": "tcp", "ct": "established", "ctmark": 0x4b000000 | m, "mark": m}
                        v = run_chain(w["chains"]["gw_fwd6"], pk, w)
                        self.assertEqual(v, "accept" if m == 0x201 else "reject" if m == 0x2fc else "drop", (seed, m))
                seen["aaaa"] += len(want_aaaa)
        for k, n in seen.items():                       # the random plans did reach every outcome
            self.assertGreater(n, 0, (k, seen))
