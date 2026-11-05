"""3.3.7.17 Ш1 — выдача по адресам (k3/handoff/SPEC-R4-mip-2026-11-02.md §3, §5.1, §7 «Ш1»; договор
k3/handoff/briefs/CONTRACT-3317-give.md).

Что проверяется:
* действующая выдача (``give.pool``): «выдаётся только принимаемое», пропавший адрес — без него, всё пропало —
  один адрес для устройств, нет кэша — так же; адрес для устройств — домен с A-записью (REV З-5), ``dns_unknown``,
  ``same64``;
* микс (HRW): 200 пользователей на [A, B] — обе доли, +C — переезжают ≤ 45 % и только на C, −B — только его;
* номера: постоянны, не переиспользуются; state 3.3.7.15 — IPv6 = 1; номер, занятый после ``set_give6`` старой
  версии (придирка 8); предел реестра;
* таблица протоколов §3.8 при миксе; ``give = null`` — адрес для устройств у каждого вида; разворот строк §3.2;
  закрепления и их проверка; «Что изменится»;
* записи ``mip.set_role`` / ``set_give`` / ``reset_roles`` на узле (A — маршрута, B — второй): роль «выдавать»,
  отказы ``no_route``, ``host_role``, ``address_not_here``, 409 со списком устройств, ``via_out`` с теми же кодами,
  что ``set_in`` (REV С-1), IPv6 — ``via6_out``; ``dry`` ничего не пишет;
* строки журнала «выдаваемый адрес пропал / вернулся» (``mip.plan`` → ``gone_state`` → ``tell``).

Адреса документации (192.0.2.0/24, 2001:db8::/32) считаются публичными подменой ``is_public4`` / ``is_public6``, как в
tests/test_r15_addr6.py; узел с fake-машиной — адреса tests/test_mip_s34 (85.143.0.x)."""

import copy
import ipaddress
import json
import os
import unittest
from unittest import mock

from kaskad import errors, paths, state, util
from kaskad.errors import ConflictError, KaskadError
from kaskad.gw import addresses as A
from kaskad.gw import give, issued, mip, model
from tests.test_mip_s34 import A_IP, B_IP, Node, two_addresses
from tests.test_r15_in6 import Node6

DOC4 = ipaddress.IPv4Network("192.0.2.0/24")
DOC6 = ipaddress.IPv6Network("2001:db8::/32")
HA, HB, HC = "192.0.2.10", "192.0.2.20", "192.0.2.30"
X6, Y6, Z6 = "2001:db8:10::5", "2001:db8:10::7", "2001:db8:30::a3f"


def doc_public(case):
    real4 = A.is_public4

    def pub4(ip):
        a = A._v4(ip)
        return a is not None and (a in DOC4 or real4(ip))

    def pub6(ip):
        a = A._v6(ip)
        return a is not None and (a.is_global or a in DOC6)
    for name, fn in (("is_public4", pub4), ("is_public6", pub6)):
        p = mock.patch.object(A, name, fn)
        p.start()
        case.addCleanup(p.stop)


def cache(v4=(HA, HB, HC), v6=(), route=HA, bad=()):
    """A cache of «Адреса сервера»: IPv4 ``v4`` on eth0 (``bad`` — an answer leaves by another device), IPv6 ``v6``
    on eth0 with a way out and the echo seeing each as itself."""
    r = {"dev": "eth0", "via": "192.0.2.1", "src": route}
    ways = dict((ip, dict(r) if ip not in bad else {"dev": "eth1", "via": "198.51.100.1", "src": ip}) for ip in v4)
    return {"at": 1, "route": r, "addrs": [{"ip": ip, "prefix": 24, "iface": "eth0", "v": 4} for ip in v4],
            "nat": [], "ways": ways,
            "addresses6": [{"ip": ip, "iface": "eth0", "prefix": 64, "route_ok6": True, "echo6": ip} for ip in v6]}


def st_of(host=HA, give_=None, nums=None, in4=None, in6=None, users=(), devices=(), site=None, ugroups=None):
    a = {}
    if give_ is not None:
        a["give"] = give_
    if nums is not None:
        a["nums"] = nums
    if in4 is not None:
        a["in"] = {"*": list(in4)}
    if in6 is not None:
        a["in6"] = {"*": list(in6)}
    g = {"host": host, "users": [dict(u) for u in users], "devices": [dict(d) for d in devices]}
    if a:
        g["addresses"] = a
    if ugroups is not None:
        g["ugroups"] = {"items": ugroups}
    out = {"gateway": g}
    if site is not None:
        out["site"] = site
    return out


def items(*pairs):
    return {"items": [{"ip": ip, "n": n} for ip, n in pairs]}


def user(i):
    return {"id": "u-%08x" % i, "name": "П%d" % i}


def dev(i, uid=None, access=("wg",), **kw):
    d = {"id": "d-%08x" % i, "user": uid or "u-%08x" % i, "name": "Д%d" % i, "access": list(access)}
    d.update(kw)
    return d


def ids(els):
    return [e["id"] for e in els]


class Pure(unittest.TestCase):
    def setUp(self):
        doc_public(self)


# ── §3.4: действующая выдача ────────────────────────────────────────────────

