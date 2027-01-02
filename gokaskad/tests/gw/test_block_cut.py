"""LV8 (k3/handoff/FIND-scheme-2026-11-14.md, decided 14.11): a change that takes the way out from an address — a route
«block», a pause of the user, a device off, the last step «блок» of its group — cuts its open connections at once,
after the new table is in; a move between exits cuts nothing. The kernel keeps the ct mark of an established connection
and gw_pre returns it before the route map: out of gw_live its packets are dropped, but an address kept alive for Russia
alone (gw_ruonly) passed the drop and its download went on through the old exit (the hub: 4,3 Mbit/s 37 s after
«Блок · трафик отбрасывается»). ``net.lost_way`` (pure), ``net.flush_lost`` (conntrack, both families), the collector's
``update_map`` and every ``nft.apply`` (``SECTION.applied``: gw apply, the panel, the CLI)."""

from unittest import mock

from kaskad import nft, secrets, state
from kaskad.errors import KaskadError
from kaskad.gw import addr, collect, exits, model, net, ops, peek, v6net, xray
from kaskad.i18n import tr
from tests.gw.test_collect_s1 import S1World
from tests.gw.v6t_case import V6Case
from tests.test_rules_gw import RulesGwCase

A, B, C = "10.77.1.10", "10.77.1.11", "10.77.1.12"
K = 0x4b000000
EXIT1, EXIT2, VLESS = 0x102, 0x103, 0x301


def sides(live=(), ruonly=(), rd=(), rx=None):
    return (set(live), set(ruonly), set(rd), dict(rx or {}))


class LostWayTest(RulesGwCase):
    """The pure function: who loses what (no conntrack)."""

    def test_out_of_gw_live_keeps_nothing(self):
        """A route «block», a pause, a device off or deleted, the last step «блок» without Russia: out of gw_live."""
        got = net.lost_way(sides(live=[A, B]), sides(live=[B]))
        self.assertEqual(got, {A: frozenset()})

    def test_into_gw_ruonly_keeps_russia_dns_and_the_ping(self):
        got = net.lost_way(sides(live=[A], rd=[A]), sides(live=[A], ruonly=[A], rd=[A]))
        self.assertEqual(got, {A: frozenset({0x0, exits.MARK_DIRECT})})
        rx = net.lost_way(sides(live=[A], rx={A: 0x1c9}), sides(live=[A], ruonly=[A], rx={A: 0x1c9}))
        self.assertEqual(rx, {A: frozenset({0x0, 0x1c9})})                 # Russia through its Russian group's exit
        blocked_rx = net.lost_way(sides(live=[A]), sides(live=[A], ruonly=[A], rx={A: exits.MARK_BLOCK}))
        self.assertEqual(blocked_rx, {A: frozenset({0x0})})                # 0x2ff is never a way to keep

    def test_moves_between_exits_and_to_direct_cut_nothing(self):
        """The owner's decision: only a block cuts; the address stays in gw_live, out of gw_ruonly."""
        self.assertEqual(net.lost_way(sides(live=[A, B, C]), sides(live=[A, B, C])), {})

    def test_ruonly_stays_ruonly_nothing_more(self):
        self.assertEqual(net.lost_way(sides(live=[A], ruonly=[A], rd=[A]), sides(live=[A], ruonly=[A], rd=[A])), {})

    def test_ruonly_to_a_full_block(self):
        self.assertEqual(net.lost_way(sides(live=[A], ruonly=[A], rd=[A]), sides()), {A: frozenset()})

    def test_never_out_before_nothing(self):
        """A new device already blocked, an address blocked twice — idempotent."""
        self.assertEqual(net.lost_way(sides(live=[B]), sides(live=[B])), {})
        after = sides(live=[B], ruonly=[B], rd=[B])
        self.assertEqual(net.lost_way(after, after), {})

    def test_unknown_sides_nothing(self):
        for before, after in ((None, sides(live=[A])), (sides(live=[A]), None), (None, None)):
            self.assertEqual(net.lost_way(before, after), {})

    def test_way_sides_of_a_table_without_the_gateway(self):
        self.assertIsNone(net.way_sides(None))
        self.assertIsNone(net.way_sides({"set_info": {}}))


