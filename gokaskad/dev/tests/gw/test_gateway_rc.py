"""3.4 RC. Domestic routes, stable Xray probes and migration of the exit quota."""
from unittest import mock

from kaskad import paths, state, tz
from kaskad.errors import KaskadError
from kaskad.gw import assign, collect, exits, exitsubs, model, pins, policy, policy_ops, rev, xcount, xray
from kaskad.gw.inbounds.socks5 import Socks5Inbound
from kaskad.rules import priority
from tests.fakes_gw import write_pool
from tests.gw.test_collect_s1 import S1World
from tests.gw.test_ru_target import D1, HOME, RuWorld
from tests.gw.test_xcount import row


class DomesticGroupTest(RuWorld):
    def test_removed_domestic_group_does_not_reappear_from_a_stale_decision(self):
        st = self.world(fail="direct")
        dev = self.dev(st)
        model.set_route(dev, model.ALL_RU_GROUP, fail="block", st=st)
        dec = self.dec(st)
        old_route = model.route_of(st, dev)
        st["gateway"]["exit_policy"]["groups"] = [
            g for g in st["gateway"]["exit_policy"]["groups"] if g["id"] != HOME]
        self.assertIsNotNone(policy.group(dec["policy"], HOME))
        self.assertEqual(exits.fail_of(st, old_route, dec), "block")
        self.assertEqual(exits.target(st, dev, dec)["mark"], exits.MARK_BLOCK)
        self.assertEqual(exits.target(st, dev, dec)["xray"], {"outboundTag": exits.FAIL_BLOCK})

    def test_domestic_assignment_activity_and_least_conn_also_with_ru_via(self):
        for via in ("direct", HOME):
            with self.subTest(via=via), mock.patch.object(collect, "MEM", collect.Mem()):
                st = self.world(via=via)
                d = self.dev(st)
                model.set_route(d, model.ALL_RU_GROUP, fail="block", st=st)
                dec = self.dec(st)
                pol = dec["policy"]
                group = policy.group(pol, HOME)
                group["tiers"][0]["method"] = "least_conn"
                self.assertEqual(exits.route_group(st, model.route_of(st, d), dec), (HOME, group, False))
                devices = collect.devices_by_group(st, pol, dec["states"])
                self.assertEqual([r for r in devices[HOME] if r["id"] == D1], [{"id": D1, "fail": "block"}])
                self.assertNotIn(D1, [r["id"] for r in devices.get("main", [])])
                low, high = self.ru_ids
                metrics = {low: {"conns": 0}, high: {"conns": 30}}
                now = assign.assign(devices, dec["states"], pol, {}, metrics, {}, 1331)
                now.update(policy=pol, rows=dec["rows"])
                self.assertEqual(now["groups"][HOME]["pins"][D1]["exit"], low)
                self.assertEqual(exits.target(st, d, now)["exit"], low)
                collect.MEM.start_mono = 1000
                collect._note_sessions(st, [{"kind": "wg", "device": D1, "rx": 1}], pol, 1331)
                self.assertEqual(collect.MEM.group_busy_at, {HOME: 1331})


