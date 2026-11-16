"""3.3.7.23 — the counters of the node for the VLESS exits with Vision (gw/xcount.py; stand T-release-33723-2026-11-14,
2e: the card of a VLESS exit read 0 most of the time, then 11.6 Mbit/s, and «Напрямую» took its traffic — xray adds
the bytes of a spliced Vision connection to its counter only when the connection ends).

What is checked:
1. the mark of an exit — its slot (``xmark``; the assignment — tests/gw/test_xcount_slots.py), only a VLESS with
   Vision (not TrustTunnel, AmneziaWG, another flow or protocol, a slot out of range, an outbound with a mark of its
   own, an id not of exits.exit_id); the config of xray
   gives it to that outbound only (a copy), the AmneziaWG legs keep 256+N; its counters are named by its id (review
   Б-1), made in the family of its server only (review С-2);
2. the rules: their text only from integers of the range (no injection by a mark or a name), each chain begins with the
   guard (no mark of ours — return at once: inert after a rollback), each rule with its comment of form;
3. the plan of a family: made from nothing; nothing to do when as wanted; an exit gone — the chain written again
   BEFORE its counters go (one transaction); nothing counted — chains, then counters; a chain of another hook —
   taken away, made next time;
4. ``tick`` over the fake nft: both families, not due again until something changed, a new exit, a removal, a refusal
   (KaskadError, the retry after RETRY_S), ipv6.disable=1 — the family 4 only;
5. the values: the pair of the family of the server only, a missing pair — not read, «blind» (the pair at 0 while
   xray counts) — not read, once told;
5a. review of 2e: an exit deleted above a counted one (its line and mark move) — no jump into its quota, then only its
   new bytes (Б-1, fails on the code before: +99 GB); the other family made anew — nothing of it in the delta (С-2:
   +10 GB before); a table not there — never written, looked at again after ABSENT_EVERY (П6);
6. the collector: a VLESS with Vision by the node's counter, not by xray's flat one (fails without the fix); the others
   as before; no runner — not read; the round makes the objects in the fake world;
7. traffic.json: the node's counter keeps its own reference (``last.node``); the first reading of it — a reference,
   not the jump from xray's counter; a rollback (xray's counter again) — no jump of the whole xray counter into the
   quota;
8. ``gw disable`` takes our chains and counters away (chains first);
9. a scenario of the collector with the counting on: the exit above deleted (re-stand B4: the mark of the exit below
   stays, in the render of xray too), our objects of ``ip kaskad`` gone (a full apply) and ``ip6 kaskad6`` made anew —
   traffic.json of the exit grows by what went through it, nothing else."""

import copy
import json
import unittest
from unittest import mock

from kaskad import nft, state, sysrun
from kaskad.errors import KaskadError
from kaskad.gw import collect, exits, net, pins, xcount
from tests.fakes_nft import FakeNft
from tests.gw.s1_xray import S1Case
from tests.gw.test_collect_s1 import S1World

VISION_OB = {"tag": "gx-e-aaaaaaaaaa", "protocol": "vless",
             "settings": {"vnext": [{"address": "203.0.113.5", "port": 443,
                                     "users": [{"id": "u", "encryption": "none", "flow": "xtls-rprx-vision"}]}]},
             "streamSettings": {"network": "tcp", "security": "reality",
                                "sockopt": {"domainStrategy": "ForceIPv4", "tcpMaxSeg": 1000}}}


def row(idx=1, ob=None, eid=None, kind="xray", proto="vless", xmark=None):
    """A row of the pool; ``xmark`` — the slot ``xcount.assign`` gave it (by default 0x400 + ``idx``: the slots of a
    pool assigned line by line; tests/gw/test_xcount_slots.py checks the assignment itself)."""
    eid = eid or ("e-%010d" % idx if isinstance(idx, int) else "e-x%s" % idx)
    ob = copy.deepcopy(VISION_OB if ob is None else ob)
    if isinstance(ob, dict):
        ob["tag"] = "gx-" + eid
    e = {"id": eid, "index": idx, "tag": "gx-" + eid, "kind": kind, "proto": proto, "outbound": ob,
         "mark": exits.VLESS_MARK_BASE + idx if isinstance(idx, int) else None}
    if xmark is None and isinstance(idx, int) and not isinstance(idx, bool):
        xmark = xcount.MARK_BASE + idx
    if xmark is not None:
        e["xmark"] = xmark
    return e


def other(flow=None, proto="vless", address="203.0.113.6"):
    ob = copy.deepcopy(VISION_OB)
    ob["protocol"] = proto
    u = ob["settings"]["vnext"][0]["users"][0]
    ob["settings"]["vnext"][0]["address"] = address
    if flow is None:
        u.pop("flow")
    else:
        u["flow"] = flow
    return ob


def runner_with(fake):
    r = sysrun.FakeRunner()
    r.on(["nft"], fake)
    return r


def fake_tables(fams=(4, 6)):
    fake = FakeNft()
    text = "add table ip kaskad\n" + ("add table ip6 kaskad6\n" if 6 in fams else "")
    rc, _, err = fake(["nft", "-f", "-"], text)
    assert rc == 0, err
    return fake


def nft_bytes(fake, f, name, b):
    t = (fake.tables["kaskad"] if f == 4 else fake.tables6["kaskad6"])["counters"][name]
    t["bytes"] = b


def traffic(fake, f, mark, rx=0, tx=0):
    """Packets of the mark ``mark`` in the family ``f``: their bytes go to the counters the rules of our chains name for
    that mark now — as the kernel counts them; no rule for it — counted nowhere."""
    t = fake.tables["kaskad"] if f == 4 else fake.tables6.get("kaskad6", {"chains": {}})
    sfx = "" if f == 4 else "6"
    for chain, n in (("gw_xc_out" + sfx, tx), ("gw_xc_in" + sfx, rx)):
        for r in (t["chains"].get(chain) or {}).get("rules", []):
            if (" mark 0x%x counter name " % mark) in r["text"]:
                t["counters"][r["refs"]["counter"]]["bytes"] += n