class FlushLostTest(RulesGwCase):
    def setUp(self):
        super().setUp()
        self.st = self.scenario()
        net.CUT_TOLD["no_ct"] = False
        self.ct = self.w.conntrack
        self.ct.flows = 0                               # a source not in by_src: nothing to delete
        del self.ct.calls[:]

    def test_out_of_gw_live_every_connection_of_it(self):
        self.ct.by_src = {A: {K | EXIT1: 2, K | exits.MARK_DIRECT: 1, K: 1}, C: {K | VLESS: 1}}
        n = net.flush_lost(self.w.runner, self.st, {A: frozenset(), B: frozenset()})
        self.assertEqual(n, 4)
        self.assertEqual(self.ct.src_calls(), [["-D", "-s", A], ["-D", "-s", B]])       # few: per address, no listing
        self.assertEqual(self.ct.by_src, {A: {}, C: {K | VLESS: 1}})                    # C is not touched

    def test_ruonly_only_what_it_may_not_keep(self):
        self.ct.by_src = {A: {K | EXIT1: 2, K | VLESS: 1, K | exits.MARK_DIRECT: 1, K: 3}}
        n = net.flush_lost(self.w.runner, self.st, {A: frozenset({0x0, exits.MARK_DIRECT})})
        self.assertEqual(n, 3)
        self.assertEqual(self.ct.by_src[A], {K | exits.MARK_DIRECT: 1, K: 3})          # Russia and DNS stay
        self.assertIn(["-D", "-s", A, "--mark", "0x%x" % (K | EXIT1)], self.ct.calls)
        self.assertNotIn(["-D", "-s", A], self.ct.calls)

    def test_many_devices_one_listing(self):
        """A group lost its last exit: 200 devices at once — one listing, a deletion only where there is a connection;
        the one alive for Russia loses its exit only."""
        lost = dict(("10.77.1.%d" % i, frozenset()) for i in range(10, 210))
        lost["10.77.1.88"] = frozenset({0x0, exits.MARK_DIRECT})
        self.ct.by_src = {"10.77.1.77": {K | EXIT1: 1}, "10.77.1.88": {K | EXIT1: 1, K | exits.MARK_DIRECT: 2}}
        self.assertEqual(net.flush_lost(self.w.runner, self.st, lost), 2)
        self.assertEqual(self.ct.src_calls(), [["-L", "-s", str(addr.base(self.st))], ["-D", "-s", "10.77.1.77"],
                                               ["-D", "-s", "10.77.1.88", "--mark", "0x%x" % (K | EXIT1)]])
        self.assertEqual(self.ct.by_src["10.77.1.88"], {K | exits.MARK_DIRECT: 2})

    def test_a_refused_listing_goes_per_address(self):
        self.ct.by_src = {A: {K | EXIT1: 1}, C: {K | EXIT1: 1, K | exits.MARK_DIRECT: 1}}
        real = self.ct._src_call

        def old(a):                                     # conntrack without a network in -s: the listing refused
            if a[:1] == ["-L"] and "/" in a[-1]:
                return 2, "", "conntrack v1.4.4 (conntrack-tools): Bad parameter `-s'\n"
            return real(a)
        lost = dict(("10.77.2.%d" % i, frozenset()) for i in range(10, 30))         # many: a listing is tried
        lost.update({A: frozenset(), C: frozenset({0x0, exits.MARK_DIRECT})})
        with mock.patch.object(self.ct, "_src_call", side_effect=old):
            n = net.flush_lost(self.w.runner, self.st, lost)
        self.assertEqual(n, 2)
        self.assertIn(["-L", "-s", str(addr.base(self.st))], self.ct.calls)
        self.assertEqual(self.ct.by_src, {A: {}, C: {K | exits.MARK_DIRECT: 1}})
        self.assertIn(["-D", "-s", A], self.ct.calls)
        self.assertIn(["-L", "-s", C], self.ct.calls)

    def test_without_conntrack_nothing_and_told_once(self):
        self.w.runner.binaries.discard("conntrack")
        with mock.patch.object(net.util, "log_tr") as log:
            self.assertIsNone(net.flush_lost(self.w.runner, self.st, {A: frozenset()}))
            self.assertIsNone(net.flush_lost(self.w.runner, self.st, {B: frozenset()}))
            self.assertIsNone(net.cut_lost(self.w.runner, self.st, {B: frozenset()}))
        self.assertEqual(self.ct.calls, [])
        self.assertEqual([c.args[0] for c in log.call_args_list], ["gw_net.log.cut_no_conntrack"])

    def test_only_addresses_of_the_base_reach_the_argv(self):
        bad = {"10.77.1.10; rm -rf /": frozenset(), "-s": frozenset(), "8.8.8.8": frozenset(), "": frozenset(),
               "fd00::1": frozenset(), None: frozenset(), "10.77.1.300": frozenset()}
        self.assertEqual(net.flush_lost(self.w.runner, self.st, bad), 0)
        self.assertEqual(self.ct.calls, [])

    def test_cut_lost_never_raises(self):
        with mock.patch.object(net, "flush_lost", side_effect=RuntimeError("boom")):
            self.assertIsNone(net.cut_lost(self.w.runner, self.st, {A: frozenset()}))
        self.assertEqual(net.cut_lost(self.w.runner, self.st, {}), 0)

    def lines(self, lost):
        with mock.patch.object(net.util, "log_tr") as log:
            n = net.flush_lost(self.w.runner, self.st, lost)
        return n, [c.kwargs for c in log.call_args_list if c.args[0] == "gw_net.log.cut"]

    def test_one_line_per_cut_counts_only(self):
        """Z3: one line — the devices cut, the entries, the errors; no address in it (counts only)."""
        self.ct.by_src = {A: {K | EXIT1: 2}, C: {K | EXIT1: 1, K | exits.MARK_DIRECT: 1}}
        n, said = self.lines({A: frozenset(), B: frozenset(), C: frozenset({0x0, exits.MARK_DIRECT})})
        self.assertEqual(n, 3)
        self.assertEqual(said, [{"devices": 2, "flows": 3, "errors": 0}])           # B had nothing: not counted
        for lang in ("ru", "en"):
            from kaskad.i18n import use_lang
            with use_lang(lang):
                text = tr("gw_net.log.cut", **said[0])
            self.assertNotIn("{", text)
            self.assertNotIn("10.77.", text)
            self.assertIn("2", text)

    def test_nothing_to_cut_no_line(self):
        self.ct.by_src = {}
        self.assertEqual(self.lines({A: frozenset(), B: frozenset()}), (0, []))

    def test_a_failing_conntrack_is_counted(self):
        """Z3: conntrack -D refused (rc 1, not «0 flow entries») — counted as an error, said in the same line."""
        self.ct.by_src = {A: {K | EXIT1: 1}, C: {K | EXIT1: 1}}
        real = self.ct._src_call

        def refused(a):
            if a[:1] == ["-D"]:
                return 1, "", "conntrack v1.4.7 (conntrack-tools): Operation failed: Operation not permitted\n"
            return real(a)
        with mock.patch.object(self.ct, "_src_call", side_effect=refused):
            n, said = self.lines({A: frozenset(), C: frozenset({0x0})})
        self.assertEqual(n, 0)
        self.assertEqual(said, [{"devices": 0, "flows": 0, "errors": 2}])
        self.assertEqual(self.ct.by_src, {A: {K | EXIT1: 1}, C: {K | EXIT1: 1}})

    def test_a_refused_listing_of_one_address_is_an_error(self):
        real = self.ct._src_call
        self.ct.by_src = {C: {K | EXIT1: 1}}

        def refused(a):
            if a[:1] == ["-L"]:
                return 1, "", "conntrack v1.4.7 (conntrack-tools): Operation failed: invalid parameters\n"
            return real(a)
        with mock.patch.object(self.ct, "_src_call", side_effect=refused):
            self.assertEqual(self.lines({C: frozenset({0x0})}), (0, [{"devices": 0, "flows": 0, "errors": 1}]))


