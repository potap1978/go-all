"""Unit tests for 3.5.8 partial-leg resilience, firewall ordering, own_allow fallback, and UFW auto-install.

Covers:
1. flow.own_allow() cache-miss fallback to addresses.collect(runner, st, net=False) with zero network I/O.
2. flow.legs_each(), flow.check_legs(), and flow.legs_verdict() probing and verdict semantics.
3. Unconditional DOCKER-USER lock & heal_node_compat application before leg probing (including 0/N all-down),
   with strict ordering: set_docker_user_lock -> heal_node_compat -> legs_verdict (so heal_compat sees
   _docker_lock_active_now() == True and keeps DOCKER-USER locked).
4. Step ack and show_access preserving state="ready", code="E_LEGS_SOME", detail={"down", "total"}.
5. flow._take partial-leg verdict and logging.
6. manage.check(n) partial-leg ready verdict, legacy docker_user_lock self-heal, and security invariant:
   never re-enabling user-disabled docker_user_lock (False).
7. flow.state_text() partial-leg text and live collector recovery clearing warning; cli_nodes retry hint.
8. agent.heal_compat UFW auto-install when rc_ufw==127 (including cold-cache apt-get update fallback),
   strict SSH safety (never ufw --force enable unless ufw allow <ssh>/tcp succeeds), and honest
   manage.heal_node_compat ufw_enabled reporting.
"""
# k3-select: files=!* — sandbox node and fake runners in temp directories

import json
import os
import unittest
from unittest import mock

from kaskad import sysrun
from kaskad.errors import ConflictError, KaskadError
from kaskad.gw import addresses
from kaskad.gw import cli_nodes
from kaskad.gw.nodes import agent, flow, manage, store, web
from kaskad.i18n import use_lang
from tests import nodes_world as nw
from tests.gw.test_w1w2_gap_a import _StatefulNodeEnv
from tests.test_nodes_agent import AgentCase
from tests.test_nodes_u import UCase