class PoolTest(Pure):
    def test_only_what_is_taken_is_given(self):
        st = st_of(give_=items((HA, 1), (HB, 2)), in4=[HA])
        self.assertEqual(ids(give.pool(st, cache())["v4"]), [HA])                       # B not taken: not given
        st = st_of(give_=items((HA, 1), (HB, 2)))
        self.assertEqual(ids(give.pool(st, cache())["v4"]), [HA, HB])
        self.assertEqual(ids(give.pool(st, cache(v4=(HA,)))["v4"]), [HA])               # B gone: without it
        self.assertEqual(ids(give.pool(st, cache(v4=()))["v4"]), [HA])                  # all gone: the host
        self.assertEqual(ids(give.pool(st, None)["v4"]), [HA])                          # no cache: the host
        self.assertEqual(ids(give.pool(st, cache(bad=(HB,)))["v4"]), [HA])              # another way out
        why = dict((e["ip"], e["why"]) for e in give.items_of(st, cache(v4=(HA,))))
        self.assertEqual(why, {HA: None, HB: "gone"})
        why = dict((e["ip"], e["why"]) for e in give.items_of(st_of(give_=items((HB, 2)), in4=[HA]), cache()))
        self.assertEqual(why[HB], "off")
        self.assertEqual(dict((e["ip"], e["why"]) for e in give.items_of(st, cache(bad=(HB,))))[HB], "no_route")

    def test_never_empty_and_null_is_one_address(self):
        for st in (st_of(), st_of(give_={}), st_of(give_={"items": "x"}), st_of(give_=items(("10.0.0.1", 1)))):
            p = give.pool(st, cache())
            self.assertEqual((ids(p["v4"]), p["v6"], p["warn"]), ([HA], [], []))
            self.assertTrue(p["host"]["host"])

    def test_the_host_domain_is_one_member(self):
        """REV З-5: the IPv4 of the A record of the host's domain is the address for devices, never a second share."""
        site = {"domain": "example.com", "dns": {"a": [HA]}}
        st = st_of(host="example.com", give_=items((HA, 1), (HB, 2)), site=site)
        p = give.pool(st, cache())
        self.assertEqual(ids(p["v4"]), ["host:example.com", HB])
        self.assertEqual(p["warn"], [])
        self.assertTrue(give.is_host(st, HA) and not give.is_host(st, HB))
        self.assertEqual(give.role(st, cache(), HA), "give")
        self.assertEqual(dict((e["ip"], e["why"]) for e in give.items_of(st, cache()))[HA], "host_dns")
        st = st_of(host="example.com", give_=items((HA, 1), (HB, 2)), site={"domain": "example.com"})
        p = give.pool(st, cache())                                                      # A records not known
        self.assertEqual((ids(p["v4"]), p["warn"]), (["host:example.com", HA, HB], ["dns_unknown"]))

    def test_the_records_of_another_domain_are_not_the_host(self):
        """REV-3317-Sh1 С-1: the A records of the site's domain say nothing of a host on another name."""
        st = st_of(host="vpn.example.org", give_=items((HA, 1), (HB, 2)),
                   site={"domain": "example.com", "dns": {"a": [HB]}})
        p = give.pool(st, cache())
        self.assertFalse(give.is_host(st, HB))
        self.assertEqual((ids(p["v4"]), p["warn"]), (["host:vpn.example.org", HA, HB], ["dns_unknown"]))
        self.assertEqual(dict((e["ip"], e["why"]) for e in give.items_of(st, cache()))[HB], None)
        st["site"]["domain"] = "VPN.example.org."                                        # the same name, written so
        self.assertTrue(give.is_host(st, HB))

    def test_ipv6_by_the_rules_of_give6_and_one_64(self):
        st = st_of(give_=items((X6, 1), (Y6, 2), (Z6, 3)))
        m = cache(v6=(X6, Y6, Z6))
        m["addresses6"][2]["deprecated"] = True
        p = give.pool(st, m)
        self.assertEqual((ids(p["v6"]), p["warn"]), ([X6, Y6], ["same64"]))             # Z6 deprecated
        self.assertEqual(ids(give.pool(st_of(give_=items((X6, 1)), in6=[]), m)["v6"]), [])
        self.assertEqual(give.pool(st_of(give_=items((X6, 1), (Z6, 3))), cache(v6=(X6, Z6)))["warn"], [])


# ── микс: HRW по пользователю ───────────────────────────────────────────────

class MixTest(Pure):
    def test_shares_move_only_to_the_new_one_and_from_the_gone_one(self):
        uids = ["u-%08x" % i for i in range(200)]

        def share(*extra):
            st = st_of(give_=items((HA, 1), *extra))
            p = give.pool(st, cache())
            return dict((u, give.user4(p, "mix", u)["ip"]) for u in uids)
        ab = share((HB, 2))
        self.assertEqual(sorted(set(ab.values())), sorted([HA, HB]))
        self.assertTrue(30 <= sum(1 for v in ab.values() if v == HB) <= 170, "both shares")
        abc = share((HB, 2), (HC, 3))
        moved = [u for u in uids if abc[u] != ab[u]]
        self.assertTrue(moved and len(moved) <= 90, len(moved))                          # ≤ 45 %
        self.assertEqual(set(abc[u] for u in moved), {HC})                              # only to C
        ac = share((HC, 3))
        self.assertEqual([u for u in uids if ac[u] != abc[u] and abc[u] != HB], [])      # only B's users moved
        self.assertTrue(all(ac[u] != HB for u in uids))

    def test_the_mode(self):
        st = st_of(give_=dict(items((HA, 1), (HB, 2)), mode="one"))
        p = give.pool(st, cache())
        self.assertEqual(set(give.user4(p, give.mode(st), "u-%08x" % i)["ip"] for i in range(50)), {HA})
        self.assertEqual((give.mode(st_of()), give.mode_src(st_of())), ("mix", "default"))
        self.assertEqual(give.mode(st_of(give_={"mode": "rotate"})), "mix")             # a later version's: soft
        self.assertEqual(give.v6_server(st_of()), ("off", "auto"))
        self.assertEqual(give.v6_server(st_of(give_=items((X6, 1)))), ("on", "auto"))   # Р-6: as 3.3.7.15
        self.assertEqual(give.v6_server(st_of(give_=dict(items((X6, 1)), v6="off"))), ("off", "own"))