class FlushLost6Test(V6Case):
    def test_the_twins_of_ipv6(self):
        st = self.v6_on()
        a6, c6 = v6net.addr6(st, A), v6net.addr6(st, C)
        ct = self.w.conntrack
        ct.by_src = {A: {K | EXIT1: 1}, a6: {K | VLESS: 2, K | exits.MARK_DIRECT: 1}, c6: {K | VLESS: 1}}
        del ct.calls[:]
        n = net.flush_lost(self.w.runner, st, {A: frozenset(), C: frozenset({0x0, exits.MARK_DIRECT})})
        self.assertEqual(n, 1 + 3 + 1)
        self.assertIn(["-L", "-f", "ipv6", "-s", c6], ct.calls)                     # few: per address
        self.assertIn(["-D", "-f", "ipv6", "-s", a6], ct.calls)
        self.assertIn(["-D", "-f", "ipv6", "-s", c6, "--mark", "0x%x" % (K | VLESS)], ct.calls)
        self.assertEqual(ct.by_src, {A: {}, a6: {}, c6: {}})

    def test_many_one_listing_of_the_prefix(self):
        st = self.v6_on()
        lost = dict(("10.77.1.%d" % i, frozenset()) for i in range(10, 40))
        a6 = v6net.addr6(st, "10.77.1.20")
        self.w.conntrack.by_src = {a6: {K | VLESS: 1}}
        del self.w.conntrack.calls[:]
        self.assertEqual(net.flush_lost(self.w.runner, st, lost), 1)
        six = [c for c in self.w.conntrack.src_calls() if "ipv6" in c]
        self.assertEqual(six, [["-L", "-f", "ipv6", "-s", str(v6net.prefix(st))], ["-D", "-f", "ipv6", "-s", a6]])

    def test_ipv6_off_no_twin(self):
        st = self.scenario()
        ct = self.w.conntrack
        del ct.calls[:]
        net.flush_lost(self.w.runner, st, {A: frozenset()})
        self.assertFalse([c for c in ct.calls if "ipv6" in c])