class OwnAllowUnitTest(unittest.TestCase):
    """Direct unit tests for flow.own_allow() without NodeWorld's own_allow patch."""

    def setUp(self):
        import shutil
        import tempfile
        self.tmp = tempfile.mkdtemp(prefix="k3-358-allow-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self._env = mock.patch.dict(os.environ, {"KASKAD_ROOT": self.tmp})
        self._env.start()
        self.addCleanup(self._env.stop)

    def test_cache_miss_no_state_file_collects_v4_and_v6_zero_curl(self):
        calls = []

        class _LocalRunner(object):
            def run(self, argv, timeout=60):
                calls.append(list(argv))
                if argv and argv[0] == "curl":
                    raise AssertionError("net=False must never invoke curl")
                if argv[:4] == ["ip", "-o", "addr", "show"]:
                    out = (
                        "2: eth0    inet 93.184.216.34/24 scope global eth0\\       valid_lft forever\n"
                        "2: eth0    inet 10.10.0.5/24 scope global eth0\\       valid_lft forever\n"
                        "2: eth0    inet6 2606:2800:220:1::10/64 scope global\\       valid_lft forever\n"
                        "2: eth0    inet6 2606:2800:220:1::10/64 scope global\\       valid_lft forever\n"
                        "2: eth0    inet6 fe80::1/64 scope link\\       valid_lft forever\n"
                    )
                    return sysrun.Result(argv, 0, out, "")
                if argv[:4] == ["ip", "-4", "route", "get"]:
                    return sysrun.Result(argv, 0, "1.1.1.1 via 93.184.216.1 dev eth0 src 93.184.216.34\n", "")
                if argv[:4] == ["ip", "-6", "route", "get"]:
                    return sysrun.Result(argv, 0, "2606:4700:4700::1111 via fe80::1 dev eth0 src 2606:2800:220:1::10\n", "")
                return sysrun.Result(argv, 1, "", "unsupported")

        with mock.patch.object(flow.HOOKS, "runner", return_value=_LocalRunner()):
            got = flow.own_allow()
            v4, v6 = manage.gw_ips_default()

        self.assertEqual(got, ["93.184.216.34", "2606:2800:220:1::10"])
        self.assertEqual((v4, v6), (["93.184.216.34"], ["2606:2800:220:1::10"]))
        self.assertTrue(any(c[:4] == ["ip", "-o", "addr", "show"] for c in calls))
        self.assertFalse(any(c and c[0] == "curl" for c in calls))

    def test_empty_cached_doc_triggers_collect_net_false_and_caps_at_16(self):
        fake_runner = object()
        many_v4 = ["198.51.100.%d" % i for i in range(1, 15)]
        many_v6 = ["2001:db8:1::%x" % i for i in range(1, 6)]
        collected = {
            "addresses": [{"ip": ip, "origin": "iface"} for ip in many_v4] + [{"ip": many_v4[0], "origin": "manual"}],
            "v6": many_v6 + [many_v6[0], "not-an-ip"],
        }
        with mock.patch.object(addresses, "cached", return_value={"addresses": [{"ip": "198.51.100.99", "origin": "host"}], "v6": []}), \
                mock.patch.object(flow.HOOKS, "runner", return_value=fake_runner), \
                mock.patch.object(addresses, "collect", return_value=collected) as m_col:
            got = flow.own_allow()
        m_col.assert_called_once_with(fake_runner, {}, net=False)
        self.assertEqual(len(got), 16)
        self.assertEqual(len(set(got)), 16)
        self.assertEqual(got[:14], many_v4)
        self.assertEqual(got[14:], many_v6[:2])

    def test_populated_cache_does_not_call_collect(self):
        cached_doc = {"addresses": [{"ip": "198.51.100.7", "origin": "iface"}], "v6": ["2001:db8:10::7"]}
        with mock.patch.object(addresses, "cached", return_value=cached_doc), \
                mock.patch.object(addresses, "collect") as m_col:
            got = flow.own_allow()
        m_col.assert_not_called()
        self.assertEqual(got, ["198.51.100.7", "2001:db8:10::7"])


class LegsProbingAndVerdictTest(UCase):
    """Requirement 2: legs_each, check_legs, and legs_verdict semantics."""

    def test_legs_each_waits_for_unknown_even_when_another_leg_is_false(self):
        # Round 0: v4 False, v6 None; Round 1: v4 False, v6 None; Round 2: v4 False, v6 None (must NOT abort!);
        # Round 3: v4 False, v6 True -> breaks because i>=2 and all non-None!
        seq = [
            {"e1": False, "e2": None},
            {"e1": False, "e2": None},
            {"e1": False, "e2": None},
            {"e1": False, "e2": True},
            {"e1": True, "e2": True},  # should never be reached
        ]
        seen = []

        def fake_legs(ids):
            idx = len(seen)
            seen.append(list(ids))
            return dict(seq[idx])

        exits = [{"id": "e1"}, {"id": "e2"}]
        with mock.patch.object(flow.HOOKS, "legs", side_effect=fake_legs):
            st = flow.legs_each(exits, rounds=6)
        self.assertEqual(len(seen), 4)
        self.assertEqual(st, {"e1": False, "e2": True})

        seen.clear()
        with mock.patch.object(flow.HOOKS, "legs", side_effect=fake_legs):
            verdict = flow.legs_verdict(exits, rounds=6)
        self.assertEqual(verdict, ("ready", "E_LEGS_SOME", {"down": 1, "total": 2}, "some"))

        seen.clear()
        with mock.patch.object(flow.HOOKS, "legs", side_effect=fake_legs):
            self.assertFalse(flow.check_legs(exits, rounds=6))

    def test_legs_verdict_all_cases_and_manage_delegation(self):
        self.assertEqual(flow.legs_verdict([]), ("ready", None, {}, True))
        self.assertEqual(flow.legs_verdict([{"name": "no-id"}]), ("ready", None, {}, True))
        self.assertTrue(flow.check_legs([]))

        ex4 = [{"id": "e1"}, {"id": "e2"}, {"id": "e3"}, {"id": "e4"}]
        with mock.patch.object(flow.HOOKS, "legs", return_value={"e1": True, "e2": True, "e3": True, "e4": True}):
            self.assertEqual(flow.legs_verdict(ex4), ("ready", None, {}, True))
            self.assertTrue(flow.check_legs(ex4))
            self.assertEqual(manage.legs_each(ex4), {"e1": True, "e2": True, "e3": True, "e4": True})

        with mock.patch.object(flow.HOOKS, "legs", return_value={"e1": False, "e2": True, "e3": False, "e4": True}):
            self.assertEqual(flow.legs_verdict(ex4), ("ready", "E_LEGS_SOME", {"down": 2, "total": 4}, "some"))
            self.assertFalse(flow.check_legs(ex4))

        with mock.patch.object(flow.HOOKS, "legs", return_value={"e1": False, "e2": False, "e3": False, "e4": False}):
            self.assertEqual(flow.legs_verdict(ex4), ("leg_down", "E_LEG_DOWN", {}, False))
            self.assertFalse(flow.check_legs(ex4))


class PartialLegsInstallAndFirewallOrderTest(UCase):
    """Requirements 2 & 3: dual-stack v4-down/v6-up install, ordering, all-down protection, ack/show_access, _take, check."""

    def test_dual_stack_v4_down_v6_up_install_is_ready_and_protected(self):
        # 4 exits: awg-v4 (e1), awg-v6 (e2), vless-v4 (e3), vless-v6 (e4) -> IPv4 down, IPv6 up
        def v4_down_v6_up(ids):
            return {eid: (idx % 2 == 1) for idx, eid in enumerate(ids)}

        events = []

        def spy_docker_lock(nid, enabled, gw_ips=None, *, sess=None, allow_running=False):
            n_cur = store.must(store.load(), nid)
            events.append(("docker_lock", n_cur["state"], sess is not None, allow_running))
            store.update_node(nid, docker_user_lock=True, docker_user_ports=[443],
                              docker_user_ips={"v4": ["198.51.100.7"], "v6": []})
            return {"node": nid, "enabled": True, "ports": [443]}

        def spy_heal(nid, **kw):
            events.append(("heal_compat", kw.get("sess") is not None, kw.get("ufw_enable")))
            store.update_node(nid, compat_healed=True, ufw_enabled=True)
            return {"ok": True, "fixed": ["ufw"], "ufw": {"active": True}, "all_healed": True}

        orig_verdict = flow.legs_verdict

        def spy_verdict(ex, rounds=6):
            events.append(("legs_verdict", len(ex)))
            return orig_verdict(ex, rounds=rounds)

        with mock.patch.object(flow.HOOKS, "legs", side_effect=v4_down_v6_up), \
                mock.patch.object(manage, "set_docker_user_lock", side_effect=spy_docker_lock), \
                mock.patch.object(manage, "heal_node_compat", side_effect=spy_heal), \
                mock.patch.object(flow, "legs_verdict", side_effect=spy_verdict):
            res, ui = self.add(
                products=["goamnezia", "govless"], gv_mode="lite", families=[4, 6],
                docker_user_lock=True, ufw_enable=True,
            )

        # Strict ordering: docker_user_lock BEFORE heal_node_compat BEFORE legs_verdict
        self.assertEqual([e[0] for e in events], ["docker_lock", "heal_compat", "legs_verdict"])
        self.assertEqual(events[0], ("docker_lock", "legs", True, True))
        self.assertEqual(events[1], ("heal_compat", True, True))
        self.assertEqual(events[2], ("legs_verdict", 4))

        n = self.node(res["node"])
        t = store.load_task(res["iid"])
        self.assertEqual(n["state"], "ready")
        self.assertEqual(n["code"], "E_LEGS_SOME")
        self.assertEqual(n["detail"], {"down": 2, "total": 4})
        self.assertTrue(n.get("docker_user_lock"))
        self.assertTrue(n.get("ufw_enabled"))
        self.assertEqual((t["step"], t["legs_ok"]), ("done", "some"))

        # Ring completes 5/5 green (error=False)
        ring = web.stage(n, t)
        self.assertEqual((ring["stage"], ring["stage_part"], ring["error"]), (5, 1.0, False))

        # state_text RU & EN, and live collector recovery clearing warning
        pub_ru = flow.public(n, snap={"exits": {}})
        self.assertEqual(pub_ru["text"], "работают 2 из 4")
        lines = cli_nodes._node_lines(pub_ru)
        self.assertTrue(any("exit-node retry" in ln for ln in lines), lines)

        with use_lang("en"):
            self.assertEqual(flow.public(n, snap={"exits": {}})["text"], "2 of 4 working")

        # When live collector reports all 4 alive, warning text clears to ready!
        all_alive_snap = {"exits": {e["id"]: {"state": "ok"} for e in n["exits"]}}
        self.assertEqual(flow.public(n, snap=all_alive_snap)["text"], "работает")
        with use_lang("en"):
            self.assertEqual(flow.public(n, snap=all_alive_snap)["text"], "working")

        self.assertNoSecrets(ui)

    def test_all_down_still_applies_docker_user_lock_and_ufw(self):
        flow.HOOKS.alive = False
        events = []

        def spy_docker_lock(nid, enabled, gw_ips=None, *, sess=None, allow_running=False):
            events.append("docker_lock")
            store.update_node(nid, docker_user_lock=True, docker_user_ports=[443])
            return {"node": nid, "enabled": True}

        def spy_heal(nid, **kw):
            events.append("heal_compat")
            store.update_node(nid, ufw_enabled=True)
            return {"ok": True, "fixed": ["ufw"], "ufw": {"active": True}, "all_healed": True}

        with mock.patch.object(manage, "set_docker_user_lock", side_effect=spy_docker_lock), \
                mock.patch.object(manage, "heal_node_compat", side_effect=spy_heal):
            res, ui = self.add(families=[4, 6], docker_user_lock=True, ufw_enable=True)

        self.assertEqual(events, ["docker_lock", "heal_compat"])
        n = self.node(res["node"])
        t = store.load_task(res["iid"])
        self.assertEqual((n["state"], n["code"], t["legs_ok"]), ("leg_down", "E_LEG_DOWN", False))
        self.assertTrue(n.get("docker_user_lock"))
        self.assertTrue(n.get("ufw_enabled"))
        ring = web.stage(n, t)
        self.assertEqual((ring["stage"], ring["stage_part"], ring["error"]), (5, 1.0, True))
        self.assertNoSecrets(ui)

    def test_ack_and_show_access_preserve_e_legs_some(self):
        # 1. Domain install with access_n > 0, viewed via show_access while partial legs up
        def one_up_one_down(ids):
            return {ids[0]: False, ids[1]: True} if len(ids) == 2 else {i: True for i in ids}

        shown = []

        def look_once():
            t = next((x for x in store.tasks() if x["step"] == "access"), None)
            if t is not None and not shown:
                shown.append(flow.show_access(t["iid"], ui))

        ui = nw.ui()
        self.on_sleep.append(look_once)
        with mock.patch.object(flow.HOOKS, "legs", side_effect=one_up_one_down):
            res, _ui = self.add(ui=ui, ga_mode="lite_site", domain="vpn.example.com", families=[4, 6])

        self.assertEqual(shown, [True])
        n = self.node(res["node"])
        t = store.load_task(res["iid"])
        self.assertEqual((n["state"], n["code"], n["detail"]), ("ready", "E_LEGS_SOME", {"down": 1, "total": 2}))
        self.assertEqual((t["step"], t["legs_ok"], t.get("access_shown")), ("done", "some", True))

        # 2. Domain install where access expires -> step="ack" -> done still preserves E_LEGS_SOME
        self.on_sleep.clear()
        with mock.patch("kaskad.gw.ops.exit_del"):
            flow.delete(res["node"])
        self.w.fire_timers()
        with mock.patch.object(flow.HOOKS, "legs", side_effect=one_up_one_down):
            res2, _ui2 = self.add(ga_mode="lite_site", domain="vpn.example.com", families=[4, 6])
        n2 = self.node(res2["node"])
        t2 = store.load_task(res2["iid"])
        self.assertEqual((n2["state"], n2["code"], n2["detail"]), ("ready", "E_LEGS_SOME", {"down": 1, "total": 2}))
        self.assertEqual((t2["step"], t2["legs_ok"], t2.get("access_lost")), ("done", "some", True))

    def test_ack_restores_e_legs_some_after_transient_ssh_halt_and_legacy_task(self):
        # Transient SSH error at step="ack" sets check_again; retry must restore E_LEGS_SOME (not leave E_SSH_CONNECT)
        def one_up_one_down(ids):
            return {ids[0]: False, ids[1]: True}

        self.w.set_plan({"install-ack": {"before": 99}})
        with mock.patch.object(flow.HOOKS, "legs", side_effect=one_up_one_down):
            res, _ui = self.add(families=[4, 6])
        n_halted = self.node(res["node"])
        self.assertEqual((n_halted["state"], n_halted["code"]), ("check_again", "E_SSH_CONNECT"))

        self.w.set_plan({})
        flow.retry(res["node"])
        n_done = self.node(res["node"])
        self.assertEqual((n_done["state"], n_done["code"], n_done["detail"]),
                         ("ready", "E_LEGS_SOME", {"down": 1, "total": 2}))

        # Legacy task with legs_ok="some" and no legs_detail also preserves existing node code/detail
        store.update_task(res["iid"], step="ack", legs_ok="some", legs_detail=None)
        store.update_node(res["node"], state="legs", code="E_LEGS_SOME", detail={"down": 1, "total": 2})
        flow.run(res["iid"])
        n_legacy = self.node(res["node"])
        self.assertEqual((n_legacy["state"], n_legacy["code"], n_legacy["detail"]),
                         ("ready", "E_LEGS_SOME", {"down": 1, "total": 2}))

    def test_take_partial_legs_ready_with_e_legs_some(self):
        self.w.goinstall()
        logs = []
        orig_log = flow.log

        def spy_log(event, **kw):
            logs.append((event, kw))
            return orig_log(event, **kw)

        def one_up_one_down(ids):
            return {ids[0]: False, ids[1]: True}

        with mock.patch.object(flow.HOOKS, "legs", side_effect=one_up_one_down), \
                mock.patch.object(flow, "log", side_effect=spy_log):
            res, _ui = self.add(families=[4, 6], take=True)

        n = self.node(res["node"])
        t = store.load_task(res["iid"])
        self.assertEqual((n["state"], n["code"], n["detail"]), ("ready", "E_LEGS_SOME", {"down": 1, "total": 2}))
        self.assertEqual((t["step"], t["legs_ok"]), ("done", "some"))
        taken_logs = [kw for ev, kw in logs if ev == "taken"]
        self.assertEqual(taken_logs[-1]["code"], "E_LEGS_SOME")

    def test_manage_set_docker_user_lock_session_reuse_and_allow_running(self):
        n, _ui = self.ready()
        store.update_node(n["id"], state="legs")
        # Default allow_running=False refuses RUNNING state
        with self.assertRaises(ConflictError):
            manage.set_docker_user_lock(n["id"], True, gw_ips=["198.51.100.7"])

        # allow_running=True still refuses failed/refused/unbound nodes
        store.update_node(n["id"], state="failed")
        with self.assertRaises(KaskadError):
            manage.set_docker_user_lock(n["id"], True, gw_ips=["198.51.100.7"], allow_running=True)
        store.update_node(n["id"], state="legs", bound=False)
        with self.assertRaises(KaskadError):
            manage.set_docker_user_lock(n["id"], True, gw_ips=["198.51.100.7"], allow_running=True)

        # allow_running=True + sess reuses open sess without calling kaskad_session or closing caller's sess
        store.update_node(n["id"], state="legs", bound=True)
        fake_sess = mock.Mock()
        with mock.patch.object(flow, "kaskad_session", side_effect=AssertionError("must not open 2nd session")), \
                mock.patch.object(manage, "_call", return_value={"ok": True, "code": "OK", "applied_v4": 2, "applied_v6": 0, "removed": 0}):
            out = manage.set_docker_user_lock(n["id"], True, gw_ips=["198.51.100.7"], sess=fake_sess, allow_running=True)
        self.assertTrue(out["enabled"])
        fake_sess.close.assert_not_called()
        self.assertTrue(self.node(n["id"])["docker_user_lock"])

    def test_manage_check_partial_legs_and_docker_lock_security_guard(self):
        n, _ui = self.ready(families=(4, 6))
        ids = [e["id"] for e in n["exits"]]
        store.update_task(n["iid"], docker_user_lock=True)

        # 1. Legacy node missing "docker_user_lock" key -> manage.check best-effort applies it using open sess
        self.assertNotIn("docker_user_lock", n)
        applied_calls = []

        def spy_apply(node_doc, enabled, gw_ips=None, sess=None):
            applied_calls.append((node_doc["id"], enabled, sess is not None))
            store.update_node(node_doc["id"], docker_user_lock=True, docker_user_ports=[443])
            return {"node": node_doc["id"], "enabled": True}

        with mock.patch.object(flow.HOOKS, "legs", side_effect=lambda want: {i: (i == ids[1]) for i in want}), \
                mock.patch.object(manage, "_apply_docker_user", side_effect=spy_apply):
            m = manage.check(n)

        self.assertEqual(applied_calls, [(n["id"], True, True)])
        self.assertEqual((m["state"], m["code"], m["detail"]), ("ready", "E_LEGS_SOME", {"down": 1, "total": 2}))
        self.assertTrue(m["docker_user_lock"])

        # 2. SECURITY: User explicitly disables docker_user_lock (False) -> manage.check MUST NEVER re-enable it!
        store.update_node(n["id"], docker_user_lock=False)
        n_off = self.node(n["id"])
        applied_calls.clear()
        with mock.patch.object(flow.HOOKS, "legs", side_effect=lambda want: {i: (i == ids[1]) for i in want}), \
                mock.patch.object(manage, "_apply_docker_user", side_effect=spy_apply):
            m2 = manage.check(n_off)

        self.assertEqual(applied_calls, [])
        self.assertIs(m2["docker_user_lock"], False)
        self.assertEqual((m2["state"], m2["code"], m2["detail"]), ("ready", "E_LEGS_SOME", {"down": 1, "total": 2}))

        # 3. Missing product on partial legs still surfaces E_PRODUCT_MISSING (leg_down)
        self.w.goinstall(installed={})
        with mock.patch.object(flow.HOOKS, "legs", side_effect=lambda want: {i: (i == ids[1]) for i in want}):
            m3 = manage.check(m2)
        self.assertEqual((m3["state"], m3["code"]), ("leg_down", "E_PRODUCT_MISSING"))

    def test_s1_retry_during_access_window_runs_check_and_survives_ack_and_show_access(self):
        # Subcase A: dual-stack domain install stops at step="access" with 2/4 down (E_LEGS_SOME),
        # IPv4 recovers -> flow.retry(nid, runner=mock_runner) runs manage.check (not service_start)
        # -> expiring access_until=0 and running ack preserves ("ready", None, {}).
        def v4_down_v6_up(ids):
            return {eid: (idx % 2 == 1) for idx, eid in enumerate(ids)}

        runner = mock.Mock()
        with mock.patch.object(flow.HOOKS, "legs", side_effect=v4_down_v6_up):
            res = flow.add(nw.opts(products=["goamnezia", "govless"], gv_mode="pro",
                                   domain="vpn.example.com", families=[4, 6]), nw.ui(), follow=False)
            t = flow.run(res["iid"], stop="access")
        self.assertEqual(t["step"], "access")
        n0 = self.node(res["node"])
        self.assertEqual((n0["state"], n0["code"], n0["detail"]), ("ready", "E_LEGS_SOME", {"down": 2, "total": 4}))

        # Restore all 4 legs and retry during step="access" with a runner (as POST /api/gw/nodes/<id>/retry does)
        with mock.patch.object(flow.HOOKS, "legs", side_effect=lambda want: {i: True for i in want}):
            m = flow.retry(res["node"], runner=runner)
        runner.run.assert_not_called()
        self.assertEqual((m["state"], m["code"], m["detail"]), ("ready", None, {}))
        t_synced = store.load_task(res["iid"])
        self.assertIs(t_synced["legs_ok"], True)
        self.assertEqual(t_synced["legs_detail"], {})

        # Expire access_until and finish step="ack" -> recovered ("ready", None, {}) must NOT be clobbered!
        store.update_task(res["iid"], access_until=0)
        flow.run(res["iid"])
        n_after_ack = self.node(res["node"])
        self.assertEqual((n_after_ack["state"], n_after_ack["code"], n_after_ack["detail"]), ("ready", None, {}))
        self.assertEqual(store.load_task(res["iid"])["step"], "done")

        # Subcase B: 0/4 leg_down at step="access" -> retry recovers to ("ready", None, {}) -> show_access preserves it!
        with mock.patch("kaskad.gw.ops.exit_del"):
            flow.delete(res["node"])
        self.w.fire_timers()
        flow.HOOKS.alive = False
        res2 = flow.add(nw.opts(ga_mode="lite_site", domain="vpn.example.com", families=[4, 6]), nw.ui(), follow=False)
        t2 = flow.run(res2["iid"], stop="access")
        self.assertEqual(t2["step"], "access")
        self.assertEqual((self.node(res2["node"])["state"], self.node(res2["node"])["code"]), ("leg_down", "E_LEG_DOWN"))

        flow.HOOKS.alive = True
        runner2 = mock.Mock()
        m2 = flow.retry(res2["node"], runner=runner2)
        runner2.run.assert_not_called()
        self.assertEqual((m2["state"], m2["code"], m2["detail"]), ("ready", None, {}))
        self.assertIs(store.load_task(res2["iid"])["legs_ok"], True)

        ui2 = nw.ui()
        self.assertTrue(flow.show_access(res2["iid"], ui2))
        n_after_show = self.node(res2["node"])
        self.assertEqual((n_after_show["state"], n_after_show["code"], n_after_show["detail"]), ("ready", None, {}))
        self.assertEqual(store.load_task(res2["iid"])["step"], "done")


class AgentDockerLockOrderingAndUfwAutoInstallTest(AgentCase):
    """Requirements 3 & 4: agent.py docker-lock before heal-compat, UFW auto-install, SSH safety, honest reporting."""

    def test_docker_lock_before_heal_compat_keeps_udp_locked(self):
        env = _StatefulNodeEnv(self.R, fallback_run=agent.run)

        def stateful_run(argv, stdin=None, timeout=60):
            if argv[:2] in (["iptables-restore", "--noflush"], ["ip6tables-restore", "--noflush"]):
                cmd = "iptables" if argv[0].startswith("iptables") else "ip6tables"
                env.tables[cmd][agent.DOCKER_LOCK_CHAIN] = ["-N " + agent.DOCKER_LOCK_CHAIN]
                for ln in (stdin or b"").decode("ascii", "replace").splitlines():
                    if ln.startswith("-A " + agent.DOCKER_LOCK_CHAIN):
                        env.tables[cmd][agent.DOCKER_LOCK_CHAIN].append(ln)
                return 0, "", ""
            return env.run(argv, stdin=stdin, timeout=timeout)

        with mock.patch.dict(os.environ, dict(os.environ), clear=True), \
                mock.patch.object(agent, "run", side_effect=stateful_run):
            # Step 1: docker-user-lock runs FIRST
            r_lock = self.call("docker-user-lock", json.dumps({
                "contract": 1, "enabled": True, "ports": [443],
                "allow_v4": ["203.0.113.10"], "allow_v6": ["2001:db8:10::1"], "lock_v6_empty": False,
            }).encode("ascii"))
            self.assertTrue(r_lock["ok"], r_lock)
            self.assertTrue(agent._docker_lock_active_now())

            # Step 2: heal-compat runs SECOND
            r_heal = self.call("heal-compat", json.dumps({
                "contract": 1, "ru_v4": ["203.0.113.10"], "ru_v6": ["2001:db8:10::1"],
                "udp_ports": [443], "tcp_ports": [443], "need_v6": True, "ssh_port": 22,
                "ufw_enable": True, "domain_tls": False,
            }).encode("ascii"))
            self.assertTrue(r_heal["ok"], r_heal)

        # KASKAD-Q41 jump MUST remain at position 1 in DOCKER-USER (ahead of kaskad-compat rules!)
        du4 = env.tables["iptables"]["DOCKER-USER"]
        self.assertIn("-j KASKAD-Q41", du4[1])
        # Permissive --dport 443 UDP ACCEPT/RETURN rules MUST NOT be inserted when docker-lock is active!
        self.assertFalse(any("--dport 443" in ln and "kaskad-compat-udp" in ln for ln in du4), du4)
        in4 = env.tables["iptables"]["INPUT"]
        self.assertFalse(any("--dport 443" in ln and "kaskad-compat-udp" in ln for ln in in4), in4)
        du6 = env.tables["ip6tables"]["DOCKER-USER"]
        self.assertIn("-j KASKAD-Q41", du6[1])
        self.assertFalse(any("--dport 443" in ln and "kaskad-compat-udp" in ln for ln in du6), du6)
        # STAND-S1: ip6tables INPUT has ! -i lo -j KASKAD-Q41 at pos 1 ahead of kaskad-compat rules,
        # and global ufw allow 443/udp was NOT added when docker_lock_on=True!
        in6 = env.tables["ip6tables"]["INPUT"]
        self.assertIn("! -i lo -m comment --comment kaskad-q41 -j KASKAD-Q41", in6[1])
        self.assertNotIn("443/udp", env.ufw_rules)
        self.assertIn("443/tcp", env.ufw_rules)
        self.assertEqual(r_heal["ufw"]["udp_ports"], [])

    def test_stand_b1_s1_forward_after_docker_user_in6_refcount_and_ufw_toggle_resync(self):
        """STAND-B1 + STAND-S1:
        1. FORWARD places kaskad-compat AFTER -j DOCKER-USER on v4 (multi-rule -I) & v6 (single-rule -A).
        2. ip6tables INPUT ! -i lo -j KASKAD-Q41 install, update, rollback, and disable keep -X refcount == 0.
        3. UFW skips/deletes global 443/udp when docker_lock_on=True, and toggling docker-user-lock
           re-syncs compat + UFW automatically via COMPAT_CONF.
        4. COMPAT_SERVICE_TEXT orders After=kaskad-node-docker-lock.service.
        """
        self.assertIn("kaskad-node-docker-lock.service", agent.COMPAT_SERVICE_TEXT)

        env = _StatefulNodeEnv(self.R, fallback_run=agent.run)
        # Realistic Docker FORWARD chains: v4 has DOCKER-USER + trailing rules; v6 has ONLY DOCKER-USER (tests -A!)
        env.tables["iptables"]["FORWARD"] = [
            "-N FORWARD",
            "-A FORWARD -j DOCKER-USER",
            "-A FORWARD -j DOCKER-ISOLATION-STAGE-1",
            "-A FORWARD -j DROP",
        ]
        env.tables["ip6tables"]["FORWARD"] = [
            "-N FORWARD",
            "-A FORWARD -j DOCKER-USER",
        ]
        ufw_deletes = []
        fail_persist = [False]
        fail_in6_insert = [False]

        def refcount_run(argv, stdin=None, timeout=60):
            cmd = argv[0]
            if argv[:2] in (["iptables-restore", "--noflush"], ["ip6tables-restore", "--noflush"]):
                fam = "iptables" if cmd == "iptables-restore" else "ip6tables"
                env.tables[fam][agent.DOCKER_LOCK_CHAIN] = ["-N " + agent.DOCKER_LOCK_CHAIN]
                for ln in (stdin or b"").decode("ascii", "replace").splitlines():
                    if ln.startswith("-A " + agent.DOCKER_LOCK_CHAIN):
                        env.tables[fam][agent.DOCKER_LOCK_CHAIN].append(ln)
                return 0, "", ""
            if cmd in ("iptables", "ip6tables"):
                op = argv[1] if len(argv) > 1 else ""
                chain = argv[2] if len(argv) > 2 else ""
                if cmd == "ip6tables" and op == "-I" and chain == "INPUT" and fail_in6_insert[0]:
                    return 1, "", "simulated INPUT jump failure"
                if op == "-A":
                    if chain not in env.tables[cmd]:
                        return 1, "", "No chain"
                    env.tables[cmd][chain].append("-A %s %s" % (chain, " ".join(argv[3:])))
                    return 0, "", ""
                if op == "-I":
                    # Enforce real Linux iptables rule: pos > non_compat_count fails when chain non-empty!
                    if chain not in env.tables[cmd]:
                        return 1, "", "No chain"
                    pos = int(argv[3])
                    existing = len(env.tables[cmd][chain]) - 1
                    if existing > 0 and pos > existing:
                        return 1, "", "iptables: Index of insertion too big.\n"
                    env.tables[cmd][chain].insert(pos, "-A %s %s" % (chain, " ".join(argv[4:])))
                    return 0, "", ""
                if op == "-F":
                    if chain not in env.tables[cmd]:
                        return 1, "", "No chain"
                    env.tables[cmd][chain] = ["-N " + chain]
                    return 0, "", ""
                if op == "-X":
                    if chain not in env.tables[cmd] or len(env.tables[cmd][chain]) > 1:
                        return 1, "", "Cannot delete non-empty chain"
                    # Enforce real kernel refcount == 0 across ALL chains before -X succeeds!
                    for ch_name, ch_lines in env.tables[cmd].items():
                        if ch_name == chain:
                            continue
                        if any(("-j " + chain) in ln for ln in ch_lines):
                            return 1, "", "iptables: Too many links (refcount > 0 in %s)\n" % ch_name
                    del env.tables[cmd][chain]
                    return 0, "", ""
            if cmd == "ufw":
                if argv[1:2] == ["status"]:
                    if not env.ufw_active:
                        return 0, "Status: inactive\n", ""
                    lines = ["Status: active", "", "To                         Action      From", "--                         ------      ----"]
                    for rule in env.ufw_rules:
                        lines.append("%-26s ALLOW       Anywhere" % rule)
                        lines.append("%-26s ALLOW       Anywhere (v6)" % (rule + " (v6)"))
                    return 0, "\n".join(lines) + "\n", ""
                if argv[1:4] == ["--force", "delete", "allow"] and len(argv) == 5:
                    ufw_deletes.append(argv[4])
                    if argv[4] in env.ufw_rules:
                        env.ufw_rules.remove(argv[4])
                    return 0, "Rule deleted\n", ""
            return env.run(argv, stdin=stdin, timeout=timeout)

        os.makedirs(self.R + "/run/systemd/system", exist_ok=True)
        with mock.patch.dict(os.environ, dict(os.environ), clear=True), \
                mock.patch.object(agent, "run", side_effect=refcount_run):
            # 1. Start with heal_compat (docker_lock OFF) + UFW enabled -> adds global 443/udp and persists COMPAT_CONF
            h0 = self.call("heal-compat", json.dumps({
                "contract": 1, "ru_v4": ["203.0.113.10"], "ru_v6": ["2001:db8:10::1"],
                "udp_ports": [443], "tcp_ports": [443], "need_v6": True, "ssh_port": 22,
                "ufw_enable": True, "domain_tls": False,
            }).encode("ascii"))
            self.assertTrue(h0["ok"], h0)
            self.assertIn("443/udp", env.ufw_rules)
            # STAND-B1: Even before docker_lock, FORWARD places kaskad-compat AFTER -j DOCKER-USER on BOTH v4 and v6!
            fw4 = env.tables["iptables"]["FORWARD"]
            self.assertEqual(fw4[1], "-A FORWARD -j DOCKER-USER", fw4)
            self.assertGreater(fw4.index("-A FORWARD -o amn+ -m comment --comment kaskad-compat -j ACCEPT"),
                               fw4.index("-A FORWARD -j DOCKER-USER"))
            fw6 = env.tables["ip6tables"]["FORWARD"]
            self.assertEqual(fw6[1], "-A FORWARD -j DOCKER-USER", fw6)
            self.assertGreater(fw6.index("-A FORWARD -o amn+ -m comment --comment kaskad-compat -j ACCEPT"),
                               fw6.index("-A FORWARD -j DOCKER-USER"))

            # 2. Failure during ip6tables INPUT jump insert rolls back cleanly (refcount == 0 -> -X succeeds!)
            fail_in6_insert[0] = True
            r_fail_in = self.call("docker-user-lock", json.dumps({
                "contract": 1, "enabled": True, "ports": [443],
                "allow_v4": ["203.0.113.10"], "allow_v6": ["2001:db8:10::1"],
            }).encode("ascii"))
            self.assertFalse(r_fail_in["ok"])
            self.assertEqual(r_fail_in["code"], "E_IPTABLES_FAILED")
            self.assertNotIn(agent.DOCKER_LOCK_CHAIN, env.tables["iptables"])
            self.assertNotIn(agent.DOCKER_LOCK_CHAIN, env.tables["ip6tables"])
            fail_in6_insert[0] = False

            # 3. Failure during persistence rolls back BOTH DOCKER-USER and ip6tables INPUT jumps BEFORE -X!
            with mock.patch.object(agent, "_install_docker_lock_persistence", side_effect=OSError("disk full")):
                r_fail_p = self.call("docker-user-lock", json.dumps({
                    "contract": 1, "enabled": True, "ports": [443],
                    "allow_v4": ["203.0.113.10"], "allow_v6": ["2001:db8:10::1"],
                }).encode("ascii"))
            self.assertFalse(r_fail_p["ok"])
            self.assertEqual(r_fail_p["detail"]["rollback_ok"], True)
            self.assertNotIn(agent.DOCKER_LOCK_CHAIN, env.tables["ip6tables"])
            self.assertFalse(any("KASKAD-Q41" in ln for ln in env.tables["ip6tables"]["INPUT"]))

            # 4. Enable docker-user-lock -> installs KASKAD-Q41 + ip6tables INPUT jump AND auto-resyncs compat + deletes ufw 443/udp!
            r_on = self.call("docker-user-lock", json.dumps({
                "contract": 1, "enabled": True, "ports": [443],
                "allow_v4": ["203.0.113.10"], "allow_v6": ["2001:db8:10::1"],
            }).encode("ascii"))
            self.assertTrue(r_on["ok"], r_on)
            self.assertIn("443/udp", ufw_deletes)
            self.assertNotIn("443/udp", env.ufw_rules)
            self.assertIn("22/tcp", env.ufw_rules)
            self.assertIn("443/tcp", env.ufw_rules)
            # ip6tables INPUT pos 1 is ! -i lo -j KASKAD-Q41; kaskad-compat rules sit AFTER it; no --dport 443 udp compat rule
            in6 = env.tables["ip6tables"]["INPUT"]
            self.assertEqual(in6[1], "-A INPUT ! -i lo -m comment --comment kaskad-q41 -j KASKAD-Q41", in6)
            self.assertTrue(any("-s 2001:db8:10::1" in ln for ln in in6[2:]), in6)
            self.assertFalse(any("--dport 443" in ln and "kaskad-compat-udp" in ln for ln in in6), in6)
            # FORWARD still has -j DOCKER-USER at pos 1 ahead of all kaskad-compat rules on BOTH families
            self.assertEqual(env.tables["iptables"]["FORWARD"][1], "-A FORWARD -j DOCKER-USER")
            self.assertEqual(env.tables["ip6tables"]["FORWARD"][1], "-A FORWARD -j DOCKER-USER")

            # 5. Update with new IP (no duplicate INPUT jump!)
            r_upd = self.call("docker-user-lock", json.dumps({
                "contract": 1, "enabled": True, "ports": [443],
                "allow_v4": ["203.0.113.11"], "allow_v6": ["2001:db8:10::2"],
            }).encode("ascii"))
            self.assertTrue(r_upd["ok"], r_upd)
            self.assertEqual(sum(1 for ln in env.tables["ip6tables"]["INPUT"] if "KASKAD-Q41" in ln), 1)

            # 6. Drop v6 only (want_v6 empty, lock_v6_empty=False) -> removes ip6tables INPUT jump BEFORE -X!
            r_v4only = self.call("docker-user-lock", json.dumps({
                "contract": 1, "enabled": True, "ports": [443],
                "allow_v4": ["203.0.113.11"], "allow_v6": [], "lock_v6_empty": False,
            }).encode("ascii"))
            self.assertTrue(r_v4only["ok"], r_v4only)
            self.assertNotIn(agent.DOCKER_LOCK_CHAIN, env.tables["ip6tables"])
            self.assertFalse(any("KASKAD-Q41" in ln for ln in env.tables["ip6tables"]["INPUT"]))

            # 7. Re-enable dual-stack, then disable -> refcount-safe clear + compat resync restores ufw 443/udp!
            self.assertTrue(self.call("docker-user-lock", json.dumps({
                "contract": 1, "enabled": True, "ports": [443],
                "allow_v4": ["203.0.113.10"], "allow_v6": ["2001:db8:10::1"],
            }).encode("ascii"))["ok"])
            self.assertNotIn("443/udp", env.ufw_rules)

            r_off = self.call("docker-user-lock", json.dumps({"contract": 1, "enabled": False}).encode("ascii"))
            self.assertTrue(r_off["ok"], r_off)
            self.assertNotIn(agent.DOCKER_LOCK_CHAIN, env.tables["iptables"])
            self.assertNotIn(agent.DOCKER_LOCK_CHAIN, env.tables["ip6tables"])
            self.assertFalse(any("KASKAD-Q41" in ln for ln in env.tables["ip6tables"]["INPUT"]))
            self.assertIn("443/udp", env.ufw_rules)

    def test_ufw_auto_install_cold_cache_fallback_and_ssh_order(self):
        env = _StatefulNodeEnv(self.R, fallback_run=agent.run)
        ufw_installed = [False]
        apt_calls = []
        install_attempts = [0]

        def run_missing_ufw(argv, stdin=None, timeout=60):
            if argv and argv[0] == "ufw":
                if not ufw_installed[0]:
                    return 127, "", "not found"
                return env.run(argv, stdin=stdin, timeout=timeout)
            if argv and argv[0] == "/usr/bin/env" and "apt-get" in argv:
                apt_calls.append((list(argv), timeout))
                self.assertIn("DEBIAN_FRONTEND=noninteractive", argv)
                if "update" in argv:
                    return 0, "Hit:1 deb.debian.org\n", ""
                if "install" in argv:
                    install_attempts[0] += 1
                    if install_attempts[0] == 1:
                        return 100, "", "Unable to locate package ufw"
                    ufw_installed[0] = True
                    return 0, "Setting up ufw...\n", ""
            return env.run(argv, stdin=stdin, timeout=timeout)

        with mock.patch.dict(os.environ, dict(os.environ), clear=True), \
                mock.patch.object(agent, "run", side_effect=run_missing_ufw):
            doc = self.call("heal-compat", json.dumps({
                "contract": 1, "ru_v4": ["203.0.113.10"], "ru_v6": [],
                "udp_ports": [443], "tcp_ports": [443], "need_v6": False, "ssh_port": 2222,
                "ufw_enable": True, "domain_tls": False,
            }).encode("ascii"))

        self.assertTrue(doc["ok"], doc)
        self.assertTrue(doc["ufw"]["active"])
        self.assertIn("ufw", doc["fixed"])
        # Cold-cache fallback: install(60) -> update(60) -> install(90)
        self.assertEqual(len(apt_calls), 3)
        self.assertEqual(apt_calls[0][1], 60)
        self.assertEqual(apt_calls[1][1], 60)
        self.assertEqual(apt_calls[2][1], 90)
        self.assertIn("--no-install-recommends", apt_calls[0][0])
        self.assertIn("Dpkg::Options::=--force-confdef", apt_calls[0][0])
        self.assertIn("Dpkg::Options::=--force-confold", apt_calls[0][0])
        self.assertIn("update", apt_calls[1][0])
        self.assertIn("ufw", apt_calls[2][0])
        self.assertEqual(flow.TIMEOUTS["heal-compat"], 300)
        # Strict SSH safety: 2222/tcp allowed BEFORE --force enable
        self.assertEqual(env.ufw_order[0], ("allow", "2222/tcp"))
        self.assertIn(("enable", ""), env.ufw_order)
        self.assertLess(env.ufw_order.index(("allow", "2222/tcp")), env.ufw_order.index(("enable", "")))

    def test_ufw_auto_install_never_runs_when_ufw_enable_false(self):
        env = _StatefulNodeEnv(self.R, fallback_run=agent.run)
        apt_calls = []

        def run_no_ufw(argv, stdin=None, timeout=60):
            if argv and argv[0] == "ufw":
                return 127, "", "not found"
            if argv and "apt-get" in argv:
                apt_calls.append(list(argv))
            return env.run(argv, stdin=stdin, timeout=timeout)

        with mock.patch.dict(os.environ, dict(os.environ), clear=True), \
                mock.patch.object(agent, "run", side_effect=run_no_ufw):
            doc = self.call("heal-compat", json.dumps({
                "contract": 1, "ru_v4": ["203.0.113.10"], "ru_v6": [],
                "udp_ports": [443], "tcp_ports": [], "need_v6": False, "ssh_port": 22,
                "ufw_enable": False, "domain_tls": False,
            }).encode("ascii"))

        self.assertTrue(doc["ok"])
        self.assertEqual(apt_calls, [])
        self.assertFalse(doc["ufw"]["active"])
        self.assertNotIn("ufw", doc["fixed"])

    def test_ufw_install_failure_and_ssh_allow_failure_stay_honest_and_safe(self):
        env = _StatefulNodeEnv(self.R, fallback_run=agent.run)

        # Case A: apt-get fails -> ufw.active is False, "ufw" not in fixed
        def run_apt_fail(argv, stdin=None, timeout=60):
            if argv and argv[0] == "ufw":
                return 127, "", "not found"
            if argv and "apt-get" in argv:
                return 100, "", "network unreachable"
            return env.run(argv, stdin=stdin, timeout=timeout)

        with mock.patch.dict(os.environ, dict(os.environ), clear=True), \
                mock.patch.object(agent, "run", side_effect=run_apt_fail):
            doc_fail = self.call("heal-compat", json.dumps({
                "contract": 1, "ru_v4": ["203.0.113.10"], "ru_v6": [],
                "udp_ports": [443], "tcp_ports": [], "need_v6": False, "ssh_port": 22,
                "ufw_enable": True, "domain_tls": False,
            }).encode("ascii"))

        self.assertTrue(doc_fail["ok"])
        self.assertFalse(doc_fail["ufw"]["active"])
        self.assertNotIn("ufw", doc_fail["fixed"])

        # Case B: ufw installed, but ufw allow <ssh>/tcp fails -> NEVER call ufw --force enable!
        def run_ssh_allow_fail(argv, stdin=None, timeout=60):
            if argv == ["ufw", "allow", "2222/tcp"]:
                return 1, "", "ERROR: could not add rule"
            if argv == ["ufw", "--force", "enable"]:
                raise AssertionError("SECURITY VIOLATION: ufw --force enable called after ssh allow failed!")
            return env.run(argv, stdin=stdin, timeout=timeout)

        with mock.patch.dict(os.environ, dict(os.environ), clear=True), \
                mock.patch.object(agent, "run", side_effect=run_ssh_allow_fail):
            doc_ssh = self.call("heal-compat", json.dumps({
                "contract": 1, "ru_v4": ["203.0.113.10"], "ru_v6": [],
                "udp_ports": [443], "tcp_ports": [], "need_v6": False, "ssh_port": 2222,
                "ufw_enable": True, "domain_tls": False,
            }).encode("ascii"))

        self.assertTrue(doc_ssh["ok"])
        self.assertFalse(doc_ssh["ufw"]["active"])
        self.assertNotIn("ufw", doc_ssh["fixed"])


class HonestUfwReportingManageTest(UCase):
    """Requirement 4: manage.heal_node_compat writes truthful ufw_enabled = bool(ufw_doc.get('active'))."""

    def test_honest_ufw_enabled_reporting(self):
        n, _ui = self.ready()

        # 1. ufw_enable=True, but agent reports ufw.active=False -> ufw_enabled MUST be False!
        with mock.patch.object(manage, "_call", return_value={
            "ok": True, "code": "OK", "fixed": ["sysctl_forwarding"],
            "ufw": {"active": False, "ssh_port": 22, "tcp_ports": [], "udp_ports": [443]},
            "all_healed": True,
        }):
            manage.heal_node_compat(n["id"], gw_ips=["198.51.100.7"], ufw_enable=True)
        self.assertIs(self.node(n["id"])["ufw_enabled"], False)

        # 1b. N1: non-boolean foreign truthy string (e.g. "false" or "error") MUST NOT coerce to True!
        for bad_active in ("false", "error", 1, "true"):
            with mock.patch.object(manage, "_call", return_value={
                "ok": True, "code": "OK", "fixed": [],
                "ufw": {"active": bad_active, "ssh_port": 22, "tcp_ports": [], "udp_ports": [443]},
                "all_healed": True,
            }):
                manage.heal_node_compat(n["id"], gw_ips=["198.51.100.7"], ufw_enable=True)
            self.assertIs(self.node(n["id"])["ufw_enabled"], False, bad_active)

        # 2. ufw_enable=True and agent reports ufw.active=True -> ufw_enabled is True
        with mock.patch.object(manage, "_call", return_value={
            "ok": True, "code": "OK", "fixed": ["ufw"],
            "ufw": {"active": True, "ssh_port": 22, "tcp_ports": [], "udp_ports": [443]},
            "all_healed": True,
        }):
            manage.heal_node_compat(n["id"], gw_ips=["198.51.100.7"], ufw_enable=True)
        self.assertIs(self.node(n["id"])["ufw_enabled"], True)

        # 3. ufw_enable=False and agent reports ufw.active=True -> ufw_enabled is True
        store.update_node(n["id"], ufw_enabled=False)
        with mock.patch.object(manage, "_call", return_value={
            "ok": True, "code": "OK", "fixed": ["ufw"],
            "ufw": {"active": True, "ssh_port": 22, "tcp_ports": [], "udp_ports": [443]},
            "all_healed": True,
        }):
            manage.heal_node_compat(n["id"], gw_ips=["198.51.100.7"], ufw_enable=False)
        self.assertIs(self.node(n["id"])["ufw_enabled"], True)


if __name__ == "__main__":
    unittest.main()