# ── §3.3: номера ────────────────────────────────────────────────────────────

class NumsTest(Pure):
    def test_never_given_again(self):
        a = {}
        mip._put_give(a, [HA, HB])
        self.assertEqual(a["nums"], {"next": 3, "items": [{"ip": HA, "n": 1}, {"ip": HB, "n": 2}]})
        mip._put_give(a, [HA])                                                           # −B
        mip._put_give(a, [HA, HC])                                                       # +C: 3, never 2
        self.assertEqual(a["give"], items((HA, 1), (HC, 3)))
        self.assertEqual(give.num_of(mip._st_of(a), HB), 2)                             # B keeps its number
        mip._put_give(a, [HA, HC, HB])
        self.assertEqual(a["give"], items((HA, 1), (HB, 2), (HC, 3)))

    def test_state_of_3_3_7_15(self):
        st = st_of(give_=items((X6, 1)))
        self.assertEqual(give.nums(st), {"next": 2, "items": [{"ip": X6, "n": 1}]})
        a = copy.deepcopy(st["gateway"]["addresses"])
        mip._put_give(a, [X6, HB])
        self.assertEqual(a["give"], items((X6, 1), (HB, 2)))

    def test_a_number_taken_after_an_old_set_give6(self):
        """Придирка 8: ``nums`` {A6: 1}, ``give.items`` after ``set_give6`` of 3.3.7.16 — B6 with ``n = 1``."""
        st = st_of(give_=items((Y6, 1)), nums={"next": 2, "items": [{"ip": X6, "n": 1}]})
        self.assertEqual((give.num_of(st, X6), give.num_of(st, Y6)), (1, None))
        p = give.pool(st, cache(v6=(X6, Y6)))
        self.assertEqual([(e["ip"], e["n"]) for e in p["v6"]], [(Y6, None)])            # given, no number
        self.assertEqual(give.lines(st, cache(v6=(X6, Y6)), dev(1), "n:1", "wg")[0][1], "addr_off")
        a = copy.deepcopy(st["gateway"]["addresses"])
        mip._put_give(a, [Y6])
        self.assertEqual((a["give"], a["nums"]["next"]), (items((Y6, 2)), 3))            # the next write: next
        self.assertEqual(a["nums"]["items"], [{"ip": X6, "n": 1}, {"ip": Y6, "n": 2}])

    def test_the_registry_has_a_limit_and_reads_softly(self):
        a = {"nums": {"next": 70, "items": [{"ip": "192.0.2.%d" % (i + 100), "n": i + 1} for i in range(64)]}}
        mip._put_give(a, [HA], here=["192.0.2.100"])
        self.assertEqual(len(a["nums"]["items"]), 64)
        self.assertEqual(a["nums"]["next"], 71)
        left = [x["ip"] for x in a["nums"]["items"]]
        self.assertIn("192.0.2.100", left)                                               # on the machine: kept
        self.assertNotIn("192.0.2.101", left)                                            # the oldest one gone
        bad = {"next": "x", "items": [{"ip": HA, "n": 0}, {"ip": "nope", "n": 2}, {"ip": HB, "n": 2},
                                      {"ip": HC, "n": 2}, "x"]}
        self.assertEqual(give.nums(st_of(nums=bad)), {"next": 3, "items": [{"ip": HB, "n": 2}]})


# ── §3.8: что берёт протокол ────────────────────────────────────────────────