class CutWorld(RulesGwCase):
    """The scenario with «Мама» (d1 10.77.1.10, d3 10.77.1.12) on «Россия напрямую» with the consent; «Дача» (d2)."""

    def setUp(self):
        super().setUp()
        net.CUT_TOLD["no_ct"] = False

    def world(self):
        st = self.ru_state()
        nft.apply(st, self.w.runner)
        self.ct = self.w.conntrack
        return st

    def dec(self, st, alive=None):
        pool = exits.pool(self.w.runner, roles=exits.ROLES)
        return exits.decision(st, pool_exits=pool, **({} if alive is None else {"alive": set(alive)}))

    def mark(self, ip):
        return self.w.nft.elements("gw_route")[ip]

    def flows(self, **by):
        self.ct.by_src = dict((ip, dict(m)) for ip, m in by.items())
        del self.ct.calls[:]

    def cut_of(self, ip):
        return [c for c in self.ct.src_calls() if c[:1] == ["-D"] and c[2:3] == [ip]]


class CollectorCutTest(CutWorld):
    """The collector's round (``update_map`` with the decision in memory) — where the last step «блок» comes."""

    def test_the_last_step_block_with_russia_keeps_russia_only(self):
        """LV8, step 6c: every exit of the group gone, «блок»; d1 stays alive for Russia (gw_ruonly) — its connection
        through the exit goes, its Russian one and its DNS stay. d3 (fail «direct») goes direct — nothing cut."""
        st = self.world()
        m1, m3 = self.mark(A), self.mark(C)
        self.assertNotIn(m1, (exits.MARK_BLOCK, exits.MARK_DIRECT))
        self.flows(**{A: {K | m1: 2, K | exits.MARK_DIRECT: 1, K: 1}, C: {K | m3: 1}})
        self.assertTrue(net.update_map(self.w.runner, state.load(), decision=self.dec(st, alive=())))
        self.assertIn(A, self.w.nft.elements("gw_ruonly"))
        self.assertEqual(self.mark(A), exits.MARK_BLOCK)
        self.assertEqual(self.ct.by_src[A], {K | exits.MARK_DIRECT: 1, K: 1})
        self.assertEqual(self.ct.by_src[C], {K | m3: 1})                          # a move to «direct» is no block
        self.assertEqual(self.cut_of(C), [])

    def test_a_move_between_exits_cuts_nothing(self):
        st = self.world()
        m1 = self.mark(A)
        others = [e["id"] for e in exits.pool(self.w.runner) if e.get("mark") != m1]
        self.assertTrue(others)
        self.flows(**{A: {K | m1: 1}, C: {K | self.mark(C): 1}})
        self.assertTrue(net.update_map(self.w.runner, state.load(), decision=self.dec(st, alive=others)))
        self.assertNotEqual(self.mark(A), m1)
        self.assertNotIn(self.mark(A), (exits.MARK_BLOCK, exits.MARK_DIRECT))
        self.assertEqual(self.cut_of(A), [])
        self.assertEqual(self.ct.by_src[A], {K | m1: 1})

    def test_a_failing_cut_never_stops_the_map(self):
        st = self.world()
        with mock.patch.object(net, "lost_way", side_effect=RuntimeError("boom")):
            self.assertTrue(net.update_map(self.w.runner, state.load(), decision=self.dec(st, alive=())))
        self.assertEqual(self.mark(A), exits.MARK_BLOCK)

    def test_the_same_round_again_cuts_nothing(self):
        st = self.world()
        self.flows(**{A: {K | self.mark(A): 1}})
        dead = self.dec(st, alive=())
        net.update_map(self.w.runner, state.load(), decision=dead)
        self.flows(**{A: {K | 0x1ff: 1}})
        self.assertFalse(net.update_map(self.w.runner, state.load(), decision=dead))
        self.assertEqual(self.ct.src_calls(), [])