class GatewayRCTest(S1World):
    def test_no_domestic_group_fails_closed_in_kernel_and_rendered_user_rules(self):
        for src in ("device", "user", "default"):
            for parent in ("pool", "direct"):
                with self.subTest(src=src, parent=parent):
                    st = state.load()
                    d = model.devices(st)[0]
                    d["access"].append("socks5")
                    st["gateway"]["inbounds"]["socks5"] = {"enabled": True, "port": 1080}
                    u = model.find_user(st, d["user"])
                    model.set_default_route(st, parent)
                    model.set_route(d, "inherit", st=st)
                    model.set_route(u, "inherit", st=st)
                    if src == "default":
                        model.set_default_route(st, model.ALL_RU_GROUP, fail="block")
                    else:
                        model.set_route(u if src == "user" else d, model.ALL_RU_GROUP, fail="block", st=st)
                    pool = exits.pool(self.w.runner)
                    dec = exits.decision(st, pool_exits=pool, alive={self.aid, self.vid})
                    r = model.route_of(st, d)
                    self.assertEqual((r["from"], r["via"]), (src, model.ALL_RU_GROUP))
                    self.assertEqual(exits.route_group(st, r, dec), (None, None, True))
                    self.assertEqual(set(exits.marks(st, dec).values()), {exits.MARK_BLOCK})
                    with mock.patch.object(Socks5Inbound, "accounts", return_value=[(d, "local", "test")]):
                        rendered = xray.render(st, {}, pool, decision=dec)
                    rules = [rule for rule in rendered["routing"]["rules"] if "local" in rule.get("user", [])]
                    self.assertTrue(rules)
                    self.assertEqual(rules[-1].get("outboundTag"), xray.FAIL_BLOCK)

    def test_idle_and_wake_three_times_never_change_xray_or_fingerprint(self):
        st = state.load()
        pool = exits.pool(self.w.runner)
        pol = policy.load(st, pool)
        did = model.devices(st)[0]["id"]
        dec = exits.decision(st, pool_exits=pool, alive={self.vid, self.aid})
        baseline = xray.render(st, {}, pool, decision=dec)
        fp = collect.fingerprint(st, dec, pool)
        collect.MEM.health = {eid: {"state": "ok"} for eid in (self.vid, self.aid)}
        collect.MEM.start_mono = 1000
        collect._note_traffic({self.vid: (100, 0)}, 1000, pol)
        for i in range(3):
            now = 1310 + i * 320
            for sleeping in (True, False):
                if not sleeping:
                    collect._note_sessions(st, [{"kind": "wg", "device": did, "rx": i + 1}], pol, now)
                plan = collect.probe_plan(st, pol, pool, now)
                self.assertEqual("main" in plan["idle_groups"], sleeping)
                self.assertNotIn(self.vid, plan["throttled"])
                legacy = dict(pol, _idle_groups=sorted(plan["idle_groups"]))
                st["gateway"]["exit_policy"] = legacy
                current = dict(dec, policy=legacy)
                self.assertEqual(collect.fingerprint(st, current, pool), fp)
                self.assertEqual(xray.render(st, {}, pool, decision=current), baseline)

    def test_startup_probe_allowance_waits_for_each_positive_delta(self):
        pool = [row(1), row(2)]
        a, b = [e["id"] for e in pool]
        pol = policy.default_doc("standard")
        pol["groups"][0]["tiers"][0]["exits"] = [a, b]
        collect._note_traffic({a: (100, 0), b: (100, 0)}, 1000, pol)
        want = {"idle_xr": ["main"], "pool": pool}
        collect._observatory_applied(want, {"restarted": True})
        collect._note_traffic({}, 1320, pol)
        collect._note_traffic({b: (100, 0)}, 1330, pol)
        self.assertEqual(collect.MEM.idle_start_probes, {a, b})
        collect._note_traffic({a: (24100, 0)}, 1340, pol)
        self.assertEqual(collect.MEM.idle_start_probes, {b})
        collect._note_traffic({b: (24100, 0)}, 1350, pol)
        self.assertFalse(collect.MEM.idle_start_probes)
        self.assertFalse(collect.MEM.group_busy_at)
        collect._note_traffic({b: (48100, 0)}, 1360, pol)
        self.assertEqual(collect.MEM.group_busy_at, {"main": 1360})