class KindsTest(Pure):
    def setUp(self):
        super().setUp()
        self.st = st_of(give_=items((HA, 1), (HB, 2)), users=[user(i) for i in range(40)])
        self.m = cache()
        self.p = give.pool(self.st, self.m)
        uid = next(u["id"] for u in self.st["gateway"]["users"] if give.user4(self.p, "mix", u["id"])["ip"] == HB)
        self.d = dev(1, uid)

    def ep(self, kind, **k):
        p = give.pool(self.st, self.m)
        p["_k"] = dict({"tls": False, "hy2dom": False, "reply": set(), "ocdom": False, "src6": None}, **k)
        return give.endpoint(self.st, self.m, self.d, kind, p)

    def test_the_table_under_the_mix(self):
        for kind in ("wg", "awg3", "openvpn", "l2tp", "pptp", "socks5", "vless", "hy2", "ocserv"):
            self.assertEqual((kind, self.ep(kind)["ip"], self.ep(kind)["by"]), (kind, HB, "mix"))
        for kind, k, code in (("ikev2", {}, "cert_host"), ("sstp", {}, "cert_host"),
                              ("vless", {"tls": True}, "tls_name"), ("hy2", {"hy2dom": True}, "hy2_domain"),
                              ("hy2", {"reply": {"hy2"}}, "route_only"), ("awg2", {"reply": {"awg2"}}, "route_only"),
                              ("ocserv", {"ocdom": True}, "cert_host"), ("nope", {}, None)):
            got = self.ep(kind, **k)
            self.assertEqual((kind, got["ip"], got["by"], got["why"]), (kind, HA, "host", code))

    def test_give_null_is_the_host_for_every_kind(self):
        st = st_of(users=[user(1)])
        for kind in model.INBOUND_KINDS:
            got = give.endpoint(st, self.m, dev(1), kind)
            self.assertEqual((kind, got["ip"], got["host"]), (kind, HA, True))
        self.assertEqual(give.endpoint(st, None, dev(1), None)["by"], "mix")

    def test_the_signatures_of_the_contract(self):
        """REV-3317-Sh3 Б1: the readers take the pool by the keyword ``pool=`` (CONTRACT-3317-give §3)."""
        p = give.pool(self.st, self.m)
        self.assertEqual(give.endpoint(self.st, self.m, self.d, "wg", pool=p)["ip"], HB)
        self.assertEqual(give.pin_of(self.st, self.m, self.d, pool=p)["el"], None)
        self.assertEqual(give.lines(self.st, self.m, self.d, "main", "wg", pool=p)[0][0]["ip"], HB)
        self.assertEqual(give.twin(self.st, self.m, self.d, "wg", pool=p), (None, None))
        self.assertIsNone(give.takes(self.st, self.m, "wg", p["v4"][1], pool=p))
        self.assertEqual(give.v6_of(self.st, self.d, pool=p)["level"], "server")
        self.assertEqual(give.notes(self.st, self.m, pool=p), give.notes(self.st, self.m))
        # REV-3317-Sh3 З1: one rule of a pin for the giving and the card; an IPv6 acts at a device only
        self.assertEqual(give.pin_el(self.st, self.m, "user", "host", pool=p), p["host"])
        self.assertEqual(give.pin_el(self.st, self.m, "device", "n:2", pool=p)["ip"], HB)
        self.assertIsNone(give.pin_el(self.st, self.m, "device", "n:77", pool=p))
        e6 = dict(p["v4"][1], n=9, fam=6, ip=X6, id=X6)
        p6 = dict(p, v6=[e6])
        self.assertEqual(give.pin_el(self.st, self.m, "device", "n:9", pool=p6), e6)
        for level in ("user", "ugroup"):
            self.assertIsNone(give.pin_el(self.st, self.m, level, "n:9", pool=p6), level)
        # a stand-in for ``give.pool`` acts inside the module too (the readers' ``pool=`` hides the name)
        with mock.patch.object(give, "pool", lambda st, m: dict(p, v4=[p["host"]])):
            self.assertEqual(give.endpoint(self.st, self.m, self.d, "wg")["ip"], HA)

    def test_the_notes_of_a_write(self):
        st = st_of(give_=items((HA, 1), (HB, 2)))
        p = give.pool(st, self.m)
        p["_k"] = {"tls": False, "hy2dom": False, "reply": set(), "ocdom": False, "src6": None}
        with mock.patch.object(model, "enabled_kinds", lambda st: ["wg", "ikev2", "sstp"]):
            got = give.notes(st, self.m, p)
            self.assertEqual(len(got), 1)
            self.assertIn("IKEv2", got[0])
            self.assertEqual(give.notes(st_of(), self.m), [])                            # one address: nothing to say
        e = give.later("weight")
        self.assertEqual((e.code, e.data["field"]), (errors.USAGE, "weight"))
        self.assertIn("пока не поддерживается", str(e))                               # REV-release-3316 П-1

    def test_ipv6_is_taken_by_some(self):
        st = st_of(give_=items((HA, 1), (X6, 2)))
        m = cache(v6=(X6,))
        p = give.pool(st, m)
        p["_k"] = {"tls": False, "hy2dom": False, "reply": {"hy2"}, "ocdom": False, "src6": None}
        x = p["v6"][0]
        self.assertEqual([(k, give.takes(st, m, k, x, p)) for k in ("wg", "vless", "openvpn", "l2tp", "hy2")],
                         [("wg", None), ("vless", None), ("openvpn", "v6_kind"), ("l2tp", "v6_kind"),
                          ("hy2", "route_only")])
        p["_k"]["src6"] = X6
        self.assertIsNone(give.takes(st, m, "hy2", x, p))                                # the source of the route


# ── §3.2: разворот строки, закрепления ──────────────────────────────────────