class ApplyCutTest(CutWorld):
    """``gw apply`` (``ops._apply`` -> ``nft.apply``): the panel, the CLI, the scheme's drag to «Блок»."""

    def apply(self, st):
        state.save(st)
        return ops._apply(state.load(), secrets.load(), self.w.runner, probe=False)

    def test_route_block_by_choice(self):
        st = self.world()
        self.flows(**{A: {K | self.mark(A): 2, K | exits.MARK_DIRECT: 1}, C: {K | self.mark(C): 1}})
        model.get_device(st, "d-00000001")["route"] = {"via": "block"}
        res = self.apply(st)
        self.assertNotIn(A, self.w.nft.elements("gw_live"))
        self.assertEqual(self.ct.by_src[A], {})                                   # all of it, Russia too: by choice
        self.assertEqual(self.cut_of(C), [])
        self.assertEqual(res["nft"].get("cut"), 3)

    def test_user_paused(self):
        st = self.world()
        self.flows(**{A: {K | self.mark(A): 1}, C: {K | self.mark(C): 1}, "10.77.3.10": {K | EXIT1: 1}})
        model.find_user(st, "u-00000001")["enabled"] = False
        self.apply(st)
        self.assertEqual((self.ct.by_src[A], self.ct.by_src[C]), ({}, {}))
        self.assertEqual(self.ct.by_src["10.77.3.10"], {K | EXIT1: 1})          # «Дача» is not paused

    def test_device_off(self):
        st = self.world()
        self.flows(**{A: {K | self.mark(A): 1}, C: {K | self.mark(C): 1}})
        model.get_device(st, "d-00000003")["enabled"] = False
        self.apply(st)
        self.assertEqual(self.ct.by_src, {A: {K | self.mark(A): 1}, C: {}})

    def test_a_route_to_another_exit_cuts_nothing(self):
        st = self.world()
        m3 = self.mark(C)
        self.flows(**{C: {K | m3: 1}})
        model.get_device(st, "d-00000003")["route"] = {"via": "exit:" + self.aid, "fail": "direct"}
        res = self.apply(st)
        self.assertNotEqual(self.mark(C), m3)
        self.assertEqual(self.ct.by_src[C], {K | m3: 1})
        self.assertNotIn("cut", res["nft"])

    def test_a_section_that_fails_never_fails_the_apply(self):
        st = self.world()
        model.get_device(st, "d-00000001")["route"] = {"via": "block"}
        state.save(st)
        with mock.patch.object(net, "lost_way", side_effect=RuntimeError("boom")):
            res = nft.apply(state.load(), self.w.runner)
        self.assertTrue(res["ok"])
        self.assertNotIn(A, self.w.nft.elements("gw_live"))