def rx_of(e):
    return xcount.names(xcount.key_of(e))[1]


def tx_of(e):
    return xcount.names(xcount.key_of(e))[0]


def v6(idx, eid=None):
    return row(idx, other(flow="xtls-rprx-vision", address="2001:db8::7"), eid=eid)


class Ip6(object):
    def setUp(self):
        super().setUp()
        p = mock.patch.object(net, "ipv6_off", lambda: False)
        p.start()
        self.addCleanup(p.stop)


class MarkTest(Ip6, unittest.TestCase):
    def test_mark_is_the_slot_of_a_vision_exit(self):
        """Stand B4: the mark is the slot ``assign`` gave the exit (``xmark``), never its line."""
        self.assertEqual(xcount.mark_of(row(1)), 0x401)
        self.assertEqual(xcount.mark_of(row(1, xmark=0x4c9)), 0x4c9)
        self.assertEqual(xcount.mark_of(row(201, xmark=0x402)), 0x402)   # a Russian line (upstream-ru.txt)
        self.assertEqual(xcount.mark_of(row(1, other(flow="xtls-rprx-vision-udp443"))), 0x401)
        self.assertTrue(xcount.counted(row(7)))
        no_slot = row(1)
        no_slot.pop("xmark")
        self.assertTrue(xcount.eligible(no_slot))                       # counted by kind, but no mark yet: not counted
        self.assertIsNone(xcount.mark_of(no_slot))
        for bad in (0x400, 0x500, True, "0x401", 1025.0, -1, None):
            self.assertIsNone(xcount.mark_of(row(1, xmark=bad) if bad is not None else no_slot), bad)
        got = xcount.wanted([row(3), row(1), row(4, eid="e-dup0000001"), row(2, other()), v6(5, "e-00000000a5")])
        self.assertEqual(got, {4: ((0x401, "0000000001"), (0x403, "0000000003")), 6: ((0x405, "00000000a5"),)})

    def test_the_counters_belong_to_the_exit(self):
        """Б-1: the names come from the id, never from the line (the mark): the same exit on another line — the same
        counters; only these characters reach nft."""
        self.assertEqual(xcount.key_of({"id": "e-245ce61ebb"}), "245ce61ebb")
        self.assertEqual(xcount.key_of({"id": "e-245ce61ebb-3"}), "245ce61ebb_3")         # a second line of one key
        self.assertEqual(xcount.names("245ce61ebb"), ("gw_xtx_245ce61ebb", "gw_xrx_245ce61ebb"))
        for bad in ("e-245CE61EBB", "e-245ce61eb", "e-245ce61ebb-0", "e-245ce61ebb-1234", 'e-245ce61ebb" ; flush',
                    "gx-e-245ce61ebb", None, 7):
            self.assertIsNone(xcount.key_of({"id": bad}), bad)
            self.assertIsNone(xcount.mark_of(dict(row(1), id=bad)), bad)
        a, b = row(1, eid="e-bbbbbbbbbb"), row(2, eid="e-bbbbbbbbbb")
        self.assertEqual(xcount.names(xcount.key_of(a)), xcount.names(xcount.key_of(b)))

    def test_not_counted(self):
        tt = row(1, proto=exits.TT_PROTO)
        awg = dict(row(2), kind="awg", outbound={"tag": "gx-a", "protocol": "freedom",
                                                 "streamSettings": {"sockopt": {"mark": 258}}})
        marked = copy.deepcopy(VISION_OB)
        marked["streamSettings"]["sockopt"]["mark"] = 0x2f1
        for e in (row(1, other()), row(1, other(flow="xtls-rprx-direct")), row(1, other(flow="xtls-rprx-vision",
                                                                                        proto="trojan")),
                  tt, awg, row(0), row(256), row(True), row("1"), row(1, marked), row(1, ob="vless"),
                  dict(row(1), kind="bad"), None, "e-1"):
            self.assertIsNone(xcount.mark_of(e), e)
        broken = copy.deepcopy(VISION_OB)
        broken["settings"] = {"vnext": {"users": "x"}}
        self.assertIsNone(xcount.mark_of(row(1, broken)))

    def test_outbound_gets_the_mark_on_a_copy(self):
        e = row(1)
        ob = copy.deepcopy(e["outbound"])
        got = xcount.outbound(ob, e)
        self.assertEqual(got["streamSettings"]["sockopt"], {"domainStrategy": "ForceIPv4", "tcpMaxSeg": 1000,
                                                            "mark": 0x401})
        self.assertNotIn("mark", ob["streamSettings"]["sockopt"])       # the parser's own outbound stays as it was
        plain = row(2, other())
        self.assertIs(xcount.outbound(plain["outbound"], plain), plain["outbound"])
        bare = copy.deepcopy(VISION_OB)
        bare.pop("streamSettings")
        self.assertEqual(xcount.outbound(bare, row(3, bare))["streamSettings"], {"sockopt": {"mark": 0x403}})

    def test_family_of_the_server(self):
        self.assertEqual(xcount.family_of(row(1)), 4)
        self.assertEqual(xcount.family_of(row(1, other(flow="xtls-rprx-vision", address="2001:db8::5"))), 6)
        self.assertEqual(xcount.family_of(row(1, other(flow="xtls-rprx-vision", address="[2001:db8::5]"))), 6)
        self.assertEqual(xcount.family_of(row(1, other(flow="xtls-rprx-vision", address="vpn.example.com"))), 4)