class LinesTest(Pure):
    def setUp(self):
        super().setUp()
        self.m = cache(v6=(X6,))

    def lines(self, st, addr, kind="wg", d=None):
        return [(e["ip"] or e["id"], why) for e, why in give.lines(st, self.m, d or dev(1), addr, kind)]

    def test_rows(self):
        st = st_of(give_=dict(items((HA, 1), (HB, 2), (X6, 3)), mode="one"), users=[user(1)])
        self.assertEqual(self.lines(st, "main"), [(HA, None)])
        self.assertEqual(self.lines(st, "host"), [(HA, None)])
        self.assertEqual(self.lines(st, "n:2"), [(HB, None)])
        self.assertEqual(self.lines(st, "n:3"), [(X6, None)])
        self.assertEqual(self.lines(st, "n:3", "openvpn"), [(HA, "v6_kind")])
        self.assertEqual(self.lines(st, "n:9"), [(HA, "addr_none")])
        self.assertEqual(self.lines(st, "all"), [(HA, None), (HB, None), (X6, None)])
        self.assertEqual(self.lines(st, "all", "openvpn"), [(HA, "v6_kind"), (HB, None)])
        self.assertEqual(self.lines(st, "v6"), [(X6, None)])
        self.assertEqual(self.lines(st, "v6", "l2tp"), [(HA, "v6_kind")])
        self.assertEqual(self.lines(st, "x:1"), [(HA, "next_version")])
        st["gateway"]["addresses"]["give"]["mode"] = "all"
        self.assertEqual(self.lines(st, "main"), [(HA, None), (HB, None)])               # «all»: every IPv4
        st["gateway"]["addresses"]["give"]["v6"] = "off"
        self.assertEqual(self.lines(st, "all"), [(HA, None), (HB, None)])               # REV З-4
        st["gateway"]["addresses"]["in"] = {"*": [HA]}
        self.assertEqual(self.lines(st, "n:2"), [(HA, "addr_off")])
        st["gateway"]["addresses"].pop("in")
        self.m = cache(v4=(HA,), v6=(X6,))
        self.assertEqual(self.lines(st, "n:2"), [(HA, "addr_gone")])

    def test_pins_and_twins(self):
        ug = [{"id": "ug-000001", "name": "Г", "users": ["u-00000001"], "cfg": {"addr": {"pin": "n:2"}}}]
        st = st_of(give_=items((HA, 1), (HB, 2), (X6, 3)), users=[user(1)], ugroups=ug)
        d = dev(1)
        self.assertEqual(give.endpoint(st, self.m, d, "wg")["ip"], HB)                   # the group's pin
        self.assertEqual(give.pin_of(st, self.m, d)["level"], "ugroup")
        d6 = dev(1, cfg={"addr": {"pin": "n:3", "v6": "off"}})
        self.assertEqual(self.lines(st, "main", d=d6), [(X6, None), (HB, None)])         # IPv6 first, then IPv4
        self.assertEqual(give.endpoint(st, self.m, d6, "openvpn")["ip"], HB)            # v6_kind: the next level
        self.assertEqual(give.twin(st, self.m, d6, "wg"), (None, None))                  # v6 off
        self.assertEqual(give.twin(st, self.m, dev(1), "wg")[0]["ip"], X6)               # Р-6: on with an IPv6
        self.assertEqual(give.twin(st, self.m, dev(1), "openvpn"), (None, "v6_kind"))
        on = dev(1, cfg={"addr": {"v6": "on"}})
        self.assertEqual(give.twin(st_of(users=[user(1)]), self.m, on, "wg"), (None, "no_v6"))
        self.assertEqual(give.twin(st_of(users=[user(1)]), self.m, dev(1), "wg"), (None, None))
        st["gateway"]["addresses"]["in"] = {"*": [HA]}                                  # B not taken: pin_off
        got = give.endpoint(st, self.m, d, "wg")
        self.assertEqual((got["ip"], got["why"]), (HA, "pin_off"))
        self.assertEqual(give.v6_of(st, d6), {"value": "off", "level": "device"})
        self.assertEqual(give.own({"cfg": {"addr": {"pin": "n:2\n", "v6": "yes"}}}), {})  # fullmatch, soft

    def test_check_pin(self):
        st = st_of(give_=items((HA, 1), (HB, 2), (X6, 3)), nums={"next": 5, "items": [{"ip": HC, "n": 4}]})
        self.assertEqual(give.check_pin(st, self.m, "user", "n:2"), [])
        self.assertEqual(give.check_pin(st, self.m, "user", "host"), [])
        for tok, level, reason in (("n:4", "user", "pin_none"), ("n:9", "device", "pin_none"),
                                   ("n:3", "user", "pin6_level"), ("n:3", "ugroup", "pin6_level"),
                                   ("n:2\n", "user", None), ("a2", "user", None), (5, "user", None)):
            with self.subTest(tok):
                with self.assertRaises(KaskadError) as c:
                    give.check_pin(st, self.m, level, tok)
                self.assertEqual(c.exception.code, errors.USAGE)
                self.assertEqual(getattr(c.exception, "data", {}).get("reason") if reason else None, reason)
        self.assertEqual(len(give.check_pin(st, self.m, "device", "n:3")), 1)            # IPv6: to confirm
        self.m["addresses6"][0].update(dynamic=True, valid_lft=86000)
        self.assertEqual(len(give.check_pin(st, self.m, "device", "n:3")), 2)            # SLAAC: one more line


# ── «Что изменится» ─────────────────────────────────────────────────────────