class SpreadTransientTest(S1World):
    """Z1 (the reviewer's probe_spread): gw_pre unreadable for a tick takes a device «по соединениям» out of gw_route
    (С-1: blocked, never direct) — it is back the next tick: its open connections are not cut."""

    def test_a_transient_spread_failure_cuts_nothing(self):
        ip = "10.77.1.10"
        st = state.load()
        self.assertTrue(net.update_map(self.w.runner, st, elems={ip: net.MARK_SPREAD}))
        self.assertIn(ip, self.w.nft.elements("gw_live"))
        ct = self.w.conntrack
        ct.by_src = {ip: {K | EXIT1: 3}}
        del ct.calls[:]
        live = peek.read(self.w.runner)
        with mock.patch.object(net, "_chain_items", return_value=(None, "nft: busy")):
            self.assertTrue(net.update_map(self.w.runner, st, live=live, elems={ip: net.MARK_SPREAD}))
        self.assertNotIn(ip, self.w.nft.elements("gw_live"))                       # out for this tick (С-1) …
        self.assertEqual(ct.src_calls(), [])                                        # … its connections kept
        self.assertEqual(ct.by_src, {ip: {K | EXIT1: 3}})
        net.update_map(self.w.runner, st, elems={ip: net.MARK_SPREAD})             # back the next tick
        self.assertIn(ip, self.w.nft.elements("gw_live"))
        self.assertEqual(ct.by_src, {ip: {K | EXIT1: 3}})


class OrderTest(CutWorld):
    """P1: the table first, then conntrack; a table refused cuts nothing."""

    def commits_and_cuts(self):
        calls = [a for a, _ in self.w.runner.calls]
        commits = [i for i, a in enumerate(calls) if a[:1] == ["nft"] and "-f" in a and "-c" not in a]
        cuts = [i for i, a in enumerate(calls) if a[:2] == ["conntrack", "-D"] and "-s" in a]
        return commits, cuts

    def test_the_map_goes_in_before_the_first_deletion(self):
        st = self.world()
        self.flows(**{A: {K | self.mark(A): 1}})
        del self.w.runner.calls[:]
        self.assertTrue(net.update_map(self.w.runner, state.load(), decision=self.dec(st, alive=())))
        commits, cuts = self.commits_and_cuts()
        self.assertTrue(commits and cuts)
        self.assertLess(max(commits), min(cuts))

    def test_the_apply_goes_in_before_the_first_deletion(self):
        st = self.world()
        self.flows(**{A: {K | self.mark(A): 1}})
        model.get_device(st, "d-00000001")["route"] = {"via": "block"}
        state.save(st)
        del self.w.runner.calls[:]
        nft.apply(state.load(), self.w.runner)
        commits, cuts = self.commits_and_cuts()
        self.assertTrue(commits and cuts)
        self.assertLess(max(commits), min(cuts))

    def test_a_refused_map_cuts_nothing(self):
        st = self.world()
        self.flows(**{A: {K | self.mark(A): 1}})
        self.w.nft.fail_apply = "Error: Could not process rule: Device or resource busy"
        with self.assertRaises(KaskadError):
            net.update_map(self.w.runner, state.load(), decision=self.dec(st, alive=()))
        self.assertEqual(self.cut_of(A), [])
        self.assertEqual(self.ct.by_src[A], {K | self.mark(A): 1})

    def test_a_refused_apply_cuts_nothing(self):
        st = self.world()
        m = self.mark(A)
        self.flows(**{A: {K | m: 1}})
        model.get_device(st, "d-00000001")["route"] = {"via": "block"}
        state.save(st)
        self.w.nft.fail_apply = "Error: Could not process rule: Device or resource busy"
        with self.assertRaises(KaskadError):
            nft.apply(state.load(), self.w.runner)
        self.assertEqual(self.cut_of(A), [])
        self.assertEqual(self.ct.by_src[A], {K | m: 1})


class _Stop(Exception):
    pass


