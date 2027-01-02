"""The case of the tests of V6T step V2 (gw/v6route.py, gw/v6sys.py): the node of ``V6Case`` with an IPv6 side of
``ip`` (``FakeIp6``: ``ip -6 rule``, the tables, ``route get`` through the rules, the addresses), ip6tables, the
sysctl of IPv6 — and the kernel's purge of the routes learned from RA when ``all.forwarding`` is written 1 on an
interface whose accept_ra is not 2 (``addrconf_fixup_forwarding`` -> ``rt6_purge_dflt_routers``)."""

import ipaddress
import os

from kaskad import paths
from tests.fakes_gw import FakeIp
from tests.fakes_nft import FakeIptables
from tests.gw.test_v6cap import put
from tests.gw.v6t_case import OUT6, V6Case

RA_ROUTE = "default via fe80::1 dev eth0 proto ra metric 1024 expires 1700sec hoplimit 64 pref medium"
STATIC_ROUTE = "default via fe80::1 dev eth0 proto static metric 1024 pref medium"
ADDR_DYN = "%s/64 scope global dynamic mngtmpaddr noprefixroute \\       valid_lft 86000sec preferred_lft 14000sec" % OUT6
ADDR_STATIC = "%s/64 scope global \\       valid_lft forever preferred_lft forever" % OUT6
ADDR_DHCP = "%s/128 scope global \\       valid_lft 86000sec preferred_lft 14000sec" % OUT6


class FakeIp6(FakeIp):
    """``ip -6 …`` of the fake node; the links are those of the IPv4 side (kgw0 is made there)."""

    def __init__(self, ip4):
        self.ip4 = ip4
        self.rules = [(0, "from all lookup local"), (32766, "from all lookup main")]
        self.routes = {"main": [RA_ROUTE], "local": []}
        self.addrs = {"eth0": [ADDR_DYN]}
        self.calls = []
        self.refuse = set()                  # ("rule", "add") … — the kernel says no

    @property
    def links(self):
        return self.ip4.links

    def _table_routes(self, table):
        rs = list(self.routes.get(table, []))
        if table == "local":
            for name, lines in self.addrs.items():
                rs += ["local %s dev %s proto kernel metric 0 pref medium" % (ln.split()[0].split("/")[0], name)
                       for ln in lines]
        return rs

    def _lookup(self, table, dst):
        best = None
        for r in self._table_routes(table):
            tok = r.split()
            kind = tok[0] if tok[0] in ("local", "unreachable", "blackhole", "prohibit", "throw") else "unicast"
            pfx = tok[1] if kind != "unicast" else tok[0]
            try:
                net = ipaddress.ip_network("::/0" if pfx == "default" else pfx, strict=False)
            except ValueError:
                continue
            if net.version != 6 or ipaddress.ip_address(dst) not in net:
                continue
            dev = tok[tok.index("dev") + 1] if "dev" in tok[:-1] else None
            if dev is not None and dev != "lo" and dev not in self.links:
                continue
            key = (net.prefixlen, -(int(tok[tok.index("metric") + 1]) if "metric" in tok[:-1] else 0))
            if best is None or key > best[0]:
                best = (key, kind, dev, r)
        return None if best is None else (best[0][0], best[1], best[2], best[3])

    def route_get(self, a):
        args = dict(zip(a[3::2], a[4::2]))
        dst, src, iif = a[2], args.get("from"), args.get("iif")
        mark = int(args.get("mark", "0"), 0)
        if iif not in self.links:
            return 1, "", 'Cannot find device "%s"\n' % iif
        kind, table, dev = self.fib(src, dst, iif, mark)
        if kind in ("unreachable", "blackhole", "prohibit"):
            return 2, "", {"unreachable": "RTNETLINK answers: Network is unreachable\n",
                           "blackhole": "RTNETLINK answers: Invalid argument\n",
                           "prohibit": "RTNETLINK answers: Permission denied\n"}[kind]
        out = ("local " if kind == "local" else "") + "%s from %s dev %s" % (dst, src, dev or "lo")
        if table not in ("main", "254"):
            out += " table %s" % table
        return 0, out + " proto kernel metric 1024 pref medium\n", ""

    @staticmethod
    def _norm(body):
        """The route as ``ip -6 route show`` prints it."""
        text = " ".join(body).replace("::/0", "default")
        if body[:1] in (["local"], ["unreachable"]) and " dev " not in " %s " % text:
            text += " dev lo"
        return text + " metric 1024 pref medium"

    def __call__(self, argv, input):
        self.calls.append(list(argv))
        a = [x for x in argv[1:] if x not in ("-6", "-o")]
        if tuple(a[:2]) in self.refuse:
            return 2, "", "RTNETLINK answers: Operation not permitted\n"
        if a[:2] == ["rule", "show"]:
            return 0, "".join("%d:\t%s\n" % r for r in self.ordered()), ""
        if a[:2] == ["rule", "add"]:
            pref, text = self._rule_spec(a[2:])
            if pref is None:
                pref = self.default_pref()
            if (pref, text) in self.rules:
                return 2, "", "RTNETLINK answers: File exists\n"
            self.rules.append((pref, text))
            return 0, "", ""
        if a[:2] == ["rule", "del"]:
            pref, text = self._rule_spec(a[2:])
            for r in self.ordered():
                if r[1] == text and (pref is None or r[0] == pref):
                    self.rules.remove(r)
                    return 0, "", ""
            return 2, "", "RTNETLINK answers: No such file or directory\n"
        if a[:2] == ["route", "get"]:
            return self.route_get(a)
        if a[:3] == ["route", "show", "table"]:
            return 0, "".join(x + "\n" for x in self.routes.get(a[3], [])), ""
        if a[:3] == ["route", "show", "default"]:
            return 0, "".join(x + "\n" for x in self.routes.get("main", []) if x.startswith("default ")), ""
        if a[:2] in (["route", "add"], ["route", "del"]):
            spec = a[2:]
            t = spec[spec.index("table") + 1] if "table" in spec else "main"
            body = [x for i, x in enumerate(spec) if not (x == "table" or (i > 0 and spec[i - 1] == "table"))]
            text = self._norm(body)
            rs = self.routes.setdefault(t, [])
            same = [r for r in rs if r.split()[:2] == text.split()[:2]]
            if a[1] == "add":
                if same:
                    return 2, "", "RTNETLINK answers: File exists\n"
                rs.append(text)
                return 0, "", ""
            if not same:
                return 2, "", "RTNETLINK answers: No such process\n"
            rs.remove(same[0])
            return 0, "", ""
        if a[:2] == ["addr", "show"]:
            out = []
            for name, lines in self.addrs.items():
                idx = self.links[name]["idx"] if name in self.links else 9
                out += ["%d: %s    inet6 %s" % (idx, name, ln) for ln in lines]
            return 0, "".join(x + "\n" for x in out), ""
        return 1, "", "fake ip -6 does not understand %r\n" % (argv,)

    def purge_ra(self, accept_ra):
        """The kernel on ``all.forwarding = 1``: the routes learned from RA go on every interface whose accept_ra is
        not 2 (``accept_ra``: name -> value)."""
        def keep(r):
            tok = r.split()
            dev = tok[tok.index("dev") + 1] if "dev" in tok[:-1] else None
            return not ("proto ra" in r and accept_ra(dev) != "2")
        self.routes["main"] = [r for r in self.routes["main"] if keep(r)]