class ExitEditTrafficTest(S1World):
    def setUp(self):
        super().setUp()
        self.quota = {"limit_gb": 10, "action": "remove", "period": "day", "warn_pct": 80}
        with state.transaction() as st:
            g = model.gw(st)
            g["exits"][self.vid] = {"quota": self.quota}
            g["rules_priority"] = {"items": [
                {"id": "force", "enabled": True, "source": "builtin:force", "who": "all", "action": "exit:" + self.vid},
                {"id": "disabled", "enabled": False, "action": "exit:" + self.vid},
                {"id": "keep", "enabled": False, "action": "exit:" + self.aid},
            ]}
            rev.note(st)
        doc = collect._traffic_doc()
        for value in (0, 10 * 10**9):
            pins.traffic_add(doc, self.vid, value, 0, self.now, self.quota, tz.zone(), node=True)
        self.assertEqual(pins.quota_due(doc, self.vid, self.quota, self.now), [80, 100])
        collect._save_traffic(force=True)
        self.before = pins.traffic_read()

    def write_pool(self, runner, role, cur, wanted, *_args):
        self.assertEqual(exits.pool_lines(role), cur)
        write_pool(wanted)
        return 0, [], []

    def edit(self, **fields):
        with mock.patch.object(exitsubs, "write_pool", self.write_pool):
            return policy_ops.exit_edit(self.w.runner, self.vid, port=8443, **fields)

    def test_quota_and_priority_survive_edit_next_sample_and_restart(self):
        old_pool = exits.pool(self.w.runner)
        old_state = state.load()
        new = self.edit(dry=True)["id"]
        self.assertEqual(pins.traffic_read(), self.before)
        self.assertEqual(state.load(), old_state)
        # Keep a collector in memory, perform the edit in a separate writer.
        with mock.patch.object(collect, "MEM", collect.Mem()):
            self.assertEqual(self.edit()["id"], new)
            self.assertEqual(collect._traffic_doc(), pins.traffic_read())
        st = state.load()
        self.assertEqual([i["action"] for i in st["gateway"]["rules_priority"]["items"]],
                         ["exit:" + new, "exit:" + new, "exit:" + self.aid])
        self.assertEqual(priority.validate_action(st, "exit:" + new), "exit:" + new)
        rec = pins.traffic_read()["exits"][new]
        self.assertEqual(rec, dict(self.before["exits"][self.vid], last={"rx": None, "tx": None}))
        self.assertTrue(policy_ops._quota_hit(new, self.quota, self.now))
        self.assertEqual(collect._traffic_doc(), pins.traffic_read())
        obs = collect._quota_obs(st, new, model.exit_pref(st, new), self.now)
        self.assertEqual((obs["used_gb"], obs["warned"]), (10, [80, 100]))
        pool = exits.pool(self.w.runner)
        self.assertTrue(xcount.counted(next(e for e in pool if e["id"] == new)))
        with mock.patch.object(collect, "_clock_synced", return_value=True), mock.patch.object(collect, "_writer", return_value=None):
            for eid, rows, counter, used in ((self.vid, old_pool, 90 * 10**9, 10 * 10**9),
                                             (new, pool, 99 * 10**9, 10 * 10**9),
                                             (new, pool, 99 * 10**9 + 42, 10 * 10**9 + 42)):
                collect.MEM.minute_at = None
                collect._minute(self.w.runner, st, {"probe_counters": {eid: (counter, 0)}}, rows, {}, self.now)
                self.assertNotIn(self.vid, pins.traffic_read()["exits"])
                self.assertEqual(pins.used(pins.traffic_read(), new, self.quota, self.now), used)
        with mock.patch.object(collect, "MEM", collect.Mem()):
            self.assertEqual(pins.used(collect._traffic_doc(), new, self.quota, self.now), 10 * 10**9 + 42)
            self.assertEqual(pins.quota_due(collect._traffic_doc(), new, self.quota, self.now), [])

    def test_unreadable_accounting_is_refused_before_touching_pool(self):
        old_pool = exits.pool_lines("abroad")
        with open(paths.traffic_json(), "w", encoding="utf-8") as f:
            f.write("invalid")
        with mock.patch.object(exitsubs, "write_pool") as writer, self.assertRaises(KaskadError):
            policy_ops.exit_edit(self.w.runner, self.vid, port=8443)
        writer.assert_not_called()
        self.assertEqual(exits.pool_lines("abroad"), old_pool)
        with open(paths.traffic_json(), encoding="utf-8") as f:
            self.assertEqual(f.read(), "invalid")

    def test_exhausted_quota_keeps_exit_removed_on_the_next_two_ticks(self):
        new = self.edit()["id"]
        for _ in range(2):
            self.round()
            self.assertIn(new, collect.MEM.decision["quota_off"])
            self.assertNotIn(self.vid, collect.MEM.decision["states"])

    def test_failed_state_commit_restores_traffic_and_prior_rule(self):
        old_pool = exits.pool_lines("abroad")
        old_state = state.load()
        with mock.patch.object(state, "save", side_effect=OSError("simulated write failure")):
            with self.assertRaises(OSError):
                self.edit()
        self.assertEqual(exits.pool_lines("abroad"), old_pool)
        self.assertEqual(state.load(), old_state)
        self.assertEqual(pins.traffic_read(), self.before)
        self.assertEqual(collect._traffic_doc(), self.before)

    def test_failure_of_traffic_write_leaves_old_memory_and_file(self):
        old_pool = exits.pool_lines("abroad")
        old_state = state.load()
        with mock.patch.object(pins.TrafficStore, "save", side_effect=OSError("simulated write failure")):
            with self.assertRaises(OSError):
                self.edit()
        self.assertEqual(exits.pool_lines("abroad"), old_pool)
        self.assertEqual(state.load(), old_state)
        self.assertEqual(pins.traffic_read(), self.before)
        self.assertEqual(collect._traffic_doc(), self.before)