class RulesTest(unittest.TestCase):
    def test_text(self):
        rs = xcount.rules([(0x401, "245ce61ebb")])
        bodies = dict((k, [t.rsplit(" comment ", 1)[0] for t in v]) for k, v in rs.items())
        self.assertEqual(bodies, {
            "out": ["meta mark and 0xffffff00 != 0x400 return", "ct mark set meta mark",
                    'meta mark 0x401 counter name "gw_xtx_245ce61ebb" return'],
            "in": ["ct mark and 0xffffff00 != 0x400 return", "ct direction original return",
                   'ct mark 0x401 counter name "gw_xrx_245ce61ebb" return']})
        for t in rs["out"] + rs["in"]:
            self.assertRegex(xcount.form_of(t), r"^kaskad-xc [0-9a-f]{12}$")

    def test_only_integers_of_the_range_reach_the_text(self):
        k = "0000000001"
        rs = xcount.rules([('0x401" ; flush ruleset ; "', k), (True, k), (0x400, k), (0x500, k), (1025.0, k), (-1, k),
                           (0x402, 'a" ; flush ruleset ; "'), (0x403, "ABCDEF0123"), (0x404, None), 0x405, None,
                           (0x4ff, "00000000ff"), (0x401, k), (0x406, k)])
        text = "\n".join(rs["out"] + rs["in"])
        self.assertNotIn("flush", text)
        self.assertEqual([t for t in rs["out"] if "counter name" in t],
                         [t for t in xcount.rules([(0x401, k), (0x4ff, "00000000ff")])["out"] if "counter name" in t])

    def test_every_chain_begins_with_the_guard(self):
        """Without our mark (every packet of a node of 3.3.7.22 after a rollback) the chain returns at its first rule."""
        for k, rs in xcount.rules([(0x401, "0000000001"), (0x402, "0000000002")]).items():
            self.assertTrue(rs[0].startswith(("meta mark and 0xffffff00 != 0x400 return",
                                              "ct mark and 0xffffff00 != 0x400 return")), rs[0])


class PlanTest(unittest.TestCase):
    def chains(self, pairs):
        rs = xcount.rules(pairs)
        return dict((k, {"hook": xcount.HOOK_KEYS[k], "forms": [xcount.form_of(t) for t in rs[k]]}) for k in rs)

    def test_from_nothing(self):
        lines, again = xcount.plan_family(6, [(0x401, "0000000001")], {"out": None, "in": None}, set())
        self.assertFalse(again)
        self.assertEqual(lines[:2], ["add counter ip6 kaskad6 gw_xrx_0000000001",
                                     "add counter ip6 kaskad6 gw_xtx_0000000001"])
        self.assertIn("add chain ip6 kaskad6 gw_xc_out6 { type filter hook output priority -3; policy accept; }", lines)
        self.assertIn("add chain ip6 kaskad6 gw_xc_in6 { type filter hook input priority -3; policy accept; }", lines)
        self.assertEqual(sum(1 for x in lines if x.startswith("add rule ip6 kaskad6 ")), 6)

    def test_nothing_to_do(self):
        p = [(0x401, "0000000001")]
        self.assertEqual(xcount.plan_family(4, p, self.chains(p), {"gw_xtx_0000000001", "gw_xrx_0000000001"}),
                         ([], False))

    def test_exit_gone_chain_first_then_its_counters(self):
        a, b = (0x401, "000000000a"), (0x402, "000000000b")
        have = {"gw_xtx_000000000a", "gw_xrx_000000000a", "gw_xtx_000000000b", "gw_xrx_000000000b"}
        lines, _ = xcount.plan_family(4, [a], self.chains([a, b]), have)
        self.assertEqual(lines[-2:], ["delete counter ip kaskad gw_xrx_000000000b",
                                      "delete counter ip kaskad gw_xtx_000000000b"])
        self.assertLess(lines.index("flush chain ip kaskad gw_xc_out"),
                        lines.index("delete counter ip kaskad gw_xtx_000000000b"))
        self.assertLess(lines.index("flush chain ip kaskad gw_xc_in"),
                        lines.index("delete counter ip kaskad gw_xrx_000000000b"))
        self.assertFalse([x for x in lines if "0x402" in x])

    def test_exit_moved_up_keeps_its_counters(self):
        """Б-1: A (line 1) deleted, B goes from line 2 to line 1 — its mark 0x401 points at ITS counters, A's go."""
        a, b = (0x401, "000000000a"), (0x402, "000000000b")
        have = {"gw_xtx_000000000a", "gw_xrx_000000000a", "gw_xtx_000000000b", "gw_xrx_000000000b"}
        lines, _ = xcount.plan_family(4, [(0x401, "000000000b")], self.chains([a, b]), have)
        self.assertNotIn("add counter ip kaskad gw_xrx_000000000b", lines)
        self.assertIn('add rule ip kaskad gw_xc_in ct mark 0x401 counter name "gw_xrx_000000000b" return comment '
                      '"%s"' % xcount.form_of(xcount.rules([(0x401, "000000000b")])["in"][-1]), lines)
        self.assertEqual(lines[-2:], ["delete counter ip kaskad gw_xrx_000000000a",
                                      "delete counter ip kaskad gw_xtx_000000000a"])

    def test_nothing_counted_chains_then_counters(self):
        lines, _ = xcount.plan_family(4, [], self.chains([(0x401, "0000000001")]),
                                      {"gw_xtx_0000000001", "gw_xrx_0000000001"})
        self.assertEqual(lines, ["flush chain ip kaskad gw_xc_out", "delete chain ip kaskad gw_xc_out",
                                 "flush chain ip kaskad gw_xc_in", "delete chain ip kaskad gw_xc_in",
                                 "delete counter ip kaskad gw_xrx_0000000001",
                                 "delete counter ip kaskad gw_xtx_0000000001"])
        self.assertEqual(xcount.plan_family(4, [], {"out": None, "in": None}, set()), ([], False))

    def test_chain_of_another_hook_goes_and_comes_next_time(self):
        p = [(0x401, "0000000001")]
        ch = self.chains(p)
        ch["in"]["hook"] = ("filter", "prerouting", -150)
        self.assertEqual(xcount.plan_family(4, p, ch, {"gw_xtx_0000000001", "gw_xrx_0000000001"}),
                         (["flush chain ip kaskad gw_xc_in", "delete chain ip kaskad gw_xc_in"], True))