class ChangesTest(Pure):
    def setUp(self):
        super().setUp()
        import shutil
        import tempfile
        self.dir = tempfile.mkdtemp(prefix="k3-3317-")
        self.addCleanup(shutil.rmtree, self.dir, True)
        p = mock.patch.object(paths, "gw_var_dir", lambda: self.dir)
        p.start()
        self.addCleanup(p.stop)
        self.users = [user(i) for i in range(30)]
        self.devs = [dev(i, access=("wg", "ikev2")) for i in range(30)]

    def test_one_to_mix_and_back(self):
        one = st_of(give_=dict(items((HA, 1), (HB, 2)), mode="one"), users=self.users, devices=self.devs)
        mix = copy.deepcopy(one)
        mix["gateway"]["addresses"]["give"]["mode"] = "mix"
        ch = give.changes(one, mix, cache())
        on_b = [d["device"]["id"] for d in ch["addr"]]
        self.assertTrue(on_b)
        self.assertEqual([a["after"] for a in ch["addr"]][0], {"n": 2, "fam": 4})
        self.assertEqual([(r["device"]["id"], r["kinds"], r["hard"]) for r in ch["reissue"]],
                         [(i, ["wg"], False) for i in on_b])                             # IKEv2 stays on A
        self.assertEqual(give.changes(mix, mix, cache()), {"addr": [], "reissue": []})
        d = next(x for x in self.devs if x["id"] == on_b[0])
        util.atomic_write(issued.path(), json.dumps({d["id"]: {"wg": {"ip": HB, "n": 2, "at": 1}}}))
        back = give.changes(mix, one, cache())
        self.assertIn(d["id"], [r["device"]["id"] for r in back["reissue"]])            # the file on B, now A
        off = copy.deepcopy(mix)
        off["gateway"]["addresses"]["in"] = {"*": [HA]}
        got = [r for r in give.changes(mix, off, cache())["reissue"] if r["device"]["id"] == d["id"]]
        self.assertEqual((got[0]["kinds"], got[0]["hard"]), (["wg"], True))              # B not taken: hard
        self.assertEqual(issued.devices_on(off, HB),
                         [{"device": {"id": d["id"], "name": d["name"]},
                           "user": {"id": d["user"], "name": model.find_user(off, d["user"])["name"]},
                           "kinds": ["wg"]}])
        self.assertEqual(issued.of(off, d["id"], "ikev2"), None)


# ── записи на узле ──────────────────────────────────────────────────────────