class RouteCase(V6Case):
    """V6Case + FakeIp6 + ip6tables + the sysctl of IPv6 (forwarding 0, eth0 accept_ra 1: a VPS with SLAAC)."""

    def setUp(self):
        super().setUp()
        r = self.w.runner
        self.ip6 = FakeIp6(self.w.ip)
        r._handlers.insert(0, (["ip", "-6"], self.ip6))
        self.ipt6 = FakeIptables()
        r.on(["ip6tables"], self.ipt6)
        r.binaries.add("ip6tables")
        self.w.sysctl.values.update({"net.ipv6.conf.all.forwarding": "0", "net.ipv6.conf.eth0.accept_ra": "1"})
        orig = self.w.sysctl

        def sysctl(argv, inp):
            res = orig(argv, inp)
            if argv[1:2] == ["-w"] and argv[2] == "net.ipv6.conf.all.forwarding=1" and res[0] == 0:
                self.ip6.purge_ra(lambda dev: orig.values.get("net.ipv6.conf.%s.accept_ra" % dev))
            return res
        r._handlers.insert(0, (["sysctl"], sysctl))
        put("/sys/class/net/eth0/ifindex", "2\n")

    def networkd(self, iface="eth0", idx=2, netfile="10-netplan-eth0.network", state="configured"):
        """systemd-networkd installed and managing ``iface`` with ``netfile`` (its state file of the link)."""
        for p in paths.networkd_bins()[:1]:
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, "w") as f:
                f.write("#!/bin/sh\n")
        put("/sys/class/net/%s/ifindex" % iface, "%d\n" % idx)
        put("/run/systemd/netif/links/%d" % idx, "# This is private data. Do not parse.\nADMIN_STATE=%s\n"
            "OPER_STATE=routable\nNETWORK_FILE=/run/systemd/network/%s\n" % (state, netfile))

    def ours6(self):
        return [(p, t) for p, t in self.ip6.ordered() if p not in (0, 32766)]

    def sysctl_writes(self):
        return [a[2] for a, _ in self.w.runner.calls if a[:2] == ["sysctl", "-w"] and "ipv6" in a[2]]

    def on_state(self, **kw):
        st = self.v6_on(**kw)
        self.probes(self.fresh(self.vid))
        return st

    def prefix(self, st):
        from kaskad.gw import v6net
        return v6net.prefix(st)