class TickTest(Ip6, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.fake = fake_tables()
        self.r = runner_with(self.fake)
        self.mem = xcount.Mem()

    def writes(self):
        return [inp for a, inp in self.r.calls if a[1:3] == ["-f", "-"]]

    def objects(self, f=4):
        t = self.fake.tables["kaskad"] if f == 4 else self.fake.tables6["kaskad6"]
        return sorted(n for n in t["counters"]), dict((c, len(t["chains"][c]["rules"])) for c in t["chains"])

    def test_made_then_quiet_then_follows_the_pool(self):
        pool = [row(1), row(2, other())]
        self.assertTrue(xcount.tick(self.r, pool, self.mem, 1000.0)["ok"])
        k1 = ["gw_xrx_0000000001", "gw_xtx_0000000001"]
        self.assertEqual(self.objects(4), (k1, {"gw_xc_out": 3, "gw_xc_in": 3}))
        self.assertEqual(self.objects(6), ([], {}))                         # С-2: no IPv6 exit, nothing in ip6
        self.assertEqual(len(self.writes()), 1)                             # one transaction per family written
        self.mem.got = xcount.read(self.r)
        n = len(self.r.calls)
        self.assertIsNone(xcount.tick(self.r, pool, self.mem, 1010.0))      # not due: nothing changed
        self.assertEqual(len(self.r.calls), n)
        self.assertEqual(xcount.tick(self.r, pool, self.mem, 1000.0 + xcount.CHECK_EVERY)["lines"], {4: [], 6: []})
        self.assertEqual(len(self.writes()), 1)                             # checked: as wanted, nothing written
        pool += [row(3), v6(4)]                                             # a new Vision exit, an IPv6 one
        xcount.tick(self.r, pool, self.mem, 1200.0)
        self.assertEqual(self.objects(4)[0], ["gw_xrx_0000000001", "gw_xrx_0000000003",
                                              "gw_xtx_0000000001", "gw_xtx_0000000003"])
        self.assertEqual(self.objects(6), (["gw_xrx_0000000004", "gw_xtx_0000000004"],
                                           {"gw_xc_out6": 3, "gw_xc_in6": 3}))
        xcount.tick(self.r, [row(3)], self.mem, 1210.0)                    # line 1 and the IPv6 exit gone
        self.assertEqual(self.objects(4), (["gw_xrx_0000000003", "gw_xtx_0000000003"], {"gw_xc_out": 3, "gw_xc_in": 3}))
        self.assertEqual(self.objects(6), ([], {}))
        xcount.tick(self.r, [], self.mem, 1220.0)                           # nothing counted any more
        self.assertEqual(self.objects(4), ([], {}))
        n = len(self.r.calls)
        self.assertIsNone(xcount.tick(self.r, [], self.mem, 2000.0))
        self.assertEqual(len(self.r.calls), n)

    def test_counter_missing_is_due_at_once(self):
        xcount.tick(self.r, [row(1)], self.mem, 1000.0)
        self.fake(["nft", "delete", "table", "ip", "kaskad"], None)        # a full apply re-created the table
        self.fake(["nft", "-f", "-"], "add table ip kaskad\n")
        self.mem.got = xcount.read(self.r)
        xcount.tick(self.r, [row(1)], self.mem, 1010.0)
        self.assertEqual(self.objects(4), (["gw_xrx_0000000001", "gw_xtx_0000000001"], {"gw_xc_out": 3, "gw_xc_in": 3}))

    def test_refused_raises_and_waits(self):
        self.fake.fail_apply = "Error: Could not process rule: No such file or directory"
        with self.assertRaises(KaskadError):
            xcount.tick(self.r, [row(1)], self.mem, 1000.0)
        self.fake.fail_apply = None
        self.assertIsNone(xcount.tick(self.r, [row(1)], self.mem, 1000.0 + xcount.RETRY_S - 1))
        self.assertTrue(xcount.tick(self.r, [row(1)], self.mem, 1000.0 + xcount.RETRY_S)["ok"])

    def test_a_table_not_there_is_never_written_and_waits(self):
        """П6: the IPv6 exit's table is not there (the gateway off a moment) — nothing is written there (never made
        here, no refusal every minute); the IPv4 exit is counted; looked at again after ABSENT_EVERY."""
        self.fake(["nft", "delete", "table", "ip6", "kaskad6"], None)
        pool = [row(1), v6(2)]
        got = xcount.tick(self.r, pool, self.mem, 1000.0)
        self.assertEqual((got["ok"], got["absent"]), (True, [6]))
        self.assertFalse([inp for inp in self.writes() if "kaskad6" in inp])
        self.assertEqual(self.objects(4)[0], ["gw_xrx_0000000001", "gw_xtx_0000000001"])
        self.mem.got = xcount.read(self.r, xcount.needed(pool))
        for t in (1010.0, 1000.0 + xcount.CHECK_EVERY, 1000.0 + xcount.ABSENT_EVERY - 1):
            self.assertIsNone(xcount.tick(self.r, pool, self.mem, t), t)
        self.fake(["nft", "-f", "-"], "add table ip6 kaskad6\n")         # back
        self.assertTrue(xcount.tick(self.r, pool, self.mem, 1000.0 + xcount.ABSENT_EVERY)["ok"])
        self.assertEqual(self.objects(6)[0], ["gw_xrx_0000000002", "gw_xtx_0000000002"])
        self.mem.got = xcount.read(self.r, xcount.needed(pool))
        self.assertIsNone(xcount.tick(self.r, pool, self.mem, 1000.0 + xcount.ABSENT_EVERY + 10))

    def test_no_ipv6_in_the_kernel_family_4_only(self):
        with mock.patch.object(net, "ipv6_off", lambda: True):
            xcount.tick(self.r, [row(1), v6(2)], self.mem, 1000.0)
            self.assertFalse([a for a, _ in self.r.calls if "ip6" in a or "kaskad6" in " ".join(a)])
        self.assertEqual(self.objects(6), ([], {}))
        self.assertEqual(self.objects(4)[0], ["gw_xrx_0000000001", "gw_xtx_0000000001"])


class ValuesTest(Ip6, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.fake = fake_tables()
        self.r = runner_with(self.fake)
        self.e4, self.e6 = row(1), v6(2)
        xcount.tick(self.r, [self.e4, self.e6], xcount.Mem(), 1000.0)

    def test_the_pair_of_its_family_only(self):
        traffic(self.fake, 4, 0x401, rx=9000, tx=500)
        traffic(self.fake, 6, 0x401, rx=1000)                               # no rule there for it: counted nowhere
        traffic(self.fake, 6, 0x402, rx=7000, tx=70)
        got = xcount.read(self.r)
        self.assertEqual(got[(4, rx_of(self.e4))], 9000)
        self.assertEqual(xcount.values([self.e4, self.e6, row(5, other())], got),
                         {self.e4["id"]: (9000, 500), self.e6["id"]: (7000, 70)})
        self.assertEqual(xcount.needed([self.e4, self.e6, row(5, other())]), (4, 6))
        self.assertEqual(xcount.needed([self.e4]), (4,))
        del self.fake.tables6["kaskad6"]                                    # the IPv6 exit's pair is not there
        self.assertEqual(xcount.values([self.e4, self.e6], xcount.read(self.r)), {self.e4["id"]: (9000, 500)})

    def test_read_failure_and_foreign_objects(self):
        self.fake(["nft", "-f", "-"], "add counter ip kaskad fwd_tcp_443\nadd counter ip kaskad gw_xtx_401\n"
                                      "add counter ip kaskad gw_xtx_00000000011\n")
        got = xcount.read(self.r)
        self.assertEqual(sorted(got), [(4, "gw_xrx_0000000001"), (4, "gw_xtx_0000000001"),
                                       (6, "gw_xrx_0000000002"), (6, "gw_xtx_0000000002")])
        bad = sysrun.FakeRunner()
        bad.on(["nft"], (1, "", "Error: Operation not permitted\n"))
        self.assertIsNone(xcount.read(bad))
        self.assertEqual(xcount.values([row(1)], None), {})

    def test_blind_pair_at_zero_while_xray_counts(self):
        mem = xcount.Mem()
        e = self.e4
        got = xcount.read(self.r)                                           # the pair at 0
        with mock.patch.object(xcount.util, "log_action") as log:
            self.assertEqual(xcount.values([e], got, {e["tag"]: (100, 10)}, mem), {e["id"]: (0, 0)})
            self.assertEqual(xcount.values([e], got, {e["tag"]: (600000, 10)}, mem), {e["id"]: (0, 0)})
            self.assertEqual(xcount.values([e], got, {e["tag"]: (1000200, 10)}, mem), {})     # +1 MB: blind
            self.assertEqual(xcount.values([e], got, {e["tag"]: (2000000, 10)}, mem), {})
            self.assertEqual(xcount.values([e], got, None, mem), {})                         # xray silent: stays
            self.assertEqual(log.call_count, 1)
            traffic(self.fake, 4, 0x401, tx=60)                             # the mark took: counted again
            self.assertEqual(xcount.values([e], xcount.read(self.r), {e["tag"]: (2000000, 10)}, mem),
                             {e["id"]: (0, 60)})


GB = 10 ** 9


class ReviewTest(Ip6, unittest.TestCase):
    """The review of 2e (repro_shift.py, repro_fam.py): the traffic.json of an exit never takes bytes of another
    counter."""

    def setUp(self):
        super().setUp()
        self.fake = fake_tables()
        self.r = runner_with(self.fake)
        self.mem = xcount.Mem()
        self.doc = {"exits": {}}
        self.t = 1791190000

    def add(self, e):
        self.t += 60
        v = xcount.values([e], xcount.read(self.r)).get(e["id"])
        return pins.traffic_add(self.doc, e["id"], v[0] if v else None, v[1] if v else None, self.t, node=True)

    def test_b1_exit_deleted_above_no_jump_then_only_its_bytes(self):
        """Б-1: A (line 1) moved 100 GB, B (line 2) 1 GB; A deleted — B is line 1, mark 0x401 now. The round reads before
        the tick re-points the rules, and after it: B's quota takes 0, then the 5 MB B moved (+99 GB before)."""
        a, b = row(1, eid="e-aaaaaaaaaa"), row(2, eid="e-bbbbbbbbbb")
        xcount.tick(self.r, [a, b], self.mem, 1000.0)
        traffic(self.fake, 4, 0x401, rx=100 * GB)
        traffic(self.fake, 4, 0x402, rx=1 * GB)
        self.assertEqual(self.add(b), (0, 0))                               # the reference
        b1 = row(1, eid="e-bbbbbbbbbb")                                     # A deleted: B on line 1
        self.assertEqual(self.add(b1), (0, 0))                              # the round before the tick
        xcount.tick(self.r, [b1], self.mem, 1010.0)
        self.assertNotIn(rx_of(a), self.fake.tables["kaskad"]["counters"])  # A's counters went
        self.assertEqual(self.add(b1), (0, 0))
        traffic(self.fake, 4, 0x401, rx=5 * 10 ** 6)                       # B's new connections: mark 0x401
        self.assertEqual(self.add(b1), (5 * 10 ** 6, 0))
        self.assertEqual(self.doc["exits"][b["id"]]["period_bytes"], 5 * 10 ** 6)

    def test_c2_the_other_family_made_anew_takes_nothing(self):
        """С-2: ip6 kaskad6 made anew (net.apply_ip6) while the IPv4 exit moved 10 GB: the delta of the minute is the
        1 MB of the minute (+10 GB before: two families summed, one gone — «the counter went back»)."""
        e = row(1, eid="e-bbbbbbbbbb")
        xcount.tick(self.r, [e], self.mem, 1000.0)
        traffic(self.fake, 4, 0x401, rx=10 * GB)
        traffic(self.fake, 6, 0x401, rx=50 * 10 ** 6)
        self.assertEqual(self.add(e), (0, 0))
        self.fake(["nft", "delete", "table", "ip6", "kaskad6"], None)
        self.fake(["nft", "-f", "-"], "add table ip6 kaskad6\n")
        traffic(self.fake, 4, 0x401, rx=10 ** 6)
        self.assertEqual(self.add(e), (10 ** 6, 0))

    def test_its_own_family_made_anew_counts_from_zero(self):
        """An IPv6 exit and its table made anew: «—» while its pair is not there, then the bytes since — never more."""
        e = v6(1)
        xcount.tick(self.r, [e], self.mem, 1000.0)
        traffic(self.fake, 6, 0x401, rx=3 * GB)
        self.assertEqual(self.add(e), (0, 0))
        self.fake(["nft", "delete", "table", "ip6", "kaskad6"], None)
        self.fake(["nft", "-f", "-"], "add table ip6 kaskad6\n")
        self.assertEqual(self.add(e), (0, 0))                               # not read: nothing
        self.mem.got = xcount.read(self.r, xcount.needed([e]))
        xcount.tick(self.r, [e], self.mem, 1010.0)                          # due at once: its counters missing
        traffic(self.fake, 6, 0x401, rx=2 * 10 ** 6)
        self.assertEqual(self.add(e), (2 * 10 ** 6, 0))


class CollectorTest(unittest.TestCase):
    def setUp(self):
        self.fake = fake_tables()
        self.r = runner_with(self.fake)
        p = mock.patch.object(net, "ipv6_off", lambda: False)
        p.start()
        self.addCleanup(p.stop)
        collect.MEM.reset()
        self.addCleanup(collect.MEM.reset)
        self.vis, self.ws = row(1), row(2, other())
        xcount.tick(self.r, [self.vis, self.ws], xcount.Mem(), 1000.0)

    def doc(self, vis_bytes, ws_bytes):
        return {"stats": {"outbound": {self.vis["tag"]: {"downlink": vis_bytes, "uplink": 0},
                                       self.ws["tag"]: {"downlink": ws_bytes, "uplink": 0}}}}

    def test_vision_exit_by_the_node_not_by_xrays_flat_counter(self):
        """The stand (2e): xray's counter of the VLESS exit stands at 3274 B for ~30 s while 3 Mbit/s go through it.
        The round takes the node's counter — 3.75 MB in 10 s; without the fix it took xray's (no growth: 0 Mbit/s)."""
        traffic(self.fake, 4, 0x401, rx=1000000)
        a = collect._counters([self.vis, self.ws], self.doc(3274, 5000), self.r)
        traffic(self.fake, 4, 0x401, rx=3750000)
        b = collect._counters([self.vis, self.ws], self.doc(3274, 9000), self.r)
        self.assertEqual(b[self.vis["id"]][0] - a[self.vis["id"]][0], 3750000)
        self.assertEqual((a[self.ws["id"]], b[self.ws["id"]]), ((5000, 0), (9000, 0)))     # another flow: xray's
        self.assertNotIn(self.vis["id"], collect._counters([self.vis], self.doc(3274, 0)))  # no runner: not read

    def test_traffic_json_never_compares_two_counters(self):
        doc = {"exits": {}}
        eid = self.vis["id"]
        self.assertEqual(pins.traffic_add(doc, eid, 50 * 10 ** 9, 10, 1791190000), (0, 0))   # 3.3.7.22: xray's
        self.assertEqual(pins.traffic_add(doc, eid, 2000, 100, 1791190060, node=True), (0, 0))  # the update
        self.assertEqual(doc["exits"][eid]["last"], {"rx": None, "tx": None, "node": {"rx": 2000, "tx": 100}})
        self.assertEqual(pins.traffic_add(doc, eid, 5000, 300, 1791190120, node=True), (3000, 200))
        self.assertEqual(pins.traffic_add(doc, eid, None, None, 1791190180, node=True), (0, 0))  # not read
        self.assertEqual(pins.traffic_add(doc, eid, 400, 50, 1791190240, node=True), (400, 50))  # made anew
        self.assertEqual(doc["exits"][eid]["period_bytes"], 3650)
        rec = copy.deepcopy(doc["exits"][eid])
        self.assertEqual(pins._traffic_rec(rec), rec)                       # the store keeps ``last.node``
        # a rollback to 3.3.7.22: its traffic_add reads xray's 60 GB counter with the record 3.3.7.23 left
        old = {"exits": {eid: pins._traffic_rec(dict(rec, last={"rx": rec["last"]["rx"], "tx": rec["last"]["tx"]}))}}
        self.assertEqual(pins.traffic_add(old, eid, 60 * 10 ** 9, 10, 1791190300), (0, 0))
        self.assertEqual(old["exits"][eid]["period_bytes"], 3650)

    def test_rollback_by_the_pins_of_3_3_7_22(self):
        """traffic.json as 3.3.7.23 writes it, read by the very pins.py of 3.3.7.22 (git show): xray's counter of the
        exit after the rollback (60 GB since xray came up) is a new reference — 0 into the quota. Had 3.3.7.23 kept the
        node's counter in ``last.rx``, 3.3.7.22 would have put 60 GB minus it into the quota at once."""
        from tests.test_33723_release import REV22, _git
        import types
        src = _git("show", REV22 + ":lib/kaskad/gw/pins.py")
        if src is None:
            self.skipTest("no git or no commit %s" % REV22[:8])
        old = types.ModuleType("kaskad.gw._pins_33722x")
        old.__package__, old.__file__ = "kaskad.gw", "pins.py@" + REV22[:8]
        exec(compile(src, old.__file__, "exec"), old.__dict__)
        eid, now = self.vis["id"], 1791190000
        doc = {"version": pins.VERSION, "exits": {}}
        pins.traffic_add(doc, eid, 2000, 100, now, node=True)
        pins.traffic_add(doc, eid, 5 * 10 ** 9, 300, now + 60, node=True)       # 5 GB through it under 3.3.7.23
        on_disk = json.loads(json.dumps(pins.traffic_normalize(doc)))
        back = old.traffic_normalize(on_disk)
        self.assertEqual(old.traffic_add(back, eid, 60 * 10 ** 9, 10, now + 120), (0, 0))
        self.assertEqual(back["exits"][eid]["period_bytes"], 5 * 10 ** 9 - 2000 + 200)
        unfixed = copy.deepcopy(on_disk)                                         # the reference in last.rx: the jump
        unfixed["exits"][eid]["last"] = {"rx": 5 * 10 ** 9, "tx": 300}
        self.assertEqual(old.traffic_add(old.traffic_normalize(unfixed), eid, 60 * 10 ** 9, 10, now + 120)[0],
                         55 * 10 ** 9)


class RenderTest(S1Case):
    def test_vision_outbound_marked_the_others_as_before(self):
        self.node()
        cfg = self.render()
        obs = dict((o["tag"], o) for o in cfg["outbounds"])
        so = lambda t: (obs[t].get("streamSettings") or {}).get("sockopt") or {}   # noqa: E731
        self.assertEqual(so(exits.tag(self.vid))["mark"], 0x401)            # VLESS A: Reality + Vision, line 1
        self.assertNotIn("mark", so(exits.tag(self.bid)))                    # VLESS B: ws + TLS, no Vision
        self.assertEqual(so(exits.tag(self.aid))["mark"], exits.AWG_MARK_BASE + 2)
        pool_ob = next(e for e in self.pool if e["id"] == self.vid)["outbound"]
        self.assertNotIn("mark", pool_ob["streamSettings"]["sockopt"])     # the parser's outbound is not touched

    def test_line_deleted_above_the_outbound_keeps_its_mark(self):
        """Re-stand B4 on the render: Oslo (Vision) above Vienna (Vision); Oslo deleted — Vienna's outbound keeps
        its SO_MARK (before: 0x402 -> 0x401 by its new line, while xray kept its open sockets on 0x402)."""
        from tests.fakes_gw import VLESS_A, awg_line, write_pool
        self.node()
        oslo = VLESS_A.replace("11111111-2222", "99999999-2222").replace("198.51.100.20", "198.51.100.22") \
            .replace("#Vienna", "#Oslo")

        def mark(lines):
            write_pool(lines)
            self.pool = exits.pool(self.w.runner, roles=exits.ROLES)
            obs = dict((o["tag"], o) for o in self.render()["outbounds"])
            return obs[exits.tag(self.vid)]["streamSettings"]["sockopt"].get("mark")

        before = mark([oslo, VLESS_A, awg_line(2, name="Amsterdam")])
        self.assertTrue(xcount.MARK_BASE < before <= xcount.MARK_LAST)
        self.assertEqual(mark([VLESS_A, awg_line(2, name="Amsterdam")]), before)

    def test_foreign_only_reader_keeps_the_russian_slot(self):
        """Review of 7a97f122, 3a: ``exits.pool(runner)`` reads the foreign exits only — a Russian exit with Vision
        (not in any config of xray) keeps its slot; only a reader of both roles releases."""
        from tests.fakes_gw import VLESS_A, write_ru_pool
        self.node()
        ru = VLESS_A.replace("11111111-2222", "77777777-2222").replace("198.51.100.20", "198.51.100.27") \
            .replace("#Vienna", "#Moscow")
        write_ru_pool([ru])
        with mock.patch.object(xcount, "xray_now", lambda runner: "boot-1:1"):
            rrow = next(e for e in exits.pool(self.w.runner, roles=exits.ROLES) if e["role"] == "ru")
            m = xcount.mark_of(rrow)
            self.assertIsNotNone(m)
            self.assertNotIn(rrow["id"], [e["id"] for e in exits.pool(self.w.runner)])
            with open(xcount.slots_path(), encoding="utf-8") as f:
                self.assertEqual(json.load(f)["slots"].get(rrow["id"]), m)
            write_ru_pool([])                                               # the reader of both: released
            exits.pool(self.w.runner, roles=exits.ROLES)
            with open(xcount.slots_path(), encoding="utf-8") as f:
                self.assertNotIn(rrow["id"], json.load(f)["slots"])


class RoundTest(S1World):
    XCOUNT = True                   # the scenarios have it off (tests/gwcase.py)

    def setUp(self):
        super().setUp()
        p = mock.patch.object(collect, "_clock_synced", lambda runner: False)   # a counter read: the minute asks
        p.start()
        self.addCleanup(p.stop)

    def key(self, eid):
        return xcount.key_of({"id": eid})

    def test_round_makes_the_objects_and_reads_them(self):
        self.round()
        t = self.w.nft.tables["kaskad"]
        self.assertEqual([c for c in t["chains"] if c.startswith("gw_xc")], ["gw_xc_out", "gw_xc_in"])
        self.assertIn("gw_xtx_" + self.key(self.vid), t["counters"])
        self.assertFalse([c for c in self.w.nft.tables6["kaskad6"]["counters"] if c.startswith("gw_x")])  # IPv4 exit
        self.assertEqual(net.verify(state.load(), nft.read_live(self.w.runner)), [])   # no drift of the gateway part
        self.assertEqual(nft.verify(state.load(), nft.read_live(self.w.runner)), [])
        self.w.nft.set_counter("gw_xrx_" + self.key(self.vid), 10, 123456)
        self.round()
        self.assertEqual(collect.MEM.rxtx.get(self.vid), (123456, 0))

    def test_gw_disable_takes_them_away(self):
        self.round()
        live = nft.read_live(self.w.runner)
        text = net.teardown_script(live)
        lines = text.splitlines()
        k = self.key(self.vid)
        self.assertLess(lines.index("delete chain ip kaskad gw_xc_out"), lines.index("delete counter ip kaskad gw_xtx_" + k))
        self.assertIn("delete counter ip kaskad gw_xrx_" + k, lines)
        rc, _, err = self.w.nft(["nft", "-f", "-"], text)
        self.assertEqual(rc, 0, err)
        self.assertFalse([c for c in self.w.nft.tables.get("kaskad", {}).get("counters", {}) if c.startswith("gw_x")])

    def marks(self):
        return dict((e["id"], xcount.mark_of(e)) for e in exits.pool(self.w.runner, roles=exits.ROLES))

    def test_exit_deleted_above_and_tables_made_anew(self):
        """The review of 2e and the re-stand B4 on the collector: Oslo (Vision, line 1) above Vienna (Vision, line 2).
        Oslo moved 100 GB, Vienna 1 GB; Oslo deleted — Vienna goes to line 1 and KEEPS its mark (B4: before, 0x402 ->
        0x401, and what its open sockets sent on 0x402 was counted nowhere); then a full apply takes our objects of
        ``ip kaskad`` away and ``ip6 kaskad6`` is made anew. traffic.json of Vienna takes only what went through it:
        5 MB, then 2 MB (+99 GB on the code before the review)."""
        from tests.fakes_gw import VLESS_A, awg_line, write_pool
        oslo = VLESS_A.replace("11111111-2222", "99999999-2222").replace("198.51.100.20", "198.51.100.22") \
            .replace("#Vienna", "#Oslo")
        awg = awg_line(2)
        write_pool([oslo, VLESS_A, awg])
        with mock.patch.object(collect, "_clock_synced", lambda runner: True):
            for _ in range(3):
                self.round(60)
            fk = self.w.nft
            self.assertEqual(len(fk.tables["kaskad"]["chains"]["gw_xc_in"]["rules"]), 4)    # both exits counted
            m = self.marks()
            mo, mv = m[exits.exit_id(oslo)], m[self.vid]
            self.assertEqual(len({mo, mv}), 2)
            traffic(fk, 4, mo, rx=100 * GB)                                 # Oslo
            traffic(fk, 4, mv, rx=1 * GB)                                   # Vienna
            self.round(60)
            base = collect._traffic_doc()["exits"][self.vid]["period_bytes"]
            write_pool([VLESS_A, awg])                                      # Oslo deleted: Vienna on line 1
            for _ in range(2):
                self.round(60)
            self.assertEqual(self.marks()[self.vid], mv)                    # B4: its mark stays
            self.assertEqual(collect._traffic_doc()["exits"][self.vid]["period_bytes"], base)
            traffic(fk, 4, mv, rx=5 * 10 ** 6)                              # its sockets, open before the delete or new
            traffic(fk, 4, mo, rx=7 * 10 ** 6)                              # Oslo's still open: nobody's
            self.round(60)
            self.assertEqual(collect._traffic_doc()["exits"][self.vid]["period_bytes"], base + 5 * 10 ** 6)
            rc, _, err = fk(["nft", "-f", "-"], "\n".join(xcount.teardown_lines(nft.read_live(self.w.runner))) + "\n")
            self.assertEqual(rc, 0, err)                                    # a full apply: our objects gone
            fk(["nft", "delete", "table", "ip6", "kaskad6"], None)
            fk(["nft", "-f", "-"], "add table ip6 kaskad6\n")
            for _ in range(2):
                self.round(60)
            traffic(fk, 4, mv, rx=2 * 10 ** 6)
            self.round(60)
            self.assertEqual(collect._traffic_doc()["exits"][self.vid]["period_bytes"], base + 7 * 10 ** 6)

    def test_held_mark_freed_by_the_round_after_a_restart_of_xray(self):
        """Final stand of 3.3.7.23, F4-a, on the collector: Oslo (Vision) deleted — its mark held by the running xray;
        ``systemctl restart kaskad-gw-xray``; the panel (no runner) is the first to read the pool with Rome — Rome takes
        a fresh mark and the collector's pool read sees nothing new. Before: the held mark stayed for good. Now the
        round frees it (the state of xray asked at most every FREE_EVERY s, outside the lock) and Bern takes it."""
        from tests.fakes_gw import VLESS_A, awg_line, write_pool

        def vl(n, name):
            return VLESS_A.replace("11111111-2222", "%08d-2222" % n) \
                .replace("198.51.100.20", "198.51.100.%d" % (40 + n)).replace("#Vienna", "#" + name)
        oslo, rome, bern = vl(1, "Oslo"), vl(2, "Rome"), vl(3, "Bern")
        awg = awg_line(2)
        xs, asked = {"x": "boot-1:1000"}, []

        def xray_now(runner):
            if runner is None:
                return None
            asked.append((self.now, self.lock_free()))
            return xs["x"]

        def panel():                                                        # panel/api.py: the pool without a runner
            return dict((e["id"], xcount.mark_of(e)) for e in exits.pool(roles=exits.ROLES))

        def held():
            with open(xcount.slots_path(), encoding="utf-8") as f:
                return json.load(f)["held"]
        with mock.patch.object(xcount, "xray_now", xray_now):
            write_pool([oslo, VLESS_A, awg])
            for _ in range(2):
                self.round()
            mo = panel()[exits.exit_id(oslo)]
            write_pool([VLESS_A, awg])                                      # Oslo deleted
            for _ in range(3):
                self.round()
            self.assertEqual(list(held()), ["0x%03x" % mo])                 # held by the xray that runs
            n = len(asked)
            for _ in range(3):
                self.round()                                                # 30 s, the same xray: asked once at most
            self.assertLessEqual(len(asked) - n, 1)
            self.assertEqual(list(held()), ["0x%03x" % mo])
            xs["x"] = "boot-1:2000"                                         # systemctl restart kaskad-gw-xray
            write_pool([VLESS_A, awg, rome])
            self.assertNotEqual(panel()[exits.exit_id(rome)], mo)           # the panel saw Rome first
            for _ in range(7):
                self.round()                                                # 70 s: at least one round asks
            self.assertEqual(held(), {})
            write_pool([VLESS_A, awg, rome, bern])
            self.assertEqual(panel()[exits.exit_id(bern)], mo)
        self.assertTrue(asked and all(free for _t, free in asked))          # systemctl never under the lock

    def lock_free(self):
        import fcntl
        import os
        try:
            fd = os.open(os.path.join(os.path.dirname(xcount.slots_path()), xcount.SLOTS_LOCK), os.O_RDWR | os.O_CREAT,
                         0o600)
        except OSError:
            return True
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            fcntl.flock(fd, fcntl.LOCK_UN)
            return True
        except OSError:
            return False
        finally:
            os.close(fd)


if __name__ == "__main__":
    unittest.main()