class RoleNode(Node):
    def setUp(self):
        super().setUp()
        self.ok("gw", "addresses", "in", A_IP)                                           # B not taken yet

    def addr(self):
        return state.load()["gateway"].get("addresses") or {}

    def edit(self, fn):
        with state.locked():
            st = state.load()
            fn(st)
            state.save(st)

    def put_device(self, uid="u-3317aaaa", did="d-3317aaaa"):
        def f(st):
            st["gateway"].setdefault("users", []).append({"id": uid, "name": "Мама"})
            st["gateway"].setdefault("devices", []).append({"id": did, "user": uid, "name": "Телефон",
                                                            "access": ["wg"]})
        self.edit(f)
        return did

    def test_give_b(self):
        got = mip.set_role(self.w.runner, B_IP, "give")
        a = self.addr()
        self.assertEqual(a["in"], {"*": [A_IP, B_IP]})                                   # taken by the same write
        self.assertEqual(a["give"], items((A_IP, 1), (B_IP, 2)))                         # Р-4: the host numbered
        self.assertEqual(a["nums"]["next"], 3)
        self.assertEqual((got["n"], got["role"]), (2, "give"))
        self.assertEqual(mip.set_role(self.w.runner, B_IP, "give")["n"], 2)              # again: the same
        self.assertEqual(self.addr()["give"], items((A_IP, 1), (B_IP, 2)))

    def test_refusals(self):
        before = self.addr()
        with mock.patch.object(mip, "route_ok", lambda v, local: local != B_IP):
            with self.assertRaises(ConflictError) as c:
                mip.set_role(self.w.runner, B_IP, "give")
        self.assertEqual(c.exception.data["reason"], "no_route")
        for role in ("reserve", "off"):
            with self.assertRaises(ConflictError) as c:
                mip.set_role(self.w.runner, A_IP, role)
            self.assertEqual(c.exception.data["reason"], "host_role")
        with self.assertRaises(ConflictError) as c:
            mip.set_role(self.w.runner, "85.143.0.99", "give")
        self.assertEqual(c.exception.data["reason"], "address_not_here")
        for ip, role in (("10.0.0.1", "give"), ("example.com", "give"), (B_IP, "maybe")):
            with self.assertRaises(KaskadError) as c:
                mip.set_role(self.w.runner, ip, role)
            self.assertEqual(c.exception.code, errors.USAGE)
        self.assertEqual(self.addr(), before)

    def test_the_host_domain_is_locked(self):
        mip.set_role(self.w.runner, B_IP, "give")

        def f(st):
            st["gateway"]["host"] = "example.com"
            st["site"] = {"domain": "example.com", "dns": {"a": [A_IP]}}
        self.edit(f)
        for role in ("reserve", "off"):
            with self.assertRaises(ConflictError) as c:
                mip.set_role(self.w.runner, A_IP, role)
            self.assertEqual(c.exception.data["reason"], "host_role")
        self.assertEqual(mip.set_role(self.w.runner, B_IP, "reserve", yes=True)["role"], "reserve")

    def test_reserve_with_devices_asks_with_the_list(self):
        mip.set_role(self.w.runner, B_IP, "give")
        did = self.put_device()
        self.edit(lambda st: model.find_device(st, did).update(cfg={"addr": {"pin": "n:2"}}))     # its file — on B
        util.atomic_write(issued.path(), json.dumps({did: {"wg": {"ip": B_IP, "n": 2, "at": 1}}}))
        with self.assertRaises(ConflictError) as c:
            mip.set_role(self.w.runner, B_IP, "reserve")
        d = c.exception.data
        self.assertEqual((d["need"], d["more"]), ("confirm", 0))
        self.assertEqual([(r["device"]["id"], r["kinds"], r["via"]) for r in d["devices"]], [(did, ["wg"], "file")])
        self.assertIn("1 устройство с файлами", d["consequences"][-1])
        self.assertIn(B_IP, self.addr()["give"]["items"][1]["ip"])                       # nothing written
        dry = mip.set_role(self.w.runner, B_IP, "reserve", dry=True)
        self.assertEqual((dry["dry"], len(dry["confirm"])), (True, 1))
        self.assertEqual([r["device"]["id"] for r in dry["changes"]["reissue"]], [did])
        self.assertEqual(self.addr()["give"], items((A_IP, 1), (B_IP, 2)))               # dry: nothing written
        got = mip.set_role(self.w.runner, B_IP, "reserve", yes=True)
        self.assertTrue([w for w in got["warnings"] if "закреплён у 1 устройства" in w], got["warnings"])
        self.assertEqual(self.addr()["give"], items((A_IP, 1)))
        self.assertEqual(self.addr()["in"], {"*": [A_IP, B_IP]})                         # reserve: still taken
        self.assertEqual(got["changes"]["reissue"][0]["hard"], False)

    def test_a_gone_address_leaves_the_give(self):
        mip.set_role(self.w.runner, B_IP, "give")
        two_addresses(self, second=None)                                                 # B gone from the machine
        mip.set_role(self.w.runner, B_IP, "reserve", yes=True)
        self.assertEqual(self.addr()["give"], items((A_IP, 1)))
        with self.assertRaises(ConflictError) as c:
            mip.set_role(self.w.runner, B_IP, "give")
        self.assertEqual(c.exception.data["reason"], "address_not_here")

    def test_off_has_the_locks_of_set_in(self):
        """REV С-1: the same ``local`` / ``env`` as ``set_in`` — the same refusals and warnings."""
        mip.set_role(self.w.runner, B_IP, "give")
        for kw in ({"local": B_IP}, {"local": B_IP, "env": {}}):
            codes = []
            for fn in (lambda: mip.set_role(self.w.runner, B_IP, "off", **kw),
                       lambda: mip.set_in(self.w.runner, [A_IP], **kw)):
                with self.assertRaises(ConflictError) as c:
                    fn()
                codes.append(c.exception.data["reason"])
            self.assertEqual(codes, ["via_out", "via_out"])
        env = {"SSH_CONNECTION": "198.51.100.9 50000 %s 22" % B_IP}
        got = mip.set_role(self.w.runner, B_IP, "off", env=env, yes=True)
        self.assertTrue([w for w in got["warnings"] if "SSH" in w], got["warnings"])
        a = self.addr()
        self.assertEqual((a["in"], a["give"]), ({"*": [A_IP]}, items((A_IP, 1))))
        self.assertEqual(mip.set_role(self.w.runner, B_IP, "give")["n"], 2)              # back: the same number

    def test_set_give_and_reset(self):
        mip.set_role(self.w.runner, B_IP, "give")
        did = self.put_device()
        d = mip.set_give(self.w.runner, mode="one", dry=True)
        self.assertEqual(d["dry"], True)
        self.assertNotIn("mode", self.addr()["give"])
        mip.set_give(self.w.runner, mode="all", v6="off", yes=True)
        self.assertEqual((self.addr()["give"]["mode"], self.addr()["give"]["v6"]), ("all", "off"))
        mip.set_give(self.w.runner, v6="auto")
        self.assertNotIn("v6", self.addr()["give"])
        for kw in ({}, {"mode": "rotate"}, {"v6": "yes"}):
            with self.assertRaises(KaskadError):
                mip.set_give(self.w.runner, **kw)

        def pin(st):
            for o in st["gateway"]["users"] + st["gateway"]["devices"]:
                o["cfg"] = {"addr": {"pin": "n:2"}}
        self.edit(pin)
        util.atomic_write(issued.path(), json.dumps({did: {"wg": {"ip": B_IP, "n": 2, "at": 1}}}))
        with self.assertRaises(ConflictError) as c:
            mip.reset_roles(self.w.runner)                                               # a file on B: asked
        self.assertIn("Сброс выбора: 1 устройство с файлами ждёт", c.exception.data["consequences"][-1])
        self.assertEqual([r["device"]["id"] for r in c.exception.data["devices"]], [did])
        mip.reset_roles(self.w.runner, yes=True)
        a = self.addr()
        self.assertEqual(sorted(a), ["in", "nums"])                                      # nums stays
        self.assertFalse([o for o in state.load()["gateway"]["users"] + state.load()["gateway"]["devices"]
                          if "cfg" in o])

    def test_the_journal_of_a_given_address_gone_and_back(self):
        mip.set_role(self.w.runner, B_IP, "give")
        st = state.load()
        m = A.load_cache()
        self.assertNotIn("gone_give", mip.plan(st, m=m))
        m2 = dict(m, addrs=[a for a in m["addrs"] if a["ip"] != B_IP])
        mp = mip.plan(st, m=m2)
        self.assertEqual(mp["gone_give"], [B_IP])
        said = []
        log = lambda key, **kw: said.append((key, kw))                                   # noqa: E731
        g0, g1 = mip.gone_state(mip.plan(st, m=m)), mip.gone_state(mp)
        mip.tell(g0, g1, log=log, st=st)
        mip.tell(g1, g0, log=log, st=st)
        mip.tell(g0[:4], g1[:4], log=log, st=st)                                         # an old tuple: nothing
        self.assertEqual([x for x in said if x[0].startswith("gw_give.")],
                         [("gw_give.log.addr_gone", {"ips": B_IP}), ("gw_give.log.addr_back", {"ips": B_IP})])
        self.assertEqual(mip.fingerprint(mp), mip.fingerprint(dict(mp, gone_give=[])))  # never an apply for it
        said[:] = []
        mip.set_in(self.w.runner, [A_IP])                                                # REV-3317-Sh1 З-3
        st2 = state.load()
        mip.tell(g1, mip.gone_state(mip.plan(st2, m=m)), log=log, st=st2)
        self.assertEqual([x for x in said if x[0].startswith("gw_give.")], [])          # not taken: not «back»

    def test_a_host_on_another_name_than_the_site(self):
        """REV-3317-Sh1 С-1 on the node: B in the A records of the site's domain, the host is another name."""
        mip.set_role(self.w.runner, B_IP, "give")

        def f(st):
            st["gateway"]["host"] = "vpn.example.org"
            st["site"] = {"domain": "example.com", "dns": {"a": [B_IP]}}
        self.edit(f)
        got = mip.set_role(self.w.runner, B_IP, "off", yes=True)
        self.assertEqual(got["role"], "off")

    def test_a_node_that_never_gave_stays_as_3_3_7_16(self):
        """REV-3317-Sh1 З-1: no number given — no ``nums``; the way back leaves no ``addresses``."""
        mip.set_role(self.w.runner, B_IP, "reserve")
        self.assertEqual(self.addr(), {"in": {"*": [A_IP, B_IP]}})
        mip.set_role(self.w.runner, B_IP, "off", yes=True)
        self.assertEqual(self.addr(), {"in": {"*": [A_IP]}})
        self.ok("gw", "addresses", "in", "--all")
        mip.set_give6(self.w.runner, "off")
        mip.set_give(self.w.runner, v6="auto")
        self.assertNotIn("addresses", state.load()["gateway"])

    def test_the_locks_of_off_are_those_of_set_in(self):
        """REV-3317-Sh1 З-4: «не принимать» B and ``set_in`` without B on the same state — the same refusal or the same
        question, for every lock of IPv4."""
        mip.set_role(self.w.runner, B_IP, "give")

        def outcome(fn):
            try:
                fn()
            except ConflictError as e:
                return e.data["reason"], [x for x in e.data.get("consequences") or []]
            return None, []
        site = {"domain": "panel.example.com", "dns": {"a": [B_IP]}}
        for name, kw, panel, st_site in (("via_out", {"local": B_IP}, None, None),
                                         ("panel_out", {}, (B_IP, ""), None),
                                         ("panel domain", {}, ("panel.example.com", ""), site)):
            with self.subTest(name):
                self.edit(lambda st: st.update(site=st_site) if st_site else st.pop("site", None))
                with mock.patch.object(mip, "_panel_host", lambda: panel or ("", "")):
                    a = outcome(lambda: mip.set_role(self.w.runner, B_IP, "off", **kw))
                    b = outcome(lambda: mip.set_in(self.w.runner, [A_IP], **kw))
                self.assertEqual(a, b)
                self.assertIsNotNone(a[0])