class CollectorLockTest(CutWorld):
    """Z2: the collector's cut runs after the state lock is released (a write of the panel never waits for conntrack);
    P5: a way given back between the lock and the cut is not cut."""

    def tick(self, dead, between=None):
        """``collect.tick`` with this round's map — the decision ``dead`` (the real ``update_map`` under the real lock);
        stopped right after the cut (``_after`` — the rest of the round is not what is tested)."""
        def exits_tick(st, runner, log=None, legs=True, probed=None, later=None):
            self.held_in_tick = state.held()
            return {"map_changed": net.update_map(runner, st, decision=dead, later=later), "events": []}
        real_still = net.still_lost

        def still(runner, lost):
            if between:
                between()
            return real_still(runner, lost)
        seen = {}
        real_call = self.ct._src_call

        def spy(a):
            if a[:1] == ["-D"]:
                seen.setdefault("held", []).append(state.held())
            return real_call(a)
        def stop(runner, st, res, *a):
            seen["res"] = res
            raise _Stop()
        with mock.patch.object(collect, "probe_round", return_value={"pool": [], "legs": {}, "probed": {}}), \
                mock.patch.object(collect, "exits_tick", side_effect=exits_tick), \
                mock.patch.object(net, "still_lost", side_effect=still), \
                mock.patch.object(self.ct, "_src_call", side_effect=spy), \
                mock.patch.object(collect, "_after", side_effect=stop):
            with self.assertRaises(_Stop):
                collect.tick(self.w.runner)
        return seen

    def test_the_cut_runs_with_the_lock_free(self):
        st = self.world()
        m1 = self.mark(A)
        self.flows(**{A: {K | m1: 2, K | exits.MARK_DIRECT: 1}})
        self.ct.flows = 0                                                           # the others: nothing open
        seen = self.tick(self.dec(st, alive=()))
        self.assertTrue(self.held_in_tick)                                          # the map: under the lock
        self.assertTrue(seen["held"])
        self.assertFalse(any(seen["held"]))                                         # every deletion: after it
        self.assertEqual(self.ct.by_src[A], {K | exits.MARK_DIRECT: 1})
        self.assertEqual(seen["res"]["cut"], 2)

    def test_a_slow_conntrack_never_holds_the_lock(self):
        """A conntrack that hangs (the sleeping FakeConntrack of the finding) is met with the lock free: another
        process takes the state lock meanwhile."""
        st = self.world()
        self.flows(**{A: {K | self.mark(A): 1}})
        took = []
        real_call = self.ct._src_call

        def slow(a):
            if a[:1] == ["-D"]:
                with state.locked(timeout=0.5):                                    # as a write of the panel would
                    took.append(True)
            return real_call(a)
        with mock.patch.object(self.ct, "_src_call", side_effect=slow):
            self.tick(self.dec(st, alive=()))
        self.assertTrue(took)                                                       # every deletion: lock free

    def test_a_way_given_back_meanwhile_is_not_cut(self):
        """P5: a write of the panel between the lock and the cut gave the address its exits back — not cut."""
        st = self.world()
        m1 = self.mark(A)
        self.flows(**{A: {K | m1: 2}})
        alive = self.dec(st)
        seen = self.tick(self.dec(st, alive=()), between=lambda: net.update_map(self.w.runner, state.load(),
                                                                                decision=alive))
        self.assertEqual(self.mark(A), m1)
        self.assertEqual(self.cut_of(A), [])
        self.assertEqual(self.ct.by_src[A], {K | m1: 2})
        self.assertFalse(seen["res"].get("cut"))

    def test_still_lost(self):
        st = self.world()
        net.update_map(self.w.runner, state.load(), decision=self.dec(st, alive=()))     # A: gw_ruonly now
        self.assertIn(A, self.w.nft.elements("gw_ruonly"))
        keep = frozenset({0x0, exits.MARK_DIRECT})
        self.assertIn(C, self.w.nft.elements("gw_live"))                          # d3: «direct» as its fail
        self.assertNotIn(C, self.w.nft.elements("gw_ruonly"))
        got = net.still_lost(self.w.runner, {A: keep, C: frozenset(), "10.77.9.9": frozenset()})
        self.assertEqual(got, {A: keep, "10.77.9.9": frozenset()})                # C has its way: out of the cut
        self.assertEqual(net.still_lost(self.w.runner, {A: frozenset()}), {})      # A has its Russia: never all of it
        with mock.patch.object(peek, "read", return_value=None):
            self.assertEqual(net.still_lost(self.w.runner, {C: frozenset()}), {C: frozenset()})


class OwnerThreadTest(CutWorld):
    """Z5: ``ops._apply(owner=…)`` reaches ``xray.apply_now``; ``gw apply --auto`` is owner False."""

    def test_owner_threads_to_xray(self):
        st = self.world()
        state.save(st)
        got = []
        real = xray.apply_now

        def spy(*a, **kw):
            got.append(kw.get("owner"))
            return real(*a, **kw)
        with mock.patch.object(xray, "apply_now", side_effect=spy):
            ops._apply(state.load(), secrets.load(), self.w.runner, probe=False)
            ops._apply(state.load(), secrets.load(), self.w.runner, probe=False, owner=False)
        self.assertEqual(got, [True, False])