class Role6Node(Node6):
    def test_the_locks_of_off_are_those_of_set_in6(self):
        """REV-3317-Sh1 З-4: «не принимать» Y6 and ``set_in6`` without it — the same ``via_out`` (``via6_out``) and the
        same question of an AAAA record."""
        self.assertEqual(self.in6(X6, Y6)[0], 0)

        def outcome(fn):
            try:
                fn()
            except ConflictError as e:
                return e.data["reason"], list(e.data.get("consequences") or [])
            return None, []
        for name, kw, names in (("via6_out", {"local": Y6}, None), ("aaaa", {}, ["example.com"])):
            with self.subTest(name):
                with state.locked():
                    st = state.load()
                    st["site"] = {"domain": "example.com", "dns": {"a": [], "aaaa": [Y6]}}
                    state.save(st)
                with mock.patch.object(mip, "_names6", lambda st: names or []):
                    a = outcome(lambda: mip.set_role(self.w.runner, Y6, "off", **kw))
                    b = outcome(lambda: mip.set_in6(self.w.runner, [X6], **kw))
                self.assertEqual(a, b)
                self.assertIsNotNone(a[0])

    def test_give_and_off_an_ipv6(self):
        self.assertEqual(self.in6(X6)[0], 0)                                             # only X6 taken
        got = mip.set_role(self.w.runner, Y6, "give", yes=True)
        a = state.load()["gateway"]["addresses"]
        self.assertEqual(sorted(a["in6"]["*"]), sorted([X6, Y6]))
        self.assertEqual((a["give"], got["n"]), (items((Y6, 1)), 1))                     # IPv6: no host element
        with self.assertRaises(ConflictError) as c:
            mip.set_role(self.w.runner, Y6, "off", local=Y6, yes=True)
        self.assertEqual(c.exception.data["reason"], "via_out")                         # the text of via6_out
        self.assertIn("IPv6", str(c.exception))
        mip.set_role(self.w.runner, Y6, "off", yes=True)
        a = state.load()["gateway"]["addresses"]
        self.assertEqual((a["in6"], a.get("give")), ({"*": [X6]}, None))
        with self.assertRaises(ConflictError) as c:
            mip.set_role(self.w.runner, "2001:db8:20::5", "give", yes=True)              # deprecated
        self.assertEqual(c.exception.data["reason"], "deprecated")


if __name__ == "__main__":
    unittest.main()
